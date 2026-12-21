#!/usr/bin/python3 -I
"""Accept only an update signed by the Mac's dedicated printer key."""

import fcntl
import os
import pwd
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    if len(sys.argv) != 1 or os.geteuid() != 0 or "SUDO_UID" not in os.environ:
        sys.exit("Run the installed updater through sudo without arguments")
    # sudo supplies the caller's uid. The root-owned signers file pins its key.
    signer = pwd.getpwuid(int(os.environ["SUDO_UID"])).pw_name
    os.umask(0o077)
    with (
        open("/run/m2026-update.lock", "w") as lock,
        tempfile.TemporaryDirectory(dir="/run") as tmp,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sig = Path(tmp) / "signature"
        app = Path(tmp) / "release.pyz"
        size = int.from_bytes(sys.stdin.buffer.read(4), "big")
        if not 1 <= size <= 4096:
            sys.exit("Missing update signature")
        sig.write_bytes(sys.stdin.buffer.read(size))
        data = sys.stdin.buffer.read(8 * 1024**2 + 1)
        if not 0 < len(data) <= 8 * 1024**2:
            sys.exit("Invalid update size")
        subprocess.run(
            [
                "/usr/bin/ssh-keygen",
                "-Y",
                "verify",
                "-I",
                signer,
                "-f",
                "/etc/ssh/m2026.signers",
                "-n",
                "m2026-update",
                "-s",
                sig,
            ],
            input=data,
            check=True,
        )
        app.write_bytes(data)
        subprocess.run(["/usr/bin/python3", "-I", app, "--live"], cwd="/", check=True)


if __name__ == "__main__":
    main()
