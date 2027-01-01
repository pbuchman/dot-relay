"""Private persistent state. All scheduling timestamps are UTC Unix seconds."""

import argparse
import math
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from app import config
from app.modules import MODULES

ZONE = ZoneInfo("Europe/Warsaw")
SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduler (
    id INTEGER PRIMARY KEY CHECK(id=1), last_tick_at INTEGER
);
CREATE TABLE IF NOT EXISTS modules (
    slug TEXT PRIMARY KEY, url TEXT NOT NULL, enabled INTEGER NOT NULL, enabled_at INTEGER,
    interval_minutes INTEGER NOT NULL DEFAULT 5,
    fast_start TEXT NOT NULL DEFAULT '', fast_end TEXT NOT NULL DEFAULT '',
    fast_start2 TEXT NOT NULL DEFAULT '', fast_end2 TEXT NOT NULL DEFAULT '',
    fast_interval_minutes INTEGER NOT NULL DEFAULT 1,
    last_check_at INTEGER, last_success_at INTEGER, manual_at INTEGER,
    retry_after_at INTEGER, last_error TEXT, baseline_at INTEGER,
    failures INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, slug TEXT NOT NULL REFERENCES modules(slug),
    started_at INTEGER NOT NULL, finished_at INTEGER, status TEXT NOT NULL,
    error TEXT, count INTEGER DEFAULT 0, new_count INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS runs_by_module ON runs(slug, id);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY, slug TEXT NOT NULL REFERENCES modules(slug),
    source_id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    url TEXT NOT NULL, published_at TEXT NOT NULL, created_at INTEGER NOT NULL,
    action TEXT NOT NULL, status TEXT NOT NULL, version TEXT,
    attempts INTEGER NOT NULL DEFAULT 0, due_at INTEGER,
    delivery_at INTEGER, error TEXT
);
CREATE INDEX IF NOT EXISTS revisions ON signals(slug, source_id, id);
CREATE INDEX IF NOT EXISTS outbox ON signals(status, due_at);
"""


def request_time():
    return time.time()


def now():
    return int(request_time())


@contextmanager
def connection(*, write=False, create=False):
    path = config.STATE_DIR / "relay.sqlite3"
    mode = "rwc" if create else "rw" if write else "ro"
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION and not (create and version == 0):
                raise RuntimeError("unsupported schema version")
            yield db
    finally:
        db.close()


def init():
    config.STATE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connection(write=True, create=True) as db:
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            # executescript would commit the open transaction before running DDL.
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        db.execute("INSERT OR IGNORE INTO scheduler(id) VALUES(1)")
        for slug, module in MODULES.items():
            db.execute(
                "INSERT OR IGNORE INTO modules(slug, url, enabled, enabled_at, interval_minutes) "
                "VALUES(?, ?, ?, ?, ?)",
                (slug, module.URL, slug == "tibo", now() if slug == "tibo" else None,
                 360 if slug == "netdata" else 5),
            )
    (config.STATE_DIR / "relay.sqlite3").chmod(0o600)


def _windows(row):
    return [(row[f"fast_start{i}"], row[f"fast_end{i}"]) for i in ("", "2") if row[f"fast_start{i}"]]


def _in_window(ts, windows):
    local = datetime.fromtimestamp(ts, ZONE).strftime("%H:%M")
    return any((start <= local < end if start < end else local >= start or local < end)
               for start, end in windows)


# Keep the latest request's fractional timestamp in the existing run record.
# The modules table retains integer schedule timestamps for older releases.
_MODULES_SQL = """
    SELECT m.*, (SELECT started_at FROM runs WHERE slug=m.slug ORDER BY id DESC LIMIT 1)
        AS request_started_at FROM modules m
