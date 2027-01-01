# Dot Relay

Dot Relay sends public Tibo posts and local Netdata alert summaries to one
configured Dot address via Gmail. Tibo tracks new and edited posts from
the Codex Reset feed. Netdata starts disabled. Once enabled, it checks the
local Agent every 360 minutes by default and sends one digest whenever
warnings or critical alerts are open, even when unchanged.

The feed can lag or omit posts. A Gmail acceptance records mail submission.
Actual notification receipt is verified in Dot. Public posts cannot confirm
whether a particular account's limits reset.

The panel, email templates and [Django instructions](prompts/django.md)
use English. Source posts and alert descriptions keep their original wording.
Schedules and displayed times use Europe/Warsaw.

## Try the panel locally

Use Python 3.12 and run these commands from the repository root.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
.venv/bin/python -m scripts.demo
```

Open [the overview](http://127.0.0.1:8765) and select either module for
its schedule, recent checks and signals. The demo uses a frozen clock and a
temporary database with fictional readings and mail outcomes. It requires no
accounts and runs without source checks, OAuth or email. Stop the server with
Ctrl+C. Use `--port 8766` if port 8765 is already in use.

## Panel

The overview shows a successful source read, the next eligible check, one
queued alert and three messages accepted by Gmail. Filter by source or open Netdata to
compare the last two reports with an earlier empty read. The module page lets an operator
review the schedule and trace an alert back to a source check. The captures use
fictional records from the local demo.

![Overview with the Tibo schedule, recent signals and delivery status](docs/images/dashboard.png)

![Netdata schedule, read history and fictional digest](docs/images/netdata.png)

![An expanded fictional signal on the mobile module page](docs/images/module.png)

## Development and operation

Use the [project map](docs/README.md) to find the guides for a change.
See [testing](docs/testing.md) for offline checks and visual verification.
Follow the [deployment guide](docs/deployment.md) for Linux user services and
the [monitoring guide](docs/monitoring.md) for health verification.
