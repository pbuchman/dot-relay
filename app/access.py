"""Private Tailscale Serve boundary. Production listens on the owner's Unix socket only."""
import os
import secrets
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

COOKIE = "__Host-relay-csrf"


def authorized(request, origin, demo):
    target = urlsplit(origin)
    headers = request.headers
    if demo:
        return (headers.getlist("host") == [target.netloc]
                and target.hostname == "127.0.0.1" and request.client is not None
                and request.client.host == "127.0.0.1" and request.method == "GET"
                and not request.url.path.startswith("/auth/"))

    # Uvicorn with proxy headers off reports the Unix listener as (path, None).
    # Serve rewrites Host to localhost and puts the HTTPS authority in X-Forwarded-Host.
    runtime = os.getenv("XDG_RUNTIME_DIR", "")
    if (not runtime or request.client is not None
            or request.scope.get("server") != (f"{runtime}/dot-relay/web.sock", None)
            or headers.getlist("host") != ["localhost"] or "tailscale-funnel-request" in headers):
        return False
    if (request.scope["path"] == "/healthz" and request.method == "GET"
            and not any(k.startswith(("x-forwarded-", "tailscale-")) for k in headers)):
        return True
    owner = os.getenv("DOT_RELAY_OWNER", "")
    return (target.scheme == "https" and bool(target.netloc) and bool(owner)
            and headers.getlist("x-forwarded-proto") == ["https"]
            and headers.getlist("x-forwarded-host") == [target.netloc]
            and headers.getlist("tailscale-user-login") == [owner])


def private_app():
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        origin = os.getenv("DOT_RELAY_ORIGIN", "").rstrip("/")
        demo = os.getenv("DOT_RELAY_DEMO") == "1"
        denied = PlainTextResponse("Access denied.", 403)
        if not authorized(request, origin, demo):
            return denied
        csrf = request.cookies.get(COOKIE, "")
        if request.method == "POST":
            if (request.headers.getlist("origin") != [origin] or len(csrf) != 43
                    or request.headers.get("content-type", "").split(";")[0] !=
                    "application/x-www-form-urlencoded"):
                return denied
        request.state.csrf = csrf if len(csrf) == 43 and csrf.isascii() else secrets.token_urlsafe(32)
        request.state.demo = demo
        response = await call_next(request)
        if not demo and not csrf and request.method == "GET" and response.status_code == 200 and (
            response.headers.get("content-type", "").startswith("text/html")
        ):
            response.set_cookie(COOKIE, request.state.csrf, secure=True, httponly=True, samesite="strict")
        response.headers.update({
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                       "object-src 'none'; form-action 'self' https://accounts.google.com",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer" if request.url.path.startswith("/auth/") else "same-origin",
        })
        return response

    @app.get("/healthz")
    def health():
        return {"ok": True, "sha": os.getenv("DOT_RELAY_SHA", "development")}

    return app
