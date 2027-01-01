"""Transactional signal history and a single-worker, crash-safe mail outbox."""

import hashlib
from datetime import UTC, datetime

from app import database, delivery, digests
from app.modules import MODULES


_UNAVAILABLE = object()


def mail_version():
    """Return a version, None for known inactive mail, or an unreadable state."""
    try:
        state = delivery.status()
        if state.get("error") == "reauthorize":
            return None
        if state.get("error"):
            return _UNAVAILABLE
        if not state["connected"] or not state["enabled"]:
            return None
        version = state["version"]
        return version if isinstance(version, str) and version else _UNAVAILABLE
    except Exception:
        return _UNAVAILABLE


def _fingerprint(version):
    return hashlib.sha256(version.encode()).hexdigest() if version else None


def _insert(db, slug, source_id, item, timestamp, action, version):
    baseline = action == "BASELINE"
    pending = not baseline and isinstance(version, str)
    reason = "mail_unavailable" if version is _UNAVAILABLE else "mail_off"
    db.execute("""
        INSERT INTO signals(slug,source_id,title,body,url,published_at,created_at,
                            action,status,version,due_at,error)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
    """, (slug, source_id, item["title"], item["content"], item["url"],
          item["published_at"], timestamp, action, "pending" if pending else "skipped",
          _fingerprint(version) if pending else None, timestamp if pending else None,
          None if pending or baseline else reason))


def record_digest(db, run, items, timestamp, version):
    """Use the preceding successful run, including an empty one, as the snapshot."""
    source_id = f"netdata-{run}"
    if db.execute("SELECT 1 FROM signals WHERE slug='netdata' AND source_id=?",
                  (source_id,)).fetchone():
        return 0
    db.execute("""
        UPDATE signals SET status='skipped',error='superseded'
        WHERE slug='netdata' AND status='pending'
    """)
    if not items:
        return 0
    last = db.execute("""
        SELECT id,finished_at,count FROM runs
        WHERE slug='netdata' AND status='ok' AND id < ? ORDER BY id DESC LIMIT 1
    """, (run,)).fetchone()
    previous = []
    if last and last["count"]:
        row = db.execute("SELECT body FROM signals WHERE slug='netdata' AND source_id=?",
                         (f"netdata-{last['id']}",)).fetchone()
        previous = digests.decode(row["body"])["alerts"]
    item = {
        "title": f"Netdata · otwarte alerty: {len(items)}",
        "url": MODULES["netdata"].URL,
        "published_at": datetime.fromtimestamp(timestamp, UTC).isoformat(),
        "content": digests.build(items, previous, last["finished_at"] if last else None),
    }
    _insert(db, "netdata", source_id, item, timestamp, "DIGEST", version)
    return 1


def record(db, slug, items, timestamp, baseline, version):
    """Called inside the same transaction that marks the source read successful."""
    count = 0
    seen = set()
    for item in items:
        source_id = item["external_id"]
        if item["module"] != slug or not source_id:
            raise ValueError("invalid signal")
        if source_id in seen:
            continue
        seen.add(source_id)
        previous = db.execute("""
            SELECT body FROM signals WHERE slug=? AND source_id=? ORDER BY id DESC LIMIT 1
        """, (slug, source_id)).fetchone()
        if previous is not None and previous["body"] == item["content"]:
            continue
        action = "BASELINE" if baseline else "NEW" if previous is None else "UPDATE"
        # Do not let a delayed retry announce an older revision after its edit.
        if previous is not None:
            db.execute("""
                UPDATE signals SET status='skipped',error='superseded'
                WHERE slug=? AND source_id=? AND status='pending'
            """, (slug, source_id))
        _insert(db, slug, source_id, item, timestamp, action, version)
        if not baseline:
            count += 1
    return count


def deliver_one():
    """Commit a claim before network I/O. Only explicitly safe failures may retry."""
    timestamp = database.now()
    version = mail_version()
    if version is _UNAVAILABLE:
        # Keep the original version binding until settings can be checked.
        return False
    with database.connection(write=True) as db:
        row = db.execute("""
            SELECT s.*, m.enabled FROM signals s JOIN modules m ON m.slug=s.slug
            WHERE s.status='pending' AND s.due_at<=? ORDER BY s.due_at,s.id LIMIT 1
        """, (timestamp,)).fetchone()
        if row is None:
            return False
        if not row["enabled"] or row["slug"] not in MODULES or not version or (
                _fingerprint(version) != row["version"]):
            db.execute("UPDATE signals SET status='skipped',error='mail_changed' WHERE id=?",
                       (row["id"],))
            return True
        db.execute("UPDATE signals SET status='inflight',attempts=attempts+1 WHERE id=?",
                   (row["id"],))
    item = {
        "module": row["slug"], "external_id": row["source_id"], "title": row["title"],
        "content": row["body"], "url": row["url"], "published_at": row["published_at"],
    }
    try:
        result = delivery.send(item, row["action"], version)
    except Exception:
        result = "unknown"
    if result not in ("accepted", "rejected", "retry"):
        result = "unknown"
    done = database.now()
    retry = result == "retry" and row["attempts"] < 3
    status = "pending" if retry else "rejected" if result == "retry" else result
    due = done + 60 * 2 ** row["attempts"] if retry else None
    with database.connection(write=True) as db:
        db.execute("""
            UPDATE signals SET status=?,delivery_at=?,due_at=?,error=? WHERE id=?
        """, (status, done, due, None if result == "accepted" else result, row["id"]))
    return True
