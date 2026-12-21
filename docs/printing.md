# Print on your home Wi-Fi

[All guides](README.md) · [1. Set up](setup.md) → [2. Flash and connect](flashing.md) → **3. Print**

Join the same trusted LAN as the Pi. Pick **Samsung Xpress M2026** in your device’s print dialog. The Pi handles the Samsung driver, so you don’t need a vendor package, a VPN or a home server.

## Add a phone or computer

| Device | How to connect |
| --- | --- |
| iPhone or iPad | In an app that supports printing, choose **Print → Printer → Samsung Xpress M2026**. Printer Info can show the estimated black toner level. |
| Mac | Open **System Settings → Printers & Scanners → Add Printer**. Select **Samsung Xpress M2026 @ m2026** with kind **Bonjour**. Leave **Use** on AirPrint or the automatically selected model. |
| Android | Enable the system’s default print service and choose the discovered printer. |
| Windows or Linux | Use IPP discovery or add `ipp://m2026.local:631/printers/M2026` directly. |

On the tested Mac the driverless choice shows the model name. If you see **Bonjour Shared** or **Generic PostScript Printer**, close the dialog and [check discovery](troubleshooting.md#the-mac-offers-generic-postscript). An old USB queue on the Mac only works when the printer is plugged into that Mac.

Examples use the default hostname `m2026`. Substitute your Pi’s hostname or DHCP address if needed. The queue path is always `/printers/M2026`. [Printing away from home](vpn.md) uses the same path.

## Print a PDF and check its job

Run these commands from the repository root. The first sends a real job and returns a JSON receipt. Replace `12` with the returned `job_id`. The queue accepts requests up to 128 MiB, including the IPP headers.

```sh
./printer print document.pdf --quality normal
./printer job 12
./printer jobs
```

You can also open the [queue](http://m2026.local:631/printers/M2026) or [live status page](http://m2026.local:631/m2026.html). CUPS can accept work while the printer is disconnected. A completed queue entry alone cannot confirm physical delivery. If a submission times out, check the queue before resending it.

`print`, `job`, `jobs` and `duplex` use `PRINTER_HOST` or the configured `PRINTER_HOSTNAME` with `.local` appended. For the IPP commands, `--host` overrides that default. The separate [diagnostic commands](diagnostics.md) default to direct USB.

## CUPS options

The CUPS client tools take a host directly. List the available options first. Each `lp` example below prints a separate job.

```sh
lpstat -h m2026.local -t
lpoptions -h m2026.local -p M2026 -l
```

```sh
lp -h m2026.local -d M2026 document.pdf
lp -h m2026.local -d M2026 -o print-quality=5 -o media=A4 document.pdf
lp -h m2026.local -d M2026 -o TonerSave=True -o number-up=2 document.pdf
lp -h m2026.local -d M2026 -o Halftone=Photo photo.jpg
lp -h m2026.local -d M2026 -o PageSize=A6 -o fit-to-page card.pdf
lp -h m2026.local -d M2026 -o PageSize=Custom.300x500 -o fit-to-page label.pdf
```

| Function | Supported choices |
| --- | --- |
| Quality | `draft` with toner saving, `normal` at 600 dpi, `high` with a 1200 dpi raster |
| Paper | A4, A5, A6, Letter, Legal, Executive, JIS B5, ISO B5, Folio, Oficio, 4×6 and C5, C6, DL, #10 and Monarch envelopes |
| Custom sizes | Width 216–612 points and height 360–1008 points. One inch is 72 points. Prefer a named size when available. |
| Feed and stock | Auto or manual feed. Plain, thick, thin, bond, colored, card, labels, envelopes, preprinted, cotton, recycled or archive stock |
| Grayscale | `Halftone=Screen`, `Photo` or `Threshold`. `EdgeEnhance=Off`, `Normal` or `Maximum` |
| Tone | `Density` accepts −50, −25, 0, 25 or 50. `Brightness` and `Contrast` also accept 10-point steps from −50 to 50. Positive brightness makes the page lighter. |
| Savings | `TonerSave=True`, `SkipBlankPages=True`, page ranges, copies and N-up |
| Experimental engine controls | `JamRecovery` and `EconoMode` accept `On` or `Off`. `TonerDensity` accepts `1` through `5`. Leave at `Printer` to omit the command. Firmware effects remain unverified. |

Client support for driver-specific options varies. The 1200 dpi figure describes the raster sent to the printer. See [what was tested](protocol.md#verification-and-limits). Manual feed can require a panel button press. Follow [Samsung’s tray instructions](https://printersetup.ext.hp.com/ts/manual/Samsung%20M2020%20Series/English/manual/media_and_tray.htm). The M2026 prints in monochrome and has no scanner or automatic duplexer.

## Two-sided A4 PDFs

Use macOS or Linux with CUPS client tools. Start with two pages on plain A4 paper to check the reload orientation. Keep other jobs out of the queue between passes.

```sh
./printer duplex document.pdf
```

1. The script prints the even pages in reverse order. Wait for the last sheet to exit.
2. Keep the stack in order. Reload it printed side down on top of blank paper. Feed the top edge of the text first for book binding or the bottom edge first for calendar binding. An odd final page uses the next blank sheet.
3. Press Return at the prompt to print the odd pages, or Ctrl-C to stop.

To choose another host, run `PRINTER_HOST=other.local ./printer duplex document.pdf`. The [script](../scripts/duplex) checks queue activity before each pass. The physical reload orientation still needs a test on your printer.
