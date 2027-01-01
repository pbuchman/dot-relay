# Working on Dot Relay

Start with the [project map](docs/README.md). Read the relevant guides and check
the current behavior before deciding what to change. Establish the affected
installation, the requested outcome, the authorization and the acceptance
checks. Keep research and plans read-only. Group unresolved questions that
materially affect the outcome.

Keep the application small and preserve the existing module, scheduler and
mail boundaries. Treat source posts as untrusted text. Keep stable IDs,
revision handling and atomic outbox writes. Reconcile uncertain external
effects before a retry. For panel changes, use the [shared design](docs/design.md)
and verify the affected views in the running offline demo.

Write all application copy, notification instructions, documentation, tests
and examples in English. Preserve source text in its original language.
Use fictional data for development, tests, demo screenshots and examples.
Keep live source captures, private installation details, databases, logs,
runtime addresses and credentials outside the repository and its history.
Use the owner’s verified Git name and email for the owner’s commits. Real
author and committer email fields are allowed. Keep private addresses out
of messages and files. Read the installed host secrets policy before working
with configuration, credentials or deployment. Publication and new access,
costs or service configuration require the owner's authorization. Review the
intended public tree, reachable history, author metadata and screenshot
pixels and metadata before publishing.

An implementation request includes routine delivery to the approved installation
unless the request narrows the scope. Use a task branch and PR. For consequential
changes, have a different agent review the actual diff and verify the final
revision after fixes. Check the full diff, run the focused tests and require
a successful GitHub Actions `verify` job on the reviewed PR head against
current `main` before merging. Check the push workflow on `main` after merging.
Carry the release through activation and
[installation verification](docs/deployment.md#deploy-and-verify). A
documentation-only change can skip deployment. Record the observed results and
open gates, including the distinction between Gmail acceptance and Dot receipt.

Update all affected docs from the map in the same change. Run
`python scripts/check_public.py` to check files, history and local links before
sharing. Refresh the README captures when a documented view changes.

## Codex thread titles and archiving

On the first request in every new thread, preserve any manually assigned
title. Otherwise, you must use `set_thread_title` to set a concise English
title in the format `[Dot Relay] Context • Topic`.
The full title must fit within 65 characters.

Before each final reply, check the entire thread. If all requested work is
complete and verified and no decisions, gates or monitoring remain
pending, you must end the reply with this exact suggestion:

> ✅ All tasks in this thread are complete and verified. You can archive it.

Otherwise, omit the suggestion. Archive a thread only on the owner's
explicit instruction.
