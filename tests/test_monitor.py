"""Integration boundaries with a simulated USB printer and no LAN access."""

import argparse
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import nullcontext, redirect_stderr
from pathlib import Path
from unittest.mock import Mock, patch

from driver import backend, control, ipp, monitor
from driver.usbio import Busy, DeviceError, Missing, TimedOut

READY = {
    "connected": True,
    "state": "ready",
    "message": "Ready",
    "reason": None,
    "toner_percent": 47,
}


class Queue(unittest.TestCase):
    def test_lock(self):
        with backend.exclusive() as fd:
            self.assertGreaterEqual(fd, 5)
            self.assertFalse(os.get_inheritable(fd))
            with self.assertRaises(Busy), backend.exclusive():
                self.fail("concurrent lock acquired")
        with backend.exclusive():
            pass

    def test_no_raw_jobs(self):
        self.assertEqual(backend.backend([]), 0)
        with (
            patch.dict(
                os.environ,
                {"FINAL_CONTENT_TYPE": "application/octet-stream"},
                clear=True,
            ),
            self.assertRaisesRegex(DeviceError, "Raw USB jobs"),
        ):
            backend.backend(["1", "user", "test", "1", ""])
        for bad in [
            b"Wake",
            b"#CUPS-COMMAND\nWake\nPrintUsage",
            b"#CUPS-COMMAND\nSetConfig",
            b"#CUPS-COMMAND\n" + bytes(1025),
            b"#CUPS-COMMAND\nWake\x00",
        ]:
            with self.assertRaises(DeviceError):
                backend.command(bad)

    def test_maintenance(self):
        usb = object()
        with (
            patch.object(backend, "connect", return_value=nullcontext(usb)),
            patch.object(backend, "require_idle") as idle,
            patch.object(backend, "require_support"),
            patch.object(backend, "wake") as wake,
            patch.object(backend.settings, "report") as report,
        ):
            backend.command(b"#CUPS-COMMAND\nWake\n")
            wake.assert_called_once_with(usb)
            for cmd, name in backend.REPORTS.items():
                backend.command(b"#CUPS-COMMAND\r\n" + cmd.encode() + b"\r\n")
                report.assert_called_with(usb, name)
            self.assertEqual(idle.call_count, 3)
            report.side_effect = DeviceError("Unconfirmed")
            with self.assertRaises(DeviceError):
                backend.command(b"#CUPS-COMMAND\nPrintUsage\n")
            self.assertEqual(report.call_count, 4)

    def test_untrusted_or_stale_snapshot(self):
        for data in [
            b"[]",
            b"null",
            b"{}",
            b"not-json",
            json.dumps(
                {
                    "observed_at": int(time.time()),
                    "toner_percent": True,
                    "reason": "x\nATTR: bad",
                    "settings": [],
                }
            ),
            json.dumps(
                {"observed_at": 0, "toner_percent": 42, "reason": "offline-error"}
            ),
        ]:
            out = io.StringIO()
            snapshot = Mock()
            snapshot.read_text.return_value = data
            with patch.object(backend, "SNAPSHOT", snapshot), redirect_stderr(out):
                backend.command(b"#CUPS-COMMAND\nReportLevels")
            self.assertIn("marker-levels=-2", out.getvalue())
            self.assertNotIn("STATE: +", out.getvalue())
            self.assertNotIn("ATTR: bad", out.getvalue())


