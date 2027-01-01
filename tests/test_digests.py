"""Simulate complete worker ticks with a frozen clock and no provider access."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import config, database, delivery, digests, health, scheduler, signals
from app.modules import netdata, tibo

DISK = dict(name="disk", chart="demo.one", status="WARNING", summary="Disk", changed_at=1780000000)
OTHER = dict(DISK, chart="demo.two")


@pytest.fixture
def relay(tmp_path, monkeypatch):
    state = SimpleNamespace(now=1780000060, fetch=Mock(return_value=[DISK, OTHER]),
                            send=Mock(return_value="accepted"),
                            mail=dict(enabled=True, connected=True, version="first"))
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(database, "request_time", lambda: state.now)
    monkeypatch.setattr(scheduler, "sleep", lambda delay: None)
    monkeypatch.setattr(tibo, "collect", lambda _: [])
    monkeypatch.setattr(netdata, "collect", state.fetch)
    monkeypatch.setattr(delivery, "status", lambda: state.mail)
    monkeypatch.setattr(delivery, "send", state.send)
    database.init()
    return state


def read(state, seconds=0):
    state.now += seconds
    assert scheduler.tick()
    return database.recent_runs("netdata")


def reports():
    return database.recent_signals("netdata")


def test_first_repeat_outage_empty_and_reopening(relay):
    assert not read(relay)
    relay.fetch.assert_not_called()
    assert database.get_module("netdata")["interval_minutes"] == 360
    database.toggle("netdata", True)
    first = read(relay)[0]
    assert (first["count"], first["new_count"]) == (2, 1)
    item, action, version = relay.send.call_args.args
    assert (action, version, item["external_id"]) == ("DIGEST", "first", f"netdata-{first['id']}")
    assert item["title"] == "Netdata · Open alerts: 2"
    assert digests.decode(item["content"])["previous_at"] is None
    database.init()
    assert len(read(relay, 21599)) == 1
    assert len(read(relay, 1)) == 2
    latest, earlier = reports()
    assert latest["source_id"] != earlier["source_id"]
    assert {x["change"] for x in digests.decode(latest["body"])["alerts"]} == {"ongoing"}
    assert relay.send.call_count == 2
    relay.fetch.side_effect = TimeoutError("private")
    assert read(relay, 21600)[0]["status"] == "error"
    assert database.get_module("tibo")["last_success_at"] == relay.now
    assert database.get_module("netdata")["last_success_at"] == relay.now - 21600
    relay.fetch.side_effect = None
    relay.fetch.return_value = []
    assert read(relay, 21600)[0]["count"] == 0
    assert relay.send.call_count == len(reports()) == 2
    assert health.database_flags(database.get_status(), relay.now, relay.now)["source_stale"] == 0
    relay.fetch.return_value = [DISK]
    read(relay, 21600)
    report = digests.decode(reports()[0]["body"])
    assert report["previous_at"] == relay.now - 21600
    assert report["alerts"][0]["change"] == "new"
    assert report["resolved"] == []


def test_manual_uses_last_success_after_failure_and_reschedules(relay):
    database.save_settings("netdata", enabled=True, interval_minutes=420)
    read(relay)
    database.init()
    assert database.get_module("netdata")["next_check_at"] == relay.now + 420 * 60
    relay.fetch.side_effect = ValueError()
    database.check_now("netdata")
    assert len(read(relay, 59)) == 1
    assert read(relay, 1)[0]["status"] == "error"
    relay.fetch.side_effect = None
    relay.fetch.return_value = [dict(DISK, status="CRITICAL")]
    database.check_now("netdata")
    database.check_now("netdata")
    read(relay, 60)
    data = digests.decode(reports()[0]["body"])
    assert data["alerts"][0]["change"] == "escalated"
    assert data["resolved"][0]["chart"] == OTHER["chart"]
    assert data["critical"] == 1 and data["warning"] == 0
    assert database.get_module("netdata")["next_check_at"] == relay.now + 420 * 60
    relay.fetch.return_value = [DISK]
    read(relay, 420 * 60)
    assert digests.decode(reports()[0]["body"])["alerts"][0]["change"] == "deescalated"


@pytest.mark.parametrize("event", ["empty", "another", "pause", "recipient", "retry"])
def test_pending_policy(relay, event):
    database.toggle("netdata", True)
    relay.send.side_effect = ["retry", "accepted"]
    read(relay)
    original = reports()[0]
    assert original["status"] == "pending"
    if event in ("empty", "another"):
        relay.fetch.return_value = [] if event == "empty" else [DISK]
        database.check_now("netdata")
    elif event == "pause":
        database.toggle("netdata", False)
    elif event == "recipient":
        relay.mail["version"] = "other"
    read(relay, 60)
    assert reports()[-1]["status"] == ("accepted" if event == "retry" else "skipped")
    assert relay.send.call_count == (2 if event in ("another", "retry") else 1)
    if event == "retry":
        assert relay.send.call_args.args[0]["external_id"] == original["source_id"]
    if event == "another":
        assert reports()[0]["source_id"] != original["source_id"]


def test_idempotent_transaction_and_no_replay(relay):
    database.toggle("netdata", True)
    relay.send.return_value = "unknown"
    run = read(relay)[0]["id"]
    with database.connection(write=True) as db:
        assert signals.record_digest(db, run, [DISK], relay.now, "first") == 0
    with pytest.raises(RuntimeError):
        with database.connection(write=True) as db:
            signals.record_digest(db, run + 1, [DISK], relay.now, "first")
            raise RuntimeError()
    assert len(reports()) == 1
    assert reports()[0]["status"] == "unknown"
    relay.mail["enabled"] = False
    read(relay, 21600)
    assert reports()[0]["error"] == "mail_off"
    relay.mail["enabled"] = True
    read(relay, 300)
    assert relay.send.call_count == 1


def test_reject_other_sources_and_windows(relay):
    for params in (dict(url="https://example.invalid"), dict(fast_interval_minutes=2),
                   dict(fast_start="06:00", fast_end="09:00")):
        with pytest.raises(ValueError):
            database.save_settings("netdata", enabled=True, interval_minutes=360, **params)
    assert not database.get_module("netdata")["enabled"]
