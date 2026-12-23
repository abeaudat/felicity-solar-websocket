"""Read-only FSolar LAN protocol for the 15 kW IVGM and its single FLA pack."""

import asyncio
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address, IPv4Network
import json
import math

PORT = 53970
REQUEST = b"wifilocalMonitor:get dev real infor"
MAX_AGE = 20
NETWORKS = tuple(IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def validate_host(host: str) -> str:
    address = IPv4Address(host)
    if not any(address in net for net in NETWORKS):
        raise ValueError("Expected a private LAN address")
    return str(address)


def decode(buf: bytes) -> tuple[dict, dict]:
    """TCP can split or concatenate JSON objects at any byte boundary."""
    text = buf.decode().strip("\0 \t\r\n")
    decoder = json.JSONDecoder()
    packets = {}
    while text:
        obj, end = decoder.raw_decode(text)
        text = text[end:].strip("\0 \t\r\n")
        if not isinstance(obj, dict) or obj.get("CommVer") != 1:
            raise ValueError("Unexpected LAN format")
        kind = obj.get("Type")
        if kind not in (84, 112) or kind in packets:
            raise ValueError("Expected one inverter and one battery")
        packets[kind] = obj
    if len(packets) != 2 or packets[84].get("SubType") != 1052:
        raise ValueError("Missing pack or unsupported inverter")
    return packets[84], packets[112]


async def read_pair(host: str) -> tuple[dict, dict]:
    """One request per connection. Never send credentials or setting commands."""
    async with asyncio.timeout(5):
        reader, writer = await asyncio.open_connection(validate_host(host), PORT)
        try:
            writer.write(REQUEST)
            await writer.drain()
            buf = bytearray()
            while len(buf) < 65536:
                block = await reader.read(4096)
                if not block:
                    break
                buf.extend(block)
                if buf.rstrip(b"\0 \r\n\t").endswith(b"}") and buf.count(b"}") >= 2:
                    break
            if len(buf) >= 65536:
                raise ValueError("Oversized LAN response")
            pair = decode(buf)
            writer.write(b".")  # End-of-response acknowledgement
            await writer.drain()
            return pair
        finally:
            writer.close()
            await writer.wait_closed()


def number(value):
    if (type(value) not in (float, int) or not math.isfinite(value)
            or value in (32767, 65535, 4294967295)):
        raise ValueError("Invalid LAN measurement")
    return value


def clock(value, tz):
    """The logger uses the plant's wall clock, without a UTC offset."""
    return datetime.strptime(str(value), "%Y%m%d%H%M%S").replace(tzinfo=tz).timestamp()


def cloud_time(data, tz):
    """FSolar's WebSocket updateTime is China time, dataTimeStr is plant time."""
    stamp = data.get("updateTime")
    if isinstance(stamp, dict):
        try:
            ymd = [int(stamp[k]) for k in ("year", "monthValue", "dayOfMonth", "hour", "minute", "second")]
            return datetime(*ymd, tzinfo=timezone(timedelta(hours=8))).timestamp()
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
    text = (data.get("deviceSnapshot") or data).get("dataTimeStr")
    if isinstance(text, str):
        try:
            return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=tz).timestamp()
        except ValueError:
            pass
    return None


# Energy2 contains [lifetime, today, month, year], in tenths of a kWh.
# The four MPPT counters are separate; Home Assistant expects their sum.
ENERGY_ROWS = {
    "Pv": (0, 1, 2, 3), "Load": (4,), "GridImport": (5,), "GridFeed": (6,),
    "BatteryCharge": (7,), "BatteryDischarge": (8,),
}


def energy_values(inv: dict) -> dict:
    result = {}
    for name, rows in ENERGY_ROWS.items():
        for col, period in enumerate(("Total", "Today", "Month", "Year")):
            try:
                parts = [number(inv["Energy2"][i][col]) for i in rows]
                if min(parts) < 0:
                    continue
                result[f"energy{name}{period}"] = sum(parts) / 10
            except (KeyError, ValueError, TypeError, IndexError):
                # An unavailable counter must never be published as a reset.
                continue
    if "energyPvTotal" in result:
        result["totalEnergy"] = result["energyPvTotal"]
    return result


