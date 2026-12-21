#!/bin/bash
# Real macOS IPP client and Apple rasterizer, disposable ARM64 CUPS server.
# No USB pass-through or changes to the Mac's configured printers.
set -euo pipefail
[[ $(uname) == Darwin ]] || exit 0
umask 077
tag=$1
tmp=$(mktemp -d)
queue="Capture-$(uuidgen)"
host="m2026test$(uuidgen | tr -d - | tr A-F a-f)"
server=
cleanup() {
    if [[ -n $server ]]; then docker stop -t 2 "$server" >/dev/null || true; fi
    rm -rf "$tmp"
}
trap cleanup EXIT
# Exercise the command's actual /bin/bash shebang, including macOS Bash 3.2.
# Only the wrapper runs. No real key, config, Docker build, card or SSH session.
(
    cp printer "$tmp/"
    cd "$tmp"
    export PATH="$PWD:/usr/bin:/bin" CONFIG="$PWD/test.yaml"
    : >"$CONFIG"
    mkdir 'test card'
    cat >docker <<'MOCK'
#!/bin/bash
set -eu
[[ $1 == build ]] && exit 0
while [[ $# -gt 0 && $1 != --build ]]; do shift; done
[[ $1 == --build ]]
shift
if [[ $# == 0 ]]; then
    echo update
elif [[ $# == 1 && $1 == '{"user":"printops","cidr":"172.20.50.0/24","key":"ssh-ed25519 test"}' ]]; then
    echo provision
else
    exit 1
fi
MOCK
    cat >python3 <<'MOCK'
#!/bin/bash
set -eu
if [[ $1 == -m && $2 == scripts.environment && $3 == image ]]; then cat "$CONFIG"; exit; fi
[[ $1 == -m && $2 == scripts.update_card ]]
case "$3" in
    --public) echo '{"user":"printops","cidr":"172.20.50.0/24","key":"ssh-ed25519 test"}' ;;
    --stage) [[ $# == 4 && $4 == "test card" ]]; echo "card $(cat)" ;;
    --send) [[ $# == 3 ]]; echo "live $(cat)" ;;
    *) exit 1 ;;
esac
MOCK
    chmod +x docker python3
    [[ $(./printer update) == 'live update' ]]
    [[ $(./printer update-card 'test card') == 'card update' ]]
    [[ $(./printer update-card 'test card' --enable-ssh) == 'card provision' ]]
    echo 'macOS update commands passed with and without SSH provisioning.'
)
if xcrun --find swiftc >/dev/null 2>&1; then
    swiftc scripts/alignment/Hubs.swift tests/AlignmentTests.swift -o "$tmp/hub-tests"
    "$tmp/hub-tests"
    swiftc scripts/alignment/*.swift -o "$tmp/align"
fi
server=$(docker run --rm --platform linux/arm64 --hostname "$host" -d \
    -p 127.0.0.1::631 -e queue="$queue" "$tag" bash -ec '
    sed -i "s/<DefaultPrinter M2026>/<DefaultPrinter $queue>/" /etc/cups/printers.conf
    mv /etc/cups/ppd/M2026.ppd "/etc/cups/ppd/$queue.ppd"
    cat >/usr/lib/cups/backend/usb <<\BACKEND
#!/bin/sh
set -eu
dest="/tmp/job-$1"
if [ "$#" -eq 6 ]; then cat "$6"; else cat; fi >"$dest.part"
mv "$dest.part" "$dest.spl"
BACKEND
    chmod 700 /usr/lib/cups/backend/usb
    mkdir -p /run/dbus
    dbus-daemon --system --fork
    avahi-daemon --daemonize --no-chroot
    exec cupsd -f')
address=$(docker port "$server" 631/tcp)
[[ $address =~ ^127\.0\.0\.1:[0-9]+$ ]]
path="/printers/$queue"
uri="ipp://$address$path"
# Docker's port forwarder can accept a connection and close it without a
# response while cupsd starts. Wait for the queue inside the container.
docker exec "$server" curl -fs --retry 5 --retry-all-errors \
    "http://localhost:631$path" -o /dev/null
curl --noproxy '*' --retry 5 --retry-connrefused -fsS "http://$address$path" >"$tmp/page"
grep -Fq "$queue" "$tmp/page"
/usr/bin/ipptool -t "$uri" get-printer-attributes.test
if xcrun --find clang >/dev/null 2>&1; then
    xcrun clang -Wall -Werror tests/bonjour.c -lcups -o "$tmp/bonjour"
    docker exec "$server" ippfind -T 4 _ipp._tcp,_universal --local \
        --txt-rp "^printers/$queue$" --exec /usr/bin/env \; \
        | sed -n 's/^IPPFIND_TXT_//p' >"$tmp/txt"
    grep -q '^URF=' "$tmp/txt"
    "$tmp/bonjour" "$host" "${address##*:}" "$path" <"$tmp/txt"
fi
docker exec "$server" driverless "ipp://localhost:631$path" >"$tmp/client.ppd"
docker exec "$server" gs -q -dBATCH -dNOPAUSE -sDEVICE=pdfwrite -sOutputFile=- tests/proof.ps >"$tmp/proof.pdf"
# The temporary client PPD contains only attributes learned from IPP.
# The Samsung renderer and server PPD stay inside the container.
if ! /usr/sbin/cupsfilter -p "$tmp/client.ppd" -m image/urf \
    -o PageSize=A4 -o print-color-mode=monochrome -o Resolution=600dpi \
    "$tmp/proof.pdf" >"$tmp/proof.urf" 2>"$tmp/render.log"; then
    grep '^ERROR:' "$tmp/render.log" >&2
    exit 1
fi
grep -aq '^UNIRAST' "$tmp/proof.urf"
/usr/bin/ipptool -t -f "$tmp/proof.urf" -d filetype=image/urf "$uri" print-job.test
/usr/bin/ipptool -t -f "$tmp/proof.pdf" -d filetype=application/pdf "$uri" print-job.test
docker exec -i -w /work/tests "$server" python3 - <<'PY'
from pathlib import Path
import time
from decode import decode

for n, fmt in enumerate(["Apple Raster", "PDF"], 1):
    job = Path(f"/tmp/job-{n}.spl")
    for _ in range(300):
        if job.is_file():
            break
        time.sleep(0.1)
    _, [(header, bands)] = decode(job.read_bytes())
    assert (header[1], header[4]) == (6, 2), "Expected 600 dpi A4"
    assert len(bands) > 25
    # The test sheet includes large white areas and a black swatch.
    dots = sum(8 - octet.bit_count() for band in bands.values() for octet in band)
    assert 300_000 < dots < 4_000_000, (fmt, dots)
    print(f"macOS {fmt} verified through IPP and SPL, {dots:,} black dots.")
PY
