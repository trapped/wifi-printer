"""M2026 status, class port bits and firmware-supplied diagnostics."""

import re
import struct
import time

from .settings import read_document, read_settings, xml
from .usage import read_usage
from .usbio import MAX_READ, Busy, DeviceError, Missing, TimedOut

# Samsung encodes the condition in bytes 1..3. Two-byte keys have the
# wildcard mask 00 FF FF 00 ... in the device's StatusMonitorInfo document.
# Keep a local copy of the meaning so a fast poll takes just two requests.
# Format: state, IPP reason, service code, user instruction.
STATES = {
    "0001": ("offline", "offline-error", None, "Check USB and power"),
    "0101": ("ready", None, None, "Ready"),
    "0103": ("sleep", None, None, "Sleeping, ready for a job"),
    "0104": ("printing", None, None, "Printing"),
    "0105": ("warming", "warming-up-report", None, "Warming up"),
    "010600": ("recovery", "other-report", None, "Running diagnostics"),
    "010601": (
        "recovery-temperature",
        "other-report",
        None,
        "Checking fuser temperature",
    ),
    "010602": ("recovery-laser", "other-report", None, "Checking the laser unit"),
    "030207": ("manual-empty", "media-empty-error", None, "Load the manual feeder"),
    "03010c": ("jam-bottom", "media-jam-error", None, "Check the lower paper path"),
    "03010e": ("jam-path", "media-jam-error", None, "Check the paper path"),
    "030119": ("jam-manual", "media-jam-error", None, "Clear the manual feed jam"),
    "030407": (
        "manual-mismatch",
        "media-needed-error",
        None,
        "Check manual feed paper size",
    ),
    "030507": (
        "manual-load",
        "media-needed-warning",
        None,
        "Load paper and press Print Screen",
    ),
    "030402": (
        "paper-mismatch",
        "media-needed-warning",
        "11-2T11",
        "Check the paper size in tray 1",
    ),
    "0554": ("toner-low", "toner-low-warning", "C2-1110", "Prepare a spare cartridge"),
    "0544f0": ("toner-worn", "toner-empty-error", "C2-1120", "Replace the cartridge"),
    "057cf0": (
        "toner-replace",
        "toner-low-warning",
        "C2-1150",
        "Replace the cartridge soon",
    ),
    "05a4f0": (
        "toner-empty",
        "toner-empty-error",
        "C2-1160",
        "Replace the empty cartridge",
    ),
    "0507f4": (
        "toner-missing",
        "marker-supply-empty-error",
        "C2-1410",
        "Install a cartridge",
    ),
    "0506f4": (
        "toner-incompatible",
        "marker-failure-error",
        "C2-1510",
        "Check cartridge compatibility",
    ),
    "05a9f0": (
        "toner-chip",
        "marker-failure-warning",
        "C2-1511",
        "Check cartridge recognition",
    ),
    "0588ff": ("toner-failure", "marker-failure-error", "C2-1711", "Cartridge fault"),
    "058cff": ("toner-failure", "marker-failure-error", "C2-1712", "Cartridge fault"),
    "030108": ("jam", "media-jam-error", "M2-1110", "Clear the internal paper jam"),
    "03011f": (
        "jam-or-empty",
        "media-jam-error",
        "M2-1116",
        "Check for a jam or empty tray, then close the cover",
    ),
    "083eff": ("paper-fault", "media-jam-error", "M2-1317", "Paper path needs service"),
    "080300": ("cover-open", "cover-open-error", "S2-4110", "Close the front cover"),
    "082eff": (
        "thermistor",
        "fuser-thermistor-open-error",
        "U1-2320",
        "Fuser sensor fault",
    ),
    "080102": (
        "fuser-cold",
        "fuser-under-temp-error",
        "U1-2330",
        "Fuser temperature too low",
    ),
    "080101": (
        "fuser-hot",
        "fuser-over-temp-error",
        "U1-2340",
        "Fuser temperature too high",
    ),
    "080202": ("laser-motor", "other-error", "U2-1112", "Laser unit motor fault"),
    "080201": ("laser-sync", "other-error", "U2-1113", "Laser synchronization fault"),
    "aaaaaa": ("deep-sleep", None, None, "Deep sleep"),
}
HIDE_TONER = {
    "offline",
    "deep-sleep",
    "toner-missing",
    "toner-incompatible",
    "toner-failure",
    "cover-open",
    "unknown",
}
UNKNOWN = ("unknown", "other-warning", None, "Unrecognized printer status")
IDLE = ("ready", "sleep", "toner-low", "toner-replace")
READABLE = (*IDLE, "sleep-warning")

