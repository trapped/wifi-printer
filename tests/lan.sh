#!/bin/bash
# Test access control over a bridge, without publishing any ports to the host.
set -euo pipefail
tag=$1
server=$(docker run --rm --platform linux/arm64 -d --hostname lab-printer "$tag" bash -ec '
    mkdir -p /run/dbus
    dbus-daemon --system --fork
    avahi-daemon --daemonize --no-chroot
    exec cupsd -f')
trap 'docker stop -t 2 "$server" >/dev/null' EXIT
addr=$(docker inspect -f '{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$server")
docker run --platform linux/arm64 --rm -e addr="$addr" "$tag" bash -ec '
    url=http://$addr:631
    curl -fsS --retry 5 --retry-connrefused -o /dev/null "$url/printers/M2026"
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
