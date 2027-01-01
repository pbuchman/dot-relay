"""Start the real panel on loopback with fictional, temporary data."""

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

HOST = "127.0.0.1"
PORT = 8765
DEMO_TIME = int(datetime(2030, 3, 6, 17, 42, tzinfo=ZoneInfo("Europe/Warsaw")).timestamp())


def demo_environment(root: Path, port: int) -> dict[str, str]:
    root = root.resolve()
    for folder in ("config", "state"):
        (root / folder).mkdir(mode=0o700)
    return {
        "HOME": str(root),
        "PYTHONNOUSERSITE": "1",
        "DOT_RELAY_CONFIG_DIR": str(root / "config"),
        "DOT_RELAY_STATE_DIR": str(root / "state"),
        "DOT_RELAY_ORIGIN": f"http://{HOST}:{port}",
        "DOT_RELAY_DEMO": "1",
        "DOT_RELAY_DEMO_NOW": str(DEMO_TIME),
    }


def _seed_netdata(database):
    from app import signals

    noon = DEMO_TIME - (5 * 60 + 42) * 60
    disk = dict(name="disk_usage", chart="demo.disk", status="WARNING",
                summary="Dysk zajęty w 87%", changed_at=noon - 26880)
    link = dict(name="database_offline", chart="demo.db", status="WARNING",
                summary="Brak połączenia z bazą", changed_at=noon - 23000)
    backup = dict(name="backup_failed", chart="demo.archive", status="CRITICAL",
                  summary="Kopia zapasowa nie powiodła się", changed_at=noon - 6120)
    sync = dict(name="sync_delayed", chart="demo.calendar", status="WARNING",
                summary="Synchronizacja opóźniona o 24 min", changed_at=noon - 540)
    with database.connection(write=True) as db:
        db.execute("""UPDATE modules SET enabled=1,enabled_at=?,baseline_at=?,
                      last_check_at=?,last_success_at=? WHERE slug='netdata'""",
                   (noon - 43200, noon - 43200, noon, noon))
        for at, items in [(noon - 43200, []), (noon - 21600, [disk, link]), (noon, [backup, disk, sync])]:
            run = db.execute("""INSERT INTO runs (slug,started_at,finished_at,status,count,new_count)
                              VALUES ('netdata',?,?,'ok',?,?)""",
                             (at, at, len(items), bool(items))).lastrowid
            signals.record_digest(db, run, items, at, "demo")
            db.execute("""UPDATE signals SET status='accepted',attempts=1,due_at=NULL,delivery_at=?
                          WHERE slug='netdata' AND status='pending'""", (at + 1,))


def _seed(database):
    database.init()
    _seed_netdata(database)
    database.save_settings(
        "tibo",
        enabled=True,
        interval_minutes=5,
        fast_start="16:00",
        fast_end="20:00",
        fast_interval_minutes=2,
    )
    with database.connection(write=True) as db:
        db.execute("UPDATE scheduler SET last_tick_at=?", (DEMO_TIME,))
        db.execute(
            """UPDATE modules
               SET enabled_at=?, last_check_at=?, last_success_at=?, baseline_at=?
               WHERE slug='tibo'""",
            (DEMO_TIME - 86400, DEMO_TIME - 60, DEMO_TIME - 60, DEMO_TIME - 86400),
        )
        db.executemany(
            """INSERT INTO runs (slug, started_at, finished_at, status, error, count, new_count)
               VALUES ('tibo', ?, ?, ?, ?, ?, ?)""",
            (
                (DEMO_TIME - 660, DEMO_TIME - 658, "ok", None, 10, 0),
                (DEMO_TIME - 540, DEMO_TIME - 538, "ok", None, 10, 1),
                (DEMO_TIME - 300, DEMO_TIME - 296, "error", "timeout", 0, 0),
                (DEMO_TIME - 60, DEMO_TIME - 58, "ok", None, 11, 1),
            ),
        )
        records = (
            (
                "101", "Nowy widok historii użycia w Codex",
                "Przykładowa zapowiedź stopniowego udostępniania widoku historii użycia.",
                DEMO_TIME - 540, "NEW", "accepted", 1, None, DEMO_TIME - 539,
            ),
            (
                "102", "Zapowiedziana zmiana limitu",
                "Przykładowa zapowiedź zmiany w przyszłym tygodniu. Stan konta pozostaje nieznany.",
                DEMO_TIME - 60, "NEW", "pending", 0, DEMO_TIME + 60, None,
            ),
        )
        for source_id, title, body, created, action, status, attempts, due, delivery in records:
            published = datetime.fromtimestamp(created, ZoneInfo("UTC")).isoformat()
            db.execute(
                """INSERT INTO signals
                   (slug, source_id, title, body, url, published_at, created_at, action, status,
                    version, attempts, due_at, delivery_at)
                   VALUES ('tibo', ?, ?, ?, ?, ?, ?, ?, ?, 'demo', ?, ?, ?)""",
                (
                    source_id, title, body, f"https://example.invalid/posts/{source_id}",
                    published, created, action, status, attempts, due, delivery,
                ),
            )


def create_demo_app():
    if os.environ.get("DOT_RELAY_DEMO") != "1":
        raise RuntimeError("Start the demo with python -m scripts.demo")
    from app import config, database, delivery

    root = Path.home().resolve()
    for name, path in (("config", config.CONFIG_DIR), ("state", config.STATE_DIR)):
        if path != root / name or path.resolve() != path or any(path.iterdir()):
            raise RuntimeError("The demo requires fresh isolated directories")

    database.now = lambda: DEMO_TIME
    delivery.status = lambda: {
        "configured": True,
        "connected": True,
        "enabled": True,
        "tested": True,
        "sender": "demo@example.invalid",
        "recipient": "demo@dotmail.invalid",
        "version": "demo",
        "error": "",
    }
    _seed(database)

    from app.main import app

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535")
    with TemporaryDirectory(prefix="dot-relay-demo-") as directory:
        env = demo_environment(Path(directory), args.port)
        try:
            server = subprocess.run(
                [
                    sys.executable, "-m", "uvicorn", "scripts.demo:create_demo_app",
                    "--factory", "--host", HOST, "--port", str(args.port), "--no-proxy-headers",
                ],
                env=env,
                check=False,
            )
        except KeyboardInterrupt:
            return 130
        return server.returncode


if __name__ == "__main__":
    raise SystemExit(main())
