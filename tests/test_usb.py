"""Synthetic transfers exercise the same functions used on a physical M2026."""

import ctypes
import json
import struct
import unittest
from unittest.mock import Mock, patch

from driver import settings, status, usage, usbio
from driver.usbio import MAX_READ, Busy, DeviceError, Missing

READY = bytes.fromhex("010101ff41000000")
SLEEP = bytes.fromhex("010103ff23000000")
IDS = b"""<root><IDSInfo><About MDL="M2020 Series"/>
<MachineSetup><General>
<PowerSave CURRENT="1" FACTORY="3" TYPE="INTEGER" MIN="1" MAX="45" STEP="1"/>
<AutoPowerOff TYPE="CHECKBOX" CURRENT="On" FACTORY="On"><Off/><On/></AutoPowerOff>
<AutoPoweroffTimeout CURRENT="60" FACTORY="120" TYPE="INTEGER" MIN="5" MAX="400" STEP="1"/>
</General></MachineSetup>
<Information><System><PrintUsagesPages TYPE="BUTTON"/></System></Information>
</IDSInfo></root>"""
AMPV = b"""<root><AMPV><MDL>M2020 Series</MDL>
<country>FRANCE</country><CountryIndex>2</CountryIndex><ADF>NotSupport</ADF>
<CurrentVersion>V1.6</CurrentVersion><GeneralSerialNumber>PRIVATE1</GeneralSerialNumber>
<SystemInstalledDate>2019-10-19</SystemInstalledDate>
<Count><DevTotalMonoCount>457</DevTotalMonoCount></Count>
<Supplies><Toner><Color>K</Color><SerialNumber>PRIVATE2</SerialNumber>
<ModelID>MLT-D000S</ModelID><InstalledDate>2020-04-04</InstalledDate>
<Level>71</Level><Capacity>1000</Capacity><Impression>290</Impression>
<AverageAreaCoverage>4.20</AverageAreaCoverage><UsedDotPercent>29</UsedDotPercent>
<VendorName>TEST</VendorName><SupplierID>EXAMPLE</SupplierID></Toner>
<CONSUMABLES><param name="Fuser Life"><LIFE>30000</LIFE><IMPRESSION>457</IMPRESSION>
</param></CONSUMABLES></Supplies>
<USAGECOUNTER><Total><Print><MonoSimplex>455</MonoSimplex></Print>
<Report><MonoSimplex>2</MonoSimplex></Report></Total></USAGECOUNTER>
</AMPV></root>"""
ACK = bytes.fromhex("1b24f502000100000001")


def document(data, cmd=0xF5):
    return [b"\x1b$" + bytes([cmd, 0, 0, 1]) + len(data).to_bytes(4, "big"), data]


class Device:
    def __init__(self, *, responses=(), states=(READY,), port=b"\x18"):
        self.responses = iter(responses)
        self.states = iter(states)
        self.port = port
        self.commands = []

    def link(self):
        return {"speed_mbps": 480}

    def control(self, cmd, size=8, **options):
        self.commands.append((cmd, size, options))
        if cmd == 2:
            return next(self.states)
        if cmd == 1 and options.get("printer_class"):
            if isinstance(self.port, Exception):
                raise self.port
            return self.port
        return next(self.responses)

    def send(self, data):
        self.commands.append(data)

    def receive(self, size):
        value = next(self.responses)
        assert len(value) == size
        return value

    def exchange(self, data, size):
        self.send(data)
        return self.receive(size)


