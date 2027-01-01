# Dot Relay monitoring

The user timer runs `python -m app.health` once a minute. It checks the
release SHA and HTTP 200 on the private Unix socket, reads SQLite aggregates
and asks the local delivery module for its authorization state. There is no
external probe or test email. The exporter atomically replaces
`/var/lib/dot-relay-monitor/status.json` with integer flags and two Unix
timestamps. Its mode is 0640. The setgid directory (application user, group
`netdata`, 2750) gives the collector read access only to these aggregates
and test marker metadata. Keep application state, the socket, credentials,
recipients, source text and raw errors private.

## Installation and verification

On Ubuntu with the existing Netdata python.d plugin enabled, review
`deploy/netdata/` from the exact selected release. Have the authorized host
administrator run the following in a trusted staging directory before
starting the monitor. Set `APP_USER` to the unprivileged service account.

```sh
sudo sh deploy/netdata/install.sh "$APP_USER"
```

This one-time installer creates the export directory and installs only
`/usr/libexec/netdata/python.d/dotrelay.chart.py`,
`/etc/netdata/python.d/dotrelay.conf` and
`/etc/netdata/health.d/dotrelay_local.conf`. It refuses changed targets.
Review differences separately on upgrade. It leaves service state, shared
collectors, notification routes and global configuration untouched.

After [application deployment](deployment.md), verify the first export
before the administrator loads the new plugin and health rules through
the host's approved Netdata restart procedure. A health rules reload alone
does not discover a new Python collector. Check the user timer and the
local Agent API. These examples print only Dot Relay information.

```sh
systemctl --user show dot-relay-monitor.service -p Result -p ExecMainStatus
stat -c '%a %G %y' /var/lib/dot-relay-monitor/status.json
curl -fsS http://127.0.0.1:19999/api/v1/charts |
  jq '.charts[] | select(.context=="dotrelay_local.health") | {id,last_entry,update_every}'
curl -fsS 'http://127.0.0.1:19999/api/v1/alarms?all' |
  jq '.alarms[] | select(.name | startswith("dotrelay_")) | {name,status,value}'
```

Require a recent 0640 export with group netdata, an advancing chart every
15 seconds, and all 12 alarms registered. Confirm clear status after startup.
The missing collector rule needs a chart first. A collector that never
loaded, a stopped Agent or a host outage needs independent host monitoring.

## Alarm semantics

All alarm names begin with `dotrelay_`. Rules run every 15 seconds with
repeats disabled. Allow for the minute export cycle plus collection and
rule evaluation. Downstream notification delivery has its own latency.

| Alarm | Condition and action |
| --- | --- |
| `collector_missing` | Chart stopped updating for over 180 seconds. Inspect python.d. |
| `export_stale` | No valid snapshot for over 180 seconds. Check timer, directory and file mode. The collector retains its last good alarm flags. |
| `probe_failed` | The database or local channel status could not be read reliably. Check state and configuration privately. |
| `web_down` | Local health response failed or returned a different SHA after the first minute of exports. Check the web service. |
| `timer_stale` | Last scheduler tick older than 180 seconds. If no tick exists, allow 180 seconds from the first export. |
| `module_failures` | At least three consecutive failures in an enabled module. Inspect its run history. |
| `source_stale` | More than three normal polling intervals since the later of enabling and the last successful read. Quiet feeds count as healthy when reads succeed. This cannot detect an upstream mirror serving old data successfully. |
| `pending_overdue` | Oldest pending or in-flight delivery over five minutes old. Inspect the queue. |
| `unknown`, `rejected` | At least one such outcome in the last 24 hours. Reconcile unknown results before any manual resend. Expiry of this window does not prove delivery. |
| `auth_lost` | Local channel state requires reauthorization. A deliberately disconnected channel is healthy. Remote revocation is visible only once the application detects it. |
| `synthetic` | Temporary test marker. See below. |

## When the Netdata source is enabled

The existing module failure and freshness flags include this source.
A valid empty read refreshes it. Three consecutive failures raise the
failure flag. With a 360-minute interval, the freshness threshold is
strictly over 18 hours. No new exporter fields or Agent rules are required.
Keep independent monitoring for a host or Agent outage. The local digest
cannot report alerts it cannot read.

## Isolated alarm test

This can trigger a real Netdata notification through existing routes.
Run as the application user during an authorized test. Start with a clear
baseline, then observe `dotrelay_synthetic` in the same API as above.

```sh
cd "$HOME/.local/lib/dot-relay/current"
.venv/bin/python -m app.health --test-on
# Wait for WARNING, then clear the marker even if verification failed.
.venv/bin/python -m app.health --test-off
```

Verify CLEAR → WARNING → CLEAR and check that other Dot Relay flags did
not change due to the test. The collector checks only the metadata of the
0600 file `/var/lib/dot-relay-monitor/test-alarm`. It ignores the marker
after ten minutes. Remove it with `--test-off` before repeating. The test
leaves the status export, database and delivery channel untouched. Verify
external receipt separately if required.
