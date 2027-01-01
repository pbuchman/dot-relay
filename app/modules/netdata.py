"""Read the complete raised-alert snapshot from this machine's Netdata Agent."""

import hashlib
import json
import re
import unicodedata

import httpx

NAME = "netdata"
URL = "http://127.0.0.1:19999/api/v1/alarms"
MAX_BODY_BYTES = 4 * 1024 * 1024
_ENDPOINT = re.compile(
    r"(?i)://|@|(?:[0-9]{1,3}\.){3}[0-9]{1,3}|(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}"
    r"|[a-z0-9.-]:[0-9]{1,5}\b"
    r"|\.(?:invalid|test|localhost|local|internal|lan|home|ts\.net|org|com|dev|pl)\b"
    r"|(?:[a-z0-9-]{1,63}\.){2}[a-z]{2,63}\b"
)
_CREDENTIAL = re.compile(
    r"(?i)(?:password|passwd|passphrase|pwd|api[-_]?key|token|secret|authorization|credential)"
    r"""['"]?\s*[:=]|\bbearer\s+"""
)


def validate_url(url):
    return url == URL


def source_line(signal):
    if not validate_url(signal["url"]) or not re.fullmatch(r"netdata-[1-9][0-9]*", signal["external_id"]):
        raise ValueError("Unexpected Netdata report")
    return "Source: local Netdata Agent."


def _text(value, *, identifier=False):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing Netdata text")
    clean = "".join(" " if unicodedata.category(c).startswith("C") else c for c in value)
    # Mask an entire endpoint, including its path and query. Keep two-part
    # chart IDs such as system.cpu unless they carry an address marker.
    if _CREDENTIAL.search(clean):
        clean = "[redacted]"
    else:
        clean = " ".join("[address]" if _ENDPOINT.search(word) else word for word in clean.split())
    if not clean:
        raise ValueError("Invalid Netdata text")
    if identifier and (clean != value or len(clean) > 160):
        # Distinguish charts even if both include a redacted address.
        suffix = hashlib.sha256(value.encode()).hexdigest()[:16]
        return f"{clean[:143]}~{suffix}"
    return clean[:300]


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate Netdata field")
    return result


def _parse(body):
    snapshot = json.loads(body, object_pairs_hook=_unique_pairs)
    if not isinstance(snapshot, dict) or snapshot.get("status") is not True:
        raise ValueError("Netdata health is unavailable")
    alarms = snapshot.get("alarms")
    if not isinstance(alarms, dict):
        raise ValueError("Missing Netdata alarms")
    records = {}
    for alarm in alarms.values():
        if not isinstance(alarm, dict) or alarm.get("status") not in ("WARNING", "CRITICAL"):
            raise ValueError("Invalid raised alert")
        name = _text(alarm.get("name"), identifier=True)
        chart = _text(alarm.get("chart"), identifier=True)
        changed = alarm.get("last_status_change")
        # Leave room to convert the latest displayable UTC time to Warsaw time.
        if type(changed) is not int or not 0 < changed < 253402210800:
            changed = None
        record = dict(name=name, chart=chart, status=alarm["status"],
                      summary=_text(alarm.get("summary") or name), changed_at=changed)
        if records.setdefault((chart, name), record) != record:
            raise ValueError("Conflicting Netdata instances")
    return list(records.values())


def collect(config):
    if not validate_url(config.get("url", URL)):
        raise ValueError("Unsupported Netdata URL")
    headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
    body = bytearray()
    with httpx.Client(timeout=5.0, trust_env=False, follow_redirects=False) as client:
        before_request = config.get("before_request")
        if before_request:
            before_request()
        with client.stream("GET", URL, headers=headers) as response:
            if response.status_code != 200:
                raise ValueError("Netdata HTTP failure")
            media_type = response.headers.get("Content-Type", "").partition(";")[0]
            encoding = response.headers.get("Content-Encoding", "identity")
            if media_type.strip().lower() != "application/json" or encoding.strip().lower() != "identity":
                raise ValueError("Unexpected Netdata content")
            for chunk in response.iter_raw():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise ValueError("Netdata response too large")
                body.extend(chunk)
    return _parse(body)
