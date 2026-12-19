"""CUPS M2026 backend. Keep the stock USB transfer and retry implementation."""

import fcntl
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import settings
from .status import STATES, require_idle, require_support, wake
from .usbio import Busy, DeviceError, connect

USB_URI = "usb://Samsung/M2020%20Series"
PUBLIC = Path("/run/m2026/public")
SNAPSHOT = PUBLIC / "status.json"
REPORTS = {
    "PrintSelfTestPage": "configuration",
    "PrintSupplies": "supplies",
    "PrintUsage": "usage",
}
REASONS = {s[1] for s in STATES.values() if s[1]} | {
    "media-empty-error",
    "other-error",
    "other-warning",
}


@contextmanager
def exclusive(wait=False):
    # Both processes have read access to this immutable file. No writable
    # shared lock path, and the kernel releases the lock on exit or cancellation.
    with open(__file__, "rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Busy("USB is in use") from None
        # A normal CUPS job already uses 3 and 4 for the back and side
        # channels. Keep the lock clear of both even when invoked by hand.
        if lock.fileno() < 5:
            fd = fcntl.fcntl(lock, fcntl.F_DUPFD, 5)
            try:
                os.set_inheritable(fd, False)
                yield fd
            finally:
                os.close(fd)
        else:
            yield lock.fileno()


def markers(sample):
    level = sample.get("toner_percent")
    config = sample.get("settings")
    values = config.get("current") if isinstance(config, dict) else None
    threshold = values.get("toner_alert_percent") if isinstance(values, dict) else None
    reason = sample.get("reason")
    return (
        level if type(level) is int and 0 <= level <= 100 else -2,
        threshold if type(threshold) is int and 1 <= threshold <= 30 else 10,
        reason if isinstance(reason, str) and reason in REASONS else None,
    )


def emit_status():
    try:
        sample = json.loads(SNAPSHOT.read_text())
        if (
            type(sample["observed_at"]) is not int
            or abs(time.time() - sample["observed_at"]) > 90
        ):
            sample = {}
    except (OSError, ValueError, TypeError, KeyError):
        sample = {}
    level, threshold, reason = markers(sample)
    # Seed marker-names once in printers.conf. Repeating it creates duplicate
    # printer-supply-description attributes with Debian's CUPS 2.4.10.
    print(
        f"ATTR: marker-colors=#000000 marker-types=toner marker-levels={level} "
        f"marker-low-levels={threshold} marker-high-levels=100",
        file=sys.stderr,
    )
    print("STATE: -" + ",".join(sorted(REASONS - {reason})), file=sys.stderr)
    if reason:
        print("STATE: +" + reason, file=sys.stderr)


def command(data):
    lines = data.splitlines()
    if len(data) > 1024 or len(lines) != 2 or lines[0] != b"#CUPS-COMMAND":
        raise DeviceError("Expected one CUPS command")
    cmd = lines[1].decode("ascii", "replace")
    if cmd in ("ReportLevels", "ReportStatus"):
        emit_status()
    elif cmd in REPORTS or cmd == "Wake":
        with exclusive(wait=True), connect() as usb:
            if cmd == "Wake":
                wake(usb)
            else:
                require_idle(usb)
                require_support(usb, "IDS")
                settings.report(usb, REPORTS[cmd])
    else:
        raise DeviceError("Unsupported CUPS command")


def backend(args):
    if not args:  # no duplicate discovery entry, the appliance has a fixed queue
        return 0
    if len(args) not in (5, 6):
        raise DeviceError("Unexpected CUPS backend arguments")
    if os.environ.get("CONTENT_TYPE") == "application/vnd.cups-command":
        if len(args) == 6:
            with open(args[5], "rb") as source:
                command(source.read(1025))
        else:
            command(sys.stdin.buffer.read(1025))
        return 0
    # Restrict the LAN to the raster filter and explicit commands above.
    # A raw spool file could contain arbitrary printer configuration commands.
    if os.environ.get("FINAL_CONTENT_TYPE") != "application/vnd.cups-raster":
        raise DeviceError("Raw USB jobs are disabled. Submit a document through IPP")
    with exclusive(wait=True) as lock:
        os.set_inheritable(lock, True)
        os.environ["DEVICE_URI"] = USB_URI
        # Preserve the CUPS side/back channels, signals and backend exit codes.
        os.execv("/usr/lib/cups/backend/usb", [USB_URI, *args])


if __name__ == "__main__":
    try:
        sys.exit(backend(sys.argv[1:]))
    except (DeviceError, OSError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        sys.exit(5)  # CUPS_BACKEND_CANCEL. Never replay a possibly sent report.
