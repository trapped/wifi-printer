#!/bin/bash
# This container is offline. Only the disposable test image receives this profile.
set -euo pipefail
[[ -f /.dockerenv && $PWD == /work ]] || exit 1
mkdir /output
if [[ ${1:-} == --update ]]; then
    # Recreate the original CUPS files in this disposable container. Keep
    # the stock Pi scheduler. No private Git history or physical image needed.
    cp -a pi /current-pi
    sed -i '/^put \/usr\/sbin\/cupsd /d' pi/image.sh
    sed -i 's/^BrowseDNSSDSubTypes _print/BrowseDNSSDSubTypes _cups,_print/' pi/cups.py
    sed -i '/^MakeModel /s/$/ - SPL3/' pi/printers.conf
    mv /etc/cups/ppd/M2026.ppd /current.ppd
    sed -e 's/^\*Product: "(Samsung Xpress M2026)"/*Product: "(M2020 Series)"/' \
        -e 's/^\*NickName: "Samsung Xpress M2026"/*NickName: "Samsung Xpress M2026 - SPL3"/' \
        /current.ppd >/etc/cups/ppd/M2026.ppd
    # Byte-for-byte checks against the pre-AirPrint queue and generated PPD.
    sha256sum -c <<'CHECK'
cfcb31a7f00b3462675b1edcf0e54782b4dd4f77a8256c0433c605dc00c3f88c  pi/printers.conf
03cf0b708f9183ac9891f6b2c27046ece40bf8e0f2646c11adce8f93801a88e8  /etc/cups/ppd/M2026.ppd
CHECK
    printf 'hostname: lab-printer\nwifi: {country: GB, ssid: TestPi, password: test-only-123}\nprinter: {sleep_minutes: 4}\n' | bash pi/image.sh
    mv pi /legacy-pi
    mv /current-pi pi
    mv /current.ppd /etc/cups/ppd/M2026.ppd
else
    printf 'hostname: lab-printer\ndashboard_host: desk.example.test\nwifi: {country: GB, ssid: TestPi, password: test-only-123}\nprinter: {sleep_minutes: 4}\n' | bash pi/image.sh
fi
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
boot() {
    local cmdline snapshot=off
    mcopy -o -i "$fat" ::cmdline.txt cmdline.txt
    cmdline="console=ttyAMA0,115200 $(sed 's/^.* root=/root=/' cmdline.txt) mem=512M rw"
    if [[ $1 != apply ]]; then
        cmdline+=" systemd.debug_shell=ttyAMA0 systemd.mask=serial-getty@ttyAMA0.service"
    fi
    if [[ $1 == normal || $1 == after ]]; then snapshot=on; fi
    cmdline+=" systemd.mask=rpi-eeprom-update.service systemd.mask=fstrim.timer systemd.mask=fstrim.service"
    python3 /work/tests/boot.py "$1" qemu-system-aarch64 -M raspi3b -display none -serial stdio \
        -monitor none -dtb "$dt" -kernel kernel -initrd initramfs8 \
        -drive if=sd,format=raw,file=/output/m2026.img,snapshot="$snapshot" -append "$cmdline"
}
if [[ ${1:-} == --update ]]; then
    boot before
    for f in config.txt cmdline.txt bcm2710-rpi-zero-2-w.dtb test.pub; do mcopy -o -i "$fat" "::$f" "$f"; done
    (cd /work && python3 - "$OLDPWD" <<'PY'
import sys
from pathlib import Path
from scripts.update_card import build, stage
boot = Path(sys.argv[1])
access = {"user": "printops", "cidr": "172.20.50.0/24", "key": (boot / "test.pub").read_text()}
stage(boot, build("lab-printer", "initial.example.test", access=access))
(boot / "live.pyz").write_bytes(build("lab-printer", "desk.example.test"))
PY
    )
    for f in live.pyz m2026-update.pyz m2026-before.txt cmdline.txt; do mcopy -o -i "$fat" "$f" "::$f"; done
    mcopy -i "$fat" /work/tests/guest-ssh.sh ::guest-ssh.sh
    boot apply
    boot after
else
    boot normal
fi
