# Print Desk

[Installation and settings](../docs/print-desk.md#deployment) · [History and privacy](../docs/print-desk.md#privacy-and-storage) · [VPN AirPrint profile](../docs/vpn.md#add-an-airprint-destination-on-iphone-or-ipad) · [Project overview](../README.md)

Print Desk is a read-only Python dashboard for the M2026. A [background monitor](monitor.py) reads the Pi’s IPP queue and status JSON, [SQLite](storage.py) keeps the last device snapshot and job history, and the [web service](web.py) serves the dashboard and API.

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

See [deployment](../docs/print-desk.md#deployment) for the portable build and runtime configuration. Inter is distributed under the [SIL Open Font License](static/Inter-OFL.txt).

## Read-only API

| Method and path | Result |
| --- | --- |
| `GET /api/overview?period=12m` | Connection, last reading, active jobs, recent jobs and statistics. Also accepts `7d` and `30d`. |
| `GET /api/jobs` | 20 entries per page. Filters are `q`, `kind`, `state`, `source` and `page`. |
| `GET /api/jobs.csv` | All entries matching the filters, in a consistent database snapshot. |
| `GET /airprint.mobileconfig` | Configured AirPrint destination for the WireGuard print relay, if enabled. |
| `GET /healthz` | Web service and polling loop health, independent of printer power. |
| `POST /api/refresh` | Requests an early poll. Requires the `X-Print-Desk` header with value `refresh`. |
