"""One local Netdata node. Keep the complete comparison in SQLite, bound the mail."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Warsaw")
CHANGES = {
    "initial": "first read",
    "new": "new",
    "ongoing": "still active",
    "escalated": "escalated to critical",
    "deescalated": "de-escalated to warning",
}


def _key(alert):
    return alert["chart"], alert["name"]


def build(items, previous=(), previous_at=None):
    old = {_key(a): a for a in previous}
    alerts = []
    for item in sorted(items, key=lambda a: (a["status"], _key(a))):
        before = old.pop(_key(item), None)
        if previous_at is None:
            change = "initial"
        elif not before:
            change = "new"
        elif before["status"] == item["status"]:
            change = "ongoing"
        else:
            change = "escalated" if item["status"] == "CRITICAL" else "deescalated"
        alerts.append(dict(item, change=change))
    critical = sum(a["status"] == "CRITICAL" for a in alerts)
    return json.dumps(dict(alerts=alerts, resolved=list(old.values()), previous_at=previous_at,
                           critical=critical, warning=len(alerts) - critical), ensure_ascii=False)


def decode(body):
    return json.loads(body)


def title(count):
    return f"Netdata · Open alerts: {count}"


def _time(stamp):
    return datetime.fromtimestamp(stamp, ZONE).strftime("%Y-%m-%d %H:%M %Z")


def preview(report):
    lines = [f"Open alerts: {len(report['alerts'])}. Critical: {report['critical']}. "
             f"Warnings: {report['warning']}."]
    if report["previous_at"] is not None:
        lines.append(f"Previous successful read: {_time(report['previous_at'])}. "
                     f"Resolved: {len(report['resolved'])}.")
    remaining = len(report["alerts"]) + len(report["resolved"])
    length = sum(len(line) + 1 for line in lines)
    for group in ("alerts", "resolved"):
        for alert in report[group]:
            state = "resolved" if group == "resolved" else CHANGES[alert["change"]]
            line = (f"{alert['status']} · {state} · {alert['summary']} "
                    f"({alert['chart']} / {alert['name']})")
            if group == "alerts" and alert["changed_at"]:
                line += f" · last status change: {_time(alert['changed_at'])}"
            if length + len(line) + 1 > 7900:
                lines.append(f"Omitted descriptions: {remaining}. Full list in the Dot Relay panel.")
                return "\n".join(lines)
            lines.append(line)
            length += len(line) + 1
            remaining -= 1
    return "\n".join(lines)
