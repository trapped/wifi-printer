#!/bin/bash
# This phase needs neither network access nor a privileged container.
set -euo pipefail
umask 077
cd "$(mktemp -d)"
PYTHONPATH=/work python3 -m pi.config --write
# Keep zero-filled blocks sparse in the build workspace. The boot test
# stores both the partitions and assembled image on Docker's own disk.
xz -dc /system.img.xz | {
    dd of=boot bs=1M count=520 iflag=fullblock conv=sparse status=none
    dd of=root bs=1M iflag=fullblock conv=sparse status=none
}
test "$(stat -c %s boot)" = 545259520
test "$(stat -c %s root)" = 3749707776
export MTOOLS_SKIP_CHECK=1
fat="boot@@8388608"
mcopy -i "$fat" ::cmdline.txt cmdline
grep -q 'root=PARTUUID=2956d574-02 ' cmdline
sed -i "s/$/ cfg80211.ieee80211_regdom=$(cat country)/" cmdline
mcopy -o -i "$fat" cmdline ::cmdline.txt
mtype -i "$fat" ::cmdline.txt | grep "regdom=$(cat country)" >/dev/null
read_file() {
    debugfs -R "cat $1" root 2>/dev/null
}
put() {
    local src=$1 dest=$2 mode=$3
    if debugfs -R "stat $dest" root 2>/dev/null | grep '^Inode:' >/dev/null; then
        debugfs -w -R "rm $dest" root
    fi
    debugfs -w -R "write $src $dest" root
    debugfs -w -R "set_inode_field $dest mode 0100$mode" root
    read_file "$dest" | cmp - "$src"
    debugfs -R "stat $dest" root 2>/dev/null | grep "Mode: *0$mode" >/dev/null
}
read_file /etc/hosts | sed "s/raspberrypi/$(cat hostname)/g" >hosts
grep -qw "$(cat hostname)" hosts
# The scheduler uses private libcups APIs. A cached Pi OS base may
# predate the source used by a fresh build of the Docker tools.
version=$(read_file /var/lib/dpkg/status | awk '
    /^Package: / { cups = ($2 == "cups-daemon") }
    cups && /^Version: / { print $2 }')
if [[ ${version%%+b[0-9]*} != "$(cat /usr/lib/m2026/cups-version)" ]]; then
    echo "CUPS version mismatch ($version). Rebuild the Pi OS base and tools together." >&2
    exit 1
fi
put /usr/sbin/cupsd /usr/sbin/cupsd 755
web=()
if [[ -s dashboard ]]; then web=("$(cat dashboard)"); fi
read_file /usr/share/cups/cupsd.conf.default | python3 /work/pi/cups.py "${web[@]}" >cupsd.conf
# Per-card identity prevents systemd's first-boot preset pass from enabling
# interactive user setup or SSH. Never reuse personalized images across Pis.
tr -d '-' </proc/sys/kernel/random/uuid >machine-id
put machine-id /etc/machine-id 444
for unit in userconfig.service ssh.service ssh.socket systemd-firstboot.service; do
    debugfs -w -R "symlink /etc/systemd/system/$unit /dev/null" root
    debugfs -R "stat /etc/systemd/system/$unit" root 2>/dev/null | grep '"/dev/null"' >/dev/null
done
# Raspberry Pi OS enables cups.path and printer.target. Force the network
# listener up even when the USB printer is absent or asleep at boot.
link=/etc/systemd/system/multi-user.target.wants/cups.service
debugfs -w -R "symlink $link /usr/lib/systemd/system/cups.service" root
debugfs -R "stat $link" root 2>/dev/null | grep '"/usr/lib/systemd/system/cups.service"' >/dev/null
put hostname /etc/hostname 644
put hosts /etc/hosts 644
put wifi /etc/NetworkManager/system-connections/printer.nmconnection 600
put cupsd.conf /etc/cups/cupsd.conf 640
put /work/pi/printers.conf /etc/cups/printers.conf 600
put /etc/cups/ppd/M2026.ppd /etc/cups/ppd/M2026.ppd 644
put /usr/lib/cups/filter/rastertom2026 /usr/lib/cups/filter/rastertom2026 755
put /usr/lib/cups/backend/m2026 /usr/lib/cups/backend/m2026 744
put device.json /etc/m2026.json 644
put /work/pi/m2026.conf /etc/modprobe.d/m2026.conf 644
put /work/pi/m2026.types /etc/cups/m2026.types 644
put /work/pi/70-m2026.rules /etc/udev/rules.d/70-m2026.rules 644
for dir in /usr/lib/m2026 /usr/lib/m2026/driver; do
    debugfs -w -R "mkdir $dir" root
    debugfs -w -R "set_inode_field $dir mode 040755" root
done
for src in /usr/lib/m2026/driver/*.py; do put "$src" "$src" 644; done
put /work/LICENSE /usr/lib/m2026/LICENSE 644
put /work/pi/m2026.service /etc/systemd/system/m2026.service 644
put /work/pi/status.html /usr/share/cups/doc-root/m2026.html 644
link=/etc/systemd/system/multi-user.target.wants/m2026.service
debugfs -w -R "symlink $link /etc/systemd/system/m2026.service" root
debugfs -R "stat $link" root 2>/dev/null | grep '"/etc/systemd/system/m2026.service"' >/dev/null
link=/usr/share/cups/doc-root/m2026
debugfs -w -R "symlink $link /run/m2026/public" root
debugfs -R "stat $link" root 2>/dev/null | grep '"/run/m2026/public"' >/dev/null
e2fsck -fn root
# This is a regular file. The physical flash step still writes every byte,
# including the zeroes represented by holes in this file.
cat boot root | dd of=/output/m2026.img.part bs=1M iflag=fullblock conv=sparse status=none
test "$(stat -c %s /output/m2026.img.part)" = 4294967296
cat boot root | cmp - /output/m2026.img.part
mv /output/m2026.img.part /output/m2026.img
