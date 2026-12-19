# Wi-Fi printing for the Samsung Xpress M2026

A Raspberry Pi Zero 2 W shares the USB printer on your home network. Choose **Samsung Xpress M2026** in the print dialog or connect to `ipp://lab-printer.local:631/printers/M2026`. The Pi renders documents locally. Client devices use IPP and need no Samsung software.

## Flash a card

Use an 8 GB or larger microSD, a reliable card reader, and a Mac with Apple silicon or a native ARM64 Linux computer. Install or start Docker with Linux containers. The host also needs Bash, Python 3 and curl. Allow about 12 GB free in Docker and 6 GB on the host. The initial build downloads Pi OS and packages. It uses a privileged Docker container to mount the verified OS image by loop device. Wi-Fi configuration happens later in an offline, unprivileged container.

1. Edit **config.yaml** locally. On a fresh clone create it first.

   ```sh
   cp -n config.example.yaml config.yaml
   chmod 600 config.yaml
   ```

   Use your country code, exact Wi-Fi name and WPA2 Personal passphrase. Keep strings quoted, especially if they contain `#`, spaces or punctuation. The [Zero 2 W](https://www.raspberrypi.com/documentation/computers/zero.html) needs **2.4 GHz**. Avoid guest networks with client isolation. The default hostname is `lab-printer` and the paper default is A4.

2. Insert the card. Check the settings and identify its whole disk.

   ```sh
   ./printer check
   ./printer disks
   ```

3. **Flashing erases the selected disk.** Replace the placeholder with your card's path, such as `/dev/disk5` on macOS or `/dev/sdb` on Linux. On Linux unmount all card partitions first.

   ```sh
   ./printer flash /dev/diskN
   ```

   Confirm the disk by typing its exact path again. The script checks the device, writes the 4 GiB image and verifies the entire written range by reading it back. macOS ejects the card after verification. If macOS offers to initialize a Linux partition, dismiss the prompt. For a reader that reports fixed media, use `./printer image` and select **Use custom** in Raspberry Pi Imager. Choose `dist/m2026.img` and skip Imager customization.

4. Insert the card into the Pi. Connect the Samsung's USB printer cable through a **micro-USB OTG host adapter** to the Pi port marked **USB**. Use **PWR IN** for the separate 5 V power supply. Turn on the printer, then power the Pi. Allow a few minutes on first boot for filesystem expansion and wireless association. No downloads, keyboard or Mac connection are needed at the printer.

## Print

- **iPhone, iPad and Mac** — choose the shared printer in AirPrint. On macOS you can add it under System Settings → Printers & Scanners. A saved USB queue on the Mac points at the cable, so select the newly discovered network queue.
- **Android** — enable the default print service and choose the discovered printer.
- **Windows and Linux** — use IPP discovery or add the URL above. Replace `lab-printer.local` with your chosen hostname or the Pi's DHCP address if multicast DNS is unavailable.
- **Queue and jobs** — open [the printer page](http://lab-printer.local:631/printers/M2026). Check job state there or use the commands below. The server can queue work while the printer is disconnected.

```sh
lpstat -h lab-printer.local -t
lp -h lab-printer.local -d M2026 document.pdf
lp -h lab-printer.local -d M2026 -o print-quality=5 -o media=A4 document.pdf
lp -h lab-printer.local -d M2026 -o TonerSave=True -o number-up=2 document.pdf
lp -h lab-printer.local -d M2026 -o Halftone=Photo photo.jpg
```

**Two-sided A4 PDFs** use two passes. Run `./printer duplex document.pdf` from macOS or Linux with CUPS client tools. For another host use `PRINTER_HOST=other.local ./printer duplex document.pdf`. Start with a two-page test. The script sends even backs in reverse order, waits for you to reload the stack and sends odd fronts. Keep blank paper underneath for an odd final page. Avoid concurrent jobs between passes.

### Options

| Function | Supported choices |
| --- | --- |
| Quality | Draft with toner saving, normal 600 dpi, high 1200 dpi raster mode |
| Paper | A4, A5, Letter, Legal, Executive, JIS B5, ISO B5, Folio, Oficio, 4×6 and C5, DL, #10, Monarch envelopes |
| Feed and stock | Auto or manual, plain, thick, thin, bond, colored, card, labels, envelopes, preprinted, cotton, recycled, archive |
| Grayscale | `Halftone=Screen`, `Photo` or `Threshold`, `EdgeEnhance=Off`, `Normal` or `Maximum` |
| Tone | `Density` and `Contrast` each take -50, -25, 0, 25 or 50 |
| Savings | `TonerSave=True`, `SkipBlankPages=True`, page ranges, copies and N-up |

Driver-specific options vary by client. Use `lpoptions -h lab-printer.local -p M2026 -l` to see the server's options. Automatic duplex, color printing and scanning require different hardware. The queue reports job state and backend errors. It cannot confirm toner percentage or physical page delivery. Manual feed can require a panel button press. See the [Samsung tray instructions](https://printersetup.ext.hp.com/ts/manual/Samsung%20M2020%20Series/English/manual/media_and_tray.htm).

## Maintenance and troubleshooting

- This appliance allows printing on directly connected local networks. Use a trusted LAN. Keep TCP 631 private. [CUPS sharing](https://openprinting.github.io/cups/doc/sharing.html) uses DNS-SD over mDNS for discovery. Allow UDP 5353 on the local network. Administration is local only. SSH and interactive setup are disabled. Job data is discarded after printing and history is kept for one hour.
- Keep the card, `config.yaml` and `dist/m2026.img` private. The image contains a reusable network key. The YAML and output are ignored by Git. Remove the image after use. To change network settings, edit the YAML and flash again. Use `CONFIG=path/to/private.yaml ./printer image` to supply a different file.
- `./printer prepare` caches a credential-free OS with CUPS. To refresh packages, remove `.cache/system/system.img.xz` and rebuild. Reflash for driver or system updates. The pinned OS version and checksum live in `printer` and `pi/base.sh`.
- **Printer missing** — check the router's DHCP leases. If the printer page opens by IP, the Wi-Fi link works and discovery is the likely issue. If there is no lease, check 2.4 GHz, country, password and client isolation. WPA3-only and enterprise Wi-Fi are outside this configuration.
- **Job stalls** — check the USB OTG port, paper, cable and printer lights. A [steady blue power light](https://support.hp.com/bg-en/document/c05622346) indicates power save. On the Mac, `./printer align` opens a local cable tester using Apple's Swift tools. It distinguishes plug detection, a hub and the Samsung. Green means five uninterrupted seconds of printer detection. It sends no USB requests.
- **Test page** — `./printer proof` creates `dist/proof.pdf` and its encoded stream without printing. Send the PDF to the network queue. The page has a 100 mm ruler, 10 mm inset border and grayscale steps.

## Development

```sh
./printer test       # Rust, Python, driver, DNS-SD, IPP and LAN access tests
./printer boot-test  # build a throwaway card and boot it under ARM64 QEMU
```

The first suite uses a real CUPS scheduler with a capture backend in a disposable container. The second uses test credentials, a 512 MiB memory limit and the Pi OS kernel. QEMU emulates a Pi 3B with serial and watchdog adaptations. It cannot test the Zero's radio, printer USB link or physical microSD. See [protocol notes and validation](docs/protocol.md).
