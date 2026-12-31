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

Use fictional data for development, tests, demo screenshots and examples.
Keep live source captures, private installation details, databases, logs,
addresses and credentials outside the repository and its history. Read the
installed host secrets policy before working with configuration,
credentials or deployment. Publication and new access, costs or service
configuration require the owner's authorization. Review the intended public
tree, reachable history, author metadata and screenshot pixels and metadata
before publishing.

An implementation request includes routine delivery to the approved installation
unless the request narrows the scope. Use a task branch and PR. For consequential
changes, have a different agent review the actual diff and verify the final
revision after fixes. Check the full diff, run the focused tests and require
green CI on the reviewed SHA before merging. Carry the release through activation
and [installation verification](docs/deployment.md#deploy-and-verify). A
documentation-only change can skip deployment. Record the observed results and
open gates, including the distinction between Gmail acceptance and Dot receipt.

Update all affected docs from the map in the same change. Run
`python scripts/check_public.py` to check files, history and local links before
sharing. Refresh the README captures when a documented view changes. Suggest
archiving the conversation only when all requested work in it is complete and
verified and there are no pending decisions, gates or monitoring. Archive only
on the owner's explicit instruction.