class StatusTest(unittest.TestCase):
    def test_job_table_is_one_fixed_read_and_never_an_action(self):
        device = {"model": "M2020 Series", "mode": "SPL3,R000105", "commands": ["SPL"]}
        caps = {"monitor_features": ["ExtendedJobTableCode"]}
        rows = (
            bytes(5)
            + struct.pack(">IB", 0x12345678, 8)
            + bytes(60)
            + struct.pack(">IB", 23, 0xED)
        )
        usb = Device(responses=[bytes(75), rows, rows])
        self.assertEqual(
            status.usb_jobs(usb, device, caps),
            {"slots": 15, "occupied": 0, "entries": []},
        )
        public = status.usb_jobs(usb, device, caps)
        self.assertEqual(public["occupied"], 2)
        self.assertEqual(
            public["entries"],
            [
                {"slot": 2, "code": 8, "state": "preparing"},
                {"slot": 15, "code": 237, "state": "unknown"},
            ],
        )
        local = status.usb_jobs(usb, device, caps, identifiers=True)
        self.assertEqual([x["job_id"] for x in local["entries"]], [0x12345678, 23])
        self.assertEqual(usb.commands, [(5, 255, {"value": 0, "index": 0})] * 3)
        for dev, spec in [({}, caps), (device, {}), ({**device, "mode": "SPL2"}, caps)]:
            usb = Device()
            with self.assertRaises(DeviceError):
                status.usb_jobs(usb, dev, spec)
            self.assertEqual(usb.commands, [])

    def test_job_table_rejects_all_unexpected_lengths(self):
        sample = {
            "device": {
                "model": "M2020 Series",
                "mode": "SPL3,R000105",
                "commands": ["SPL"],
            },
            "supplies": {"monitor_features": ["ExtendedJobTableCode"]},
        }
        for length in range(256):
            if length == 75:
                continue
            result = sample.copy()
            usb = Device(responses=[bytes(length)])
            status.add_usb_jobs(usb, result)
            self.assertEqual(result["unavailable"], ["usb_jobs"])
            self.assertNotIn("usb_jobs", result)
            self.assertEqual(len(usb.commands), 1)
        for sentinel in (b"NOTSPPRT", b"MPS-MODE"):
            result = sample.copy()
            status.add_usb_jobs(Device(responses=[sentinel.ljust(75, b"\0")]), result)
            self.assertNotIn("usb_jobs", result)
        for err in (Missing(), Busy()):
            with self.assertRaises(type(err)):
                status.add_usb_jobs(Mock(control=Mock(side_effect=err)), sample)

    def test_status(self):
        usb = Device(states=[SLEEP])
        value = status.status(usb)
        self.assertEqual(value["state"], "sleep")
        self.assertEqual(value["toner_percent"], 35)
        self.assertEqual(
            value["port"], {"selected": True, "error": False, "paper_empty": False}
        )
        self.assertEqual(usb.commands, [(2, 8, {}), (1, 1, {"printer_class": True})])
        self.assertIsNone(status.status(Device(port=DeviceError()))["port"])
        with self.assertRaises(Missing):
            status.status(Device(port=Missing()))
        with self.assertRaises(Busy):
            status.require_idle(Device(states=[bytes.fromhex("010104ff23000000")]))

    def test_all_conditions(self):
        self.assertEqual(len(status.STATES), 34)
        for key, (state, reason, code, _) in status.STATES.items():
            raw = b"\x01" + bytes.fromhex(key.ljust(6, "f")) + bytes([35, 0, 0, 0])
            sample = status.decode_status(raw)
            self.assertEqual(
                (sample["state"], sample["reason"], sample["service_code"]),
                (state, reason, code),
            )
            self.assertEqual(
                sample["toner_percent"], None if state in status.HIDE_TONER else 35
            )
        self.assertEqual(
            status.decode_status(bytes.fromhex("0408010120000000"))["service_code"],
            "U1-2340",
        )
        self.assertEqual(
            status.decode_status(bytes.fromhex("0403011f20000000"), 0x30)["state"],
            "paper-empty",
        )
        self.assertEqual(status.decode_status(READY, 0x10)["state"], "fault")
        self.assertEqual(
            status.decode_status(bytes.fromhex("0408030020000000"), 0x38)["state"],
            "cover-open",
        )
        self.assertEqual(status.decode_status(bytes([4]) * 8)["reason"], "other-error")
        self.assertIsNone(
            status.decode_status(READY[:4] + b"\xff" * 4)["toner_percent"]
        )
        for bad in (b"", b"NOTSPPRT", b"MPS-MODE", READY + b"\0"):
            with self.assertRaises(DeviceError):
                status.decode_status(bad)

    def test_selected_sleep_with_usb_warning_only_permits_reads(self):
        sample = status.decode_status(SLEEP, 0x90)
        self.assertEqual(sample["state"], "sleep-warning")
        self.assertEqual(sample["reason"], "other-warning")
        self.assertTrue(sample["port"]["error"])
        self.assertEqual(sample["toner_percent"], 35)
        usb = Device(states=[SLEEP] * 3, port=b"\x90")
        self.assertEqual(status.require_idle(usb, read_only=True), sample)
        for action in (status.require_idle, status.wake):
            with self.assertRaises(Busy):
                action(usb)
        self.assertFalse(any(isinstance(cmd, bytes) for cmd in usb.commands))
        for raw, port, expected in (
            (SLEEP, 0x98, "sleep"),
            (SLEEP, 0xB0, "paper-empty"),
            (SLEEP, 0x80, "fault"),
            (READY, 0x90, "fault"),
            (b"\x04" + SLEEP[1:], 0x90, "fault"),
            (bytes.fromhex("0408030020000000"), 0x90, "cover-open"),
        ):
            with self.subTest(raw=raw, port=port):
                self.assertEqual(status.decode_status(raw, port)["state"], expected)

    def test_wake_has_no_page(self):
        with (
            patch("driver.status.time.sleep"),
            patch.object(
                status,
                "identity",
                return_value={"mode": "SPL3,R000105", "commands": ["SPL"]},
            ),
        ):
            usb = Device(states=[SLEEP, READY])
            self.assertEqual(status.wake(usb)["state"], "ready")
            data = usb.commands[2]
            self.assertEqual(data.count(b"\x1b%-12345X"), 3)
            self.assertIn(b'@PJL JOB NAME="Wake"\r\n', data)
            self.assertIn(b"ENTER LANGUAGE=QPDL\r\n\t\x1b", data)
            self.assertIn(b'@PJL EOJ NAME="Wake"\r\n', data)
            self.assertNotIn(b"\x0c", data)
            already = Device()
            status.wake(already)
            self.assertEqual(len(already.commands), 2)
            with self.assertRaisesRegex(DeviceError, "not confirmed"):
                status.wake(Device(states=[SLEEP] * 25))
            sentinel = Device(states=[b"\xaa" * 8], responses=[b"NOTSPPRT"])
            with self.assertRaisesRegex(DeviceError, "does not support"):
                status.wake(sentinel)
            self.assertEqual(sentinel.commands[2], (0x99, 8, {}))

    def test_screen_event_input(self):
        for event in range(3):
            usb = Device(responses=[b"#" + bytes(6) + bytes([event])])
            self.assertEqual(status.button(usb), event)
            self.assertEqual(usb.commands, [(0x23, 8, {"value": 256})])
        for bad in (b"#", b"NOTSPPRT", b"#" + bytes(6) + b"\x03"):
            with self.assertRaises(DeviceError):
                status.button(Device(responses=[bad]))

    def test_device_id(self):
        data = b"MDL:M2020 Series;CMD:SPL,PIC;CID:SA_SPLV3_BW;SN:PRIVATE;"
        usb = Device(
            responses=[
                (len(data) + 2).to_bytes(2, "big") + data,
                b"CMD:SCR,AMPV,CI_19;",
                b"SPL Firmware Version@5.9;Other@PRIVATE;",
            ]
        )
        device = status.identity(usb)
        self.assertNotIn("PRIVATE", json.dumps(device))
        self.assertEqual(device["extensions"], ["SCR", "AMPV", "CI_19"])
        self.assertEqual(device["country_index"], 19)
        self.assertEqual(device["firmware"], {"SPL": "5.9"})
        with self.assertRaises(DeviceError):
            status.identity(Device(responses=[b"\0\x04NO"]))

    def test_monitor_chunks(self):
        table = b"""<StatusMonitorInfo><Capabilities PSU="TRUE"/><URL><TonerID>
        <Black>MLT-D000S</Black><Black>Ignored</Black></TonerID></URL>
        <PaperSizeTable><PaperSize name="A6" usbcode="12"/>
        <PaperSize name="N/A" usbcode="255"/></PaperSizeTable>
        <Status><Sleep/><Ready/></Status></StatusMonitorInfo>"""
        header = b"\x1b#" + len(table).to_bytes(4, "big") + bytes(2)
        usb = Device(responses=[header, table[:255], table[255:].ljust(255, b"\0")])
        info = status.monitor_info(usb)
        self.assertEqual(info["paper"], ["A6"])
        self.assertEqual(info["monitor_features"], ["PSU"])
        self.assertEqual(info["status_codes"], 2)
        self.assertEqual(info["cartridges"], ["MLT-D000S"])
        self.assertEqual(usb.commands[-1], (13, 255, {"value": 2}))
        with self.assertRaisesRegex(DeviceError, "Truncated"):
            status.monitor_info(Device(responses=[header, table[:250]]))

    def test_capabilities_and_icon(self):
        hw = b'<root><DeviceCapability><HardwareInfo><Mono><Black/></Mono><Print type="Laser"/><TraySpec><Tray/></TraySpec></HardwareInfo></DeviceCapability></root>'
        usb = Device(responses=[*document(hw, 0xF4), bytes(8)])
        result = status.capabilities(usb)
        self.assertTrue(result["black_only"] and result["laser"])
        self.assertIs(result["job_accounting"], False)
        self.assertEqual(result["trays"], 1)
        gif = b"GIF89a" + bytes(7) + b";"
        prefix = struct.pack(">III", 0x1B910000, 3, 1)
        header = prefix + len(gif).to_bytes(4, "big")
        usb = Device(responses=[header, gif])
        self.assertEqual(status.printer_icon(usb), gif)
        self.assertEqual(usb.commands, [prefix + bytes(4)])
        with self.assertRaises(DeviceError):
            status.printer_icon(Device(responses=[header, bytes(len(gif))]))

    def test_idle_scan_reads_maintenance_without_triggering_actions(self):
        for port, state in ((b"\x18", "sleep"), (b"\x90", "sleep-warning")):
            with self.subTest(port=port):
                self.check_sleep_scan(port, state)

    def check_sleep_scan(self, port, state):
        device_id = b"MDL:M2020 Series;CMD:SPL,PIC;CID:SA_SPLV3_BW;SN:PRIVATE;"
        table = b"<StatusMonitorInfo><Capabilities PSU='TRUE'/></StatusMonitorInfo>"
        hw = b"<root><DeviceCapability><HardwareInfo><Print type='Laser'/></HardwareInfo></DeviceCapability></root>"
        ids = IDS.replace(
            b"</System>",
            b'<PrintConfigurationPage TYPE="BUTTON"/><PrintSuppliesInformation TYPE="BUTTON"/></System>',
        )
        usb = Device(
            states=[SLEEP],
            port=port,
            responses=[
                (len(device_id) + 2).to_bytes(2, "big") + device_id,
                b"CMD:SCR,IDS,AMPV,RDS;",
                b"SPL Firmware Version@5.93;",
                b"\x1b#" + len(table).to_bytes(4, "big") + bytes(2),
                table,
                *document(hw, 0xF4),
                bytes(8),
                *document(ids),
                struct.pack(">IIII", 0x1B910000, 6, 1, len(AMPV)),
                AMPV,
            ],
        )
        result = status.inspect(usb)
        self.assertNotIn("unavailable", result)
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(result["state"], state)
        self.assertTrue(result["hardware"]["laser"])
        self.assertEqual(result["usage"]["total"], 457)
        self.assertEqual(
            result["settings"]["maintenance"],
            {"buttons": sorted(settings.REPORTS.values()), "cleaning_controls": []},
        )
        # Only size and document reads are allowed. No reports, settings
        # writes, clock probes, alternate images, or job data.
        self.assertEqual(
            [cmd for cmd in usb.commands if isinstance(cmd, bytes)],
            [
                b"\x1b$" + bytes([code, operation]) + bytes(6)
                for code in (0xF4, 0xF5)
                for operation in (0, 1)
            ]
            + [struct.pack(">IIII", 0x1B910000, 6, op, 0) for op in (1, 2)],
        )

    def test_firmware_gaps_do_not_lose_status(self):
        usb = Device(
            responses=[b"NOTSPPRT", b"NOTSPPRT", bytes(10), bytes(10), bytes(16)]
        )
        state = status.inspect(usb)
        self.assertEqual(state["state"], "ready")
        self.assertEqual(len(state["unavailable"]), 5)
        self.assertFalse(any(isinstance(cmd, bytes) for cmd in usb.commands))
        busy = Device(states=[bytes.fromhex("010104ff10000000")])
        self.assertEqual(status.inspect(busy)["state"], "printing")
        self.assertEqual(len(busy.commands), 2)

    def test_bulk_timeout_stops_scan(self):
        usb = Device(responses=[b"NOTSPPRT", b"NOTSPPRT"])
        usb.exchange = Mock(side_effect=usbio.TimedOut())
        with patch.object(
            status, "identity", return_value={"extensions": ["IDS", "AMPV"]}
        ):
            state = status.inspect(usb)
        self.assertTrue(state["diagnostics_timeout"])
        self.assertEqual(state["state"], "ready")
        self.assertIn("usage", state["unavailable"])
        self.assertEqual(usb.exchange.call_count, 1)

    def test_skip_unsupported_commands(self):
        usb = Device(states=[SLEEP])
        with patch.object(
            status, "identity", return_value={"mode": "SPL2", "commands": ["SPL"]}
        ):
            with self.assertRaises(DeviceError):
                status.wake(usb)
            with self.assertRaises(DeviceError):
                status.require_support(usb, "IDS")
        self.assertEqual(len(usb.commands), 2)


