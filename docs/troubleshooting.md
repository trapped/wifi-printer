# Troubleshooting

[All guides](README.md) · [First boot](flashing.md#check-the-first-boot) · [Status and controls](diagnostics.md)

Start by opening the [queue](http://m2026.local:631/printers/M2026) and [live status](http://m2026.local:631/m2026.html) from your home network. Replace `m2026.local` with your configured hostname if it differs.

## The Pi is missing

1. Check the Pi’s separate power cable in **PWR IN** and the card. The printer’s USB cable goes through the OTG adapter into **USB**. See the [wiring diagram](flashing.md#connect-the-printer).
2. Give first boot a few minutes, then check the router’s DHCP leases. If there is no lease, check the country, network name, password and 2.4 GHz coverage. The image uses WPA2 Personal.
3. If you have an address, substitute it for `m2026.local` in the queue URL. If the page loads by IP, the Wi-Fi link works. Check discovery and client isolation on your router or access point.

The Pi allows printing on directly connected local networks. Use a trusted LAN and keep TCP 631 private. [CUPS discovery](https://openprinting.github.io/cups/doc/sharing.html) uses DNS-SD over mDNS. Allow UDP 5353 on the local network. CUPS administration stays on the Pi. Fresh images disable SSH and interactive setup.

## The Mac offers Generic PostScript

Look for **Bonjour** under Kind. The driverless choice under **Use** can show the model name. If the only choice is **Bonjour Shared** or **Generic PostScript Printer**, close the dialog and check whether your card needs the [AirPrint update](updates.md). An old USB queue on the Mac points at a different connection.

For installations with a configured HTTPS dashboard, check `PRINTER_HOSTNAME` and `DASHBOARD_HOST` in `.env`, then run `bash tests/airprint.sh` from a Mac on the LAN. It checks Bonjour, IPP, IPPS and accepted formats without printing. See [driverless discovery](protocol.md#driverless-discovery) for the two CUPS compatibility changes.

## Jobs stall or the printer is offline

```sh
./printer jobs --host m2026.local
./printer status --host m2026.local --json
```

- **No USB connection.** If the Pi responds with `"connected": false`, check the OTG port, cable and printer power. A fully powered-off printer needs a press of its Power button.
- **Sleep.** A [steady blue power light](https://support.hp.com/bg-en/document/c05622346) indicates power save. Ordinary jobs can wake the printer. For a paper-free check, run `./printer wake --host m2026.local`.
- **Busy or stopped.** Check the paper, tray, lights, reported fault and queue before submitting again. After a network timeout the original job may still print.
- **Status works but details time out.** Close other USB printer utilities and wait for active jobs to finish. If detailed reads still time out while idle, power-cycle the printer. A healthy USB link alone cannot tell you whether the command processor is responding. Check `./printer usage --host m2026.local` before retrying a report. See [recovering USB reads](usb.md#recovering-detailed-usb-reads).

## The card reader disconnects

On macOS, `./printer align --card` opens an alignment window. Use `./printer align --card --check` for a single reading. It tracks one removable USB disk of at least 4 GiB, showing capacity, device path and reconnects. An empty reader or a connected printer alone cannot turn the display green. Aim for five uninterrupted seconds before [flashing](flashing.md). Still wait for the full read-back verification.

## The Mac loses a directly connected printer

With Apple’s Swift tools installed, run `./printer align`. It lists USB hubs across the Mac and sends no USB requests. A dock’s USB 3 card reader can keep working when its USB 2 hub disconnects. If you see **USB 3 hub only**, adjust the Mac plug. If the USB 2 hub is visible, check printer power and the USB cable. The window turns green after five uninterrupted seconds of Samsung detection.

## Pages have streaks or repeated marks

Run `./printer proof` with Docker running. It creates `dist/proof.pdf` and `dist/proof.spl` without printing. To print one test sheet, run `./printer print dist/proof.pdf`. The A4 page includes a 100 mm ruler, a dashed border 10 mm from the edges and grayscale steps.

If the same marks appear on a [built-in report](diagnostics.md#wake-the-printer-or-print-a-report), the printer produced them independently of the Rust driver. See [print quality checks](usb.md#print-quality) and [Samsung’s illustrated cleaning guide](https://printersetup.ext.hp.com/ts/manual/Samsung%20M2020%20Series/English/manual/maintenance_4.htm).
