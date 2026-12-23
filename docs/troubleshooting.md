# Troubleshooting Felicity Solar Local

If FSolar and a dashboard disagree, compare the sources before deleting the
integration or changing equipment settings. This integration keeps the existing
`felicity_solar` account entry and entity identifiers.

## Local setup fails

- Confirm that the account has exactly one supported inverter and one battery
  and that both were discovered together in FSolar. For the first pairing,
  Home Assistant needs the collector identifier from discovery.
- Use the Wi-Fi logger's private IPv4 address. A Bluetooth advertisement or
  a successful ping alone cannot establish that the logger returns both
  device records on TCP 53970. Check routing between Home Assistant and the
  logger, especially if the Wi-Fi network isolates clients.
- Check the logger clock and the Home Assistant time zone. A delayed or
  incomplete pair is rejected. See [freshness checks](monitoring.md#timing-and-recovery).
- If the address has changed, update **Wi-Fi logger IPv4 address** in
  **Configure**. Clear it to return to cloud-only operation.

## Local readings stop

In **Developer Tools → States**, inspect `telemetry_source` on the inverter's
**PV Total Power** and the battery's **State of Charge**. With a logger
address configured, `cloud` indicates fallback. Check the two sensors separately.
A pack may still be unavailable when the inverter reconnects. The default
battery HTTP read happens every five minutes and old snapshots are rejected
during fallback. If an individual diagnostic stays unknown while power and
charge update locally, check [local coverage](../README.md#what-is-available-locally).

## Compare the same device and measurement

1. Open the inverter's **Real-time Data** view in FSolar. A plant overview or
   historical snapshot can update at a different rate.
2. Read the corresponding inverter entities in Home Assistant Developer Tools.
   Compare PV total power, AC output, battery power/SOC and daily energy counters.
3. Check units. Inverter powers are in W. Divide by 1000 to display kW. Daily energy counters are kWh.
4. Inspect the dashboard's entity references and any templates. Compare source
   entities before attributing a difference to rendering or a template.

In cloud mode, separate battery packs use authenticated HTTP snapshots every five minutes by
default. Their values and timestamps can legitimately differ from the inverter's
live values. Battery SOC and remaining energy should be interpreted with their
source and sampling time in mind.

## Distinguish changing data from current data

Home Assistant's `last_updated` can differ from the device measurement time. Unchanged
values may retain an older timestamp, and an old queued frame can change an
entity when it is finally consumed. A moving dashboard alone does not prove
that the stream is current.

In versions before 2.0.5, incoming pushes could queue behind the command interval.
Reconnecting cleared that queue temporarily. Version 2.0.5 consumes incoming
messages continuously, independently of the command schedule.

## Capture an intermittent gap

From the integration menu in **Settings → Devices & services**, enable debug
logging for the duration of the observation, then stop it and download the log.
To focus on transport events, run this action in Developer Tools. Omit the
local coordinator line if you use cloud-only mode.

```yaml
action: logger.set_level
data:
  custom_components.felicity_solar.local_coordinator: debug
  custom_components.felicity_solar.realtime: debug
```

Record the observation time, inverter availability and values, FSolar's live
view, and relevant Internet/connectivity measurements. If the integration becomes
unavailable while FSolar still shows data, check whether those values are from
live messages or historical cloud uploads. Historical data during a gap proves
cloud uploads continued. The reason for a live interruption may still be unclear.

Transport logs include delayed-response retries and disconnect tracebacks. They
do not intentionally log telemetry payloads or account credentials. Review any
downloaded logs before sharing them, since other integration modules can include
account or device details. Remove addresses, serial numbers, tokens and account details
before posting an issue. Restore the transport loggers to their inherited
levels after the capture.

```yaml
action: logger.set_level
data:
  custom_components.felicity_solar.local_coordinator: notset
  custom_components.felicity_solar.realtime: notset
```

## Install the fix while preserving configuration

Back up `/config/custom_components/felicity_solar`, install the release using HACS
or the release ZIP, and restart Home Assistant so the Python modules reload.
Keep the account entry, then compare the live source and HA again for several
minutes. Check that the integration is loaded and that normal automation states
have been restored. A restart interrupts Home Assistant while it boots.

The integration does not rewrite dashboards or old recorded statistics.
