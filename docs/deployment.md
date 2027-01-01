# Dot Relay user deployment

Run as the dedicated application user on Linux with Python 3.12, an active
systemd user manager, and either Python venv support or an existing `uv` on
PATH. For unattended operation, verify that the manager survives logout and
starts at boot. The installer cannot change account or login policy.

## Prepare

1. Use a reviewed, CI-verified commit. Create a clean archive from that commit,
   transfer it to a private staging directory and verify its integrity. Include
   `app/`, `deploy/systemd/`, `scripts/release.py`, `requirements.lock` and
   `prompts/` when present. Keep the source tree separate from the install
   directory. The supplied SHA identifies the archive. The installer has no
   repository access to establish provenance.
2. Provision the application's `~/.config/dot-relay/` directory (0700) and
   `runtime.env` (0600) via the approved local procedure. Both must be owned by
   this user. Use regular files and real directories. Keep credentials and mail
   grants outside every release. Reserve `DOT_RELAY_SHA` for the installer.
3. Check that the five `dot-relay-*` unit names from `deploy/systemd/` are
   available or already managed by this installer. Confirm that the release
   supports the existing schema, and use the approved state backup procedure
   before any schema change. Keep storage path overrides out of `runtime.env`
   so the installer and scheduler use the same worker lock.
4. Verify the monitoring export directory `/var/lib/dot-relay-monitor` is
   owned by the application user with group `netdata` and mode 2750. The
   separately authorized Netdata installation provisions it. Until then the
   monitor job fails even if the timer is active. The application installer
   makes no privileged changes.

## Private HTTPS and configuration

Choose a dedicated, unused HTTPS port and a restricted Tailscale policy for
the owner device. Check the actual grants and client connectivity. Enabling
a Serve listener alone does not grant network access. Avoid sharing an origin
with another application. Keep Funnel off. An authorized host administrator
can bind the route once, using the service user's numeric UID.

```sh
tailscale serve --bg --https="$PORT" "unix:/run/user/$APP_UID/dot-relay/web.sock"
```

Set `DOT_RELAY_OWNER` to the exact Tailscale login name and `DOT_RELAY_ORIGIN`
to the HTTPS origin including the correct port. Do not include a trailing path.
Set `DOT_RELAY_CONTACT` to an operator contact for the feed publisher.
See [mail setup](mail.md) for the sender, recipient and Google Web client.
Use the default state directory and never enable demonstration mode here.
Check each route after setup and compare existing routes to the preflight
inventory. From the approved device, check the exact SHA at `/healthz`,
then open the owner dashboard in Chrome. Localhost probes do not exercise
the remote policy or browser login.

Keep Uvicorn on the private Unix socket with proxy header processing off.
Serve sends `Host: localhost` to this upstream. The application requires one
`X-Forwarded-Host` matching the configured authority including its port,
`X-Forwarded-Proto: https` and the exact `Tailscale-User-Login`. It rejects
Funnel requests. Only a direct GET of `/healthz` on that socket without
forwarding or Tailscale headers can omit the owner identity. If the socket
probe works but the dashboard returns 403, check the service runtime
directory, Serve route, configured origin and owner without logging headers.

## Deploy and verify

From the staging directory, set `SHA` to the verified 40-character lowercase
commit identifier. The command starts the web application and both timers.

```sh
python3.12 scripts/release.py --sha "$SHA"
```

The installer builds an isolated environment under
`~/.local/lib/dot-relay/releases/<sha>/.venv`. A repeat deployment reuses that
release after comparing the installed payload with the verified archive.
Missing, added, changed or symlinked payload entries block deployment.
Generated Python cache files and the existing virtual environment are outside
the comparison. Deployments serialize on
`deploy.lock`. Under the application's `worker.lock`, the installer runs
`python -m app.database init` through the user manager before switching the
`current` symlink atomically. Schema rejection leaves the active release
selected. The installer replaces the unit files, restarts the web service
and requires HTTP 200, boolean `ok=true` and the selected SHA through the
private Unix socket. It then enables the web service and timers and checks
that each is active. Save the verified SHA and previous SHA from the receipt.

Independent checks from the same user session follow.

