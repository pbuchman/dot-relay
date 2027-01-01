# Dot Relay architecture

The private web panel stores polling settings and manual requests in SQLite. A user systemd timer starts one scheduler process per minute. A separate monitor reads status and exports numeric health flags. The scheduler calls registered [source modules](modules.md), records changes and passes eligible signals to the mail adapter. Dot handles interpretation and notification after email delivery.

## Scheduling

Tibo starts enabled at five-minute intervals, all day. Tibo can have two optional daily windows sharing a faster interval. Windows use 24-hour Europe/Warsaw time, include the start, exclude the end and can cross midnight. Both occurrences of a repeated hour count. A missing hour contributes no checks. The scheduler evaluates real elapsed minutes against local wall time.

Intervals run from the start of the previous attempt. “Check now” queues a request for the next eligible tick. Repeated requests coalesce. A one-minute minimum and a source's Retry-After deadline apply even after an interval change, manual request or restart. The source calls the scheduler's `before_request` hook immediately before starting HTTP. The worker stores this time with subsecond precision in the run record and enforces a minimum of 60 seconds between request starts. If the timer arrives up to two seconds early, the worker waits outside SQLite and checks eligibility again. The displayed next time rounds the deadline up to whole seconds. Timer alignment, contention and outages can delay it. The module page warns when the last two attempts are separated by more than two current standard intervals plus one minute. Only one snapshot is fetched on recovery, so posts that already disappeared from a bounded source may be missed.

Pausing a module atomically cancels its pending mail and manual check without rewriting the saved intervals or windows. The scheduler takes an exclusive, nonblocking lock on `worker.lock`. Overlapping ticks exit without starting another worker. Each collection has a 15-second deadline. A failure records a fixed error category and leaves the previous snapshot intact. Other sources can still run. The tick targets a 48-second work budget and reserves at least 18 seconds before starting each mail attempt. The heartbeat records the end of a tick even when no poll was due. A fresh heartbeat alone says nothing about source freshness or mail acceptance.

## Storage and recovery

Run `python -m app.database init` as part of [deployment](deployment.md). The default database is `~/.local/state/dot-relay/relay.sqlite3`. Repeating initialization preserves settings, history and the queue. The application rejects newer schemas. Mail credentials live separately from the database. Keep the database and its journal private, outside code releases. There is no automatic history pruning in v1.

For Tibo, the first successful snapshot, including an empty one, establishes the baseline without queuing mail. Later snapshots compare the exact text of each module and source ID with its most recent revision. The first occurrence within a snapshot wins. New IDs create NEW signals. Changed text creates UPDATE signals. Metadata changes, disappearance and reappearance with identical text create no signals. An edit supersedes any pending retry of the prior text. The run result, new revisions and queue entries commit together.

### Netdata digests

A new Netdata row starts paused with one interval of 360 minutes (1–1440).
Initialization preserves existing settings and uses schema v1. The first
enabled check is due immediately. A manual check follows the same delivery
rules and restarts the interval when the attempt starts. There are no fast
windows. A failed read does not advance the last successful snapshot.

Each successful nonempty read creates one DIGEST, including the first and
unchanged reads. Its ID is `netdata-<runs.id>`. The worker writes the run
result and signal together under the SQLite write lock. Retries reuse that
signal. Every successful read supersedes older pending Netdata mail. Empty
reads store zero in the run and generate no mail.

Compare the chart and name on the single local node against the previous
successful run. A zero count means the previous set was empty. Otherwise
read that run's full alert list from its signal. Classify new, ongoing,
escalated, de-escalated and resolved instances. Resolved alerts appear in
mail only alongside open alerts. The first read makes no historical claims.

The panel and outgoing mail derive the English report title from the open
alert count, including for older reports and pending retries. This leaves
stored snapshots, report IDs and delivery records intact.

### Shared mail handling

If the mail configuration cannot be read, the worker leaves existing pending entries untouched and stops submitting mail. After recovery, it checks the saved configuration version against the current one before sending. New signals detected during the outage are recorded as skipped with `mail_unavailable` because they have no verified recipient. A known authorization loss still disables delivery until the account is reconnected.

| State | Meaning and recovery |
| --- | --- |
| `skipped` | Delivery was off, the account changed, the module paused or a newer revision replaced the pending one. Enabling delivery later never replays these signals. |
| `pending` | The worker checks the module and mail settings again before claiming the signal. Each queued message is bound to the mail configuration version captured at detection. |
| `inflight` | The worker committed the claim before calling Gmail. Pausing cannot recall a claimed submission. The adapter verifies its configuration version under the mail lock. |
| `accepted` | Gmail accepted the request. Confirm actual notification independently in Dot. |
| `rejected` | A definitive failure or exhausted safe retries. Check mail settings and authorization. |
| `unknown` | An ambiguous result or an interrupted claim. Check Gmail Sent and the Dot conversation before any manual action. |

Only explicit temporary failures before submission can retry, after one, two and four minutes. Other outcomes are terminal. After a crash, the next lock holder marks abandoned claims unknown and interrupted source runs failed. An interrupted source waits at least 60 seconds from recovery before another request because the exact time of its last request may be unavailable. This policy can miss a notification if the process died between claiming and sending. It prevents automatic duplicate submission in that case.

Run `python -m pytest -q tests/test_scheduler.py` for offline checks with a temporary database, simulated clock, synthetic source records and a fake mail adapter.
