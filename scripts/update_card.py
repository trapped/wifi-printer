"""Stage a one-time AirPrint upgrade on the existing Pi card's FAT volume."""

import io
import json
import os
import plistlib
import re
import subprocess
import sys
from contextlib import chdir
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from pi.card_update import HOOK, ORIGINAL, PACKAGE, atomic_write
from pi.ssh_access import INSTALLER, USER, public_key
from scripts.flash import inspect

IDENTITY = Path.home() / ".ssh/id_ed25519_m2026"


def build(host, dashboard, root=Path("/"), access=None):
    # Pass only public settings. Wi-Fi credentials never enter this package.
    output = io.BytesIO()
    output.write(b"#!/usr/bin/python3 -I\n")
    meta = {
        "cups": (root / "usr/lib/m2026/cups-version").read_text().strip(),
        "hostname": host,
        "dashboard_host": dashboard,
    }
    with ZipFile(output, "w", ZIP_DEFLATED) as package:
        if access is not None:
            meta["ssh"] = public_key(access)
            package.write("pi/ssh_access.py", "ssh_access.py")
            package.write("pi/signed_update.py", "signed_update.py")
        package.writestr("settings.json", json.dumps(meta))
        package.write("pi/card_update.py", "__main__.py")
        package.write("pi/cups.py", "rules.py")
        package.write(root / "usr/sbin/cupsd", "cupsd")
        package.write(root / "etc/cups/ppd/M2026.ppd", "M2026.ppd")
    return output.getvalue()


def identity():
    pub = IDENTITY.with_suffix(".pub")
    if not IDENTITY.exists() and not pub.exists():
        IDENTITY.parent.mkdir(mode=0o700, exist_ok=True)
        subprocess.run(
            [
                "ssh-keygen",
                "-q",
                "-t",
                "ed25519",
                "-N",
                "",
                "-C",
                "m2026-admin",
                "-f",
                IDENTITY,
            ],
            check=True,
        )
    if (
        IDENTITY.is_symlink()
        or not IDENTITY.is_file()
        or IDENTITY.stat().st_uid != os.getuid()
        or IDENTITY.stat().st_mode & 0o077
    ):
        raise ValueError("Check printer SSH key ownership and permissions")
    key = public_key(pub.read_text())
    derived = subprocess.check_output(["ssh-keygen", "-y", "-f", IDENTITY], text=True)
    if public_key(derived) != key:
        raise ValueError("Printer SSH key pair does not match")
    return key


def ssh(hostname):
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", hostname):
        raise ValueError("Expected the printer's local hostname")
    return [
        "ssh",
        "-4",
        "-i",
        str(IDENTITY),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "PasswordAuthentication=no",
        "-o",
        "KbdInteractiveAuthentication=no",
        "-o",
        "ConnectTimeout=8",
        f"{USER}@{hostname}.local",
    ]


def send(data):
    with ZipFile(io.BytesIO(data)) as package:
        meta = json.loads(package.read("settings.json"))
        if "ssh" in meta or package.testzip():
            raise ValueError("Expected a complete update without account provisioning")
    command = ssh(meta["hostname"])
    command[1:1] = ["-T", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"]
    signature = subprocess.check_output(
        ["ssh-keygen", "-Y", "sign", "-f", IDENTITY, "-n", "m2026-update"],
        input=data,
    )
    subprocess.run(
        [*command, "sudo", "-n", INSTALLER],
        input=len(signature).to_bytes(4, "big") + signature + data,
        check=True,
    )


def stage(boot, data):
    with ZipFile(io.BytesIO(data)) as package:
        if package.testzip() or not package.read("cupsd").startswith(b"\x7fELF"):
            raise ValueError("Invalid update package")
    for name in (
        "config.txt",
        "kernel8.img",
        "bcm2710-rpi-zero-2-w.dtb",
        "cmdline.txt",
    ):
        if not (boot / name).is_file() or (boot / name).is_symlink():
            raise ValueError("Expected a Raspberry Pi Zero 2 W boot partition")
    active = boot / "cmdline.txt"
    before = active.read_bytes()
    if (
        len(before.splitlines()) != 1
        or not re.search(rb"\broot=PARTUUID=[0-9a-fA-F]{8}-02\b", before)
        or b"rootfstype=ext4" not in before
        or b"cfg80211.ieee80211_regdom=" not in before
        or any(flag in before for flag in (b"systemd.", b"init=", b" resize"))
    ):
        raise ValueError("Expected the booted M2026 image without other startup tasks")
    if any((boot / name).exists() for name in (ORIGINAL, PACKAGE)):
        raise ValueError(
            "An existing update is on the card. Check it before continuing."
        )
    atomic_write(boot / PACKAGE, data)
    atomic_write(boot / ORIGINAL, before)
    os.sync()
    # Commit last. A partial transfer before this point cannot start the updater.
    if active.read_bytes() != before or (boot / PACKAGE).read_bytes() != data:
        raise OSError("Boot volume changed during staging")
    after = before.rstrip() + HOOK + b"\n"
    atomic_write(active, after)
    os.sync()
    if active.read_bytes() != after or (boot / ORIGINAL).read_bytes() != before:
        raise OSError("Boot option verification failed")


def on_mac(path, data):
    if sys.platform != "darwin" or not path.is_dir() or path.is_symlink():
        raise ValueError("Select the mounted bootfs volume on macOS")
    disk = plistlib.loads(
        subprocess.check_output(["diskutil", "info", "-plist", str(path)])
    )
    parent = disk.get("ParentWholeDisk", "")
    if (
        disk.get("MountPoint") != str(path)
        or disk.get("VolumeName") != "bootfs"
        or disk.get("FilesystemType") != "msdos"
        or disk.get("DeviceIdentifier") != parent + "s1"
        or not re.fullmatch(r"disk[1-9][0-9]*", parent)
    ):
        raise ValueError("Expected the card's first partition mounted as bootfs")
    device = "/dev/" + parent
    identity = inspect(device)
    # Hold the mounted volume as cwd so a reconnect cannot redirect later writes.
    with chdir(path):
        if inspect(device) != identity:
            raise ValueError("Card changed before staging")
        stage(Path("."), data)
    if inspect(device) != identity:
        raise ValueError("Card changed before ejection")
    subprocess.run(["diskutil", "eject", device], check=True)
    print("Verified and ejected. Return the card to the Pi and power it on.")


def main(args):
    if args == ["--public"]:
        print(identity())
    elif args == ["--send"]:
        send(sys.stdin.buffer.read())
    elif args == ["--ssh"]:
        hostname = os.environ.get("PRINTER_HOST", "lab-printer.local").removesuffix(".local")
        os.execvp("ssh", ssh(hostname))
    elif args[:1] == ["--build"] and len(args) in (1, 2):
        from pi.config import parse

        hostname, _, _, dashboard = parse(sys.stdin.buffer.read(8193))
        key = args[1] if len(args) == 2 else None
        sys.stdout.buffer.write(build(hostname, dashboard, access=key))
    elif len(args) == 2 and args[0] == "--stage":
        on_mac(Path(args[1]).absolute(), sys.stdin.buffer.read())
    else:
        sys.exit("Use ./printer update-card /Volumes/bootfs [--enable-ssh]")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, subprocess.CalledProcessError, BadZipFile) as error:
        sys.exit(f"Update stopped — {error}")
