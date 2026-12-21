"""Optional browser regression. Only serves an ephemeral localhost database."""

import csv
import os
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from desk.airprint import profile
from desk.monitor import Monitor
from desk.storage import Archive, clean_device
from desk.web import Server


def exercise(page, base):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.goto(base)
    el = page.locator
    expect(el("#state")).to_have_text("Sleeping")
    expect(el("#level")).to_have_text("42%")
    expect(el("#impressions")).to_have_text("1,234")
    expect(el("#recent tbody tr")).to_have_count(5)
    expect(el("#active tbody tr")).to_have_count(1)
    for period, bars in (("7d", 7), ("30d", 30), ("12m", 12)):
        el(f'button[data-period="{period}"]').click()
        expect(el(".column")).to_have_count(bars)
        expect(el(f'button[data-period="{period}"]')).to_have_attribute(
            "aria-pressed", "true"
        )
    el("#measure").select_option("jobs")
    el(".column").last.focus()
    expect(el(".column").last.locator(".tooltip")).to_be_visible()
    el("#refresh").click()
    expect(el("#toast")).to_be_visible()
    el("#recent button.file").first.click()
    expect(el("#detail")).to_be_visible()
    expect(el("#job-description")).to_contain_text("Pages reported")
    page.keyboard.press("Escape")
    expect(el("#detail")).not_to_be_visible()
    el("#queue a").click()
    expect(el("#showing")).to_have_text("1–1 of 1")
    el("#clear").click()
    expect(el("#showing")).to_have_text("1–20 of 25")
    el("#next").click()
    expect(el("#showing")).to_have_text("21–25 of 25")
    page.reload()
    expect(el("#showing")).to_have_text("21–25 of 25")
    el("#prev").click()
    expect(el("#showing")).to_have_text("1–20 of 25")
    el("[name=source]").select_option("mac")
    expect(el("#showing")).to_have_text("1–1 of 1")
    el("[name=kind]").select_option("command")
    expect(el("#results")).to_contain_text("No matching jobs")
    el("#clear").click()
    el("[name=kind]").select_option("command")
    expect(el("#showing")).to_have_text("1–1 of 1")
    el("#results button.file").first.click()
    expect(el("#job-description")).to_contain_text("excluded from print totals")
    el("#close").click()
    el("#clear").click()
    el("#q").fill("#22")
    expect(el("#showing")).to_have_text("1–1 of 1")
    with page.expect_download() as downloading:
        el("#export").click()
    download = downloading.value
    with download.path().open(encoding="utf-8-sig") as file:
        records = list(csv.DictReader(file))
    assert len(records) == 1 and records[0]["Job"] == "22"
    el("#q").fill("no match")
    expect(el("#results")).to_contain_text("No matching jobs")
    el("#clear").click()
    expect(el("#showing")).to_have_text("1–20 of 25")
    el('nav a[href="/device"]').click()
    expect(el("#device-list")).to_contain_text("lab-printer.local")
    expect(el("#device-list")).to_contain_text("0 of 15")
    expect(el("#device-list")).to_contain_text("1.00.00")
    expect(el("#cartridge-list")).to_contain_text("42%")
    expect(el("#parts progress")).to_have_count(1)
    expect(el("#device-status")).to_have_text("Sleeping")
    expect(el("#airprint a")).to_have_attribute("href", "/airprint.mobileconfig")
    expect(el("#airprint")).to_be_visible()
    expect(el("#airprint")).to_contain_text("172.20.50.1")
    expect(el("#device img")).to_have_count(0)  # injected markup must stay text
    for route in ["/device", "/jobs", "/"]:
        page.goto(base + route)
        expect(el("#zone")).to_have_text("Europe/Paris")
        expect(el("#error")).to_be_hidden()
        page.evaluate("document.fonts.ready")
        for width in (320, 375, 700, 900, 1100, 1360):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.documentElement.scrollWidth") <= width, (
                route,
                width,
            )
    assert not errors, errors


def main():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        archive = Archive(Path(tmp) / "test.sqlite", "Europe/Paris")
        now = int(time.time())
        job = {
            "job_id": 1,
            "state": "completed",
            "created": now - 100,
            "impressions": 2,
            "format": "application/pdf",
        }
        archive.save_jobs([job], "mac")
        archive.save_jobs(
            [
                dict(
                    job,
                    job_id=i,
                    created=now - i,
                    state="held" if i == 1 else "completed",
                    format="application/vnd.cups-command"
                    if i == 23
                    else "application/pdf",
                )
                for i in range(1, 25)
            ]
        )
        sample = clean_device(
            {
                "connected": True,
                "state": "sleep",
                "observed_at": now,
                "toner_percent": 42,
                "device": {"firmware": {"Engine": "1.00.00"}},
                "usage": {
                    "total": 1234,
                    "cartridge": {"model": "<img src=x>"},
                    "maintenance": {
                        "fuser": {"impressions": 1234, "rated_life": 30000}
                    },
                },
            },
            "pi",
        )
        reader = Monitor(archive, "lab-printer.local")
        reader.report.update(
            sensor=dict(sample, usb_slots_used=0),
            last=archive.record(sample),
            contact="online",
            queue_online=True,
        )
        relay = profile(
            {
                "AIRPRINT_RELAY_IP": "172.20.50.1",
                "AIRPRINT_PROFILE_ID": "test.example.desk",
            }
        )
        with Server(("127.0.0.1", 0), reader, relay) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_BIN"))
                for width in (1360, 390):
                    page = browser.new_page(
                        viewport={"width": width, "height": 920}, locale="en-GB"
                    )
                    exercise(page, f"http://127.0.0.1:{server.server_port}")
                    page.close()
                server.profile = None
                page = browser.new_page()
                page.goto(f"http://127.0.0.1:{server.server_port}/device")
                expect(page.locator("#zone")).to_have_text("Europe/Paris")
                expect(page.locator("#airprint")).to_be_hidden()
                page.close()
                browser.close()
            finally:
                server.shutdown()
                thread.join()
    print(
        "Desktop and phone checks passed for charts, queue, job details, filters, pagination, CSV and device status."
    )


if __name__ == "__main__":
    main()
