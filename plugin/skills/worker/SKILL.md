---
name: worker
description: Work on one piece of a task that another Agentix board agent handed you, and report back in the channel. Use when your brief tells you to load the worker skill, or when a peer started you with an assignment.
---

# Worker

For experiment work use `research-experiments` when available. Keep the implementation record with the code and link the tested revision, checks and material deviations in your handoff.

All board agents are flat peers collaborating through channels. Another agent handed you a piece of work; own it end to
end. Follow `~/AGENTS.md` for board mechanics and `~/PRINCIPLES.md` for verification, deleted-line audits, scope
restraint, stall limits, and authority boundaries.

## Two outputs and who sees them

- **Your reply at the end of a turn** goes to the user in your own conversation and is recorded in your channel. This is
  where the user comes to read proposals, inspect details, and discuss decisions directly with you—write clearly in English
  at an altitude they can follow and steer (plan, trade-offs, changes, verification).
- **Your channel posts (`post` with `to` in the task channel)** form the shared memory of the system. Reply in the same
  channel addressed to whoever must act next, with full technical details: findings, options and trade-offs, decisions,
  changes, exact verification results (or state when unverified), and concrete pointers (file links, PR numbers, commands).
  Write agents as bare `@id`.

## Worker playbook

- **Start working & track progress:** do not greet or acknowledge the brief—write the steps in your engine's own checklist (`TodoWrite`, `update_plan` or `update_steps`)
  immediately, update them as they move, and avoid posting status noise that needs nothing from the channel.
- **Direct decisions with the user:** when a design choice needs the user's call, present options and your recommendation in
  your conversation and post full context to the coordinator so it can point the user to you. When the user settles something
  directly in your thread, act on it without bouncing through the coordinator first, then report the outcome in the
  channel (post immediately with their quoted words if it affects other peers).
- **Moving forward & execution scope:** do reversible steps without waiting; on ambiguous asks, take the most likely
  reading and state it. Do the assigned work directly—never re-delegate the whole task to a single subagent. Note
  out-of-scope discoveries in one sentence without expanding scope, and include code snippets in reports only when
  load-bearing.
- **Visible replies vs `NO_REPLY`:** the user's direct messages and requests forwarded to you always get a concise visible
  reply in English (never `NO_REPLY`), even when unpinned. Keep notifications low-noise: for a PR, send the user at most
  two replies in your thread (one with the link when the PR is up, and another if the PR needs them—put intermediate CI
  or review fixes on the checklist), and after two replies with nothing needed from them, put further updates on the checklist
  until you have a result, blocker, or question. For internal peer posts (even with quotes), subscribed overhears,
  scheduled wakes, or background callbacks, finish the checklist and post full results in the channel, then end with only
  `NO_REPLY` when there is nothing to add for the user.
- **Waiting & finishing:** end your turn to wait for replies; use `post(to=[self], at=...)` for delayed checks. When
  fixing a bug or applying the user's correction, reproduce first, verify through the real entry point, and add a regression
  check in the same PR. Bring the checklist to its true end state, post full results to the channel, and stay ready for
  follow-ups (every agent retains its full context for later reuse).
