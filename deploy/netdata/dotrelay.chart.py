"""Read only Dot Relay's numeric aggregates, including during exporter outages."""

import json
import os
import stat
import time

from bases.FrameworkServices.SimpleService import SimpleService

update_every = 15
priority = 91000
ORDER = ["health"]
METRICS = (
    "web_down", "timer_stale", "module_failures", "source_stale", "pending_overdue",
    "unknown", "rejected", "auth_lost", "probe_failed",
)
CHARTS = {
    "health": {
        "options": [None, "Dot Relay alarms", "state", "monitoring", "dotrelay_local.health", "line"],
        "lines": [[key, key, "absolute"] for key in (*METRICS, "export_stale", "synthetic")],
    }
}


def read_status(path, now):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o640 or info.st_size > 4096):
            raise ValueError("unsafe export")
        data = json.loads(stream.read(4097))
    if (not isinstance(data, dict) or set(data) != {*METRICS, "generated_at", "started_at"}
            or any(type(v) is not int for v in data.values())
            or any(data[k] not in (0, 1) for k in METRICS)
            or not 0 < data["started_at"] <= data["generated_at"] <= now + 5):
        raise ValueError("invalid export")
    return data


def test_active(path, now):
    directory = os.path.dirname(path)
    try:
        info = os.lstat(os.path.join(directory, "test-alarm"))
        return int(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                   and info.st_uid == os.stat(directory).st_uid
                   and stat.S_IMODE(info.st_mode) == 0o600
                   and 0 <= now - int(info.st_mtime) < 600)
    except OSError:
        return 0


class Service(SimpleService):
    def __init__(self, configuration=None, name=None):
        super().__init__(configuration=configuration, name=name)
        self.order = ORDER
        self.definitions = CHARTS
        self.path = self.configuration.get("path", "/var/lib/dot-relay-monitor/status.json")
        self.last_good = {k: 0 for k in METRICS}
        self.started = int(time.time())
        self.last_export = 0

    def check(self):
        # Even a missing first export must create a chart.
        return True

    def get_data(self):
        now = int(time.time())
        try:
            data = read_status(self.path, now)
            self.last_export = data["generated_at"]
            if now - self.last_export <= 180:
                self.last_good = {k: data[k] for k in METRICS}
        except (OSError, ValueError, RecursionError):
            pass
        # Preserve open alarms across read failures instead of reporting recovery.
        return dict(self.last_good, synthetic=test_active(self.path, now),
                    export_stale=int(now - (self.last_export or self.started) > 180))
