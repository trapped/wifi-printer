#!/bin/bash
# Test access control over a bridge, without publishing any ports to the host.
set -euo pipefail
tag=$1
server=$(docker run --rm --platform linux/arm64 -d --hostname lab-printer "$tag" bash -ec '
    python3 pi/cups.py desk.example.test </usr/share/cups/cupsd.conf.default >/etc/cups/cupsd.conf
    mkdir -p /run/dbus /run/m2026/public
    echo "{\"connected\":false}" >/run/m2026/public/status.json
    dbus-daemon --system --fork
    avahi-daemon --daemonize --no-chroot
    exec cupsd -f')
trap 'docker stop -t 2 "$server" >/dev/null' EXIT
addr=$(docker inspect -f '{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$server")
docker run --platform linux/arm64 --rm -e addr="$addr" --add-host "desk.example.test:$addr" "$tag" bash -ec '
    url=http://$addr:631
    curl -fsS --retry 5 --retry-connrefused -o /dev/null "$url/printers/M2026"
    curl -fsS "$url/m2026.html" | grep -q "Black toner"
    curl -fsS "$url/m2026/status.json" | grep -q "connected"
    relay=ipp://desk.example.test:631/printers/M2026
    ipptool -tv "$relay" get-printer-attributes.test >/tmp/relay
    grep -Fq "printer-more-info (uri) = https://desk.example.test/" /tmp/relay
    ipptool -t -V 1.1 -d filetype=image/urf "$relay" validate-job.test
    curl -fsS -H "Host: desk.example.test.:631" "$url/printers/M2026" -o /dev/null
    test "$(curl -sS -H "Host: unrelated.example:631" -o /dev/null -w "%{http_code}" "$url/printers/M2026")" = 400
    ipptool -t "ipp://$addr:631/printers/M2026" get-printer-attributes.test
    for location in admin admin/conf/cupsd.conf; do
        result=$(curl -sS -o /dev/null -w "%{http_code}" "$url/$location")
        [[ $result == 403 ]] || { echo "Unexpected status $result at $location"; exit 1; }
        test "$(curl -sS -o /dev/null -w "%{http_code}" "http://desk.example.test:631/$location")" = 403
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
assert Monitor({}, False).poll() == 5
PY

# Exercise the two first-boot commands against a real queue with no USB
# hardware. An offline exit code with a fresh reading proves the Pi answered.
docker run --rm -i --platform linux/arm64 -e addr="$addr" "$tag" python3 - <<'PY'
import json
import os
import subprocess
import time

host = os.environ["addr"]
status = subprocess.run(
    ["./printer", "status", "--host", host, "--json"], stdout=subprocess.PIPE
)
assert status.returncode == 1
reading = json.loads(status.stdout)
assert reading["connected"] is False and reading["state"] == "offline"
assert reading["device_settings"] == "unchanged"
for _ in range(30):
    rows = json.loads(subprocess.check_output(["./printer", "jobs", "--host", host]))
    if any(row.get("format") == "application/vnd.cups-command"
           and row["state"] == "completed" for row in rows):
        break
    time.sleep(0.2)
else:
    raise AssertionError("Missing status refresh in IPP history")
print("First-boot status and command history passed with the printer unplugged.")
PY
