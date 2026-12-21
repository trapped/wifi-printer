# Update an existing Pi

[All guides](README.md) · [Flash a new card](flashing.md) · [Optional SSH access](#optional-ssh-access)

Use these steps for a card that has already booted this project’s M2026 image. Run the commands from the repository root. For a first installation, [start with the setup guide](setup.md).

| Goal | Method |
| --- | --- |
| Apply the AirPrint fix or enable SSH for the first time | [One-time setup on the Mac](#one-time-setup) |
| Update CUPS or change the dashboard link after provisioning SSH | [Signed update over SSH](#signed-updates) |
| Replace the OS or change Wi-Fi credentials, device power settings, the USB backend or the Rust filter | [Build and flash a new image](flashing.md) |

The original image before the AirPrint fix masks both SSH units, and its default account has no login shell. A working print queue cannot run system updates. Moving the microSD to the Mac once lets the Pi install the new CUPS scheduler, configuration and M2026 description while keeping its Wi-Fi, machine ID, queue UUID, printer settings and expanded filesystem.

## One-time setup

1. Use a Mac with Python 3.11 or newer and Docker. Start with the [configuration you used to build the image](setup.md#configure-wi-fi). The update builder validates the Wi-Fi fields even though it preserves the Pi’s installed network settings. Set `PRINTER_HOSTNAME` to the existing Pi hostname and `DASHBOARD_HOST` to your private HTTPS dashboard hostname if applicable. An explicit `CONFIG=path/to/config.yaml` selects YAML for the image settings. For SSH, set the three options below before provisioning. Wait for the queue to empty, disconnect power, remove the card and insert it in the Mac.

2. Check the existing card with `./printer disks`. Use the actual path to its mounted `bootfs` volume. Choose one command.

   | Goal | Command |
   | --- | --- |
   | Apply AirPrint and provision this Mac for later updates | `./printer update-card /Volumes/bootfs --enable-ssh` |
   | Apply AirPrint and leave SSH disabled | `./printer update-card /Volumes/bootfs` |

3. Wait for verification and ejection. Reinsert the card before powering the Pi. Keep power connected while it applies the update and reboots. With a dashboard configured, run `bash tests/airprint.sh`. Set `AIRPRINT_RELAY_IP` to the expected relay address and connect to WireGuard for `bash tests/wireguard.sh`. Append the Pi's local hostname and dashboard name to compare both routes with the relay. These checks use no paper.

The Mac writes the update package and a copy of the original kernel command line to the first partition. It appends a [systemd one-time boot command](https://manpages.debian.org/trixie/systemd/systemd-run-generator.8.en.html) last. The installer restores the original boot options before touching CUPS. It checks the Pi's hostname, CUPS package version, queue and original settings. The original CUPS files are backed up in `/var/backups/m2026-airprint`. If scheduler validation fails, the installer restores them. A successful update removes the package and reboots into normal printing.

If staging is interrupted, check the card before booting. If `cmdline.txt` still calls `m2026-update.pyz` and `m2026-before.txt` contains the original boot options for this card, restore the original line from that file before removing the package. A failed installer requests poweroff. If the normal command line was already restored, the next power cycle starts the normal system. Inspect the error before retrying. Never reflash a card containing data you need without a backup.

## Optional SSH access

Add the following to the Mac's private `.env`. Choose a new Linux username, your administration network and a dedicated key file. The values below are examples.

```dotenv
PRINTER_SSH_USER=printops
PRINTER_SSH_CIDR=172.20.50.0/24
PRINTER_SSH_KEY=~/.ssh/id_ed25519_m2026
```

The source must be a canonical private IPv4 subnet or a single address ending in `/32`. A smaller range limits who can even try the key. If you previously provisioned SSH, use the existing username and private key path. Editing these fields locally does not change installed SSH policy. Only the physical `--enable-ssh` step provisions an account, and the installer refuses to overwrite an existing account.

If the pair is absent, the Mac creates a dedicated Ed25519 key at the configured path with private permissions and no passphrase. Protect it like an administrator credential. Only the public key, source range and username enter the SSH provisioning package. The Pi generates its own SSH host keys. The [OpenSSH policy](../pi/ssh_access.py) disables passwords, keyboard-interactive authentication, root login and forwarding. The original `pi` account and socket activation stay disabled. The VPN print relay forwards only IPP to the Pi Zero.

Use `./printer ssh` on home Wi-Fi. Verify the host key on first connection. If the hostname differs, set `PRINTER_HOST=other.local`. Investigate changed host keys before continuing.

## Signed updates

From the same Mac, run `./printer update` with an empty queue. It uses the hostname from the local configuration, requires a known SSH host key, and signs the update with [OpenSSH](https://man.openbsd.org/ssh-keygen) under the `m2026-update` namespace. The account has one sudo command. The root-owned receiver checks the signature and size before running the release. Anyone who controls the signing key can authorize code running as root. The live installer temporarily stops accepting new jobs and declines updates with pending work. It restores printing on exit.

To change the optional printer page and IPP alias, edit or remove `DASHBOARD_HOST` and run `./printer update`. The updater accepts only a complete, unmodified CUPS policy generated by this project. Changes to Wi-Fi credentials, printer power settings, OS packages and USB or Rust binaries require a separate release or image. Keep the key and port 22 private. A clean reflash resets SSH provisioning and host keys.
