"""Local installation rehearsal. No source requests or email."""
import fcntl

from app import config, database


def tick():
    with (config.STATE_DIR / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = database.now()
        with database.connection(write=True) as db:
            db.execute("UPDATE scheduler SET last_tick_at=?", (now,))
            db.execute("INSERT OR IGNORE INTO modules(slug,url,enabled) VALUES('probe','',0)")
            db.execute("""INSERT INTO signals(slug,source_id,title,body,url,published_at,created_at,action,status)
                          SELECT 'probe','example','Demo','','','',?,'BASELINE','skipped'
                          WHERE NOT EXISTS (SELECT 1 FROM signals WHERE slug='probe')""", (now,))
            db.execute("""INSERT INTO runs(slug,started_at,finished_at,status,count,new_count)
                          VALUES('probe',?,?,'ok',1,0)""", (now, now))


if __name__ == "__main__":
    tick()
