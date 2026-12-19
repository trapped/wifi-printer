"""Write only an explicitly selected, removable, whole microSD and read it back."""

import argparse
import hashlib
import json
import plistlib
import re
import subprocess as sp
import sys
from pathlib import Path

IMAGE = Path("dist/m2026.img")
SIZE = 4 * 1024**3


def check_mac(path, d):
    if (
        not re.fullmatch("/dev/disk[1-9][0-9]*", path)
        or d.get("DeviceNode") != path
        or d.get("Internal") is not False
        or d.get("WholeDisk") is not True
        or d.get("VirtualOrPhysical") == "Virtual"
        or d.get("RemovableMedia") is not True
        or d.get("WritableMedia") is not True
        or d.get("BusProtocol") not in ("USB", "Secure Digital", "SD")
        or d.get("Size", 0) < SIZE
    ):
        raise ValueError(
            "Require a writable external removable whole disk of at least 4 GiB"
        )
    return (d.get("MediaName"), d["Size"], d.get("DeviceTreePath"), d.get("MediaUUID"))


def check_linux(path, d):
    if (
        not re.fullmatch("/dev/(sd[a-z]+|mmcblk[0-9]+)", path)
        or d.get("path") != path
        or d.get("type") != "disk"
        or d.get("rm") != True
        or d.get("ro") != False
        or d.get("size", 0) < SIZE
    ):
        raise ValueError("Require a writable removable whole disk of at least 4 GiB")
    for item in [d] + d.get("children", []):
        if (
            item["type"] not in ("disk", "part")
            or any(item["mountpoints"])
            or item.get("children")
            and item is not d
        ):
            raise ValueError(
                "Unmount all filesystems and deactivate volumes on the card first"
            )
    return (d.get("model"), d["size"], d.get("serial"), d.get("maj:min"))


def mac_attachment(path, size, media):
    # Disk numbers, USB port paths and even reader serial numbers can all be
    # reused when the adapter disconnects. A new IOMedia object gets a new ID.
    matching = [
        row.get("IORegistryEntryID")
        for row in media
        if row.get("BSD Name") == path.removeprefix("/dev/")
        and row.get("Whole") is True
        and row.get("Size") == size
    ]
    if len(matching) != 1 or type(matching[0]) is not int:
        raise ValueError("Cannot identify one attached card in the I/O Registry")
    return matching[0]


def inspect(path):
    if sys.platform == "darwin":
        data = plistlib.loads(sp.check_output(["diskutil", "info", "-plist", path]))
        identity = check_mac(path, data)
        media = plistlib.loads(
            sp.check_output(["ioreg", "-a", "-r", "-c", "IOMedia", "-d", "1"])
        )
        return (*identity, mac_attachment(path, identity[1], media))
    if sys.platform.startswith("linux"):
        d = json.loads(
            sp.check_output(
                [
                    "lsblk",
                    "-Jb",
                    "-o",
                    "PATH,TYPE,RM,RO,SIZE,MODEL,SERIAL,MAJ:MIN,MOUNTPOINTS",
                    path,
                ]
            )
        )
        identity = check_linux(path, d["blockdevices"][0])
        seq = Path("/sys/block") / Path(path).name / "diskseq"
        return (*identity, seq.read_text().strip() if seq.exists() else None)
    raise ValueError("Use macOS or Linux")


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(4 * 1024**2), b""):
        h.update(block)
    return h.digest()


def fingerprint(identity):
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def flash(path, expected_device=None):
    identity = inspect(path)
    if expected_device is not None and fingerprint(identity) != expected_device:
        raise ValueError("Device changed while the image was being built")
    if IMAGE.stat().st_size != SIZE:
        raise ValueError("Incomplete image")
    with IMAGE.open("rb") as src:
        expected = digest(src)
    print(f"ERASE {path}  {identity[0]}  {identity[1] / 1e9:.1f} GB")
    if input("Confirm the microSD by typing its exact device path: ") != path:
        raise ValueError("Cancelled")
    sp.run(["sudo", "-v"], check=True)
    mac = sys.platform == "darwin"
    if mac:
        sp.run(["diskutil", "unmountDisk", path], check=True)
    if inspect(path) != identity:
        raise ValueError("Device changed")
    dev = path.replace("/dev/disk", "/dev/rdisk") if mac else path
    dd = ["sudo", "dd", "bs=4194304"]
    print("Writing 4 GiB…", flush=True)
    with IMAGE.open("rb") as src:
        sp.run(dd + ["of=" + dev], stdin=src, check=True)
    sp.run(["sync"], check=True)
    if mac:
        sp.run(["diskutil", "unmountDisk", path], check=True)
    else:
        sp.run(["sudo", "blockdev", "--flushbufs", path], check=True)
    print("Verifying 4 GiB…", flush=True)
    if inspect(path) != identity:
        raise ValueError("Device changed after writing. Do not boot this card.")
    with sp.Popen(dd + ["if=" + dev, "count=1024"], stdout=sp.PIPE) as proc:
        if digest(proc.stdout) != expected or proc.wait() != 0:
            raise ValueError("Read-back failed. Do not boot this card.")
    if mac:
        if inspect(path) != identity:
            raise ValueError("Device changed during verification")
        sp.run(["diskutil", "eject", path], check=True)
    print("Verified. Remove the card and insert it in the Pi.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("disk")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--identity", action="store_true")
    parser.add_argument("--expected-device")
    args = parser.parse_args()
    try:
        if args.check:
            print(inspect(args.disk))
        elif args.identity:
            print(fingerprint(inspect(args.disk)))
        else:
            flash(args.disk, args.expected_device)
    except (OSError, ValueError, sp.CalledProcessError, EOFError) as error:
        sys.exit(str(error))
