"""Public setting names and the M2026's USB IDS vocabulary.

Only the fixed fields below can be written. Configuration files never provide
XML, report buttons or USB commands. Device-supplied limits can only narrow the
ranges that were verified on this model.
"""

import datetime
import re
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from .usbio import MAX_READ, DeviceError


@dataclass(frozen=True)
class Field:
    name: str
    minimum: int = 0
    maximum: int = 0
    choices: tuple = ()

    def encode(self, value):
        if self.choices:
            for friendly, wire in self.choices:
                if type(value) is type(friendly) and value == friendly:
                    return wire
            allowed = ", ".join(str(k).lower() for k, _ in self.choices)
            raise ValueError(f"{self.name} accepts {allowed}")
        if type(value) is not int or not self.minimum <= value <= self.maximum:
            raise ValueError(
                f"{self.name} requires an integer from {self.minimum} to {self.maximum}"
            )
        return str(value)

    def decode(self, raw):
        if self.choices:
            for friendly, wire in self.choices:
                if raw == wire:
                    return friendly
            raise ValueError("Unknown device choice")
        value = int(raw)
        self.encode(value)
        return value


FIELDS = {
    "sleep_minutes": Field("PowerSave", 1, 60),
    "auto_power_off": Field("AutoPowerOff", choices=((False, "Off"), (True, "On"))),
    "power_off_minutes": Field("AutoPoweroffTimeout", 5, 240),
    "job_timeout_seconds": Field("JobTimeout", 15, 300),
    "altitude": Field(
        "AltitudeAdjustment",
        choices=tuple(
            (v.lower(), "AltitudeAdjustment_" + v)
            for v in ("Normal", "High1", "High2", "High3", "High4")
        ),
    ),
    "toner_alert": Field(
        "TonerLowAlert",
        choices=((False, "TonerLowAlert_Off"), (True, "TonerLowAlert_On")),
    ),
    "toner_alert_percent": Field("TonerLowAlertLevel", 1, 30),
    "top_margin_mm": Field("CommonSimplexTopMargin", -20, 20),
    "left_margin_mm": Field("CommonSimplexLeftMargin", -20, 20),
    "black_density": Field("PrintDensityBlack", -10, 10),
}

REPORTS = {
    "configuration": "PrintConfigurationPage",
    "supplies": "PrintSuppliesInformation",
    "usage": "PrintUsagesPages",  # Firmware spelling
}


def validate(changes):
    if not isinstance(changes, dict) or changes.keys() - FIELDS.keys():
        raise ValueError("Unknown printer setting. See config.example.yaml")
    for key, value in changes.items():
        FIELDS[key].encode(value)
    for switch, dependent in (
        ("auto_power_off", "power_off_minutes"),
        ("toner_alert", "toner_alert_percent"),
    ):
        if changes.get(switch) is False and dependent in changes:
            raise ValueError(f"Cannot set {dependent} with {switch} disabled")
    return changes


def parse_pairs(pairs):
    result = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or key not in FIELDS or key in result:
            raise ValueError(
                "Expected distinct name=value pairs. Use ./printer settings to list names"
            )
        if value in ("true", "false"):
            value = value == "true"
        elif not FIELDS[key].choices:
            try:
                value = int(value)
            except ValueError:
                raise ValueError(f"{key} must be an integer") from None
        result[key] = value
    return validate(result)


def xml(data, root):
    if len(data) > MAX_READ or b"<!" in data or b"\0" in data:
        raise DeviceError("Invalid printer XML")
    try:
        tree = ET.fromstring(data.decode("utf-8"))
    except (UnicodeError, ET.ParseError, ValueError):
        raise DeviceError("Unreadable printer XML") from None
    if tree.tag != root:
        raise DeviceError("Unexpected printer XML document")
    return tree


def system_build(raw):
    """Keep only an M2020 build tag and date from IDS or usage XML."""
    value = " ".join((raw or "").split()).removeprefix("M2020_")
    match = re.fullmatch(
        r"V[0-9](?:\.[0-9]{2}){3} ([A-Z]{3})-([0-9]{2})-([0-9]{4})", value
    )
    if not match:
        return None
    month, day, year = match.groups()
    # Firmware tags use English month names regardless of the host locale.
    months = [
        "JAN",
        "FEB",
        "MAR",
        "APR",
        "MAY",
        "JUN",
        "JUL",
        "AUG",
        "SEP",
        "OCT",
        "NOV",
        "DEC",
    ]
    try:
        datetime.date(int(year), months.index(month) + 1, int(day))
    except ValueError:
        return None
    return value


def read_document(usb, code):
    if code not in (0xF4, 0xF5):
        raise ValueError("Unknown device document")
    prefix = b"\x1b$" + bytes([code])
    header = usb.exchange(prefix + bytes(7), 10)
    if len(header) != 10 or header[:6] != prefix + b"\0\0\1":
        raise DeviceError("Device did not acknowledge the XML query")
    length = int.from_bytes(header[6:], "big")
    if not 0 < length <= MAX_READ:
        raise DeviceError("Invalid printer XML size")
    return xml(usb.exchange(prefix + b"\1" + bytes(6), length), "root")


