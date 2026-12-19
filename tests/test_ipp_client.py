"""Standard-library home server client. Never submit to a real queue."""

import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from driver import ipp

HEADER = struct.pack(">BBHI", 2, 0, 0, 1)
ID = b"\x21\x00\x06job-id\x00\x04\x00\x00\x00\x0f"
REPLY = HEADER + b"\2" + ID + b"\x23\x00\x09job-state\x00\x04\0\0\0\x05\x03"


class Client(unittest.TestCase):
    def test_receipt(self):
        result = ipp._reply(REPLY)
        self.assertEqual(result, {"job_id": 15, "state": "processing"})
        multi = (
            REPLY[:-1]
            + ipp._field(0x44, "job-state-reasons", "first")
            + ipp._field(0x44, "", "second")
            + b"\x03"
        )
        self.assertEqual(ipp._reply(multi)["reasons"], ["first", "second"])

    def test_malformed(self):
        for bad in (
            b"",
            HEADER + b"\x01" + ID + b"\x03",
            REPLY[:-1],
            REPLY[:11] + b"\xff",
            bytes(ipp.MAX_REPLY + 1),
            b"\2\0\4\4" + REPLY[4:],
            HEADER[:7] + b"\x02" + REPLY[8:],
        ):
            with self.assertRaises(ipp.IPPError):
                ipp._reply(bad)

    def test_history_metadata_and_group_boundaries(self):
        created = ipp._field(0x21, "time-at-creation", 1797675367)
        first = (
            REPLY[8:-1]
            + created
            + ipp._field(0x42, "job-name", "private title")
            + ipp._field(0x42, "job-originating-user-name", "private name")
            + ipp._field(0x49, "document-format-supplied", "application/octet-stream")
            + ipp._field(0x49, "document-format-detected", "application/pdf")
        )
        second = (
            b"\x02"
            + ipp._field(0x21, "job-id", 16)
            + created
            + ipp._field(0x23, "job-state", 9)
            + ipp._field(0x21, "job-media-sheets-completed", 2)
        )
        data = HEADER + b"\x01" + ID + first + second + b"\x03"
        self.assertEqual(
            ipp._reply(data, multiple=True),
            [
                {
                    "job_id": 15,
                    "created": 1797675367,
                    "state": "processing",
                    "format": "application/pdf",
                },
                {
                    "job_id": 16,
                    "created": 1797675367,
                    "state": "completed",
                    "sheets": 2,
                },
            ],
        )
        self.assertEqual(ipp._reply(HEADER + b"\x01\x03", multiple=True), [])
        for malformed in (data[:-1], REPLY, data[:-1] + b"\x02\x03"):
            with self.assertRaises(ipp.IPPError):
                ipp._reply(malformed, multiple=True)
        with self.assertRaises(ipp.IPPError):
            ipp._reply(data)

    def test_history_request(self):
        with patch.object(ipp, "_request", return_value=[]) as request:
            self.assertEqual(ipp.jobs("lab-printer.local"), [])
            server, operation, attrs = request.call_args.args
            self.assertEqual((server, operation), ("lab-printer.local", 10))
            self.assertIn(ipp._field(0x44, "which-jobs", "all"), attrs)
            self.assertNotIn(b"job-name", attrs)
            self.assertNotIn(b"job-originating", attrs)
            with self.assertRaises(ValueError):
                ipp.jobs("lab-printer.local", queue="/admin")
            request.assert_called_once()

    def test_stream_and_failure(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ipp.http.client, "HTTPConnection") as ctor,
        ):
            path = Path(tmp) / "secret-name.pdf"
            data = b"%PDF-1.6\n" + bytes(200000)
            path.write_bytes(data)
            conn = ctor.return_value
            response = conn.getresponse.return_value
            response.status = 200
            response.read.return_value = REPLY

            def check(method, url, parts, headers):
                self.assertEqual((method, url), ("POST", "/printers/M2026"))
                chunks = list(parts)
                self.assertLessEqual(max(map(len, chunks)), 65536)
                self.assertEqual(int(headers["Content-Length"]), len(b"".join(chunks)))
                self.assertIn(b"application/pdf", chunks[0])
                self.assertNotIn(path.name.encode(), chunks[0])
                self.assertEqual(data, b"".join(chunks[1:]))

            conn.request.side_effect = check
            self.assertEqual(ipp.print_pdf("lab-printer.local", path)["job_id"], 15)
            conn.request.side_effect = TimeoutError("timeout")
            with self.assertRaisesRegex(ipp.IPPError, "before resubmitting"):
                ipp.print_pdf("lab-printer.local", path)
            self.assertEqual(conn.request.call_count, 2)
            self.assertEqual(conn.close.call_count, 2)

    def test_validate_locally(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ipp.http.client, "HTTPConnection") as ctor,
        ):
            path = Path(tmp) / "invalid.pdf"
            path.write_bytes(b"not a document")
            for kw in (
                {"quality": "best"},
                {"copies": True},
                {"copies": 0},
                {"copies": 1000},
                {},
            ):
                with self.assertRaises(ValueError):
                    ipp.print_pdf("lab-printer.local", path, **kw)
            with self.assertRaises(ValueError):
                ipp.command("lab-printer.local", "Wake\nPrintUsage")
            for job_id in (0, -1, True, "two", 2**31):
                with self.assertRaises(ValueError):
                    ipp.job("lab-printer.local", job_id)
            ctor.assert_not_called()

    def test_match_job(self):
        with patch.object(
            ipp, "_request", return_value={"job_id": 11, "state": "pending"}
        ):
            self.assertEqual(ipp.job("lab-printer.local", 11)["state"], "pending")
            with self.assertRaises(ipp.IPPError):
                ipp.job("lab-printer.local", 12)
