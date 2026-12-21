#!/bin/bash
# Only run from the isolated boot-test guest with its disposable identity.
set -euo pipefail
[[ -f /root/original-uuid && -f /root/test && -f /boot/firmware/test.pub ]]
cmp /root/test.pub /boot/firmware/test.pub
systemctl is-active --quiet ssh
if systemctl is-active --quiet ssh.socket; then exit 1; fi
test -r /var/backups/m2026-airprint/cupsd
test ! -e /boot/firmware/m2026-update.pyz
test ! -e /boot/firmware/m2026-before.txt
sha256sum -c /root/baseline

ip addr add 172.20.50.20/24 dev testlan
ip addr add 172.20.50.11/24 dev testlan
echo "172.20.50.20 $(cat /etc/ssh/ssh_host_ed25519_key.pub)" >/root/pin
ssh-keygen -q -t ed25519 -N '' -f /root/other
client=(ssh -4 -T -o PreferredAuthentications=publickey -o BatchMode=yes
    -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o ConnectTimeout=8
    -o UserKnownHostsFile=/root/pin)
admin=printops@172.20.50.20
login=("${client[@]}" -b 172.20.50.11 -i /root/test "$admin")
deny() {
    if "$@"; then echo 'Unexpectedly allowed' >&2; exit 1; fi
}
[[ $("${login[@]}" id -un) == printops ]]
deny "${client[@]}" -b 192.0.2.10 -i /root/test "$admin" true
deny "${client[@]}" -b 172.20.50.11 -i /root/other "$admin" true
deny "${client[@]}" -b 172.20.50.11 -i /root/test root@172.20.50.20 true
deny "${login[@]}" sudo -n true

ssh-keygen -Y sign -f /root/test -n m2026-update </boot/firmware/live.pyz >/root/sig
python3 - <<'PY'
from pathlib import Path
sig = Path("/root/sig").read_bytes()
data = Path("/boot/firmware/live.pyz").read_bytes()
packet = len(sig).to_bytes(4, "big") + sig + data
Path("/root/valid").write_bytes(packet)
Path("/root/damaged").write_bytes(packet + b"bad")
PY
deny "${login[@]}" sudo -n /usr/local/sbin/m2026-update </root/damaged
grep -Fxq 'ServerAlias initial.example.test' /etc/cups/cupsd.conf
"${login[@]}" sudo -n /usr/local/sbin/m2026-update </root/valid
grep -Fxq 'ServerAlias desk.example.test' /etc/cups/cupsd.conf
lpstat -a M2026 | grep '^M2026 accepting '
sha256sum -c /root/baseline
ipptool -tv ipp://localhost:631/printers/M2026 get-printer-attributes.test >/tmp/info
grep -Fxf /root/original-uuid /tmp/info