class UsageTest(unittest.TestCase):
    def test_only_standard_current_service_codes(self):
        codes = [b"S2-4110", b"11-2T11", b"S2-4110", b"PRIVATE", b"BAD!", b" C2-1110 "]
        errors = (
            b"<ERRORINFO><ERRORTYPE>STANDARD</ERRORTYPE><CURRENTERRORS>"
            + b"".join(
                b"<CURRENTERRORSTATUS><ERRORCODE>" + code + b"</ERRORCODE>"
                b"<DETAIL>PRIVATE</DETAIL></CURRENTERRORSTATUS>"
                for code in codes
            )
            + b"</CURRENTERRORS><HISTORY><ERRORCODE>M2-1116</ERRORCODE></HISTORY></ERRORINFO>"
        )
        mock = AMPV.replace(b"</AMPV>", errors + b"</AMPV>")
        data = usage.parse(mock)
        self.assertEqual(data["current_error_codes"], ["S2-4110", "11-2T11", "C2-1110"])
        self.assertNotIn("PRIVATE", json.dumps(data))
        for missing in (AMPV, mock.replace(b"STANDARD", b"OTHER")):
            self.assertNotIn("current_error_codes", usage.parse(missing))

    def test_aggregate(self):
        prefix = struct.pack(">II", 0x1B910000, 6)
        usb = Device(responses=[prefix + struct.pack(">II", 1, len(AMPV)), AMPV])
        data = usage.read_usage(usb)
        self.assertEqual(
            usb.commands, [prefix + struct.pack(">II", i, 0) for i in [1, 2]]
        )
        self.assertEqual(data["total"], 457)
        self.assertEqual(data["total"], data["prints"] + data["reports"])
        self.assertEqual(data["cartridge"]["average_coverage_percent"], 4.2)
        self.assertEqual(
            data["maintenance"]["fuser"], {"impressions": 457, "rated_life": 30000}
        )
        self.assertEqual(data["region"], "FRANCE")
        self.assertIs(data["hardware_support"]["automatic_document_feeder"], False)
        self.assertIsNone(data["hardware_support"]["automatic_duplex"])
        self.assertNotIn("PRIVATE", json.dumps(data))
        private = usage.parse(AMPV, True)
        self.assertEqual(private["serial"], "PRIVATE1")
        self.assertEqual(private["cartridge"]["serial"], "PRIVATE2")

    def test_out_of_range(self):
        data = usage.parse(
            AMPV.replace(b"4.20", b"nan")
            .replace(b">71<", b">170<")
            .replace(b"2020-04-04", b"2020-02-31")
            .replace(b">457<", b">-1<")
        )
        for key in ["installed", "level_percent", "average_coverage_percent"]:
            self.assertIsNone(data["cartridge"][key])
        self.assertIsNone(data["total"])
        for bad in (
            b"<root/>",
            AMPV.replace(b"M2020", b"M5050"),
            b"x" * (MAX_READ + 1),
        ):
            with self.assertRaises(DeviceError):
                usage.parse(bad)


