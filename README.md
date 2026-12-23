# Felicity Solar Local

Monitor a Felicity Solar inverter and battery in Home Assistant over your
local network. With a compatible Wi-Fi logger, Home Assistant can keep showing
solar generation, grid power, load and battery charge when FSolar stops updating.

**[Version 2.1.0](https://github.com/abeaudat/felicity-solar-websocket/releases/tag/2.1.0)**
adds optional local monitoring to **Felicity Solar WebSocket**.
The integration name has changed. The GitHub URL, `felicity_solar` domain,
entity IDs and existing history stay the same.

[Installation](#installation) · [Enable local monitoring](#enable-local-monitoring) ·
[How it works](docs/monitoring.md) · [Troubleshooting](docs/troubleshooting.md) ·
[Changelog](CHANGELOG.md)

## Which mode should I use?

| | Local with automatic FSolar fallback | FSolar only (default) |
| --- | --- | --- |
| Best for | One supported inverter and battery on the same Wi-Fi logger | Other setups and existing installations |
| Inverter | Direct TCP reads every 5–10 seconds | FSolar WebSocket, 5-second command interval by default |
| Separate battery | Read with the inverter in the same session | HTTP every 5 minutes by default |
| Internet outage | Local readings continue if the logger is reachable | Cloud readings require Internet access |
| After a restart | Stored pairing allows offline startup | Online account discovery |
| Configuration | Enter the logger's private IPv4 address | Leave the address blank |

**Initial setup requires a Shine / FSolar account.** Home Assistant uses it to
discover the devices and verify the first local pairing. Local monitoring is
read-only and runs over the home network. No Bluetooth adapter, phone or
Bluetooth proxy is involved.

### Tested local hardware

| Device | Model | Profile |
| --- | --- | --- |
| Inverter | **IVGM15KLP3G1** | 15 kW, type 84, subtype 1052 |
| Battery | **FLA48300TG2** | 300 Ah, 15 kWh, type 112 |

The account must list only the supported inverter and battery, and the
logger must return both records in one response. Multiple inverters, multiple packs and other
hardware profiles are outside the tested scope. Keep FSolar mode for those
installations. See [hardware and test history](docs/monitoring.md#validation).

## Installation

Requires Home Assistant **2026.9.4 or later**. Back up your Home Assistant
configuration before replacing an existing custom integration.

**Upgrading from Felicity Solar WebSocket?** Update the existing HACS
installation and restart Home Assistant once. Keep your existing account
entry. Your dashboards, automations and Energy configuration continue to use
the same entities. Monitoring stays in cloud mode until you add a local address.

### HACS

1. In HACS, open **Custom repositories** and add
   `https://github.com/abeaudat/felicity-solar-websocket` as **Integration**.
2. Download **Felicity Solar Local** and restart Home Assistant.
3. For a new installation, go to **Settings → Devices & services → Add integration**.
   Search for **Felicity Solar Local** and sign in with your Shine / FSolar account.
4. Wait for both devices to appear before enabling local monitoring.

### Manual installation

Download **felicity_solar.zip** from the
[latest release](https://github.com/abeaudat/felicity-solar-websocket/releases/latest).
Extract it into `/config/custom_components/felicity_solar/` so that
`manifest.json` sits directly in that folder. Restart Home Assistant, then
follow steps 3 and 4 above if this is your first installation.

This fork shares its domain with the original and Smilebob integrations.
Use one installation and one HACS repository for that domain. If you are
migrating from an older fork, review [power units](docs/monitoring.md#power-and-energy)
before changing templates.

## Enable local monitoring

1. Find the **Wi-Fi logger's IPv4 address** in your router's client list.
   A DHCP reservation helps keep it stable. Home Assistant must be able to
   reach the logger on **TCP port 53970** within the private network.
2. Go to **Settings → Devices & services → Felicity Solar Local → Configure**.
3. Enter the address under **Wi-Fi logger IPv4 address (optional)**. Enter
   only the IP, without a scheme or port. Start with the **5-second** interval.
   Keep battery HTTP polling enabled if you want separate battery readings
   during cloud fallback.
4. Save. Home Assistant checks both serial numbers, the measurement timestamps
   and the supported device profile before it stores the pairing.

To return to FSolar only, clear the address and save. To move the logger to
a new IP, replace the address and save to validate the devices again.

## Check the active source

Open **Developer Tools → States**. Inspect **PV Total Power** on the inverter
and **State of Charge** on the battery. Both should report
`telemetry_source: local` while the logger is providing fresh measurements.

| What you see | What it means |
| --- | --- |
| `local` | A validated reading arrived directly from the Wi-Fi logger. |
| `cloud` | FSolar supplied the reading, either in cloud-only mode or during fallback. |
| `unavailable` | The device has no usable current reading. |
| `unknown` on an individual sensor | The active source may omit this measurement. |

If local readings expire after 20 seconds, Home Assistant tries FSolar and
continues checking the logger. It returns to local monitoring as soon as both
devices provide fresh data. The inverter and battery can recover independently
on FSolar. See [timing and recovery](docs/monitoring.md#timing-and-recovery).

## What is available locally?

- **Power** in W for total PV, individual PV inputs, grid, backup output,
  and battery charging and discharging.
- **Battery** state of charge, state of health, estimated remaining energy,
  voltage, current, temperature and cell voltage extremes when provided.
- **Energy** in kWh for generation, load, grid imports and exports, and
  battery charge and discharge across daily, monthly, yearly and lifetime periods.

A recovered daily total can include energy generated during an outage.
The integration does not reconstruct missing points on historical charts.
Individual cell voltages, detailed alarm information, Wi-Fi signal and cloud
settings may be unavailable in local mode. Local monitoring sends no commands
to change inverter or battery settings.

For connection errors or unexpected values, start with the
[troubleshooting guide](docs/troubleshooting.md). For protocol details and
test instructions, see [monitoring and validation](docs/monitoring.md).

## Credits and license

This project is a fork of [Smilebob Edition](https://github.com/smilebob/felicity_solar_hacs),
based on [Matheus Trindade's integration](https://github.com/matheustavarestrindade/felicity_solar_hacs).
Thanks to Matheus Trindade, Pierre / Smilebob, Fábio Matavelli and the original
contributors. Distributed under the [MIT license](LICENSE).
