"""Offline tests with synthetic sources and a fake mail adapter."""

import fcntl
import sqlite3
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import config, database, delivery, scheduler
from app.modules import MODULES, tibo


def post(index="1", text="fixture"):
    return dict(module="tibo", external_id=index, content=text, title="Example",
                published_at="2026-01-01T10:00:00Z", url="https://example.test/" + index)


@pytest.fixture()
def relay(tmp_path, monkeypatch):
    state = SimpleNamespace(now=1780000000, posts=[post()], send=Mock(return_value="accepted"),
                            mail=dict(enabled=True, connected=True, version="first"))
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(database, "request_time", lambda: state.now)
    monkeypatch.setattr(scheduler, "sleep", lambda delay: None)
    monkeypatch.setattr(tibo, "collect", lambda _: state.posts)
    monkeypatch.setattr(delivery, "status", lambda: state.mail)
    monkeypatch.setattr(delivery, "send", state.send)
    database.init()
    return state


def test_baseline_dedup_edit_and_restart(relay):
    assert scheduler.tick()
    assert database.recent_signals("tibo") == []
    assert database.get_module("tibo")["baseline_at"] == relay.now
    relay.send.assert_not_called()
    database.init()
    relay.now += 299
    scheduler.tick()
    assert database.get_status()["last_tick_at"] == relay.now
    assert len(database.recent_runs("tibo")) == 1
    relay.now += 1
    relay.posts = [dict(post(), title="new title only"), post("2"), post("2")]
    scheduler.tick()
    relay.send.assert_called_once_with(post("2"), "NEW", "first")
    relay.posts = [post("2"), post(text="edit")]
    relay.now += 300
    scheduler.tick()
    relay.now += 300
    scheduler.tick()
    assert relay.send.call_count == 2
    relay.send.assert_called_with(post(text="edit"), "UPDATE", "first")
    assert [s["status"] for s in database.recent_signals("tibo")] == ["accepted", "accepted"]
    assert database.get_status()["recent_deliveries"] == {"accepted": 2}


def test_manual_respects_floor_backoff_and_pause(relay, monkeypatch):
    scheduler.tick()
    database.check_now("tibo")
    relay.now += 59
    scheduler.tick()
    assert len(database.recent_runs("tibo")) == 1
    relay.now += 1
    with monkeypatch.context() as local:
        local.setattr(tibo, "collect", Mock(side_effect=tibo.FeedError("private", 500)))
        scheduler.tick()
    database.check_now("tibo")
    assert database.get_module("tibo")["next_check_at"] == relay.now + 500
    relay.now += 499
    scheduler.tick()
    assert database.recent_runs("tibo")[0]["error"] == "retry_after"
    assert "private" not in repr(database.get_status())
    relay.now += 1
    scheduler.tick()
    assert database.get_module("tibo")["failures"] == 0
    database.save_settings("tibo", enabled=False, interval_minutes=3)
    database.init()
    with pytest.raises(ValueError):
        database.check_now("tibo")
    assert database.get_module("tibo")["next_check_at"] is None
    relay.now += 600
    scheduler.tick()
    assert len(database.recent_runs("tibo")) == 3


@pytest.mark.parametrize("change", ["enabled", "connected", "version", "paused"])
def test_pending_never_crosses_recipient_or_pause(relay, change):
    scheduler.tick()
    relay.now += 300
    relay.send.return_value = "retry"
    relay.posts = [post("2")]
    scheduler.tick()
    assert database.get_status()["oldest_pending_at"] == relay.now
    if change == "paused":
        database.save_settings("tibo", enabled=False, interval_minutes=5)
    else:
        relay.mail[change] = "second" if change == "version" else False
    relay.now += 60
    scheduler.tick()
    assert database.recent_signals("tibo")[0]["status"] == "skipped"
    assert relay.send.call_count == 1


def test_mail_off_is_final(relay):
    scheduler.tick()
    relay.now += 300
    relay.mail["enabled"] = False
    relay.posts = [post("2")]
    scheduler.tick()
    relay.now += 300
    relay.mail["enabled"] = True
    scheduler.tick()
    relay.send.assert_not_called()
    assert database.get_status()["deliveries"] == {"skipped": 1}


