# Flash the card and connect the Pi

[All guides](README.md) · [1. Set up](setup.md) → **2. Flash and connect** → [3. Print](printing.md)

Start with a working Docker installation and [validated Wi-Fi settings](setup.md#configure-wi-fi). If the card already runs this project and you only want the AirPrint fix or SSH, see [in-place updates](updates.md).

> [!WARNING]
> Flashing replaces the partition table and filesystems on the selected disk. Back up every partition you need. The writer overwrites the first 4 GiB, so data beyond the image can remain on the card until the Pi expands its filesystem.

## Identify the card

Insert the microSD and list disks from the repository root.

```sh
./printer disks
```

Match the capacity and model to the reader. If you’re unsure, compare the list with and without the card. Select the **whole removable disk**. On Linux, unmount all its partitions and deactivate any volumes first.

| System | Example whole disk | Partition to avoid |
| --- | --- | --- |
| macOS | `/dev/disk5` | `/dev/disk5s1` |
| Linux | `/dev/sdb` | `/dev/sdb1` |

If your adapter disconnects when you move it, check [card reader alignment](troubleshooting.md#the-card-reader-disconnects) first. If macOS offers to initialize a Linux partition, dismiss the prompt.

## Write and verify

Replace `/dev/diskN` below with your card’s path. The command builds the image, so you can skip a separate `./printer image` step.

```sh
./printer flash /dev/diskN
```

1. Check the disk details again and type the exact device path to confirm.
2. Allow the write through `sudo`. On macOS, you can instead start with `./printer flash /dev/diskN --mac-dialog` for Apple’s `authopen` dialog. It requests read and write access to the matching raw disk, such as `/dev/rdisk5` for `/dev/disk5`.
3. Wait for the full read-back check. The script writes the 4 GiB image and verifies every byte in the written range. macOS ejects the card after verification. On Linux, remove it once the command finishes successfully.

The script checks the device before and after the build. With the Mac dialog it also rechecks the card after approval and holds the device open through verification. On macOS and Linux kernels with a disk sequence number, reconnecting the reader invalidates the selection even when the path stays the same. **Never boot a card after an interrupted write.** Fix the connection, identify the disk again and repeat the flash.

### Using Raspberry Pi Imager

If your reader reports fixed media, build the image only.

```sh
./printer image
```

In Raspberry Pi Imager, choose **Use custom**, select `dist/m2026.img` and check the target card. Skip Imager customization. The image already contains your Wi-Fi settings. Wait for verification before removing the card.

Whichever method you use, delete the personalized image after use or keep it private. Rebuild and reflash to change Wi-Fi credentials.

## Connect the printer

Insert the card while the Pi is **unpowered**. The Pi needs both micro-USB ports.

```text
Pi Zero 2 W
USB     ─── OTG adapter ─── USB-A to USB-B cable ─── Samsung M2026
PWR IN  ─── 5 V, 2.5 A micro-USB power supply
```

1. Leave the square USB-B plug in the printer. Plug the rectangular USB-A end into the [OTG adapter](https://www.raspberrypi.com/products/micro-usb-male-to-usb-a-female-cable/).
2. Connect the adapter to **USB**, the port next to mini-HDMI. Connect the Samsung to mains power and turn it on.
3. Connect the Pi’s own power supply to **PWR IN**. Allow a few minutes on first boot for the filesystem to expand and Wi-Fi to connect. The Pi needs no keyboard, hub, computer or downloads at the printer.

## Check the first boot

From a device on the same LAN, open the [queue](http://m2026.local:631/printers/M2026) and [live status](http://m2026.local:631/m2026.html). If you changed `PRINTER_HOSTNAME`, replace `m2026.local` with your hostname plus `.local`. You can also run these read-only checks without using paper.

```sh
./printer jobs --host m2026.local
./printer status --host m2026.local --json
```

| Result | What it means |
| --- | --- |
| Empty queue or a completed `application/vnd.cups-command` job | CUPS is responding. A status check can appear before the first print. |
| Fresh `"connected": true` | The Pi can see the printer. Look for its state and toner level. Power save is normal. |
| Fresh `"connected": false` | The Pi is online but cannot see the Samsung. The status command exits with code 1. This is expected if you’re testing without the OTG adapter. Otherwise check the port, cable and printer power. |
| Neither page opens | Try the Pi’s DHCP address in place of `m2026.local`. Follow the [network checks](troubleshooting.md#the-pi-is-missing). |

A [sleep warning](usb.md#sleep-and-the-usb-error-bit) means the printer and its USB interface disagree. Check the [troubleshooting guide](troubleshooting.md) before resending a job.

**[Next, print from your phone or computer →](printing.md)**
