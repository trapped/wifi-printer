"""Private, read-only print history. The browser never talks to CUPS directly."""

import csv
import io
import json
import mimetypes
import os
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qsl, urlsplit

STATIC = files("desk") / "static"
PROFILE = "airprint.mobileconfig"
PROFILE_TYPE = "application/x-apple-aspen-config"
ASSETS = (
    "index.html",
    "desk.css",
    "desk.js",
    "printer.svg",
    "icon.svg",
    "inter.woff2",
    "Inter-OFL.txt",
)
ROUTES = ("/", "/jobs", "/device")
CSP = "default-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'"
REVISION = os.getenv("RELEASE", "development")


def export(archive, params):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Source",
            "Job",
            "Submitted (local)",
            "Format",
            "State",
            "Pages",
            "KiB",
            "Started (local)",
            "Finished (local)",
        ]
    )
    # One transaction keeps row positions stable if new jobs arrive mid-export.
    for row in archive.jobs({**params, "page": "1"}, limit=-1)["items"]:
        writer.writerow(
            [
                row["source"],
                row["job_id"],
                archive.iso(row["created"]),
                row["format"],
                row["state"],
                row["pages"],
                row["kib"],
                archive.iso(row["started"]),
                archive.iso(row["finished"]),
            ]
        )
    return output.getvalue().encode("utf-8-sig")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, monitor, profile=None):
        self.monitor = monitor
        self.archive = monitor.archive
        self.profile = profile
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "PrintDesk"
    sys_version = ""
    timeout = 8

    def log_message(self, *args):
        # Do not log searches, job numbers or browser addresses.
        pass

    def send(self, status, data, mime="application/json", download=False):
        if not isinstance(data, bytes):
            data = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header(
            "Content-Type",
            mime
            if mime.startswith("font/") or mime == PROFILE_TYPE
            else mime + "; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if download:
            self.send_header(
                "Content-Disposition", 'attachment; filename="printer-jobs.csv"'
            )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_GET(self):
        try:
            self.serve()
        except (BrokenPipeError, ConnectionResetError):
            return
        except ValueError:
            self.send(400, {"error": "Invalid request"})
        except (OSError, sqlite3.Error):
            self.send(500, {"error": "Printer history unavailable"})

    do_HEAD = do_GET

    def serve(self):
        url = urlsplit(self.path)
        if len(self.path) > 1024:
            raise ValueError()
        path = url.path
        params = dict(parse_qsl(url.query, max_num_fields=12))
        desk = self.server.monitor
        archive = self.server.archive
        if path == "/healthz":
            ok = time.monotonic() - desk.last_run < 120
            self.send(200 if ok else 503, {"ok": ok, "release": REVISION})
        elif path == "/api/overview":
            view = desk.view()
            if time.monotonic() - desk.last_run >= 90:
                view.update(queue_online=False, sensor=None, contact="unreachable")
            self.send(
                200,
                {
                    "connection": view,
                    "zone": str(archive.zone),
                    "airprint_relay": self.server.profile.address
                    if self.server.profile
                    else None,
                    "stats": archive.stats(
                        params.get("period", "7d"), int(time.time())
                    ),
                    "recent": archive.jobs({"kind": "print"}, limit=5),
                    "active": archive.jobs(
                        {"kind": "print", "source": "pi", "state": "active"}, limit=5
                    ),
                },
            )
        elif path == "/api/jobs":
            self.send(200, archive.jobs(params))
        elif path == "/api/jobs.csv":
            self.send(200, export(archive, params), "text/csv", True)
        elif path == "/" + PROFILE and self.server.profile:
            # Only the startup configuration chooses the destination.
            self.send(200, self.server.profile.data, PROFILE_TYPE)
        elif path in ROUTES or path in ("/" + f for f in ASSETS):
            name = "index.html" if path in ROUTES else path[1:]
            mime = mimetypes.guess_type(name)[0]
            self.send(
                200, (STATIC / name).read_bytes(), mime or "application/octet-stream"
            )
        else:
            self.send(404, {"error": "Not found"})

    def do_POST(self):
        if self.path != "/api/refresh" or self.headers.get("X-Print-Desk") != "refresh":
            return self.send(403, {"error": "Not allowed"})
        self.server.monitor.refresh()
        self.send(202, {"requested": True})
