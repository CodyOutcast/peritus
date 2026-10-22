# Peritus implementation instructions

The operator revised the ongoing engineering goal on **22 October 2026**.
Read [GOAL.md](GOAL.md) before continuing goal work. It supersedes the earlier
open-ended instruction to implement every feasible requirement and continue.
Product requirements remain in `framework.md`; operating guidance is in
`RUNBOOK.md`; evidence and the finite checklist belong in `IMPLEMENTATION.md`.

Prioritize reliable collection, complete the approved engineering while history
accrues, rehearse delayed manual research startup, and keep collection-only
operation independent of an active Codex session. Separate local engineering,
deployed collection, research-data and funded-trading readiness.

Review obsolete active rules and unnecessary complexity at major subsystem
boundaries and once before handoff. Preserve immutable evidence/applied
migrations, necessary recovery compatibility, existing capture and concurrent
work. Optional polish and hypothetical future infrastructure cannot extend the
goal. Follow GOAL.md's evidence-backed completion contract, mark the goal
complete when satisfied, and stop; do not wait for future data or profit.

This revision does not expand production, credential, provider-spend or funded
authority. Preserve existing authorization boundaries. Destructive test fixtures
must be restricted to `peritus_test` and serialized with
`flock /tmp/peritus-test.lock`; never reset the shared database concurrently.
