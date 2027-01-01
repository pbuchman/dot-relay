# Dot Relay project map

Start with the [local demo](../README.md#try-the-panel-locally) to see a source
check, a detected change and its mail status. See [AGENTS.md](../AGENTS.md) for
contributor workflow and verification.

| What you are changing | Where to read and update |
| --- | --- |
| Tibo feed, local Netdata alerts, attribution, normalization or freshness | [Modules](modules.md) and [testing](testing.md) |
| Cadence, time windows, revisions, persistence or delivery | [Architecture](architecture.md) and [testing](testing.md) |
| OAuth, mail settings, verification and the Dot instruction | [Mail](mail.md) and [Django notification instructions](../prompts/django.md) |
| Panel layout, controls, messages or demo | [Design](design.md), [testing](testing.md) and affected [README images](../README.md#panel) |
| Release, rollback, private runtime or health reporting | [Deployment](deployment.md), [monitoring](monitoring.md) and [testing](testing.md#installation-evidence) |

These guides describe repository behavior. Verify the selected release and
host state separately. The source, scheduler, Gmail and Dot are separate stages.
A working local panel or successful CI run verifies only the tested stages.
