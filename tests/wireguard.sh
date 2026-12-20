#!/bin/bash
# Live check for the private relay. Optional arguments compare other routes
# to the profile's destination, e.g. lab-printer.local and desk.example.test.
# Get-Printer-Attributes and Validate-Job never create a job.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."

profile=desk/static/airprint.mobileconfig
curl -qfsS --max-time 10 --noproxy '*' https://desk.example.test/airprint.mobileconfig |
    cmp - "$profile"
target=$(python3 - "$profile" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as f:
    payload, = plistlib.load(f)["PayloadContent"]
printer, = payload["AirPrint"]
if payload["PayloadType"] != "com.apple.airprint" or printer["ResourcePath"] != "printers/M2026":
    raise SystemExit("Unexpected AirPrint destination")
print(printer["IPAddress"])
PY
)

uuid=
for host in "$target" "$@"; do
    [[ $host =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]] || exit 2
    uri="ipp://$host:631/printers/M2026"
    echo "Checking $uri"
    attrs=$(ipptool -T 10 -tv "$uri" get-printer-attributes.test) || {
        printf '%s\n' "$attrs" | tail -10 >&2
        exit 1
    }
    id=$(sed -n 's/^ *printer-uuid (uri) = urn:uuid://p' <<<"$attrs")
    if [[ -z $id || ( -n $uuid && $uuid != "$id" ) ]]; then
        echo "Missing or mismatched printer UUID on $host" >&2
        exit 1
    fi
    uuid=$id
    grep -Fq 'printer-is-accepting-jobs (boolean) = true' <<<"$attrs"
    code=$(curl -qsS --max-time 10 --noproxy '*' -o /dev/null -w '%{http_code}' "http://$host:631/admin/")
    [[ $code == 403 ]] || { echo "Expected HTTP 403 for administration on $host, got $code" >&2; exit 1; }
    for version in 1.1 2.0; do
        for fmt in image/urf application/pdf image/pwg-raster; do
            ipptool -T 10 -t -V "$version" -d filetype="$fmt" "$uri" validate-job.test >/dev/null ||
                { echo "Could not validate IPP $version $fmt on $host" >&2; exit 1; }
        done
    done
done
echo 'Verified the VPN profile, queue identity, formats and admin restrictions without submitting a job.'
