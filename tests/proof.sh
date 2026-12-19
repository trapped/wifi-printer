#!/bin/bash
set -euo pipefail
gs -q -dBATCH -dNOPAUSE -sDEVICE=pdfwrite -sOutputFile=/output/proof.pdf tests/proof.ps
cupsfilter -p /etc/cups/ppd/M2026.ppd -e -m printer/M2026 -o PageSize=A4 /output/proof.pdf >/output/proof.spl
