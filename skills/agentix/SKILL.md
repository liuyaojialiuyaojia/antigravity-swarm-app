---
name: agentix
description: Agentix board tools, peer messages, channels, delegated work and scheduled wakes.
---

# Agentix

Use the role assigned to you: `{{prefix}}orchestrate` coordinates, `{{prefix}}worker` executes a peer assignment, `{{prefix}}monitor` watches over time, and `{{prefix}}memory-maintainer` maintains the Wiki.

## MCP tools

Call the `agentix` MCP tools directly (a conversation registers on the board on its first call; see live MCP schemas or `references/tools.md` for full parameters):
- **Messaging & subscribing:** `forward` (hand off {{name}}'s request for a visible reply), `post` (internal coordination/reports and `at` timed self-wakes), `read` (channel history, optional `from` / `seqs`), `subscribe` (follow a channel or sender such as `from="{{id}}"`).
- **Peers & inspection:** `spawn` (launch a flat peer with explicit `repo` or `"none"`, optional `forward` / `model` / `compact_at` / `pin`), `agents` (live state, models, and repos), `read_conversation`.
- **Progress:** no board tool. Keep your engine's own checklist (`TodoWrite`, `update_plan` or `update_steps`); the app shows its latest list as the conversation's progress. Write `@id` in a step for who does it.
- **Sidebar, lifecycle & admin:** `update` (`name`, `brief_title`, `model`, `compact_at`, `pin` / `pin_folded`, mark, `stop` / `kill`), `settings` (app settings, plugins, Agentix/Gemini/Claude/Codex instructions and rules), `configs` (versioned `environment` config).

## CLI fallback

The bundled `scripts/agentix` CLI is only for environments where MCP tools are unavailable; run from your shell, it identifies your conversation so posts remain attributed to you.
