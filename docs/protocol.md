# How the M2026 print path works

The physical **Xpress M2026** enumerated as a Samsung **M2020 Series**, USB `04e8:3321`. Its IEEE 1284 device ID advertised `SA_SPLV3_BW` and `SPL3,R000105`. The USB printer-class interface exposed bulk output on `0x02` and input on `0x81`. The CUPS USB backend handles discovery, transfer and retries. The queue uses the model URI without a serial number so it can also work with a replacement M2020 Series unit. Connect one matching printer per Pi.

## Data path

1. CUPS 2.4 announces `/printers/M2026` via Avahi. The stock CUPS filters handle PDF, images, text, Apple Raster and PWG Raster. Page selection, copies, imposition and orientation happen upstream.
2. Ghostscript or the image filter produces 8-bit grayscale CUPS raster at the requested resolution. The generated PPD declares the printable area and 12.5 point margins. A small C adapter reads the platform's libcups page structure. The Rust filter accepts K or W/sW polarity and validates the dimensions before allocating buffers.
3. Three scanlines support optional edge enhancement. A tone curve controls contrast, density and draft ink coverage. A distributed 8×8 screen is the default. Photo mode diffuses error across scanlines and bands. Threshold mode gives a hard black/white cutoff.
4. The encoder converts one band of up to 128 lines at a time. A padded A4 band takes 77,824 bytes at 600 dpi or 155,648 at 1200. The filter retains neither the full page nor the job. CUPS still uses disk spooling and its own rendering memory.
5. The printer receives PJL followed by QPDL v3. Nothing in the driver requires an x86 emulator, Samsung binary or an internet connection.

## Wire format

Measurements came from local offline runs of the installed Mac `rastertosec` filter, including a known dot pattern. [OpenPrinting SpliX](https://github.com/OpenPrinting/splix) provided a second reference for [band widths](https://github.com/OpenPrinting/splix/blob/5e1d28fdf03b27bac2fe01f0f8bdab8be1b8e516/src/compress.cpp) and [compression](https://github.com/OpenPrinting/splix/blob/5e1d28fdf03b27bac2fe01f0f8bdab8be1b8e516/src/algo0x11.cpp). The project implements its own Rust encoder and uses a fixed distance table with a bounded match search. The Mac driver, captured job files and SpliX are not redistributed.

- A job starts with the universal exit sequence, PJL settings and `@PJL ENTER LANGUAGE=QPDL`. The job-wide PJL resolution remains 600 even in the high mode. The per-page header specifies the raster resolution. The job ends with a tab and the universal exit sequence.
- Each 17-byte page header contains resolution in units of 100 dpi, copies, media ID, dimensions, source, version and plane count. Dimensions are rounded to 300 units per inch, then halved with upward rounding in 1200 mode. The paper ID and padded byte width are model-specific. Both the PPD and filter use [paper.csv](../driver/paper.csv).
- The band record starts with `0c`, absolute band index, width in pixels, height 128, codec `11` and a 32-bit payload length including the checksum. These multibyte fields are big-endian. White bands are omitted. Each packed byte is MSB first, zero marks black. Bytes are stored at `column * 128 + row`.
- Inside the payload, the signature `0x09abcdef`, literal prefix length and 64 16-bit back-reference distances are little-endian. The prefix contains 128 raw bytes. Subsequent low tags are literal runs of 1–128 bytes. High tags encode lengths 3–514 and a six-bit distance index. The final big-endian 32-bit sum covers the payload bytes. Page termination is byte `01` and the copy count.

## Verification and limits

- One 600 dpi A4 calibration page went through the ARM64 Linux filter and the Mac's existing USB queue in raw mode. The printer returned to idle. The laptop camera confirmed ejection and the visible title, gray ramp and type samples. The stream was 95,166 bytes with SHA-256 `ba2b0aa8c33fce3cc4d4728db684af269e8f0223dfc475335ed7241f519ad800`. Future renderer or font updates may change these bytes.
- For all 28 combinations of stock size and resolution, the generated 17-byte page header and first seven band header bytes matched the original Mac filter.
- A 4 GiB test image was written to a temporary regular file with macOS `dd` and passed a full read-back comparison. No removable media were touched.
- [The independent decoder](../tests/decode.py) checks framing, checksums, band lengths and compressed data. Tests cover all 14 media sizes at both resolutions, sparse dots at the edges, high-entropy input, partial bands, white polarity, blank skipping and malformed raster input.
- IPP tests capture the final USB stream after a real CUPS submission, including reverse even and forward odd pages from a five-page document. A separate client checks network access and denied administration. DNS-SD checks the advertised resource path and URF record.
- [The boot test](../tests/boot.sh) uses a throwaway Wi-Fi profile, a temporary device tree and a serial test console. The installed image has no debug console. The QEMU run masks firmware update and periodic discard tasks because the virtual hardware differs from the Zero. It checks startup without a USB printer, reads the saved SSID with NetworkManager, tests the queue and renders a job.
- Other paper sizes, the high mode and manual reload orientation have software coverage only. No physical Pi, SD write, wireless association or mobile device was part of the bench test. The advertised 1200 mode describes the raster sent to the printer. Physical optical resolution was not measured.
