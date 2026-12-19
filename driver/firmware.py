"""Read Samsung build metadata. There is deliberately no upload or update path."""

import hashlib
import io
import re
import stat
import struct
import zipfile
import zlib

from .settings import system_build

# Exact files retrieved from both vendors. See docs/firmware.md for URLs.
# Image matches do not authenticate repackaged ZIPs or their bundled programs.
IMAGES = {
    "f1ccb6a8f7b6d9c4454fae168e9412936ea8683a727587a95a0aa560f075a024": {
        "source": "Samsung",
        "released": "2018-04-10",
        "change": "Print quality improvement",
        "archive": "6da8cf79eeb758c3aba90e4f5941b7784a7bed6e08dc5a8491b5331c3c1d015e",
    },
    "a9c3d2793772dc5ae91b4db4497d567d2db3fb0f036da3560d80c7e4d37de361": {
        "source": "HP",
        "released": "2018-09-27",
        "change": "Print quality fix for background and dirty output",
        "archive": "285e90c2a6436cb7447337a2d586b9f852b7760d88f3b8cef263eafa5ebcb076",
    },
}
LIMIT = 4 * 1024 * 1024
HEADER = 120
SECTION_LIMIT = 512 * 1024
CLEANING_STATES = (
    "EngIH Warmup Cleaning",
    "EngIH Image Pre Clean",
    "EngIH Image (+)Clean",
    "EngIH Image Post Clean",
)


def _state_routes(engine, family, state_count, event_count):
    """Corroborate strings with named states, callbacks and transition rows.

    The two reference releases have the same table layouts. Only report
    labels. These internal events are unrelated to USB request numbers.
    """
    if family == "System":
        prefix, initial = b"EngSM ", b"Warmup"
    else:
        prefix, initial = b"EngIH " + family.encode("ascii"), b" Init"
    first = engine.find(prefix + initial + b"\x00")
    # The module header gives the end of the image in the engine's address
    # space. A state record's fifth word points to its name in that image.
    base = int.from_bytes(engine[12:16], "big") - len(engine)
    if first < 0 or base < 0:
        return {}
    ref = (base + first).to_bytes(4, "big")
    table = engine.find(ref) - 16
    events = table - event_count * 20
    if engine.count(ref) != 1 or events < 0 or table + state_count * 24 > len(engine):
        return {}
    names = {}
    selected = {}
    for pos in range(table, table + state_count * 24, 24):
        state, handler, _, _, pointer, _ = struct.unpack_from(">6I", engine, pos)
        name = pointer - base
        if state in names or name < 0 or not engine.startswith(prefix, name):
            return {}
        raw, nul, _ = engine[name : name + 48].partition(b"\0")
        if not nul or not re.fullmatch(rb"Eng(?:IH|SM) [A-Za-z _()+]{3,37}", raw):
            return {}
        label = raw.decode("ascii")
        names[state] = label.split(" ", 1)[1].replace("_", " ")
        if label in (*CLEANING_STATES, "EngSM Sleep") and 0 <= handler - base < len(
            engine
        ):
            selected[state] = {"from": [], "to": []}
    for pos in range(events, table, 20):
        source, _, _, target, _ = struct.unpack_from(">5I", engine, pos)
        if source not in names:
            return {}
        if target == 0x7FFFFFFF:  # no new state
            continue
        if target not in names:
            return {}
        if target in selected:
            selected[target]["from"].append(names[source])
        if source in selected:
            selected[source]["to"].append(names[target])
    return {
        names[k]: edges
        for k, edges in selected.items()
        if edges["from"] and edges["to"]
    }


