"""Keep a local, content-free record of the printer and its CUPS jobs."""

import itertools
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from driver.ipp import STATES

ACTIVE = ("pending", "held", "processing", "stopped")
FORMATS = {
    "application/vnd.cups-command": "Command",
    "application/vnd.cups-raw": "Raw",
    "application/pdf": "PDF",
    "application/postscript": "PostScript",
    "image/pwg-raster": "PWG Raster",
    "image/urf": "Apple Raster",
    "image/jpeg": "JPEG",
    "image/png": "PNG",
    "image/tiff": "TIFF",
    "image/gif": "GIF",
    "text/plain": "Text",
}
COLUMNS = "source,job_id,created,started,finished,state,pages,kib,format,reason"
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    uid TEXT NOT NULL, source TEXT NOT NULL, job_id INTEGER NOT NULL,
    created INTEGER NOT NULL, started INTEGER, finished INTEGER,
    state TEXT NOT NULL, pages INTEGER, kib INTEGER, format TEXT NOT NULL,
    reason TEXT,
    PRIMARY KEY (source,uid)
);
CREATE INDEX IF NOT EXISTS recent ON jobs(created DESC, job_id DESC);
CREATE TABLE IF NOT EXISTS snapshot (
    id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL
);
"""
UPSERT = f"""
INSERT INTO jobs(uid,{COLUMNS}) VALUES(?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(source,uid) DO UPDATE SET
    state=excluded.state, started=excluded.started, finished=excluded.finished,
    pages=excluded.pages, kib=excluded.kib, format=excluded.format,
    reason=excluded.reason
WHERE (state,started,finished,pages,kib,format,reason)
IS NOT (excluded.state,excluded.started,excluded.finished,excluded.pages,
    excluded.kib,excluded.format,excluded.reason)
"""


def integer(value, *, minimum=0, maximum=2**32 - 1):
    return value if type(value) is int and minimum <= value <= maximum else None


def label(value):
    if isinstance(value, str) and value.isprintable():
        return value[:96]
    return None


def pick(obj, keys, convert=label):
    if not isinstance(obj, dict):
        return {}
    return {k: v for k in keys.split() if (v := convert(obj.get(k))) is not None}


def clean_device(raw, source):
    """Project onto a fixed schema. Never archive arbitrary printer XML or IDs."""
    if not isinstance(raw, dict) or source not in ("mac", "pi"):
        raise ValueError("Invalid snapshot")
    seen = integer(raw.get("observed_at"), minimum=1)
    if (
        not seen
        or not isinstance(raw.get("state"), str)
        or not any(raw.get("connected") is v for v in [True, False, None])
    ):
        raise ValueError("Invalid status")
    result = {
        "source": source,
        "observed_at": seen,
        "connected": raw.get("connected"),
        "state": label(raw["state"]) or "unknown",
        "toner_percent": integer(raw.get("toner_percent"), maximum=100),
        "diagnostics_timeout": raw.get("diagnostics_timeout") is True,
        **pick(raw, "message reason service_code"),
    }
    usage = raw.get("usage")
    if isinstance(usage, dict):
        result["usage"] = {
            **pick(usage, "total prints reports", integer),
            **pick(usage, "installed region"),
        }
        cartridge = usage.get("cartridge")
        if isinstance(cartridge, dict):
            cart = {
                **pick(cartridge, "model installed vendor"),
                **pick(cartridge, "capacity impressions used_dot_percent", integer),
            }
            coverage = cartridge.get("average_coverage_percent")
            if type(coverage) in (float, int) and 0 <= coverage <= 100:
                cart["average_coverage_percent"] = coverage
            result["usage"]["cartridge"] = cart
        parts = usage.get("maintenance")
        if isinstance(parts, dict):
            result["usage"]["maintenance"] = {
                name: pick(parts[name], "impressions rated_life", integer)
                for name in ("fuser", "transfer_roller", "pickup_roller")
                if name in parts
            }
    settings = raw.get("settings")
    if isinstance(settings, dict):
        values = settings.get("current")
        if isinstance(values, dict):
            result["settings"] = {
                **pick(
                    values,
                    "sleep_minutes power_off_minutes job_timeout_seconds toner_alert_percent black_density top_margin_mm left_margin_mm",
                    lambda v: integer(v, minimum=-20, maximum=3600),
                ),
                **pick(
                    values,
                    "auto_power_off toner_alert",
                    lambda v: v if type(v) is bool else None,
                ),
                **pick(values, "altitude"),
            }
        controls = settings.get("maintenance")
        if isinstance(controls, dict) and isinstance(
            controls.get("cleaning_controls"), list
        ):
            result["cleaning_available"] = bool(controls["cleaning_controls"])
    if isinstance(raw.get("device"), dict):
        result["firmware"] = pick(raw["device"].get("firmware"), "Main Engine SPL")
    if isinstance(raw.get("link"), dict):
        result["link"] = pick(
            raw["link"], "speed_mbps input_packet_bytes output_packet_bytes", integer
        )
    return result


def job_row(job, source):
    if source not in ("pi", "mac") or not isinstance(job, dict):
        raise ValueError("Invalid job")
    job_id = integer(job.get("job_id"), minimum=1)
    created = integer(job.get("created"), minimum=1)
    state = job.get("state")
    if not job_id or not created or state not in (*STATES.values(), "unknown"):
        raise ValueError("Invalid job information")
    uid = job.get("uuid")
    if not isinstance(uid, str) or not re.fullmatch(r"urn:uuid:[a-f0-9A-F-]{36}", uid):
        uid = f"{job_id}-{created}"
    kind = FORMATS.get(job.get("format"), "Document")
    pages = integer(job.get("impressions"))
    if not pages:
        pages = integer(job.get("sheets")) or pages
    reasons = job.get("reasons") or []
    reason = (
        next(
            (
                v
                for v in reasons
                if isinstance(v, str)
                and re.fullmatch("[a-z][a-z0-9-]{0,62}", v)
                and v != "none"
            ),
            None,
        )
        if state not in ("completed", "canceled")
        else None
    )
    return (
        uid,
        source,
        job_id,
        created,
        integer(job.get("started"), minimum=1),
        integer(job.get("finished"), minimum=1),
        state,
        pages,
        integer(job.get("kib")),
        kind,
        reason,
    )


def periods(period, now, zone):
    """Calendar boundaries in the home time zone, including 23/25 hour days."""
    today = datetime.fromtimestamp(now, zone).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    if period in ("7d", "30d"):
        count = int(period[:-1])
        return [today + timedelta(days=i) for i in range(1 - count, 2)]
    if period == "12m":
        month = today.year * 12 + today.month - 1
        return [
            today.replace(year=m // 12, month=m % 12 + 1, day=1)
            for m in range(month - 11, month + 2)
        ]
    raise ValueError("Invalid period")


class Archive:
    def __init__(self, path, timezone="Europe/Paris"):
        self.path = path
        self.zone = ZoneInfo(timezone)
        with self.open() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def open(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_jobs(self, jobs, source="pi"):
        rows = [job_row(job, source) for job in jobs]
        with self.open() as db:
            db.executemany(UPSERT, rows)
            # If a whole queue has been replaced, an old in-flight job must
            # never be reported as completed just because CUPS dropped it.
            if source == "pi":
                present = {row[0] for row in rows}
                active = db.execute(
                    "SELECT uid FROM jobs WHERE source='pi' AND state IN (?,?,?,?)",
                    ACTIVE,
                ).fetchall()
                db.executemany(
                    "UPDATE jobs SET state='unknown',reason=NULL WHERE source='pi' AND uid=?",
                    [(r[0],) for r in active if r[0] not in present],
                )
            return db.total_changes

    def last(self):
        with self.open() as db:
            row = db.execute("SELECT payload FROM snapshot WHERE id=1").fetchone()
            return json.loads(row[0]) if row else {}

    def record(self, reading):
        """Refresh only available sections. Avoid writing every poll to the SD card."""
        if not reading["connected"]:
            return self.last()
        old = self.last()
        stamp = reading["observed_at"]
        if stamp < old.get("observed_at", 0):
            return old
        entry = {**old, **{k: v for k, v in reading.items() if v is not None}}
        for field in ("message", "reason", "service_code"):
            if field not in reading:
                entry.pop(field, None)
        for key in ("usage", "toner_percent"):
            if reading.get(key) is not None:
                entry[key + "_at"] = stamp
        timestamps = ("observed_at", "usage_at", "toner_percent_at")
        if stamp - old.get("observed_at", 0) >= 600 or any(
            old.get(k) != entry.get(k)
            for k in old.keys() | entry.keys()
            if k not in timestamps
        ):
            with self.open() as db:
                db.execute(
                    "INSERT OR REPLACE INTO snapshot(id,payload) VALUES(1,?)",
                    (json.dumps(entry, allow_nan=False),),
                )
        return entry

    def jobs(self, params, limit=20):
        where = []
        args = []
        for field, allowed in (
            ("source", ("pi", "mac")),
            ("state", (*STATES.values(), "unknown", "active", "issues")),
            ("kind", ("print", "command")),
        ):
            value = params.get(field, "all")
            if value == "all":
                continue
            if value not in allowed:
                raise ValueError("Invalid filter")
            if field == "kind":
                where.append(
                    "format='Command'" if value == "command" else "format!='Command'"
                )
            elif value == "active":
                where.append("state IN (?,?,?,?)")
                args.extend(ACTIVE)
            elif value == "issues":
                where.append("state IN ('aborted','stopped','unknown')")
            else:
                where.append(field + "=?")
                args.append(value)
        query = params.get("q", "").strip().lstrip("#").lower()
        if query:
            if len(query) > 80:
                raise ValueError("Search too long")
            where.append(
                "instr(lower(job_id || ' ' || format || ' ' || source || ' ' || state), ?) > 0"
            )
            args.append(query)
        page = int(params.get("page", "1"))
        if not 1 <= page <= 1000000:
            raise ValueError("Invalid page")
        sql = " FROM jobs" + (" WHERE " + " AND ".join(where) if where else "")
        with self.open() as db:
            db.execute("BEGIN")
            count = db.execute("SELECT count(*)" + sql, args).fetchone()[0]
            rows = db.execute(
                "SELECT "
                + COLUMNS
                + sql
                + " ORDER BY created DESC,job_id DESC,source,uid LIMIT ? OFFSET ?",
                [*args, limit, (page - 1) * limit],
            )
            return {
                "total": count,
                "page": page,
                "limit": limit,
                "items": [dict(r) for r in rows],
            }

    def iso(self, stamp):
        return datetime.fromtimestamp(stamp, self.zone).isoformat() if stamp else ""

    def stats(self, period, now):
        boundaries = periods(period, now, self.zone)
        bars = []
        with self.open() as db:
            db.execute("BEGIN")
            for start, end in itertools.pairwise(boundaries):
                row = db.execute(
                    """
                    SELECT count(*) AS jobs,
                      count(*) FILTER(WHERE state='completed') AS completed,
                      count(*) FILTER(WHERE state='aborted') AS failed,
                      count(*) FILTER(WHERE state='canceled') AS canceled,
                      coalesce(sum(pages) FILTER(WHERE state='completed'),0) AS pages
                    FROM jobs WHERE format!='Command' AND created>=? AND created<?
                """,
                    (int(start.timestamp()), int(end.timestamp())),
                ).fetchone()
                bars.append({"date": start.date().isoformat(), **dict(row)})
            active = db.execute(
                "SELECT count(*) FROM jobs WHERE source='pi' AND format!='Command' AND state IN (?,?,?,?)",
                ACTIVE,
            ).fetchone()[0]
            first = db.execute(
                "SELECT min(created) FROM jobs WHERE format!='Command'"
            ).fetchone()[0]
        return {
            "period": period,
            "bars": bars,
            "active": active,
            "first": first,
            "totals": {
                key: sum(bar[key] for bar in bars)
                for key in ("jobs", "pages", "completed", "failed", "canceled")
            },
        }
