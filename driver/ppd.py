"""Generate the PPD from the same paper geometry used by the wire encoder."""

import csv
from pathlib import Path

print("""*PPD-Adobe: "4.3"
*FormatVersion: "4.3"
*FileVersion: "1.1"
*LanguageVersion: English
*LanguageEncoding: ISOLatin1
*PCFileName: "M2026.PPD"
*Manufacturer: "Samsung"
*Product: "(Samsung Xpress M2026)"
*ModelName: "Samsung Xpress M2026"
*NickName: "Samsung Xpress M2026"
*ShortNickName: "Samsung M2026"
*1284DeviceID: "MFG:Samsung;MDL:M2020 Series;CMD:SPL,URF,FWV,PIC,EXT;"
*PSVersion: "(3010.000) 0"
*LanguageLevel: "3"
*ColorDevice: False
*DefaultColorSpace: Gray
*FileSystem: False
*Throughput: "20"
*LandscapeOrientation: Plus90
*VariablePaperSize: True
*MaxMediaWidth: "612"
*MaxMediaHeight: "1008"
*HWMargins: 16 16 16 16
*CustomPageSize True: "pop pop pop <</PageSize [5 -2 roll] /ImagingBBox null>>setpagedevice"
*ParamCustomPageSize Width: 1 points 216 612
*ParamCustomPageSize Height: 2 points 360 1008
*ParamCustomPageSize WidthOffset: 3 points 0 0
*ParamCustomPageSize HeightOffset: 4 points 0 0
*ParamCustomPageSize Orientation: 5 int 1 1
*cupsVersion: 2.0
*cupsManualCopies: True
*cupsCommands: "ReportLevels ReportStatus PrintSelfTestPage PrintSupplies PrintUsage Wake"
*cupsFilter: "application/vnd.cups-command 0 -"
*cupsFilter: "application/vnd.cups-raster 0 rastertom2026"
*OpenUI *ColorModel/Color Mode: PickOne
*OrderDependency: 10 AnySetup *ColorModel
*DefaultColorModel: Gray
*ColorModel Gray/Grayscale: "<</cupsColorSpace 3/cupsBitsPerColor 8/cupsColorOrder 0>>setpagedevice"
*CloseUI: *ColorModel""")


def option(name, label, choices):
    print(f"*OpenUI *{name}/{label}: PickOne")
    print(f"*OrderDependency: 10 AnySetup *{name}")
    print(f"*Default{name}: {choices[0][0]}")
    for key, title, command in choices:
        print(f'*{name} {key}/{title}: "{command}"')
    print(f"*CloseUI: *{name}")


with Path(__file__).with_name("paper.csv").open() as f:
    papers = [(r["name"], int(r["width"]), int(r["height"])) for r in csv.DictReader(f)]
labels = {
    "B5": "JIS B5",
    "ISOB5": "ISO B5",
    "EnvC5": "Envelope C5",
    "EnvC6": "Envelope C6",
    "Env10": "Envelope #10",
    "EnvDL": "Envelope DL",
    "EnvMonarch": "Monarch Envelope",
    "FanFoldGermanLegal": "US Folio",
    "8.5x13.5": "Oficio",
}
for key in ("PageSize", "PageRegion"):
    option(
        key,
        "Paper Size" if key == "PageSize" else "Page Region",
        [
            (
                p,
                labels.get(p, p),
                f"<</PageSize[{w} {h}]/ImagingBBox null>>setpagedevice",
            )
            for p, w, h in papers
        ],
    )
print("*DefaultImageableArea: A4\n*DefaultPaperDimension: A4")
for p, w, h in papers:
    print(f'*ImageableArea {p}: "12.5 12.5 {w - 12.5} {h - 12.5}"')
    print(f'*PaperDimension {p}: "{w} {h}"')

option(
    "Resolution",
    "Resolution",
    [
        (f"{d}dpi", f"{d} DPI", f"<</HWResolution[{d} {d}]>>setpagedevice")
        for d in (600, 1200)
    ],
)
option(
    "InputSlot",
    "Paper Source",
    [
        ("Auto", "Automatic", "<</MediaPosition 1>>setpagedevice"),
        ("Manual", "Manual Feed", "<</MediaPosition 2>>setpagedevice"),
    ],
)
stock = [
    "Auto",
    "Plain",
    "Thick",
    "Thin",
    "Bond",
    "Colored",
    "Card",
    "Labels",
    None,
    "Envelope",
    "Preprinted",
    "Cotton",
    "Recycled",
    "Archive",
]
option(
    "MediaType",
    "Paper Type",
    [
        (p, p, f"<</cupsMediaType {i}/MediaType({p})>>setpagedevice")
        for i, p in enumerate(stock)
        if p
    ],
)
option(
    "Halftone",
    "Halftone",
    [
        ("Screen", "Grayscale", ""),
        ("Photo", "Photo", ""),
        ("Threshold", "Black and White", ""),
    ],
)
for key, label in [("TonerSave", "Toner Save"), ("SkipBlankPages", "Skip Blank Pages")]:
    option(key, label, [("False", "Off", ""), ("True", "On", "")])
for key in ["Density", "Brightness", "Contrast"]:
    levels = [-50, -25, 25, 50]
    if key != "Density":
        levels = sorted(levels + [-40, -30, -20, -10, 10, 20, 30, 40])
    option(key, key, [(str(i), str(i), "") for i in [0, *levels]])
default = ("Printer", "Printer Default", "")
option(
    "TonerDensity",
    "Engine Density (Experimental)",
    [default] + [(str(i), str(i), "") for i in range(1, 6)],
)
for key, label in [
    ("JamRecovery", "Reprint After Jam"),
    ("EconoMode", "Engine Toner Save"),
]:
    option(
        key,
        label + " (Experimental)",
        [default, ("On", "On", ""), ("Off", "Off", "")],
    )
option(
    "cupsPrintQuality",
    "Print Quality",
    [
        ("Normal", "Normal", ""),
        ("Draft", "Draft", ""),
        ("High", "High", "<</HWResolution[1200 1200]>>setpagedevice"),
    ],
)
option(
    "EdgeEnhance",
    "Edge Enhancement",
    [(v, v, "") for v in ["Off", "Normal", "Maximum"]],
)