class Monitor(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.snapshot = self.root / "status.json"
        self.usb = object()
        self.clock = 10
        self.patch(monitor, "PUBLIC", self.root)
        self.patch(monitor, "SNAPSHOT", self.snapshot)
        self.patch(monitor.time, "monotonic", lambda: self.clock)
        self.refresh = self.patch(monitor, "refresh_ipp", Mock(return_value=True))
        self.conn = self.patch(
            monitor, "connect", Mock(return_value=nullcontext(self.usb))
        )
        self.state = self.patch(
            monitor.status, "status", Mock(side_effect=lambda _: READY.copy())
        )
        self.info = self.patch(
            monitor.status,
            "inspect",
            Mock(
                return_value={
                    "device": {
                        "commands": ["PIC"],
                        "extensions": ["AMPV", "SCR", "IDS"],
                    },
                    "usage": {"total": 25},
                    "settings": {"current": {"toner_alert_percent": 4}},
                }
            ),
        )
        self.patch(monitor.status, "printer_icon", Mock(return_value=b"test gif"))
        self.usage = self.patch(monitor, "read_usage", Mock(return_value={"total": 26}))
        self.app = monitor.Monitor({}, False)

    def patch(self, module, name, value):
        handle = patch.object(module, name, value)
        self.addCleanup(handle.stop)
        return handle.start()

    def data(self):
        return json.loads(self.snapshot.read_text())

    def enable_table(self):
        response = self.info.return_value
        response["device"].update(
            model="M2020 Series", mode="SPL3,R000105", commands=["SPL"]
        )
        response["supplies"] = {"monitor_features": ["ExtendedJobTableCode"]}
        response["usb_jobs"] = {"slots": 15, "occupied": 0, "entries": []}
        self.app.poll()
        self.assertEqual(self.data()["usb_jobs"]["occupied"], 0)

    def test_table_is_current_or_absent(self):
        with patch.object(monitor.status, "usb_jobs") as read:
            self.enable_table()
            read.assert_not_called()
            read.return_value = {
                "slots": 15,
                "occupied": 1,
                "entries": [{"slot": 1, "code": 1, "state": "processing"}],
            }
            self.state.side_effect = lambda _: {**READY, "state": "printing"}
            self.app.poll()
            self.assertEqual(self.data()["usb_jobs"]["occupied"], 1)
            self.conn.side_effect = Busy()
            with patch.object(monitor, "present", return_value=True):
                self.app.poll()
            self.assertEqual(self.data()["state"], "transferring")
            self.assertNotIn("usb_jobs", self.data())
            self.conn.side_effect = None
            self.state.side_effect = lambda _: {**READY, "state": "jam"}
            self.app.poll()
            self.assertNotIn("usb_jobs", self.data())
            self.conn.side_effect = Missing()
            self.app.poll()
            self.assertNotIn("usb_jobs", self.data())
            self.assertEqual(read.call_count, 1)
            self.assertFalse(self.app.table_enabled)

    def test_table_timeout_stops_queries_until_rescan(self):
        self.enable_table()
        with patch.object(monitor.status, "usb_jobs", side_effect=TimedOut()) as read:
            self.app.poll()
            self.assertTrue(self.data()["diagnostics_timeout"])
            self.assertNotIn("usb_jobs", self.data())
            self.assertEqual(self.data()["toner_percent"], 47)
            self.clock += 29
            self.app.poll()
            read.assert_called_once()
            self.clock += 2
            self.app.poll()
            self.assertEqual(self.data()["usb_jobs"]["occupied"], 0)
            self.assertNotIn("diagnostics_timeout", self.data())
            self.assertEqual(self.info.call_count, 2)

    def test_refresh_and_offline(self):
        self.assertEqual(self.app.poll(), 3)
        self.assertEqual(self.data()["usage"]["total"], 25)
        self.assertEqual((self.root / "printer.gif").read_bytes(), b"test gif")
        self.assertNotIn("last_button", self.data())
        self.state.side_effect = lambda _: {**READY, "state": "sleep"}
        self.assertEqual(self.app.poll(), 12)
        self.assertEqual(self.refresh.call_count, 1)
        self.assertEqual(self.info.call_count, 1)
        self.clock += 302
        self.app.poll()
        self.assertEqual(self.info.call_count, 2)
        self.conn.side_effect = Missing()
        self.assertEqual(self.app.poll(), 5)
        self.assertEqual(self.data()["reason"], "offline-error")
        self.assertNotIn("usage", self.data())
        self.assertFalse((self.root / "printer.gif").exists())
        self.conn.side_effect = None
        self.app.poll()
        self.assertEqual(self.info.call_count, 3)
        self.assertEqual(self.refresh.call_count, 3)
        self.assertTrue(self.data()["icon"])
        self.assertFalse((self.root / "status.part").exists())

    def test_transfer(self):
        self.app.poll()
        with patch.object(monitor, "present", return_value=True), backend.exclusive():
            self.assertEqual(self.app.poll(), 1)
            self.assertEqual(self.data()["state"], "transferring")
            self.assertEqual(self.conn.call_count, 1)
        self.app.poll()
        self.assertEqual(self.data()["usage"]["total"], 26)
        self.assertEqual(self.usage.call_count, 1)
        self.clock += 21
        self.app.poll()
        self.assertEqual(self.usage.call_count, 2)
        self.assertEqual(self.refresh.call_count, 1)
        with patch.object(monitor, "present", return_value=False), backend.exclusive():
            self.assertEqual(self.app.poll(), 5)
            self.assertEqual(self.data()["state"], "offline")

    def test_panel_and_config(self):
        self.app = monitor.Monitor({"sleep_minutes": 4}, True)
        with (
            patch.object(monitor.status, "button", side_effect=[2, 0]),
            patch.object(monitor.status, "require_idle"),
            patch.object(monitor.settings, "read_settings"),
            patch.object(
                monitor.settings,
                "apply",
                return_value={"current": {"sleep_minutes": 4}},
            ) as apply,
        ):
            self.assertEqual(self.app.poll(), 1)
            self.assertEqual(self.data()["device_settings"], "verified")
            self.assertEqual(self.data()["last_button"]["event"], 2)
            self.app.poll()
            self.assertEqual(self.data()["last_button"]["event"], 2)
            self.assertEqual(apply.call_count, 1)
            self.conn.side_effect = Missing()
            self.app.poll()
            self.assertIsNone(self.data()["last_button"])
            self.assertEqual(self.data()["device_settings"], "pending")

    def test_sleep_warning_keeps_inventory_and_defers_writes(self):
        self.app = monitor.Monitor({"sleep_minutes": 4}, False)
        self.state.side_effect = lambda _: {
            **READY,
            "state": "sleep-warning",
            "reason": "other-warning",
            "message": "Sleeping with a USB warning.",
        }
        with (
            patch.object(monitor.settings, "apply") as apply,
            patch.object(monitor.settings, "read_settings"),
        ):
            self.assertEqual(self.app.poll(), 12)
            self.assertEqual(self.data()["usage"]["total"], 25)
            self.assertEqual(self.data()["reason"], "other-warning")
            self.assertEqual(self.data()["device_settings"], "pending")
            self.assertFalse(self.data()["icon"])
            apply.assert_not_called()
            self.state.side_effect = lambda _: READY.copy()
            apply.return_value = {"current": {"sleep_minutes": 4}}
            self.app.poll()
            apply.assert_called_once()
            self.assertEqual(self.data()["device_settings"], "verified")

    def test_write_does_not_repeat(self):
        self.app = monitor.Monitor({"auto_power_off": False}, False)
        with (
            patch.object(monitor.status, "require_idle"),
            patch.object(monitor.settings, "read_settings"),
            patch.object(
                monitor.settings, "apply", side_effect=DeviceError("Unconfirmed")
            ) as apply,
            redirect_stderr(io.StringIO()),
        ):
            self.app.poll()
            self.app.poll()
            self.assertEqual(self.data()["device_settings"], "unconfirmed")
            self.assertNotIn("settings", self.data())
            self.assertEqual(apply.call_count, 1)

    def test_unavailable_details_retry(self):
        self.info.return_value = {"unavailable": ["usage"], "settings": {"current": {}}}
        self.app.poll()
        self.assertNotIn("usage", self.data())
        self.info.return_value = {"usage": {"total": 36}}
        self.clock += 31
        self.app.poll()
        self.assertEqual(self.data()["usage"]["total"], 36)

    def test_backoff_after_timeout(self):
        self.app = monitor.Monitor({"sleep_minutes": 3}, False)
        self.info.return_value = {
            "diagnostics_timeout": True,
            "device": {"commands": ["PIC"]},
        }
        with patch.object(monitor.settings, "apply") as write:
            self.app.poll()
            self.assertTrue(self.data()["diagnostics_timeout"])
            self.assertEqual(self.data()["reason"], "other-warning")
            self.assertFalse(self.data()["icon"])
            for gap in (30, 60, 120, 240, 300, 300):
                self.assertEqual(self.app.full_scan_at, self.clock + gap)
                self.clock += gap - 1
                self.app.rescan = True
                self.app.poll()
                self.usage.assert_not_called()
                self.clock += 1
                self.app.poll()
            write.assert_not_called()
        self.clock += 301
        self.info.return_value = {"usage": {"total": 23}}
        self.app.poll()
        self.assertNotIn("diagnostics_timeout", self.data())
        self.assertIsNone(self.data()["reason"])
        self.assertEqual(self.app.failures, 0)

    def test_timeout_during_sleep_and_then_cover_open(self):
        self.info.return_value = {"diagnostics_timeout": True}
        self.state.side_effect = [
            {**READY, "state": "sleep", "message": "Sleeping, ready for a job"},
            {**READY, "state": "cover-open", "reason": "cover-open-error"},
        ]
        self.app.poll()
        self.assertEqual(self.data()["message"], "Sleeping")
        self.assertEqual(self.data()["reason"], "other-warning")
        self.app.poll()
        self.assertEqual(self.data()["reason"], "cover-open-error")
        self.assertTrue(self.data()["diagnostics_timeout"])

    def test_restart_after_failed_notification(self):
        self.refresh.side_effect = [False, True]
        for _ in range(3):
            self.app.poll()
        self.assertEqual(self.refresh.call_count, 2)


class Remote(unittest.TestCase):
    def test_anonymous_remote_slot_view(self):
        table = {
            "slots": 15,
            "occupied": 1,
            "entries": [{"slot": 2, "code": 2, "job_id": 123456, "state": "UNTRUSTED"}],
        }
        args = argparse.Namespace(command="usb-jobs", host="lab-printer.local")
        with (
            patch.object(
                ipp,
                "remote_snapshot",
                return_value={"connected": True, "usb_jobs": table},
            ),
            patch.object(control, "connect") as conn,
        ):
            view = control.request(args)
            self.assertEqual(
                view["entries"], [{"slot": 2, "code": 2, "state": "completed"}]
            )
            conn.assert_not_called()
        for invalid in [
            None,
            {"slots": 15},
            {**table, "slots": 15.0},
            {**table, "occupied": True},
            {**table, "entries": "bad"},
            {**table, "entries": [None]},
            {**table, "entries": [{"slot": 17, "code": 1}]},
            {**table, "occupied": 2, "entries": table["entries"] * 2},
        ]:
            with self.assertRaises(DeviceError):
                control.remote_jobs({"connected": True, "usb_jobs": invalid})

    def test_local_usb_warning_blocks_actions_but_allows_readout(self):
        usb = Mock()
        usb.control.side_effect = lambda cmd, *a, **kw: (
            bytes.fromhex("010103ff23000000") if cmd == 2 else b"\x90"
        )
        controls = {"buttons": ["PrintUsagesPages"], "cleaning_controls": []}
        with (
            patch.object(control, "connect", return_value=nullcontext(usb)),
            patch.object(control.status, "require_support"),
            patch.object(
                control.settings,
                "read_settings",
                return_value={"maintenance": controls},
            ),
            patch.object(control.settings, "report") as report,
            patch.object(control.settings, "apply") as apply,
        ):
            args = argparse.Namespace(command="maintenance", host=None)
            self.assertEqual(control.request(args), controls)
            args.pairs, args.name, args.apply = ["sleep_minutes=4"], "usage", True
            for action in ("report", "configure", "wake"):
                args.command = action
                with self.subTest(command=action), self.assertRaises(Busy):
                    control.request(args)
            report.assert_not_called()
            apply.assert_not_called()
            usb.send.assert_not_called()

    def test_maintenance_inventory_is_read_only(self):
        args = argparse.Namespace(command="maintenance", host="lab-printer.local")
        controls = {"buttons": ["PrintUsagesPages"], "cleaning_controls": []}
        with (
            patch.object(ipp, "remote_snapshot") as snapshot,
            patch.object(ipp, "command") as command,
            patch.object(control, "connect") as usb,
        ):
            snapshot.return_value = {"settings": {"maintenance": controls}}
            self.assertEqual(control.request(args), controls)
            snapshot.assert_called_once_with("lab-printer.local")
            for result, message in (
                ({"settings": {}}, "no maintenance data"),
                ({"diagnostics_timeout": True}, "timed out"),
                ({"state": "printing"}, "Waiting"),
            ):
                snapshot.return_value = result
                with self.assertRaisesRegex(DeviceError, message):
                    control.request(args)
            command.assert_not_called()
            usb.assert_not_called()

    def test_host(self):
        for item in ["lab-printer.local", "192.0.2.1:631", "localhost:5000"]:
            self.assertEqual(ipp.host(item), item)
        for item in [
            "https://test.org",
            "localhost:0",
            "-d",
            "host:65536",
            "test.org/path",
            "host:user@unknown",
        ]:
            with self.assertRaises(argparse.ArgumentTypeError):
                ipp.host(item)

    def test_status_uses_server_clock(self):
        with patch.object(ipp.http.client, "HTTPConnection") as ctor:
            conn = ctor.return_value
            reply = conn.getresponse.return_value
            reply.status = 200
            reply.getheader.return_value = "Fri, 02 Jan 1970 00:00:00 GMT"
            reply.read.return_value = b'{"observed_at":86399,"state":"sleep"}'
            self.assertEqual(ipp.remote_snapshot("lab-printer.local")["state"], "sleep")
            ctor.assert_called_with("lab-printer.local:631", timeout=6)
            for payload in [
                b'{"observed_at":1}',
                b'{"observed_at":9999999}',
                b"{}",
                b"[]",
            ]:
                reply.read.return_value = payload
                with self.assertRaises(ipp.IPPError):
                    ipp.remote_snapshot("lab-printer.local")
            reply.status = 404
            with self.assertRaises(ipp.IPPError):
                ipp.remote_snapshot("lab-printer.local")
            self.assertEqual(conn.close.call_count, 6)
