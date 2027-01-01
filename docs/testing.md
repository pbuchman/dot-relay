# Testing Dot Relay

Run the suite with Python 3.12 and the packages pinned by the lock file.
Use a temporary database, simulated time and synthetic provider responses for
development and CI.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q
```

| Area | Evidence to collect |
| --- | --- |
| Feed | Same-author IDs and links, replies, duplicate rows and stale or malformed responses |
| Netdata | Fixed URL, disabled engine, malformed data, redaction, repeated and empty snapshots, manual reads, retries, level changes and rollback of a failed write |
| Scheduler | Normal cadence, crossing midnight and repeated or skipped Warsaw hours, manual check and upstream backoff |
| Signals | Baseline suppression, deduplication, text edit, pause, recovery after interrupted work and uncertain submission |
| Delivery | Fake Gmail responses with accepted, rejected, safe retry and unknown outcomes |
| Owner access | Private socket health, Serve forwarding with port, absent or duplicate headers, wrong owner, Funnel and direct TCP rejection |
| Demo | Production views on loopback, fictional snapshot, unchanged state after a rejected write and no provider calls |
| Deployment and monitoring | Exact release health, timers, rollback and health export |

## Git history and CI

Run `.venv/bin/python scripts/check_public.py` with the intended files staged
and full history available. Git author and committer email fields may carry
real addresses. The check still scans those fields for credentials and private
infrastructure. It checks names, messages and tracked text for private addresses,
including in older commits. Use fictional data in fixtures and examples.

Before merging, confirm that GitHub Actions ran `CI` successfully for the
reviewed PR head against current `main`, including the `verify` job. If the
base or head changes, recheck the proposed merge. Confirm the push run on
the actual merge commit separately. The workflow runs on PRs and pushes to
`main`. Protect `main` for administrators too. Require a pull request,
an up-to-date branch, the GitHub Actions `verify` check, resolved conversations
and linear history. Block force pushes and deletion. The single-maintainer
workflow uses zero required GitHub approvals. Independent review of
consequential changes still applies.

## Reproduce the README images

Run `.venv/bin/python -m scripts.demo`. The app serves the actual panel on
`127.0.0.1:8765`. It initializes a private directory with a temporary database
and freezes the clock at 17:42 in Warsaw on 6 March 2030. The demo only exposes
read views to a local browser. It starts no background worker and accesses no
source or Gmail account.

1. Use a fresh Chrome context at default zoom with the en-GB locale, a
   1366 × 880 CSS pixel viewport and a device scale factor of 1. Open
   `http://127.0.0.1:8765/`. Verify the scheduler heartbeat, last success, next
   eligible check and distinct mail states. Capture the full page as
   `docs/images/dashboard.png`. For the README introduction, capture the
   Monitoring heading and first row of cards with the same viewport.
   Use the region at (99, 173) with size 1168 × 518 CSS pixels and save as
   `docs/images/monitoring.png`. Keep the last cycle, both cards and the
   next check visible. Check the image pixels and metadata before sharing.
2. At desktop width open `/modules/netdata`. Check the 360-minute interval,
   two accepted reports, the empty midnight read and the open report with
   three active alerts and one resolution. Save the full page as
   `docs/images/netdata.png`. Check the Netdata filter on the overview.
3. Switch to a 390 × 844 viewport at the same scale. Open
   `http://127.0.0.1:8765/modules/tibo` and verify the schedule and recent
   source checks. Expand the first signal, **Usage limit change announced**.
   Scroll to the bottom so the full signal and its delivery state are visible.
   Capture just the viewport as `docs/images/module.png`.
4. Open Settings and check the manual sender confirmation, address help,
   instructions and test status at desktop and mobile widths. In offline
   tests reject an absent or invalid confirmation without submitting mail.
   Exercise personal and single-subdomain workspace addresses and reject
   other domains, nested labels and header injection.
5. Check all panels at a narrow viewport and with keyboard navigation.
   Expand a signal, review its source label and collapse it. Confirm focus remains
   visible, labels expose state without color, and long text wraps. Use only a
   fictional capture for the README and check that private browser chrome,
   tabs and paths are absent.

## Installation evidence

Verify the reviewed SHA on the running instance, scheduler progress and health
export using the [deployment](deployment.md) and [monitoring](monitoring.md)
guides. Verify a fresh feed response separately. For any explicitly approved
live delivery test, record the test ID, the Gmail submission result and
whether the corresponding notification appeared in Dot. Keep raw content,
private addresses and receipts outside the repository. Treat an unobserved Dot
notification as unverified, even when Gmail accepted its email.
