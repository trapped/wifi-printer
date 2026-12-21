"""Use only synthetic configuration in an isolated working directory."""

import io
import json
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from pi.config import parse
from scripts import environment as env

BASE = """# Test appliance
PRINTER_HOSTNAME=lab-printer
DASHBOARD_HOST=desk.example.test
WIFI_SSID=' café #1=here '
WIFI_COUNTRY=GB
WIFI_PASSWORD="a$bc#d=ef"
"""


class Environment(unittest.TestCase):
    def setUp(self):
        area = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(area))
        self.path = Path(".env")

    def test_dotenv_maps_only_image_keys_and_never_runs_shell(self):
        self.path.write_text(
            BASE
            + """
WIFI_HIDDEN=true
PANEL_EVENTS=true
PRINTER_SETTINGS='{"toner_alert":true,"toner_alert_percent":12}'
PRINTER_SSH_KEY=$(touch unexpected)
PRINTER_SSH_USER=printops
PRINTER_SSH_CIDR=172.20.50.0/24
AIRPRINT_RELAY_IP=172.20.50.1
PRINTER_HOST=other.local:6631
"""
        )
        raw = env.image_input({})
        hostname, wifi, device, dashboard = parse(raw)
        self.assertEqual(hostname, "lab-printer")
        self.assertEqual(
            wifi,
            {
                "ssid": " café #1=here ",
                "country": "GB",
                "password": "a$bc#d=ef",
                "hidden": True,
            },
        )
        self.assertEqual(dashboard, "desk.example.test")
        self.assertEqual(
            device,
            {
                "printer": {"toner_alert": True, "toner_alert_percent": 12},
                "panel_events": True,
            },
        )
        self.assertEqual(
            set(json.loads(raw)),
            {"hostname", "wifi", "printer", "panel_events", "dashboard_host"},
        )
        settings = env.read_settings(environ={})
        self.assertEqual(env.client_host(settings), "other.local:6631")
        self.assertEqual(settings["PRINTER_SSH_KEY"], "$(touch unexpected)")
        self.assertFalse(Path("unexpected").exists())

    def test_process_override_changes_authentication_method(self):
        self.path.write_text(BASE)
        self.assertEqual(
            env.client_host(env.read_settings(environ={})), "lab-printer.local"
        )
        self.assertEqual(env.client_host({}), "m2026.local")
        key = "a0" * 32
        hostname, wifi, device, dashboard = parse(
            env.image_input(
                {
                    "WIFI_PSK": key,
                    "PRINTER_HOSTNAME": "other",
                    "DASHBOARD_HOST": "",
                }
            )
        )
        self.assertNotIn("password", wifi)
        self.assertEqual(wifi["psk"], key)
        self.assertIsNone(dashboard)
        self.assertEqual(hostname, "other")
        self.assertEqual(device, {"printer": {}, "panel_events": False})
        with self.assertRaises(ValueError):
            parse(env.image_input({"WIFI_PSK": key, "WIFI_PASSWORD": "also-set"}))
        self.path.write_text(BASE + "WIFI_PSK=" + key)
        with self.assertRaises(ValueError):
            parse(env.image_input({}))

    def test_yaml_compatibility_and_explicit_precedence(self):
        with self.assertRaisesRegex(ValueError, ".env.example"):
            env.image_input({})
        yaml = b"hostname: classic\nwifi: {country: GB, ssid: TestPi, password: test-only-123}\n"
        Path("config.yaml").write_bytes(yaml)
        self.assertEqual(env.image_input({}), yaml)
        self.path.write_text(BASE)
        self.assertEqual(parse(env.image_input({}))[0], "lab-printer")
        self.assertEqual(env.image_input({"CONFIG": "config.yaml"}), yaml)
        self.path.unlink()
        self.assertEqual(parse(env.image_input(env.parse(BASE)))[0], "lab-printer")

    def test_reject_ambiguous_or_malformed_input_without_disclosing_values(self):
        for line in [
            "WIFI_COUNTRY=alias",
            "BASH_ENV=alias",
            "export WIFI_PASSWORD=alias",
            "WIFI_HIDDEN=alias",
            "PANEL_EVENTS=alias",
            "PRINTER_SETTINGS=alias",
            'PRINTER_SETTINGS=\'{"alias":1,"alias":1}\'',
            "PRINTER_SETTINGS='alias",
            'PRINTER_HOST="alias',
            r'PRINTER_HOST="alias\n"',
            "alias" * 2000,
        ]:
            with self.subTest(field=line[:12]), self.assertRaises(ValueError) as error:
                self.path.write_text(BASE + line)
                env.image_input({})
            self.assertNotIn("alias", str(error.exception))
            self.assertNotIn("a$bc", str(error.exception))
        self.path.write_bytes(b"WIFI_SSID=\xff")
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            env.image_input({})

    def test_public_lookups_never_print_credentials(self):
        self.path.write_text(BASE + "AIRPRINT_RELAY_IP=172.20.50.1\n")
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("sys.stdout", io.StringIO()) as out,
        ):
            for name in ("hostname", "host", "dashboard", "relay"):
                env.main(name)
            self.assertEqual(
                out.getvalue().splitlines(),
                [
                    "lab-printer",
                    "lab-printer.local",
                    "desk.example.test",
                    "172.20.50.1",
                ],
            )
            with self.assertRaises(ValueError):
                env.main("WIFI_PASSWORD")
            with (
                patch.object(out, "isatty", return_value=True),
                self.assertRaises(ValueError),
            ):
                env.main("image")
