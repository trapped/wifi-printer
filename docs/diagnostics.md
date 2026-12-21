# Status and printer controls

[All guides](README.md) · [Troubleshooting](troubleshooting.md) · [USB reference](usb.md)

For a quick check, open [live status](http://m2026.local:631/m2026.html), [status JSON](http://m2026.local:631/m2026/status.json) or the [CUPS queue](http://m2026.local:631/printers/M2026) on your LAN. For searchable history and charts, see [Print Desk](print-desk.md).

## Read the printer over Wi-Fi

Run commands from the repository root with Python 3. The network client uses the standard library. Pass `--host` to diagnostic commands to contact the Pi. Omitting it selects a directly attached USB printer. The `print`, `job` and `jobs` commands always use IPP.

```sh
./printer status --host m2026.local --watch
./printer inspect --host m2026.local --json
./printer usage --host m2026.local
./printer settings --host m2026.local
./printer jobs --host m2026.local
./printer usb-jobs --host m2026.local
./printer firmware --host m2026.local
./printer maintenance --host m2026.local
```

| Command | What it tells you |
| --- | --- |
| `status` | Power, estimated toner and faults. Press Ctrl-C to stop watching. |
| `inspect` | USB link, cartridge types, firmware, counters, settings and hardware. |
| `usage` | Ordinary prints, built-in reports, cartridge installation date, average coverage and service counters. Rated life is a reference count. |
| `settings` | Current values, factory defaults and accepted ranges. |
| `jobs` | CUPS queue and recent history. |
| `usb-jobs` | Occupied slots in the printer’s own [USB job table](usb.md#usb-job-table). Older images may lack this reader. |
| `firmware` | Version fields reported by the printer. Add `--package FILE` to compare a local Samsung ZIP or `.hd`. |
| `maintenance` | Available firmware buttons. Listing them does not activate them. |

Use `./printer firmware --offline --package FILE` to inspect just a local file. The [firmware inspector](firmware.md) cannot install firmware. The tested printer advertised three report buttons. Its [automatic cleaning stages](firmware.md#automatic-cleaning-in-the-published-firmware) have no verified manual USB trigger.

## Wake the printer or print a report

Ordinary print jobs wake a sleeping printer. A full shutdown disconnects USB and requires the physical Power button. For a page-free wake request, run

```sh
./printer wake --host m2026.local
```

**The following command uses paper.** Choose `usage`, `configuration` or `supplies` to request a built-in report. Paper reports may include device identifiers.

```sh
./printer report usage --host m2026.local
```

Over IPP the command returns a job receipt. If a reply is lost, check the queue, output tray and usage count before retrying. The physical report command was verified on an M2026.

## Panel events

With `PANEL_EVENTS=true` in the [image configuration](setup.md#optional-settings), run `./printer button --host m2026.local --watch` to read the last Print Screen event. The Pi never captures the screen or runs a command in response. Actual button presses still need verification.

## Direct USB access

Connect the printer to your computer. Install libusb with `brew install libusb` on macOS or the `libusb-1.0-0` package on Debian. Close other USB printer utilities and wait for active jobs to finish. Most of the diagnostic commands above also work without `--host`.

```sh
./printer link --watch
./printer inspect --identifiers
./printer icon printer.gif
./printer settings
./printer configure auto_power_off=false
```

`link` watches the adapter and endpoint status. `inspect --identifiers` includes private printer and cartridge serials. `icon` saves the printer’s built-in picture.

`configure` previews the change. To **save it permanently** and read it back, add `--apply`, for example `./printer configure auto_power_off=false --apply`. The LAN interface has no settings writer. The test suite checks persistent writes against simulated replies. The test printer’s power settings were left alone.

## Home server automation

Copy [driver/ipp.py](../driver/ipp.py) to the server or import it from the project. As a standalone Python 3 client it needs no extra packages. The commands return JSON. Use the Pi’s DHCP address with `--host` if the server cannot resolve `.local`.

```sh
python3 ipp.py status --host m2026.local
python3 ipp.py print file.pdf --host m2026.local
python3 ipp.py job 12 --host m2026.local
```

The second command submits a real job. Replace `12` with its `job_id`. Before acting on a reading, check freshness, `connected`, `state` and `reason`. Missing data can mean the printer is busy or unreachable. The [JSON and Python examples](usb.md#home-server) show how to reject stale data and track individual submissions.