# The M2020 Windows status monitor decodes the first four bytes of each
# entry as a big-endian job ID and the fifth as a Samsung status code.
# These IDs are independent of CUPS job numbers.
JOB_STATES = {
    1: "processing",
    2: "completed",
    3: "cancelled",
    4: "saved",
    5: "pending",
    6: "account-error-start",
    7: "account-error-end",
    8: "preparing",
}


def has_usb_jobs(device, supplies):
    return (
        device.get("model") == "M2020 Series"
        and supports(device, "SPL")
        and "ExtendedJobTableCode" in supplies.get("monitor_features", ())
    )


def usb_jobs(usb, device, supplies, identifiers=False):
    """Query the firmware table, never the adjacent job control operations."""
    if not has_usb_jobs(device, supplies):
        raise DeviceError("This device does not advertise the USB job table")
    # GetJobTable uses a 255-byte buffer. The M2026 returns 15 five-byte
    # records. Both setup fields must stay zero for this read.
    raw = usb.control(0x05, 255, value=0, index=0)
    if len(raw) != 75 or raw.startswith((b"NOTSPPRT", b"MPS-MODE")):
        raise DeviceError("Unexpected USB job table reply")
    entries = []
    for slot, (job_id, code) in enumerate(struct.iter_unpack(">IB", raw), 1):
        if not job_id and not code:
            continue
        entry = {"slot": slot, "code": code, "state": JOB_STATES.get(code, "unknown")}
        if identifiers:
            entry["job_id"] = job_id
        entries.append(entry)
    return {"slots": 15, "occupied": len(entries), "entries": entries}


def add_usb_jobs(usb, sample, identifiers=False):
    """Keep the other readings if an optional table read fails."""
    device, supplies = sample.get("device", {}), sample.get("supplies", {})
    if not has_usb_jobs(device, supplies):
        return
    try:
        sample["usb_jobs"] = usb_jobs(usb, device, supplies, identifiers)
    except (Busy, Missing):
        raise
    except DeviceError as exc:
        sample["unavailable"] = [*sample.get("unavailable", ()), "usb_jobs"]
        if isinstance(exc, TimedOut):
            sample["diagnostics_timeout"] = True


def decode_status(raw, port=None):
    if len(raw) != 8 or raw in (b"NOTSPPRT", b"MPS-MODE"):
        raise DeviceError("Status reply unavailable")
    key = raw[1:4].hex()
    state, reason, code, message = STATES.get(key, STATES.get(key[:4], UNKNOWN))
    if state == "unknown" and raw[0] == 4:
        reason = "other-error"
    toner = raw[4] if state not in HIDE_TONER and raw[4] <= 100 else None
    bits = None
    if port is not None:
        bits = {
            "selected": bool(port & 16),
            "paper_empty": bool(port & 32),
            "error": not bool(port & 8),
        }
        # Samsung's jam-or-empty code cannot distinguish these two. The
        # printer-class paper bit can resolve an empty tray when available.
        if bits["paper_empty"] and (
            state in IDLE or state in ("unknown", "jam-or-empty")
        ):
            state, reason, message = "paper-empty", "media-empty-error", "Load paper"
        elif port == 0x90 and raw[:4] == b"\x01\x01\x03\xff":
            # Seen after a reconnect during sleep. All four inventory reads
            # succeeded even with nError low. Keep the warning, and exclude
            # this state from wake, paper reports and settings writes.
            state, reason = "sleep-warning", "other-warning"
            message = "Sleeping with a USB warning. Check printer lights and cable."
        elif bits["error"] and state in IDLE:
            state, reason, message = "fault", "other-error", "Check printer lights"
    return {
        "connected": True,
        "state": state,
        "message": message,
        "reason": reason,
        "service_code": code,
        "toner_percent": toner,
        "port": bits,
        "raw_status": raw.hex(),
    }


