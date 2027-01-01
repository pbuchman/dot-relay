import json
from unittest.mock import Mock, patch

import httpx
import pytest

from app.modules import netdata


def alarm(**fields):
    return dict({"name": "space", "chart": "disks.a", "status": "WARNING",
                 "summary": "Low space", "last_status_change": 1900000000}, **fields)


def fetch(payload, *, code=200, before_request=None, headers=None):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    calls = []

    def handler(request):
        calls.append(request)
        assert len(calls) == 1
        assert request.method == "GET" and str(request.url) == netdata.URL
        assert request.headers["Accept-Encoding"] == "identity"
        if before_request:
            before_request.assert_called_once_with()
        if isinstance(payload, str):
            raise httpx.ReadTimeout("synthetic timeout")
        return httpx.Response(code, stream=httpx.ByteStream(raw),
                              headers={"Content-Type": "application/json; charset=utf-8", **(headers or {})})

    client = httpx.Client
    with patch.object(netdata.httpx, "Client", side_effect=lambda **opts:
                      client(transport=httpx.MockTransport(handler), **opts)) as factory:
        result = netdata.collect({"url": netdata.URL, "before_request": before_request})
    assert factory.call_args.kwargs["trust_env"] is False
    assert len(calls) == 1
    return result


def test_instances_minimal_fields_and_hook():
    records = fetch({"status": True, "hostname": "example.invalid", "alarms": {
        "a": alarm(info="unneeded metadata"),
        "b": alarm(chart="disks.b", status="CRITICAL", last_status_change=0, summary=None),
        "dup": alarm(),
    }}, before_request=Mock())
    assert records == [
        dict(name="space", chart="disks.a", status="WARNING", summary="Low space", changed_at=1900000000),
        dict(name="space", chart="disks.b", status="CRITICAL", summary="space", changed_at=None),
    ]
    assert fetch({"status": True, "alarms": {}}) == []


@pytest.mark.parametrize("bad", [
    b"{", b'{"alarms":{},"status":true,"alarms":{}}', None, [], {}, {"status": True},
    {"alarms": {}}, {"status": False, "alarms": {}}, {"status": 1, "alarms": {}},
    {"status": True, "alarms": []},
    {"status": True, "alarms": {"a": alarm(), "b": alarm(status="CRITICAL")}},
    *({"status": True, "alarms": {"a": alarm(), "bad": value}}
      for value in (None, {}, alarm(name=""), alarm(chart=None), alarm(status="CLEAR"))),
])
def test_bad_or_partial_response_is_not_a_recovery(bad):
    with pytest.raises(ValueError):
        fetch(bad)


def test_redaction_does_not_merge_instances():
    summary = "bad\x00\nsite https://example.invalid/path a@example.invalid 2001:db8::1 " + "x" * 500
    records = fetch({"status": True, "alarms": {
        str(n): alarm(chart=f"node.192.0.2.{n}", summary=summary) for n in (1, 2)
    }})
    assert len({r["chart"] for r in records}) == 2
    for record in records:
        assert len(record["summary"]) <= 300
        assert all(s not in str(record) for s in ("192.0.2", "example.invalid", "db8", "\\x00", "\\n"))


@pytest.mark.parametrize("private", [
    "api.alpha.example.invalid:8080/private", "node.demo-network.ts.net",
    "service.alpha.example", "url_https://example.invalid/path",
    "local-node:8080/private", "worker.internal", "service_name:9443",
    "password='synthetic words'", "API_KEY = demoValue", "Authorization: Bearer synthetic",
    '"access_token":"synthetic"', "Bearer synthetic",
])
def test_endpoints_and_credentials_are_hidden_in_all_fields(private):
    row = alarm(name=private, chart=private, summary=f"Failed {private}")
    one = fetch({"status": True, "alarms": {"a": row}})[0]
    assert one["summary"] in ("Failed [address]", "[redacted]")
    assert one["chart"].startswith(("[address]~", "[redacted]~"))
    assert one["name"] == one["chart"]
    assert fetch({"status": True, "alarms": {"a": row}}) == [one]


@pytest.mark.parametrize("chart", ["system.cpu", "system.net", "disk.io", "app.fds_open_limit"])
def test_chart_names_survive_redaction(chart):
    assert fetch({"status": True, "alarms": {"a": alarm(chart=chart)}})[0]["chart"] == chart


def test_fixed_target_and_attribution():
    signal = dict(external_id="netdata-1", url=netdata.URL)
    assert netdata.source_line(signal) == "Source: local Netdata Agent."
    with patch.object(netdata.httpx, "Client") as client:
        for url in (netdata.URL + "?all", "http://example.invalid/"):
            with pytest.raises(ValueError):
                netdata.collect({"url": url})
            with pytest.raises(ValueError):
                netdata.source_line(dict(signal, url=url))
        client.assert_not_called()
    for bad in ("netdata-0", "netdata-01", "netdata-1\n", "12"):
        with pytest.raises(ValueError):
            netdata.source_line(dict(signal, external_id=bad))


def test_transport_errors_and_limits():
    ok = {"status": True, "alarms": {}}
    with pytest.raises(ValueError):
        fetch(ok, code=302, headers={"Location": "https://example.invalid/"})
    with pytest.raises(ValueError):
        fetch(ok, code=503)
    with pytest.raises(ValueError):
        fetch(ok, headers={"Content-Type": "text/html"})
    with pytest.raises(ValueError):
        fetch(ok, headers={"Content-Encoding": "br"})
    with pytest.raises(httpx.ReadTimeout):
        fetch("timeout")
    with patch.object(netdata, "MAX_BODY_BYTES", 10), pytest.raises(ValueError):
        fetch(ok)
