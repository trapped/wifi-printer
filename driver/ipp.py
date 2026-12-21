"""Standalone M2026 IPP client. Needs Python 3 only, including on a home server."""

import argparse
import getpass
import http.client
import json
import os
import re
import stat
import struct
import sys
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

QUEUE = "/printers/M2026"
STATES = {
    3: "pending",
    4: "held",
    5: "processing",
    6: "stopped",
    7: "canceled",
    8: "aborted",
    9: "completed",
}
QUALITY = {"draft": 3, "normal": 4, "high": 5}
MAX_REPLY = 128 * 1024
MAX_JOBS_REPLY = 2 * 1024 * 1024
JOB_NUMBERS = {
    b"job-id": "job_id",
    b"time-at-creation": "created",
    b"time-at-processing": "started",
    b"time-at-completed": "finished",
    b"job-impressions-completed": "impressions",
    b"job-media-sheets-completed": "sheets",
    b"job-k-octets": "kib",
}
JOB_FORMATS = (
    b"document-format",
    b"document-format-detected",
    b"document-format-supplied",
)


class IPPError(ValueError):
    pass


def host(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*(?::[0-9]{1,5})?", value) or (
        ":" in value and not 1 <= int(value.split(":")[1]) <= 65535
    ):
        raise argparse.ArgumentTypeError(
            "Use a hostname or IPv4 address with optional port"
        )
    return value


def remote_snapshot(server):
    server = host(server)
    conn = http.client.HTTPConnection(
        server if ":" in server else server + ":631", timeout=6
    )
    try:
        conn.request("GET", "/m2026/status.json", headers={"Cache-Control": "no-cache"})
        reply = conn.getresponse()
        if reply.status != 200:
            raise IPPError(f"Status unavailable (HTTP {reply.status})")
        data = reply.read(MAX_REPLY + 1)
        if len(data) > MAX_REPLY:
            raise IPPError("Status response is too large")
        result = json.loads(data)
        if not isinstance(result, dict) or type(result.get("observed_at")) is not int:
            raise IPPError("Malformed status response")
        # No battery-backed clock on a Zero. Before time synchronization,
        # measure snapshot age against CUPS on the same board.
        date = reply.getheader("Date")
        now = parsedate_to_datetime(date).timestamp() if date else time.time()
        if abs(now - result["observed_at"]) > 90:
            raise IPPError("Status is stale. Check the Pi monitor and USB connection")
        return result
    finally:
        conn.close()


def _field(tag, key, value):
    name = key.encode("ascii")
    data = struct.pack(">i", value) if isinstance(value, int) else value.encode("utf-8")
    return (
        struct.pack(">BH", tag, len(name)) + name + struct.pack(">H", len(data)) + data
    )


def _reply(data, *, multiple=False):
    # Only the job-attributes group is relevant to this client (RFC 8010).
    if (
        len(data) < 9
        or len(data) > (MAX_JOBS_REPLY if multiple else MAX_REPLY)
        or data[0] not in (1, 2)
        or data[4:8] != b"\0\0\0\1"
    ):
        raise IPPError("Invalid IPP response header")
    code = int.from_bytes(data[2:4], "big")
    if code > 0xFF:
        raise IPPError(f"IPP request failed (0x{code:04x})")
    pos = 8
    group = None
    key = b""
    jobs = []

    def part():
        nonlocal pos
        size = int.from_bytes(data[pos : pos + 2], "big")
        pos += 2 + size
        if pos > len(data):
            raise IPPError("Incomplete IPP attribute")
        return data[pos - size : pos]

    while pos < len(data):
        tag = data[pos]
        pos += 1
        if tag == 3:
            if any(j.get("job_id", 0) <= 0 for j in jobs):
                raise IPPError("No job number returned")
            if multiple:
                if any("state" not in j or not j.get("created") for j in jobs):
                    raise IPPError("Missing job metadata")
                return jobs
            if len(jobs) != 1:
                raise IPPError("Expected one job")
            return jobs[0]
        if tag < 16:
            group = tag
            key = b""
            if group == 2:
                if len(jobs) >= 2048:
                    raise IPPError("Too many jobs in the response")
                job = {}
                jobs.append(job)
            continue
        key = part() or key
        value = part()
        if group != 2:
            continue
        if key in JOB_NUMBERS and tag == 0x21 and len(value) == 4:
            job[JOB_NUMBERS[key]] = int.from_bytes(value, "big", signed=True)
        if (
            multiple
            and key == b"job-uuid"
            and tag == 0x45
            and re.fullmatch(rb"urn:uuid:[a-f0-9A-F-]{36}", value)
        ):
            job["uuid"] = value.decode("ascii")
        if multiple and key in JOB_FORMATS and tag == 0x49:
            media = value.decode("ascii", "replace").lower()
            if (
                not job.get("format")
                or key == JOB_FORMATS[0]
                or (
                    key == JOB_FORMATS[1]
                    and job["format"] == "application/octet-stream"
                )
            ):
                job["format"] = media
        if key == b"job-state" and tag == 0x23 and len(value) == 4:
            job["state"] = STATES.get(int.from_bytes(value, "big"), "unknown")
        if key == b"job-state-reasons" and tag == 0x44:
            job.setdefault("reasons", []).append(value.decode("ascii", "replace"))
    raise IPPError("Incomplete IPP response")