```sh
readlink "$HOME/.local/lib/dot-relay/current"
curl --fail --silent --show-error --max-time 3 \
  --unix-socket "$XDG_RUNTIME_DIR/dot-relay/web.sock" http://localhost/healthz
systemctl --user list-timers dot-relay-scheduler.timer dot-relay-monitor.timer
systemctl --user show dot-relay-scheduler.service dot-relay-monitor.service \
  --property=Id,Result,ExecMainStatus,ExecMainExitTimestamp
```

Confirm the receipt and health SHA match, and check both jobs after a full
minute. The scheduler timer targets second 00 and the monitor targets second
30 of each minute. Both allow one second of timer coalescing. A persistent
timer can trigger once on resume after missed runs. Scheduling, source reads,
mail acceptance and notification receipt are separate checks. The local web
socket lives in a 0700 runtime directory. No TCP listener is installed.

When upgrading an existing installation, check the overview, both module
pages and Settings in English. The [Dot instructions](../prompts/dot.md)
in Settings are ready to copy. Updating the separate conversation requires
an authorized change in Dot. Existing mail and historical records stay intact.

## Activate the Netdata source

On upgrade, verify that both sources retain their settings. A new Netdata
source starts paused at 360 minutes. Confirm local raised-alert API access
as the service user. Check the existing tested sender, recipient and
[updated instructions in Dot](mail.md) before enabling the module.
The prompt in the release does not update the conversation by itself.

With authorization, enable Netdata once. Allow a full timer cycle. Compare
the read with the Agent and verify the next due time. For an empty read,
expect no mail. Otherwise match the single report ID in the panel and in
Dot, recording Gmail acceptance separately. Do not trigger an incident
to force a test. Check both sources and monitor freshness independently.
To isolate a problem, pause Netdata first and reconcile uncertain submissions
before any rollback.

## Recover

Activation failure attempts to restart and verify the previously installed
release. On a first launch without a prior release, the installer attempts to
disable and stop the new services and timers. If interrupted or recovery fails,
check the selected symlink, local health response and unit state before any
retry. Preserve partial releases and state for diagnosis.

For an approved rollback select a known good, installed, schema-compatible
release. Also check the saved recipient format before rollback. Older
releases accept only personal Dot addresses and cannot read mail settings
with a workspace subdomain. In that case retain a workspace-compatible
build or use an approved recovery plan. Never edit the grant file by hand.
Stage the independently verified archive as in step 1. Set
`PREVIOUS_SHA` explicitly and run the installer from that staging directory.

```sh
python3.12 scripts/release.py --rollback "$PREVIOUS_SHA"
```

Repeat the independent checks. The SQLite database, outbox, runtime file and
mail grants remain in place. A rollback never reverses migrations, clears the
queue or recalls sent messages. Stop and use an approved recovery plan if a
schema is incompatible.

## Deploy from a Mac

After the one-time setup above, run the launcher from a reviewed checkout.
Use a trusted SSH alias for the application user with host verification
already established. Set `REPO` to the personal GitHub repository
(`OWNER/PROJECT`) and `SHA` to its reviewed full commit ID.

```sh
python3 scripts/deploy.py --host "$HOST" --repo "$REPO" --sha "$SHA"
```

The launcher matches the local origin, checks the GitHub main tip and
successful push workflow (`ci.yml`) and jobs for this commit. It uses
the repository owner's GitHub CLI account. To examine the package first,
run `python3 scripts/deploy.py --repo "$REPO" --sha "$SHA" --pack-only relay.tar`
with an unused output path. Packing alone is local and skips CI checks.
Pass `--archive relay.tar` to the deployment command to require byte equality
with a fresh Git archive of the same commit.

SSH transfers the archive privately. A separate noninteractive connection
checks SHA-256 before extraction and runs the installer with closed input.
A PATH guard blocks and reports calls by name to sudo, su and pkexec.
This guard does not intercept absolute paths or commands launched by systemd.
Verify the result independently as described above. For an authorized return,
select a previously installed, compatible ancestor of main and run
`python3 scripts/deploy.py --host "$HOST" --repo "$REPO" --sha "$PREVIOUS_SHA" --rollback`.
The same CI and archive checks apply.

The original release tags `v1.0.0` and `v1.0.1` retain the exact commits
used to build their archives. After the author email migration, these
commits are outside the new `main` history. The Mac launcher rejects them
for rollback. Keep the original artifacts intact. For an approved recovery
to an installed version, follow [Recover](#recover) on the host after
checking the original release receipt and schema compatibility.
