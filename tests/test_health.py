"""Local monitor and Netdata contract tests, using disposable state and sockets."""

import importlib.util
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import config, database, delivery, health

NETDATA = Path(__file__).resolve().parents[1] / "deploy/netdata"


class FakeService:
    def __init__(self, configuration=None, name=None):
        self.configuration = configuration


def collector(path):
    spec = importlib.util.spec_from_file_location("dotrelay", NETDATA / "dotrelay.chart.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"bases.FrameworkServices.SimpleService":
                                  SimpleNamespace(SimpleService=FakeService)}):
        spec.loader.exec_module(module)
    return module.Service({"path": str(path)})


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.export = self.root / "export"
        self.export.mkdir()
        os.chown(self.export, -1, os.getgid())
        self.export.chmod(0o2750)
        self.path = self.export / "status.json"
        self.chart = collector(self.path)
        self.enterContext(patch.object(health, "EXPORT", self.export))
        self.enterContext(patch.object(config, "STATE_DIR", self.root / "state"))
        self.channel = self.enterContext(patch.object(delivery, "status", return_value={
            "error": "", "connected": False, "sender": "private", "recipient": "private",
        }))
        database.init()

    def test_numeric_contract_and_lost_auth(self):
        with patch.object(health, "web_ok", return_value=True):
            health.main([])
            first = self.path.stat()
            self.assertEqual(stat.S_IMODE(first.st_mode), 0o640)
            self.assertNotIn("private", self.path.read_text())
            self.assertTrue(all(type(v) is int for v in json.loads(self.path.read_text()).values()))
            self.assertTrue(self.chart.check())
            self.assertFalse(any(self.chart.get_data().values()))
            self.channel.return_value["error"] = "reauthorize"
            health.main([])
            self.assertNotEqual(first.st_ino, self.path.stat().st_ino)
            self.assertEqual(self.chart.get_data()["auth_lost"], 1)
            self.channel.return_value["error"] = "invalid_config"
            with patch.object(database, "get_status", side_effect=ValueError("private")):
                health.main([])
            self.assertEqual(self.chart.get_data()["probe_failed"], 1)
            self.assertNotIn("private", self.path.read_text())

    def test_source_age_failures_and_delivery_thresholds(self):
        now = 10000
        module = dict(enabled=True, enabled_at=100, interval_minutes=5,
                      failures=2, last_success_at=now - 900)
        status = dict(last_tick_at=now - 180, oldest_pending_at=now - 300,
                      modules=[module], recent_deliveries={}, deliveries={"rejected": 1})
        self.assertFalse(any(health.database_flags(status, now, 100).values()))
        module["failures"] = 3
        status["recent_deliveries"] = {"unknown": 1, "rejected": 1}
        self.assertTrue(all(health.database_flags(status, now + 1, 100).values()))
        module.update(last_success_at=None, enabled_at=now, failures=0)
        self.assertFalse(health.database_flags(status, now, 100)["source_stale"])
        self.assertTrue(health.database_flags(status, now + 901, 100)["source_stale"])
        module.update(enabled=False, failures=10)
        flags = health.database_flags(status, now + 901, 100)
        self.assertFalse(flags["source_stale"] or flags["module_failures"])

    def test_startup_and_export_loss(self):
        now = int(time.time())
        with patch.object(health, "web_ok", return_value=False):
            first = health.collect(now, {})
            later = health.collect(now + 181, first)
        self.assertFalse(first["web_down"] or first["timer_stale"])
        self.assertTrue(later["timer_stale"] and later["web_down"])
        self.assertEqual(self.chart.get_data()["export_stale"], 0)
        with patch("time.time", return_value=now + 181):
            self.assertEqual(self.chart.get_data()["export_stale"], 1)
            health.write_status(self.path, later)
            self.assertEqual(self.chart.get_data()["web_down"], 1)
            self.assertEqual(self.chart.get_data()["export_stale"], 0)
        self.path.chmod(0o666)
        with patch("time.time", return_value=now + 362):
            self.assertEqual(self.chart.get_data()["export_stale"], 1)
            self.assertEqual(self.chart.get_data()["web_down"], 1)
            self.path.unlink()
            self.path.symlink_to(self.root / "missing")
            self.assertEqual(self.chart.get_data()["export_stale"], 1)

    def test_bad_exports_and_timeouts_keep_last_known_alarm(self):
        now = int(time.time())
        active = dict(health.collect(now, {}), auth_lost=1)
        health.write_status(self.path, active)
        self.assertEqual(self.chart.get_data()["auth_lost"], 1)
        for bad in (dict(active, auth_lost=0, extra="private"),
                    dict(active, auth_lost=False),
                    dict(active, auth_lost=0, generated_at=now + 400),
                    dict(active, auth_lost=2)):
            health.write_status(self.path, bad)
            self.assertEqual(self.chart.get_data()["auth_lost"], 1)
        self.path.write_bytes(b"{" * 4097)
        with patch("time.time", return_value=now + 200):
            self.assertEqual(self.chart.get_data()["export_stale"], 1)
            self.assertEqual(self.chart.get_data()["auth_lost"], 1)
        self.export.chmod(0o777)
        with self.assertRaises(SystemExit):
            health.main([])

    def test_synthetic_alarm_is_independent_and_expires(self):
        baseline = self.chart.get_data()
        health.main(["--test-on"])
        self.assertEqual(self.chart.get_data(), dict(baseline, synthetic=1))
        self.assertFalse(self.path.exists())
        marker = self.export / "test-alarm"
        os.utime(marker, (1, 1))
        self.assertEqual(self.chart.get_data(), baseline)
        health.main(["--test-off"])
        self.assertFalse(marker.exists())
        self.channel.assert_not_called()
        rules = (NETDATA / "dotrelay_local.conf").read_text()
        self.assertIn("$now - $last_collected_t", rules)
        for key in baseline:
            self.assertIn(f"template: dotrelay_{key}\n", rules)
            self.assertIn(f"calc: ${key}\n", rules)

    def test_local_socket_checks_exact_revision(self):
        runtime = self.root / "dot-relay"
        runtime.mkdir()
        self.enterContext(patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root), DOT_RELAY_SHA="rev"))
        self.assertFalse(health.web_ok())
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(runtime / "web.sock"))
            server.listen()
            server.settimeout(3)

            def respond():
                conn, _ = server.accept()
                with conn:
                    conn.recv(1024)
                    conn.sendall(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{"ok":true,"sha":"rev"}')

            for sha, expected in (("rev", True), ("other", False)):
                with patch.dict(os.environ, DOT_RELAY_SHA=sha):
                    thread = threading.Thread(target=respond)
                    thread.start()
                    self.assertEqual(health.web_ok(), expected)
                    thread.join(3)
