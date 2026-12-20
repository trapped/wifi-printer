"""Optional home-LAN administration for this appliance. No shared login."""

import base64
import os
import pwd
import subprocess
from pathlib import Path

USER = "printops"
LAN = "172.20.50.0/24"
INSTALLER = "/usr/local/sbin/m2026-update"
CONFIG = f"""AddressFamily inet
AllowUsers {USER}@{LAN}
AuthenticationMethods publickey
AuthorizedKeysFile /etc/ssh/m2026.pub
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
DisableForwarding yes
PermitTunnel no
Banner none
"""


def public_key(value):
    """Keep only a single bare Ed25519 public key. Reject key options."""
    if not isinstance(value, str) or len(value) > 1024 or len(value.splitlines()) != 1:
        raise ValueError("Supply one Ed25519 public key")
    fields = value.split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519":
        raise ValueError("Expected a plain ssh-ed25519 public key")
    blob = base64.b64decode(fields[1], validate=True)
    if len(blob) != 51 or not blob.startswith(b"\0\0\0\x0bssh-ed25519\0\0\0 "):
        raise ValueError("Invalid Ed25519 public key")
    return " ".join(fields[:2])


def enable(public, installer):
    """Only enable the packaged daemon after validating the effective policy."""
    key = public_key(public)
    for unit in ("ssh.service", "ssh.socket"):
        if os.readlink("/etc/systemd/system/" + unit) != "/dev/null":
            raise RuntimeError("SSH must still be disabled during provisioning")
    try:
        pwd.getpwnam(USER)
    except KeyError:
        pass
    else:
        raise ValueError("Refusing to modify an existing account")

    def run(*args):
        subprocess.run(args, check=True)

    def put(path, content, mode):
        with Path(path).open("xb") as file:
            os.fchmod(file.fileno(), mode)
            file.write(content)

    # Leave the distribution's locked pi account and SSH socket untouched.
    run("/usr/sbin/useradd", "--create-home", "--shell", "/bin/bash", USER)
    put("/etc/ssh/sshd_config.d/00-m2026.conf", CONFIG.encode(), 0o644)
    put("/etc/ssh/m2026.pub", f'from="{LAN}",restrict,pty {key}\n'.encode(), 0o644)
    put("/etc/ssh/m2026.signers", f"{USER} {key}\n".encode(), 0o600)
    put(INSTALLER, installer, 0o755)
    # No passwordless shell. Privileged updates require a signed release.
    put(
        "/etc/sudoers.d/m2026",
        f'{USER} ALL=(root) NOPASSWD: {INSTALLER} ""\n'.encode(),
        0o440,
    )
    run("/usr/sbin/visudo", "-cq")
    Path("/run/sshd").mkdir(mode=0o755, exist_ok=True)
    run("/usr/bin/ssh-keygen", "-A")
    run("/usr/sbin/sshd", "-t")
    effective = subprocess.check_output(
        ["/usr/sbin/sshd", "-T"], text=True
    ).splitlines()
    for option in CONFIG.splitlines():
        name, value = option.split(" ", 1)
        if [line for line in effective if line.startswith(name.lower() + " ")] != [
            f"{name.lower()} {value}"
        ]:
            raise RuntimeError(f"Unexpected effective SSH option {name}")
    os.sync()
    run("systemctl", "--root=/", "unmask", "ssh.service")
    run("systemctl", "--root=/", "enable", "ssh.service")
