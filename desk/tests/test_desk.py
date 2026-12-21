"""Deterministic archive, polling and API tests. Never contact a real printer."""

import csv
import http.client
import io
import json
import plistlib
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import UUID
from zipfile import ZipFile

from desk import __main__ as cli
from desk import airprint, monitor, package, storage, web

DEPLOYMENT = {
    "AIRPRINT_RELAY_IP": "172.20.50.1",
    "AIRPRINT_PROFILE_ID": "test.example.desk.vpn",
}

NOW = 1797675367
PDF = {
    "job_id": 4,
    "state": "completed",
    "created": NOW,
    "impressions": 2,
    "format": "application/pdf",
}
SENSOR = {
    "connected": True,
    "state": "sleep",
    "observed_at": NOW,
    "toner_percent": 35,
    "usage": {"total": 123, "cartridge": {"model": "MLT-D111L"}},
}


class ArchiveCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "desk.sqlite"
        self.archive = storage.Archive(self.path, "Europe/Paris")

    def test_completion_updates_in_place_and_survives_queue_purge(self):
        uid = "urn:uuid:11111111-2222-3333-4444-555555555555"
        original = dict(PDF, uuid=uid, state="held", impressions=0)
        self.assertEqual(self.archive.save_jobs([original]), 1)
        self.assertEqual(self.archive.save_jobs([original]), 0)
        self.assertEqual(self.archive.stats("7d", NOW)["active"], 1)
        self.assertEqual(self.archive.save_jobs([dict(PDF, uuid=uid)]), 1)
        self.assertEqual(self.archive.save_jobs([]), 0)
        self.assertEqual(storage.Archive(self.path).jobs({})["total"], 1)
        self.assertEqual(self.archive.jobs({})["items"][0]["state"], "completed")
        self.assertNotIn(uid, json.dumps(self.archive.jobs({})))
        self.archive.save_jobs([dict(PDF, created=NOW + 1)])
        self.archive.save_jobs([PDF], "mac")
        self.assertEqual(self.archive.jobs({})["total"], 3)
        self.assertEqual(self.archive.jobs({"source": "mac"})["total"], 1)

    def test_disappearing_job_and_failed_batch(self):
        held = dict(PDF, state="processing", reasons=["none", "printing"])
        self.archive.save_jobs([held])
        with self.assertRaises(ValueError):
            self.archive.save_jobs([PDF, dict(PDF, job_id=True)])
        self.assertEqual(
            self.archive.jobs({"state": "active"})["items"][0]["reason"], "printing"
        )
        self.archive.save_jobs([])
        job = self.archive.jobs({"state": "issues"})["items"][0]
        self.assertEqual(job["state"], "unknown")
        self.assertIsNone(job["reason"])
        self.assertEqual(self.archive.stats("7d", NOW)["totals"]["pages"], 0)

    def test_tally_and_filters(self):
        self.archive.save_jobs(
            [
                dict(PDF, job_id=1, impressions=0, sheets=3),
                dict(PDF, job_id=2, state="aborted"),
                dict(PDF, job_id=3, state="canceled"),
                dict(PDF, format="application/vnd.cups-command", impressions=88),
            ]
        )
        self.assertEqual(
            self.archive.stats("12m", NOW)["totals"],
            {"jobs": 3, "pages": 3, "completed": 1, "failed": 1, "canceled": 1},
        )
        self.assertEqual(self.archive.jobs({"kind": "print", "q": "pdF"})["total"], 3)
        self.assertEqual(self.archive.jobs({"kind": "command", "q": "#4"})["total"], 1)
        self.assertEqual(self.archive.jobs({"q": "%' OR 1=1"})["total"], 0)
        for params in [
            {"page": "0"},
            {"kind": "all!"},
            {"q": "x" * 81},
            {"source": "' OR"},
        ]:
            with self.assertRaises(ValueError):
                self.archive.jobs(params)
        self.assertEqual(
            self.archive.jobs({"page": "2"}, limit=3)["items"][0]["job_id"], 1
        )

    def test_calendar_boundaries(self):
        zone = self.archive.zone
        for month, day, hours in [(3, 29, 23), (10, 25, 25)]:
            now = datetime(2026, month, day, 12, tzinfo=zone).timestamp()
            edges = storage.periods("7d", now, zone)
            self.assertEqual(len(edges), 8)
            self.assertEqual(
                edges[-1].timestamp() - edges[-2].timestamp(), hours * 3600
            )
        start = datetime(2026, 1, 1, tzinfo=zone)
        months = storage.periods("12m", start.timestamp(), zone)
        self.assertEqual(str(months[0].date()), "2025-02-01")
        self.assertEqual(str(months[-1].date()), "2026-02-01")
        self.archive.save_jobs([dict(PDF, created=int(start.timestamp()) - 1)])
        self.assertEqual(
            self.archive.stats("30d", start.timestamp())["bars"][-2]["pages"], 2
        )

    def test_privacy_and_stale_device(self):
        sensor = dict(
            SENSOR,
            device={"serial": "secret", "firmware": {"SPL": "5.93"}},
            usage={"total": 123, "cartridge": {"serial": "secret", "model": "black"}},
            settings={"current": {"password": "secret", "black_density": -2}},
        )
        self.archive.record(storage.clean_device(sensor, "mac"))
        self.archive.save_jobs(
            [dict(PDF, owner="secret", title="secret", format="=secret")]
        )
        self.assertEqual(self.archive.jobs({})["items"][0]["format"], "Document")
        with self.archive.open() as db:
            self.assertNotIn("secret", "\n".join(db.iterdump()))
        older = dict(SENSOR, observed_at=NOW - 30, toner_percent=80)
        self.archive.record(storage.clean_device(older, "pi"))
        self.archive.record(storage.clean_device(dict(SENSOR, connected=False), "pi"))
        partial = {"connected": True, "state": "ready", "observed_at": NOW + 100}
        reading = self.archive.record(storage.clean_device(partial, "pi"))
        self.assertEqual(reading["usage"]["total"], 123)
        self.assertEqual(reading["toner_percent_at"], NOW)
        self.assertEqual(reading["toner_percent"], 35)
        self.assertEqual(self.archive.last()["source"], "pi")

    def test_poller_independence_and_late_import(self):
        reader = monitor.Monitor(self.archive, "127.0.0.1:631")
        self.archive.record(storage.clean_device(SENSOR, "mac"))
        with (
            patch.object(monitor.ipp, "jobs") as jobs,
            patch.object(monitor.ipp, "remote_snapshot") as snapshot,
        ):
            jobs.side_effect = TimeoutError()
            snapshot.side_effect = ValueError()
            self.assertEqual(reader.sync(), 30)
            self.assertEqual(reader.view()["last"]["source"], "mac")
            jobs.side_effect = None
            jobs.return_value = [dict(PDF, state="processing")]
            self.assertEqual(reader.sync(), 4)
            self.assertEqual(reader.view()["contact"], "queue-only")
            jobs.side_effect = OSError()
            snapshot.side_effect = None
            snapshot.return_value = dict(SENSOR, observed_at=int(time.time()) + 1)
            self.assertEqual(reader.sync(), 15)
            self.assertEqual(reader.view()["contact"], "sensor-only")
            self.assertEqual(reader.view()["last"]["source"], "pi")
            self.assertEqual(self.archive.jobs({"state": "active"})["total"], 1)
            jobs.side_effect = None
            jobs.return_value = [PDF]
            snapshot.return_value["usb_jobs"] = {
                "occupied": 1,
                "slots": 15,
                "entries": [{"job_id": "private"}],
            }
            self.assertEqual(reader.sync(), 15)
            self.assertEqual(reader.view()["contact"], "online")
            self.assertEqual(reader.view()["sensor"]["usb_slots_used"], 1)
            self.assertNotIn("private", json.dumps(reader.view()))
            self.assertNotIn("usb_slots_used", self.archive.last())
            for value in (16, False, 0, "1"):
                snapshot.return_value["usb_jobs"]["occupied"] = value
                reader.sync()
                self.assertNotIn("usb_slots_used", reader.view()["sensor"])
            snapshot.return_value["usb_jobs"] = {
                "occupied": 0,
                "slots": 15,
                "entries": [],
            }
            reader.sync()
            self.assertEqual(reader.view()["sensor"]["usb_slots_used"], 0)
            snapshot.return_value = dict(SENSOR, connected=False)
            reader.sync()
            self.assertNotIn("usb_slots_used", reader.view()["sensor"])
            self.assertFalse(reader.view()["sensor"]["connected"])
            self.assertTrue(reader.view()["last"]["connected"])

    def test_resolver(self):
        with (
            patch.object(monitor, "AVAHI"),
            patch.object(monitor.socket, "socket") as ctor,
        ):
            sock = ctor.return_value.__enter__.return_value
            stream = sock.makefile.return_value.__enter__.return_value
            stream.readline.return_value = b"+ 2 0 lab-printer.local 172.20.50.40\n"
            self.assertEqual(
                monitor.resolve("lab-printer.local:631"), "172.20.50.40:631"
            )
            sock.sendall.assert_called_once_with(
                b"RESOLVE-HOSTNAME-IPV4 lab-printer.local\n"
            )
            for answer in (
                b"- offline",
                b"+ 2 0 lab-printer.local 8.8.8.8",
                b"+ 2 0 other.local 172.20.50.2",
                b"+ 2 0 lab-printer.local 127.0.0.1",
            ):
                stream.readline.return_value = answer
                with self.assertRaises(OSError):
                    monitor.resolve("lab-printer.local")

    def test_reproducible_artifact(self):
        first = self.root / "release.pyz"
        self.assertEqual(package.build(first), package.build(self.root / "second.pyz"))
        with ZipFile(first) as release:
            self.assertEqual(set(release.namelist()), {"__main__.py", *package.INCLUDE})
            self.assertFalse(
                any(
                    f.endswith((".yaml", ".sqlite", ".json", ".img"))
                    for f in release.namelist()
                )
            )
            self.assertIsNone(release.testzip())

    def test_profile_only_adds_one_airprint_destination(self):
        profile = plistlib.loads(airprint.profile(DEPLOYMENT).data)
        self.assertEqual(profile["PayloadType"], "Configuration")
        (payload,) = profile["PayloadContent"]
        self.assertEqual(payload["PayloadType"], "com.apple.airprint")
        self.assertEqual(
            payload["AirPrint"],
            [{"IPAddress": "172.20.50.1", "ResourcePath": "printers/M2026"}],
        )
        common = {
            "PayloadType",
            "PayloadIdentifier",
            "PayloadUUID",
            "PayloadVersion",
            "PayloadDisplayName",
        }
        self.assertEqual(
            set(profile), common | {"PayloadDescription", "PayloadContent"}
        )
        self.assertEqual(set(payload), common | {"AirPrint"})
        for item in (profile, payload):
            self.assertEqual(item["PayloadVersion"], 1)
            self.assertTrue(item["PayloadIdentifier"].startswith("test.example.desk."))
        self.assertNotEqual(UUID(profile["PayloadUUID"]), UUID(payload["PayloadUUID"]))

    def test_profile_is_optional_stable_and_rejects_bad_settings(self):
        self.assertIsNone(airprint.profile({}))
        self.assertEqual(str(storage.Archive(self.root / "utc.sqlite").zone), "UTC")
        for overrides in (
            [
                {"AIRPRINT_RELAY_IP": address}
                for address in (
                    "",
                    "127.0.0.1",
                    "localhost",
                    "1.1.1.1",
                    "::1",
                    "169.254.1.2",
                    "0.0.0.0",
                    "172.20.50.1:631",
                )
            ]
            + [
                {"AIRPRINT_PROFILE_ID": item}
                for item in ("", "x", "bad..id", "test.example\n<key>")
            ]
            + [
                {"AIRPRINT_PAYLOAD_UUID": "bad"},
                {"AIRPRINT_PAYLOAD_UUID": "bad", "AIRPRINT_PROFILE_UUID": "bad"},
                {"AIRPRINT_PAYLOAD_UUID": "1" * 32, "AIRPRINT_PROFILE_UUID": "1" * 32},
            ]
        ):
            with self.subTest(overrides), self.assertRaises(ValueError):
                airprint.profile(DEPLOYMENT | overrides)

        def ids(settings):
            doc = plistlib.loads(airprint.profile(settings).data)
            return (
                UUID(doc["PayloadUUID"]),
                UUID(doc["PayloadContent"][0]["PayloadUUID"]),
            )

        self.assertEqual(
            ids(DEPLOYMENT), ids(dict(DEPLOYMENT, AIRPRINT_RELAY_IP="172.20.50.9"))
        )
        self.assertNotEqual(
            ids(DEPLOYMENT),
            ids(dict(DEPLOYMENT, AIRPRINT_PROFILE_ID="test.example.other")),
        )
        self.assertEqual(
            ids(
                dict(
                    DEPLOYMENT,
                    AIRPRINT_PROFILE_UUID="1" * 32,
                    AIRPRINT_PAYLOAD_UUID="2" * 32,
                )
            ),
            (UUID("1" * 32), UUID("2" * 32)),
        )

    def test_mac_import_requires_an_explicit_queue(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("sys.argv", ["desk", "mac-jobs"]),
            patch("sys.stderr", io.StringIO()),
            patch("sys.stdout", io.StringIO()),
            patch.object(cli.ipp, "jobs", return_value=[]) as jobs,
        ):
            with self.assertRaises(SystemExit):
                cli.main()
            jobs.assert_not_called()
            with patch.dict("os.environ", MAC_PRINTER_QUEUE="Old_USB"):
                cli.main()
                jobs.assert_called_once_with("localhost:631", queue="/printers/Old_USB")
                with patch("sys.argv", ["desk", "mac-jobs", "--queue", "Lab"]):
                    cli.main()
                    jobs.assert_called_with("localhost:631", queue="/printers/Lab")

    def test_http_and_csv(self):
        self.archive.save_jobs([dict(PDF, job_id=i + 1) for i in range(1001)])
        reader = monitor.Monitor(self.archive, "127.0.0.1")
        server = web.Server(("127.0.0.1", 0), reader)
        self.addCleanup(server.server_close)
        thread = threading.Thread(
            target=server.serve_forever, args=(0.02,), daemon=True
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        def fetch(path, status=200, method="GET", headers=None):
            client = http.client.HTTPConnection(*server.server_address, timeout=4)
            try:
                client.request(method, path, headers=headers or {})
                reply = client.getresponse()
                self.assertEqual(reply.status, status)
                self.assertIn("no-store", reply.getheader("Cache-Control"))
                if status == 200 and path.startswith("/airprint.mobileconfig"):
                    self.assertEqual(
                        reply.getheader("Content-Type"),
                        "application/x-apple-aspen-config",
                    )
                self.assertIn(
                    "frame-ancestors 'none'", reply.getheader("Content-Security-Policy")
                )
                return reply.read()
            finally:
                client.close()

        for url in (*web.ROUTES, *("/" + name for name in web.ASSETS)):
            self.assertTrue(fetch(url))
        fetch("/airprint.mobileconfig", 404)
        self.assertIsNone(json.loads(fetch("/api/overview"))["airprint_relay"])
        server.profile = airprint.profile(DEPLOYMENT)
        self.assertEqual(
            json.loads(fetch("/api/overview"))["airprint_relay"], server.profile.address
        )
        self.assertEqual(fetch("/airprint.mobileconfig", method="HEAD"), b"")
        self.assertEqual(
            fetch(
                "/airprint.mobileconfig?host=example.org",
                headers={"Host": "example.org"},
            ),
            server.profile.data,
        )
        self.assertEqual(fetch("/", method="HEAD"), b"")
        self.assertEqual(json.loads(fetch("/api/overview"))["recent"]["total"], 1001)
        self.assertEqual(len(json.loads(fetch("/api/jobs"))["items"]), 20)
        csv_data = fetch("/api/jobs.csv?kind=print&page=2").decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(csv_data)))
        self.assertEqual(len(rows), 1002)
        self.assertEqual((rows[1][1], rows[-1][1]), ("1001", "1"))
        self.assertNotIn("uuid", csv_data)
        fetch("/../printer.sqlite", 404)
        fetch("/api/jobs?state=bad", 400)
        fetch("/api/overview?period=bad", 400)
        fetch("/api/refresh", 403, "POST")
        reader.last_run -= 121
        fetch("/healthz", 503)
        fetch("/api/refresh", 202, "POST", {"X-Print-Desk": "refresh"})
        self.assertTrue(reader.event.is_set())
