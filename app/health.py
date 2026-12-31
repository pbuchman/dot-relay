"""One local, numeric export. The collector has no access to the private state."""

import argparse
import http.client
import json
import os
import socket
import stat
import tempfile
import time
from pathlib import Path

EXPORT = Path("/var/lib/dot-relay-monitor")


def web_ok():
    try:
        path = Path(os.environ["XDG_RUNTIME_DIR"]) / "dot-relay/web.sock"
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(3)
            sock.connect(str(path))
            sock.sendall(b"GET /healthz HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
            with http.client.HTTPResponse(sock) as response:
                response.begin()
                data = json.loads(response.read(4097))
                return (response.status == 200 and data["ok"] is True
                        and data["sha"] == os.environ["DOT_RELAY_SHA"])
    except (OSError, KeyError, TypeError, ValueError, RecursionError, http.client.HTTPException):
        return False


def database_flags(status, now, started):
    modules = [m for m in status["modules"] if m["enabled"]]
    pending = status["oldest_pending_at"]
    recent = status["recent_deliveries"]
    return {
        "timer_stale": int(now - (status["last_tick_at"] or started) > 180),
        "module_failures": int(any(m["failures"] >= 3 for m in modules)),
        "source_stale": int(any(
            now - max(m["last_success_at"] or 0, m["enabled_at"]) > 180 * m["interval_minutes"]
            for m in modules
        )),
        "pending_overdue": int(pending is not None and now - pending > 300),
        "unknown": int(recent.get("unknown", 0) > 0),
        "rejected": int(recent.get("rejected", 0) > 0),
    }


def previous_status(path, now):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return {}
            data = json.loads(stream.read(4097))
        if (isinstance(data, dict) and all(type(v) is int for v in data.values())
                and 0 < data["started_at"] <= data["generated_at"] <= now
                and now - data["generated_at"] <= 180):
            return data
    except (OSError, KeyError, ValueError, RecursionError):
        pass
    return {}


def collect(now, previous):
    from app import database, delivery

    started = previous.get("started_at", now)
    flags = {key: int(previous.get(key) == 1) for key in (
        "timer_stale", "module_failures", "source_stale", "pending_overdue",
        "unknown", "rejected", "auth_lost",
    )}
    failed = False
    try:
        flags.update(database_flags(database.get_status(), now, started))
    except Exception:
        # Keep unrelated probes and last observed alarms live. Never log private errors.
        failed = True
    try:
        error = delivery.status()["error"]
        if error in ("", "reauthorize"):
            flags["auth_lost"] = int(error == "reauthorize")
        else:
            failed = True
    except Exception:
        failed = True
    return dict(flags, generated_at=now, started_at=started, probe_failed=int(failed),
                web_down=int(not web_ok() and now - started >= 60))


def write_status(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as stream:
        tmp = Path(stream.name)
        try:
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fchmod(stream.fileno(), 0o640)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--test-on", action="store_true")
    group.add_argument("--test-off", action="store_true")
    args = parser.parse_args(argv)
    info = EXPORT.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o2750):
        raise SystemExit("Unsafe export directory")
    marker = EXPORT / "test-alarm"
    if args.test_on:
        with marker.open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
    elif args.test_off:
        marker.unlink(missing_ok=True)
    else:
        now = int(time.time())
        path = EXPORT / "status.json"
        write_status(path, collect(now, previous_status(path, now)))


if __name__ == "__main__":
    main()
