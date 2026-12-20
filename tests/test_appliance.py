import unittest
from unittest.mock import patch

from pi.config import keyfile, parse
from pi.cups import configure
from scripts.flash import (
    SIZE,
    check_linux,
    check_mac,
    fingerprint,
    flash,
    mac_attachment,
)


class Configuration(unittest.TestCase):
    good = """hostname: my-printer
wifi:
  country: GB
  ssid: "a; b#c"
  password: "my:secret #1"
  hidden: true
"""

    def test_keyfile(self):
        host, wifi, printer, dashboard = parse(self.good)
        self.assertIsNone(dashboard)
        self.assertEqual(printer, {"printer": {}, "panel_events": False})
        self.assertEqual(host, "my-printer")
        out = keyfile(wifi)
        self.assertIn("ssid=97;59;32;98;35;99;", out)
        self.assertIn("hidden=true", out)
        self.assertNotIn(wifi["password"], out)
        self.assertRegex(out, r"psk=[a-f0-9]{64}\n")

    def test_device_policy(self):
        extra = """
panel_events: true
printer:
  sleep_minutes: 1
  auto_power_off: false
  black_density: -5
  toner_alert_percent: 8
"""
        _, wifi, policy, _ = parse(self.good + extra)
        self.assertIs(policy["panel_events"], True)
        self.assertEqual(
            policy["printer"],
            {
                "sleep_minutes": 1,
                "auto_power_off": False,
                "black_density": -5,
                "toner_alert_percent": 8,
            },
        )
        self.assertNotIn(wifi["password"], str(policy))
        self.assertNotIn("sleep_minutes", keyfile(wifi))
        for bad in [
            "panel_events: 1",
            "printer: null",
            "printer: []",
            "printer: {sleep_minutes: true}",
            "printer: {auto_power_off: 1}",
            "printer: {auto_power_off: false, power_off_minutes: 10}",
            "printer: {toner_alert: false, toner_alert_percent: 4}",
            "printer: {sleep_minutes: 1, sleep_minutes: 2}",
            "printer: {print_usage: true}",
            "printer: {black_density: 11}",
            "printer: {altitude: normal2}",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(self.good + bad)

    def test_dashboard_is_separate_from_wifi_and_usb(self):
        baseline = parse(self.good)
        with_desk = parse(self.good + "dashboard_host: desk.example.test\n")
        self.assertEqual(with_desk[:3], baseline[:3])
        self.assertEqual(with_desk[3], "desk.example.test")
        for value in [
            "true",
            "[]",
            "host",
            "a..b",
            "a.-b",
            "a.b-",
            "user@host.example",
            "https://a.example/",
            "a.example:8080",
            "a.example/x",
            "a.example#x",
            '"a.example\\nListen 123"',
            "a" * 64 + ".example",
            "abcde." * 40 + "com",
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse(self.good + "dashboard_host: " + value)

    def test_prepared_psk(self):
        baseline = keyfile(parse(self.good)[1])
        psk = baseline.split("psk=")[1].splitlines()[0]
        prepared = self.good.replace('password: "my:secret #1"', f'psk: "{psk}"')
        self.assertEqual(keyfile(parse(prepared)[1]), baseline)
        for invalid in (
            prepared.replace(psk, psk[:-1]),
            prepared.replace(psk, "Z" * 64),
            prepared.replace(f'"{psk}"', "12345678"),
            prepared + '  password: "my:secret #1"\n',
        ):
            with self.assertRaises(ValueError):
                parse(invalid)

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


class CupsPolicy(unittest.TestCase):
    stock = """Listen localhost:631
Browsing No
BrowseLocalProtocols dnssd
WebInterface No
IdleExitTimeout 60
MaxLogSize 0
<Location />
  Order allow,deny
</Location>
<Location /admin>
  Order allow,deny
</Location>
"""

    def test_share_even_when_pi_defaults_are_off(self):
        config = configure(self.stock)
        self.assertEqual(config, configure(self.stock.replace(" No", " Yes")))
        for line in (
            "Port 631",
            "Browsing Yes",
            "BrowseLocalProtocols dnssd",
            "BrowseDNSSDSubTypes _print,_universal",
            "WebInterface Yes",
            "DefaultShared Yes",
            "PreserveJobFiles No",
        ):
            self.assertEqual(config.splitlines().count(line), 1)
        self.assertIn("Allow @LOCAL", config)
        self.assertNotIn("Allow @LOCAL", config.split("<Location /admin>")[1])
        self.assertNotIn("_cups", config)
        self.assertNotIn("PrinterWebPage", config)

    def test_dashboard_and_scoped_vpn_alias(self):
        config = configure(self.stock, "desk.example.test")
        line = (
            "PrinterWebPage https://desk.example.test/\nServerAlias desk.example.test\n"
        )
        self.assertEqual(config.count(line), 1)
        self.assertEqual(configure(self.stock), config.replace(line, ""))
        with self.assertRaises(ValueError):
            configure(self.stock, "desk.example.test\nListen 123")

    def test_missing_or_conflicting_discovery_defaults(self):
        for duplicate in (
            " BrowseDNSSDSubTypes _cups",
            "printerwebpage https://other/",
        ):
            with self.assertRaises(ValueError):
                configure(self.stock + duplicate)
        for setting in ("Browsing", "WebInterface"):
            for bad in (
                self.stock.replace(setting + " No", ""),
                self.stock + setting + " Yes\n",
            ):
                with self.subTest(setting=setting), self.assertRaises(ValueError):
                    configure(bad)


class Disk(unittest.TestCase):
    def test_disconnect_and_disk_number_reuse(self):
        path = "/dev/disk5"
        row = {"BSD Name": "disk5", "Whole": True, "Size": SIZE, "IORegistryEntryID": 8}
        self.assertEqual(mac_attachment(path, SIZE, [row]), 8)
        for media in (
            [],
            [row, row],
            [{**row, "Size": SIZE * 2}],
            [{**row, "Whole": False}],
        ):
            with self.assertRaises(ValueError):
                mac_attachment(path, SIZE, media)
        before = ("reader", SIZE, "port", None, 8)
        after = (*before[:-1], 9)
        with (
            patch("scripts.flash.inspect", return_value=after),
            patch("scripts.flash.sp.run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "Device changed"):
                flash(path, fingerprint(before))
            run.assert_not_called()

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
