"""Start with Debian's local admin and job policies. Share just printing."""

import re
import sys


def dashboard_url(host):
    """Keep the one public link safe for cupsd.conf and a DNS-SD TXT string."""
    if host is None:
        return ""
    if (
        not isinstance(host, str)
        or len(host) > 230
        or "." not in host
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in host.split(".")
        )
    ):
        raise ValueError("dashboard_host must be a DNS name such as desk.example.test")
    return f"https://{host}/"


def configure(stock, dashboard_host=None):
    # Raspberry Pi OS ships with these off. The Debian test container ships
    # with them on. Pin them here so CUPS advertises the same queue on both.
    for directive in ("Browsing", "WebInterface"):
        stock, count = re.subn(
            rf"^{directive} (?:Yes|No)$", f"{directive} Yes", stock, flags=re.MULTILINE
        )
        if count != 1:
            raise ValueError(f"Unexpected CUPS defaults around {directive}")
    replacements = {
        "Listen localhost:631": "Port 631",
        "IdleExitTimeout 60": "IdleExitTimeout 0",
        "MaxLogSize 0": "MaxLogSize 1048576",
        "<Location />\n  Order allow,deny\n</Location>": "<Location />\n  Order allow,deny\n  Allow localhost\n  Allow @LOCAL\n</Location>",
    }
    stock = stock.replace(
        "# Only listen for connections from the local machine.",
        "# Permit IPP on the LAN. Keep administration local.",
    )
    for old, new in replacements.items():
        if stock.count(old) != 1:
            raise ValueError(f"Unexpected CUPS defaults around {old}")
        stock = stock.replace(old, new)
    if re.search(
        r"^\s*(BrowseDNSSDSubTypes|PrinterWebPage)\b",
        stock,
        re.IGNORECASE | re.MULTILINE,
    ):
        raise ValueError("Conflicting CUPS discovery defaults")
    url = dashboard_url(dashboard_host)
    # macOS treats _cups as a computer sharing a legacy driver. Publish
    # the IPP Everywhere and AirPrint subtypes on both IPP and IPPS.
    return (
        """# M2026 appliance
BrowseDNSSDSubTypes _print,_universal
PreserveJobFiles No
PreserveJobHistory 3600
MaxJobs 50
MaxJobsPerPrinter 20
MaxRequestSize 134217728
FilterLimit 500
DefaultShared Yes
"""
        # A VPN relay forwards the IPP request unchanged. Accept only the
        # configured private name in addition to CUPS' own hostnames.
        + (f"PrinterWebPage {url}\nServerAlias {dashboard_host}\n" if url else "")
        + stock
    )


if __name__ == "__main__":
    print(configure(sys.stdin.read(), sys.argv[1] if len(sys.argv) > 1 else None))