class SettingsTest(unittest.TestCase):
    def test_bounds_and_types(self):
        for key, field in settings.FIELDS.items():
            if field.choices:
                values = [value for value, _ in field.choices]
                bad = [0, 1, None, "bad"]
            else:
                values = [field.minimum, field.maximum]
                bad = [field.minimum - 1, field.maximum + 1, True, "1", 1.5]
            for value in values:
                change = {key: value}
                self.assertEqual(settings.validate(change), change)
                self.assertEqual(
                    settings.parse_pairs([key + "=" + str(value).lower()]), change
                )
                self.assertEqual(field.decode(field.encode(value)), value)
            for value in bad:
                with (
                    self.subTest(field=key, value=value),
                    self.assertRaises(ValueError),
                ):
                    settings.validate({key: value})
        for arg in (
            ["raw=<x/>"],
            ["sleep_minutes=1", "sleep_minutes=2"],
            ["toner_alert=False"],
            ["toner_alert=false", "toner_alert_percent=6"],
            ["black_density=inf"],
        ):
            with self.assertRaises(ValueError):
                settings.parse_pairs(arg)

    def test_preview_and_wire_limits(self):
        usb = Device(responses=document(IDS))
        values = settings.read_settings(usb)
        self.assertEqual(
            usb.commands,
            [
                bytes.fromhex("1b24f500000000000000"),
                bytes.fromhex("1b24f501000000000000"),
            ],
        )
        self.assertEqual(values["limits"]["power_off_minutes"], [5, 240])
        self.assertEqual(values["reports"], ["usage"])
        self.assertEqual(values["factory"]["sleep_minutes"], 3)
        self.assertEqual(
            settings.plan(values, {"auto_power_off": False, "sleep_minutes": 1}),
            {"auto_power_off": False},
        )
        for change in ({"sleep_minutes": 46}, {"altitude": "normal"}):
            with self.assertRaises(DeviceError):
                settings.plan(values, change)
        self.assertEqual(settings.apply(usb, values, {"sleep_minutes": 1}), values)
        self.assertEqual(len(usb.commands), 2)
        off = settings.read_settings(
            Device(responses=document(IDS.replace(b'CURRENT="On"', b'CURRENT="Off"')))
        )
        with self.assertRaises(DeviceError):
            settings.plan(off, {"power_off_minutes": 55})

    def test_maintenance_is_discovered_only(self):
        usb = Device(responses=document(IDS))
        info = settings.read_settings(usb)["maintenance"]
        self.assertEqual(
            info, {"buttons": ["PrintUsagesPages"], "cleaning_controls": []}
        )
        self.assertEqual(len(usb.commands), 2)
        # A different firmware could advertise additional options. Names
        # can appear in the inventory but never enter the write allowlist.
        extra = IDS.replace(
            b"</System>",
            b'<AutoCleanDrum TYPE="COMBOBOX"/><Service TYPE="BUTTON" STRING="Clean"/><Other TYPE="BUTTON"/></System>',
        )
        usb = Device(responses=document(extra))
        result = settings.read_settings(usb)
        self.assertEqual(
            result["maintenance"]["cleaning_controls"], ["AutoCleanDrum", "Service"]
        )
        self.assertEqual(result["reports"], ["usage"])
        self.assertEqual(len(usb.commands), 2)
        with self.assertRaises(ValueError):
            settings.plan(result, {"AutoCleanDrum": True})
        with self.assertRaises(DeviceError):
            settings.report(usb, "Service")
        self.assertEqual(len(usb.commands), 2)

    def test_persistent_changes_verified(self):
        desired = {"sleep_minutes": 7, "auto_power_off": False}
        changed = IDS.replace(b'CURRENT="1"', b'CURRENT="7"').replace(
            b'CURRENT="On"', b'CURRENT="Off"'
        )
        usb = Device(responses=[*document(IDS), ACK, *document(changed)])
        before = settings.read_settings(usb)
        after = settings.apply(usb, before, desired)
        self.assertEqual(after["current"], {**desired, "power_off_minutes": 60})
        wire = usb.commands[2]
        self.assertEqual(wire[:6], bytes.fromhex("1b24f5020000"))
        self.assertEqual(int.from_bytes(wire[6:10], "big"), len(wire) - 10)
        values = settings.xml(wire[10:], "root").find("IDSInfo")
        self.assertEqual(
            {p.tag: p.get("CURRENT") for p in values},
            {"PowerSave": "7", "AutoPowerOff": "Off"},
        )
        with self.assertRaisesRegex(DeviceError, "Read-back"):
            settings.apply(Device(responses=[ACK, *document(IDS)]), before, desired)

    def test_report_and_ambiguous_ack(self):
        usb = Device(responses=[*document(IDS), ACK])
        settings.report(usb, "usage")
        self.assertIn(b'<PrintUsagesPages CURRENT="PRESSED"', usb.commands[2])
        for bad in ["configuration", "other", "PrintUsagesPages"]:
            with self.assertRaises(DeviceError):
                settings.report(Device(responses=document(IDS)), bad)
        usb = Device(responses=[*document(IDS), ACK[:-1] + b"\x00"])
        with self.assertRaisesRegex(DeviceError, "did not confirm"):
            settings.report(usb, "usage")
        self.assertEqual(len(usb.commands), 3)

    def test_xml_and_lengths(self):
        for data in (
            b"<root>",
            b"<other/>",
            b"<!DOCTYPE root><root/>",
            b"<root>\x00</root>",
            b"<root>\xff</root>",
            bytes(MAX_READ + 1),
        ):
            with self.assertRaises(DeviceError):
                settings.xml(data, "root")
        for size in (0, MAX_READ + 1):
            usb = Device(
                responses=[bytes.fromhex("1b24f5000001") + size.to_bytes(4, "big")]
            )
            with self.assertRaises(DeviceError):
                settings.read_settings(usb)
            self.assertEqual(len(usb.commands), 1)
        for malformed in (b"<PowerSave/>", b'<PowerSave CURRENT="1"/>'):
            duplicate = IDS.replace(b"</General>", malformed + b"</General>")
            snapshot = settings.read_settings(Device(responses=document(duplicate)))
            self.assertNotIn("sleep_minutes", snapshot["current"])
        with self.assertRaises(DeviceError):
            settings.read_settings(
                Device(responses=document(IDS.replace(b"M2020", b"OTHER")))
            )


