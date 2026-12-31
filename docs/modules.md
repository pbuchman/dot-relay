# Source modules

Source modules fetch and normalize public source records. The scheduler calls `collect(config)` and handles polling intervals, persistence and delivery. Keep alert decisions outside the source adapter.

## Tibo on X

This module uses the public JSON feed maintained by [Codex Reset](https://codex-reset.com/). Its only feed URL is `https://codex-reset.com/api/feed`. The HTTP request identifies Dot Relay in `User-Agent`. Set `DOT_RELAY_CONTACT` to an operator contact intended to be shared with the feed maintainer. The scheduler allows at least a minute between requests.

The source publishes a bounded snapshot. Dot Relay reads `tweets`, including replies, and adds matching `radar_context` entries. The feed profile must be `thsottiaux`. Every accepted post URL must be `https://x.com/thsottiaux/status/<id>` with the same numeric post ID. The first entry in `tweets` takes precedence over duplicates in `radar_context`. Feed summaries, reset observations and classification labels stay outside the normalized records. Attribution and coverage depend on the upstream snapshot.

If Codex Reset marks its snapshot stale, or `fetched_at` is more than 15 minutes old, the module raises a freshness error. A fresh snapshot can contain zero matching records. The scheduler also receives the parsed delay in seconds when an HTTP error includes a valid `Retry-After` header.

## Add a source

1. Implement a module under `app/modules/` and register it in `app/modules/__init__.py`. Export `NAME`, `URL`, `validate_url(url)` a synchronous `collect(config)` and `source_line(signal)`. This last function rechecks the ID and URL before returning a fixed attribution and canonical source URL for email. Reject mismatches. Keep all untrusted text in the JSON record.
2. Return one dict per source record with `module`, `external_id`, `published_at`, `title`, `content` and `url`. Use a stable source-native string ID and a timezone-aware ISO 8601 timestamp. Keep content and provenance from the original source.
3. Check configured URLs against the source allowlist before requesting them. Call the optional `config["before_request"]` hook immediately before starting the request. This anchors the minimum interval to the HTTP request. Bound request time and response size. Raise an error on collection failure and make the retry delay available as an optional `retry_after` attribute in seconds.
4. Cover normal results, duplicate source records and failure cases with synthetic test records. Document the source attribution, publication scope, freshness signals and polling limits.
