#!/bin/bash
# Test access control over a bridge, without publishing any ports to the host.
set -euo pipefail
tag=$1
server=$(docker run --rm --platform linux/arm64 -d --hostname lab-printer "$tag" bash -ec '
    mkdir -p /run/dbus /run/m2026/public
    echo "{\"connected\":false}" >/run/m2026/public/status.json
    dbus-daemon --system --fork
    avahi-daemon --daemonize --no-chroot
    exec cupsd -f')
trap 'docker stop -t 2 "$server" >/dev/null' EXIT
addr=$(docker inspect -f '{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$server")
docker run --platform linux/arm64 --rm -e addr="$addr" "$tag" bash -ec '
    url=http://$addr:631
    curl -fsS --retry 5 --retry-connrefused -o /dev/null "$url/printers/M2026"
    curl -fsS "$url/m2026.html" | grep -q "Black toner"
    curl -fsS "$url/m2026/status.json" | grep -q "connected"
    ipptool -t "ipp://$addr:631/printers/M2026" get-printer-attributes.test
    for location in admin admin/conf/cupsd.conf; do
        result=$(curl -sS -o /dev/null -w "%{http_code}" "$url/$location")
        [[ $result == 403 ]] || { echo "Unexpected status $result at $location"; exit 1; }
    done
    lp -h "$addr:631" -H hold -d M2026 tests/proof.ps
    lpstat -h "$addr:631" -o | grep M2026-1
    cancel -h "$addr:631" M2026-1
    test -z "$(lpstat -h "$addr:631" -o)"
    echo "Remote printing, hold, cancel and admin restrictions passed."
'
# A real USB backend with no printer must keep the monitor lock while it
# waits. Cancellation must release it and leave the queue usable.
docker exec -i -w /usr/lib/m2026 "$server" python3 - <<'PY'
import subprocess
import time
from driver.backend import exclusive
from driver.monitor import Monitor
from driver.usbio import Busy, Missing

def locked():
    try:
        with exclusive():
            return False
    except Busy:
        return True

def wait_for_lock(expected):
    for _ in range(150):
        if locked() == expected:
            return
        time.sleep(0.1)
    raise AssertionError(f"Expected USB lock held = {expected}")

assert not locked()
subprocess.run(["lp", "-d", "M2026", "/work/tests/proof.ps"], check=True)
try:
    wait_for_lock(True)
    try:
        Monitor({}, False).sample()
    except Missing:
        pass
    else:
        raise AssertionError("Printer incorrectly present")
finally:
    subprocess.run(["cancel", "-a", "M2026"], check=True)
wait_for_lock(False)
print("Stock USB backend, lock, offline detection and cancellation passed.")
PY
