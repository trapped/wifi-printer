"""Optional home-LAN administration for this appliance. No shared login."""

import base64
import ipaddress
import os
import pwd
import re
import subprocess
from pathlib import Path

INSTALLER = "/usr/local/sbin/m2026-update"


def username(user):
    if (
        not isinstance(user, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", user)
        or user == "root"
    ):
        raise ValueError(
            "Set PRINTER_SSH_USER to a dedicated non-root Linux account name"
        )
    return user


def network(cidr):
    try:
        lan = ipaddress.IPv4Network(cidr)
    except (ValueError, TypeError):
        raise ValueError(
            "Set PRINTER_SSH_CIDR to a private IPv4 network or host /32"
        ) from None
    if str(lan) != cidr or not any(
        lan.subnet_of(ipaddress.IPv4Network(block))
        for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ):
        raise ValueError("PRINTER_SSH_CIDR must be a canonical private IPv4 subnet")
    return cidr


def policy(access):
    if not isinstance(access, dict) or set(access) != {"user", "cidr", "key"}:
        raise ValueError("Expected one SSH account, source subnet and public key")
    return {
        "user": username(access["user"]),
        "cidr": network(access["cidr"]),
        "key": public_key(access["key"]),
    }


def config(user, lan):
    return f"""AddressFamily inet
AllowUsers {user}@{lan}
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


def enable(access, installer):
    """Only enable the packaged daemon after validating the effective policy."""
    access = policy(access)
    user, lan, key = access["user"], access["cidr"], access["key"]
    options = config(user, lan)
    for unit in ("ssh.service", "ssh.socket"):
        if os.readlink("/etc/systemd/system/" + unit) != "/dev/null":
            raise RuntimeError("SSH must still be disabled during provisioning")
    try:
        pwd.getpwnam(user)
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
    run("/usr/sbin/useradd", "--create-home", "--shell", "/bin/bash", user)
    put("/etc/ssh/sshd_config.d/00-m2026.conf", options.encode(), 0o644)
    put("/etc/ssh/m2026.pub", f'from="{lan}",restrict,pty {key}\n'.encode(), 0o644)
    put("/etc/ssh/m2026.signers", f"{user} {key}\n".encode(), 0o600)
    put(INSTALLER, installer, 0o755)
    # No passwordless shell. Privileged updates require a signed release.
    put(
        "/etc/sudoers.d/m2026",
        f'{user} ALL=(root) NOPASSWD: {INSTALLER} ""\n'.encode(),
        0o440,
    )
    run("/usr/sbin/visudo", "-cq")
    Path("/run/sshd").mkdir(mode=0o755, exist_ok=True)
    run("/usr/bin/ssh-keygen", "-A")
    run("/usr/sbin/sshd", "-t")
    effective = subprocess.check_output(
        ["/usr/sbin/sshd", "-T"], text=True
    ).splitlines()
    for option in options.splitlines():
        name, value = option.split(" ", 1)
        if [line for line in effective if line.startswith(name.lower() + " ")] != [
            f"{name.lower()} {value}"
        ]:
            raise RuntimeError(f"Unexpected effective SSH option {name}")
    os.sync()
    run("systemctl", "--root=/", "unmask", "ssh.service")
    run("systemctl", "--root=/", "enable", "ssh.service")
