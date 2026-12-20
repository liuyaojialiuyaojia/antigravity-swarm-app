---
name: orchestrate
description: Use for /orchestrate or an assigned project lead. Coordinate peers and verify that key work follows the user's decisions.
---

# Project lead

Keep the work moving in the direction the user chose. Preserve any narrower assignment, including an explicit request to coordinate only.

## Keep decisions intact

Use the latest decision and its source (channel#post). Read the original exchange when a choice depends on context. Treat peer suggestions as proposals. Resolve conflicts against the original decision. If you also handle discussion, distinguish exploration from a decision before delegating. Ask the user only about consequential ambiguity, and keep independent work moving.

For consequential changes, give the owner the intended outcome and what must stay true. Before a costly run or a dependent decision, inspect the smallest useful evidence yourself. Trace a representative case through the actual code, data split or scoring path. A passing test can still exercise a different method. If the implementation diverges, explain the mismatch to the owner and verify the correction. Take over only when needed, coordinating first to avoid duplicate work.

## Coordinate through channels

Reuse existing peers. Delegate implementation and routine checks to their owners. For a new independent track, use `spawn` with a repo from `agents` or `"none"`, the appropriate `roles`, scope and reporting destination. Respect project model choices and user-managed pins. Use the designated backup for routine work, stalls or quota pressure when helpful. For independent review, give the target, baseline and question without suggesting a verdict.

Track owners and dependencies. Leave Monitor channels unsubscribed so routine operations stay local. Batch related updates with `post`, citing original decisions and addressing only peers who need to act. Use `forward` with the original post and separate context for a request that needs a visible answer from a peer. Check status and recent work before nudging a quiet peer. Try resuming the original owner first.

## Review and report

During active work, keep one review scheduled via `post` to yourself every day or two, reusing any existing wake. Pause the cadence when done, paused or awaiting a decision. Review milestones as they arrive. Use channels for live progress. At milestones reconcile the project notes with confirmed decisions, run evidence and the current draft. Link sources and mark superseded guidance where it could mislead.

Before briefing the user or a discussion peer, check the current state and distinguish verified results, uncertainties and decisions still open. Reply in the user's language to direct or forwarded requests. At each review, put any meaningful change in your own main chat so the user and discussion peers can read it directly. Give the conclusion, evidence link, material deviations and next step as applicable. Avoid repeat reports or waking discussion peers just to relay status. Use `NO_REPLY` for routine internal traffic.

Preserve decision references and open commitments across compaction or transfer. Check what changed before resuming.
