import subprocess
import sys
from pathlib import Path

from scripts.demo import DEMO_TIME, PORT, demo_environment


def test_demo_uses_fictional_state_and_refuses_writes(tmp_path, monkeypatch):
    private_state = tmp_path / "private"
    monkeypatch.setenv("DOT_RELAY_STATE_DIR", str(private_state))
    monkeypatch.setenv("DOT_RELAY_SENDER", "private@example.invalid")
    root = tmp_path / "demo"
    root.mkdir(mode=0o700)
    env = demo_environment(root, PORT)
    assert env["DOT_RELAY_DEMO_NOW"] == str(DEMO_TIME)
    assert "DOT_RELAY_SENDER" not in env

    checks = """
import os
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from scripts.demo import DEMO_TIME, create_demo_app

with patch("socket.socket.connect", side_effect=AssertionError("unexpected outbound connection")):
    app = create_demo_app()
    origin = os.environ["DOT_RELAY_ORIGIN"]
    database = Path(os.environ["DOT_RELAY_STATE_DIR"]) / "relay.sqlite3"
    previous = database.read_bytes()
    with TestClient(app, base_url=origin, client=("127.0.0.1", 50000)) as client:
        overview = client.get("/")
        assert overview.status_code == 200
        assert f'data-now="{DEMO_TIME}"' in overview.text
        assert "demo@dotmail.invalid" in overview.text
        assert "Zapowiedziana zmiana limitu" in overview.text
        assert "Gmail przyjął" in overview.text

        module = client.get("/modules/tibo")
        assert module.status_code == 200
        assert "Nowy widok historii użycia w Codex" in module.text
        netdata = client.get("/modules/netdata")
        assert netdata.status_code == 200
        assert "Kopia zapasowa nie powiodła się" in netdata.text
        assert "Częstsze odczyty" not in netdata.text
        assert client.get("/settings").status_code == 200

        csrf = "t" * 43
        headers = {"origin": origin, "cookie": f"__Host-relay-csrf={csrf}"}
        for path in ("/modules/netdata/check", "/modules/netdata/settings", "/modules/tibo/toggle", "/modules/tibo/check", "/settings/test",
                     "/settings/connect", "/settings/disconnect", "/settings/mail"):
            result = client.post(path, headers=headers, data={"csrf": csrf})
            assert result.status_code == 403
        for path in ("/auth/start", "/auth/callback"):
            assert 400 <= client.get(path, follow_redirects=False).status_code < 500
        assert 400 <= client.get("/", headers={"host": "public.example.invalid"}).status_code < 500

    with TestClient(app, base_url=origin, client=("192.0.2.1", 50000)) as remote:
        assert 400 <= remote.get("/").status_code < 500
    assert database.read_bytes() == previous
    assert not list(Path(os.environ["DOT_RELAY_CONFIG_DIR"]).iterdir())
"""
    subprocess.run(
        [sys.executable, "-c", checks],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        check=True,
    )
    assert not private_state.exists()