def test_crashed_submission_is_not_replayed(relay):
    scheduler.tick()
    relay.send.side_effect = SystemExit
    relay.now += 300
    relay.posts = [post("2")]
    with pytest.raises(SystemExit):
        scheduler.tick()
    assert database.get_status()["deliveries"] == {"inflight": 1}
    relay.now += 300
    scheduler.tick()
    assert database.get_status()["deliveries"] == {"unknown": 1}
    assert relay.send.call_count == 1


@pytest.mark.parametrize("result,expected", [("unknown", "unknown"), ("rejected", "rejected"),
                                            (RuntimeError("private"), "unknown")])
def test_failure_never_replayed(relay, result, expected):
    scheduler.tick()
    relay.send.side_effect = [result]
    relay.now += 300
    relay.posts = [post("2")]
    scheduler.tick()
    relay.now += 300
    scheduler.tick()
    assert relay.send.call_count == 1
    assert database.get_status()["deliveries"] == {expected: 1}


def test_timeout_and_isolation(relay, monkeypatch):
    monkeypatch.setattr(tibo, "collect", lambda _: time.sleep(0.2))
    monkeypatch.setattr(scheduler, "SOURCE_TIMEOUT", 0.02)
    monkeypatch.setitem(MODULES, "second", SimpleNamespace(URL="https://example.test/",
                                                          collect=lambda _: []))
    database.init()
    database.save_settings("second", enabled=True, interval_minutes=60)
    scheduler.tick()
    assert database.get_module("tibo")["last_error"] == "timeout"
    assert database.get_module("second")["last_success_at"] == relay.now


