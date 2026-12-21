<h1 align="center">
  <img src="docs/img/wifi-printer.svg" alt="wifi-printer" width="298">
</h1>

<h3 align="center">Wi-Fi and AirPrint for the USB-only Samsung Xpress M2026.</h3>

<p align="center">
  <a href="docs/setup.md"><b>Get&nbsp;started</b></a> ·
  <a href="docs/flashing.md"><b>Flash&nbsp;the&nbsp;card</b></a> ·
  <a href="docs/printing.md"><b>Printing</b></a> ·
  <a href="docs/vpn.md"><b>VPN&nbsp;access</b></a> ·
  <a href="docs/print-desk.md"><b>Print&nbsp;Desk</b></a> ·
  <a href="docs/README.md"><b>All&nbsp;docs</b></a>
</p>

<p align="center">
  <img src="docs/img/print-path.svg" width="96%" alt="A phone or laptop sends a document over Wi-Fi to a Raspberry Pi Zero 2 W. The Pi runs the Rust driver and sends the page over USB to the Samsung M2026.">
</p>

**wifi-printer** turns a Raspberry Pi Zero 2 W into a Wi-Fi print server. It includes a [Rust reimplementation](driver/src/) of the Samsung M2026 driver and a [script](printer) to build and flash a custom Raspberry Pi OS image. The Pi handles the USB connection, so your phones and laptops can print without Samsung software.

## Why I built it

I got this M2026 for free. Given how rarely I print, that was about what I wanted to spend. The catch was that it only had USB. I wanted to print from any laptop or phone in the house, even with my Mac asleep.

Now I can open a PDF on my iPhone, tap **Print** and pick **Samsung Xpress M2026**. The cable stays plugged into the Pi, and a perfectly good laser printer gets a second life.

## How it works

The Pi advertises one queue over AirPrint and IPP. CUPS turns the document into grayscale pixels. The Rust driver compresses up to 128 rows at a time into [Samsung’s SPL3 format](docs/protocol.md), then CUPS sends the job over USB. The Pi can also [read toner levels, page counts and faults](docs/diagnostics.md).

Everything you need to print at home runs on the Pi. An optional [Print Desk dashboard](docs/print-desk.md) on a home server keeps a searchable job history. A [VPN relay](docs/vpn.md) lets you reach the same queue when you’re away.

**[Set up your Pi →](docs/setup.md)** · [Update an existing Pi](docs/updates.md) · [Troubleshooting](docs/troubleshooting.md)

## License

[MIT](LICENSE) for the project’s own code. Inter is distributed under the [SIL Open Font License](desk/static/Inter-OFL.txt). Raspberry Pi OS, CUPS and other third-party software retain their own licenses.
