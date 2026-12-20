# Updating AirPrint on the existing card

The image at `6f32dfb` masks both SSH units, and its default account has no login shell. A working print queue cannot run system updates. Moving the microSD to the Mac once lets the Pi install the new CUPS scheduler, configuration and M2026 description while keeping its Wi-Fi, machine ID, queue UUID, printer settings and expanded filesystem.

## One-time setup

1. Use the Mac with Python 3.11 or newer, Docker and this printer’s private `config.yaml`. Set `dashboard_host: desk.example.test` for Print Desk. Confirm the printer queue is empty. Disconnect power before removing the card and insert it in the Mac.
2. Check the existing card with `./printer disks`. Use the actual path to its mounted `bootfs` volume. Choose one command.

   | Goal | Command |
   | --- | --- |
   | Apply AirPrint and provision this Mac for later updates | `./printer update-card /Volumes/bootfs --enable-ssh` |
   | Apply AirPrint and leave SSH disabled | `./printer update-card /Volumes/bootfs` |

3. Wait for verification and ejection. Reinsert the card before powering the Pi. Keep power connected while it runs the update and reboots. Check discovery and print formats with `bash tests/airprint.sh lab-printer desk.example.test`. With WireGuard connected on the Mac, `bash tests/wireguard.sh lab-printer.local desk.example.test` compares the VPN and Wi-Fi queues. Both checks use no paper.

The Mac writes the update package and a copy of the original kernel command line to the first partition. It appends a [systemd one-time boot command](https://manpages.debian.org/trixie/systemd/systemd-run-generator.8.en.html) last. The installer restores the original boot options before touching CUPS. It checks the Pi's hostname, CUPS package version, queue and original settings. The original CUPS files are backed up in `/var/backups/m2026-airprint`. If scheduler validation fails, the installer restores them. A successful update removes the package and reboots into normal printing.

If staging is interrupted, check the card before booting. If `cmdline.txt` still calls `m2026-update.pyz` and `m2026-before.txt` contains the original boot options for this card, restore the original line from that file before removing the package. A failed installer requests poweroff. If the normal command line was already restored, the next power cycle starts the normal system. Inspect the error before retrying. Never reflash a card containing data you need without a backup.

## Optional SSH access

This deployment uses a dedicated Ed25519 key at `~/.ssh/id_ed25519_m2026`. The Mac creates it with private file permissions and no passphrase for unattended updates. Protect this file like an administrator credential. Only its public key enters the package. The Pi generates its own SSH host keys. The login is `printops@lab-printer.local` and is limited to the home IPv4 subnet `172.20.50.0/24`. The [OpenSSH policy](../pi/ssh_access.py) disables password and keyboard-interactive authentication, root login and forwarding. The original `pi` account and socket activation stay disabled. The VPN print relay forwards only IPP to the Pi Zero.

Use `./printer ssh` on home Wi-Fi. Verify the host key on first connection. If the hostname differs, set `PRINTER_HOST=other.local`. Investigate changed host keys before continuing.

From the same Mac, run `./printer update` with an empty queue. It uses the hostname from the local configuration, requires a known SSH host key, and signs the update with [OpenSSH](https://man.openbsd.org/ssh-keygen) under the `m2026-update` namespace. The account has one sudo command. The root-owned receiver checks the signature and size before running the release. Anyone who controls the signing key can authorize code running as root. The live installer temporarily stops accepting new jobs and declines updates with pending work. It restores printing on exit.

This release updates only the printing components listed above. Changes to Wi-Fi credentials, printer power settings, OS packages and USB or Rust binaries require a separate release or image. Keep the key and port 22 private. A clean reflash resets SSH provisioning and host keys.