def test_lock_and_schema(relay):
    with (config.STATE_DIR / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert not scheduler.tick()
    assert not database.recent_runs("tibo")
    with sqlite3.connect(config.STATE_DIR / "relay.sqlite3") as db:
        db.execute("PRAGMA user_version=999")
    with pytest.raises(RuntimeError):
        database.init()


def test_windows_midnight_and_dst(relay):
    database.save_settings("tibo", enabled=True, interval_minutes=30, fast_interval_minutes=2,
                           fast_start="23:30", fast_end="01:00", fast_start2="02:00", fast_end2="02:30")
    row = database.get_module("tibo")
    for start, minutes in [("2026-01-01T23:59+01:00", 2),
                           ("2026-01-01T23:25+01:00", 5),
                           ("2026-03-29T01:58+01:00", 30),
                           ("2026-10-25T02:58+02:00", 2)]:
        ts = int(datetime.fromisoformat(start).timestamp())
        assert database.next_check(dict(row, last_check_at=ts), ts) == ts + 60 * minutes


@pytest.mark.parametrize("invalid", [dict(fast_start="00:00"), dict(fast_interval_minutes=6),
                                    dict(url="https://example.test/"), dict(fast_start="24:00",
                                                                              fast_end="00:05")])
def test_invalid_settings(relay, invalid):
    with pytest.raises(ValueError):
        database.save_settings("tibo", enabled=True, interval_minutes=5, **invalid)


def test_edit_supersedes_delayed_retry(relay):
    scheduler.tick()
    relay.send.side_effect = ["retry", "accepted"]
    relay.posts = [post("2")]
    relay.now += 300
    scheduler.tick()
    relay.posts = [post("2", "changed")]
    relay.now += 300
    scheduler.tick()
    assert relay.send.call_count == 2
    relay.send.assert_called_with(post("2", "changed"), "UPDATE", "first")
    assert database.get_status()["deliveries"] == {"skipped": 1, "accepted": 1}


def test_only_safe_retries_and_bounded_attempts(relay):
    scheduler.tick()
    relay.send.return_value = "retry"
    relay.posts = [post("2")]
    for n, delay in enumerate((300, 60, 120, 240)):
        relay.now += delay - 1
        scheduler.tick()
        assert relay.send.call_count == n
        relay.now += 1
        scheduler.tick()
        assert relay.send.call_count == n + 1
    relay.now += 86401
    scheduler.tick()
    assert relay.send.call_count == 4
    assert database.get_status()["deliveries"] == {"rejected": 1}
    assert database.get_status()["recent_deliveries"] == {}


@pytest.mark.parametrize("minutes", [1, 5])
def test_early_tick_waits_for_exact_request_deadline(relay, monkeypatch, minutes):
    database.save_settings("tibo", enabled=True, interval_minutes=minutes)
    requests = []
    waits = []

    def collect(settings):
        if not requests:
            # First tick at :01.2, actual HTTP request after client setup at :01.8.
            relay.now += 0.6
        settings["before_request"]()
        requests.append(relay.now)
        return []

    def wait(delay):
        waits.append(delay)
        relay.now += delay

    monkeypatch.setattr(tibo, "collect", collect)
    monkeypatch.setattr(scheduler, "sleep", wait)
    minute = relay.now - relay.now % 60
    relay.now = minute + 1.2
    scheduler.tick()
    relay.now = minute + minutes * 60 + 0.1
    scheduler.tick()
    assert len(requests) == 2
    assert 60 <= requests[1] - requests[0] <= minutes * 60
    assert len(waits) == 1 and 0 < waits[0] <= 2
    assert type(database.recent_runs("tibo")[0]["started_at"]) is int


def test_rechecks_settings_after_jitter_wait_without_db_lock(relay, monkeypatch):
    scheduler.tick()
    relay.now += 299

    def pause(delay):
        database.toggle("tibo", False)
        relay.now += delay

    monkeypatch.setattr(scheduler, "sleep", pause)
    scheduler.tick()
    assert not database.get_module("tibo")["enabled"]
    assert len(database.recent_runs("tibo")) == 1


def test_atomic_toggle_preserves_schedule_and_cancels_pending(relay):
    scheduler.tick()
    relay.send.return_value = "retry"
    relay.posts = [post("2")]
    relay.now += 300
    scheduler.tick()
    database.check_now("tibo")
    database.save_settings("tibo", enabled=True, interval_minutes=7,
                           fast_start="22:00", fast_end="01:00", fast_interval_minutes=3)
    database.toggle("tibo", False)
    paused = database.get_module("tibo")
    assert paused["manual_at"] is None and paused["enabled_at"] is None
    assert database.recent_signals("tibo")[0]["status"] == "skipped"
    relay.now += 60
    database.toggle("tibo", True)
    resumed = database.get_module("tibo")
    assert resumed["enabled_at"] == relay.now
    assert resumed["interval_minutes"] == 7 and resumed["fast_interval_minutes"] == 3
    assert resumed["fast_start"] == "22:00" and resumed["fast_end"] == "01:00"
    with pytest.raises(ValueError):
        database.toggle("tibo", "false")
    with pytest.raises(KeyError):
        database.toggle("missing", True)


@pytest.mark.parametrize("restored_version", ["first", "different"])
def test_unreadable_mail_preserves_queue_and_skips_new_signals(relay, restored_version):
    scheduler.tick()
    relay.send.side_effect = ["retry", "accepted"]
    relay.posts = [post("2")]
    relay.now += 300
    scheduler.tick()
    pending = database.recent_signals("tibo")[0]
    relay.mail = dict(error="invalid_config", connected=False, enabled=False, version="")
    relay.posts.append(post("3"))
    relay.now += 300
    scheduler.tick()
    skipped, preserved = database.recent_signals("tibo")
    assert preserved == pending
    assert (skipped["status"], skipped["error"], skipped["attempts"]) == (
        "skipped", "mail_unavailable", 0
    )
    assert relay.send.call_count == 1
    relay.mail = dict(error="", connected=True, enabled=True, version=restored_version)
    relay.now += 300
    scheduler.tick()
    skipped_again, original = database.recent_signals("tibo")
    assert skipped_again == skipped
    if restored_version == "first":
        assert original["status"] == "accepted"
        relay.send.assert_called_with(post("2"), "NEW", "first")
        assert relay.send.call_count == 2
    else:
        assert original["error"] == "mail_changed"
        assert relay.send.call_count == 1


def test_reauthorize_is_known_mail_off(relay):
    scheduler.tick()
    relay.mail.update(error="reauthorize", connected=False, enabled=False)
    relay.posts = [post("2")]
    relay.now += 300
    scheduler.tick()
    assert database.recent_signals("tibo")[0]["error"] == "mail_off"
    relay.send.assert_not_called()
