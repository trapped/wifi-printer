#!/bin/bash
# Keep the paths identical in the disposable CUPS server and the card.
set -euo pipefail
install -d /usr/lib/m2026/driver
install -m 644 driver/{__init__,backend,monitor,settings,status,usage,usbio}.py /usr/lib/m2026/driver/
install -m 744 pi/backend /usr/lib/cups/backend/m2026
install -m 644 pi/m2026.types /etc/cups/m2026.types
ln -s /run/m2026/public /usr/share/cups/doc-root/m2026
install -m 644 pi/status.html /usr/share/cups/doc-root/m2026.html
printf '%s\n' '{"printer": {}, "panel_events": false}' >/etc/m2026.json
