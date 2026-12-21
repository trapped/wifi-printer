"""Read deployment settings as data. Never source the file or export its secrets."""

import argparse
import json
import os
import sys
from pathlib import Path

from driver.ipp import host
from pi.cups import dashboard_url

IMAGE_KEYS = {
    "PRINTER_HOSTNAME",
    "DASHBOARD_HOST",
    "WIFI_COUNTRY",
    "WIFI_SSID",
    "WIFI_PASSWORD",
    "WIFI_PSK",
    "WIFI_HIDDEN",
    "PANEL_EVENTS",
    "PRINTER_SETTINGS",
}
KEYS = IMAGE_KEYS | {
    "PRINTER_HOST",
    "AIRPRINT_RELAY_IP",
    "PRINTER_SSH_USER",
    "PRINTER_SSH_CIDR",
    "PRINTER_SSH_KEY",
}


def parse(text):
    settings = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not sep or key not in KEYS or key in settings:
            raise ValueError(f"Unknown, missing or duplicate key on .env line {number}")
        if value.startswith('"'):
            try:
                value = json.loads(value)
                value.encode("utf-8")
            except ValueError:
                raise ValueError(
                    f"Invalid double quotes on .env line {number}"
                ) from None
        elif value.startswith("'"):
            if len(value) < 2 or not value.endswith("'"):
                raise ValueError(f"Invalid single quotes on .env line {number}")
            value = value[1:-1]
        if not value.isprintable():
            raise ValueError(f"Invalid character on .env line {number}")
        settings[key] = value
    return settings


def read_settings(path=Path(".env"), environ=os.environ):
    settings = {}
    if path.exists():
        with path.open("rb") as f:
            data = f.read(8193)
        if len(data) > 8192:
            raise ValueError(".env exceeds 8 KiB")
        try:
            settings = parse(data.decode("utf-8"))
        except UnicodeDecodeError:
            raise ValueError(".env must be UTF-8") from None
    overrides = {k: environ[k] for k in KEYS if k in environ}
    # A process override can switch authentication methods.
    if overrides.keys() & {"WIFI_PASSWORD", "WIFI_PSK"}:
        settings.pop("WIFI_PASSWORD", None)
        settings.pop("WIFI_PSK", None)
    return settings | overrides


def boolean(settings, name):
    value = settings.get(name, "false").lower()
    if value not in ("true", "false"):
        raise ValueError(f"{name} must be true or false")
    return value == "true"


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Duplicate printer setting")
    return dict(pairs)


def image_input(environ=os.environ):
    """Translate only image settings. The offline Pi validator checks both formats."""
    config = environ.get("CONFIG")
    if (
        not config
        and not Path(".env").exists()
        and not IMAGE_KEYS.intersection(environ)
    ):
        if not Path("config.yaml").is_file():
            raise ValueError("Copy .env.example to .env and set your Wi-Fi settings")
        config = "config.yaml"
    if config:
        with Path(config).open("rb") as f:
            return f.read(8193)
    settings = read_settings(environ=environ)
    wifi = {
        key[5:].lower(): value
        for key, value in settings.items()
        if key.startswith("WIFI_")
    }
    wifi["hidden"] = boolean(settings, "WIFI_HIDDEN")
    try:
        printer = json.loads(
            settings.get("PRINTER_SETTINGS", "{}"), object_pairs_hook=unique
        )
    except (ValueError, RecursionError):
        raise ValueError(
            "Use one JSON object with distinct keys for PRINTER_SETTINGS"
        ) from None
    return json.dumps(
        {
            "hostname": settings.get("PRINTER_HOSTNAME", "m2026"),
            "dashboard_host": settings.get("DASHBOARD_HOST") or None,
            "wifi": wifi,
            "panel_events": boolean(settings, "PANEL_EVENTS"),
            "printer": printer,
        },
        ensure_ascii=False,
    ).encode()


def client_host(settings):
    try:
        return host(
            settings.get("PRINTER_HOST")
            or settings.get("PRINTER_HOSTNAME", "m2026") + ".local"
        )
    except argparse.ArgumentTypeError as exc:
        raise ValueError(str(exc)) from None


def main(action):
    if action == "image":
        if sys.stdout.isatty():
            raise ValueError(
                "Use ./printer check to validate the private configuration"
            )
        sys.stdout.buffer.write(image_input())
        return
    settings = read_settings()
    if action == "host":
        print(client_host(settings))
    elif action == "dashboard":
        value = settings.get("DASHBOARD_HOST", "")
        dashboard_url(value)
        print(value)
    elif action == "relay":
        print(settings.get("AIRPRINT_RELAY_IP", ""))
    elif action == "hostname":
        print(settings.get("PRINTER_HOSTNAME", "m2026"))
    else:
        raise ValueError("Unknown configuration option")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (ValueError, OSError) as exc:
        sys.exit(f"Configuration error — {exc}")
