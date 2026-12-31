"""Private Tailscale Serve boundary. Production listens on the owner's Unix socket only."""
import os
import secrets
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse

COOKIE = "__Host-relay-csrf"


def authorized(request, origin, demo):
    if request.url.path == "/healthz" and request.headers.getlist("host") == ["localhost"]:
        return request.method == "GET"
    target = urlsplit(origin)
    if request.headers.getlist("host") != [target.netloc] or not target.netloc:
        return False
    if demo:
        return (target.hostname == "127.0.0.1" and request.client is not None
                and request.client.host == "127.0.0.1" and request.method == "GET"
                and not request.url.path.startswith("/auth/"))
    owner = os.getenv("DOT_RELAY_OWNER", "")
    return (target.scheme == "https" and bool(owner)
            and request.headers.getlist("tailscale-user-login") == [owner])


def private_app():
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        origin = os.getenv("DOT_RELAY_ORIGIN", "").rstrip("/")
        demo = os.getenv("DOT_RELAY_DEMO") == "1"
        denied = PlainTextResponse("Brak dostępu.", 403)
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