def _component_summary(raw):
    """Read labels from the three zlib members of the two known images.

    Samsung's $ZIP is followed by 8 bytes of section metadata, then a
    self-terminating zlib stream. No image content is executed or written.
    """
    markers = [m.start() for m in re.finditer(rb"\$ZIP", raw)]
    if len(markers) != 3 or not raw.startswith(b"$ZIP$EMU", markers[0]):
        return None
    sections = []
    for start, end in zip(markers, [*markers[1:], len(raw)]):
        stream = zlib.decompressobj()
        try:
            part = stream.decompress(raw[start + 12 : end], SECTION_LIMIT + 1)
        except zlib.error:
            return None
        if not stream.eof or not 0 < len(part) <= SECTION_LIMIT:
            return None
        sections.append(part)
    spl, engine, profiles = sections

    def label(data, pattern):
        match = re.search(pattern, data)
        return match[1].decode("ascii") if match else None

    # Compare complete profile blocks, including the eight-byte preambles.
    # This never interprets or exposes adjustable engine parameters.
    blocks = [m.start() - 8 for m in re.finditer(rb"0006scms", profiles)]
    hashes = {}
    if len(blocks) == 6 and blocks[0] == 0:
        for start, end in zip(blocks, [*blocks[1:], len(profiles)]):
            name = label(
                profiles[start : start + 64],
                rb" (EP|FUSER|PRINT|TR|MARGIN|PDIO) [Vv]",
            )
            if name:
                hashes[name] = hashlib.sha256(profiles[start:end]).hexdigest()

    commands = set(re.findall(rb"eCmd[A-Za-z]{2,40}\x00", spl))
    system = _state_routes(engine, "System", 9, 42)
    wake = system.get("Sleep", {}).get("to", ())
    return {
        "spl_version": label(spl, rb"(SPL \d\.\d\d \d\d-\d\d-\d{4})\x00"),
        "spl_sha256": hashlib.sha256(spl).hexdigest(),
        "named_spl_commands": len(commands),
        "engine_version": label(engine, rb"V(\d\.\d\d\.\d\d)  \d\d-\d\d-\d{4}\x00"),
        "engine_sha256": hashlib.sha256(engine).hexdigest(),
        "ep_profile": label(profiles, rb" EP (V\d\.\d{1,2})\x00"),
        "fuser_profile": label(profiles, rb" FUSER (V\d\.\d{1,2})\x00"),
        "profile_sha256": hashes if len(hashes) == 6 else {},
        "normal_wake_states": [s for s in ("Standby", "Warmup") if s in wake],
        "engine_cleaning_states": [
            s for s in CLEANING_STATES if s.encode("ascii") + b"\x00" in engine
        ],
        "cleaning_transitions": {
            **_state_routes(engine, "Warmup", 6, 7),
            **_state_routes(engine, "Image", 10, 19),
        },
    }


