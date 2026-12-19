"""Use CUPS itself to test status commands against synthetic sensor readings."""

import json
import subprocess as sp
import time
from pathlib import Path

from driver import ipp

snapshot = Path("/run/m2026/public/status.json")
snapshot.parent.mkdir(parents=True, exist_ok=True)
uri = "ipp://localhost:631/printers/M2026"


def issue(command, raw=False):
    mode = "raw" if raw else "document-format=application/vnd.cups-command"
    receipt = sp.check_output(
        ["lp", "-h", "localhost:631", "-d", "M2026", "-o", mode], input=command
    )
    job = receipt.decode().split("M2026-")[1].split()[0]
    for _ in range(100):
        if not sp.check_output(["lpstat", "-o", "M2026"]):
            break
        time.sleep(0.1)
    else:
        raise AssertionError("CUPS command timed out")
    assert not Path("/tmp/job-" + job + ".spl").exists(), "control data sent as paper"
    return job


def check(level, threshold, reason):
    attrs = sp.check_output(
        ["ipptool", "-tv", uri, "get-printer-attributes.test"], text=True
    )
    for expected in (
        f"printer-state-reasons (keyword) = {reason}",
        "marker-names (nameWithoutLanguage) = Black",
        f"marker-levels (integer) = {level}",
        f"marker-low-levels (integer) = {threshold}",
        "marker-high-levels (integer) = 100",
        "marker-types (keyword) = toner",
        f"type=toner;unit=percent;maxcapacity=100;level={level};",
    ):
        assert attrs.count(expected) == 1, expected


for reason, level in [
    ("offline-error", None),
    ("media-empty-error", 63),
    ("media-jam-error", 58),
    ("toner-low-warning", 8),
    ("other-warning", 35),
    (None, 39),
]:
    data = {
        "observed_at": int(time.time()),
        "reason": reason,
        "toner_percent": level,
        "settings": {"current": {"toner_alert_percent": 12}},
    }
    snapshot.write_text(json.dumps(data))
    issue(b"#CUPS-COMMAND\nReportLevels\n")
    check(-2 if level is None else level, 12, reason or "none")

for missing in ("invalid json", json.dumps({"observed_at": 1, "toner_percent": 14})):
    snapshot.write_text(missing)
    issue(b"#CUPS-COMMAND\nReportStatus\n")
    check(-2, 10, "none")

for payload, raw, expected in (
    (b"#CUPS-COMMAND\nSetPrinter\n", False, "Unsupported CUPS command"),
    (b"#CUPS-COMMAND\nWake\nPrintUsage\n", False, "Expected one CUPS command"),
    (b"raw bytes", True, "Raw USB jobs are disabled"),
):
    job = issue(payload, raw)
    logs = Path("/var/log/cups/error_log").read_text()
    assert f"[Job {job}] {expected}" in logs, job
print("IPP alerts, supplies, recovery and command filtering passed.")


# Exercise the dependency-free Python client on the same captured CUPS queue.
def wait_for_job(receipt):
    for _ in range(120):
        result = ipp.job("localhost:631", receipt["job_id"])
        if result["state"] == "completed":
            return result
        assert result["state"] in ("pending", "processing"), result
        time.sleep(0.1)
    raise AssertionError("IPP job did not finish")


result = wait_for_job(ipp.print_pdf("localhost:631", "/output/proof.pdf"))
assert (
    Path(f"/tmp/job-{result['job_id']}.spl").read_bytes()
    == Path("/output/proof.spl").read_bytes()
)
data.update(observed_at=int(time.time()), toner_percent=24, reason=None)
snapshot.write_text(json.dumps(data))
assert ipp.remote_snapshot("localhost:631")["toner_percent"] == 24
report = wait_for_job(ipp.command("localhost:631", "ReportLevels"))
assert not Path(f"/tmp/job-{report['job_id']}.spl").exists()
check(24, 12, "none")
print("Standalone PDF client, job state, sensor JSON and supply command passed.")

history = {item["job_id"]: item for item in ipp.jobs("localhost:631")}
document = history[result["job_id"]]
assert document["state"] == "completed" and document["created"] > 0
assert document["format"] == "application/pdf", document
assert document["impressions"] == 1, document
assert history[report["job_id"]]["format"] == "application/vnd.cups-command"
print("IPP history distinguishes printed pages from status checks.")
