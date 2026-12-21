#!/bin/bash
set -euo pipefail
if [[ ! -f /.dockerenv || "$PWD" != /work ]]; then
    echo 'Use ./printer test to run this inside the disposable test container.' >&2
    exit 1
fi
export LC_ALL=C
cargo fmt --check
cargo test --locked --offline
for s in printer pi/backend pi/*.sh scripts/align scripts/duplex tests/*.sh; do bash -n "$s"; done
python3 -m unittest discover -s tests -v
mkdir -p /output /run/dbus
bash tests/proof.sh 2>/tmp/render.log || { cat /tmp/render.log; exit 1; }
# Exercise a real scheduler and all filters. Only the USB endpoint is replaced.
cat >/usr/lib/cups/backend/usb <<'BACKEND'
#!/bin/sh
set -eu
[ "$#" -gt 0 ] || exit 0
test "$DEVICE_URI" = 'usb://Samsung/M2020%20Series'
if [ "$#" -eq 6 ]; then cat "$6"; else cat; fi >/tmp/job-"$1".part
mv /tmp/job-"$1".part /tmp/job-"$1".spl
BACKEND
chmod 700 /usr/lib/cups/backend/usb
dashboard=desk.example.test
python3 pi/cups.py "$dashboard" </usr/share/cups/cupsd.conf.default >/etc/cups/cupsd.conf
dbus-daemon --system --fork
avahi-daemon --daemonize --no-chroot
cupsd
trap 'tail -40 /var/log/cups/error_log' ERR
lpstat -t
uri=ipp://localhost:631/printers/M2026
ipptool -tv "$uri" get-printer-attributes.test >/tmp/attrs
for attr in 'iso_a4_210x297mm' 'iso_a6_105x148mm' 'iso_c6_114x162mm' 'custom_min_3x5in' 'custom_max_8.5x14in' \
            '600dpi,1200dpi' 'one-sided' 'image/urf' 'image/pwg-raster' 'draft,normal,high'; do
    grep -Fq "$attr" /tmp/attrs
done
bash tests/airprint.sh "$(hostname)" "$dashboard"
for fmt in urf pwg-raster; do
    cupsfilter -p /etc/cups/ppd/M2026.ppd -m "image/$fmt" /output/proof.pdf >"/output/proof.$fmt" 2>/tmp/render.log
done
python3 tests/ipp.py
PYTHONPATH=/work python3 tests/status_ipp.py
