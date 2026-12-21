"""Use disposable files and a synthetic public key. No physical SD or SSH."""

import base64
import io
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from pi import card_update as update
from pi import ssh_access
from scripts import update_card as host

PUB = (
    "ssh-ed25519 "
    + base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0 " + bytes(range(32))).decode()
)
ACCESS = {"user": "printops", "cidr": "172.20.50.0/24", "key": PUB}
SETTINGS = {"PRINTER_SSH_USER": "printops", "PRINTER_SSH_KEY": "/test/key.with.dots"}


class CardUpdate(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.boot = self.root / "boot"
        self.boot.mkdir()
        self.before = b"root=PARTUUID=1234abcd-02 rootfstype=ext4 rootwait cfg80211.ieee80211_regdom=GB\n"
        self.active = self.boot / "cmdline.txt"
        self.active.write_bytes(self.before)
        for name in ("config.txt", "kernel8.img", "bcm2710-rpi-zero-2-w.dtb"):
            (self.boot / name).touch()
        for name, data in {
            "usr/lib/m2026/cups-version": "2.4.10",
            "usr/lib/cups/backend/m2026": "backend",
            "usr/sbin/cupsd": "\x7fELFtest",
            "usr/share/cups/cupsd.conf.default": "stock",
            "etc/hostname": "lab-printer",
            "etc/cups/ppd/M2026.ppd": '*Product: "(Samsung Xpress M2026)"',
            "etc/cups/cupsd.conf": "BrowseDNSSDSubTypes _cups,_print,_universal\n\n",
            "etc/cups/printers.conf": (
                "<DefaultPrinter M2026>\nDeviceURI m2026://Samsung/M2020%20Series\n"
                "MakeModel Samsung Xpress M2026 - SPL3\nUUID urn:uuid:test\n"
            ),
        }.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
        self.data = host.build("lab-printer", "desk.example.test", self.root)
        sync = patch("os.sync")
        sync.start()
        self.addCleanup(sync.stop)

    def test_exact_restore_and_no_rearming(self):
        host.stage(self.boot, self.data)
        self.assertIn(update.HOOK, self.active.read_bytes())
        self.assertEqual((self.boot / update.PACKAGE).read_bytes(), self.data)
        with self.assertRaises(ValueError):
            host.stage(self.boot, self.data)
        update.disarm(self.boot)
        self.assertEqual(self.active.read_bytes(), self.before)
        self.assertFalse((self.boot / update.ORIGINAL).exists())
        self.assertNotIn(b"systemd.", self.active.read_bytes())

    def test_reject_other_boot_options_before_writes(self):
        for value in (
            b"",
            b"root=LABEL=other",
            self.before + b"bad",
            self.before.rstrip() + b" resize",
            self.before.rstrip() + b" systemd.unit=multi-user.target",
        ):
            self.active.write_bytes(value)
            with self.assertRaises(ValueError):
                host.stage(self.boot, self.data)
            self.assertFalse((self.boot / update.PACKAGE).exists())
            self.assertEqual(self.active.read_bytes(), value)

    def test_default_does_not_provision_ssh(self):
        with ZipFile(io.BytesIO(self.data)) as package:
            self.assertEqual(
                set(package.namelist()),
                {
                    "settings.json",
                    "__main__.py",
                    "rules.py",
                    "cupsd",
                    "M2026.ppd",
                    "LICENSE",
                },
            )
            self.assertEqual(
                set(json.loads(package.read("settings.json"))),
                {"hostname", "dashboard_host", "cups"},
            )

    def test_explicit_access_only_embeds_one_public_key(self):
        data = host.build(
            "lab-printer", None, self.root, dict(ACCESS, key=PUB + " private-comment\n")
        )
        with ZipFile(io.BytesIO(data)) as package:
            self.assertEqual(json.loads(package.read("settings.json"))["ssh"], ACCESS)
            self.assertNotIn(b"private-comment", package.read("settings.json"))
            self.assertIn("signed_update.py", package.namelist())
        for value in (
            "",
            "ssh-rsa xxx",
            "ssh-ed25519 abc",
            PUB + "\n" + PUB,
            "restrict " + PUB,
            "-----BEGIN OPENSSH PRIVATE KEY-----",
        ):
            with self.assertRaises(ValueError):
                ssh_access.public_key(value)

    def test_ssh_scope_and_account_validation(self):
        for key, values in {
            "user": (
                None,
                "root",
                "-any",
                "login\nPermitRootLogin yes",
                "*",
                "user@host",
            ),
            "cidr": (
                None,
                "",
                "*",
                "0.0.0.0/0",
                "127.0.0.0/8",
                "224.0.0.1/32",
                "8.8.8.8/32",
                "172.20.50.1/24",
                "172.20.50.0/24,any",
                "::/0",
            ),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    host.build("lab-printer", None, self.root, {**ACCESS, key: value})
        with self.assertRaises(ValueError):
            ssh_access.policy(dict(ACCESS, extra=True))
        scope = ssh_access.network("172.20.50.11/32")
        self.assertIn(
            "AllowUsers printops@" + scope, ssh_access.config("printops", scope)
        )
        with self.assertRaises(ValueError):
            host.ssh("lab-printer", {})
        with self.assertRaises(ValueError):
            host.key_path({"PRINTER_SSH_KEY": "relative.key"})

    def test_preserve_runtime_queue_and_refuse_custom_configs(self):
        def configure(stock, dashboard=None):
            return "BrowseDNSSDSubTypes _print,_universal\n" + (dashboard or "")

        with ZipFile(io.BytesIO(self.data)) as package:
            with self.assertRaises(ValueError):
                update.replacements(self.root, package, "2.4.11", configure)
            replacement = update.replacements(
                self.root, package, "2.4.10+b1", configure
            )
            queues = replacement[self.root / "etc/cups/printers.conf"]
            self.assertIn(b"UUID urn:uuid:test", queues)
            self.assertNotIn(b"SPL3", queues)
            (self.root / "etc/cups/cupsd.conf").write_text("custom")
            with self.assertRaises(ValueError):
                update.replacements(self.root, package, "2.4.10", configure)

    def test_change_dashboard_only_on_an_intact_generated_policy(self):
        from pi.cups import configure

        stock = """Browsing No
WebInterface No
Listen localhost:631
IdleExitTimeout 60
MaxLogSize 0
<Location />
  Order allow,deny
</Location>
"""
        (self.root / "usr/share/cups/cupsd.conf.default").write_text(stock)
        path = self.root / "etc/cups/cupsd.conf"
        for before, after in (
            (None, "desk.example.test"),
            ("desk.example.test", "other.example.test"),
            ("other.example.test", None),
            (None, None),
        ):
            data = host.build("lab-printer", after, self.root)
            current = configure(stock, before) + "\n"
            path.write_text(current)
            with (
                self.subTest(before=before, after=after),
                ZipFile(io.BytesIO(data)) as package,
            ):
                files = update.replacements(self.root, package, "2.4.10", configure)
                self.assertEqual(files[path], (configure(stock, after) + "\n").encode())
                path.write_text(current + "ServerAlias malicious.test\n")
                with self.assertRaises(ValueError):
                    update.replacements(self.root, package, "2.4.10", configure)

    def test_failed_validation_restores_both_files_and_modes(self):
        targets = {
            self.root / "usr/sbin/cupsd": b"changed",
            self.root / "etc/cups/cupsd.conf": b"changed",
        }
        originals = {p: p.read_bytes() for p in targets}
        binary = self.root / "usr/sbin/cupsd"
        binary.chmod(0o755)
        backup = self.root / "recovery"

        def reject():
            self.assertEqual({p: p.read_bytes() for p in targets}, targets)
            raise RuntimeError("invalid scheduler")

        with self.assertRaisesRegex(RuntimeError, "invalid scheduler"):
            update.install(targets, backup, reject)
        self.assertEqual(binary.stat().st_mode & 0o777, 0o755)
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)
            self.assertEqual((backup / path.name).read_bytes(), data)

    def test_live_update_pins_host_and_signs_the_exact_bytes(self):
        with (
            patch("subprocess.check_output", return_value=b"sig") as sign,
            patch("subprocess.run") as send,
        ):
            host.send(self.data, SETTINGS)
            self.assertIn(Path(SETTINGS["PRINTER_SSH_KEY"]), sign.call_args.args[0])
            self.assertEqual(sign.call_args.kwargs["input"], self.data)
            self.assertIn("m2026-update", sign.call_args.args[0])
            cmd = send.call_args.args[0]
            self.assertIn(SETTINGS["PRINTER_SSH_KEY"], cmd)
            for setting in (
                "StrictHostKeyChecking=yes",
                "IdentitiesOnly=yes",
                "ForwardAgent=no",
                "PasswordAuthentication=no",
                "KbdInteractiveAuthentication=no",
                "BatchMode=yes",
            ):
                self.assertIn(setting, cmd)
            self.assertEqual(
                cmd[-4:],
                ["printops@lab-printer.local", "sudo", "-n", ssh_access.INSTALLER],
            )
            self.assertEqual(
                send.call_args.kwargs["input"], b"\0\0\0\x03sig" + self.data
            )
            with self.assertRaises(ValueError):
                host.send(host.build("lab-printer", None, self.root, ACCESS), SETTINGS)
            sign.assert_called_once()
            send.assert_called_once()

    def test_mac_checks_attachment_again_before_staging(self):
        disk = {
            "MountPoint": str(self.boot),
            "VolumeName": "bootfs",
            "FilesystemType": "msdos",
            "DeviceIdentifier": "disk9s1",
            "ParentWholeDisk": "disk9",
        }
        with (
            patch("sys.platform", "darwin"),
            patch("subprocess.check_output", return_value=plistlib.dumps(disk)),
            patch.object(host, "inspect", side_effect=[("one",), ("two",)]),
            patch("subprocess.run") as eject,
        ):
            with self.assertRaisesRegex(ValueError, "Card changed"):
                host.on_mac(self.boot, self.data)
            self.assertEqual(self.active.read_bytes(), self.before)
            self.assertFalse((self.boot / update.PACKAGE).exists())
            eject.assert_not_called()

    def test_busy_queue_returns_to_accepting_without_stopping_services(self):
        with (
            patch(
                "subprocess.check_output",
                side_effect=["M2026 accepting requests", "", "M2026-123", ""],
            ) as cups,
            patch("subprocess.run") as run,
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "queue to empty"),
                update.pause_printing(),
            ):
                self.fail("Updater ran with an active job")
            self.assertTrue(
                all(c.args[0][1] == "is-active" for c in run.call_args_list)
            )
            self.assertEqual(cups.call_args.args[0], ("cupsaccept", "M2026"))
