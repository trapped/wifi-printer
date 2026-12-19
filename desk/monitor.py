"""One reader per print server, independent of dashboard visitors."""

import http.client
import ipaddress
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

from driver import ipp

from .storage import ACTIVE, clean_device, integer

AVAHI = Path("/run/avahi-daemon/socket")
EXPECTED = (
    OSError,
    ValueError,
    http.client.HTTPException,
    sqlite3.Error,
    TypeError,
    OverflowError,
)


def resolve(host):
    """Containers cannot rely on multicast DNS crossing the Docker bridge."""
    ipp.host(host)
    name, _, port = host.partition(":")
    if not name.endswith(".local") or not AVAHI.is_socket():
        return host
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(6)
        sock.connect(str(AVAHI))
        sock.sendall(f"RESOLVE-HOSTNAME-IPV4 {name}\n".encode("ascii"))
        with sock.makefile("rb") as stream:
            answer = stream.readline(512).decode("ascii").split()
    if len(answer) != 5 or answer[0] != "+" or answer[3].lower() != name.lower():
        raise OSError("Printer host unavailable")
    address = ipaddress.IPv4Address(answer[4])
    if not address.is_private or address.is_loopback or address.is_unspecified:
        raise OSError("Expected a private printer address")
    return str(address) + (":" + port if port else "")


class Monitor:
    def __init__(self, archive, host):
        self.archive = archive
        self.host = ipp.host(host)
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.last_run = time.monotonic()
        self.report = {
            "host": host,
            "checked_at": None,
            "queue_at": None,
            "queue_online": False,
            "sensor": None,
            "last": archive.last(),
            "contact": "checking",
        }

    def view(self):
        with self.lock:
            return dict(self.report)

    def sync(self):
        result = self.view()
        # A local USB baseline may be imported while the Zero is still offline.
        if not result["last"]:
            result["last"] = self.archive.last()
        result.update(queue_online=False, sensor=None, contact="unreachable")
        pending = False
        try:
            target = resolve(self.host)
        except EXPECTED:
            pass
        else:
            # One failed reader must not interrupt collection by the other.
            try:
                jobs = ipp.jobs(target)
                self.archive.save_jobs(jobs)
                pending = any(job["state"] in ACTIVE for job in jobs)
                result.update(
                    queue_at=int(time.time()), queue_online=True, contact="queue-only"
                )
            except EXPECTED:
                pass
            try:
                raw = ipp.remote_snapshot(target)
                sample = clean_device(raw, "pi")
                # The Zero has no battery-backed clock. remote_snapshot
                # already validates freshness against the Pi's HTTP Date.
                if abs(sample["observed_at"] - time.time()) > 90:
                    sample["observed_at"] = int(time.time())
                if sample["connected"]:
                    result["last"] = self.archive.record(sample)
                    # Slot occupancy is transient. Never archive it or turn
                    # firmware identifiers into duplicate IPP jobs.
                    table = raw.get("usb_jobs")
                    if isinstance(table, dict) and integer(table.get("slots")) == 15:
                        used = integer(table.get("occupied"), maximum=15)
                        rows = table.get("entries")
                        if isinstance(rows, list) and used == len(rows):
                            sample["usb_slots_used"] = used
                result["sensor"] = sample
                result["contact"] = (
                    "online" if result["queue_online"] else "sensor-only"
                )
            except EXPECTED:
                pass
        result["checked_at"] = int(time.time())
        with self.lock:
            self.report = result
            self.last_run = time.monotonic()
        return 4 if pending else 15 if result["contact"] != "unreachable" else 30

    def run(self):
        while True:
            try:
                delay = self.sync()
            except EXPECTED as exc:
                # A failed loop is unhealthy until a complete poll succeeds.
                print(
                    "Printer read failed",
                    type(exc).__name__,
                    file=sys.stderr,
                    flush=True,
                )
                delay = 20
            self.event.wait(delay)
            self.event.clear()

    def refresh(self):
        # Coalesce simultaneous requests and bound manual retries.
        if time.monotonic() - self.last_run >= 3:
            self.event.set()
