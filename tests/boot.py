"""Check the headless appliance via the emulated board's temporary serial console."""

import os
import re
import select
import subprocess
import sys
import time

checks = [
    'test "$(hostname)" = lab-printer',
    'test "$(nmcli -g 802-11-wireless.ssid connection show printer-wifi)" = TestPi',
    'test "$(nmcli -g 802-11-wireless-security.key-mgmt connection show printer-wifi)" = wpa-psk',
    'grep -q "cfg80211.ieee80211_regdom=GB" /proc/cmdline',
    'test "$(nmcli radio wifi)" = enabled',
    'test "$(stat -c %a /etc/NetworkManager/system-connections/printer.nmconnection)" = 600',
    "systemctl is-active --quiet NetworkManager",
    "systemctl is-active --quiet avahi-daemon",
    "systemctl is-active --quiet cups",
    "! systemctl is-active --quiet ssh",
    "! systemctl is-active --quiet userconfig",
    'lpstat -v M2026 | grep -q "m2026://Samsung/M2020%20Series"',
    # Give Avahi a multicast-capable interface inside the offline guest.
    "ip link add testlan type dummy",
    "ip link set testlan multicast on up",
    "ip addr add 192.0.2.10/24 dev testlan",
    "timeout 45 sh -c 'until ippfind -T 3 _ipp._tcp,_universal --port 631 --txt URF --txt-rp ^printers/M2026$ --txt-adminurl ^https://desk[.]example[.]test/$ --quiet; do sleep 1; done'",
    "ippfind -T 4 _ipps._tcp,_universal --port 631 --txt URF --txt-adminurl ^https://desk[.]example[.]test/$ --not --txt printer-type --quiet",
    "grep -qx 'BrowseDNSSDSubTypes _print,_universal' /etc/cups/cupsd.conf",
    "curl -fsS http://lab-printer.local:631/printers/M2026 | grep -q 'Samsung Xpress M2026'",
    "curl -fsS -H 'Host: desk.example.test:631' http://lab-printer.local:631/printers/M2026 -o /dev/null",
    "ipptool -tv ipp://lab-printer.local:631/printers/M2026 get-printer-attributes.test >/tmp/ipp && grep -Fq 'printer-more-info (uri) = https://desk.example.test/' /tmp/ipp",
    "ipptool -tv ipps://lab-printer.local:631/printers/M2026 get-printer-attributes.test >/tmp/ipps && grep -Fq 'printer-more-info (uri) = https://desk.example.test/' /tmp/ipps",
    "test -x /usr/lib/cups/backend/m2026",
    "test -x /usr/lib/cups/backend/usb",
    "test -x /usr/bin/lp",
    "systemctl is-active --quiet m2026",
    "timeout 40 sh -c 'until grep -qs offline /run/m2026/public/status.json; do sleep 1; done'",
    "curl -fsS http://localhost:631/m2026/status.json | grep -q offline",
    "curl -fsS http://localhost:631/m2026.html | grep -q M2026",
    "timeout 45 sh -c 'until lpstat -l -p M2026 | grep -q offline-error; do sleep 1; done'",
    'grep -q "sleep_minutes" /etc/m2026.json && ! grep -q "test-only" /etc/m2026.json',
    'echo "Smoke test" >/tmp/job.txt',
    "cupsfilter -p /etc/cups/ppd/M2026.ppd -e -m printer/M2026 /tmp/job.txt >/tmp/job.spl 2>/tmp/log",
    'grep -aq "LANGUAGE=QPDL" /tmp/job.spl',
    'test -z "$(systemctl --failed --no-legend)"',
    'test "$(blockdev --getsize64 /dev/mmcblk0p2)" -gt 30000000000',
    'test "$(df -B1 --output=size / | tail -1)" -gt 29000000000',
]


def wait_for(marker, timeout):
    end = time.monotonic() + timeout
    log = b""
    while time.monotonic() < end:
        if not select.select([vm.stdout], [], [], 1)[0]:
            continue
        chunk = os.read(vm.stdout.fileno(), 4096)
        if not chunk:
            break
        log = (log + chunk)[-8000:]
        if marker in re.sub(rb"\x1b\[[0-9;]*m", b"", log):
            return
        if b"CHECK_FAILED" in log:
            break
    raise SystemExit(
        f"Boot check failed waiting for {marker!r}\n" + log.decode(errors="replace")
    )


phase = sys.argv[1]
if phase == "before":
    checks = [
        "grep -qx 'BrowseDNSSDSubTypes _cups,_print,_universal' /etc/cups/cupsd.conf",
        'test "$(systemctl is-enabled ssh.service)" = masked',
        "ipptool -tv ipp://localhost:631/printers/M2026 get-printer-attributes.test >/tmp/info && grep 'printer-uuid (uri)' /tmp/info >/root/original-uuid",
        "sha256sum /etc/NetworkManager/system-connections/printer.nmconnection /etc/machine-id /etc/m2026.json /usr/lib/cups/filter/rastertom2026 /usr/lib/cups/backend/m2026 /boot/firmware/cmdline.txt >/root/baseline",
        "ssh-keygen -q -t ed25519 -N '' -f /root/test && cp /root/test.pub /boot/firmware/test.pub",
        "sync",
    ]
elif phase == "after":
    checks.remove("! systemctl is-active --quiet ssh")
    checks.insert(
        checks.index("ip addr add 192.0.2.10/24 dev testlan") + 1,
        "bash /boot/firmware/guest-ssh.sh",
    )

with subprocess.Popen(
    sys.argv[2:],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
) as vm:
    try:
        print(f"Booting the 512 MiB ARM64 guest ({phase})…", flush=True)
        if phase == "apply":
            wait_for(b"M2026 AirPrint update verified.", 300)
            wait_for(b"reboot: Restarting system", 90)
            sys.exit(0)
        wait_for(b"Started cups.service", 300)
        for i, check in enumerate(checks):
            print("Checking", check, flush=True)
            line = f"if {check}; then echo PASS_'{i}'; else echo CHECK_'FAILED'; fi\n"
            vm.stdin.write(line.encode())
            vm.stdin.flush()
            wait_for(f"PASS_{i}".encode(), 120)
        if phase == "before":
            vm.stdin.write(b"systemctl poweroff\n")
            vm.stdin.flush()
            # QEMU's Pi 3 model has no emulated power switch.
            wait_for(b"Power off not available", 120)
            sys.exit(0)
        print(
            "Guest boot, SD expansion, Wi-Fi profile, DNS-SD, IPP and rendering passed."
        )
    finally:
        vm.kill()