class TransportTest(unittest.TestCase):
    def test_descriptor_speed_and_power(self):
        config = bytes.fromhex(
            "09022000010100c0010904000002070102000705020200020a0705810200020a"
        )
        lib = Mock()
        lib.libusb_get_device_speed.return_value = 3
        usb = usbio.Transport(lib, None)
        with patch.object(
            usb, "_get", side_effect=[config, b"\x01\0", b"\x01\0", b"\0\0"]
        ):
            desc = usb.link()
        self.assertEqual(desc["speed_mbps"], 480)
        self.assertEqual(desc["interface_count"], 1)
        self.assertEqual(desc["alternate_settings"], 0)
        self.assertIs(desc["dfu_interface"], False)
        for protocol in (1, 2):
            extended = bytearray(config + bytes([9, 4, 1, 0, 0, 0xFE, 1, protocol, 0]))
            extended[2] = len(extended)
            with self.assertRaises(DeviceError):
                usbio.link_info(extended, 3)
            extended[4] = 2
            link = usbio.link_info(extended, 3)
            self.assertIs(link["dfu_interface"], True)
            self.assertEqual(link["interface_count"], 2)
            extended[4] = 1
            extended[-7:-5] = bytes([0, 1])
            self.assertEqual(usbio.link_info(extended, 3)["alternate_settings"], 1)
        self.assertEqual(desc["max_bus_current_ma"], 2)
        self.assertEqual(desc["input_packet_bytes"], 512)
        self.assertIs(desc["self_powered"], True)
        self.assertIs(desc["input_stalled"], True)
        self.assertIs(desc["output_stalled"], False)
        self.assertIs(desc["can_wake_host"], False)
        for bad in (
            config[:30],
            config.replace(b"\x07\x05", b"\x00\x05"),
            config.replace(b"\x81", b"\x82"),
        ):
            with self.assertRaises(DeviceError):
                usbio.link_info(bad, 3)

    def test_limits_before_transfer(self):
        lib = Mock()
        usb = usbio.Transport(lib, None)
        for f, args in [
            (usb.send, (b"",)),
            (usb.send, (bytes(4097),)),
            (usb.receive, (0,)),
            (usb.exchange, (b"a", MAX_READ + 1)),
            (usb.control, (2, 1025)),
        ]:
            with self.assertRaises(DeviceError):
                f(*args)
        self.assertFalse(lib.mock_calls)
        for value, exc in [
            (-4, Missing),
            (-6, Busy),
            (-7, DeviceError),
            (-9, DeviceError),
        ]:
            with self.assertRaises(exc):
                usbio._check(value)

    def test_fragmented_bulk(self):
        usb = usbio.Transport(None, None)
        chunks = iter([b"A" * 600, b"B" * 117])

        def read(endpoint, buf, timeout):
            self.assertEqual(endpoint, usbio.IN)
            self.assertEqual(len(buf) % 512, 0)
            piece = next(chunks)
            ctypes.memmove(buf, piece, len(piece))
            return len(piece)

        with patch.object(usb, "_bulk", side_effect=read):
            self.assertEqual(usb.receive(717), b"A" * 600 + b"B" * 117)
        for n in (0, 4):
            with (
                patch.object(usb, "_bulk", return_value=n),
                self.assertRaises(DeviceError),
            ):
                usb.receive(3)
        with (
            patch.object(usb, "_bulk", return_value=1),
            self.assertRaisesRegex(DeviceError, "Incomplete"),
        ):
            usb.send(b"12")
