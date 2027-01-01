"""Collect public posts attributed to Tibo by the Codex Reset feed."""

import json
import math
import os
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from time import monotonic

import httpx

NAME = "tibo"
URL = "https://codex-reset.com/api/feed"
AUTHOR = "thsottiaux"
USER_AGENT = "DotRelay/1.0 (+https://github.com/pbuchman/dot-relay)"
MAX_BODY_BYTES = 1024 * 1024
MAX_FEED_AGE = timedelta(minutes=15)
MAX_CLOCK_SKEW = timedelta(minutes=2)
REQUEST_DEADLINE_SECONDS = 12
POST_ID = re.compile(r"[1-9][0-9]{0,19}")


class FeedError(Exception):
    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class StaleFeedError(FeedError):
    """The publisher has not confirmed that this snapshot is current."""


def validate_url(url: str) -> bool:
    return url == URL


def source_line(signal):
    """Check persisted source IDs and links again at the mail boundary."""
    source_id = signal["external_id"]
    url = f"https://x.com/{AUTHOR}/status/{source_id}"
    if not POST_ID.fullmatch(source_id) or signal["url"] != url:
        raise ValueError("unexpected Tibo post")
    return f"Source: @{AUTHOR} (Tibo) on X, via Codex Reset. {url}"


def collect(config: dict) -> list[dict]:
    url = config.get("url", URL)
    if not validate_url(url):
        raise FeedError("Unsupported Tibo feed URL")

    contact = os.getenv("DOT_RELAY_CONTACT", "").strip()
    if contact and (not contact.isascii() or not contact.isprintable() or len(contact) > 200):
        raise FeedError("Invalid Tibo feed contact header value")
    user_agent = f"{USER_AGENT} ({contact})" if contact else USER_AGENT
    return _parse_feed(_fetch_feed(url, user_agent, config.get("before_request")), datetime.now(UTC))


def _fetch_feed(url: str, user_agent: str, before_request=None) -> object:
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "identity",
        "User-Agent": user_agent,
    }
    deadline = monotonic() + REQUEST_DEADLINE_SECONDS
    try:
        with httpx.Client(timeout=5.0, follow_redirects=False, trust_env=False) as client:
            if before_request:
                before_request()
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code != 200:
                    raise FeedError(
                        f"Tibo feed returned HTTP {response.status_code}",
                        _retry_after(response.headers.get("Retry-After")),
                    )
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip()
                if content_type.lower() != "application/json":
                    raise FeedError("Tibo feed returned an unexpected content type")
                if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
                    raise FeedError("Tibo feed returned an unexpected content encoding")

                body = bytearray()
                for chunk in response.iter_raw():
                    if monotonic() >= deadline:
                        raise FeedError("Tibo feed request exceeded its deadline")
                    if len(body) + len(chunk) > MAX_BODY_BYTES:
                        raise FeedError("Tibo feed response exceeded the size limit")
                    body.extend(chunk)
    except httpx.TimeoutException:
        raise FeedError("Tibo feed request timed out") from None
    except httpx.HTTPError:
        raise FeedError("Tibo feed request failed") from None

    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise FeedError("Tibo feed returned invalid JSON") from None


def _retry_after(value: str | None) -> int | None:
    if value is None:
        return None
    value = value.strip()
    if value.isascii() and value.isdecimal():
        try:
            return int(value)
        except ValueError:
            return None
    try:
        until = parsedate_to_datetime(value)
        if until.tzinfo is None:
            return None
        return max(0, math.ceil((until - datetime.now(UTC)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None


def _timestamp(value: object, field: str) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() is not None:
                return parsed.astimezone(UTC)
        except (ValueError, OverflowError):
            pass
    raise FeedError(f"Tibo feed has an invalid {field} timestamp")


def _parse_feed(payload: object, now: datetime) -> list[dict]:
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise FeedError("Unsupported Tibo feed format")
    if payload.get("stale") is True:
        raise StaleFeedError("Tibo feed marked its snapshot stale")
    if payload.get("stale") is not False:
        raise FeedError("Tibo feed is missing snapshot freshness status")
    fetched_at = _timestamp(payload.get("fetched_at"), "fetched_at")
    if fetched_at < now - MAX_FEED_AGE:
        raise StaleFeedError("Tibo feed snapshot is older than 15 minutes")
    if fetched_at > now + MAX_CLOCK_SKEW:
        raise FeedError("Tibo feed snapshot timestamp is in the future")

    profile = payload.get("profile")
    if not isinstance(profile, dict) or profile.get("handle") != AUTHOR:
        raise FeedError("Tibo feed has an unexpected author profile")

    posts = {}
    for collection in (payload.get("tweets"), payload.get("radar_context", [])):
        if not isinstance(collection, list):
            raise FeedError("Tibo feed has an invalid post collection")
        for item in collection:
            if not isinstance(item, dict):
                raise FeedError("Tibo feed has an invalid post entry")
            post_id = item.get("id")
            if not isinstance(post_id, str) or not POST_ID.fullmatch(post_id):
                raise FeedError("Tibo feed has an invalid post ID")
            url = f"https://x.com/{AUTHOR}/status/{post_id}"
            if item.get("url") != url or post_id in posts:
                continue
            content = item.get("text")
            if not isinstance(content, str):
                raise FeedError("Tibo feed has invalid post text")
            posts[post_id] = {
                "module": NAME,
                "external_id": post_id,
                "published_at": _timestamp(item.get("at"), "post").isoformat(),
                "title": " ".join(content.split())[:100] or "Tibo · X",
                "content": content,
                "url": url,
            }
    return list(posts.values())
