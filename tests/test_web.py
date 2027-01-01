import json
import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, database, delivery
from app.main import app
from app.modules.tibo import URL

ORIGIN = "https://relay.example.org:9443"
OWNER = "owner@example.org"
SENDER = "sender@example.org"
RECIPIENT = "relay-test" + "@dotmail.com"
CSRF_COOKIE = "__Host-relay-csrf"
OAUTH_COOKIE = "__Host-relay-google"
ACCESS = {"host": "localhost", "x-forwarded-host": urlsplit(ORIGIN).netloc,
          "x-forwarded-proto": "https", "tailscale-user-login": OWNER}


async def unix_app(scope, receive, send):
    if scope["type"] == "http":
        scope = {**scope, "client": None, "server": ("/run/test/dot-relay/web.sock", None)}
    await app(scope, receive, send)


@pytest.fixture
def relay(monkeypatch, tmp_path):
    settings = tmp_path.resolve() / "config"
    settings.mkdir(mode=0o700)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path.resolve() / "state")
    monkeypatch.setattr(config, "CONFIG_DIR", settings)
    monkeypatch.setattr(delivery, "CONFIG_DIR", settings)
    monkeypatch.delenv("DOT_RELAY_DEMO", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/test")
    monkeypatch.setenv("DOT_RELAY_ORIGIN", ORIGIN)
    monkeypatch.setenv("DOT_RELAY_OWNER", OWNER)
    monkeypatch.setenv("DOT_RELAY_SENDER", SENDER)
    monkeypatch.setenv("DOT_RELAY_RECIPIENT", RECIPIENT)
    client_file = settings / "google-oauth.json"
    client_file.write_text(
        json.dumps({"web": {
            "client_id": "fixture-client",
            "client_secret": "fixture-client-secret",
            "redirect_uris": [ORIGIN + "/auth/callback"],
        }})
    )
    client_file.chmod(0o600)
    database.init()

    # All provider requests go through an explicit in-process transport.
    provider_calls = []
    identity = {"sub": "fixture-account", "email": SENDER, "email_verified": True}

    def provider(request):
        target = str(request.url)
        provider_calls.append(target)
        if target == "https://oauth2.googleapis.com/token":
            return httpx.Response(200, json={
                "access_token": "fixture-access",
                "refresh_token": "fixture-refresh",
                "id_token": "fixture-id",
                "token_type": "Bearer",
                "scope": "openid email https://www.googleapis.com/auth/gmail.send",
            })
        if target == "https://openidconnect.googleapis.com/v1/userinfo":
            return httpx.Response(200, json=identity)
        if target == "https://gmail.googleapis.com/gmail/v1/users/me/messages/send":
            return httpx.Response(200, json={"id": "fixture-message"})
        raise AssertionError("Unexpected provider request")

    real_client = httpx.Client
    monkeypatch.setattr(
        delivery.httpx, "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(provider), **kwargs),
    )
    monkeypatch.setattr(
        delivery.id_token, "verify_oauth2_token", lambda *_args, **_kwargs: identity
    )
    with TestClient(unix_app, base_url=ORIGIN, headers=ACCESS, follow_redirects=False) as client:
        yield client, provider_calls, identity


def post(client, route, **fields):
    form = {"csrf": client.cookies[CSRF_COOKIE], **fields}
    return client.post(route, data=form, headers={"Origin": ORIGIN})


def assert_result(response, path):
    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert not location.netloc and location.path == path
    assert len(parse_qs(location.query).get("result", [])) == 1
    return parse_qs(location.query)["result"][0]


def test_only_private_unix_probes_can_skip_serve_identity(relay, monkeypatch):
    client, _, _ = relay
    with TestClient(unix_app, base_url="http://localhost") as probe:
        assert probe.get("/healthz").status_code == 200
        assert probe.post("/healthz").status_code == 403
        assert probe.get("/").status_code == 403
        assert probe.get("/healthz", headers={"x-forwarded-proto": "https"}).status_code == 403
        assert probe.get("/healthz", headers={"tailscale-funnel-request": ""}).status_code == 403
    with TestClient(app, base_url=ORIGIN, headers=ACCESS) as tcp:
        assert tcp.get("/").status_code == 403
        assert tcp.get("/healthz").status_code == 403
    assert client.get("/healthz").status_code == 200
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/other")
    assert client.get("/").status_code == 403


@pytest.mark.parametrize("key", list(ACCESS))
def test_serve_headers_must_be_present_and_unique(relay, key):
    client, _, _ = relay
    del client.headers[key]
    assert client.get("/").status_code == 403
    assert client.get("/", headers=[(key, ACCESS[key])] * 2).status_code == 403


def test_owner_host_and_csrf_boundary(relay):
    client, provider_calls, _ = relay
    with TestClient(app, base_url=ORIGIN) as no_identity:
        assert no_identity.get("/").status_code == 403
    forbidden = client.get("/", headers={"tailscale-user-login": "other@example.org"})
    assert forbidden.status_code == 403
    assert forbidden.text == "Access denied."
    assert client.get("/", headers={"host": "other.example.org"}).status_code == 403
    assert client.get("/", headers={"x-forwarded-host": "relay.example.org"}).status_code == 403
    assert client.get("/", headers={"x-forwarded-proto": "http"}).status_code == 403
    assert client.get("/", headers={"tailscale-funnel-request": "true"}).status_code == 403
    assert client.get("/", headers=[
        ("tailscale-user-login", OWNER), ("tailscale-user-login", "other@example.org"),
    ]).status_code == 403

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert '<html lang="en">' in dashboard.text
    assert 'aria-label="Main navigation"' in dashboard.text
    assert 'aria-label="Source filter"' in dashboard.text
    assert dashboard.headers["cache-control"] == "private, no-store"
    cookie = dashboard.headers["set-cookie"]
    assert all(value in cookie for value in (CSRF_COOKIE, "HttpOnly", "Secure", "SameSite=strict"))
    assert client.get("/modules/tibo").status_code == 200
    assert client.get("/settings").status_code == 200

    route = "/modules/tibo/toggle"
    assert client.post(route, data={"csrf": client.cookies[CSRF_COOKIE]}, headers={
        "Origin": "https://other.example.org",
    }).status_code == 403
    assert post(client, route, csrf="x" * 43).status_code == 403
    assert database.get_module("tibo")["enabled"]
    assert provider_calls == []


def test_schedule_check_and_toggle_persist_through_public_routes(relay):
    client, provider_calls, _ = relay
    assert client.get("/").status_code == 200
    route = "/modules/tibo/settings"
    settings = {
        "enabled": "on", "url": URL, "interval_minutes": "9", "fast_interval_minutes": "2",
        "fast_start": "22:00", "fast_end": "01:00", "fast_start2": "08:00", "fast_end2": "09:00",
    }
    saved = assert_result(post(client, route, **settings), "/modules/tibo")
    assert "Schedule saved." in client.get(route.removesuffix("/settings"), params={"result": saved}).text
    row = database.get_module("tibo")
    assert row["interval_minutes"] == 9
    assert row["fast_interval_minutes"] == 2
    assert (row["fast_start"], row["fast_end"], row["fast_start2"], row["fast_end2"]) == (
        "22:00", "01:00", "08:00", "09:00",
    )
    rejected = assert_result(post(client, route, **{
        **settings, "url": "https://unsupported.example.org/feed", "interval_minutes": "17",
    }), "/modules/tibo")
    assert rejected != saved
    assert database.get_module("tibo")["url"] == URL
    assert database.get_module("tibo")["interval_minutes"] == 9

    assert assert_result(post(client, "/modules/tibo/check"), "/modules/tibo") == "queued"
    assert database.get_module("tibo")["manual_at"] is not None
    assert_result(post(client, "/modules/tibo/toggle"), "/")
    row = database.get_module("tibo")
    assert not row["enabled"]
    assert row["manual_at"] is None
    assert assert_result(post(client, "/modules/tibo/check"), "/modules/tibo") == "unavailable"
    assert_result(post(client, "/modules/tibo/toggle", enabled="on"), "/")
    assert database.get_module("tibo")["enabled"]
    assert provider_calls == []


def test_oauth_callback_requires_initiating_browser_and_does_not_replay(relay):
    client, provider_calls, identity = relay
    assert client.get("/settings").status_code == 200
    start = post(client, "/settings/connect", version=delivery.status()["version"])
    destination = urlsplit(start.headers["location"])
    assert start.status_code == 303 and destination.netloc == "accounts.google.com"
    query = parse_qs(destination.query)
    identity["nonce"] = query["nonce"][0]
    binding = client.cookies.get(OAUTH_COOKIE)
    assert binding
    assert all(value in start.headers["set-cookie"] for value in (
        OAUTH_COOKIE, "HttpOnly", "Secure", "SameSite=lax",
    ))
    params = {"code": "fixture-callback-code", "state": query["state"][0]}

    with TestClient(unix_app, base_url=ORIGIN, headers=ACCESS, follow_redirects=False) as other:
        assert assert_result(other.get("/auth/callback", params=params), "/settings") == "oauth"
    assert provider_calls == []
    assert not delivery.status()["connected"]

    finished = client.get("/auth/callback", params=params)
    assert assert_result(finished, "/settings") == "connected"
    assert finished.headers["referrer-policy"] == "no-referrer"
    assert "fixture-callback-code" not in finished.headers["location"]
    assert delivery.status()["connected"]
    assert not client.cookies.get(OAUTH_COOKIE)
    assert len(provider_calls) == 1

    replay = client.get("/auth/callback", params=params, headers={"Cookie": f"{OAUTH_COOKIE}={binding}"})
    assert assert_result(replay, "/settings") == "oauth"
    assert len(provider_calls) == 1


def test_stale_mail_forms_cannot_submit_or_disconnect_current_grant(relay):
    client, provider_calls, _ = relay
    assert client.get("/settings").status_code == 200
    delivery._save({
        "version": "current-version", "refresh": "fixture-refresh", "sub": "fixture-account",
        "sender": SENDER, "client_id": "fixture-client", "recipient": RECIPIENT, "enabled": False,
    })
    for action in ("connect", "mail", "test", "disconnect"):
        stale = post(client, f"/settings/{action}", version="stale-version")
        assert assert_result(stale, "/settings") == "stale"
    assert delivery.status()["connected"]
    assert delivery.status()["version"] == "current-version"
    assert not client.cookies.get(OAUTH_COOKIE)
    assert provider_calls == []

    form = client.get("/settings")
    assert 'name="sender_confirmed" required' in form.text
    assert f"The approved Dot Relay sender is {SENDER}." in form.text
    assert "Dot Relay test received. ID" in form.text
    test_id = re.search(r'name="test_id" value="(test-[a-f0-9]{32})"', form.text).group(1)
    fields = {"version": "current-version", "test_id": test_id}
    for rejected in ({}, {"sender_confirmed": "off"}):
        response = post(client, "/settings/test", **fields, **rejected)
        assert assert_result(response, "/settings") == "sender"
    assert provider_calls == []
    assert not delivery.status()["tested"]
    for expected in ("accepted", "duplicate"):
        response = post(client, "/settings/test", **fields, sender_confirmed="on")
        assert assert_result(response, "/settings") == expected
    assert delivery.status()["tested"]
    assert not delivery.status()["enabled"]
    assert provider_calls.count("https://gmail.googleapis.com/gmail/v1/users/me/messages/send") == 1
    settings = client.get("/settings")
    assert test_id in settings.text
    assert "fixture-refresh" not in settings.text
    assert "fixture-client-secret" not in settings.text

    assert_result(post(client, "/settings/disconnect", version=delivery.status()["version"]), "/settings")
    assert not delivery.status()["connected"]
    assert not delivery.status()["tested"]
    assert provider_calls.count("https://gmail.googleapis.com/gmail/v1/users/me/messages/send") == 1


def test_netdata_fixed_source_and_single_interval(relay):
    from app.modules import netdata

    client, calls, _ = relay
    path = "/modules/netdata"
    form = client.get(path).text
    assert "More frequent checks" not in form and 'name="fast_' not in form
    assert 'value="360"' in form
    assert re.search(r'<input type="url"[^>]+readonly', form)
    assert "More frequent checks" in client.get("/modules/tibo").text
    data = {"url": netdata.URL, "interval_minutes": "420", "enabled": "on"}
    for invalid in [{"fast_start": "10:00"}, {"fast_interval_minutes": "1"},
                    {"url": "https://example.invalid"}, {"interval_minutes": "0"},
                    {"interval_minutes": "1441"}]:
        assert assert_result(post(client, path + "/settings", **(data | invalid)), path) == "schedule"
    assert not database.get_module("netdata")["enabled"]
    assert assert_result(post(client, path + "/settings", **data), path) == "saved"
    row = database.get_module("netdata")
    assert row["enabled"] and row["interval_minutes"] == 420
    assert calls == []


def test_netdata_report_history_and_dashboard_filters(relay, monkeypatch):
    from app import scheduler
    from app.modules import netdata

    client, calls, _ = relay
    clock = [1_900_000_000]
    monkeypatch.setattr(database, "request_time", lambda: clock[0])
    database.toggle("netdata", True)
    alert = dict(name="db_lag", chart="demo.db", summary="<script>demo</script>",
                 status="CRITICAL", changed_at=clock[0] - 60)
    with database.connection(write=True) as db:
        db.execute("""INSERT INTO signals(slug,source_id,title,body,url,published_at,
                      created_at,action,status) VALUES('tibo','1','Fictional post','Demo',
                      'https://example.invalid','2030-01-01T01:00:00Z',?,'NEW','accepted')""",
                   (clock[0] - 1,))
    monkeypatch.setattr(netdata, "collect", lambda _: [alert])
    scheduler._poll("netdata", netdata, 10)
    with database.connection(write=True) as db:
        db.execute("UPDATE signals SET title='Legacy title' WHERE action='DIGEST'")
    dashboard = client.get("/").text
    assert "Critical · 1" in dashboard and "Fictional post" in dashboard
    assert "Netdata · Open alerts: 1" in dashboard and "Legacy title" not in dashboard
    assert "Fictional post" not in client.get("/?source=netdata").text
    assert "db_lag" not in client.get("/?source=tibo").text
    report = client.get("/modules/netdata").text
    assert "Netdata · Open alerts: 1" in report and "Legacy title" not in report
    assert "db_lag" in report and "Email preview" in report
    assert "&lt;script&gt;demo&lt;/script&gt;" in report and "<script>demo" not in report
    assert "Last status change 2030-03-17 18:45:40" in report

    def fail(_):
        raise ValueError("private source error")

    clock[0] += 360 * 60
    monkeypatch.setattr(netdata, "collect", fail)
    scheduler._poll("netdata", netdata, 10)
    failed = client.get("/").text
    assert "Last successful check" in failed and "private source error" not in failed
    assert "View report" not in failed
    clock[0] += 360 * 60
    monkeypatch.setattr(netdata, "collect", lambda _: [])
    scheduler._poll("netdata", netdata, 10)
    empty = client.get("/").text
    assert "No alerts · No mail sent" in empty and "View report" not in empty
    assert "db_lag" in client.get("/modules/netdata").text
    assert calls == []
