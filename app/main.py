"""Small owner-only control panel for the scheduler and its single destination."""
import hashlib
import os
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import database, delivery, digests
from app.access import private_app
from app.modules import MODULES

BASE = Path(__file__).resolve().parent
GOOGLE_COOKIE = "__Host-relay-google"
app = private_app()
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
templates = Jinja2Templates(directory=BASE / "templates")

NOTICES = {
    "saved": "Schedule saved.",
    "paused": "Checks paused.",
    "resumed": "Checks resumed.",
    "duplicate": "This test has already been requested. Check the recorded result below.",
    "queued": "Check scheduled for the next eligible cycle.",
    "mail": "Mail settings saved.",
    "connected": "Gmail connected. Verify receipt of a test message before enabling delivery.",
    "disconnected": "Gmail disconnected and automatic delivery stopped.",
    "accepted": "Gmail accepted the test. Check your Dot chat for the same test ID.",
}
PROBLEMS = {
    "schedule": "Could not save changes. Check the source URL, intervals, and time windows.",
    "unavailable": "Resume checks before requesting one.",
    "stale": "Settings have changed. Review the current values.",
    "oauth": "Could not verify the account. Check which account you selected and try connecting again.",
    "config": "Check the Gmail connection, Dot address, and test result.",
    "sender": "Confirm that the sender matches the ChatGPT account that owns your dot.",
    "rejected": "Test rejected. Check the connection and the Dot address.",
    "retry": "Could not connect to Gmail. Try again later.",
    "unknown": "Test outcome unknown. Check Gmail Sent and your Dot chat before retrying.",
}


def local_time(value):
    if not value:
        return "—"
    if isinstance(value, str):
        stamp = datetime.fromisoformat(value)
    else:
        stamp = datetime.fromtimestamp(value, UTC)
    return stamp.astimezone(database.ZONE).strftime("%Y-%m-%d %H:%M:%S")


def relative(value):
    if not value:
        return "—"
    delta = int(value - database.now())
    if abs(delta) < 1:
        return "now"
    seconds = abs(delta)
    delay = f"{seconds // 60} min" if seconds >= 60 else f"{seconds} s"
    return f"in {delay}" if delta > 0 else f"{delay} ago"


templates.env.filters.update(local_time=local_time, ago=relative, digest=digests.decode,
                             preview=digests.preview)
templates.env.globals["alert_changes"] = digests.CHANGES
templates.env.globals["digest_title"] = digests.title


def render(request, page, **extra):
    result = request.query_params.get("result")
    status = database.get_status()
    source = request.query_params.get("source")
    if source not in MODULES:
        source = None
    signals = []
    for m in status["modules"]:
        m["name"] = m["slug"].capitalize()
        m["latest"] = next(iter(database.recent_runs(m["slug"], 1)), None)
        if page == "dashboard":
            recent = database.recent_signals(m["slug"], 5)
            if m["slug"] == "netdata":
                extra["netdata"] = m
                if recent and m["latest"] and recent[0]["source_id"] == f"netdata-{m['latest']['id']}":
                    m["report"] = recent[0]
            if not source or m["slug"] == source:
                signals.extend(recent)
    signals.sort(key=lambda s: s["id"], reverse=True)
    mail = delivery.status()
    mail["sender"] = mail["sender"] or os.environ.get("DOT_RELAY_SENDER", "")
    values = dict(demo=request.state.demo, csrf=request.state.csrf, now=database.now(),
                  notice=NOTICES.get(result, ""), problem=PROBLEMS.get(result, ""),
                  sha=os.environ.get("DOT_RELAY_SHA", ""), status=status, mail=mail,
                  signals=signals[:5], source=source)
    values.update(extra)
    return templates.TemplateResponse(request=request, name=f"{page}.html", context=values)


@app.get("/")
def dashboard(request: Request):
    return render(request, "dashboard")


def known_module(slug: str):
    if slug not in MODULES:
        raise HTTPException(404)
    return slug


@app.get("/modules/{slug}")
def detail(request: Request, slug: str = Depends(known_module)):
    module = database.get_module(slug)
    module["name"] = slug.capitalize()
    runs = database.recent_runs(slug)
    signals = database.recent_signals(slug)
    if slug == "netdata":
        reports = {s["source_id"]: s for s in signals}
        for run in runs:
            run["report"] = reports.get(f"netdata-{run['id']}")
    for newer, older in zip(runs, runs[1:]):
        newer["gap"] = newer["started_at"] - older["started_at"] > 2 * module["interval_minutes"] * 60 + 60
    return render(request, "module", module=module, runs=runs, signals=signals)


