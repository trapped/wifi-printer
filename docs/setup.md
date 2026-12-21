# Set up a Raspberry Pi Zero 2 W

[All guides](README.md) · **1. Set up** → [2. Flash and connect](flashing.md) → [3. Print](printing.md)

You’ll build a card for one USB-connected Samsung Xpress M2026. Once the Pi boots, it runs the print queue on its own. You can turn off the computer you used to prepare the card.

## Check the parts

| Part | What to look for |
| --- | --- |
| [Pi Zero 2 W](https://www.raspberrypi.com/products/raspberry-pi-zero-2-w/) | The board with built-in 2.4 GHz Wi-Fi. |
| **Separate Pi power supply** | A 5 V, 2.5 A micro-USB supply for **PWR IN**, such as the [official Raspberry Pi supply](https://www.raspberrypi.com/products/micro-usb-power-supply/). The printer needs its own mains cable and outlet too. |
| [USB OTG host adapter](https://www.raspberrypi.com/products/micro-usb-male-to-usb-a-female-cable/) | Micro-USB **male** to USB-A **female**. This plugs into the Pi’s **USB** data port. |
| Printer cable | The usual USB-A to square USB-B cable. The USB-A plug goes into the OTG adapter. |
| Storage | An 8 GB or larger microSD card and a reliable card reader. Back up any files you need on **every partition** before flashing. |

The [two micro-USB ports on the Zero](https://www.raspberrypi.com/documentation/computers/zero.html) have different jobs. The printer’s USB port cannot power the Pi. You can [check the Pi over Wi-Fi](flashing.md#check-the-first-boot) before the OTG adapter arrives.

## Prepare the build computer

Use an Apple silicon Mac or a native ARM64 Linux computer. Install Git, Bash, Python 3.11 or newer, curl and Docker with Linux containers. Start Docker. Allow about 12 GB free in Docker and 6 GB on the host.

```sh
git clone https://github.com/trapped/wifi-printer.git
cd wifi-printer
```

If you already have a checkout, open its root directory. The first build downloads Raspberry Pi OS and packages. A privileged Docker container mounts the verified base image with a loop device. A separate offline, unprivileged container personalizes it with your settings.

## Configure Wi-Fi

Copy the [example](../.env.example) once. If `.env` already exists, edit it in place.

```sh
cp -n .env.example .env
chmod 600 .env
```

Open `.env` in a text editor. Set these values before building.

| Setting | Value |
| --- | --- |
| `WIFI_COUNTRY` | Your two-letter uppercase country code. |
| `WIFI_SSID` | Exact network name. Enable **2.4 GHz** and allow devices on the network to reach one another. |
| `WIFI_PASSWORD` | WPA2 Personal passphrase, 8–63 printable ASCII characters. Alternatively remove this line and set `WIFI_PSK` to the 64 hexadecimal digits of the WPA2 key for this SSID. |
| `WIFI_HIDDEN` | Leave `false` unless your access point hides the SSID. |
| `PRINTER_HOSTNAME` | Defaults to `m2026`, which gives the Pi the name `m2026.local`. Use a lowercase hostname without dots. |

WPA3-only and enterprise Wi-Fi are outside this configuration. A phone or laptop can use a different band if it can reach the Pi on the same LAN.

**Keep the credentials private.** Both the password and the PSK grant network access. The card and `dist/m2026.img` contain a reusable network key. Keep `.env`, private YAML, SSH keys, `.cache/` and `dist/` out of version control.

## Validate the configuration

```sh
./printer check
```

This builds the tools and validates your settings without writing to a card. It cannot verify that the access point will accept your credentials.

**[Next, flash the card and connect the Pi →](flashing.md)**

## Optional settings

You can skip this section for a standard home installation.

- **Dashboard.** If you run [Print Desk](print-desk.md) over HTTPS, set `DASHBOARD_HOST` to its lowercase DNS name, without a scheme, port or path. The Pi advertises it for **Show Printer Web Page** and accepts it as an IPP alias for a [VPN relay](vpn.md). Leave it unset to use the local CUPS page.
- **Power and toner.** Leave `PRINTER_SETTINGS` unset to preserve the printer’s settings. A normal job wakes the printer from sleep. Someone needs to press Power after a full shutdown. To save particular settings, use a single JSON object, for example `PRINTER_SETTINGS='{"toner_alert":true,"toner_alert_percent":10}'`. The Pi compares and verifies requested changes when the printer is idle. Removing a setting later leaves the saved value in place. See [settings and ranges](../config.example.yaml).
- **Panel events.** Set `PANEL_EVENTS=true` to let the Pi [observe the Print Screen button](diagnostics.md#panel-events).
- **SSH.** Fresh images disable SSH. Enabling it requires a [separate card update](updates.md#optional-ssh-access) after first boot.

### File format and overrides

Use one `KEY=value` per line. Quotes preserve leading and trailing spaces. Single quotes are literal, double quotes use JSON escapes and comments occupy a whole line. The reader never executes shell expressions. Process environment values take precedence. Docker excludes local configuration from the build context and receives the image settings over standard input.

Existing [YAML configurations](../config.example.yaml) work too. An explicit `CONFIG=path/to/private.yaml` selects that file for the image. Otherwise the builder uses `.env` or image environment variables, falling back to `config.yaml` when neither is present. Client and SSH options still use `.env` or process variables independently of YAML.

```sh
CONFIG=path/to/private.yaml ./printer check
CONFIG=path/to/private.yaml ./printer image
```

If you choose YAML explicitly, use the same `CONFIG=…` prefix on the flash command.
