"""Synthetic firmware metadata only. Tests have no dependency on Samsung files."""

import argparse
import hashlib
import io
import json
import random
import struct
import tempfile
import unittest
import zipfile
import zlib
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from driver import control, firmware, settings, usage

BUILD = "V3.00.01.10 AUG-24-2015"
NEWER = "V3.00.01.15 NOV-10-2016"


def image(payload=b"test data only"):
    header = bytearray(120)
    header[:52] = b"\x1b%-12345X@PJL\r\n@PJL FIRMWARE =KERNEL          \r\n$VER"
    header[52:79] = b"V3.00.01.15     NOV-10-2016"
    header[88:96] = b"1000$KER"
    header[96:104] = len(payload).to_bytes(8, "big")
    return bytes(header) + payload


def sample():
    return {
        "connected": True,
        "device": {
            "model": "M2020 Series",
            "firmware": {
                "Main": "M2020_" + BUILD,
                "SPL": "SPL 5.93 06-09-2014",
                "Other": "PRIVATE",
            },
            "serial": "PRIVATE",
        },
        "link": {"interface_count": 1, "dfu_interface": False},
        "usage": {"system_firmware": BUILD, "region": "GERMANY", "serial": "PRIVATE"},
        "settings": {"system_firmware": BUILD, "current": {"secret": "PRIVATE"}},
    }


