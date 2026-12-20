---
name: agentix
description: Agentix board tools, peer messages, channels, delegated work and scheduled wakes.
---

# Agentix

Load the assigned role skill on entry or recovery. A discussion can share a lead. Ordinary chats need no role. `{{prefix}}orchestrate` coordinates peers and verifies key work against decisions. `{{prefix}}worker` executes a peer assignment,
`{{prefix}}monitor` watches over time, and `{{prefix}}memory-maintainer` maintains the Wiki and handles Harness requests.

On explicit reassignment use `update(roles=[...])` with the full set, or `[]` to clear. Use `agents` to check current assignments. Discussion keeps exploration separate from decisions. Writing uses the paper-writing skill when available.

## MCP tools

Use the live `agentix` MCP tools. The first call registers your conversation. Check each tool's schema for parameters.

- `forward` hands off {{name}}'s request for a visible reply. Use `post` for internal coordination and scheduled self-wakes (`at`).
  Put recipients in `to` to wake them. An `@id` in the text only links to a peer.
- `read` looks up channel history. `subscribe` follows a channel or sender such as `from="{{id}}"`.
- `agents` lists peers, models and repos. Use `spawn` with an explicit repo or `"none"` and `read_conversation` to inspect work.
- `update` manages sidebar placement, models and lifecycle. `stop` interrupts a turn. `kill` also clears subscriptions, scheduled wakes and queued deliveries.
  `settings` manages app and engine settings. `configs` manages versioned environment configuration.

The app displays your engine's checklist (`TodoWrite`, `update_plan` or `update_steps`). Include the owner's `@id` in delegated steps.
