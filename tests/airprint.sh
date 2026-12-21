#!/bin/bash
# Read-only check for the appliance or a disposable test server. Validate-Job
# asks the server about a format without submitting a document.
set -euo pipefail
export LC_ALL=C
cd "$(dirname "$0")/.."
host=${1:-$(python3 -m scripts.environment hostname)}
dashboard=${2:-$(python3 -m scripts.environment dashboard)}
[[ $host =~ ^[a-zA-Z0-9][a-zA-Z0-9-]*$ && $dashboard =~ ^[a-zA-Z0-9.-]+$ ]] || exit 2
target="$host.local:631/printers/M2026"
page="https://$dashboard/"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

discover() {
    ippfind -T 3 "_ipp._tcp,$1" "_ipps._tcp,$1" --host "^${host}[.]local[.]?$" \
        --port 631 --txt-rp '^printers/M2026$' "${@:2}"
}

# Each protocol must resolve to the same queue and UUID. _cups makes the
# macOS Add Printer dialog choose the legacy computer-sharing path.
for subtype in _universal _print; do
    discover "$subtype" --not --txt printer-type --exec printf '%s|%s|%s|%s|%s|%s\n' \
        '{service_uri}' '{txt_UUID}' '{txt_ty}' '{txt_adminurl}' '{txt_URF}' '{txt_pdl}' \; >"$tmp/$subtype"
    cat "$tmp/$subtype"
done
if discover _cups --print; then
    echo "Unexpected Bonjour Shared advertisement for $target" >&2
    exit 1
elif [[ $? != 1 ]]; then
    echo "Could not check the _cups subtype" >&2
    exit 1
fi

for scheme in ipp ipps; do
    uri="$scheme://$target"
    ipptool -tv "$uri" get-printer-attributes.test >"$tmp/attrs"
    grep -Fq "printer-more-info (uri) = $page" "$tmp/attrs"
    grep -Fq 'printer-make-and-model (textWithoutLanguage) = Samsung Xpress M2026' "$tmp/attrs"
    grep -q 'ipp-features-supported.*ipp-everywhere' "$tmp/attrs"
    uuid=$(sed -n 's/^ *printer-uuid (uri) = urn:uuid://p' "$tmp/attrs")
    urf=$(sed -n 's/^ *urf-supported ([^)]*) = //p' "$tmp/attrs")
    [[ -n $uuid && $urf == *W8* && $urf == *RS600* ]]
    for subtype in _universal _print; do
        signature="$uri|$uuid|Samsung Xpress M2026|$page|$urf|"
        line=$(grep -F "$signature" "$tmp/$subtype")
        [[ $(grep -Fc "$uri|" "$tmp/$subtype") == 1 ]]
        for fmt in application/pdf image/urf image/pwg-raster; do
            [[ ,${line##*|}, == *,"$fmt",* ]]
        done
    done
    for fmt in application/pdf image/urf image/pwg-raster; do
        ipptool -t -d filetype="$fmt" "$uri" validate-job.test
    done
done
echo "Verified AirPrint discovery, IPP, IPPS and $page without submitting a job."
