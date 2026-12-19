"""Local USB diagnostics and fixed commands for the Pi's CUPS queue."""

import argparse
import http.client
import json
import sys
import time
from pathlib import Path

from . import ipp, settings, status
from .backend import REPORTS, exclusive
from .usage import read_usage
from .usbio import DeviceError, Missing, connect


def remote_action(server, name):
    cmd = "Wake" if name == "wake" else next(k for k, v in REPORTS.items() if v == name)
    return ipp.command(server, cmd)


def request(args):
    what = args.command
    if args.host:
        if what in ("report", "wake"):
            return remote_action(args.host, args.name if what == "report" else "wake")
        sample = ipp.remote_snapshot(args.host)
        if what == "button":
            if "last_button" not in sample:
                raise DeviceError("Set panel_events to true in the Pi configuration")
            return {"last_button": sample["last_button"]}
        if what == "link" and not sample.get("connected"):
            return {
                "connected": sample.get("connected"),
                "message": sample.get("message"),
            }
        if what in ("settings", "usage", "link", "maintenance"):
            key = "settings" if what == "maintenance" else what
            if key not in sample:
                if sample.get("diagnostics_timeout"):
                    raise DeviceError(
                        "USB diagnostics timed out. Check power and the USB cable"
                    )
                raise DeviceError("Waiting for an idle printer")
            if what == "maintenance":
                if "maintenance" not in sample[key]:
                    raise DeviceError("This Pi image has no maintenance data")
                return sample[key]["maintenance"]
            return (
                {"connected": True, **sample[what]} if what == "link" else sample[what]
            )
        return sample

    changes = settings.parse_pairs(args.pairs) if what == "configure" else {}
    with exclusive(), connect() as usb:
        if what == "status":
            return status.status(usb)
        if what == "link":
            return {"connected": True, **usb.link()}
        if what == "inspect":
            return status.inspect(usb, args.identifiers)
        if what == "wake":
            return status.wake(usb)
        if what == "button":
            status.require_support(usb, "SCR")
            return {"event": status.button(usb)}
        status.require_idle(usb, read_only=what in ("settings", "maintenance", "usage"))
        if what == "usage":
            status.require_support(usb, "AMPV")
            return read_usage(usb)
        if what == "icon":
            status.require_support(usb, "PIC")
            data = status.printer_icon(usb)
            with args.path.open("xb") as f:
                f.write(data)
            return {"saved": str(args.path)}
        status.require_support(usb, "IDS")
        if what == "report":
            settings.report(usb, args.name)
            return {"accepted": args.name}
        snapshot = settings.read_settings(usb)
        if what == "settings":
            return snapshot
        if what == "maintenance":
            return snapshot["maintenance"]
        pending = settings.plan(snapshot, changes)
        diff = {
            k: {"from": snapshot["current"][k], "to": v} for k, v in pending.items()
        }
        if args.apply and pending:
            settings.apply(usb, snapshot, changes)
        return {"changes": diff, "applied": bool(args.apply and pending)}


def describe(obj, indent=""):
    for key, value in obj.items():
        name = key.replace("_", " ")
        if isinstance(value, dict):
            print(indent + name.capitalize())
            describe(value, indent + "  ")
        else:
            if isinstance(value, list):
                value = ", ".join(map(str, value))
            print(f"{indent}{name:<25} {value if value is not None else '—'}")


def display(args, result):
    if args.json:
        print(json.dumps(result, ensure_ascii=False), flush=True)
    elif args.command == "maintenance":
        print(
            "Firmware buttons — " + (", ".join(result["buttons"]) or "none advertised")
        )
        print(
            "USB cleaning controls — "
            + (", ".join(result["cleaning_controls"]) or "none advertised")
        )
        print(
            "Samsung cleaning guide — https://printersetup.ext.hp.com/ts/manual/Samsung%20M2020%20Series/English/manual/maintenance_4.htm"
        )
    elif args.command == "settings":
        print(f"{'Setting':<24} {'Current':<12} {'Factory':<12} Allowed")
        for key, value in result["current"].items():
            allowed = result["limits"][key]
            sep = ", " if settings.FIELDS[key].choices else ".."
            print(
                f"{key:<24} {str(value).lower():<12} {str(result['factory'][key]).lower():<12} "
                + sep.join(str(x).lower() for x in allowed)
            )
        print("Reports available — " + ", ".join(result["reports"]))
    elif args.command == "configure":
        if not result["changes"]:
            print("Already set. No writes needed.")
        else:
            for key, change in result["changes"].items():
                print(f"{key}  {change['from']} → {change['to']}")
            print(
                "Saved and verified."
                if args.apply
                else "Preview only. Add --apply to save on the printer."
            )
    elif args.command in ("status", "wake") and "state" in result:
        percent = result.get("toner_percent")
        suffix = f" · Black toner {percent}%" if percent is not None else ""
        if result.get("service_code"):
            suffix += " · " + result["service_code"]
        if result.get("diagnostics_timeout"):
            suffix += " · USB diagnostics timed out"
        print(f"Samsung M2026 · {result['message']}{suffix}", flush=True)
    else:
        describe(result)


def main():
    parser = argparse.ArgumentParser(prog="./printer", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "status",
        "inspect",
        "usage",
        "settings",
        "maintenance",
        "configure",
        "wake",
        "report",
        "button",
        "icon",
        "link",
    ):
        p = sub.add_parser(name)
        p.set_defaults(host=None, watch=False, identifiers=False)
        p.add_argument("--json", action="store_true")
        if name not in ("configure", "icon"):
            p.add_argument(
                "--host",
                type=ipp.host,
                help="Query the Pi over the LAN instead of local USB",
            )
        if name in ("status", "button", "link"):
            p.add_argument("--watch", action="store_true", help="Watch until Ctrl-C")
        if name == "inspect":
            p.add_argument(
                "--identifiers",
                action="store_true",
                help="Include private serial numbers (local USB only)",
            )
        elif name == "configure":
            p.add_argument("pairs", metavar="name=value", nargs="+")
            p.add_argument(
                "--apply",
                action="store_true",
                help="Save persistent changes and verify by reading them back",
            )
        elif name == "report":
            p.add_argument(
                "name",
                choices=settings.REPORTS,
                help="Print a built-in report on paper",
            )
        elif name == "icon":
            p.add_argument(
                "path", type=Path, help="New .gif file for the printer's built-in icon"
            )
    args = parser.parse_args()
    if args.host and args.identifiers:
        parser.error("Serial numbers are local USB only")
    last = None
    while True:
        try:
            result = request(args)
        except Missing as exc:
            if args.command not in ("status", "inspect", "link"):
                raise
            result = {
                "connected": False,
                "state": "offline",
                "message": str(exc),
                "toner_percent": None,
            }
        except (DeviceError, OSError, http.client.HTTPException, ValueError) as exc:
            if not args.watch:
                raise
            result = {"connected": None, "state": "unknown", "message": str(exc)}
        change = (
            (
                result.get("state"),
                result.get("raw_status"),
                result.get("diagnostics_timeout"),
            )
            if args.command == "status"
            else result
        )
        if not args.watch or change != last:
            display(args, result)
            sys.stdout.flush()
        if not args.watch:
            return 1 if result.get("connected") is False else 0
        last = change
        time.sleep(1)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (
        DeviceError,
        OSError,
        ValueError,
        http.client.HTTPException,
    ) as exc:
        sys.exit(f"Printer — {exc}")
