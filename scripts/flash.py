"""Write only an explicitly selected, removable, whole microSD and read it back."""

import argparse
import fcntl
import hashlib
import json
import os
import plistlib
import re
import socket
import stat
import subprocess as sp
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path

IMAGE = Path("dist/m2026.img")
SIZE = 4 * 1024**3
BLOCK = 4 * 1024**2
# <sys/disk.h> DKIOCSYNCHRONIZECACHE, _IO('d', 22)
DKIOCSYNCHRONIZECACHE = 0x20006416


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
    for block in iter(lambda: stream.read(BLOCK), b""):
        h.update(block)
    return h.digest()


def fingerprint(identity):
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def mac_unmounted(path):
    # A user can remount a volume while the system dialog is open.
    records = plistlib.loads(sp.check_output(["diskutil", "list", "-plist", path]))
    disks = records.get("AllDisksAndPartitions", [])
    if len(disks) != 1 or disks[0].get("DeviceIdentifier") != path.removeprefix(
        "/dev/"
    ):
        raise ValueError("Cannot identify the selected disk")
    disk = disks[0]
    if any(d.get("MountPoint") for d in [disk, *disk.get("Partitions", [])]):
        raise ValueError("Card remounted during authorization")


@contextmanager
def mac_device(dev):
    """Ask macOS to open just the selected raw device, without truncation."""
    if sys.platform != "darwin" or not re.fullmatch("/dev/rdisk[1-9][0-9]*", dev):
        raise ValueError("The macOS dialog requires a removable Mac disk")
    rx, tx = socket.socketpair()
    with rx, tx:
        # authopen's -w includes O_TRUNC. Request only O_RDWR, then recheck
        # the attachment after the user has completed the system dialog.
        sp.run(
            ["/usr/libexec/authopen", "-stdoutpipe", "-o", str(os.O_RDWR), dev],
            stdin=sp.DEVNULL,
            stdout=tx,
            check=True,
        )
        tx.close()
        _, handles, flags, _ = socket.recv_fds(rx, 4096, 1)
    if len(handles) != 1 or flags & socket.MSG_CTRUNC:
        for fd in handles:
            os.close(fd)
        raise ValueError("macOS did not return a single device handle")
    fd = handles[0]
    try:
        os.set_inheritable(fd, False)
        opened, current = os.fstat(fd), os.lstat(dev)
        if (
            not stat.S_ISCHR(opened.st_mode)
            or not stat.S_ISCHR(current.st_mode)
            or opened.st_rdev != current.st_rdev
            or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDWR
        ):
            raise ValueError("The authorized device does not match the card")
        with os.fdopen(fd, "r+b", buffering=0, closefd=False) as card:
            yield card
    finally:
        os.close(fd)


def flash(path, expected_device=None, mac_dialog=False):
    mac = sys.platform == "darwin"
    if mac_dialog and not mac:
        raise ValueError("--mac-dialog requires macOS")
    identity = inspect(path)
    if expected_device is not None and fingerprint(identity) != expected_device:
        raise ValueError("Device changed while the image was being built")
    with IMAGE.open("rb") as src:
        image = os.fstat(src.fileno())
        if not stat.S_ISREG(image.st_mode) or image.st_size != SIZE:
            raise ValueError("Incomplete image")
        expected = digest(src)
        src.seek(0)
        print(f"ERASE {path}  {identity[0]}  {identity[1] / 1e9:.1f} GB")
        if input("Confirm the microSD by typing its exact device path: ") != path:
            raise ValueError("Cancelled")
        if not mac_dialog:
            sp.run(["sudo", "-v"], check=True)
        if inspect(path) != identity:
            raise ValueError("Device changed")
        if mac:
            sp.run(["diskutil", "unmountDisk", path], check=True)
        dev = path.replace("/dev/disk", "/dev/rdisk") if mac else path
        with mac_device(dev) if mac_dialog else nullcontext() as card:
            if inspect(path) != identity:
                raise ValueError("Device changed during authorization")
            if mac_dialog:
                mac_unmounted(path)
            current = os.fstat(src.fileno())
            if (
                current.st_size != image.st_size
                or current.st_mtime_ns != image.st_mtime_ns
                or current.st_ctime_ns != image.st_ctime_ns
            ):
                raise ValueError("Image changed during authorization")
            # Keep both the image and, in dialog mode, the authorized disk
            # open. A replacement at the same path cannot redirect the write.
            dd = ["/bin/dd"] if mac_dialog else ["sudo", "dd"]
            dd += [f"bs={BLOCK}", f"count={(SIZE + BLOCK - 1) // BLOCK}"]
            print("Writing 4 GiB…", flush=True)
            dest = [] if mac_dialog else ["of=" + dev]
            sp.run(dd + dest, stdin=src, stdout=card, check=True)
            sp.run(["sync"], check=True)
            if mac_dialog:
                fcntl.ioctl(card.fileno(), DKIOCSYNCHRONIZECACHE)
                card.seek(0)
            elif mac:
                sp.run(["diskutil", "unmountDisk", path], check=True)
            else:
                sp.run(["sudo", "blockdev", "--flushbufs", path], check=True)
            print("Verifying 4 GiB…", flush=True)
            if inspect(path) != identity:
                raise ValueError("Device changed after writing. Do not boot this card.")
            source = [] if mac_dialog else ["if=" + dev]
            with sp.Popen(dd + source, stdin=card, stdout=sp.PIPE) as proc:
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
    parser.add_argument("--mac-dialog", action="store_true")
    args = parser.parse_args()
    try:
        if args.check:
            print(inspect(args.disk))
        elif args.identity:
            print(fingerprint(inspect(args.disk)))
        else:
            flash(args.disk, args.expected_device, args.mac_dialog)
    except (OSError, ValueError, sp.CalledProcessError, EOFError) as error:
        sys.exit(str(error))
