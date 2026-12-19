import unittest
from unittest.mock import patch

from pi.config import keyfile, parse
from scripts.flash import SIZE, check_linux, check_mac, flash


class Configuration(unittest.TestCase):
    good = """hostname: my-printer
wifi:
  country: GB
  ssid: "a; b#c"
  password: "my:secret #1"
  hidden: true
"""

    def test_keyfile(self):
        host, wifi = parse(self.good)
        self.assertEqual(host, "my-printer")
        out = keyfile(wifi)
        self.assertIn("ssid=97;59;32;98;35;99;", out)
        self.assertIn("hidden=true", out)
        self.assertNotIn(wifi["password"], out)
        self.assertRegex(out, r"psk=[a-f0-9]{64}\n")

    def test_invalid(self):
        for before, after in [
            ("GB", "XX"),
            ("my-printer", "localhost"),
            ("my-printer", "bad/name"),
            ("my-printer", "printer.local"),
            ("true", "1"),
            ("my:secret #1", "short"),
            ("my:secret #1", "replace-me"),
            ("a; b#c", "ü" * 17),
            ("a; b#c", ""),
            ("wifi:", "wifi: {}\nwifi:"),
            ("hidden:", "misspelled:"),
        ]:
            with self.assertRaises(ValueError):
                parse(self.good.replace(before, after))
        for bad in ["", "[", "!!python/object:foo {}", "{}", "[]", "x" * 8200]:
            with self.assertRaises(ValueError):
                parse(bad)


class Disk(unittest.TestCase):
    def test_mac(self):
        d = {
            "DeviceNode": "/dev/disk5",
            "Internal": False,
            "WholeDisk": True,
            "RemovableMedia": True,
            "WritableMedia": True,
            "BusProtocol": "USB",
            "Size": SIZE * 4,
        }
        self.assertEqual(check_mac("/dev/disk5", d)[1], SIZE * 4)
        for k, v in {
            "Internal": True,
            "WholeDisk": False,
            "RemovableMedia": False,
            "WritableMedia": False,
            "VirtualOrPhysical": "Virtual",
            "BusProtocol": "PCI",
            "Size": SIZE - 1,
            "DeviceNode": "/dev/disk5s1",
        }.items():
            with self.assertRaises(ValueError):
                check_mac("/dev/disk5", {**d, k: v})
        with self.assertRaises(ValueError):
            check_mac("/dev/disk0", {**d, "DeviceNode": "/dev/disk0"})

    def test_linux(self):
        d = {
            "path": "/dev/sdb",
            "type": "disk",
            "rm": True,
            "ro": False,
            "size": SIZE * 4,
            "mountpoints": [None],
        }
        self.assertEqual(check_linux("/dev/sdb", d)[1], SIZE * 4)
        for change in [
            {"type": "part"},
            {"rm": False},
            {"ro": True},
            {"children": [{"type": "part", "mountpoints": ["/"]}]},
        ]:
            with self.assertRaises(ValueError):
                check_linux("/dev/sdb", {**d, **change})

    @patch("scripts.flash.sp.run")
    @patch("scripts.flash.inspect", side_effect=ValueError("not removable"))
    def test_abort_before_write(self, inspect, run):
        with self.assertRaises(ValueError):
            flash("/dev/invalid")
        run.assert_not_called()

    def test_write_and_readback(self):
        # No device or sudo involved. Capture stdin and feed it back through
        # the same verification path, with and without a short read.
        import io
        from contextlib import redirect_stdout
        from pathlib import Path
        from tempfile import TemporaryDirectory

        path = "/dev/disk5"
        identity = ("card", SIZE * 4, "port", "media")
        with TemporaryDirectory() as work:
            image = Path(work) / "test.img"
            payload = bytes(range(256)) * 100
            image.write_bytes(payload)
            with (
                patch("scripts.flash.IMAGE", image),
                patch("scripts.flash.SIZE", len(payload)),
                patch("scripts.flash.sys.platform", "darwin"),
                patch("scripts.flash.inspect", return_value=identity) as inspect,
                patch("builtins.input", return_value=path) as prompt,
                patch("scripts.flash.sp.run") as run,
                patch("scripts.flash.sp.Popen") as popen,
                redirect_stdout(io.StringIO()),
            ):
                card = io.BytesIO()

                def write(cmd, **kwargs):
                    if cmd[:2] == ["sudo", "dd"]:
                        self.assertIn("of=/dev/rdisk5", cmd)
                        card.write(kwargs["stdin"].read())

                run.side_effect = write
                proc = popen.return_value.__enter__.return_value
                proc.stdout = io.BytesIO(payload)
                proc.wait.return_value = 0
                flash(path)
                self.assertEqual(card.getvalue(), payload)
                self.assertIn("if=/dev/rdisk5", popen.call_args.args[0])
                run.assert_called_with(["diskutil", "eject", path], check=True)
                proc.stdout = io.BytesIO(payload[:-1])
                with self.assertRaisesRegex(ValueError, "Read-back failed"):
                    flash(path)
                self.assertNotEqual(run.call_args.args[0][1], "eject")
                run.reset_mock()
                prompt.return_value = "different"
                with self.assertRaisesRegex(ValueError, "Cancelled"):
                    flash(path)
                run.assert_not_called()
                prompt.return_value = path
                inspect.side_effect = [identity, ("other", SIZE * 4, "port", "other")]
                with self.assertRaisesRegex(ValueError, "Device changed"):
                    flash(path)
                self.assertFalse(any("dd" in c.args[0] for c in run.call_args_list))
