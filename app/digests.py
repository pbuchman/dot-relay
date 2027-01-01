"""One local Netdata node. Keep the complete comparison in SQLite, bound the mail."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Warsaw")
CHANGES = {
    "initial": "pierwszy odczyt",
    "new": "nowy",
    "ongoing": "nadal aktywny",
    "escalated": "wzrost do krytycznego",
    "deescalated": "spadek do ostrzeżenia",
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


def _time(stamp):
    return datetime.fromtimestamp(stamp, ZONE).strftime("%d.%m.%Y %H:%M %Z")


def preview(body):
    report = decode(body)
    lines = [f"Otwarte alerty: {len(report['alerts'])}. Krytyczne: {report['critical']}. "
             f"Ostrzeżenia: {report['warning']}."]
    if report["previous_at"] is not None:
        lines.append(f"Poprzedni udany odczyt: {_time(report['previous_at'])}. "
                     f"Rozwiązane: {len(report['resolved'])}.")
    remaining = len(report["alerts"]) + len(report["resolved"])
    length = sum(len(line) + 1 for line in lines)
    for group in ("alerts", "resolved"):
        for alert in report[group]:
            state = "rozwiązany" if group == "resolved" else CHANGES[alert["change"]]
            line = (f"{alert['status']} · {state} · {alert['summary']} "
                    f"({alert['chart']} / {alert['name']})")
            if group == "alerts" and alert["changed_at"]:
                line += f" · ostatnia zmiana stanu: {_time(alert['changed_at'])}"
            if length + len(line) + 1 > 7900:
                lines.append(f"Pominięte opisy: {remaining}. Pełna lista w panelu Dot Relay.")
                return "\n".join(lines)
            lines.append(line)
            length += len(line) + 1
            remaining -= 1
    return "\n".join(lines)