class Firmware(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "update.zip"

    def test_build_tag_uses_device_fields_only(self):
        tag = b"V3.00.01.10     AUG-24-2015"
        info = (
            b'<root><IDSInfo><About MDL="M2020 Series" OSVERSION="'
            + tag
            + b'" PRIVATE="x"/></IDSInfo></root>'
        )
        report = (
            b"<root><AMPV><MDL>M2020 Series</MDL><SystemFirmwareVersion>"
            + tag
            + b"</SystemFirmwareVersion></AMPV></root>"
        )
        with patch.object(
            settings, "read_document", return_value=settings.xml(info, "root")
        ):
            obj = settings.read_settings(None)
        self.assertEqual(obj["system_firmware"], BUILD)
        self.assertEqual(usage.parse(report)["system_firmware"], BUILD)
        for value in (
            None,
            "hello",
            "M2020W_" + BUILD,
            BUILD + " PRIVATE",
            "V3.00.01.10 FEB-29-2015",
        ):
            self.assertIsNone(settings.system_build(value))

    def test_version_disagreement_and_older_images(self):
        data = sample()
        found = firmware.inventory(data)
        self.assertEqual(found["agreement"], "confirmed")
        self.assertIsNone(found["usb_cleaning_advertised"])
        data["settings"]["maintenance"] = {"cleaning_controls": []}
        self.assertIs(firmware.inventory(data)["usb_cleaning_advertised"], False)
        data["settings"]["maintenance"]["cleaning_controls"] = ["PRIVATE"]
        advertised = firmware.inventory(data)
        self.assertIs(advertised["usb_cleaning_advertised"], True)
        self.assertNotIn("PRIVATE", json.dumps(advertised))
        self.assertEqual(
            found["readings"], dict.fromkeys(("FWV", "IDS", "AMPV"), BUILD)
        )
        self.assertNotIn("PRIVATE", json.dumps(found))
        data["settings"]["system_firmware"] = NEWER
        conflict = firmware.inventory(data)
        self.assertEqual(conflict["agreement"], "conflict")
        self.assertIsNone(conflict["build"])
        self.assertEqual(
            firmware.compare(conflict, {"matches_vendor_image": True}), "unverified"
        )
        del data["usage"], data["settings"], data["link"]
        legacy = firmware.inventory(data)
        self.assertEqual(legacy["agreement"], "single source")
        self.assertIsNone(legacy["dfu_interface"])
        data["device"]["firmware"]["Main"] = "PRIVATE"
        for invalid in [data, {}, {"device": None}, {**sample(), "connected": False}]:
            with self.assertRaises(ValueError):
                firmware.inventory(invalid)

    def test_read_only_raw_and_zip(self):
        raw = image()
        self.file.write_bytes(raw)
        hd = firmware.inspect_package(self.file)
        self.assertEqual(hd["build"], NEWER)
        self.assertEqual(hd["image_bytes"], len(raw))
        self.assertEqual(hd["payload_bytes"], len(raw) - 120)
        self.assertFalse(hd["matches_vendor_image"])
        self.assertEqual(
            firmware.compare(firmware.inventory(sample()), hd), "unverified"
        )
        with zipfile.ZipFile(self.file, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("software.exe", b"never execute")
            z.writestr("M2020_V3.00.01.10.hd", raw)
        known = next(iter(firmware.IMAGES.values()))
        with patch.dict(firmware.IMAGES, {hashlib.sha256(raw).hexdigest(): known}):
            package = firmware.inspect_package(self.file)
        self.assertTrue(package["matches_vendor_image"])
        self.assertFalse(package["matches_vendor_zip"])
        self.assertEqual(
            firmware.compare(firmware.inventory(sample()), package),
            "package version higher",
        )
        self.assertEqual(
            firmware.compare({"build": NEWER}, package), "same build label"
        )
        self.assertEqual(list(self.file.parent.iterdir()), [self.file])

    def test_reject_invalid_images_and_archives(self):
        raw = image()
        bad = [
            b"",
            b"PKgarbage",
            raw[:119],
            raw[:-1],
            raw + b"\0",
            b"!" + raw[1:],
            raw.replace(b"$KER", b"NONE"),
            raw.replace(b"NOV", b"XYZ"),
            raw.replace(b"2016", b"\xff016"),
            b"x" * (firmware.LIMIT + 1),
        ]
        for value in bad:
            self.file.write_bytes(value)
            with self.assertRaises(ValueError):
                firmware.inspect_package(self.file)
        for names in [[], ["wrong.txt"], ["first.hd", "second.hd"]]:
            with zipfile.ZipFile(self.file, "w") as z:
                for name in names:
                    z.writestr(name, raw)
            with self.assertRaises(ValueError):
                firmware.inspect_package(self.file)
        with zipfile.ZipFile(self.file, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("image.hd", b"x" * (firmware.LIMIT + 1))
        with self.assertRaises(ValueError):
            firmware.inspect_package(self.file)

    def test_archive_structure_and_damage(self):
        raw = image()
        with zipfile.ZipFile(self.file, "w") as archive:
            archive.writestr("source.bin", b"before")
            archive.writestr("firmware.hd", raw)
        vendor = {
            "archive": hashlib.sha256(self.file.read_bytes()).hexdigest(),
            "source": "fixture",
            "released": "2018-04-10",
            "change": "quality",
        }
        with patch.dict(firmware.IMAGES, {hashlib.sha256(raw).hexdigest(): vendor}):
            self.assertTrue(firmware.inspect_package(self.file)["matches_vendor_zip"])
            data = self.file.read_bytes().replace(b"test data", b"bad bytes")
            self.file.write_bytes(data)
            with self.assertRaises(ValueError):
                firmware.inspect_package(self.file)
        with zipfile.ZipFile(self.file, "w") as archive:
            link = zipfile.ZipInfo("image.hd")
            link.external_attr = 0o120777 << 16
            archive.writestr(link, raw)
        with self.assertRaises(ValueError):
            firmware.inspect_package(self.file)
        with zipfile.ZipFile(self.file, "w") as archive:
            archive.writestr("image.hd", raw)
            for i in range(32):
                archive.writestr(str(i), b"")
        with self.assertRaises(ValueError):
            firmware.inspect_package(self.file)

    def test_internal_engine_labels_only_on_recognized_images(self):
        def segment(body, name=b"DATA"):
            return b"$ZIP" + name + bytes(4) + zlib.compress(body) + b"\xff" * 8

        spl = b"SPL 5.93 06-09-2014\0eCmdDrawChar\0eCmdEndPage\0"
        engine = b"V1.00.09  08-13-2018\0EngIH Warmup Cleaning\0PRIVATE\0"
        blocks = {
            name: bytes(8) + b"0006scmsExample " + name.encode() + ver
            for name, ver in (
                ("EP", b" V0.85\0"),
                ("FUSER", b" V0.15\0"),
                ("PRINT", b" v1.0\0"),
                ("TR", b" V0.3\0"),
                ("MARGIN", b" V0.5\0"),
                ("PDIO", b" v0.1\0"),
            )
        }
        profiles = b"".join(blocks.values())
        raw = image(segment(spl, b"$EMU") + segment(engine) + segment(profiles))
        self.file.write_bytes(raw)
        with patch.object(firmware, "_component_summary") as read:
            self.assertNotIn("components", firmware.inspect_package(self.file))
            read.assert_not_called()
        known = next(iter(firmware.IMAGES.values()))
        with patch.dict(firmware.IMAGES, {hashlib.sha256(raw).hexdigest(): known}):
            report = firmware.inspect_package(self.file)
        parts = report["components"]
        self.assertEqual(parts["engine_version"], "1.00.09")
        self.assertEqual(parts["spl_version"], "SPL 5.93 06-09-2014")
        self.assertEqual(parts["named_spl_commands"], 2)
        self.assertEqual(parts["spl_sha256"], hashlib.sha256(spl).hexdigest())
        self.assertEqual(parts["engine_sha256"], hashlib.sha256(engine).hexdigest())
        self.assertEqual(
            parts["profile_sha256"],
            {name: hashlib.sha256(raw).hexdigest() for name, raw in blocks.items()},
        )
        self.assertEqual(parts["ep_profile"], "V0.85")
        self.assertEqual(parts["fuser_profile"], "V0.15")
        self.assertEqual(parts["engine_cleaning_states"], ["EngIH Warmup Cleaning"])
        self.assertNotIn("PRIVATE", json.dumps(report))
        with redirect_stdout(io.StringIO()) as out:
            control.display_firmware({"package": report})
        self.assertIn("EngIH Warmup Cleaning", out.getvalue())
        self.assertNotIn(parts["engine_sha256"], out.getvalue())
        self.assertNotIn("Internal cleaning stages found", out.getvalue())
        for bad in (
            raw.replace(b"$EMU", b"NONE"),
            raw + segment(engine),
            raw[:-12],
            raw.replace(zlib.compress(engine), b"corrupt"),
        ):
            self.assertIsNone(firmware._component_summary(bad))
        with patch.object(firmware, "SECTION_LIMIT", 24):
            self.assertIsNone(firmware._component_summary(raw))

    def test_state_table_requires_real_links_and_handlers(self):
        # Entirely invented addresses, state numbers and events. A string
        # on its own must never count as a reachable cleaning state.
        base = 0xA000
        module = bytearray(32)
        labels = ["Init", "Cleaning", "Idle"]
        pointers = []
        for label in labels:
            pointers.append(base + len(module))
            module.extend(b"EngIH Warmup " + label.encode() + b"\0")
        module.extend(bytes(-len(module) % 4))
        events = len(module)
        for before, after in [(10, 11), (11, 12)]:
            module.extend(struct.pack(">5I", before, 0, 3, after, 0))
        states = len(module)
        for state, pointer in enumerate(pointers, 10):
            module.extend(struct.pack(">6I", state, base + 16, 0, 0, pointer, 0))
        struct.pack_into(">I", module, 12, base + len(module))
        routes = firmware._state_routes(module, "Warmup", 3, 2)
        self.assertEqual(
            routes,
            {"Warmup Cleaning": {"from": ["Warmup Init"], "to": ["Warmup Idle"]}},
        )
        for offset in (12, events, events + 12, states + 16, states + 24 + 4):
            damaged = bytearray(module)
            struct.pack_into(">I", damaged, offset, 0)
            self.assertEqual(firmware._state_routes(damaged, "Warmup", 3, 2), {})
        self.assertFalse(firmware._state_routes(module, "Image", 3, 2))
        self.assertFalse(firmware._state_routes(module, "Warmup", 6, 7))
        self.assertFalse(firmware._state_routes(module, "System", 3, 2))

        # A system-level wake transition can lead straight to standby.
        for offset, name in zip(pointers, ("Warmup", "Sleep", "Standby")):
            data = b"EngSM " + name.encode() + b"\0"
            module[offset - base : offset - base + len(data)] = data
        self.assertEqual(
            firmware._state_routes(module, "System", 3, 2),
            {"Sleep": {"from": ["Warmup"], "to": ["Standby"]}},
        )

    def test_inconsistent_cli_flags_fail_before_opening_anything(self):
        with (
            patch.object(control, "connect") as usb,
            patch.object(control.ipp, "remote_snapshot") as lan,
            patch.object(firmware, "inspect_package") as file_read,
            redirect_stderr(io.StringIO()),
        ):
            for args in (
                ["firmware", "--offline"],
                [
                    "firmware",
                    "--offline",
                    "--package",
                    "path",
                    "--host",
                    "lab-printer.local",
                ],
                ["usb-jobs", "--host", "lab-printer.local", "--identifiers"],
            ):
                with (
                    patch("sys.argv", ["printer", *args]),
                    self.assertRaises(SystemExit) as exc,
                ):
                    control.main()
                self.assertEqual(exc.exception.code, 2)
            usb.assert_not_called()
            lan.assert_not_called()
            file_read.assert_not_called()

    def test_offline_never_touches_printer_or_server(self):
        self.file.write_bytes(image())
        args = [
            "printer",
            "firmware",
            "--offline",
            "--package",
            str(self.file),
            "--json",
        ]
        with (
            patch("sys.argv", args),
            patch.object(control, "connect") as usb,
            patch.object(control.ipp, "remote_snapshot") as lan,
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(control.main(), 0)
        usb.assert_not_called()
        lan.assert_not_called()
        self.assertEqual(json.loads(out.getvalue())["package"]["build"], NEWER)
        self.assertNotIn("installed", json.loads(out.getvalue()))

    def test_pi_reads_and_invalid_package(self):
        args = argparse.Namespace(
            command="firmware", host="lab-printer.local", offline=False, package=None
        )
        with (
            patch.object(control, "connect") as usb,
            patch.object(control.ipp, "remote_snapshot", return_value=sample()) as lan,
        ):
            self.assertEqual(control.request(args)["installed"]["build"], BUILD)
            lan.assert_called_once_with(args.host)
            args.package = self.file
            args.host = None
            self.file.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                control.request(args)
            usb.assert_not_called()

    def test_local_parser_synthetic_inputs(self):
        rng = random.Random(2026)
        raw = image()
        with patch.object(control, "connect") as usb:
            for n in range(256):
                data = rng.randbytes(n)
                for buf in (data, b"PK" + data, raw[:n] + data):
                    self.file.write_bytes(buf)
                    try:
                        result = firmware.inspect_package(self.file)
                    except ValueError:
                        continue
                    self.assertFalse(result["matches_vendor_image"])
            usb.assert_not_called()
