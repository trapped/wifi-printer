"""Serve Print Desk or transfer an explicitly selected Mac printer's metadata."""

import argparse
import json
import os
import sys
import threading
from pathlib import Path

from driver import ipp

from .monitor import Monitor
from .storage import Archive, clean_device
from .web import Server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        nargs="?",
        default="serve",
        choices=["serve", "import-mac", "mac-jobs", "health"],
    )
    args = parser.parse_args()
    if args.action == "mac-jobs":
        jobs = ipp.jobs("localhost:631", queue="/printers/Old_USB")
        print(json.dumps({"jobs": jobs}))
        return
    port = int(os.environ.get("PORT", "8080"))
    if args.action == "health":
        from http.client import HTTPConnection

        conn = HTTPConnection("127.0.0.1", port, timeout=3)
        conn.request("GET", "/healthz")
        sys.exit(0 if conn.getresponse().status == 200 else 1)
    os.umask(0o077)
    data = Path(os.getenv("DESK_DIR", "/data"))
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = Archive(
        data / "printer.sqlite", os.getenv("DESK_TIMEZONE", "Europe/Paris")
    )
    if args.action == "import-mac":
        doc = json.loads(sys.stdin.buffer.read(2 * 1024 * 1024))
        if "device" in doc:
            archive.record(clean_device(doc["device"], "mac"))
        print("Mac jobs changed", archive.save_jobs(doc.get("jobs", []), "mac"))
        return
    monitor = Monitor(archive, os.environ.get("PRINTER_HOST", "lab-printer.local"))
    with Server((os.getenv("BIND", "127.0.0.1"), port), monitor) as server:
        threading.Thread(target=monitor.run, daemon=True).start()
        server.serve_forever()


if __name__ == "__main__":
    main()
