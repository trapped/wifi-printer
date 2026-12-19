"""Generate uncompressed CUPS v3 rasters and independently decode every band."""

import random
import struct
import subprocess
import unittest

from decode import decode

FILTER = "/usr/lib/cups/filter/rastertom2026"


def raster(width, rows, page=(595, 842), dpi=600, copies=1, color=3):
    header = bytearray(1796)
    for offset, values in (
        (276, (dpi, dpi)),
        (340, (copies,)),
        (352, page),
        (372, (width, len(rows), 0, 8, 8, width, 0, color)),
        (420, (1,)),
    ):
        struct.pack_into("<" + "I" * len(values), header, offset, *values)
    return bytes(header) + b"".join(rows)


def run_filter(data, options="", ok=True):
    p = subprocess.run(
        [FILTER, "1", "test", "title", "1", options],
        input=b"3SaR" + data,
        capture_output=True,
        check=False,
    )
    if ok and p.returncode:
        raise AssertionError(p.stderr)
    if not ok:
        assert p.returncode == 1, p
    return p.stdout


class Wire(unittest.TestCase):
    def test_scattered_dots(self):
        rows = [bytearray(4750) for _ in range(6808)]
        for y, x, w in [
            (0, 0, 8),
            (10, 100, 1),
            (20, 4740, 10),
            (1000, 2000, 16),
            (6807, 0, 40),
        ]:
            rows[y][x : x + w] = b"\xff" * w
        _, [(header, bands)] = decode(run_filter(raster(4750, rows)))
        self.assertEqual(header.hex(), "000600010209af0db40100000000030106")
        self.assertEqual(list(bands), [0, 7, 53])
        # Exact byte locations from a Samsung macOS filter run on this pattern.
        dots = [
            (n, i // 128, i % 128, b)
            for n, raw in bands.items()
            for i, b in enumerate(raw)
            if b != 255
        ]
        self.assertEqual(
            dots,
            [
                (0, 0, 0, 0),
                (0, 12, 10, 247),
                (0, 592, 20, 240),
                (0, 593, 20, 3),
                (7, 250, 104, 0),
                (7, 251, 104, 0),
            ]
            + [(53, i, 23, 0) for i in range(5)],
        )

    def test_high_entropy(self):
        rng = random.Random(2026)
        packed = [rng.randbytes(590) for _ in range(128)]
        rows = [
            bytes(255 if b & (128 >> i) else 0 for b in row for i in range(8))
            for row in packed
        ]
        _, [(_, bands)] = decode(run_filter(raster(4720, rows)))
        for y, row in enumerate(packed):
            self.assertEqual(
                bands[0][y::128], bytes(b ^ 255 for b in row) + b"\xff" * 18
            )

    def test_copies_white_polarity_blank_and_skip(self):
        white = raster(8, [b"\xff" * 8], color=0)
        black = raster(8, [bytes(8)], color=0, copies=2)
        _, pages = decode(run_filter(white + black))
        self.assertFalse(pages[0][1])
        self.assertEqual(pages[1][0][2:4], b"\0\2")
        self.assertEqual(pages[1][1][0][0], 0)
        self.assertEqual(
            len(decode(run_filter(white + black, "SkipBlankPages=True"))[1]), 1
        )
        self.assertFalse(run_filter(white, "SkipBlankPages=True"))

    def test_toner_and_threshold(self):
        def pixels(value, options):
            data = run_filter(raster(8, [bytes([value]) * 8] * 8), options)
            bands = decode(data)[1][0][1]
            return sum(8 - b.bit_count() for b in bands[0][:8]) if bands else 0

        self.assertEqual(pixels(255, ""), 64)
        self.assertEqual(pixels(255, "TonerSave=True"), 48)
        self.assertEqual(pixels(128, ""), 32)
        self.assertEqual(pixels(128, "Halftone=Threshold"), 64)
        self.assertEqual(pixels(64, "Halftone=Threshold"), 0)
        self.assertLess(pixels(128, "Brightness=25"), 32)
        self.assertGreater(pixels(128, "Brightness=-25"), 32)
        self.assertEqual(pixels(0, "Brightness=-50"), 0)

    def test_engine_controls(self):
        data = raster(8, [b"\xff" * 8])
        plain, _ = decode(run_filter(data))
        pjl, _ = decode(run_filter(data, "JamRecovery=On TonerDensity=4 EconoMode=Off"))
        for token in (b"JAMRECOVERY=ON", b"DENSITY=4", b"ECONOMODE=OFF"):
            self.assertIn(b"@PJL SET " + token + b"\r\n", pjl)
            self.assertNotIn(token.split(b"=")[0], plain)
        self.assertNotIn(b"DEFAULT", pjl)
        unsafe = "JamRecovery=Printer TonerDensity=6\r\n@PJL DEFAULT POWERSAVE=OFF EconoMode=OFF!"
        self.assertEqual(decode(run_filter(data, unsafe))[0], plain)

    def test_custom_boundaries(self):
        for w, h in [(215, 360), (613, 500), (300, 359), (300, 1009)]:
            run_filter(raster(8, [bytes(8)], (w, h)), ok=False)

    def test_malformed(self):
        for bad in [
            b"",
            raster(8, [b"abc"]),
            raster(99999, [b"x"]),
            raster(1, [b"x"], dpi=300),
            raster(1, [b"x"], page=(999, 999)),
            raster(1, [b"x"], color=1),
        ]:
            run_filter(bad, ok=False)

    def test_samsung_geometry(self):
        # Page id, dimensions in points, 600 dpi dimensions, 600 and 1200 strides.
        cases = [
            (2, 595, 842, 2479, 3508, 608, 1216),
            (0, 612, 792, 2550, 3300, 640, 1248),
            (1, 612, 1008, 2550, 4200, 640, 1248),
            (3, 522, 756, 2175, 3150, 544, 1056),
            (16, 420, 595, 1750, 2479, 416, 832),
            (17, 297, 420, 1238, 1750, 288, 576),
            (11, 516, 729, 2150, 3038, 544, 1056),
            (12, 499, 709, 2079, 2954, 512, 992),
            (24, 612, 936, 2550, 3900, 640, 1248),
            (28, 612, 972, 2550, 4050, 640, 1248),
            (13, 288, 432, 1200, 1800, 288, 576),
            (8, 459, 649, 1913, 2704, 480, 928),
            (23, 323, 459, 1346, 1913, 320, 640),
            (9, 312, 624, 1300, 2600, 320, 608),
            (6, 297, 684, 1238, 2850, 288, 576),
            (7, 279, 540, 1163, 2250, 288, 544),
            (21, 216, 360, 900, 1500, 224, 416),
            (21, 300, 500, 1250, 2083, 288, 576),
            (21, 301, 500, 1254, 2083, 320, 608),
            (21, 610, 999, 2542, 4163, 640, 1248),
        ]
        for code, w, h, x, y, lo, hi in cases:
            for dpi, stride in [(600, lo), (1200, hi)]:
                with self.subTest(code=code, dpi=dpi):
                    _, [(head, bands)] = decode(
                        run_filter(raster(8, [b"\xff" * 8], (w, h), dpi))
                    )
                    self.assertEqual(len(bands[0]), stride * 128)
                    self.assertEqual(head[1], dpi // 100)
                    self.assertEqual(head[4], code)
                    self.assertEqual(
                        struct.unpack_from(">HH", head, 5),
                        (x, y) if dpi == 600 else ((x + 1) // 2, (y + 1) // 2),
                    )
