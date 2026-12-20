"""Validate private YAML and create a NetworkManager keyfile."""

import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

from driver.settings import validate
from pi.cups import dashboard_url


class StrictLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("Duplicate setting")
        return result


def parse(raw):
    if len(raw) > 8192:
        raise ValueError("Configuration exceeds 8 KiB")
    try:
        config = yaml.load(raw, Loader=StrictLoader)
    except yaml.YAMLError:
        raise ValueError(
            "Invalid YAML. Quote all text including the password."
        ) from None
    if not isinstance(config, dict) or config.keys() - {
        "hostname",
        "dashboard_host",
        "wifi",
        "printer",
        "panel_events",
    }:
        raise ValueError("Check settings against config.example.yaml")
    host = config.get("hostname", "lab-printer")
    if (
        not isinstance(host, str)
        or not re.fullmatch(r"[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host)
        or host == "localhost"
    ):
        raise ValueError("Use a lowercase hostname without dots or a trailing hyphen")
    wifi = config.get("wifi")
    if not isinstance(wifi, dict) or wifi.keys() - {
        "country",
        "ssid",
        "password",
        "psk",
        "hidden",
    }:
        raise ValueError("Check the wifi fields against config.example.yaml")
    country, ssid, password = (wifi.get(k) for k in ("country", "ssid", "password"))
    countries = {
        s[:2]
        for s in Path("/usr/share/zoneinfo/iso3166.tab").read_text().splitlines()
        if not s.startswith("#")
    }
    if not isinstance(country, str) or country not in countries:
        raise ValueError("Use a quoted uppercase ISO country code")
    if (
        not isinstance(ssid, str)
        or not 1 <= len(ssid.encode()) <= 32
        or not ssid.isprintable()
    ):
        raise ValueError("SSID must be 1 to 32 bytes of printable text")
    if "psk" in wifi:
        if (
            "password" in wifi
            or not isinstance(wifi["psk"], str)
            or not re.fullmatch(r"[a-fA-F0-9]{64}", wifi["psk"])
        ):
            raise ValueError(
                "Use either a quoted 64-digit hexadecimal WPA2 PSK or a password"
            )
    elif (
        not isinstance(password, str)
        or not re.fullmatch(r"[ -~]{8,63}", password)
        or password == "replace-me"
    ):
        raise ValueError(
            "Supply a quoted WPA2 password of 8 to 63 printable ASCII characters"
        )
    hidden = wifi.get("hidden", False)
    if hidden is not True and hidden is not False:
        raise ValueError("hidden must be true or false")
    panel = config.get("panel_events", False)
    if type(panel) is not bool:
        raise ValueError("panel_events must be true or false")
    dashboard = config.get("dashboard_host")
    dashboard_url(dashboard)
    return (
        host,
        wifi,
        {"printer": validate(config.get("printer", {})), "panel_events": panel},
        dashboard,
    )


def keyfile(wifi):
    ssid = wifi["ssid"].encode()
    # NetworkManager also accepts SSIDs as byte arrays. This preserves spaces,
    # semicolons and non-ASCII names without keyfile string escaping.
    octets = "".join(f"{b};" for b in ssid)
    psk = (
        wifi.get("psk")
        or hashlib.pbkdf2_hmac("sha1", wifi["password"].encode(), ssid, 4096, 32).hex()
    )
    return f"""[connection]
id=printer-wifi
type=wifi
autoconnect=true
autoconnect-retries=0

[wifi]
mode=infrastructure
ssid={octets}
hidden={str(wifi.get("hidden", False)).lower()}
powersave=2

[wifi-security]
key-mgmt=wpa-psk
psk={psk}

[ipv4]
method=auto

[ipv6]
method=auto
"""


if __name__ == "__main__":
    try:
        host, wifi, printer, dashboard = parse(sys.stdin.buffer.read(8193))
    except ValueError as exc:
        sys.exit(f"Configuration error — {exc}")
    if "--write" in sys.argv:
        Path("hostname").write_text(host + "\n")
        Path("country").write_text(wifi["country"])
        Path("wifi").write_text(keyfile(wifi))
        Path("device.json").write_text(json.dumps(printer))
        Path("dashboard").write_text(dashboard or "")
    if printer["printer"]:
        print(
            "Persistent USB settings requested:", ", ".join(sorted(printer["printer"]))
        )
    print(f"Printer address: ipp://{host}.local:631/printers/M2026")
