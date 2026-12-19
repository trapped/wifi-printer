"""Submit via TCP IPP and check what would have reached USB."""

import subprocess as sp
import time
from pathlib import Path

from decode import decode


def submit(suffix, *options, paper_id=2):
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
        assert header[4] == paper_id
        if suffix != "blanks":
            assert len(bands) > (
                0 if suffix == "order" else 25 if paper_id == 2 else 12
            )
    return pjl, pages


for suffix in ["pdf", "urf", "pwg-raster"]:
    _, pages = submit(suffix)
    assert len(pages) == 1 and pages[0][0][1] == 6
    if suffix == "pdf":
        normal = pages[0]
_, pages = submit("pdf", "-n", "2")
assert sum(int.from_bytes(header[2:4], "big") for header, _ in pages) == 2
pjl, pages = submit(
    "pdf", "-o", "MediaType=Thick", "-o", "InputSlot=Manual", "-o", "Resolution=1200dpi"
)
assert b"PAPERTYPE = THICK" in pjl and pages[0][0][9] == 2 and pages[0][0][1] == 12
_, pages = submit("pdf", "-o", "print-quality=5")
assert pages[0][0][1] == 12

for size, paper_id in (("A6", 17), ("EnvC6", 23), ("Custom.300x500", 21)):
    pjl, pages = submit(
        "pdf",
        "-o",
        "fit-to-page",
        "-o",
        "PageSize=" + size,
        "-o",
        "JamRecovery=On",
        "-o",
        "EconoMode=On",
        "-o",
        "TonerDensity=4",
        paper_id=paper_id,
    )
    assert len(pages) == 1
    for token in (b"JAMRECOVERY=ON", b"ECONOMODE=ON", b"DENSITY=4"):
        assert b"@PJL SET " + token + b"\r\n" in pjl

for media, paper_id in (
    ("iso_a6_105x148mm", 17),
    ("iso_c6_114x162mm", 23),
    ("Custom.110x155mm", 21),
):
    _, pages = submit(
        "pdf",
        "-o",
        "fit-to-page",
        "-o",
        "media=" + media,
        "-o",
        "print-quality=5",
        paper_id=paper_id,
    )
    assert len(pages) == 1 and pages[0][0][1] == 12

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

# cupsd can encode boolean options as a bare flag or a no-prefixed flag.
# Verify the actual rendered dots, not just the queue's accepted options.
_, [draft] = submit("pdf", "-o", "print-quality=3")
_, [saved] = submit("pdf", "-o", "TonerSave=True")
_, [full] = submit("pdf", "-o", "TonerSave=False")
_, [lighter] = submit("pdf", "-o", "Brightness=10")
assert draft == saved and full == normal
assert 0 < ink(draft) < ink(lighter) < ink(full)

src.write_text("""%!PS
<< /PageSize [595 842] >> setpagedevice
showpage 40 400 72 72 rectfill showpage showpage
""")
sp.run(
    [
        "gs",
        "-q",
        "-dBATCH",
        "-dNOPAUSE",
        "-sDEVICE=pdfwrite",
        "-sOutputFile=/output/proof.blanks",
        str(src),
    ],
    check=True,
)
_, kept = submit("blanks", "-o", "SkipBlankPages=False")
_, skipped = submit("blanks", "-o", "SkipBlankPages=True")
assert len(kept) == 3 and skipped == [kept[1]] and ink(kept[1]) > 0