def map_pair(pair, binding, tz, now):
    """Validate both devices and timestamps before publishing either one."""
    inv, bat = pair
    if (str(inv.get("DevSN")) != binding["inverter"]
            or str(bat.get("DevSN")) != binding["battery"]):
        raise ValueError("Unexpected local device identity")
    stamps = [clock(packet["date"], tz) for packet in pair]
    if abs(stamps[0] - stamps[1]) > 10 or any(not -5 <= now - t <= MAX_AGE for t in stamps):
        raise ValueError("Stale or inconsistent LAN timestamps")
    pv, ac, grid = inv["PV"], inv["ACout"], inv["ACin"]
    watts = [number(pv[2][i]) for i in range(4)]
    v = number(bat["BattList"][0][0]) / 1000
    a = number(bat["BattList"][1][0]) / 10
    soc = number(bat["BatsocList"][0][0]) / 100
    inv_soc = number(inv["Batsoc2"][0][0]) / 100
    ah = number(bat["BatsocList"][0][2]) / 1000
    if not (0 <= soc <= 100 and 0 <= inv_soc <= 100 and 30 < v < 70
            and ah == 300 and min(watts) >= 0 and sum(watts) < 50000):
        raise ValueError("Invalid FLA / IVGM measurements")
    power = number(inv["Batt2"][2][0])
    amps = number(inv["Batt2"][1][0]) / 10
    # Some loggers report an unsigned magnitude. Current is positive on charge.
    if amps:
        power = abs(power) if amps > 0 else -abs(power)
    out = number(ac[3][0])
    grid_w = number(grid[3][0])
    if max(abs(out), abs(grid_w), abs(power)) > 50000:
        raise ValueError("Invalid power")
    inverter = {
        "pvPower": sum(watts), "pvTotalPower": sum(watts),
        "pvVoltage": number(pv[0][0]) / 10, "pvInputCurrent": number(pv[1][0]) / 10,
        "acTotalOutputActivePower": out, "acTotalBackupApparentPower": number(ac[3][1]),
        "acTotalGridPower": grid_w, "acInputVoltage": number(grid[0][0]) / 10,
        "acInputFrequency": number(grid[2][0]) / 100, "acInputPower": number(grid[4][0]),
        "acOutputVoltage": number(ac[0][0]) / 10, "acOutputCurrent": number(ac[1][0]) / 10,
        "acOutputFrequency": number(ac[2][0]) / 100,
        "batterySoc": inv_soc, "batteryVoltage": number(inv["Batt2"][0][0]) / 1000,
        "batteryCurrent": amps, "batteryPower": power,
        "batteryChargingPower": max(0, power), "batteryDischargingPower": max(0, -power),
        "bmsCommunicationStatus": "Connected" if inv.get("BMSFlg") == 1 else None,
        "ratedPower": 15, "totalEmsCapacity": ah,
        **energy_values(inv),
    }
    for i, w in enumerate(watts):
        inverter[f"pv{i+1}Power"] = w
        inverter[f"pv{i+1}Voltage"] = number(pv[0][i]) / 10
        inverter[f"pv{i+1}Current"] = number(pv[1][i]) / 10
    for i in range(3):
        for name, source in (("acGrid", grid), ("acBackup", ac)):
            inverter[f"{name}CurrentL{i+1}"] = number(source[1][i]) / 10
            inverter[f"{name}PowerL{i+1}"] = number(source[4][i])
            if i:
                inverter[f"{name}VoltageL{i+1}"] = number(source[0][i]) / 10
    if inv.get("warn") == 0:
        inverter["warnCount"] = 0
    if inv.get("Temp") and inv["Temp"][0]:
        inverter["tempMax"] = max(number(t) for t in inv["Temp"][0]) / 10
    battery = {
        "voltage": v, "current": a, "power": round(v * a, 2), "soc": soc,
        "soh": number(bat["BatsocList"][0][1]) / 10,
        "chargingState": "Charging" if a > 0 else "Discharging" if a < 0 else "Idle",
        "capacity": ah, "ratedEnergy": 15, "remainingEnergy": round(15 * soc / 100, 2),
        "emsSocAvg": inv_soc, "cellCount": 16,
        "connectedInverterSn": binding["inverter"],
        "bmsCommunicationStatus": inverter["bmsCommunicationStatus"],
        "tempMax": number(bat["Templist"][0][0]) / 10,
        "tempMin": number(bat["Templist"][0][1]) / 10,
    }
    if bat.get("BBwarn") == 0:
        battery["warnCount"] = 0
    if bat.get("BMaxMin"):
        maximum, minimum = map(number, bat["BMaxMin"][0][:2])
        battery.update(maxCellVoltage=maximum, minCellVoltage=minimum,
                       dvCells=maximum - minimum,
                       maxCellVoltageNum=number(bat["BMaxMin"][1][0]) + 1,
                       minCellVoltageNum=number(bat["BMaxMin"][1][1]) + 1)
    return {binding["inverter"]: inverter, binding["battery"]: battery}, min(stamps)