def maintenance(info):
    """List controls provided by this unit without ever executing a new one."""
    buttons, cleaning = set(), set()
    for node in info.iter():
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", node.tag):
            continue
        if node.get("TYPE") == "BUTTON":
            buttons.add(node.tag)
        if node.get("TYPE") not in (
            "BUTTON",
            "COMBOBOX",
            "CHECKBOX",
            "INTEGER",
            "RADIOBUTTON",
        ):
            continue
        label = " ".join(
            (node.tag, node.get("STRING", ""), node.get("BUTTONLABEL", ""))
        )
        if re.search(r"clean|purge|wipe", label, re.IGNORECASE):
            cleaning.add(node.tag)
    return {"buttons": sorted(buttons), "cleaning_controls": sorted(cleaning)}


def read_settings(usb):
    info = read_document(usb, 0xF5).find("IDSInfo")
    about = info.find("About[@MDL='M2020 Series']") if info is not None else None
    if about is None:
        raise DeviceError("No matching M2020 settings document")
    current, factory, limits = {}, {}, {}
    for key, field in FIELDS.items():
        nodes = info.findall(".//" + field.name)
        if len(nodes) != 1:
            continue
        node = nodes[0]
        try:
            if field.choices:
                if node.get("TYPE") not in ("COMBOBOX", "CHECKBOX"):
                    continue
                choices = [
                    name
                    for name, value in field.choices
                    if node.find(value) is not None
                ]
                if not choices:
                    continue
                limits[key] = choices
            else:
                if node.get("TYPE") != "INTEGER" or node.get("STEP") != "1":
                    continue
                limits[key] = [
                    max(field.minimum, int(node.attrib["MIN"])),
                    min(field.maximum, int(node.attrib["MAX"])),
                ]
            current[key] = field.decode(node.attrib["CURRENT"])
            factory[key] = field.decode(node.attrib["FACTORY"])
        except (KeyError, ValueError):
            for target in (current, factory, limits):
                target.pop(key, None)
    reports = [
        name
        for name, cmd in REPORTS.items()
        if info.find(f"Information/System/{cmd}[@TYPE='BUTTON']") is not None
    ]
    return {
        "system_firmware": system_build(about.get("OSVERSION")),
        "current": current,
        "factory": factory,
        "limits": limits,
        "reports": reports,
        "maintenance": maintenance(info),
    }


def plan(snapshot, changes):
    validate(changes)
    current = snapshot["current"]
    pending = {}
    for key, value in changes.items():
        if key not in current:
            raise DeviceError(f"Firmware does not expose {key}")
        bounds = snapshot["limits"][key]
        allowed = (
            value in bounds if FIELDS[key].choices else bounds[0] <= value <= bounds[1]
        )
        if not allowed:
            raise DeviceError(f"Requested {key} outside firmware limits")
        if current[key] != value:
            pending[key] = value
    for switch, dependent in (
        ("auto_power_off", "power_off_minutes"),
        ("toner_alert", "toner_alert_percent"),
    ):
        if dependent in pending and not changes.get(switch, current.get(switch)):
            raise DeviceError(f"Enable {switch} before setting {dependent}")
    return pending


def _send(usb, entries):
    # IDS changes are flat and contain only modified keys.
    root = ET.Element("root")
    info = ET.SubElement(root, "IDSInfo")
    for name, value in entries:
        ET.SubElement(info, name, CURRENT=value)
    body = b'<?xml version="1.0" encoding="UTF-8" ?>' + ET.tostring(
        root, encoding="utf-8"
    )
    prefix = b"\x1b$\xf5\x02\0\0"
    reply = usb.exchange(prefix + len(body).to_bytes(4, "big") + body, 10)
    # This firmware acknowledges a successful IDS action with a big-endian
    # result of one. A transport timeout is ambiguous. Never retry a report.
    if reply != prefix[:4] + b"\0\1\0\0\0\1":
        raise DeviceError("Printer did not confirm the command. Check before retrying")


def apply(usb, snapshot, changes):
    pending = plan(snapshot, changes)
    if not pending:
        return snapshot
    _send(
        usb, [(f.name, f.encode(pending[k])) for k, f in FIELDS.items() if k in pending]
    )
    updated = read_settings(usb)
    if any(updated["current"].get(k) != v for k, v in pending.items()):
        raise DeviceError(
            "Read-back did not confirm all settings. Check before retrying"
        )
    return updated


def report(usb, name):
    if name not in REPORTS or name not in read_settings(usb)["reports"]:
        raise DeviceError("Report unavailable on this printer")
    _send(usb, [(REPORTS[name], "PRESSED")])