def _request(server, op, attrs, *, payload=None, length=0, queue=QUEUE):
    server = host(server)
    addr = server if ":" in server else server + ":631"
    msg = (
        struct.pack(">BBHI", 2, 0, op, 1)
        + b"\1"
        + _field(0x47, "attributes-charset", "utf-8")
        + _field(0x48, "attributes-natural-language", "en")
        + _field(0x45, "printer-uri", "ipp://" + addr + queue)
        + attrs
        + b"\3"
    )
    if len(msg) + length > 128 * 1024 * 1024:
        raise IPPError("Job exceeds the queue's 128 MiB limit")

    def body():
        yield msg
        if payload is not None:
            remaining = length
            while remaining:
                chunk = payload.read(min(65536, remaining))
                if not chunk:
                    raise IPPError("PDF changed during upload")
                remaining -= len(chunk)
                yield chunk

    multiple = op == 10
    conn = http.client.HTTPConnection(addr, timeout=6 if multiple else 60)
    try:
        conn.request(
            "POST",
            queue,
            body(),
            {
                "Content-Type": "application/ipp",
                "Content-Length": str(len(msg) + length),
            },
        )
        response = conn.getresponse()
        if response.status != 200:
            raise IPPError(f"HTTP {response.status} from CUPS")
        limit = MAX_JOBS_REPLY if multiple else MAX_REPLY
        return _reply(response.read(limit + 1), multiple=multiple)
    except (OSError, http.client.HTTPException, IPPError) as exc:
        # A dropped reply is ambiguous. A second Print-Job may print twice.
        if op == 2:
            raise IPPError(f"{exc}. Check the queue before resubmitting") from exc
        raise
    finally:
        conn.close()


def _user():
    return _field(0x42, "requesting-user-name", getpass.getuser())


def print_pdf(server, path, *, copies=1, quality="normal"):
    if type(copies) is not int or not 1 <= copies <= 999 or quality not in QUALITY:
        raise ValueError("Check copies and print quality")
    path = Path(path)
    if not path.is_file():
        raise ValueError("Expected a PDF file")
    with path.open("rb") as pdf:
        info = os.fstat(pdf.fileno())
        if not stat.S_ISREG(info.st_mode) or pdf.read(5) != b"%PDF-":
            raise ValueError("Expected a PDF file")
        pdf.seek(0)
        attrs = (
            _user()
            + _field(0x42, "job-name", "PDF")
            + _field(0x49, "document-format", "application/pdf")
            + b"\2"
            + _field(0x21, "copies", copies)
            + _field(0x23, "print-quality", QUALITY[quality])
        )
        return _request(server, 2, attrs, payload=pdf, length=info.st_size)


def command(server, name):
    from io import BytesIO

    if name not in (
        "Wake",
        "PrintSelfTestPage",
        "PrintUsage",
        "PrintSupplies",
        "ReportLevels",
        "ReportStatus",
    ):
        raise ValueError("Unsupported printer command")
    data = f"#CUPS-COMMAND\n{name}\n".encode("ascii")
    attrs = (
        _user()
        + _field(0x42, "job-name", name)
        + _field(0x49, "document-format", "application/vnd.cups-command")
    )
    return _request(server, 2, attrs, payload=BytesIO(data), length=len(data))


def job(server, job_id):
    if type(job_id) is not int or not 0 < job_id < 2**31:
        raise ValueError("Expected an IPP job number")
    attrs = (
        _field(0x21, "job-id", job_id)
        + _user()
        + _field(0x44, "requested-attributes", "job-id")
        + _field(0x44, "", "job-state")
        + _field(0x44, "", "job-state-reasons")
    )
    result = _request(server, 9, attrs)
    if result["job_id"] != job_id or "state" not in result:
        raise IPPError("Unexpected job response")
    return result


def jobs(server, *, queue=QUEUE):
    """Get-Jobs across all users, without titles, owners, paths or client addresses."""
    if not re.fullmatch(r"/printers/[A-Za-z0-9_.-]{1,127}", queue):
        raise ValueError("Invalid printer queue")
    keys = [*JOB_NUMBERS, b"job-uuid", b"job-state", b"job-state-reasons", *JOB_FORMATS]
    attrs = (
        _field(0x42, "requesting-user-name", "printdesk")
        + _field(0x44, "which-jobs", "all")
        + b"".join(
            _field(0x44, "requested-attributes" if i == 0 else "", key.decode())
            for i, key in enumerate(keys)
        )
    )
    return _request(server, 10, attrs, queue=queue)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("print", "job", "jobs", "status"):
        arg = sub.add_parser(name)
        arg.add_argument(
            "--host", type=host, default=os.getenv("PRINTER_HOST", "m2026.local")
        )
        if name == "print":
            arg.add_argument("pdf", type=Path)
            arg.add_argument("--copies", type=int, default=1)
            arg.add_argument("--quality", choices=QUALITY, default="normal")
        if name == "job":
            arg.add_argument("id", type=int)
    args = parser.parse_args()
    if args.action == "print":
        result = print_pdf(
            args.host, args.pdf, copies=args.copies, quality=args.quality
        )
    elif args.action == "job":
        result = job(args.host, args.id)
    elif args.action == "jobs":
        result = jobs(args.host)
    else:
        result = remote_snapshot(args.host)
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, http.client.HTTPException) as exc:
        sys.exit(f"Printer — {exc}")
