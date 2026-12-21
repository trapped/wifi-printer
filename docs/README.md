# wifi-printer documentation

[Project overview](../README.md) · [Driver source](../driver/src/) · [Image builder](../printer)

## First print

1. [Set up the Pi](setup.md). Check the parts, install the build tools and configure Wi-Fi.
2. [Flash the microSD](flashing.md). Verify the write, connect the printer and power supply, then check the queue without using paper.
3. [Print on your home network](printing.md). Add the printer to a phone or computer, use the command line or try manual two-sided printing.

Run `./printer` commands from the repository root. Examples use `m2026.local`. If you changed `PRINTER_HOSTNAME`, substitute your hostname followed by `.local`.

## Day to day

| I want to… | Guide |
| --- | --- |
| Find a missing printer, a stalled job or a print defect | [Troubleshooting](troubleshooting.md) |
| Check toner, page counts, power or the print queue | [Status and controls](diagnostics.md) |
| View charts, search jobs or download a CSV | [Print Desk on a home server](print-desk.md) |
| Print away from home or install a VPN AirPrint profile | [VPN access](vpn.md) |
| Update an existing card or enable key-only SSH | [Updates](updates.md) |
| Print from a script or read the status JSON | [Home server API](usb.md#home-server) |

## Inside the project

- [Development](development.md) covers the test suites, emulated boot and migration checks.
- [Print protocol](protocol.md) follows a job from CUPS to SPL3 and explains the AirPrint compatibility changes.
- [USB diagnostics](usb.md) documents device replies, sleep, service codes, cleaning and the limits of the hardware tests.
- [Firmware inspection](firmware.md) compares builds and describes what the read-only inspector can establish.
