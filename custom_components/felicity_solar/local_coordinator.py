"""Local monitoring with a cold cloud standby and a shared expiry deadline."""

import asyncio
from contextlib import suppress
from datetime import datetime
import logging
import time
from zoneinfo import ZoneInfo

from .api import DeviceTypeEnum
from .const import BATTERY_HTTP_INTERVAL, CONF_LOCAL_HOST, CONF_LOCAL_PAIR
from .coordinator import FelicitySolarCoordinator
from .local import MAX_AGE, cloud_time, map_pair, read_pair
from .realtime import FelicityRealtimeClient, normalize_snapshot

_LOGGER = logging.getLogger(__name__)


class LocalCoordinator(FelicitySolarCoordinator):
    """A single validated IVGM/FLA installation. No Internet dependency at boot."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        opts = self.config_entry.options
        self.host = opts[CONF_LOCAL_HOST]
        self.binding = opts[CONF_LOCAL_PAIR]
        self.inv = self.binding["inverter"]
        self.bat = self.binding["battery"]
        self.tz = ZoneInfo(self.hass.config.time_zone)
        self._reader = None
        self._standby = False
        self._expiry = {}
        self._last_time = {}
        self._counters = {}
        for sn, kind in ((self.inv, DeviceTypeEnum.HIGH_FREQUENCY_INVERTER),
                         (self.bat, DeviceTypeEnum.LITHIUM_BATTERY_PACK)):
            model = self.binding["model"] if sn == self.inv else "FLA48300TG2"
            self._metadata[sn] = {
                "deviceSn": sn, "productTypeEnum": kind, "deviceModel": model,
                "collectorSn": self.binding["collector"] if sn == self.inv else None,
                "warnings": [], "settings": {},
            }
            self._entries[sn] = {
                "type": kind, "serialNumber": sn, "modelName": model, "settings": {},
                "data": {}, "realtime_available": False,
            }
        # Only serials already discovered on this account can be bound in options.
        self.api.devices = dict(self._metadata)
        self.api.devices_serial_numbers = list(self._metadata)

    def _guard_energy(self, values, stamp):
        """Reject backwards counters across transports, allowing calendar resets."""
        day = datetime.fromtimestamp(stamp, self.tz).date()
        for key in list(values):
            if not (key.startswith("energy") or key == "totalEnergy"):
                continue
            value = values[key]
            if value is None:
                continue
            period = (day if key.endswith("Today") else
                      (day.year, day.month) if key.endswith("Month") else
                      day.year if key.endswith("Year") else None)
            previous = self._counters.get(key)
            if previous and previous[0] == period and value < previous[1]:
                values[key] = None
                continue
            self._counters[key] = (period, value)

    def _store(self, sn, values, stamp, source, lifetime):
        if self._closed:
            return False
        if stamp < self._last_time.get(sn, 0) and not (
            source == "local" and self._entries[sn].get("source") == "cloud"
        ):
            return False
        age = time.time() - stamp
        if not -5 <= age < lifetime:
            return False
        if sn == self.inv:
            self._guard_energy(values, stamp)
        self._entries[sn] = {**self._entries[sn], "data": values,
                             "realtime_available": True, "source": source}
        self._last_time[sn] = stamp
        if timer := self._expiry.pop(sn, None):
            timer.cancel()
        self._expiry[sn] = asyncio.get_running_loop().call_later(
            lifetime - max(age, 0), self._expire, sn)
        return True

    def _expire(self, sn):
        self._expiry.pop(sn, None)
        if not self._closed:
            super()._on_status(sn, False)
            self._start_standby()

    def _on_frame(self, device_sn, frame):
        """Keep standby frames isolated from the local payload."""
        if not self._standby or self._closed or device_sn != self.inv:
            return
        stamp = cloud_time(frame, self.tz)
        if stamp is None or not -5 <= time.time() - stamp < MAX_AGE:
            return
        snap, scale = normalize_snapshot(frame, self._power_scales.get(device_sn, 1.0))
        self._power_scales[device_sn] = scale
        required = ("pvTotalPower", "acTotalOutActPower", "emsPower", "acTtlInpower")
        if any(snap.get(k) is None for k in required):
            return
        if snap.get("emsSoc") is None and snap.get("battSoc") is None:
            return
        meta = self._metadata[device_sn]
        values = self._map_snapshot(device_sn, snap, meta, [], {})["data"]
        # The original mapper defaults some missing energy fields to zero.
        # Never feed those defaults to total_increasing meters.
        prefixes = {"energyPv": "ePv", "energyLoad": "eLoad",
                    "energyGridImport": "e", "energyGridFeed": "eGridFeed",
                    "energyBatteryCharge": "eBatChar", "energyBatteryDischarge": "eBatDisChar"}
        for prefix, raw in prefixes.items():
            for period in ("Today", "Month", "Year", "Total"):
                value = snap.get(raw + period, snap.get((raw + period).lower()))
                values[prefix + period] = float(value) if value is not None else None
        for field, key in (("totalEnergy", "totalEnergy"), ("energyGenToday", "genToday"),
                           ("energyGenTotal", "genTotal"), ("smartLoadEnergyToday", "smartLoadToday"),
                           ("smartLoadEnergyTotal", "smartLoadTotal")):
            if snap.get(key) is None:
                values[field] = None
        if self._store(device_sn, values, stamp, "cloud", MAX_AGE):
            self._publish()

    async def _battery_standby(self):
        """The HTTP endpoint can return HTTP 200 for hours-old samples."""
        while self._standby and not self._closed:
            try:
                await self.api._load_from_file()
                snap = await self.api.get_battery_snapshot(self.bat)
                stamp = cloud_time(snap, self.tz)
                required = ("battSoc", "battVolt", "battCurr", "bmsPower")
                if (self._standby and stamp is not None
                        and all(snap.get(k) is not None for k in required)):
                    snap = {**snap, "productTypeEnum": DeviceTypeEnum.LITHIUM_BATTERY_PACK}
                    values = self._map_snapshot(self.bat, snap, self._metadata[self.bat], [], {})["data"]
                    if self._store(self.bat, values, stamp, "cloud", BATTERY_HTTP_INTERVAL + 90):
                        self._publish()
            except Exception as exc:
                _LOGGER.debug("Battery standby unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(BATTERY_HTTP_INTERVAL)

    def _start_standby(self):
        if self._standby or self._closed:
            return
        self._standby = True
        _LOGGER.warning("No fresh local Felicity data. Trying cloud while retrying LAN")
        client = FelicityRealtimeClient(
            self._session, self.inv, self.binding["collector"],
            lambda frame: self._on_frame(self.inv, frame),
            lambda available: None,  # Only dated measurements can set availability.
            interval=self.realtime_interval,
        )
        self._clients[self.inv] = client
        client.start()
        if self.battery_http_polling:
            self._battery_tasks[self.bat] = asyncio.create_task(
                self._battery_standby(), name="felicity-cloud-battery")

    async def _stop_standby(self):
        self._standby = False
        if task := self._battery_tasks.pop(self.bat, None):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if client := self._clients.pop(self.inv, None):
            await client.stop()
        _LOGGER.info("Felicity LAN telemetry restored")

    async def _read_once(self):
        try:
            packets = await read_pair(self.host)
            mapped, stamp = map_pair(packets, self.binding, self.tz, time.time())
            if any(stamp < last and self._entries[sn].get("source") == "local"
                   for sn, last in self._last_time.items()):
                return
            for sn, values in mapped.items():
                self._store(sn, values, stamp, "local", MAX_AGE)
            self._publish()
            if self._standby:
                await self._stop_standby()
        except (OSError, ValueError, IndexError, KeyError, TypeError, OverflowError) as exc:
            _LOGGER.debug("Invalid or missing local Felicity sample (%s)", type(exc).__name__)
            if not self._expiry:
                self._start_standby()

    async def _local_loop(self):
        while not self._closed:
            await asyncio.sleep(min(10, max(5, self.realtime_interval)))
            try:
                await self._read_once()
            except Exception:
                _LOGGER.exception("Felicity LAN polling failed; will retry")

    async def _async_update_data(self):
        if not self._initialized:
            await self._read_once()
            self._initialized = True
            self._reader = asyncio.create_task(self._local_loop(), name="felicity-local")
        return dict(self._entries)

    async def async_close(self):
        self._closed = True
        self._standby = False
        for handle in self._expiry.values():
            handle.cancel()
        self._expiry.clear()
        if self._reader:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader
        await super().async_close()