def status(usb):
    raw = usb.control(2)
    try:
        port = usb.control(1, 1, printer_class=True)
    except (Busy, Missing):
        raise
    except DeviceError:
        port = b""
    return decode_status(raw, port[0] if len(port) == 1 else None)


def require_idle(usb, *, read_only=False):
    current = status(usb)
    if current["state"] not in (READABLE if read_only else IDLE):
        raise Busy(current["message"])
    return current


def _fields(raw, sep):
    result = {}
    for pair in raw.rstrip(b"\0").decode("ascii", "replace").split(";"):
        key, delim, value = pair.partition(sep)
        if delim and value.isprintable():
            result[key] = " ".join(value.split())
    return result


def monitor_info(usb):
    header = usb.control(0x0D)
    n = int.from_bytes(header[2:6], "big")
    if len(header) != 8 or header[:2] != b"\x1b#" or not 0 < n <= MAX_READ:
        raise DeviceError("Status table unavailable")
    pieces = bytearray()
    for offset in range(0, n, 255):
        block = usb.control(0x0D, 255, value=1 + offset // 255)
        if len(block) < min(255, n - offset):
            raise DeviceError("Truncated status table")
        pieces.extend(block)
    sm = xml(bytes(pieces[:n]), "StatusMonitorInfo")
    return {
        "cartridges": [
            x.text
            for x in sm.findall("URL/TonerID/Black")
            if re.fullmatch(r"MLT-[A-Z0-9]+", x.text or "")
        ],
        "paper": [
            item.get("name")
            for item in sm.findall("PaperSizeTable/PaperSize")
            if item.get("usbcode") != "255" and item.get("name")
        ],
        "status_codes": len(sm.findall("Status/*")),
        "tray_names": [
            t.get("name") for t in sm.findall("TrayName/Tray") if t.get("name")
        ],
        "monitor_features": [
            name
            for cap in sm.findall("Capabilities")
            for name, value in cap.attrib.items()
            if value == "TRUE"
        ],
    }


def identity(usb):
    raw = usb.control(0, 1024, printer_class=True)
    if len(raw) < 3 or int.from_bytes(raw[:2], "big") != len(raw):
        raise DeviceError("Malformed printer device ID")
    fields = _fields(raw[2:], ":")
    if fields.get("MDL") != "M2020 Series" or fields.get("CID") != "SA_SPLV3_BW":
        raise DeviceError("Unsupported printer identity")
    # Explicit selection excludes serial numbers, URLs and arbitrary fields.
    extra = _fields(usb.control(0xE0, 255, value=0x100), ":")
    fw = _fields(usb.control(0x56, 255, index=0x100), "@")
    extensions = extra.get("CMD", "").split(",")
    # Samsung's AMPV collector calls the CI_ extension the country index.
    countries = [int(x[3:]) for x in extensions if re.fullmatch("CI_[0-9]{1,3}", x)]
    return {
        "model": fields["MDL"],
        "id_status": fields.get("STATUS")
        if fields.get("STATUS") in ("READY", "BUSY", "IDLE", "ERROR")
        else None,
        "mode": fields.get("MODE"),
        "commands": fields.get("CMD", "").split(","),
        "extensions": extensions,
        "country_index": countries[0]
        if len(countries) == 1 and countries[0] <= 255
        else None,
        "firmware": {
            k: fw[k + " Firmware Version"]
            for k in ("Main", "Engine", "SPL", "PCL5E", "PCL6", "PostScript")
            if k + " Firmware Version" in fw
        },
    }


def supports(device, feature):
    if feature == "SPL":
        return "SPL" in device.get("commands", []) and (
            device.get("mode") or ""
        ).startswith("SPL3,")
    if feature == "PIC":
        return feature in device.get("commands", [])
    return feature in device.get("extensions", [])


def require_support(usb, feature):
    if not supports(identity(usb), feature):
        raise DeviceError(f"The attached printer does not advertise {feature}")


def capabilities(usb):
    root = read_document(usb, 0xF4)
    hw = root.find("DeviceCapability/HardwareInfo")
    if hw is None:
        raise DeviceError("Hardware description unavailable")
    try:
        # Easy Printer Manager checks the last byte for USB accounting.
        data = usb.control(4)
        accounting = data[-1] == 1 if len(data) == 8 and data[-1] in (0, 1) else None
    except (Busy, Missing):
        raise
    except DeviceError:
        accounting = None
    auto = root.find("DeviceCapability/SoftwareInterfaceInfo/AutoConfiguration/USB")
    return {
        "job_accounting": accounting,
        "auto_configuration_usb": (
            {"TRUE": True, "FALSE": False}.get(auto.get("Support"))
            if auto is not None
            else None
        ),
        "black_only": hw.find("Mono/Black") is not None,
        "laser": hw.find("Print[@type='Laser']") is not None,
        "trays": len(hw.findall("TraySpec/Tray")),
        "usb": hw.find("IOChannel/USB") is not None,
        "interfaces": {
            item.tag: item.get("InterfaceVersion")
            for item in root.findall("DeviceCapability/SoftwareInterfaceInfo/*")
            if item.tag in ("IDSAlert", "PSU") and item.find("USB") is not None
        },
    }


def inspect(usb, identifiers=False, *, current=None):
    result = dict(current) if current is not None else status(usb)
    if result["state"] not in READABLE:
        return result
    probes = (
        ("device", identity),
        ("link", lambda t: t.link()),
        ("supplies", monitor_info),
        ("hardware", capabilities),
        ("settings", read_settings),
        ("usage", lambda t: read_usage(t, identifiers)),
    )
    for index, (name, read) in enumerate(probes):
        feature = {"hardware": "IDS", "settings": "IDS", "usage": "AMPV"}.get(name)
        if feature and not supports(result.get("device", {}), feature):
            result.setdefault("unavailable", []).append(name)
            continue
        try:
            result[name] = read(usb)
        except (Busy, Missing):
            raise
        except TimedOut:
            # Never keep the printer lock while queuing additional requests
            # behind an unanswered transfer. Fast status may still be valid.
            result.setdefault("unavailable", []).extend(
                key for key, _ in probes[index:]
            )
            result["diagnostics_timeout"] = True
            return result
        except DeviceError:
            result.setdefault("unavailable", []).append(name)
    add_usb_jobs(usb, result, identifiers)
    return result


def printer_icon(usb):
    # PIC uses a single request, followed by a header and an exact-length GIF.
    prefix = bytes.fromhex("1b9100000000000300000001")
    header = usb.exchange(prefix + bytes(4), 16)
    n = int.from_bytes(header[12:], "big")
    if header[:12] != prefix or not 13 <= n <= MAX_READ:
        raise DeviceError("Invalid printer icon header")
    data = usb.receive(n)
    if data[:6] not in (b"GIF87a", b"GIF89a") or data[-1:] != b";":
        raise DeviceError("Invalid printer icon data")
    return data


def wake(usb):
    current = status(usb)
    if current["state"] == "deep-sleep":
        # Only the AA AA AA sentinel uses this Samsung-specific request.
        if usb.control(0x99) == b"NOTSPPRT":
            raise DeviceError("This firmware does not support a separate wake request")
    elif current["state"] == "sleep":
        require_support(usb, "SPL")
        # A normal M2026 in power save rejects 0x99. Frame the language
        # selection with a matching JOB and EOJ. Without this envelope
        # the engine can remain busy waiting for page data. No page is sent.
        uel = b"\x1b%-12345X"
        usb.send(
            uel
            + b'@PJL JOB NAME="Wake"\r\n@PJL ENTER LANGUAGE=QPDL\r\n\t'
            + uel
            + b'@PJL EOJ NAME="Wake"\r\n'
            + uel
        )
    elif current["state"] in IDLE:
        return current
    else:
        raise Busy(current["message"])
    for _ in range(24):
        time.sleep(0.5)
        current = status(usb)
        if current["state"] in IDLE and current["state"] != "sleep":
            return current
    raise DeviceError("Wake not confirmed. Check the power button")


def button(usb):
    # This reads a physical panel event. It never captures a screen.
    data = usb.control(0x23, value=0x100)
    if len(data) != 8 or data[:7] != b"#" + bytes(6) or data[7] > 2:
        raise DeviceError("Print Screen input unavailable")
    return data[7]
