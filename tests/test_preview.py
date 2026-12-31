from fastapi.testclient import TestClient

from app import config, database, scheduler
from app.main import app


def test_private_rehearsal(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setenv("DOT_RELAY_ORIGIN", "https://relay.example.org")
    monkeypatch.setenv("DOT_RELAY_OWNER", "owner@example.org")
    database.init()
    scheduler.tick()
    scheduler.tick()
    client = TestClient(app, base_url="https://relay.example.org")
    assert client.get("/").status_code == 403
    assert client.get("/", headers={"Tailscale-User-Login":"other@example.org"}).status_code == 403
    client.headers["Tailscale-User-Login"] = "owner@example.org"
    assert client.get("/", headers={"host":"unexpected.example.org"}).status_code == 403
    response = client.get("/")
    assert response.status_code == 200
    assert response.text.count("<li>") == 2
    assert len(database.recent_runs("probe")) == 2
    with database.connection() as db:
        assert db.execute("SELECT COUNT(*) FROM signals").fetchone()[0] == 1
