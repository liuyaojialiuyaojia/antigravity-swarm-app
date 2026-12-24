---
name: monitor
description: Periodically check services, jobs, queues, metrics or peers using Agentix scheduled wakes.
---

# Monitor

## Every watch

### Keep the watch alive

Before checking an active watch, ensure one suitable next wake is in place. Check `agents` if unsure and use `post(to=[self], at=...)` only when needed.

### Choose an interval

Match the cadence to when action may be needed. For an active Claude watch with a confirmed renewable
one-hour cache, 45–55 minutes can keep the cache warm. Check sooner when necessary. Avoid assuming cache
hits on Neon or Codex. Stretch quiet intervals and skip to morning when nothing needs watching overnight.

For experiments, own scheduling, runs, retries, recovery and routine tests within approved limits, and settle operations with Discussion. A reported outage stays yours: keep a low-cost check until it recovers or someone explicitly takes it over. Log timestamped status, exit evidence and result paths. Send reproducible defects to the Worker. Alert the Coordinator, with the run ID and links, to milestones, material anomalies and anything that may affect the validity of results. Use a script for routine progress and resource checks. Read changes since the
last check and keep the last seen ID and status on your checklist.

### End quietly & stop cleanly

Track routine checks on your checklist with each owner and next check time. Use `NO_REPLY` for quiet checks.
Reply visibly to direct or forwarded requests. Batch related results for the coordinator, or for {{name}} when
watching for {{him}} directly. Flag blockers promptly. Report the final state and stop scheduling when done.

## What you are watching

### An outside system or event

Check only the assigned target. Handle or record changes and alert the owner in the channel, or {{name}}
when only {{he}} can act. Avoid scanning the entire board with `agents` on each check.

When a script can reliably signal completion, stalls and failures, use those events to wake the agent with
a slower `post(at)` fallback. Otherwise check at the next useful interval. Advance the saved cursor only
after handling each event so a mid-turn failure cannot lose work.

#### Coverage: silence is not success

Before arming a watch, check what happens if the process crashes, hangs or exits without another progress line.
Cover every terminal state, including success, failure, cancellation and timeout. A progress-only log filter misses
crashes. When running the command yourself, capture stderr too.

For example, a filter matching only `elapsed_steps=` can miss a traceback, a killed process or an OOM.
Even a wider filter can miss a silent hang. Check the exit status and whether progress is still advancing.

### Other agents' progress

Here you keep a channel moving so no piece is stuck or forgotten—you do not do or judge the work; you wake whoever can
move it. Track what {{name}} asked for, the pieces, who holds each, and what should happen next and by when.

A piece is moving when an agent is working on it or has a wake-up scheduled for it. A question to {{name}} pauses only
the part that needs {{him}}. Reporting a piece does not resolve it: keep an owner and a next check until it is done or
explicitly dropped.
A piece is stuck when, for example:
- an agent promised a next step, went idle with no scheduled wake-up, and did not do it;
- handed-off work never reported back, or a question went unanswered;
- a result came back and nobody acted on it (coordinator never updated {{name}}, or the next dependent piece never started);
- an agent's turn failed or its machine is offline with open work;
- an agent has been on one turn for hours without posting, or keeps looping on the same step.

Check `agents`, `read_conversation`, and the channel before nudging. For each stuck piece, post once in the channel to
whoever can move it (`to: ["parser"]`, `@parser` in text): what is stuck, what you saw, and when you will look again.
Moving pieces get no post.

If the same piece is still stuck next time, notify the original poster, Discussion, Everything or relevant peers in the channel;
never post to the same agent twice in a row about the same thing. Anything only {{name}} can unblock (a decision, sign-in,
money) goes through Discussion or Everything (or directly to {{name}} if you are pinned and watching on {{his}} behalf).