@app.get("/settings")
def settings(request: Request):
    prompt = (BASE.parent / "prompts/dot.md").read_text()
    sender = delivery.status()["sender"] or os.environ.get("DOT_RELAY_SENDER", "")
    if sender:
        prompt = f"The approved Dot Relay sender is {sender}.\n\n" + prompt
    return render(request, "settings", prompt=prompt, test_id="test-" + uuid4().hex)


async def form_data(request: Request):
    form = await request.form()
    csrf = form.get("csrf", "")
    if not (csrf.isascii() and secrets.compare_digest(csrf, request.state.csrf)):
        raise HTTPException(403)
    return form


def result(where, key):
    return RedirectResponse(f"{where}?result={key}", status_code=303)


@app.post("/modules/{slug}/settings")
def schedule(slug: str = Depends(known_module), form=Depends(form_data)):
    try:
        if slug == "netdata" and (any(k.startswith("fast_") for k in form)
                                  or form.getlist("url") != [MODULES[slug].URL]):
            return result(f"/modules/{slug}", "schedule")
        database.save_settings(slug, enabled=form.get("enabled") == "on",
            interval_minutes=int(form["interval_minutes"]),
            fast_interval_minutes=int(form.get("fast_interval_minutes", "1")),
            url=form["url"].strip(), **{key: form.get(key, "") for key in
            ("fast_start", "fast_end", "fast_start2", "fast_end2")})
    except (ValueError, KeyError):
        return result(f"/modules/{slug}", "schedule")
    return result(f"/modules/{slug}", "saved")


@app.post("/modules/{slug}/toggle")
def toggle(slug: str = Depends(known_module), form=Depends(form_data)):
    enabled = form.get("enabled") == "on"
    database.toggle(slug, enabled)
    return result("/", "resumed" if enabled else "paused")


@app.post("/modules/{slug}/check")
def check(slug: str = Depends(known_module), form=Depends(form_data)):
    try:
        database.check_now(slug)
    except ValueError:
        return result(f"/modules/{slug}", "unavailable")
    return result(f"/modules/{slug}", "queued")


def auth_binding(state):
    return hashlib.sha256(state.encode()).hexdigest()


@app.post("/settings/{action}")
def mail_action(action: str, form=Depends(form_data)):
    version = form.get("version")
    current = delivery.status()
    if version != current["version"]:
        return result("/settings", "stale")
    try:
        if action == "connect":
            location = delivery.start_oauth(expected_version=version)
            state = parse_qs(urlsplit(location).query)["state"][0]
            response = RedirectResponse(location, 303)
            response.set_cookie(GOOGLE_COOKIE, auth_binding(state), max_age=600, secure=True,
                                httponly=True, samesite="lax")
            return response
        if action == "mail":
            delivery.configure(form.get("recipient", ""), form.get("enabled") == "on",
                               expected_version=version)
            return result("/settings", "mail")
        if action == "disconnect":
            delivery.disconnect(expected_version=version)
            return result("/settings", "disconnected")
        if action == "test":
            test_id = form.get("test_id", "")
            if not re.fullmatch("test-[0-9a-f]{32}", test_id):
                return result("/settings", "stale")
            if test_id == current.get("last_test_id"):
                return result("/settings", "duplicate")
            if form.getlist("sender_confirmed") != ["on"]:
                return result("/settings", "sender")
            test = dict(module="tibo", external_id=test_id,
                        published_at=datetime.now(UTC).isoformat(),
                        title="Dot Relay connection test",
                        content="Synthetic test with no information about usage limit changes or resets.",
                        url="https://codex-reset.com/")
            return result("/settings", delivery.send(test, "TEST", version))
    except delivery.DeliveryError as exc:
        return result("/settings", "stale" if str(exc) == "stale" else "config")
    raise HTTPException(404)


@app.get("/auth/callback")
def callback(request: Request):
    state = request.query_params.get("state", "")
    code = request.query_params.get("code", "")
    bound = request.cookies.get(GOOGLE_COOKIE, "")
    key = "oauth"
    if code and state and bound.isascii() and secrets.compare_digest(bound, auth_binding(state)):
        try:
            delivery.finish_oauth(code, state)
            key = "connected"
        except delivery.DeliveryError:
            pass
    response = result("/settings", key)
    response.delete_cookie(GOOGLE_COOKIE, secure=True, httponly=True, samesite="lax")
    return response