"""


def module_row(db, slug):
    return db.execute(_MODULES_SQL + " WHERE m.slug=?", (slug,)).fetchone()


def next_check(row, current):
    if not row["enabled"]:
        return None
    last = row["last_check_at"]
    floor = max(row["retry_after_at"] or 0, last + 60 if last is not None else 0)
    request = row["request_started_at"] if "request_started_at" in row.keys() else None
    earliest = max(floor, request + 60) if request is not None else floor
    if row["manual_at"] is not None or last is None:
        return max(earliest, row["manual_at"] if row["manual_at"] is not None else current)
    normal = max(floor, last + 60 * row["interval_minutes"])
    windows = _windows(row)
    if windows:
        # Scan actual UTC minutes so a missing or repeated Warsaw hour works.
        first = max(floor, last + 60 * row["fast_interval_minutes"])
        for ts in range(first, normal, 60):
            if _in_window(ts, windows):
                return max(earliest, ts)
    return max(earliest, normal)


def _module(row):
    data = dict(row)
    data["enabled"] = bool(data["enabled"])
    due = next_check(data, now())
    data["next_check_at"] = math.ceil(due) if due is not None else None
    data.pop("request_started_at")
    return data


def get_status():
    with connection() as db:
        return {
            "last_tick_at": db.execute("SELECT last_tick_at FROM scheduler").fetchone()[0],
            "modules": [_module(row) for row in db.execute(_MODULES_SQL + " ORDER BY m.slug='tibo' DESC,m.slug")
                        if row["slug"] in MODULES],
            "deliveries": dict(db.execute(
                "SELECT status, count(*) FROM signals WHERE action != 'BASELINE' GROUP BY status"
            )),
            "recent_deliveries": dict(db.execute(
                "SELECT status, count(*) FROM signals WHERE action != 'BASELINE' "
                "AND coalesce(delivery_at, created_at)>=? GROUP BY status", (now() - 86400,)
            )),
            "oldest_pending_at": db.execute(
                "SELECT min(created_at) FROM signals WHERE status IN ('pending', 'inflight')"
            ).fetchone()[0],
        }


def get_module(slug):
    with connection() as db:
        row = module_row(db, slug)
        if row is None or slug not in MODULES:
            raise KeyError(slug)
        return _module(row)


def save_settings(slug, *, enabled, interval_minutes, fast_start="", fast_end="",
                  fast_interval_minutes=1, fast_start2="", fast_end2="", url=None):
    if (type(enabled) is not bool or type(interval_minutes) is not int
            or type(fast_interval_minutes) is not int
            or not 1 <= fast_interval_minutes <= interval_minutes <= 1440):
        raise ValueError("invalid interval")
    if slug == "netdata" and (fast_interval_minutes != 1 or any(
            (fast_start, fast_end, fast_start2, fast_end2))):
        raise ValueError("Netdata only supports one interval")
    for start, end in [(fast_start, fast_end), (fast_start2, fast_end2)]:
        if start == end == "":
            continue
        if start == end or not all(isinstance(t, str) and re.fullmatch(
                r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t) for t in (start, end)):
            raise ValueError("invalid window")
    if url is not None and not MODULES[slug].validate_url(url):
        raise ValueError("invalid URL")
    with connection(write=True) as db:
        _set_enabled(db, slug, enabled)
        db.execute("""
            UPDATE modules SET interval_minutes=?, fast_start=?, fast_end=?,
                fast_start2=?, fast_end2=?, fast_interval_minutes=?, url=coalesce(?,url)
            WHERE slug=?
            """, (interval_minutes, fast_start, fast_end, fast_start2, fast_end2,
                  fast_interval_minutes, url, slug))


def _set_enabled(db, slug, enabled):
    if type(enabled) is not bool:
        raise ValueError("invalid state")
    result = db.execute("""
        UPDATE modules SET enabled_at=CASE WHEN ? THEN coalesce(enabled_at, ?) END,
            enabled=?, manual_at=CASE WHEN ? THEN manual_at END WHERE slug=?
        """, (enabled, now(), enabled, enabled, slug))
    if not result.rowcount:
        raise KeyError(slug)
    if not enabled:
        db.execute("""UPDATE signals SET status='skipped', error='paused'
                      WHERE slug=? AND status='pending'""", (slug,))


def toggle(slug, enabled):
    with connection(write=True) as db:
        _set_enabled(db, slug, enabled)


def check_now(slug):
    with connection(write=True) as db:
        if not db.execute("UPDATE modules SET manual_at=? WHERE slug=? AND enabled=1",
                          (now(), slug)).rowcount:
            raise ValueError("module unavailable")


def recent_runs(slug, limit=20):
    with connection() as db:
        return [dict(row, started_at=int(row["started_at"])) for row in db.execute(
            "SELECT * FROM runs WHERE slug=? ORDER BY id DESC LIMIT ?", (slug, limit))]


def recent_signals(slug, limit=20):
    with connection() as db:
        return [dict(row) for row in db.execute("""
            SELECT id,slug,source_id,title,body,url,published_at,created_at,status,delivery_at,
                   error,action,attempts FROM signals WHERE slug=? AND action != 'BASELINE'
            ORDER BY id DESC LIMIT ?""", (slug, limit))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init"])
    parser.parse_args()
    init()
