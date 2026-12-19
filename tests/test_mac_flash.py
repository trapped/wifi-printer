"""Pass temporary files through real Unix sockets. No system disk access."""

import io
import os
import plistlib
import socket
import subprocess
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import flash


class MacDialog(unittest.TestCase):
    path = "/dev/disk5"
    raw = "/dev/rdisk5"
    identity = ("card", flash.SIZE * 8, "port", None, 42)
    new = (*identity[:-1], 43)
    payload = bytes(range(256)) * 48
    original = b"_" * len(payload) + b"untouched"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.image = directory / "os.img"
        self.disk = directory / "card.img"
        self.image.write_bytes(self.payload)
        self.disk.write_bytes(self.original)
        self.mode = "r+b"
        self.events = []
        self.after_dialog = lambda: None
        self.before_verify = lambda: None
        real_run = subprocess.run

        def run(args, **kwargs):
            self.events.append(args[0])
            if args[0] == "/usr/libexec/authopen":
                self.assertEqual(
                    args[1:], ["-stdoutpipe", "-o", str(os.O_RDWR), self.raw]
                )
                if self.mode is not None:
                    with self.disk.open(self.mode) as disk:
                        socket.send_fds(kwargs["stdout"], [b"0"], [disk.fileno()])
                self.after_dialog()
            elif args[0] == "/bin/dd":
                self.assertEqual(args[1:], ["bs=4096", "count=3"])
                return real_run(args, **kwargs)
            elif args[0] == "diskutil":
                self.assertIn(args[1], ("unmountDisk", "eject"))
                self.assertEqual(args[2], self.path)
                self.events.append(args[1])
            else:
                self.assertEqual(args, ["sync"])

        def flush(fd, code):
            self.assertEqual(code, flash.DKIOCSYNCHRONIZECACHE)
            self.assertEqual(os.fstat(fd).st_ino, self.disk.stat().st_ino)
            self.before_verify()

        real_lstat = os.lstat
        stack.enter_context(redirect_stdout(io.StringIO()))
        for attr, value in [
            ("IMAGE", self.image),
            ("BLOCK", 4096),
            ("SIZE", len(self.payload)),
            ("sys.platform", "darwin"),
            ("stat.S_ISCHR", lambda mode: True),
            ("os.lstat", lambda p: real_lstat(self.disk if p == self.raw else p)),
            ("sp.run", run),
            ("fcntl.ioctl", flush),
        ]:
            stack.enter_context(patch("scripts.flash." + attr, value))
        self.inspect = stack.enter_context(
            patch("scripts.flash.inspect", return_value=self.identity)
        )
        self.prompt = stack.enter_context(
            patch("builtins.input", return_value=self.path)
        )

        self.layout = {"DeviceIdentifier": "disk5", "Partitions": [{}]}
        stack.enter_context(
            patch(
                "scripts.flash.sp.check_output",
                side_effect=lambda cmd: plistlib.dumps(
                    {"AllDisksAndPartitions": [self.layout]}
                ),
            )
        )

    def test_write_and_verify_same_open_device(self):
        flash.flash(self.path, flash.fingerprint(self.identity), mac_dialog=True)
        self.assertEqual(self.disk.read_bytes(), self.payload + b"untouched")
        self.assertEqual(self.events[-1], "eject")
        self.assertNotIn("sudo", self.events)

    def test_device_replaced_during_approval(self):
        self.after_dialog = lambda: setattr(self.inspect, "return_value", self.new)
        with self.assertRaisesRegex(ValueError, "Device changed"):
            flash.flash(self.path, mac_dialog=True)
        self.assertEqual(self.disk.read_bytes(), self.original)
        self.assertNotIn("/bin/dd", self.events)

    def test_image_changes_during_approval(self):
        self.after_dialog = lambda: self.image.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "Image changed"):
            flash.flash(self.path, mac_dialog=True)
        self.assertEqual(self.disk.read_bytes(), self.original)

    def test_remount_during_approval(self):
        self.layout["Partitions"][0]["MountPoint"] = "/Volumes/Card"
        with self.assertRaisesRegex(ValueError, "remounted"):
            flash.flash(self.path, mac_dialog=True)
        self.assertNotIn("/bin/dd", self.events)
        self.assertEqual(self.disk.read_bytes(), self.original)

    def test_invalid_handle(self):
        for mode in (None, "rb"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.mode = mode
                flash.flash(self.path, mac_dialog=True)
        self.assertEqual(self.disk.read_bytes(), self.original)

    def test_corruption_stops_eject(self):
        self.before_verify = lambda: self.disk.write_bytes(bytes(len(self.original)))
        with self.assertRaisesRegex(ValueError, "Read-back failed"):
            flash.flash(self.path, mac_dialog=True)
        self.assertNotIn("eject", self.events)

    def test_cancel_before_auth(self):
        self.prompt.return_value = "/dev/disk6"
        with self.assertRaisesRegex(ValueError, "Cancelled"):
            flash.flash(self.path, mac_dialog=True)
        self.assertFalse(self.events)
        with (
            patch("scripts.flash.sys.platform", "linux"),
            self.assertRaisesRegex(ValueError, "requires macOS"),
        ):
            flash.flash(self.path, mac_dialog=True)
        self.assertFalse(self.events)
