"""One systemd timer tick. The worker lock covers polling and mail submission."""

import fcntl
import math
import signal
import time
from contextlib import contextmanager
from time import sleep

from app import config, database, signals
from app.modules import MODULES

SOURCE_TIMEOUT = 15
TICK_BUDGET = 48
TIMER_TOLERANCE = 2


class _Expired(BaseException):
    """Interrupt even a module's broad exception handler."""


@contextmanager
def _deadline(seconds):
    def expire(*_):
        raise _Expired()

    previous = signal.signal(signal.SIGALRM, expire)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _poll(slug, module, timeout):
    # A timer tick can arrive just before the target. Never hold a SQLite
    # transaction while sleeping, and re-read settings before claiming work.
    with database.connection() as db:
        due = database.next_check(database.module_row(db, slug), database.request_time())
    if due is None:
        return
    delay = due - database.request_time()
    if delay > TIMER_TOLERANCE or delay >= timeout:
        return
    if delay > 0:
        sleep(delay)
        timeout -= delay
    with database.connection(write=True) as db:
        row = database.module_row(db, slug)
        current = database.request_time()
        due = database.next_check(row, current)
        if due is None or due > current:
            return
        started = int(current)
        run = db.execute("""
            INSERT INTO runs(slug,started_at,status) VALUES(?,?,'running')
        """, (slug, started)).lastrowid
        db.execute("""
            UPDATE modules SET last_check_at=?,manual_at=NULL WHERE slug=?
        """, (started, slug))
    request_started = database.request_time()

    def before_request():
        nonlocal request_started
        request_started = database.request_time()

    try:
        with _deadline(timeout):
            items = module.collect(dict(row, before_request=before_request))
        version = signals.mail_version()
        done = database.now()
        with database.connection(write=True) as db:
            db.execute("UPDATE runs SET started_at=? WHERE id=?", (request_started, run))
            active = db.execute("SELECT enabled,url FROM modules WHERE slug=?", (slug,)).fetchone()
            if not active["enabled"] or active["url"] != row["url"]:
                db.execute("""
                    UPDATE runs SET finished_at=?,status='skipped',error='settings_changed'
                    WHERE id=?
                """, (done, run))
                return
            if slug == "netdata":
                new = signals.record_digest(db, run, items, done, version)
            else:
                new = signals.record(db, slug, items, done, row["baseline_at"] is None, version)
            db.execute("""
                UPDATE runs SET finished_at=?,status='ok',count=?,new_count=? WHERE id=?
            """, (done, len(items), new, run))
            db.execute("""
                UPDATE modules SET last_success_at=?,baseline_at=coalesce(baseline_at,?),
                    last_error=NULL,failures=0,retry_after_at=NULL WHERE slug=?
            """, (done, done, slug))
    except (_Expired, Exception) as exc:
        done = database.now()
        retry = getattr(exc, "retry_after", None)
        until = min(math.ceil(database.request_time()) + retry, 253402214400) if type(retry) is int and retry > 0 else None
        error = "source_error"
        if isinstance(exc, _Expired):
            error = "timeout"
        elif until:
            error = "retry_after"
        elif isinstance(exc, getattr(module, "StaleFeedError", ())):
            error = "stale"
        with database.connection(write=True) as db:
            db.execute("""
                UPDATE runs SET started_at=?,finished_at=?,status='error',error=? WHERE id=?
            """, (request_started, done, error, run))
            db.execute("""
                UPDATE modules SET last_error=?,failures=failures+1,retry_after_at=? WHERE slug=?
            """, (error, until, slug))


def _recover():
    # The worker lock proves no previous worker is still making a submission.
    with database.connection(write=True) as db:
        db.execute("""
            UPDATE signals SET status='unknown',error='interrupted',delivery_at=?
            WHERE status='inflight'
        """, (database.now(),))
        db.execute("""
            UPDATE modules SET last_error='interrupted',failures=failures+1,
                retry_after_at=max(coalesce(retry_after_at,0),?)
            WHERE slug IN (SELECT slug FROM runs WHERE status='running')
        """, (math.ceil(database.request_time()) + 60,))
        db.execute("""
            UPDATE runs SET finished_at=?,status='error',error='interrupted' WHERE status='running'
        """, (database.now(),))


def tick():
    with (config.STATE_DIR / "worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        end = time.monotonic() + TICK_BUDGET
        _recover()
        for slug, module in MODULES.items():
            remaining = end - time.monotonic()
            if remaining < 1:
                break
            _poll(slug, module, min(SOURCE_TIMEOUT, remaining))
        # Reserve enough time for token refresh and Gmail before claiming another item.
        while (remaining := end - time.monotonic()) > 18:
            try:
                with _deadline(remaining):
                    if not signals.deliver_one():
                        break
            except _Expired:
                _recover()
                break
        with database.connection(write=True) as db:
            db.execute("UPDATE scheduler SET last_tick_at=?", (database.now(),))
        return True


if __name__ == "__main__":
    tick()
