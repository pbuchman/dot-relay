import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import patch

import httpx

from app.modules import MODULES, tibo


def post(post_id, text, author="thsottiaux", **extra):
    return {
        "id": post_id,
        "text": text,
        "at": "2026-07-01T19:00:00+02:00",
        "url": f"https://x.com/{author}/status/{post_id}",
        **extra,
    }


def snapshot(tweets=(), **extra):
    return {
        "version": 1,
        "fetched_at": datetime.now(UTC).isoformat(),
        "profile": {"handle": "thsottiaux"},
        "stale": False,
        "tweets": list(tweets),
        **extra,
    }


def response(payload):
    return httpx.Response(
        200,
        headers={"Content-Type": "application/json; charset=utf-8"},
        stream=httpx.ByteStream(json.dumps(payload).encode()),
    )


class TiboTests(unittest.TestCase):
    def collect(self, handler, **config):
        original_client = httpx.Client
        transport = httpx.MockTransport(handler)
        with patch.object(tibo.httpx, "Client", side_effect=lambda **opts: original_client(transport=transport, **opts)):
            return tibo.collect(config)

    def test_posts_keep_replies_and_verified_context_without_duplicates(self):
        self.assertIs(MODULES["tibo"], tibo)

        def handler(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(str(request.url), tibo.URL)
            self.assertIn("DotRelay/1.0", request.headers["User-Agent"])
            self.assertIn("contact@example.test", request.headers["User-Agent"])
            return response(snapshot(
                [post("101", "Example reply", is_reply=True, kind="other"), post("102", "Example post")],
                radar_context=[
                    post("102", "Duplicate text"),
                    post("103", "Example context"),
                    post("104", "Different author", author="someone"),
                    post("105", "Mismatching URL ID", url="https://x.com/thsottiaux/status/106"),
                ],
                events=[post("107", "Feed operator's summary")],
            ))

        with patch.dict(os.environ, {"DOT_RELAY_CONTACT": "contact@example.test"}):
            records = self.collect(handler)
        self.assertEqual([record["external_id"] for record in records], ["101", "102", "103"])
        self.assertEqual(records[0], {
            "module": "tibo",
            "external_id": "101",
            "published_at": "2026-07-01T17:00:00+00:00",
            "title": "Example reply",
            "content": "Example reply",
            "url": "https://x.com/thsottiaux/status/101",
        })
        self.assertEqual(records[1]["content"], "Example post")

    def test_rejects_noncanonical_feed_urls_before_network_access(self):
        for url in (tibo.URL + "?q=1", tibo.URL + "/", tibo.URL.replace("https", "http"),
                    "https://codex-reset.com@outside.test/api/feed"):
            with self.subTest(url=url), self.assertRaises(tibo.FeedError):
                self.collect(lambda request: self.fail("Unexpected HTTP request"), url=url)

    def test_does_not_follow_redirects(self):
        def handler(request):
            self.assertEqual(str(request.url), tibo.URL)
            return httpx.Response(302, headers={"Location": "https://outside.example"})

        with self.assertRaisesRegex(tibo.FeedError, "HTTP 302"):
            self.collect(handler)

    def test_retry_after_seconds_and_http_date(self):
        until = format_datetime(datetime.now(UTC) + timedelta(minutes=4), usegmt=True)
        for value, expected in (("180", 180), (until, 240), ("invalid", None)):
            with self.subTest(value=value), self.assertRaisesRegex(tibo.FeedError, "HTTP 429") as result:
                self.collect(lambda request: httpx.Response(429, headers={"Retry-After": value}))
            if expected == 240:
                self.assertIn(result.exception.retry_after, range(239, 241))
            else:
                self.assertEqual(result.exception.retry_after, expected)

    def test_stale_snapshot_is_an_error_and_fresh_empty_snapshot_is_valid(self):
        old = (datetime.now(UTC) - timedelta(minutes=16)).isoformat()
        for payload in (snapshot(stale=True), snapshot(fetched_at=old)):
            with self.subTest(payload=payload), self.assertRaises(tibo.StaleFeedError):
                self.collect(lambda request: response(payload))
        self.assertEqual(self.collect(lambda request: response(snapshot())), [])

    def test_invalid_freshness_or_author_fails_validation(self):
        for payload in (
            snapshot(stale=None),
            snapshot(fetched_at="2026-07-01T19:00:00"),
            snapshot(profile={"handle": "another-user"}),
            snapshot([post("101", "Invalid post timestamp", at="yesterday")]),
        ):
            with self.subTest(payload=payload), self.assertRaises(tibo.FeedError):
                self.collect(lambda request: response(payload))

    def test_response_body_and_transport_errors(self):
        with patch.object(tibo, "MAX_BODY_BYTES", 10):
            with self.assertRaisesRegex(tibo.FeedError, "size limit"):
                self.collect(lambda request: response(snapshot()))

        with self.assertRaisesRegex(tibo.FeedError, "invalid JSON"):
            self.collect(lambda request: httpx.Response(
                200, headers={"Content-Type": "application/json"}, stream=httpx.ByteStream(b"{"),
            ))

        def timeout(request):
            raise httpx.ReadTimeout("synthetic timeout", request=request)

        with self.assertRaisesRegex(tibo.FeedError, "timed out"):
            self.collect(timeout)
