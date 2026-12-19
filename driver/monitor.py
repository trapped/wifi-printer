"""Publish USB state via the existing CUPS listener. No network server here."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import settings, status
from .backend import PUBLIC, SNAPSHOT, exclusive, markers
from .usage import read_usage
from .usbio import Busy, DeviceError, Missing, TimedOut, connect, present


def publish(path, data):
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.chmod(0o644)
    os.replace(tmp, path)


def refresh_ipp():
    # ReportLevels is handled locally by the backend, including when the
    # printer is absent. Only send a command when markers or faults change.
    try:
        job = subprocess.run(
            [
                "/usr/bin/lp",
                "-h",
                "localhost:631",
                "-d",
                "M2026",
                "-t",
                "Printer status",
                "-o",
                "document-format=application/vnd.cups-command",
            ],
            input=b"#CUPS-COMMAND\nReportLevels\n",
            capture_output=True,
            timeout=5,
            check=False,
        )
        return job.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Monitor:
    def __init__(self, changes, panel):
        self.changes = settings.validate(changes)
        self.panel = panel
        self.last_markers = None
        self.disconnect()

    def disconnect(self):
        self.details = {}
        self.table_enabled = False
        self.last_button = None
        self.full_scan_at = 0
        self.after_job_at = 0
        self.failures = 0
        self.rescan = True
        self.attempted = False
        self.have_icon = False
        self.policy = "pending" if self.changes else "unchanged"

    def back_off(self, now):
        self.failures = min(5, self.failures + 1)
        self.details["diagnostics_timeout"] = True
        self.full_scan_at = now + min(300, 30 * 2 ** (self.failures - 1))

    def update(self, usb, now):
        sample = status.status(usb)
        state = sample["state"]
        scanned = False
        if state not in status.READABLE:
            self.rescan = True
        else:
            if now >= self.full_scan_at:
                info = status.inspect(usb, current=sample)
                scanned = True
                self.table_enabled = "usb_jobs" in info
                if self.table_enabled:
                    sample["usb_jobs"] = info["usb_jobs"]
                self.details.clear()
                for key in (
                    "device",
                    "link",
                    "hardware",
                    "supplies",
                    "usage",
                    "settings",
                    "unavailable",
                ):
                    if key in info:
                        self.details[key] = info[key]
                self.full_scan_at = now + (30 if info.get("unavailable") else 300)
                self.after_job_at = 0
                self.rescan = False
                if info.get("diagnostics_timeout"):
                    self.back_off(now)
                else:
                    self.failures = 0
                if (
                    state in status.IDLE
                    and not self.failures
                    and not self.have_icon
                    and status.supports(self.details.get("device", {}), "PIC")
                ):
                    try:
                        publish(PUBLIC / "printer.gif", status.printer_icon(usb))
                        self.have_icon = True
                    except (Busy, Missing):
                        raise
                    except TimedOut:
                        self.back_off(now)
                    except DeviceError:
                        pass
            elif (
                not self.failures
                and (self.rescan or 0 < self.after_job_at <= now)
                and status.supports(self.details.get("device", {}), "AMPV")
            ):
                try:
                    self.details["usage"] = read_usage(usb)
                except (Busy, Missing):
                    raise
                except TimedOut:
                    self.details.pop("usage", None)
                    self.back_off(now)
                except DeviceError:
                    self.details.pop("usage", None)
                    self.full_scan_at = min(self.full_scan_at, now + 30)
                # The USB transfer can end before the engine begins printing.
                self.after_job_at = now + 20 if self.rescan else 0
                self.rescan = False
            if (
                self.changes
                and state in status.IDLE
                and not self.attempted
                and not self.failures
                and "settings" in self.details
            ):
                # A failed write could already have reached the printer. Recheck
                # on the next attachment instead of repeatedly writing flash.
                self.attempted = True
                try:
                    status.require_idle(usb)
                    snapshot = settings.read_settings(usb)
                    self.details["settings"] = settings.apply(
                        usb, snapshot, self.changes
                    )
                    self.policy = "verified"
                except DeviceError:
                    self.details.pop("settings", None)
                    self.policy = "unconfirmed"
                    print(
                        "Device settings unconfirmed. Check printer settings.",
                        file=sys.stderr,
                        flush=True,
                    )
            if (
                self.panel
                and state in status.IDLE
                and not self.failures
                and status.supports(self.details.get("device", {}), "SCR")
            ):
                try:
                    event = status.button(usb)
                    if event:
                        self.last_button = {"event": event, "at": int(time.time())}
                except (Busy, Missing):
                    raise
                except DeviceError:
                    pass
        sample.update(self.details)
        # A table belongs to this poll only. Never reuse an earlier empty
        # table while the backend owns USB or the printer is unavailable.
        if (
            self.table_enabled
            and not scanned
            and not self.failures
            and state in (*status.READABLE, "printing", "warming")
        ):
            status.add_usb_jobs(usb, sample)
            if "usb_jobs" not in sample:
                # Retry only on the next inventory scan.
                self.table_enabled = False
                if sample.get("diagnostics_timeout"):
                    self.back_off(now)
        if sample.get("diagnostics_timeout") and state in ("ready", "sleep"):
            # The control endpoint can keep returning "ready" while the data
            # path is unresponsive. Preserve real engine and paper faults.
            sample["reason"] = "other-warning"
            sample["message"] = (
                "Sleeping" if state == "sleep" else "Printer reports ready"
            )
        sample["icon"] = self.have_icon
        return sample

    def sample(self):
        try:
            with exclusive(), connect() as usb:
                return self.update(usb, time.monotonic())
        except Busy:
            # The stock backend can also be waiting for a missing printer.
            # Enumerating descriptors requires no transfers or claims.
            self.rescan = True
            if not present():
                raise Missing("USB disconnected") from None
            return dict(
                connected=True,
                state="transferring",
                reason=None,
                message="Waiting for USB status after the transfer",
                icon=self.have_icon,
                toner_percent=None,
                **self.details,
            )

    def poll(self):
        try:
            sample = self.sample()
        except Missing:
            self.disconnect()
            (PUBLIC / "printer.gif").unlink(missing_ok=True)
            sample = {
                "connected": False,
                "state": "offline",
                "reason": "offline-error",
                "message": "Check USB and power",
                "toner_percent": None,
            }
        except DeviceError:
            self.rescan = True
            sample = {
                "connected": None,
                "state": "unknown",
                "reason": "other-warning",
                "message": "USB status unavailable",
                "toner_percent": None,
            }
        state = sample["state"]
        sample["observed_at"] = int(time.time())
        sample["device_settings"] = self.policy
        if self.panel:
            sample["last_button"] = self.last_button
        publish(SNAPSHOT, json.dumps(sample, allow_nan=False).encode())
        current = markers(sample)
        # A transient processing state is visible in JSON. Don't enqueue
        # maintenance jobs for every sleep, wake or print transition.
        if (
            current != self.last_markers
            and state not in ("warming", "printing", "transferring")
            and refresh_ipp()
        ):
            self.last_markers = current
        if state == "offline":
            return 5
        if self.panel or state not in status.READABLE:
            return 1
        return 12 if state in ("sleep", "sleep-warning") else 3


def main():
    conf = json.loads(Path("/etc/m2026.json").read_text())
    monitor = Monitor(conf["printer"], conf["panel_events"])
    PUBLIC.mkdir(mode=0o755, parents=True, exist_ok=True)
    while True:
        time.sleep(monitor.poll())


if __name__ == "__main__":
    main()
