#!/bin/bash
# This phase needs neither network access nor a privileged container.
set -euo pipefail
umask 077
cd "$(mktemp -d)"
python3 /work/pi/config.py --write
xz -dc /system.img.xz | { dd bs=1M count=520 iflag=fullblock status=none >boot; cat >root; }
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
read_file /usr/share/cups/cupsd.conf.default | python3 /work/pi/cups.py >cupsd.conf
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
e2fsck -fn root
cat boot root > /output/m2026.img.part
mv /output/m2026.img.part /output/m2026.img
