# Print Desk on a home server

[All guides](README.md) · [VPN access](vpn.md) · [API and development](../desk/README.md)

Print Desk is an optional read-only dashboard. It runs on a separate home server and keeps your history available when the Pi is off. Phones and laptops on home Wi-Fi still print directly to the Pi.

![Print Desk showing a ready M2026, remaining toner, monthly print activity and lifetime usage](img/print-desk.png)

*The dashboard above is running with sample jobs and simulated printer readings.*

| Page | What you can do |
| --- | --- |
| **Overview** · `/` | Check the last reading, active jobs and printing trends. |
| **Jobs** · `/jobs` | Search, filter and export job metadata to CSV. |
| **Device** · `/device` | Inspect toner, service counters, power settings and firmware. Download a [VPN AirPrint profile](vpn.md#add-an-airprint-destination-on-iphone-or-ipad) if enabled. |

## Deployment

Print Desk needs Python 3.11 or newer, time zone data and a writable private storage directory. A service manager or container runtime supplies the environment. The dashboard never reads the Pi builder's `.env`. It has no built-in authentication. Keep the listener private, terminate HTTPS on a trusted reverse proxy and restrict access to authorized clients.

### Try it locally

Run from the root of the checkout on a computer that can reach the Pi. Substitute the Pi’s LAN address if the computer cannot resolve `m2026.local`.

```sh
PRINTER_HOST=m2026.local DESK_DIR=.cache/print-desk python3 -m desk
```

Open [the dashboard](http://127.0.0.1:8080/) on that computer. Check the last reading on **Device** to verify connectivity. The [health endpoint](http://127.0.0.1:8080/healthz) reports whether the service is running even when the printer is offline. Press Ctrl-C to stop.

### Install the service

Build a portable Python application from the repository root.

```sh
python3 -m desk.package
```

Copy `dist/print-desk.pyz` to the home server and compare its SHA-256 with the value printed by the packager. The archive contains the application, IPP client, assets and licenses. Supply the runtime settings below through your service manager or container. Give an unprivileged user access to the data directory and start the service as that user.

```sh
python3 -IB /path/to/print-desk.pyz
```

Publish the dashboard under a private DNS name through your HTTPS reverse proxy. Set that same name as [`DASHBOARD_HOST` on the Pi](setup.md#optional-settings) to point **Show Printer Web Page** at it. If you also want remote printing, follow the [VPN relay guide](vpn.md). The web service itself does not forward print jobs.

### Service variables

| Environment variable | Purpose |
| --- | --- |
| `PRINTER_HOST` | CUPS and status endpoint on the Pi. Defaults to `m2026.local`. An IPv4 address and an optional port work too. |
| `DESK_TIMEZONE` | IANA time zone for job dates and chart boundaries. Defaults to `UTC`. |
| `DESK_DIR` | Persistent directory for `printer.sqlite`. Defaults to `/data`. Back it up separately. |
| `BIND` and `PORT` | HTTP bind address and port. Defaults to `127.0.0.1` and `8080`. |
| `RELEASE` | Build identifier returned by `/healthz`. Defaults to `development`. |
| `AIRPRINT_RELAY_IP` and `AIRPRINT_PROFILE_ID` | Optional private IPv4 address of the VPN listener on port 631 and a stable reverse DNS identifier such as `test.example.desk.vpn`. Set both to enable the download. |
| `AIRPRINT_PROFILE_UUID` and `AIRPRINT_PAYLOAD_UUID` | Optional pair of existing profile UUIDs. New deployments derive stable UUIDs from the identifier. Keep these identities unchanged when moving a relay. |

Without the relay options the profile route returns 404 and the Device tab hides the download. The server builds the profile from its startup configuration. HTTP headers and query strings cannot change the destination.

## What the numbers mean

- **Lifetime usage** comes from the Samsung. It covers documents and built-in reports, including prints made before the home server was installed.
- **Print activity** counts recorded print jobs by submission date in the configured time zone. Pages count the impressions that CUPS reports for completed jobs, falling back to sheets on this simplex printer. Queue completion alone cannot prove paper delivery. Printer commands are listed in history and excluded from print totals.
- **Job history** shows the source, queue number, format, size, timestamps, state, reported pages and available failure reason. Search a number or format, filter by state, type and source, then export the matching rows to CSV. Dates in the export include the local UTC offset. A job that disappears mid-print is marked unknown until another observation resolves it.
- **Device** shows toner, cartridge usage, service counters, power settings, faults and firmware. A saved reading stays available with a timestamp when the printer disconnects. Toner is a printer estimate. Part counters compare usage to a rated interval.
- **USB job slots occupied** appears only while the Pi supplies a current [printer job table](usb.md#usb-job-table). This number can include finished jobs. The dashboard neither saves the count nor imports printer identifiers into job history.

The reader uses [IPP Get-Jobs](https://www.rfc-editor.org/rfc/rfc8011.html#section-4.2.6) and the printer Pi's status JSON. It never submits jobs or sends USB commands. A single poller runs every 15 seconds, every 4 seconds with active jobs, and every 30 seconds when the printer Pi is unreachable. The browser refreshes every 10 seconds while visible. The Refresh button requests another poll. The status reader and queue reader recover independently.

Only jobs still present on the server when polled can be collected. The Zero discards finished documents and keeps a limited [CUPS history](https://www.cups.org/doc/man-cupsd.conf.html) for one hour. Gaps can occur during long outages, early eviction, or if documents bypass the queue. Direct USB jobs sent from a Mac require an explicit import. Historical counter totals cannot reconstruct a job list.

## Privacy and storage

The app requests a fixed list of job attributes, with no titles, account names, file paths or client addresses. It uses the CUPS job UUID internally for deduplication where available, with a fallback of source, queue number and creation time. The device record excludes printer and cartridge serial numbers. The API and CSV omit UUIDs. The database retains job metadata until an administrator removes it. It keeps one last-known device snapshot. Treat this metadata and CSV files as private.

## Optional Mac history import

Run `lpstat -p` to identify the local USB queue. Set `MAC_PRINTER_QUEUE` to that name and `HOME_SERVER_SSH` to an SSH destination you administer. The example assumes a container named `print-desk`. Queue selection can also use `--queue NAME`. Only metadata still available to the Mac can be imported. Rerunning the import updates previously seen jobs in place.

```sh
python3 -m desk mac-jobs --queue "$MAC_PRINTER_QUEUE" | ssh "$HOME_SERVER_SSH" \
  'sudo -n docker exec -i print-desk python -IB /print-desk.pyz import-mac'
```
