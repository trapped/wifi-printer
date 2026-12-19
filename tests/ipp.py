"""Submit via TCP IPP and check what would have reached USB."""

import subprocess as sp
import time
from pathlib import Path

from decode import decode


def submit(suffix, *options):
    output = sp.check_output(
        [
            "lp",
            "-h",
            "localhost:631",
            "-d",
            "M2026",
            *options,
            "/output/proof." + suffix,
        ],
        text=True,
    )
    job = output.split("M2026-")[1].split()[0]
    dest = Path("/tmp/job-" + job + ".spl")
    for _ in range(250):
        if dest.exists():
            break
        time.sleep(0.1)
    pjl, pages = decode(dest.read_bytes())
    print(
        "IPP",
        suffix,
        *options,
        "->",
        len(pages),
        "pages",
        pages[0][0].hex(),
        flush=True,
    )
    for header, bands in pages:
        assert header[4] == 2 and (
            len(bands) > 25 if suffix != "order" else len(bands) > 0
        )
    return pjl, pages


for suffix in ["pdf", "urf", "pwg-raster"]:
    _, pages = submit(suffix)
    assert len(pages) == 1 and pages[0][0][1] == 6
_, pages = submit("pdf", "-n", "2")
assert sum(int.from_bytes(header[2:4], "big") for header, _ in pages) == 2
pjl, pages = submit(
    "pdf", "-o", "MediaType=Thick", "-o", "InputSlot=Manual", "-o", "Resolution=1200dpi"
)
assert b"PAPERTYPE = THICK" in pjl and pages[0][0][9] == 2 and pages[0][0][1] == 12
_, pages = submit("pdf", "-o", "print-quality=5")
assert pages[0][0][1] == 12

# Distinguish pages by the length of a solid bar. Verify manual duplex
# order, including a final odd front, independently of the PDF renderer.
src = Path("/tmp/order.ps")
src.write_text("""%!PS
<< /PageSize [595 842] >> setpagedevice
1 1 5 { 50 mul 30 500 3 -1 roll 20 rectfill showpage } for
""")
sp.run(
    [
        "gs",
        "-q",
        "-dBATCH",
        "-dNOPAUSE",
        "-sDEVICE=pdfwrite",
        "-sOutputFile=/output/proof.order",
        str(src),
    ],
    check=True,
)


def ink(page):
    return sum(8 - byte.bit_count() for band in page[1].values() for byte in band)


_, backs = submit("order", "-o", "page-set=even", "-o", "outputorder=reverse")
_, fronts = submit("order", "-o", "page-set=odd", "-o", "outputorder=normal")
assert len(backs) == 2 and len(fronts) == 3
assert ink(fronts[0]) < ink(backs[1]) < ink(fronts[1]) < ink(backs[0]) < ink(fronts[2])
