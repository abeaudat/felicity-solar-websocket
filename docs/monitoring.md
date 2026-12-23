# How Felicity Solar Local reads your devices

[Setup and compatibility](../README.md) · [Troubleshooting](troubleshooting.md)

## Pairing and startup

The first account setup uses Shine / FSolar for authentication and discovery.
When you supply a private IPv4 address, Home Assistant connects to the Wi-Fi
logger on TCP 53970 and requests both device records. A successful response
must contain one IVGM inverter (type 84, subtype 1052) and one FLA battery
(type 112, 300 Ah). The integration checks the two serial numbers against the
devices already associated with the account and requires a known collector.

The entry stores the address, device identifiers, inverter model and collector.
Subsequent local starts can use that pairing without online discovery. Changing
the address triggers a new check. Clearing it removes the local pairing and
restores normal cloud discovery. The same Home Assistant entities serve both modes.

Only private IPv4 addresses in `10.0.0.0/8`, `172.16.0.0/12` and
`192.168.0.0/16` are accepted. The logger protocol uses plain TCP on the LAN.
Keep the port private. The integration sends a read request and a response
acknowledgement. It sends no account credentials or equipment settings to the logger.

## Timing and recovery

| Condition | Behavior |
| --- | --- |
| Fresh local pair | Publish both devices. Wait 5–10 seconds before the next read, depending on the configured interval. |
| One read fails | Keep the last valid measurements only until their original freshness deadline. |
| No valid pair at startup or local measurements expire | Try FSolar. Continue polling the local logger. |
| Only one cloud device responds | Publish that device independently. Expired data on the other device remains unavailable. |
| Local pair recovers | Publish the pair and stop the fallback WebSocket and HTTP tasks. |
| Home Assistant unloads the entry | Cancel the reader, pending expirations and active cloud tasks. |

A local request has a 5-second timeout. The logger supplies wall-clock timestamps
without a UTC offset. Home Assistant interprets them in its configured time zone.
The two records must be within 10 seconds of each other. The older record
sets the 20-second expiry deadline. A clock more than 5 seconds ahead is rejected.
Repeating a timestamp cannot keep an old sample alive.

During fallback the inverter needs a complete, dated power snapshot with a
state-of-charge value. Its freshness window is 20 seconds. A separate battery
uses the optional five-minute HTTP polling interval and a 90-second grace period.
A successful HTTP response can contain old values, so the integration checks the
measurement timestamp before making the battery available. The battery HTTP
option has no effect on local sampling.

While the sensors are available, `telemetry_source` on **PV Power**,
**PV Total Power**, **Battery SOC** and the battery's **State of Charge**
identifies the source. Check both devices when diagnosing fallback.

## Power and energy

| Local measurement | How it is reported |
| --- | --- |
| PV power | Sum of four PV inputs in W. Each input also has its own value. |
| Grid and backup output | Separate active power readings from the inverter in W. Backup output may cover only part of a home's load. |
| Battery power | The inverter's battery current determines the sign when nonzero. Positive indicates charging. Dedicated charge and discharge sensors report positive magnitudes. |
| Battery pack | Pack voltage multiplied by current gives pack power. This can differ from the inverter's own measurement. |
| Remaining energy | An estimate based on the tested 15 kWh rated capacity and reported state of charge. |
| Energy counters | PV, load, grid import, grid export, charge and discharge. The logger reports tenths of a kWh for lifetime, day, month and year. |

The local coordinator checks counters against the preceding reading, including
when switching sources. It suppresses backward steps within the same calendar
period. Daily, monthly and yearly counters can reset at the corresponding
boundary in Home Assistant's time zone. This guard is held in memory for the
current session. Missing readings do not generate artificial zeroes in the
local energy counters. History remains unchanged.

Some older forks reported kW under a W label. Here 0.56 kW is reported as
560 W. Review templates that previously compensated for the scale. Convert to
kW exactly once if your card expects kW.

## FSolar transport

In cloud-only mode the integration discovers devices, fetches their metadata
and uses the same inverter WebSocket as the portal's **Real-time Data** view.
The endpoint is `wss://shine-api.felicitysolar.com/socket/energy-flow/{deviceSn}`.
The client sends a read command using the device and collector serial numbers.
It processes incoming snapshots continuously, including extra pushes between
commands. Commands default to 5 seconds and can be configured from 2 to 60 seconds.

