"""Install the AirPrint fix on a provisioned M2026 during one offline boot."""

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path
from zipfile import ZipFile

BOOT = Path("/boot/firmware")
PACKAGE = "m2026-update.pyz"
ORIGINAL = "m2026-before.txt"
HOOK = (
    b" systemd.run=/boot/firmware/m2026-update.pyz"
    b" systemd.run_success_action=reboot systemd.run_failure_action=poweroff"
)


def atomic_write(path, data, original=None):
    """Keep the original file in place until the replacement is durable."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".m2026-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            if original:
                os.fchown(fd, original.st_uid, original.st_gid)
                os.fchmod(fd, stat.S_IMODE(original.st_mode))
            file.write(data)
            file.flush()
            os.fsync(fd)
        if temp.read_bytes() != data:
            raise OSError("Update file did not verify")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def disarm(boot):
    """Restore the exact kernel command line before touching any system file."""
    original = boot / ORIGINAL
    active = boot / "cmdline.txt"
    before = original.read_bytes()
    if not before.strip() or active.read_bytes() != before.rstrip() + HOOK + b"\n":
        raise ValueError("Unexpected boot options. Check the card on the Mac.")
    original.replace(active)
    os.sync()
    if active.read_bytes() != before:
        raise OSError("Could not restore boot options")


def replacements(root, package, version, configure):
    meta = json.loads(package.read("settings.json"))
    if re.sub(r"\+b\d+$", "", version) != meta["cups"]:
        raise ValueError("CUPS version mismatch")
    if (root / "etc/hostname").read_text().strip() != meta["hostname"]:
        raise ValueError("Unexpected hostname")

    cups = root / "etc/cups"
    stock = (root / "usr/share/cups/cupsd.conf.default").read_text()
    # pi/image.sh writes the command line output of pi/cups.py, including
    # print()'s final newline. Compare the entire existing policy.
    new = configure(stock, meta["dashboard_host"]) + "\n"
    old = (configure(stock) + "\n").replace(
        "BrowseDNSSDSubTypes _print,_universal",
        "BrowseDNSSDSubTypes _cups,_print,_universal",
    )
    current = (cups / "cupsd.conf").read_text()
    # A signed update can change or remove the dashboard. Accept a previous
    # hostname only if the entire policy matches what our generator emits.
    page = re.search(r"^PrinterWebPage https://([a-z0-9.-]+)/$", current, re.MULTILINE)
    previous = configure(stock, page[1] if page else None) + "\n"
    if current not in (old, previous):
        raise ValueError("Unrecognized or customized CUPS configuration")
    queues = (cups / "printers.conf").read_bytes()
    if (
        b"<DefaultPrinter M2026>" not in queues
        or b"DeviceURI m2026://Samsung/M2020%20Series" not in queues
        or not (root / "usr/lib/cups/backend/m2026").is_file()
    ):
        raise ValueError("Expected the M2026 appliance")
    ppd = package.read("M2026.ppd")
    legacy = ppd.replace(
        b'*Product: "(Samsung Xpress M2026)"', b'*Product: "(M2020 Series)"'
    ).replace(
        b'*NickName: "Samsung Xpress M2026"',
        b'*NickName: "Samsung Xpress M2026 - SPL3"',
    )
    if (cups / "ppd/M2026.ppd").read_bytes() not in (legacy, ppd):
        raise ValueError("Unrecognized or customized printer description")
    # Keep CUPS' generated UUID, state, marker levels and other runtime fields.
    # Install the backwards-compatible scheduler before its new directive.
    return {
        root / "usr/sbin/cupsd": package.read("cupsd"),
        cups / "ppd/M2026.ppd": ppd,
        cups / "printers.conf": queues.replace(
            b"MakeModel Samsung Xpress M2026 - SPL3\n",
            b"MakeModel Samsung Xpress M2026\n",
        ),
        cups / "cupsd.conf": new.encode(),
    }


def install(files, backup, validate):
    old = {}
    for path in files:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"Expected regular file {path}")
        old[path] = (path.read_bytes(), info)
    backup.mkdir(mode=0o700)
    for path, (data, _) in old.items():
        atomic_write(backup / path.name, data)
    os.sync()
    changed = []
    try:
        for path, data in files.items():
            if data != old[path][0]:
                atomic_write(path, data, old[path][1])
                changed.append(path)
        validate()
    except Exception:
        for path in reversed(changed):
            atomic_write(path, *old[path])
        raise
    finally:
        os.sync()


@contextmanager
def pause_printing():
    """Prevent new jobs while swapping the scheduler. Never cancel pending work."""

    def run(*args):
        return subprocess.check_output(
            args, text=True, env={"LC_ALL": "C", "PATH": os.defpath + ":/usr/sbin"}
        )

    if not run("lpstat", "-a", "M2026").startswith("M2026 accepting "):
        raise RuntimeError("The queue must be accepting jobs")
    units = ["cups.service", "cups.socket", "cups.path"]
    active = [
        u
        for u in units
        if subprocess.run(
            ["systemctl", "is-active", "--quiet", u], check=False
        ).returncode
        == 0
    ]
    run("cupsreject", "M2026")
    try:
        if run("lpstat", "-o", "M2026").strip():
            raise RuntimeError("Wait for the print queue to empty")
        try:
            run("systemctl", "stop", *units)
            yield
        finally:
            run("systemctl", "start", *active)
    finally:
        run("cupsaccept", "M2026")


def main():
    from rules import configure  # Included in the self-contained update.

    live = sys.argv[1:] == ["--live"]
    if not live:
        disarm(BOOT)
    with ZipFile(sys.argv[0]) as package:
        access = json.loads(package.read("settings.json")).get("ssh")
        if live and access:
            raise ValueError("SSH provisioning is only available with physical access")
        with pause_printing() if live else nullcontext():
            if (
                subprocess.run(
                    ["systemctl", "is-active", "--quiet", "cups.service"], check=False
                ).returncode
                == 0
            ):
                raise RuntimeError("CUPS must be offline during the update")
            version = subprocess.check_output(
                ["dpkg-query", "-W", "-f=${Version}", "cups-daemon"], text=True
            )
            files = replacements(Path("/"), package, version, configure)
            backup = Path("/var/backups/m2026-airprint")
            if not backup.exists() or any(
                path.read_bytes() != data for path, data in files.items()
            ):
                if backup.exists():
                    backup = (
                        Path(tempfile.mkdtemp(dir="/var/backups", prefix="m2026-"))
                        / "before"
                    )
                install(
                    files,
                    backup,
                    lambda: subprocess.run(["/usr/sbin/cupsd", "-t"], check=True),
                )
            else:
                subprocess.run(["/usr/sbin/cupsd", "-t"], check=True)
            if access:
                from ssh_access import enable

                enable(access, package.read("signed_update.py"))
    if not live:
        (BOOT / PACKAGE).unlink()
        os.sync()
    print("M2026 AirPrint update verified.", flush=True)


if __name__ == "__main__":
    main()
