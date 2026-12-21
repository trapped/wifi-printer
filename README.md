# Wi-Fi printing for the Samsung Xpress M2026

A Raspberry Pi Zero 2 W shares the USB printer over Wi-Fi. Choose **Samsung Xpress M2026** in the print dialog. The Pi renders documents locally, so phones and computers need no Samsung software.

The examples use the default hostname `m2026`. Substitute your `PRINTER_HOSTNAME` if you change it. The queue is `ipp://m2026.local:631/printers/M2026`. The Pi also serves a [live status page](http://m2026.local:631/m2026.html) and [status JSON](http://m2026.local:631/m2026/status.json) for toner, faults, cartridge and service counters, power settings and firmware.

For searchable job history, CSV export and activity charts, run [Print Desk](desk/README.md) on a separate server. The Pi can print on the LAN without that server or a VPN.

## Flash a card

Use an 8 GB or larger microSD, a reliable card reader, and a Mac with Apple silicon or a native ARM64 Linux computer. Install or start Docker with Linux containers. The host also needs Bash, Python 3.11 or newer and curl. Allow about 12 GB free in Docker and 6 GB on the host. The initial build downloads Pi OS and packages. It uses a privileged Docker container to mount the verified OS image by loop device. Wi-Fi configuration happens later in an offline, unprivileged container.

1. Create your private `.env` from [the example](.env.example). If you already have a `.env`, edit that file directly.

   ```sh
   cp -n .env.example .env
   chmod 600 .env
   ```

   Set `WIFI_COUNTRY` to your two-letter country code, `WIFI_SSID` to the exact network name and `WIFI_PASSWORD` to the WPA2 Personal passphrase. The [Zero 2 W](https://www.raspberrypi.com/documentation/computers/zero.html) needs **2.4 GHz** and a network that permits clients to reach each other. If you have the 64-digit hexadecimal WPA2 key for this SSID, use `WIFI_PSK` in place of `WIFI_PASSWORD`. Protect either value like a password.

   Use one `KEY=value` per line. Quoted values preserve edge spaces. Single quotes are literal, double quotes use JSON escapes and comments occupy a whole line. The reader never executes shell expressions. Process environment values take precedence. Image settings travel to an offline container over standard input. The Docker build excludes local configuration.

   Set `DASHBOARD_HOST` only if you operate an HTTPS dashboard. Use a DNS name without a scheme, port or path. The image sets **Show Printer Web Page** to that address and permits the same hostname on the IPP relay. Otherwise the Pi links to its local CUPS page.

   **Power and device settings** are opt-in. Ordinary jobs wake the printer from sleep. If the printer switches off completely and drops off USB, someone has to press Power. Leave `PRINTER_SETTINGS` unset to preserve the printer's settings. To save specific values permanently, use a single JSON object with the [supported names and ranges](config.example.yaml). For example, `PRINTER_SETTINGS='{"toner_alert":true,"toner_alert_percent":10}'` enables a 10% alert. The Pi compares and verifies settings when the printer is idle. Removing a setting later leaves its saved value in place.

   **Existing YAML configurations** still work. `CONFIG=path/to/private.yaml ./printer image` selects that file explicitly. Otherwise the builder uses `.env` or image environment variables, falling back to `config.yaml` when neither is present. Use [config.example.yaml](config.example.yaml) for the YAML format. The two formats supply the same image settings. Client and SSH options use `.env` or process variables independently of YAML.

2. Insert the card. Check the settings and identify its whole disk.

   ```sh
   ./printer check
   ./printer disks
   ```

   For an intermittent USB-C adapter on macOS, use `./printer align --card`. It tracks a single removable USB disk of at least 4 GiB and shows its capacity, device path and any reconnects. An empty reader or a connected printer alone cannot turn the card display green. Use `./printer align --card --check` for one reading without opening a window. A steady connection for five seconds is useful for alignment. The read-back check after flashing is still essential.

3. **Flashing erases the selected disk.** Replace the placeholder with your card's path, such as `/dev/disk5` on macOS or `/dev/sdb` on Linux. On Linux unmount all card partitions first.

   ```sh
   ./printer flash /dev/diskN
   ```

   Confirm the disk by typing its exact path again. The script checks the device before and after the build, writes the 4 GiB image and verifies the entire written range by reading it back. macOS ejects the card after verification. On macOS and Linux kernels with a disk sequence number, a USB reconnect invalidates the device selection even when the path stays the same. If that happens, check the cable and select the card again. Never boot an interrupted write.

   On macOS, `./printer flash /dev/diskN --mac-dialog` uses Apple's `authopen` system dialog. It asks for read and write access to the matching raw disk, such as `/dev/rdisk5` for `/dev/disk5`. It rechecks the card after approval and keeps the same device open through verification. The standard command uses `sudo` in Terminal.

   Flashing replaces the partition table and filesystems. It leaves space beyond the image untouched until the Pi expands its filesystem. Back up every partition you need first. If macOS offers to initialize a Linux partition, dismiss the prompt. For a reader that reports fixed media, use `./printer image` and select **Use custom** in Raspberry Pi Imager. Choose `dist/m2026.img` and skip Imager customization.

4. Insert the card into the unpowered Pi. Leave the square USB-B plug in the Samsung. Plug the rectangular USB-A end of that same cable into a [micro-USB male to USB-A female OTG host adapter](https://www.raspberrypi.com/products/micro-usb-male-to-usb-a-female-cable/). Connect the adapter to the Pi's **USB** port next to mini-HDMI.

   ```text
   Pi Zero 2 W
   USB     ─── OTG adapter ─── existing USB-A to USB-B cable ─── Samsung
   PWR IN  ─── 5 V, 2.5 A micro-USB power supply
   ```

   The Samsung uses its own mains cable. Turn on the printer, then power the Pi through **PWR IN**. Allow a few minutes on first boot for filesystem expansion and wireless association. No downloads, keyboard, hub or Mac connection are needed at the printer.

### Check the first boot without using paper

You can power up the Zero before the OTG adapter arrives. From a Mac on the same LAN, open the [queue](http://m2026.local:631/printers/M2026) and [live status](http://m2026.local:631/m2026.html), or run these commands from this repository.

```sh
./printer jobs --host m2026.local
./printer status --host m2026.local --json
```

The queue can return an empty list or a completed `application/vnd.cups-command` status check before the first print. A fresh `"connected": false` reading means the Zero is responding but cannot see the Samsung. The status command exits with code 1 in that case. Check the OTG port, cable and printer power. Once `connected` is true, check the state and toner reading. Power save is normal. A [sleep warning](docs/usb.md#sleep-and-the-usb-error-bit) means the printer and USB interface disagree. If neither page opens, try the Zero's DHCP address in place of `m2026.local`.

## Print

- **iPhone and iPad** — on home Wi-Fi, choose Print → Printer → **Samsung Xpress M2026**. No VPN or Samsung app is required. The printer information screen can also show the black toner level.
- **Mac** — open System Settings → Printers & Scanners → Add Printer. Select **Samsung Xpress M2026 @ m2026** with kind **Bonjour**. Leave **Use** on the automatically selected model or AirPrint. On the tested Mac the driverless choice shows the model name. If the kind is **Bonjour Shared** or the driver says **Generic PostScript Printer**, close the dialog and check the Pi image and discovery records below. The old USB queue only works with a cable attached to that Mac.
- **Android** — enable the default print service and choose the discovered printer.
- **Windows and Linux** — use IPP discovery or add the URL above. Replace `m2026.local` with your chosen hostname or the Pi's DHCP address if multicast DNS is unavailable.
- **Queue and jobs** — open [the printer page](http://m2026.local:631/printers/M2026). Check job state there or use the commands below. The server can queue work while the printer is disconnected.

### Away from home

Connect to your VPN. A private IPP relay on the home server can forward port 631 to the same Pi queue. Bind it only to the VPN interface and keep port 631 closed on the internet router. The final hop to the printer Pi uses your LAN. Multicast discovery for `.local` stays on the LAN.

Set `DASHBOARD_HOST` on the Zero to the DNS name of your server if it also relays IPP. For example, a server at `desk.example.test` can publish `ipp://desk.example.test:631/printers/M2026` via private DNS. Use your own name and a trusted HTTPS certificate.

When an Apple device cannot browse VPN printers, open **Device** in [Print Desk](desk/README.md) in Safari while connected to the VPN. If configured, the optional AirPrint profile adds one printer at the relay address. Review the destination in Settings before installing it and keep the VPN connected to use it. Home Wi-Fi printing needs no profile.

### Command line

The IPP commands and manual duplex use `PRINTER_HOST` or the configured Pi hostname with `.local` appended. An explicit `--host` overrides the IPP default. For example, over the VPN run `./printer print document.pdf --host desk.example.test` with your own relay name. The `lp` commands below take a host directly.

```sh
./printer print document.pdf --quality normal   # returns a JSON job receipt
./printer job 12                               # substitute the returned job_id
lpstat -h m2026.local -t
lp -h m2026.local -d M2026 document.pdf
lp -h m2026.local -d M2026 -o print-quality=5 -o media=A4 document.pdf
lp -h m2026.local -d M2026 -o TonerSave=True -o number-up=2 document.pdf
lp -h m2026.local -d M2026 -o Halftone=Photo photo.jpg
lp -h m2026.local -d M2026 -o PageSize=A6 -o fit-to-page card.pdf
lp -h m2026.local -d M2026 -o PageSize=Custom.300x500 -o fit-to-page label.pdf
```

**Two-sided A4 PDFs** use two passes. Run `./printer duplex document.pdf` from macOS or Linux with CUPS client tools. For another host use `PRINTER_HOST=other.local ./printer duplex document.pdf`. Start with a two-page test. The script sends even backs in reverse order, waits for you to reload the stack and sends odd fronts. Keep blank paper underneath for an odd final page. Avoid concurrent jobs between passes.

### Options

| Function | Supported choices |
| --- | --- |
| Quality | Draft with toner saving, normal 600 dpi, high 1200 dpi raster mode |
| Paper | A4, A5, A6, Letter, Legal, Executive, JIS B5, ISO B5, Folio, Oficio, 4×6 and C5, C6, DL, #10, Monarch envelopes |
| Custom sizes | Width 216–612 points and height 360–1008 points. One inch is 72 points. Use a named size when available. |
| Feed and stock | Auto or manual, plain, thick, thin, bond, colored, card, labels, envelopes, preprinted, cotton, recycled, archive |
| Grayscale | `Halftone=Screen`, `Photo` or `Threshold`, `EdgeEnhance=Off`, `Normal` or `Maximum` |
| Tone | `Density` takes −50, −25, 0, 25 or 50. `Brightness` and `Contrast` also accept 10-point steps from −50 to 50. Positive brightness makes the page lighter. |
| Savings | `TonerSave=True`, `SkipBlankPages=True`, page ranges, copies and N-up |
| Experimental engine controls | `JamRecovery=On`, `EconoMode=On` or `Off`, and `TonerDensity=1` through `5`. Leave at `Printer` to omit the command. Firmware effects remain unverified. |

Driver-specific options vary by client. Use `lpoptions -h m2026.local -p M2026 -l` to see the server's options. Automatic duplex, color printing and scanning require different hardware. Queue completion alone cannot confirm physical page delivery. Manual feed can require a panel button press. See the [Samsung tray instructions](https://printersetup.ext.hp.com/ts/manual/Samsung%20M2020%20Series/English/manual/media_and_tray.htm).

## Read and control the printer

The following diagnostics work with a directly connected printer or the Pi. Omit `--host m2026.local` for direct USB. The local reader uses Python 3 and libusb (`brew install libusb` on macOS, `libusb-1.0-0` on Debian). Close other USB printer utilities and wait for any active jobs before using it. The network commands use Python's standard library. The `print` and `job` commands always use IPP and default to `m2026.local`.

```sh
./printer status --host m2026.local --watch
./printer jobs --host m2026.local
./printer usb-jobs --host m2026.local
./printer firmware --host m2026.local
./printer inspect --host m2026.local --json
./printer usage --host m2026.local
./printer settings --host m2026.local
./printer maintenance --host m2026.local
./printer wake --host m2026.local
./printer report usage --host m2026.local  # prints a sheet
```

- **Status** reports power, toner and faults. `inspect` includes the USB link, cartridge types, firmware, counters, supported settings and hardware. `usage` splits ordinary prints from built-in reports and gives the cartridge installation date, average coverage and service counters. Rated life is a reference count. Actual wear can vary.
- **Printer memory** shows occupied slots in Samsung's [USB job table](docs/usb.md#usb-job-table) with `usb-jobs`. Use `jobs` for the CUPS queue and history. Older Pi images may lack the table reader.
- **Firmware** compares the version fields returned by the printer. Add `--package FILE` for a local Samsung ZIP or `.hd`. Use `./printer firmware --offline --package FILE` to inspect just the file. See [firmware inspection and release notes](docs/firmware.md). This command cannot install firmware.
- **Maintenance** lists firmware buttons without activating them. Samsung's [published firmware](docs/firmware.md#automatic-cleaning-in-the-published-firmware) has automatic cleaning stages. The tested M2026 advertised three report buttons and no manual USB cleaning control. For marks that also appear on built-in reports, see [Samsung's cleaning guide](https://printersetup.ext.hp.com/ts/manual/Samsung%20M2020%20Series/English/manual/maintenance_4.htm) and [print quality checks](docs/usb.md#print-quality).
- **Wake** sends a page-free job to a sleeping printer. Ordinary print jobs do not require a separate wake call. `report` prints a built-in `configuration`, `supplies` or `usage` page. Over IPP the command returns a job receipt. Check the printer before retrying a report if a reply is lost.
- **Panel events** are optional. Set `PANEL_EVENTS=true` in `.env` and use `./printer button --host m2026.local --watch` to read the last Print Screen event. The Pi never captures the screen or runs a command in response. Actual button presses still need verification.
- **Home server** can run [driver/ipp.py](driver/ipp.py) as a standalone file using Python 3. Run `python3 ipp.py print file.pdf`, `python3 ipp.py job 12` or `python3 ipp.py status` for JSON results. Use `--host` with the Pi's DHCP address if the server does not resolve `.local`. Check freshness, `connected`, `state` and `reason` before using a reading. Missing data can mean the printer is busy or unreachable. See the [USB and JSON reference](docs/usb.md).

### Direct USB only

```sh
./printer link --watch                 # watch the adapter and endpoint status
./printer inspect --identifiers        # includes private printer and cartridge serials
./printer icon printer.gif             # save the printer's built-in picture
./printer configure auto_power_off=false          # preview
./printer configure auto_power_off=false --apply  # save and verify
```

`./printer settings` lists the device's current values, factory defaults and accepted ranges. The local command previews changes unless you supply `--apply`. The LAN interface has no settings writer. The physical report command was verified on an M2026. Persistent setting changes have tests with simulated replies and have not been applied to the test printer.

## Update an existing Pi

The original card disables SSH. The [in-place AirPrint update](docs/updates.md) uses the Mac-readable boot volume once and keeps the Pi's installation, network settings and printer queue. It targets this project's existing, already booted M2026 image. To opt into SSH, set `PRINTER_SSH_USER`, `PRINTER_SSH_CIDR` and the dedicated `PRINTER_SSH_KEY` path in `.env` as described in the [SSH setup](docs/updates.md#optional-ssh-access). Move the card to the Mac before running the provisioning command.

```sh
./printer update-card /Volumes/bootfs --enable-ssh
```

Omit `--enable-ssh` to install only the AirPrint fix. After ejection, return the card to the unpowered Pi, connect power and allow the setup boot and normal reboot to finish. With SSH enabled, use `./printer ssh` for a key-only login from this Mac. After verifying the Pi's host key, use `./printer update` to send a signed printing update over SSH.

## Maintenance and troubleshooting

- This appliance allows printing on directly connected local networks. Use a trusted LAN. Keep TCP 631 private. [CUPS sharing](https://openprinting.github.io/cups/doc/sharing.html) uses DNS-SD over mDNS for discovery. Allow UDP 5353 on the local network. CUPS administration is local only. SSH and interactive setup are disabled on fresh images. Job data is discarded after printing and history is kept for one hour.
- Keep the card, `.env`, private YAML, SSH keys, `.cache/` and `dist/` private. The personalized image contains a reusable network key. Delete the image after use and rebuild it to change Wi-Fi credentials. Publish only reviewed, tracked source files.
- `./printer prepare` caches a credential-free OS with CUPS. To refresh packages, remove `.cache/system/system.img.xz` and rebuild. Reflash for OS, USB backend or raster filter changes. The pinned OS version and checksum live in `printer` and `pi/base.sh`.
- **Printer missing** — check the router's DHCP leases. If the printer page opens by IP, the Wi-Fi link works and discovery is the likely issue. If there is no lease, check 2.4 GHz, country, password and client isolation. WPA3-only and enterprise Wi-Fi are outside this configuration.
- **Job stalls** — check the USB OTG port, paper, cable and printer lights. A [steady blue power light](https://support.hp.com/bg-en/document/c05622346) indicates power save. On the Mac, `./printer align` opens a local cable tester using Apple's Swift tools. A dock can show a working USB 3 card reader even if its USB 2 hub has disconnected. If you see “USB 3 hub only”, check the Mac plug. If the USB 2 hub is visible, check printer power and the USB cable. The tool lists hubs across the Mac. Only five uninterrupted seconds of Samsung detection turn the window green. It sends no USB requests.
- **Quick status works but detailed reads time out** — check for other USB users and wait for active jobs to finish. If the problem persists with an idle queue, power the printer off and back on. Check `./printer usage` before retrying a report. A healthy link reading alone cannot tell whether the printer's command processor is responding.
- **Test page** — `./printer proof` creates `dist/proof.pdf` and its encoded stream without printing. Send the PDF to the network queue. The page has a 100 mm ruler, 10 mm inset border and grayscale steps.

## Development

```sh
./printer test       # Rust, Python, dashboard, driver, DNS-SD, IPP and LAN access tests
./printer boot-test  # build a throwaway card and boot it under ARM64 QEMU
./printer boot-test --update  # provision the old image, apply the patch, test SSH and printing
```

The first suite uses simulated USB replies, a real CUPS scheduler with a capture backend, and a stock Linux USB backend with no physical device. On macOS, the Mac's own rasterizer and IPP client also send Apple Raster and PDF to a temporary queue on loopback. The test leaves the Mac's printer list unchanged.

The boot test uses test credentials, a 512 MiB memory limit and the Pi OS kernel. QEMU emulates a Pi 3B with serial and watchdog adaptations. The test verifies partition and filesystem expansion on a sparse 32 GiB card. It discovers the AirPrint service on a virtual interface and checks the queue at `lab-printer.local`. It cannot test the Zero's radio, printer USB link or physical microSD. See [print protocol and validation](docs/protocol.md) and [USB diagnostics](docs/usb.md).

The optional migration test recreates the original queue, PPD and stock scheduler in the disposable container. It works from a source snapshot and runs offline after building the emulator. It uses a throwaway SSH key generated inside the guest, checks that the original queue and network identity survive, rejects the wrong key and off-subnet access, and exercises a signed update over SSH.

## License

The project's original code is available under the [MIT License](LICENSE). The bundled Inter font has its own [SIL Open Font License](desk/static/Inter-OFL.txt). Raspberry Pi OS, CUPS and other third-party software retain their respective licenses.