def _member(data):
    """Read one bounded image in memory. Never unpack paths or run a tool."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            images = [f for f in members if f.filename.lower().endswith(".hd")]
            if len(members) > 32 or len(images) != 1:
                raise ValueError(
                    "Expected a small Samsung ZIP with exactly one .hd image"
                )
            image = images[0]
            if (
                image.flag_bits & 1
                or image.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not HEADER < image.file_size <= LIMIT
                or stat.S_ISLNK(image.external_attr >> 16)
            ):
                raise ValueError("Unsupported firmware archive member")
            with archive.open(image) as stream:
                raw = stream.read(LIMIT + 1)
            if len(raw) != image.file_size:
                raise ValueError("Truncated firmware archive member")
            return raw
    except (zipfile.BadZipFile, EOFError, RuntimeError, zlib.error, UnicodeError):
        raise ValueError("Unreadable Samsung firmware ZIP") from None


def inspect_package(path):
    if not path.is_file():
        raise ValueError("Select a local firmware ZIP or .hd file")
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Firmware package exceeds 4 MiB")
    result = {}
    if raw.startswith(b"PK"):
        result["zip_sha256"] = hashlib.sha256(raw).hexdigest()
        raw = _member(raw)
    if (
        len(raw) <= HEADER
        or not raw.startswith(
            b"\x1b%-12345X@PJL\r\n@PJL FIRMWARE =KERNEL          \r\n$VER"
        )
        or raw[88:96] != b"1000$KER"
        or int.from_bytes(raw[96:104], "big") != len(raw) - HEADER
    ):
        raise ValueError("Unrecognized or incomplete Samsung kernel image")
    try:
        tag = raw[52:80].rstrip(b"\0 ").decode("ascii")
    except UnicodeError:
        tag = ""
    build = system_build(tag)
    if not build:
        raise ValueError("Invalid Samsung build metadata")
    digest = hashlib.sha256(raw).hexdigest()
    known = IMAGES.get(digest)
    if "zip_sha256" in result:
        result["matches_vendor_zip"] = (
            known is not None and result["zip_sha256"] == known["archive"]
        )
    result.update(
        build=build,
        image_bytes=len(raw),
        payload_bytes=len(raw) - HEADER,
        image_sha256=digest,
        matches_vendor_image=known is not None,
    )
    if known:
        for key in ("source", "released", "change"):
            result[key] = known[key]
        # Restrict component interpretation to exact reference images.
        components = _component_summary(raw)
        if components:
            result["components"] = components
    return result


def _text(value):
    return value if isinstance(value, str) else ""


def _label(value, pattern):
    return value if re.fullmatch(pattern, _text(value)) else None


def inventory(sample):
    """Cross-check independent reports. Older Pi images may have only FWV."""

    def section(key):
        data = sample.get(key)
        return data if isinstance(data, dict) else {}

    device, link, usage = section("device"), section("link"), section("usage")
    versions = device.get("firmware")
    if (
        sample.get("connected") is not True
        or device.get("model") != "M2020 Series"
        or not isinstance(versions, dict)
    ):
        raise ValueError(
            "M2020 firmware information unavailable. Check USB and printer status"
        )
    sources = {}
    for key, raw in (
        ("FWV", versions.get("Main")),
        ("IDS", section("settings").get("system_firmware")),
        ("AMPV", usage.get("system_firmware")),
    ):
        value = system_build(_text(raw))
        if value:
            sources[key] = value
    if not sources:
        raise ValueError("No recognizable M2020 firmware build in the readings")
    distinct = set(sources.values())

    def count(value):
        return value if type(value) is int and 0 <= value <= 255 else None

    maintenance = section("settings").get("maintenance")
    controls = (
        maintenance.get("cleaning_controls") if isinstance(maintenance, dict) else None
    )
    return {
        "model": device["model"],
        "region": _label(usage.get("region"), r"[a-zA-Z .-]{1,40}"),
        "country_index": {
            "EXT": count(device.get("country_index")),
            "AMPV": count(usage.get("country_index")),
        },
        "build": next(iter(distinct)) if len(distinct) == 1 else None,
        "readings": sources,
        "agreement": (
            "conflict"
            if len(distinct) > 1
            else "confirmed"
            if len(sources) > 1
            else "single source"
        ),
        "engine": _label(versions.get("Engine"), r"[0-9.]{3,20}"),
        "spl": _label(versions.get("SPL"), r"(?:SPL )?[0-9. -]{3,32}"),
        "usb_cleaning_advertised": bool(controls)
        if isinstance(controls, list)
        else None,
        "interface_count": count(link.get("interface_count")),
        "alternate_settings": count(link.get("alternate_settings")),
        "dfu_interface": link.get("dfu_interface")
        if type(link.get("dfu_interface")) is bool
        else None,
    }


def compare(installed, package):
    """Compare build labels only. This cannot establish upgrade compatibility."""
    if not installed.get("build") or not package.get("matches_vendor_image"):
        return "unverified"
    if installed["build"] == package["build"]:
        return "same build label"
    local_version = installed["build"].split()[0]
    package_version = package["build"].split()[0]
    if local_version == package_version:
        return "same version with different build dates"
    return (
        "package version higher"
        if package_version > local_version
        else "package version lower"
    )
