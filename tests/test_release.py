"""Deployment tests use fake packages, temporary homes and no service manager."""

import fcntl
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from scripts import release


OLD = "a" * 40
NEW = "b" * 40


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        source = home / "package"
        (source / "app").mkdir(parents=True)
        (source / "app/database.py").write_text("")
        (source / "requirements.lock").write_text("")
        (source / "scripts").mkdir()
        (source / "scripts/release.py").write_text("# installer")
        (source / "prompts").mkdir()
        (source / "prompts/brief.md").write_text("brief")
        shutil.copytree(release.SOURCE / "deploy/systemd", source / "deploy/systemd")
        locations = patch.multiple(
            release, ROOT=home / "lib", STATE=home / "state", SOURCE=source,
            UNITS=home / "units", CONFIG=home / "config/runtime.env",
        )
        locations.start()
        self.addCleanup(locations.stop)
        release.STATE.mkdir()
        (release.ROOT / "releases").mkdir(parents=True)
        self.current = release.ROOT / "current"
        self.run_command = self.mock_function("run")
        self.healthy = self.mock_function("healthy")
        self.healthy.return_value = True

    def mock_function(self, name):
        mock = patch.object(release, name)
        self.addCleanup(mock.stop)
        return mock.start()

    def test_validate_sha_and_require_installed_rollback(self):
        for value in ("../arbitrary", "A" * 40, "a" * 39, "a" * 40 + "\n"):
            with self.assertRaises(release.ReleaseError):
                release.release(value)
        with self.assertRaises(release.ReleaseError):
            release.deploy(release.release(OLD), True)
        self.run_command.assert_not_called()

    def test_permissions_and_symlinks(self):
        config = release.CONFIG
        config.parent.mkdir(mode=0o700)
        config.touch(mode=0o600)
        release.private(config.parent, True)
        release.private(config)
        config.chmod(0o644)
        with self.assertRaises(release.ReleaseError):
            release.private(config)
        config.chmod(0o600)
        link = config.parent / "link"
        link.symlink_to(config)
        with self.assertRaises(release.ReleaseError):
            release.private(link)

    def test_install_replay_upgrade_and_explicit_rollback(self):
        sentinel = release.STATE / "database"
        sentinel.write_text("persistent state")
        build = self.mock_function("build")
        first = release.release(OLD)
        second = release.release(NEW)
        release.deploy(first, False)
        release.deploy(first, False)
        self.assertEqual(build.call_count, 1)
        self.assertEqual(self.current.resolve(), first)
        release.deploy(second, False)
        self.assertEqual(self.current.resolve(), second)
        self.assertEqual((self.current / "release.env").read_text(), f"DOT_RELAY_SHA={NEW}\n")
        release.deploy(first, True)
        self.assertEqual(build.call_count, 2)
        self.assertEqual(self.current.resolve(), first)
        self.assertEqual(sentinel.read_text(), "persistent state")
        self.assertEqual({p.name for p in release.UNITS.iterdir()}, set(release.FILES))
        self.healthy.assert_called_with(OLD)

    def test_replay_and_rollback_reject_changed_payload_before_schema(self):
        target = release.release(OLD)
        release.deploy(target, False)
        self.run_command.reset_mock()
        for relative in ("app/database.py", "scripts/release.py", "requirements.lock",
                         "deploy/systemd/" + release.WEB, "prompts/brief.md"):
            path = target / relative
            original = path.read_bytes()
            for rollback in (False, True):
                with self.subTest(path=relative, rollback=rollback):
                    path.write_text("changed")
                    with self.assertRaises(release.ReleaseError):
                        release.deploy(target, rollback)
                    path.unlink()
                    with self.assertRaises(release.ReleaseError):
                        release.deploy(target, rollback)
                    path.symlink_to(release.SOURCE / relative)
                    with self.assertRaises(release.ReleaseError):
                        release.deploy(target, rollback)
                    path.unlink()
                    path.write_bytes(original)
        for extra in ("app/untracked.py", "scripts/extra.py", "sitecustomize.py"):
            (target / extra).touch()
            with self.assertRaises(release.ReleaseError):
                release.deploy(target, False)
            (target / extra).unlink()
        self.run_command.assert_not_called()

    def test_upgrade_fails_before_switch_when_previous_release_has_drifted(self):
        target = release.release(OLD)
        release.deploy(target, False)
        (target / "app/database.py").write_text("unexpected edit")
        self.run_command.reset_mock()
        with self.assertRaises(release.ReleaseError):
            release.deploy(release.release(NEW), False)
        self.run_command.assert_not_called()
        self.assertEqual(self.current.resolve(), target)

    def test_ignore_generated_cache_but_reject_symlinked_content(self):
        target = release.release(OLD)
        release.deploy(target, False)
        cache = target / "app/__pycache__"
        cache.mkdir()
        (cache / "database.cpython-312.pyc").touch()
        release.deploy(target, False)
        (cache / "linked.pyc").symlink_to(target / "app/database.py")
        with self.assertRaises(release.ReleaseError):
            release.deploy(target, False)

    def test_rollback_compares_selected_release_only_to_its_own_archive(self):
        first, second = release.release(OLD), release.release(NEW)
        release.deploy(first, False)
        source = release.SOURCE / "app/database.py"
        source.write_text("new version")
        release.deploy(second, False)
        with self.assertRaises(release.ReleaseError):
            release.deploy(first, True)
        self.assertEqual(self.current.resolve(), second)
        source.write_text("")
        release.deploy(first, True)
        self.assertEqual(self.current.resolve(), first)

    def test_schema_uses_systemd_env_files_under_worker_lock(self):
        target = release.release(OLD)

        def check(stage, *args):
            if stage != "database initialization":
                return
            self.assertEqual(args[0], "systemd-run")
            self.assertIn(f"--property=EnvironmentFile={release.CONFIG}", args)
            self.assertIn(f"--property=EnvironmentFile={target / 'release.env'}", args)
            self.assertEqual(args[-3:], ("-m", "app.database", "init"))
            with (release.STATE / "worker.lock").open("a") as worker:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(worker, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertFalse(self.current.is_symlink())

        self.run_command.side_effect = check
        release.deploy(target, False)
        self.assertIn("database initialization", [c.args[0] for c in self.run_command.call_args_list])

    def test_database_rejection_keeps_current(self):
        first = release.release(OLD)
        release.deploy(first, False)
        self.run_command.reset_mock()
        self.mock_function("schema").side_effect = release.ReleaseError("incompatible")
        with self.assertRaisesRegex(release.ReleaseError, "incompatible"):
            release.deploy(release.release(NEW), False)
        self.assertEqual(self.current.resolve(), first)
        self.assertFalse(any(c.args[1] == "systemctl" for c in self.run_command.call_args_list))

    def test_smoke_failure_restores_unit_files_and_rechecks_prior_release(self):
        first = release.release(OLD)
        release.deploy(first, False)
        unit = release.UNITS / release.WEB
        before = unit.read_text()
        (release.SOURCE / "deploy/systemd" / release.WEB).write_text("replaced")
        self.healthy.side_effect = lambda value: value == OLD
        with patch.object(release.time, "monotonic", side_effect=[0, 30, 31]):
            with self.assertRaisesRegex(release.ReleaseError, "health"):
                release.deploy(release.release(NEW), False)
        self.assertEqual(self.current.resolve(), first)
        self.assertEqual(unit.read_text(), before)
        self.healthy.assert_called_with(OLD)

    def test_failed_first_deployment_leaves_no_current_release(self):
        self.healthy.return_value = False
        with patch.object(release.time, "monotonic", side_effect=[0, 30]):
            with self.assertRaisesRegex(release.ReleaseError, "health"):
                release.deploy(release.release(NEW), False)
        self.assertFalse(self.current.is_symlink())
        self.assertIn("disable", self.run_command.call_args.args)

    def test_web_and_timer_contract(self):
        units = release.SOURCE / "deploy/systemd"
        web = (units / release.WEB).read_text()
        self.assertIn("RuntimeDirectoryMode=0700", web)
        self.assertIn("--uds %t/dot-relay/web.sock --no-access-log --no-proxy-headers", web)
        for timer, module in zip(release.TIMERS, ("scheduler", "health"), strict=True):
            text = (units / timer).read_text()
            self.assertIn("Persistent=true", text)
            self.assertIn("AccuracySec=1s", text)
            self.assertIn("OnCalendar=*-*-* *:*:", text)
            self.assertIn(f"-m app.{module}", (units / timer).with_suffix(".service").read_text())


class UnixSocketTests(unittest.TestCase):
    def test_exact_sha_and_boolean_health(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            directory = Path(tmp) / "dot-relay"
            directory.mkdir()
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(directory / "web.sock"))
                server.listen()
                server.settimeout(2)

                def respond(payload):
                    conn, _ = server.accept()
                    with conn:
                        conn.recv(4096)
                        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n" + json.dumps(payload).encode())

                with patch.dict(os.environ, XDG_RUNTIME_DIR=tmp):
                    for ok, sha, expected in ((True, OLD, False), (1, NEW, False), (True, NEW, True)):
                        thread = threading.Thread(target=respond, args=({"ok": ok, "sha": sha},))
                        thread.start()
                        self.assertEqual(release.healthy(NEW), expected)
                        thread.join(3)
