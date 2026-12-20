#!/bin/bash
# This container is offline. Only the disposable test image receives this profile.
set -euo pipefail
mkdir /output
printf 'hostname: lab-printer\ndashboard_host: desk.example.test\nwifi: {country: GB, ssid: TestPi, password: test-only-123}\nprinter: {sleep_minutes: 4}\n' | bash pi/image.sh
# QEMU requires a power-of-two SD capacity. Grow this disposable file
# sparsely so first boot has to expand the real root partition and ext4.
truncate -s 32G /output/m2026.img
cd "$(mktemp -d)"
fat=/output/m2026.img@@8388608
dt=bcm2710-rpi-3-b.dtb
for f in kernel8.img "$dt" initramfs8 cmdline.txt; do
    mcopy -i "$fat" "::$f" "$f"
done
# QEMU lacks a Zero 2 board. Simulate its ARM cores, RAM limit and SD boot.
# Adapt the 3B serial routing and watchdog in a temporary DTB only.
fdtput -t s "$dt" /soc/serial@7e201000/bluetooth status disabled
fdtput -t s "$dt" /aliases serial0 /soc/serial@7e201000
fdtput -t s "$dt" /aliases serial1 /soc/serial@7e215040
fdtput -t s "$dt" /soc/watchdog@7e100000 status disabled
gzip -dc kernel8.img >kernel
# SD discard is emulated one block at a time and causes unrelated service timeouts.
cmdline="console=ttyAMA0,115200 $(sed 's/^.* root=/root=/' cmdline.txt) mem=512M rw"
cmdline+=" systemd.debug_shell=ttyAMA0 systemd.mask=serial-getty@ttyAMA0.service"
cmdline+=" systemd.mask=rpi-eeprom-update.service systemd.mask=fstrim.timer systemd.mask=fstrim.service"
python3 /work/tests/boot.py qemu-system-aarch64 -M raspi3b -display none -serial stdio \
    -monitor none -dtb "$dt" -kernel kernel -initrd initramfs8 \
    -drive if=sd,format=raw,file=/output/m2026.img,snapshot=on -append "$cmdline"
