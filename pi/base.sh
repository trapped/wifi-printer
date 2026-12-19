#!/bin/bash
# Runs only in the privileged ARM64 builder. No host devices are selected.
set -euo pipefail
export LC_ALL=C
test "$(dpkg --print-architecture)" = arm64
cd /tmp
echo "f825dceb1d0e3429b920a51cd21fb41a20d806e1f4c13290830c320729cc9ccf  /input/base.img.xz" | sha256sum -c -
xz -dc /input/base.img.xz > os.img
# Pinned Pi OS Lite image. Preserve the PARTUUID, start LBAs and first-boot resize.
test "$(sfdisk --disk-id os.img)" = 0x2956d574
test "$(stat -c %s os.img)" = 3120562176
truncate -s 4G os.img
echo ',+' | sfdisk --no-reread -N 2 os.img
root_offset=$((1064960*512))
loop=$(losetup -f --show --offset "$root_offset" os.img)
unmount_image() {
    for target in /mnt/dev/pts /mnt/dev /mnt/proc /mnt/boot/firmware /mnt; do
        if mountpoint -q "$target"; then umount "$target"; fi
    done
}
trap 'unmount_image; losetup -d "$loop"' EXIT
e2fsck -pf "$loop" || test $? = 1
resize2fs "$loop"
mount "$loop" /mnt
mount -o loop,offset=$((16384*512)),sizelimit=536870912 os.img /mnt/boot/firmware
test -e /mnt/boot/firmware/bcm2710-rpi-zero-2-w.dtb
mount -t proc proc /mnt/proc
mount --bind /dev /mnt/dev
mount --bind /dev/pts /mnt/dev/pts
cp -a /mnt/etc/resolv.conf resolv.orig
cp /etc/resolv.conf /mnt/etc/resolv.conf
test ! -e /mnt/usr/sbin/policy-rc.d
printf '#!/bin/sh\nexit 101\n' >/mnt/usr/sbin/policy-rc.d
chmod +x /mnt/usr/sbin/policy-rc.d
chroot /mnt /bin/bash -e <<'INSTALL'
export DEBIAN_FRONTEND=noninteractive
apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update
apt-get -y --no-install-recommends install cups cups-filters avahi-daemon libnss-mdns fonts-dejavu-core
apt-get clean
find /var/lib/apt/lists -mindepth 1 -delete
# Supply NetworkManager directly, before the first boot. Leave pi locked.
touch /etc/cloud/cloud-init.disabled
systemctl disable userconfig.service
systemctl enable NetworkManager avahi-daemon cups
sed -i 's/^WirelessEnabled=.*/WirelessEnabled=true/' /var/lib/NetworkManager/NetworkManager.state
test -x /usr/lib/cups/backend/usb
test -x /usr/lib/cups/filter/gstoraster
test -x /usr/lib/cups/filter/rastertopdf
test -x /usr/lib/cups/filter/pdftopdf
dpkg --audit
INSTALL
rm /mnt/usr/sbin/policy-rc.d
cp -a resolv.orig /mnt/etc/resolv.conf
unmount_image
e2fsck -fn "$loop"
losetup -d "$loop"
trap - EXIT
xz -T3 -2c os.img > /output/system.img.xz.part
mv /output/system.img.xz.part /output/system.img.xz
