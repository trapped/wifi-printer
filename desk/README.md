# Print Desk

The home server hosts this read-only dashboard. It retains history while the printer Pi is off and shows when readings were last taken. Open `/` for an overview, `/jobs` for job history or `/device` for supplies and settings. Printing from a Mac or phone on the LAN still goes directly to the Pi.

On a VPN deployment, the **Device** tab can offer a removable [AirPrint profile](airprint.py) for Apple devices that cannot browse the private DNS zone. The unsigned profile carries a single [Apple AirPrint payload](https://github.com/apple/device-management/blob/release/mdm/profiles/com.apple.airprint.yaml) with the relay IP and queue path. It contains no certificates, VPN keys, account information or device management settings. Review the destination before installation and keep WireGuard connected when using that printer entry.

## What the numbers mean

- **Lifetime usage** comes from the Samsung. It covers documents and built-in reports, including prints made before the home server was installed.
- **Print activity** counts recorded print jobs by submission date in the configured time zone. Pages count the impressions that CUPS reports for completed jobs, falling back to sheets on this simplex printer. Queue completion alone cannot prove paper delivery. Printer commands are listed in history and excluded from print totals.
- **Job history** shows the source, queue number, format, size, timestamps, state, reported pages and available failure reason. Search a number or format, filter by state, type and source, then export the matching rows to CSV. Dates in the export include the local UTC offset. A job that disappears mid-print is marked unknown until another observation resolves it.
- **Device** shows toner, cartridge usage, service counters, power settings, faults and firmware. A saved reading stays available with a timestamp when the printer disconnects. Toner is a printer estimate. Part counters compare usage to a rated interval.
- **USB job slots occupied** appears only while the Pi supplies a current [printer job table](../docs/usb.md#usb-job-table). This number can include finished jobs. The dashboard neither saves the count nor imports printer identifiers into job history.

The reader uses [IPP Get-Jobs](https://www.rfc-editor.org/rfc/rfc8011.html#section-4.2.6) and the printer Pi's status JSON. It never submits jobs or sends USB commands. A single poller runs every 15 seconds, every 4 seconds with active jobs, and every 30 seconds when the printer Pi is unreachable. The browser refreshes every 10 seconds while visible. The Refresh button requests another poll. The status reader and queue reader recover independently.

Only jobs still present on the server when polled can be collected. The Zero discards finished documents and keeps a limited [CUPS history](https://www.cups.org/doc/man-cupsd.conf.html) for one hour. Gaps can occur during long outages, early eviction, or if documents bypass the queue. Direct USB jobs sent from a Mac require an explicit import. Historical counter totals cannot reconstruct a job list.

## Privacy and storage

The app requests a fixed list of job attributes, with no titles, account names, file paths or client addresses. It uses the CUPS job UUID internally for deduplication where available, with a fallback of source, queue number and creation time. The device record excludes printer and cartridge serial numbers. The API and CSV omit UUIDs. The database retains job metadata until an administrator removes it. It keeps one last-known device snapshot. Treat this metadata and CSV files as private.

## Deployment

Print Desk needs Python 3.11 or newer, time zone data and a writable private storage directory. A service manager or container runtime supplies the environment. The dashboard never reads the Pi builder's `.env`. It has no built-in authentication. Keep the listener private, terminate HTTPS on a trusted reverse proxy and restrict access to authorized clients.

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

For a separate home server, publish the dashboard DNS name over HTTPS and set that same name as `DASHBOARD_HOST` on the printer Pi. To print through WireGuard, bind a TCP relay only to the VPN interface and forward its port 631 to the Pi's CUPS port. Configure the profile with the listener's private address. On the Mac, use `bash tests/wireguard.sh` from the repository root with `DASHBOARD_HOST` and the expected `AIRPRINT_RELAY_IP` in `.env` to check this path without submitting a job.

## Local development

Use Python 3.11 or newer with time zone data. Start from the root of this repository.

```sh
DESK_DIR=.cache/print-desk PORT=8080 python3 -m desk
python3 -m unittest discover -s desk/tests -v
CHROMIUM_BIN='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' \
  uv run --no-project --with playwright python3 -m desk.tests.browser
python3 -m desk.package
```

Open [the local dashboard](http://127.0.0.1:8080/). The browser test uses synthetic jobs, a temporary database and a loopback listener. It never sends print jobs.

The deterministic `dist/print-desk.pyz` contains the listed sources, IPP client, assets and licenses. Check the SHA-256 printed by the packager before installing the file. Start it with `python3 -IB /path/to/print-desk.pyz` under an unprivileged user. The deployment supplies runtime settings separately, so the same build can serve different networks. Inter is distributed under the [SIL Open Font License](static/Inter-OFL.txt).

## Read-only API

| Method and path | Result |
| --- | --- |
| `GET /api/overview?period=12m` | Connection, last reading, active jobs, recent jobs and statistics. Also accepts `7d` and `30d`. |
| `GET /api/jobs` | 20 entries per page. Filters are `q`, `kind`, `state`, `source` and `page`. |
| `GET /api/jobs.csv` | All entries matching the filters, in a consistent database snapshot. |
| `GET /airprint.mobileconfig` | Configured AirPrint destination for the WireGuard print relay, if enabled. |
| `GET /healthz` | Web service and polling loop health, independent of printer power. |
| `POST /api/refresh` | Requests an early poll. Requires the `X-Print-Desk` header with value `refresh`. |

## Optional Mac history import

Run `lpstat -p` to identify the local USB queue. Set `MAC_PRINTER_QUEUE` to that name and `HOME_SERVER_SSH` to an SSH destination you administer. The example assumes a container named `print-desk`. Queue selection can also use `--queue NAME`. Only metadata still available to the Mac can be imported. Rerunning the import updates previously seen jobs in place.

```sh
python3 -m desk mac-jobs --queue "$MAC_PRINTER_QUEUE" | ssh "$HOME_SERVER_SSH" \
  'sudo -n docker exec -i print-desk python -IB /print-desk.pyz import-mac'
```