A missing response triggers a retry on the same socket after 10 seconds or
the configured interval, whichever is longer. Invalid frames and retries do
not extend the 20-second telemetry deadline. Reconnect delays are capped at
60 seconds. The client answers server pings and closes its session on unload.
The inverter has no HTTP fallback.

By default, separate battery packs use authenticated HTTP snapshots from
`/device/get_device_snapshot` every 300 seconds. In cloud-only mode you can
disable that option to use a separate pack's WebSocket if supported. The tested
FLA pack did not respond to its own WebSocket. Keep HTTP enabled for this
pack if you want cloud battery readings during a LAN outage.

The local coordinator does not load cloud settings or detailed alarm lists.
Controls that require those settings may therefore be absent. Cloud operations
such as historical queries still require an Internet connection and appropriate
account permissions. Monitoring never changes electrical settings automatically.

## Validation

### Local monitoring in 2.1.0

The local reader was checked on Home Assistant **2026.12.3** with an
IVGM15KLP3G1 inverter and a FLA48300TG2 battery on a shared Wi-Fi logger.
During a cloud telemetry gap, both devices reported the local source. Live
power changed across successive reads, and the daily PV total matched the
change in the lifetime counter since midnight. Six dashboard views across
desktop, tablet and phone displayed the monitored values. The existing
entity registry and Energy configuration were preserved.

These observations cover one installation over a short period. Cloud fallback
and recovery, offline startup, discharge direction and midnight rollover were
tested with simulated inputs. The live check did not exercise a nonzero grid
import, a forced network outage or equipment controls.

### Run the tests

From the repository root, with Python 3.14 installed, run

```sh
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

The 43 tests in 2.1.0 use the Home Assistant 2026.9.4 framework, local TCP and WebSocket
servers and synthetic device records. They need no FSolar credentials or hardware.

### Earlier cloud tests and firmware records

The following installation was tested on **2026-10-03**, running integration
**2.0.3** on **Home Assistant 2026.9.4**. The 26 automated tests at that time also passed against
the real Home Assistant 2026.9.4 framework on Python 3.14.

Connection recovery was retested with the same installation on **2026-10-04**
using **2.0.4**. That release included **28 passing tests**, including a
lost response recovered on the existing socket and stale detection during a
continuous stream of unrelated frames.

The continuous-reception fix was deployed and checked on **2026-10-21** with
**Home Assistant 2026.10.2**, before its publication as **2.0.5**. During an
approximately three-minute comparison, all 86 Home Assistant samples agreed
with FSolar on battery SOC and daily energy counters, with no unavailable
samples or growing delay. This is a bounded live check, not an endurance test.

The repository audit on **2026-10-26** compared every installed component file
with the published 2.0.4 source and the local working tree. The outstanding
runtime change was `realtime.py`. Its regression test is included in 2.0.5.
The October 7 outage investigation added diagnostic logging and local capture
helpers, without another integration-code patch. See
[troubleshooting](troubleshooting.md) for the reusable diagnostic procedure.
The **29-test** suite at that time passed against the Home Assistant 2026.9.4
framework on Python 3.14, including the pushed-frame regression test.

| Device | Model | Rating reported by FSolar | Telemetry verified in Home Assistant |
| --- | --- | --- | --- |
| Inverter | Felicity Solar **IVGM15KLP3G1** | 15 kW | WebSocket reads at approximately 5-second intervals, with TLS verification enabled |
| Separate battery pack | Felicity Solar **FLA48300TG2** | 300 Ah, 15 kWh reported by the battery API | Authenticated HTTP snapshots at approximately 5-minute intervals, including BMS SOC and remaining energy |

Version values below were read directly from the **Shine / FSolar device detail
pages** on the same date. Field names match the portal's labels. Hardware and
firmware versions are listed separately.

**IVGM15KLP3G1 inverter**

| FSolar version field | Tested value |
| --- | --- |
| Master Version | `128` |
| Slave Version | `123` |
| Comm Version | `308.06.005` |
| Hardware Version | `261` |
| Firmware Version | `100` |

**FLA48300TG2 battery pack**

| FSolar version field | Tested value |
| --- | --- |
| Master Version | `524` |
| IAP Version | `8` |
| Sub Version | `0` |

The battery did not answer its own energy-flow WebSocket, including when tested
without the inverter connection. The default HTTP battery reads restore its BMS
entities and battery-based dashboard estimates. These entities remain unavailable
in WebSocket-only mode. The inverter continues to use WebSocket independently.
