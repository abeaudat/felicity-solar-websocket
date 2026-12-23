"""Local protocol, options, failover and shutdown, without contact with a logger."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import time
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest

from custom_components.felicity_solar import local, local_coordinator, config_flow
from custom_components.felicity_solar.local_coordinator import LocalCoordinator
from custom_components.felicity_solar.const import DOMAIN

BINDING = dict(inverter="iv", battery="pack", model="IVGM15KLP3G1", collector="logger")
HOST = "192.168.2.10"


def pair(offset=0):
    stamp = datetime.fromtimestamp(time.time() + offset, timezone.utc).strftime("%Y%m%d%H%M%S")
    inv = dict(CommVer=1, DevSN="iv", Type=84, SubType=1052, date=stamp,
               PV=[[2156, 2594, 0, 0], [16, 25, 0, 0], [340, 660, 0, 0]],
               ACout=[[2300, 2300, 2300], [7, 8, 11], [5000]*3, [280, 630], [0, 140, 140]],
               ACin=[[0]*3, [0]*3, [0]*3, [0, 0], [0]*3],
               Batsoc2=[[9900]], Batt2=[[54200], [99], [540]], BMSFlg=1,
               Energy2=[[6534, 113, 1952, 6534], [6925, 121, 2109, 6925],
                        [0]*4, [0]*4, [10629, 151, 2968, 10629], [0]*4,
                        [62, 0, 0, 62], [6766, 122, 2170, 6766], [6138, 68, 1876, 6138]])
    bat = dict(CommVer=1, DevSN="pack", Type=112, date=stamp, BattList=[[54100], [100]],
               BatsocList=[[9900, 1000, 300000]], Templist=[[320, 310]], BMaxMin=[[3394, 3377], [11, 0]])
    return inv, bat


def mapped(p):
    return local.map_pair(p, BINDING, timezone.utc, time.time())[0]


def test_watts_soc_and_energy():
    p = pair()
    iv, bat = mapped(p).values()
    assert iv["pvTotalPower"] == iv["pvPower"] == 1000
    assert iv["acTotalOutputActivePower"] == 280
    assert iv["batteryChargingPower"] == 540 and iv["batteryDischargingPower"] == 0
    assert iv["batterySoc"] == bat["soc"] == 99
    assert bat["ratedEnergy"] == 15 and bat["remainingEnergy"] == 14.85
    assert bat["power"] == 541 and bat["minCellVoltageNum"] == 1
    assert iv["energyPvToday"] == 23.4 and iv["totalEnergy"] == 1345.9
    assert iv["energyLoadToday"] == 15.1 and iv["energyGridFeedTotal"] == 6.2
    assert iv["energyBatteryDischargeToday"] == 6.8
    assert iv["energyBatteryChargeToday"] == 12.2
    assert iv["energyGridImportToday"] == 0
    p[0]["Batt2"][1][0] = -99
    p[0]["PV"][2] = [0]*4
    del p[0]["Energy2"]
    iv = mapped(p)["iv"]
    assert iv["batteryChargingPower"] == 0 and iv["batteryDischargingPower"] == 540
    assert iv["pvTotalPower"] == 0 and "energyPvToday" not in iv


@pytest.mark.parametrize("bad", ["8.8.8.8", "127.0.0.1", "host.example.com", "169.254.169.254", "::1"])
def test_private_lan_only(bad):
    with pytest.raises(ValueError):
        local.validate_host(bad)


def test_bad_samples():
    for offset in (-20000, 3600):
        with pytest.raises(ValueError):
            mapped(pair(offset))
    p = pair()
    p[1]["DevSN"] = "another-pack"
    with pytest.raises(ValueError):
        mapped(p)
    p = pair()
    p[0]["PV"][2][0] = None
    with pytest.raises(ValueError):
        mapped(p)
    wire = json.dumps(p[0]).encode()
    for broken in (wire, wire + wire, wire + b"{"):
        with pytest.raises(ValueError):
            local.decode(broken)


async def test_fragmented_local_socket(monkeypatch):
    wire = b"\r\n".join(json.dumps(x).encode() for x in reversed(pair()))
    requests = []

    async def handler(reader, writer):
        requests.append(await reader.readexactly(len(local.REQUEST)))
        for i in range(0, len(wire), 87):
            writer.write(wire[i:i+87])
            await writer.drain()
            await asyncio.sleep(0.001)
        requests.append(await reader.readexactly(1))
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    async with server:
        monkeypatch.setattr(local, "PORT", server.sockets[0].getsockname()[1])
        monkeypatch.setattr(local, "validate_host", lambda _: "127.0.0.1")
        assert mapped(await local.read_pair(HOST))["iv"]["pvPower"] == 1000
        await asyncio.sleep(.02)
        assert requests == [b"wifilocalMonitor:get dev real infor", b"."]


@pytest.fixture
async def lan(tmp_path, monkeypatch):
    hass = HomeAssistant(str(tmp_path))
    entry = ConfigEntry(data={}, discovery_keys=MappingProxyType({}), domain=DOMAIN,
                        minor_version=1, options={"local_pair": BINDING, "local_host": HOST},
                        source="user", title="Test", unique_id=None, version=1,
                        subentries_data=[], state=ConfigEntryState.SETUP_IN_PROGRESS)
    coord = LocalCoordinator(hass, "test@example.invalid", "test", config_entry=entry)
    coord.api.initialize = AsyncMock(side_effect=AssertionError("offline startup"))
    monkeypatch.setattr(local_coordinator, "read_pair", AsyncMock(return_value=pair()))
    yield coord
    await coord.async_close()
    await hass.async_stop()


async def test_local_boot_and_fallback(lan, monkeypatch):
    client = MagicMock()
    client.stop = AsyncMock()
    monkeypatch.setattr(local_coordinator, "FelicityRealtimeClient", lambda *a, **kw: client)
    lan.api._load_from_file = AsyncMock()
    lan.api.get_battery_snapshot = AsyncMock(return_value={
        "battSoc": 29, "battVolt": 53, "battCurr": -5, "bmsPower": -265,
        "dataTimeStr": "2023-10-01 07:20:00"})
    await lan.async_config_entry_first_refresh()
    lan.api.initialize.assert_not_awaited()
    assert lan.data["iv"]["source"] == lan.data["pack"]["source"] == "local"
    lan._on_frame("iv", {"deviceSnapshot": {}})
    assert lan.data["iv"]["data"]["batterySoc"] == 99
    local_coordinator.read_pair.side_effect = TimeoutError()
    await lan._read_once()
    assert lan.data["iv"]["realtime_available"] and not lan._standby
    for sn in ("iv", "pack"):
        lan._expiry[sn].cancel()
        lan._expire(sn)
    await asyncio.sleep(.01)
    client.start.assert_called_once()
    assert not lan.data["pack"]["realtime_available"]
    assert not lan.data["iv"]["realtime_available"]
    snap = {"pvTotalPower": 700, "acTotalOutActPower": 1200, "emsPower": -700, "powerUnit": "W",
            "acTtlInpower": 100, "emsSoc": 83, "epvToday": 0, "dataTimeStr": "2023-10-01 07:20:00"}
    lan._on_frame("iv", {"deviceSnapshot": snap})
    assert not lan.data["iv"]["realtime_available"]
    snap["dataTimeStr"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    lan._on_frame("iv", {"deviceSnapshot": snap})
    assert lan.data["iv"]["source"] == "cloud"
    assert lan.data["iv"]["data"]["pvPower"] == 700
    assert lan.data["iv"]["data"]["energyPvToday"] is None
    assert lan.data["iv"]["data"]["energyGridImportToday"] is None
    local_coordinator.read_pair.side_effect = None
    local_coordinator.read_pair.return_value = pair()
    await lan._read_once()
    assert lan.data["iv"]["source"] == lan.data["pack"]["source"] == "local"
    assert not lan._standby and not lan._clients and not lan._battery_tasks
    client.stop.assert_awaited_once()
    task = lan._reader
    await lan.async_close()
    assert task.done() and not lan._expiry


async def test_options_bind_only_known_pair(lan, monkeypatch):
    flow = config_flow.FelicitySolarOptionsFlowHandler()
    entry = SimpleNamespace(options={}, data={}, entry_id="test")
    flow.handler = "test"
    flow.hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_known_entry=lambda _: entry),
                                config=lan.hass.config, data={DOMAIN: {"test": lan}})
    monkeypatch.setattr(config_flow, "read_pair", AsyncMock(return_value=pair()))
    result = await flow.async_step_init({"local_host": HOST})
    assert result["data"]["local_pair"] == BINDING
    config_flow.read_pair.return_value[1]["DevSN"] = "wrong"
    result = await flow.async_step_init({"local_host": HOST})
    assert result["errors"] == {"local_host": "local_unavailable"}
    assert not (await flow.async_step_init({"local_host": ""}))["data"]


async def test_missing_lan_at_start_and_restore(lan, monkeypatch):
    client = MagicMock()
    client.stop = AsyncMock()
    monkeypatch.setattr(local_coordinator, "FelicityRealtimeClient", lambda *a, **kw: client)
    lan.battery_http_polling = False
    local_coordinator.read_pair.side_effect = OSError("offline")
    await lan.async_config_entry_first_refresh()
    assert lan._standby and not lan.data["iv"]["realtime_available"]
    assert not lan._battery_tasks
    client.start.assert_called_once()
    local_coordinator.read_pair.side_effect = None
    local_coordinator.read_pair.return_value = pair()
    await lan._read_once()
    client.stop.assert_awaited_once()
    assert lan.data["iv"]["source"] == "local"


async def test_midnight_rollover_and_same_day_counter_regression(lan):
    now = datetime(2026, 12, 23, 23, 59, tzinfo=timezone.utc)
    old = {"energyLoadToday": 15, "energyLoadTotal": 260}
    lan._guard_energy(old, now.timestamp())
    new = {"energyLoadToday": 0, "energyLoadTotal": 0}
    lan._guard_energy(new, (now + timedelta(minutes=1)).timestamp())
    assert new == {"energyLoadToday": 0, "energyLoadTotal": None}
    lan._guard_energy({"energyLoadToday": 3}, (now + timedelta(hours=1)).timestamp())
    same_day = {"energyLoadToday": 2}
    lan._guard_energy(same_day, (now + timedelta(hours=2)).timestamp())
    assert same_day["energyLoadToday"] is None


async def test_source_attributes_follow_availability(lan, monkeypatch):
    """Dashboards can identify each live source without changing entity IDs."""
    from custom_components.felicity_solar.sensors_battery import create_battery_sensors
    from custom_components.felicity_solar.sensors_inverter import create_inverter_sensors

    await lan.async_config_entry_first_refresh()
    sensors = {
        s.entity_description.key: s
        for s in create_inverter_sensors(lan, "iv") + create_battery_sensors(lan, "pack")
    }
    for key in ("pvPower", "pvTotalPower", "batterySoc", "soc"):
        assert sensors[key].extra_state_attributes == {"telemetry_source": "local"}
    assert sensors["pvTotalPower"].unique_id == "iv_pvTotalPower"
    assert sensors["soc"].unique_id == "pack_soc"
    assert sensors["energyPvToday"].extra_state_attributes is None

    monkeypatch.setattr(lan, "_start_standby", MagicMock())
    lan._expiry["iv"].cancel()
    lan._expire("iv")
    assert not sensors["pvTotalPower"].available
    assert sensors["pvTotalPower"].extra_state_attributes is None
    assert sensors["soc"].extra_state_attributes == {"telemetry_source": "local"}

    assert lan._store("iv", {"pvTotalPower": 450}, time.time(), "cloud", local.MAX_AGE)
    lan._publish()
    assert sensors["pvTotalPower"].extra_state_attributes == {"telemetry_source": "cloud"}
    assert sensors["pvTotalPower"].unique_id == "iv_pvTotalPower"
    assert sensors["soc"].extra_state_attributes == {"telemetry_source": "local"}


def test_reject_mismatched_clocks_and_unsupported_profiles():
    inv, bat = pair()
    bat["date"] = pair(-15)[1]["date"]
    with pytest.raises(ValueError, match="timestamps"):
        mapped((inv, bat))
    inv, bat = pair()
    inv["SubType"] = 999
    with pytest.raises(ValueError):
        local.decode((json.dumps(inv) + json.dumps(bat)).encode())
    inv, bat = pair()
    bat["BatsocList"][0][2] = 200000
    with pytest.raises(ValueError):
        mapped((inv, bat))
