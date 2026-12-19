"""Read the same USB diagnostics document as Samsung Printer Diagnostics.

The document contains equipment and cartridge identifiers. Never log the XML.
Only allowlisted, typed fields are included in the exported summary.
"""

import datetime
import math
import re
import struct

from .settings import system_build, xml
from .usbio import MAX_READ, DeviceError


def _label(node, path):
    value = node.findtext(path, "")
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}", value) else None


def _integer(node, path, maximum=2**32 - 1):
    raw = node.findtext(path, "")
    if re.fullmatch(r"[0-9]{1,10}", raw):
        value = int(raw)
        if value <= maximum:
            return value
    return None


def _date(node, path):
    try:
        return datetime.date.fromisoformat(node.findtext(path, "")).isoformat()
    except ValueError:
        return None


def _coverage(toner):
    try:
        value = float(toner.findtext("AverageAreaCoverage", ""))
        if math.isfinite(value) and 0 <= value <= 100:
            return value
    except ValueError:
        pass
    return None


def parse(data, identifiers=False):
    doc = xml(data, "root").find("AMPV")
    if doc is None or doc.findtext("MDL") != "M2020 Series":
        raise DeviceError("Unknown diagnostics document")
    result = {
        "diagnostics_version": _label(doc, "CurrentVersion"),
        "system_firmware": system_build(doc.findtext("SystemFirmwareVersion")),
        "region": _label(doc, "country"),
        "country_index": _integer(doc, "CountryIndex", 255),
        "hardware_support": {
            key: {"Support": True, "NotSupport": False}.get(doc.findtext(tag))
            for key, tag in [
                ("network", "NETWORK"),
                ("wireless", "WIRELESS"),
                ("automatic_document_feeder", "ADF"),
                ("fax", "FAX"),
                ("automatic_duplex", "DUPLEX"),
                ("disk", "HDD"),
            ]
        },
        "error_format": _label(doc, "ERRORINFO/ERRORTYPE"),
        "installed": _date(doc, "SystemInstalledDate"),
        "total": _integer(doc, "Count/DevTotalMonoCount"),
        "prints": _integer(doc, "USAGECOUNTER/Total/Print/MonoSimplex"),
        "reports": _integer(doc, "USAGECOUNTER/Total/Report/MonoSimplex"),
        "maintenance": {},
    }
    if identifiers:
        result["serial"] = doc.findtext("GeneralSerialNumber")
    # Samsung Printer Diagnostics looks here for concurrent service codes.
    # The printer can omit the entire list, even with ERRORTYPE present.
    # Never export free-form descriptions, identifiers or historical logs.
    errors = doc.find("ERRORINFO/CURRENTERRORS")
    if result["error_format"] == "STANDARD" and errors is not None:
        codes = []
        for item in errors.iterfind("CURRENTERRORSTATUS/ERRORCODE"):
            code = (item.text or "").strip()
            if (
                re.fullmatch(r"[0-9A-Z][0-9]-[0-9][0-9A-Z]{3}", code)
                and code not in codes
            ):
                codes.append(code)
            if len(codes) == 32:
                break
        if codes:
            result["current_error_codes"] = codes
    toner = doc.find("Supplies/Toner[Color='K']")
    if toner is not None:
        model = toner.findtext("ModelID", "")
        result["cartridge"] = {
            "model": model if re.fullmatch(r"MLT-[A-Z0-9]{1,16}", model) else None,
            "vendor": _label(toner, "VendorName"),
            "supplier": _label(toner, "SupplierID"),
            "installed": _date(toner, "InstalledDate"),
            "impressions": _integer(toner, "Impression"),
            "level_percent": _integer(toner, "Level", 100),
            "average_coverage_percent": _coverage(toner),
            "used_dot_percent": _integer(toner, "UsedDotPercent", 100),
            "capacity": _integer(toner, "Capacity"),
            "target_dot": _integer(toner, "TargetDot"),
        }
        if identifiers:
            result["cartridge"]["serial"] = toner.findtext("SerialNumber")
    parts = {
        "Fuser Life": "fuser",
        "Transfer Roller Life": "transfer_roller",
        "Pick-up Roller Life": "pickup_roller",
    }
    for part in doc.findall("Supplies/CONSUMABLES/param"):
        name = parts.get(part.get("name"))
        if name:
            result["maintenance"][name] = {
                "impressions": _integer(part, "IMPRESSION"),
                "rated_life": _integer(part, "LIFE"),
            }
    return result


def read_usage(usb, identifiers=False):
    # 0x1b91, object 6. Unlike object 3 (icon), the XML data requires a
    # second query following the length reply.
    length_request = struct.pack(">IIII", 0x1B910000, 6, 1, 0)
    header = usb.exchange(length_request, 16)
    n = int.from_bytes(header[12:], "big")
    if header[:12] != length_request[:12] or not 0 < n <= MAX_READ:
        raise DeviceError("Printer diagnostics unavailable")
    return parse(
        usb.exchange(struct.pack(">IIII", 0x1B910000, 6, 2, 0), n), identifiers
    )
