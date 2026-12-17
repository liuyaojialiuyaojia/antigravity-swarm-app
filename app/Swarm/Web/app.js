// Swarm WebKit main controller: Swift <-> JS bridge, Block.build / StepText
// parity with Transcript.swift, keyed incremental DOM patching, smart sticky
// bottom scrolling, and standalone demo mode.
"use strict";

(function () {
  const root = document.getElementById("root");
  const composerMask = document.getElementById("composer-mask");
  const dock = document.getElementById("composer-dock");
  const pendingTray = document.getElementById("pending-tray");
  const connPill = document.getElementById("conn-pill");
  const backBottomBtn = document.getElementById("back-bottom");
  const dropRing = document.getElementById("drop-ring");
  const selectionReplyBtn = document.getElementById("selection-reply");
  const msgContextMenu = document.getElementById("msg-context-menu");

  const nativeHandler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.swarm;
  const esc = (s) => window.SwarmMarkdown.escapeHtml(s);
  // Material Symbols by name, drawn with the bundled font's ligatures; unknown names draw `build`.
  const sym = (name, size = 18) => {
    const known = !window.SWARM_ICONS || window.SWARM_ICONS.has(name);
    return `<span class="sym" style="--sym-size:${size}px" aria-hidden="true">${esc(name && known ? name : "build")}</span>`;
  };

  // Phase-lock every `.spinner` on the page to a shared 800 ms clock so simultaneous spinners
  // step in lockstep regardless of when each one mounted.
  function lockSpinner(el) {
    if (!el || el.nodeType !== 1 || el.dataset.spinLocked) return;
    el.dataset.spinLocked = "1";
    const phase = ((performance.now() % 800) / 1000).toFixed(3);
    el.style.setProperty("--spin-delay", `-${phase}s`);
  }
  function lockSpinnersIn(node) {
    if (!node || node.nodeType !== 1) return;
    if (node.classList && node.classList.contains("spinner")) lockSpinner(node);
    const list = node.querySelectorAll && node.querySelectorAll(".spinner");
    if (list) for (let i = 0; i < list.length; i += 1) lockSpinner(list[i]);
  }
  if (typeof MutationObserver === "function" && document.body) {
    lockSpinnersIn(document.body);
    new MutationObserver((mutations) => {
      for (let i = 0; i < mutations.length; i += 1) {
        const added = mutations[i].addedNodes;
        for (let j = 0; j < added.length; j += 1) {
          if (added[j].nodeType === 1) lockSpinnersIn(added[j]);
        }
      }
    }).observe(document.body, { childList: true, subtree: true });
  }

  function postToSwift(message) {
    if (nativeHandler) {
      nativeHandler.postMessage(message);
    } else {
      window.__swarmSent = window.__swarmSent || [];
      window.__swarmSent.push(message);
    }
  }

  // ---- StepText & Block.build (1:1 parity with Transcript.swift) ------------

  function stepWaits(item) {
    if (typeof item.waits === "boolean") return item.waits;
    const t = item.tool;
    if (!t) return false;
    return t.name === "swarm_wait" || ["Waiting", "Timed", "Scheduled"].includes(t.verb || "");
  }

  // The step as an English verb phrase, written by the runner: `doing` while it runs ("Reading app.js
  // from line 120 to 180"), `done` once finished. Without them (an older the runner), agy's verb and summary.
  function stepLine(item, running) {
    if (item.kind === "thought") return stepSummary(item);
    const t = item.tool || {};
    const said = running ? t.doing : t.done;
    if (said) return said;
    return [t.verb || t.name || item.title || "Tool", t.summary || item.detail || ""].filter(Boolean).join(" ");
  }

  // A step row sets its first word (the verb) apart from the rest.
  function stepParts(item, running) {
    if (item.kind === "thought") return ["Thought", stepSummary(item)];
    const t = item.tool || {};
    if (Array.isArray(t.act) && t.act.length === 2) return [t.act[running ? 0 : 1], t.detail || ""];
    const line = stepLine(item, running);
    const i = line.indexOf(" ");
    return i < 0 ? [line, ""] : [line.slice(0, i), line.slice(i + 1)];
  }

  // A running thought shows one line: the paragraph the model is on now. agy's thinking arrives a
  // paragraph at a time, each opening with a **summary** line, so the line moves to each new summary
  // (or, without summaries, to the first line of the newest paragraph). Paragraphs reach the runner as
  // chunks glued end to end, so a summary can follow the last sentence on the same line. A half-written
  // last line (an unclosed **) waits.
  function thoughtSections(text) {
    const glued = String(text || "").replace(/\r\n?/g, "\n").replace(/([^\n])(\*\*[^*\n]+\*\*\n\n)/g, "$1\n\n$2");
    let lines = glued.split("\n");
    if (/^\s*\*\*[^*\n]*$/.test(lines[lines.length - 1] || "")) lines = lines.slice(0, -1);
    const heading = /^\s*\*\*[^*\n]+\*\*\s*$/;
    const hasHeads = lines.some((l) => heading.test(l));
    const sections = [];
    let cur = [];
    for (const line of lines) {
      if (hasHeads ? heading.test(line) : (line.trim() === "" && cur.some((l) => l.trim()))) {
        if (cur.some((l) => l.trim())) sections.push(cur.join("\n").trim());
        cur = [];
      }
      cur.push(line);
    }
    if (cur.some((l) => l.trim())) sections.push(cur.join("\n").trim());
    return sections;
  }

  function stepSummary(item) {
    if (item.kind === "thought") {
      const first = String(item.text || "").split("\n")[0] || "";
      return first.replace(/\*\*/g, "");
    }
    return (item.tool && item.tool.summary) || item.detail || "";
  }

  // A step's icon: an MCP plugin's own icon ("plugin:wechat", bundled in plugins/) or a Material Symbol.
  function toolIconHtml(name, size) {
    const m = /^plugin:([a-z0-9-]+)$/.exec(name || "");
    if (m) return `<img class="plugin-icon" src="plugins/${m[1]}.png" width="${size}" height="${size}" alt="" aria-hidden="true">`;
    return sym(name, size);
  }

  // A call that runs a subagent (agy's invoke_subagent, Claude Code's Agent, Codex's spawn_agent):
  // its row carries this agent's hollow clone, the subagent's mark everywhere (2026-11-30).
  const SUBAGENT_TOOLS = ["invoke_subagent", "Agent", "Task", "spawn_agent", "spawnAgent", "collaboration.spawn_agent"];
  function subagentCall(item) {
    return item.kind === "tool" && item.tool && SUBAGENT_TOOLS.includes(String(item.tool.name || "").split("/").pop());
  }
  function isPendingLook(look) {
    return Boolean(look && look.pending && !look.shape);
  }
  function lookSig(look) {
    if (!look) return "";
    if (look.shape) return `${look.shape}/${look.face}/${look.color}`;
    return look.pending ? "pending" : "";
  }

  function cloneHtml(size) {
    const look = appState.look;
    return look && look.shape ? window.Bloub.svg({ shape: look.shape, face: look.face, color: look.color, hollow: true }, size) : "";
  }

  function stepIcon(item) {
    if (item.icon) return item.icon;
    if (item.kind === "thought") return "lightbulb";
    return (item.tool && item.tool.icon) || "build";
  }

  // ---- Board Communication --------------------------------------------------
  // A run of steps that only talks to the swarm board becomes one block: who said what, in one
  // headline plus the posts themselves. Status checks, waits, kills and renames carry nothing to
  // read, so a run made only of those keeps the old step rows inside the work fold.

  const BOARD_TOOLS = ["post_message", "send_message", "read_board", "swarm_wait", "swarm"];

  function boardToolName(item) {
    if (item.kind !== "tool" || !item.tool) return "";
    const name = String(item.tool.name || "").split("/").pop();
    return BOARD_TOOLS.includes(name) ? name : "";
  }

  function mentionsIn(text) {
    const out = [];
    String(text || "").replace(/(^|[\s(（【"'])@(#?[\w.-]+)/g, (_, __, name) => {
      const who = name.replace(/[.,:;!?)）】]+$/, "");
      if (who && !out.includes(who)) out.push(who);
      return "";
    });
    return out;
  }

  function seqIn(text) {
    const m = String(text || "").match(/#(\d+)/);
    return m ? Number(m[1]) : null;
  }

  // The posts one board step puts on a card, oldest first. A call that failed or was canceled
  // contributes none: a worker whose first `add` failed and was tried again (a workspace agy
  // could not make) showed up as two identical members.
  function boardPosts(item) {
    const t = item.tool || {};
    const name = boardToolName(item);
    if (t.status === "failed" || t.status === "canceled") return [];
    if (name === "post_message" || name === "send_message") {
      if (!t.post) return [];
      return [{ id: item.id, dir: "out", title: t.title || "", text: t.post, to: mentionsIn(t.post), seq: seqIn(t.summary), ts: item.ts }];
    }
    if (name === "read_board") {
      return (t.posts || []).map((p, i) => ({
        id: `${item.id}-${i}`, dir: "in", agent: p.agent, title: p.title || "", text: p.text || "",
        seq: p.seq, done: Boolean(p.done), ts: item.ts,
      }));
    }
    if (name === "swarm" && t.member) {
      return [{ id: item.id, dir: "spawn", agent: t.member, title: t.title || "", text: t.post || "", seq: seqIn(t.summary), ts: item.ts }];
    }
    return [];
  }

  // "[revive] …" broadcasts (after any leading @mentions) wake every member after a restart;
  // Settings > Display can hide them, sent or received.
  function hiddenRevive(text) {
    return Boolean(appState.display.hideRevive) &&
      /^\[revive\]/i.test(String(text || "").replace(/^\s*(?:@[\w.#-]+[ \t,，]*)*/, ""));
  }

  // The headline already says who it is for and whether it is finished, so a post starts at its
  // first real word.
  function boardBody(post) {
    let text = String(post.text || "");
    const names = post.dir === "out" ? (post.to || []) : [];
    text = text.replace(/^(?:@[\w.#-]+[ \t]*)+/, (m) => {
      const mentioned = mentionsIn(m);
      return post.dir === "out" && !mentioned.every((w) => names.includes(w)) ? m : "";
    });
    text = text.replace(/^\[done\][ \t]*/i, "");
    return text.replace(/^\s+/, "");
  }

  function boardWho(name) {
    return String(name || "").replace(/^@/, "");
  }

  function formatSpan(seconds) {
    const s = Math.round(seconds);
    if (s < 60) return `${s}s`;
    if (s < 3600) return s % 60 === 0 ? `${Math.floor(s / 60)}m` : `${Math.floor(s / 60)}m ${s % 60}s`;
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    return m === 0 ? `${h}h` : `${h}h ${m}m`;
  }

  function formatNote(text) {
    const s = String(text || "");
    const idx = s.indexOf(" timer: Timer has expired");
    if (idx >= 0) return `Timer "${s.slice(0, idx)}" went off`;
    if (s.endsWith(" finished")) return `Background task "${s.slice(0, -9)}" finished`;
    return s;
  }

  function formatInbox(text) {
    return String(text || "").replace(
      /^You have just started\. Your assignment \(recorded on the board as #\d+ for @[^)]*\):\s*/,
      ""
    );
  }

  // Centered headers mark day boundaries only ("Yesterday", "Today", "Monday", "Nov 28"); clock
  // times stay beside the content (left arc for the agent, right-aligned above the user's bubble).
  const TIME_SEP_GAP = 5 * 60;
  function dayStamp(ts) {
    const d = new Date(ts * 1000);
    return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  }
  function dayHeading(ts) {
    if (typeof ts !== "number" || !ts) return "";
    const d = new Date(ts * 1000);
    const now = new Date();
    const days = Math.round((dayStamp(now.getTime() / 1000) - dayStamp(ts)) / 86400000);
    if (days === 0) return "Today";
    if (days === 1) return "Yesterday";
    if (days > 1 && days < 7) return d.toLocaleDateString("en-US", { weekday: "long" });
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: d.getFullYear() === now.getFullYear() ? undefined : "numeric" });
  }
  function daySepLabel(ts, since) {
    if (typeof ts !== "number" || !ts) return "";
    const cur = dayStamp(ts);
    if (typeof since === "number" && since) {
      return cur !== dayStamp(since) ? dayHeading(ts) : "";
    }
    return cur !== dayStamp(Date.now() / 1000) ? dayHeading(ts) : "";
  }
  function needsTimeGap(ts, since, day) {
    if (typeof ts !== "number" || !ts) return false;
    if (day) return true;
    return typeof since === "number" && since > 0 && ts - since >= TIME_SEP_GAP;
  }

  function formatClock(ts) {
    if (typeof ts !== "number" || !ts) return "";
    const d = new Date(ts * 1000);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  // A model call that never got through (the connection dropped, a TLS handshake or the token
  // refresh timed out) is "not connected", not a task error: one quiet line instead of the raw Go
  // HTTP chain in red (the user, 2026-12-14, app-bugs#446). Quotas, refusals, 4xx/5xx answers stay red.
  const NET_NOTICE_RE = /^\s*(?:⚠️?\s*)?There was a network issue connecting to the server/;
  const CONN_ERROR_RE = /\b(?:unexpected )?EOF\b|\bECONN(?:RESET|REFUSED|ABORTED)\b|\bETIMEDOUT\b/;
  const CONN_PHRASE_RE = /TLS handshake timeout|connection (?:reset by peer|refused|dropped)|broken pipe|i\/o timeout|no such host|network is unreachable|stream disconnected before completion|error sending request/i;
  const CONN_TEXT = "连不上模型服务";
  function isConnectionError(text) {
    const s = String(text || "");
    return NET_NOTICE_RE.test(s) || CONN_ERROR_RE.test(s) || CONN_PHRASE_RE.test(s);
  }

  function normalizeItem(raw) {
    const item = Object.assign({}, raw);
    if (typeof item.ord !== "number") item.ord = 0;
    if (item.kind === "user" && typeof item.text === "string") item.text = stripVoiceRecording(item.text);
    // agy follows a failed model call with its own canned line as reply text: the same failure again.
    if ((item.kind === "agent" || item.kind === "commentary") && NET_NOTICE_RE.test(String(item.text || ""))) item.kind = "error";
    if (item.kind === "error") item.conn = isConnectionError(item.text);
    return item;
  }

  // The composer's "Send Audio as Attachment" note to the agent rides at the end of the message;
  // the transcript never shows it.
  function stripVoiceRecording(text) {
    return text.indexOf("<voice-recording>") < 0 ? text
      : text.replace(/\s*<voice-recording>[\s\S]*?<\/voice-recording>\s*/g, "\n\n").trim();
  }

  const NO_REPLY_RE = /^[\s`*_]*NO_REPLY/;
  const NO_REPLY_LINE_RE = /^[ \t]*[*_`]*NO_REPLY(?:[*_`]*[ \t.。!！]*$|(?=[A-Z]))/;
  const NO_REPLY_TAIL_PREFIX_RE = /^[ \t]*[*_`]*([A-Z_]+)$/;
  const FENCE_RE = /^[ \t]*(`{3,}|~{3,})/;
  function isNoReply(text) {
    return NO_REPLY_RE.test(String(text || ""));
  }
  function isStreamingNoReplyPrefix(text) {
    const s = String(text || "").replace(/^[\s`*_]+/, "");
    if (!s) return true;
    return "NO_REPLY".startsWith(s) || s.startsWith("NO_REPLY");
  }
  function stripNoReplyLines(text, live) {
    const raw = String(text || "");
    if (!raw || isNoReply(raw)) return raw;
    if (!raw.includes("NO_REPLY") && !live) return raw;
    const lines = raw.split(/\r?\n/);
    const out = [];
    let fence = "";
    let removed = false;
    for (let i = 0; i < lines.length; i += 1) {
      const line = lines[i];
      const fm = FENCE_RE.exec(line);
      if (fm) {
        const mark = fm[1];
        if (!fence) fence = mark[0].repeat(mark.length);
        else if (line.trimStart().startsWith(fence) && !line.trimStart().slice(fence.length).trim()) fence = "";
        out.push(line);
        continue;
      }
      if (!fence) {
        if (NO_REPLY_LINE_RE.test(line)) { removed = true; continue; }
        if (live && i === lines.length - 1) {
          const pm = NO_REPLY_TAIL_PREFIX_RE.exec(line);
          if (pm && "NO_REPLY".startsWith(pm[1])) { removed = true; continue; }
        }
      }
      out.push(line);
    }
    return removed ? out.join("\n").replace(/\n{3,}/g, "\n\n").trim() : raw;
  }
  function isProgressTool(it) {
    if (!it || it.kind !== "tool" || !it.tool) return false;
    if (Array.isArray(it.tool.act) && /^(?:Set|Updated?) progress$/.test(it.tool.act[1] || "")) return true;
    return /(?:^|__)(?:progress|progress_step)$/.test(String(it.tool.name || ""));
  }

  // Transcript bubbles split at every user message. The footer follows the running
  // assistant instead. Keep its first opener through commentary and steered sends,
  // including replacement of a local bubble by the runner's saved copy.
  function summaryTurn(flat, working) {
    const previous = lastBlocks.find((b) => b.type === "live")?.summaryTurn;
    const sameSession = previous && previous.session === appState.sessionId;
    const continuing = sameSession && (previous.working || previous.last === flat.at(-1)?.id);
    const resumed = sameSession && !previous.working && working;
    let start = 0;
    let reply = false;
    let silent = false;
    let pinned = false;
    for (let i = 0; i < flat.length; i++) {
      const b = flat[i];
      if (b.type === "turn-break" || (resumed && b.id === previous.last && b.type !== "user")) {
        start = i + 1;
        pinned = reply = silent = false;
      } else if (b.type === "agent" && b.item.kind !== "commentary") {
        if (!b.item.live && String(b.item.text || "").trim()) {
          silent = isNoReply(b.item.text);
          reply = !silent;
        }
      } else if (["user", "source", "inbox"].includes(b.type)) {
        // Prefer the engine boundary even on cold load. Older snapshots only
        // have the saved reply and the working state observed in this view.
        const user = b.item.kind === "user";
        const newTask = user || (b.item.kind === "inbox" && b.item.sender !== "agentix");
        const inferred = (reply && !(pinned && user)) || (silent && newTask);
        if (b.item.turnStart ?? inferred) {
          start = i;
          pinned = false;
        }
        // A steer can be the first input on a partial page. Once older items
        // arrive, allow the real opener to replace that provisional anchor.
        if (continuing && b.id === previous.first && b.item.turnStart !== false) {
          start = i;
          pinned = true;
        }
        reply = silent = false;
      } else if (b.type !== "note") {
        reply = silent = false;
      }
    }
    const blocks = flat.slice(start);
    const openers = blocks.filter((b) => ["user", "source", "inbox"].includes(b.type));
    const steps = blocks.filter((b) => b.type === "steps" || b.type === "board").flatMap((b) => b.items);
    const openerIds = openers.flatMap((b) => b.items.map((it) => it.id));
    return { session: appState.sessionId, working, first: openerIds[0], last: flat.at(-1)?.id, openerIds, steps,
      from: steps[0]?.id, start: openers[0]?.item.ts || 0, reply };
  }

  function turnProgress(turn, progress, rows) {
    if (!rows.length) return [];
    if (turn.steps.some(isProgressTool)) return rows;
    // Progress SSE can arrive ahead of the transcript, or the call can be off-page.
    if (turn.start && progress?.updated > turn.start) return rows;
    if (!turn.first && appState.hasOlder && !turn.reply && rows.some((r) => ["working", "pending"].includes(r.step.status))) return rows;
    return [];
  }

  // A transcript bubble can start at a steer. Only a new engine turn closes
  // the previous commentary. Older engines have no turnStart flag, so look
  // for an input after a saved reply or failure, even across trailing tools.
  function commentaryStart(items, working) {
    if (!working) return items.length;
    let input = items.length;
    for (let i = items.length - 1; i >= 0; --i) {
      const it = items[i];
      if (it.id === appState.closedThrough) return i + 1;
      if (it.turnStart === true) return i;
      if (it.turnStart !== false && ["user", "inbox", "wake"].includes(it.kind)) input = i;
      if (input < items.length && (it.kind === "error" || (it.kind === "agent" && !it.live))) return input;
    }
    return 0;
  }

  function hasCite(it) {
    return Boolean(it && typeof it.cite === "string" && it.cite.trim());
  }

  // A Codex task can be interrupted after answering several inputs, without
  // a final message. Keep the last saved text per user input in that case.
  // An actual final (including NO_REPLY) closes the entire task across Steers.
  function repliesWithoutFinal(items, end) {
    const keep = new Set();
    const replies = new Map();
    let input = null;
    let terminal = false;
    for (let i = 0; i < end; i++) {
      const it = items[i];
      if (it.live || it.queued || it.local) continue;
      if (it.kind === "user" || it.kind === "inbox" || it.kind === "wake") {
        if (it.turnStart !== false) {
          for (const id of replies.values()) keep.add(id);
          replies.clear();
          terminal = false;
        }
        // Only explicit engine boundaries distinguish Steer from a new task.
        const forwarded = it.kind === "inbox" && hasCite(it) && !hiddenRevive(it.text);
        input = typeof it.turnStart === "boolean" && (it.kind === "user" || forwarded) ? it.id : null;
      } else if (it.kind === "error" || (it.kind === "agent" && it.text?.trim())) {
        terminal = true;
        replies.clear();
      } else if (input && !terminal && it.kind === "commentary" && it.text?.trim() && !isNoReply(it.text)) {
        replies.set(input, it.id);
      }
    }
    for (const id of replies.values()) keep.add(id);
    return keep;
  }

  // A Steer can interrupt a stream without saving it. Keep only text already
  // shown in this view, before the Steer that interrupted it. Never put this
  // fragment in session history, the answer's copy text or the step list.
  function keepInterruptedText(blocks, turn) {
    const previous = lastBlocks.find((b) => b.type === "live")?.summaryTurn;
    if (!previous?.working || previous.session !== turn.session) return;
    for (const old of lastBlocks) {
      if (old.type !== "agent" || old.item.kind !== "commentary" || !old.item.live) continue;
      if (!turn.openerIds.some((id) => previous.openerIds.includes(id))) return;
      const steer = blocks.find((b) => b.type === "user" && b.item.turnStart === false &&
        !b.item.live && !b.item.queued && !b.item.local && turn.openerIds.includes(b.id) &&
        (old.interruptedBy ? b.id === old.interruptedBy : !previous.openerIds.includes(b.id)));
      if (!steer) continue;
      const live = blocks.find((b) => b.id === old.id);
      if (live && (!live.item.live || live.item.kind !== "commentary")) continue;
      const draft = live || old;
      const text = squash(draft.item.text);
      if (live) blocks.splice(blocks.indexOf(live), 1);
      // A normal stream-to-saved handoff can share the Steer's patch.
      const start = blocks.findIndex((b) => b.id === turn.first);
      const replaced = blocks.some((b, i) => i >= start && b.type === "agent" && !b.interruptedBy &&
        squash(b.item.text).startsWith(text) && !lastBlocks.some((p) => p.id === b.id && p.item?.text === b.item.text));
      if (replaced) continue;
      blocks.splice(blocks.indexOf(steer), 0, { ...draft, interruptedBy: steer.id });
    }
  }

  function buildBlocks(items, working, phases) {
    const flat = [];
    let run = [];
    let board = [];
    function flushRun() {
      if (!run.length) return;
      flat.push({
        type: "steps",
        id: `g:${run[0].id}`,
        items: run,
      });
      run = [];
    }
    // A board run with something to read becomes a card; one with only status checks and waits
    // goes back to being step rows, so nothing disappears from the work fold.
    function flushBoard() {
      if (!board.length) return;
      const items = board;
      board = [];
      // Messages are content and stay in the transcript; waits, status checks and empty reads are
      // process, so they never get here (they join the run of steps).
      const posts = items.flatMap(boardPosts).filter((p) => !hiddenRevive(p.text));
      const rows = posts.map((p) => ({ post: p }));
      if (!rows.length) return;
      flushRun();
      flat.push({ type: "board", id: `b:${items[0].id}`, items, posts, rows });
    }

    const showFrom = commentaryStart(items, working);
    const savedReplies = repliesWithoutFinal(items, showFrom);
    for (const [index, item] of items.entries()) {
      switch (item.kind) {
        case "thought":
          flushBoard();
          run.push(item);
          break;
        case "tool": {
          if (item.tool && item.tool.name === "ask_question" && item.tool.status === "done") {
            flushBoard();
            flushRun();
            flat.push({ type: "asked", id: item.id, item, items: [item] });
            break;
          }
          // update_steps reports the whole checklist each time; a turn shows it once (closeTurn).
          if (item.tool && item.tool.name === "update_steps" && Array.isArray(item.tool.steps) && item.tool.steps.length) {
            flushBoard();
            flushRun();
            flat.push({ type: "checklist", id: `cl:${item.id}`, item, items: [item], steps: item.tool.steps });
            break;
          }
          const art = extractToolArtifact(item);
          if (art && item.tool && item.tool.status !== "failed" && item.tool.status !== "canceled") {
            flushBoard();
            flushRun();
            flat.push({ type: "artifact", id: `art:${item.id}`, item, artifact: art, items: [item] });
            break;
          }
          // What an agent sends (a post, a message, a new member's brief) is content when Settings >
          // Display shows agent messages; otherwise, like what it reads from the board, it is a step.
          if (appState.display.showAgentMessages && boardToolName(item) && boardPosts(item).some((p) => p.dir !== "in")) {
            flushRun();
            board.push(item);
            break;
          }
          flushBoard();
          run.push(item);
          break;
        }
        case "user":
          flushBoard();
          flushRun();
          flat.push({ type: "user", id: item.id, item, items: [item] });
          break;
        case "turn-break":
          flushBoard();
          flushRun();
          flat.push({ type: "turn-break", id: item.id, items: [] });
          break;
        case "inbox":
          if (hiddenRevive(item.text)) break;
          flushBoard();
          flushRun();
          // Any board post carrying a the user `cite` (whether initial spawn or follow-up post), plus
          // legacy `brief` items from historical transcripts, renders as the user's soft mist-blue
          // user bubble with the forwarding agent named above and no source line.
          if (item.brief || hasCite(item)) {
            flat.push({ type: "user", id: item.id, item, items: [item] });
            break;
          }
          // Another agent's message opens the turn it wakes. It shows only when asked for; otherwise the
          // turn's source line names who sent it (one line for the posts of one wake).
          if (!hiddenAgentInbox()) {
            flat.push({ type: "inbox", id: item.id, item, items: [item] });
          } else if (!item.turnStart && flat.length && flat[flat.length - 1].type === "source" && flat[flat.length - 1].item.kind === "inbox") {
            flat[flat.length - 1].items.push(item);
          } else {
            flat.push({ type: "source", id: item.id, item, items: [item] });
          }
          break;
        case "wake":
          // The agent's own timer or background job started the turn.
          flushBoard();
          flushRun();
          flat.push({ type: "source", id: item.id, item, items: [item] });
          break;
        case "commentary":
          if (index < showFrom && !savedReplies.has(item.id)) break;
          // Fall through to the normal streaming, Markdown and NO_REPLY handling.
        case "agent": {
          // A reply that has not written anything yet (or is still matching a NO_REPLY prefix while
          // streaming) is held back so the work area stays and "NO_" never flashes before collapsing.
          if (item.live && isStreamingNoReplyPrefix(item.text)) break;
          const cleaned = isNoReply(item.text) ? item.text : stripNoReplyLines(item.text, Boolean(item.live));
          const normalized = cleaned === item.text ? item : Object.assign({}, item, { text: cleaned });
          flushBoard();
          flushRun();
          flat.push({ type: "agent", id: item.id, item: normalized, items: [normalized] });
          break;
        }
        case "error":
          flushBoard();
          flushRun();
          flat.push({ type: "failure", id: item.id, item, items: [item] });
          break;
        default:
          // Notes (background task finished, timer ended, agy's system notices) show only when
          // asked for; hidden, the steps around them stay in one fold.
          if (!appState.display.showEvents) break;
          flushBoard();
          flushRun();
          flat.push({ type: "note", id: item.id, item, items: [item] });
          break;
      }
    }
    flushBoard();
    flushRun();

    const out = [];
    let turn = [];
    function dedupeTurnArtifacts(list) {
      const lastByPath = new Map();
      list.forEach((b, idx) => {
        if (b.type === "artifact" && b.artifact && b.artifact.relPath) {
          lastByPath.set(b.artifact.relPath, idx);
        }
      });
      if (!lastByPath.size) return list;
      return list.filter((b, idx) => b.type !== "artifact" || !b.artifact || !b.artifact.relPath || lastByPath.get(b.artifact.relPath) === idx);
    }
    // Two message panels or failures that only process stood between become one block.
    function pushContent(b) {
      const prev = out[out.length - 1];
      if (b.type === "board" && prev && prev.type === "board" && prev.turn === b.turn) {
        out[out.length - 1] = Object.assign({}, prev, {
          items: prev.items.concat(b.items), posts: prev.posts.concat(b.posts), rows: prev.rows.concat(b.rows),
        });
        return;
      }
      if (b.type === "failure" && prev && prev.type === "failure" && prev.turn === b.turn) {
        out[out.length - 1] = Object.assign({}, prev, {
          item: b.item,
          items: prev.items.concat(b.items),
        });
        return;
      }
      out.push(b);
    }
    // A turn shows only its content (text, messages, members, artifacts, questions, failures). Its
    // process also appears in the floating steps card and the full Reasoning sheet.
    // The message that opened the turn names its time and steps, which stay put while the turn's own
    // items are renamed (live text once saved).
    let opener = null;
    let openerItem = null;
    let openerTs = 0;
    let openerSources = [];
    let trailingSilent = [];
    function popOrphanSource() {
      const prev = out[out.length - 1];
      if (prev && prev.type === "source" && prev.id === opener) {
        out.pop();
        return prev;
      }
      return null;
    }
    // A turn's checklist is one block, where its first update_steps came, showing the latest list.
    function mergeChecklists(list, live) {
      const all = list.filter((b) => b.type === "checklist");
      if (!all.length) return list;
      const last = all[all.length - 1];
      const one = Object.assign({}, all[0], { item: last.item, steps: last.steps, live: Boolean(live) });
      return list.filter((b) => b.type !== "checklist" || b === all[0]).map((b) => (b === all[0] ? one : b));
    }
    function closeTurn(live, phases, last, stop) {
      const cur = mergeChecklists(dedupeTurnArtifacts(turn), live);
      turn = [];
      // A turn the user stopped keeps its card, with Stopping and then Stopped as its newest line, until
      // the next message; what it said before the stop stays above it.
      if (stop) {
        trailingSilent = [];
        const first = cur.find((b) => b.items && b.items.length);
        const from = first ? first.items[0].id : cur.length ? cur[0].id : opener || "";
        const rows = cur.filter((b) => b.type === "steps" || b.type === "board").flatMap((b) => b.items);
        for (const b of cur) if (b.type !== "steps" && b.type !== "board") pushContent(Object.assign(b, { turn: from }));
        const prev = out[out.length - 1];
        const joined = Boolean(prev && prev.type === "checklist" && prev.turn === from);
        if (joined) prev.joined = true;
        const ts = cur.flatMap((b) => b.items || []).map((it) => it.ts || 0).filter(Boolean);
        out.push({ type: "live", id: "live", items: rows, from, joined, start: openerTs || (ts.length ? Math.min(...ts) : 0),
          phases: phases || stop.phases, stop: stop.failed ? "failed" : stop.done ? "stopped" : "stopping",
          stopAt: stop.at, stopSecs: stop.done ? (stop.done - stop.at) / 1000 : null });
        return;
      }
      // A turn that has started working (whether the user sent a message here, or another agent, a
      // timer, a brief or another device woke it) shows its card at once before the first step.
      if (!cur.length) {
        if (live) {
          out.push({ type: "live", id: "live", items: [], from: opener || "", opener: opener || "",
          joined: false, start: openerTs, phases, waiting: !phases });
        } else {
          // A finished wake/turn with no steps and no reply leaves no orphan source line in the stream.
          const popped = popOrphanSource();
          if (popped) {
            const ts = (popped.items || []).reduce((m, it) => Math.max(m, it.ts || 0), 0);
            trailingSilent.push({ from: "", sources: popped.items || [], ts });
          }
        }
        return;
      }
      const first = cur.find((b) => b.items && b.items.length);
      const from = first ? first.items[0].id : cur[0].id;
      const process = cur.filter((b) => b.type === "steps").flatMap((b) => b.items);
      const meta = () => {
        const ends = cur.flatMap((b) => b.items).map((it) => it.ts || 0).filter(Boolean);
        return {
          type: "meta", id: `m:${opener || from}`, items: process, from, pending: Boolean(live),
          steps: process.length, ts: ends.length ? Math.max(...ends) : 0,
          secs: ends.length ? Math.max(...ends) - Math.min(...ends) : 0,
          // What the turn said, as written, for its copy button.
          md: cur.filter((b) => b.type === "agent").flatMap((b) => b.items).map((it) => String(it.text || "").trim()).filter((t) => t && !isNoReply(t)).join("\n\n"),
        };
      };
      // The checklist is not where the turn has got to: right after an update the live area stays.
      const tailBlock = cur.filter((b) => b.type !== "checklist").pop();
      const tail = tailBlock ? tailBlock.type : "checklist";
      // The last turn failing before it said anything keeps its card, the error as its newest line
      // (it came in like any step), instead of the card going and a red line taking its place.
      const said = cur.filter((b) => b.type !== "steps" && b.type !== "board" && b.type !== "checklist");
      if (last && said.length && said.every((b) => b.type === "failure")) {
        trailingSilent = [];
        const rows = cur.filter((b) => b.type === "steps" || b.type === "board").flatMap((b) => b.items);
        for (const b of cur) if (b.type === "checklist") pushContent(Object.assign(b, { turn: from }));
        const prev = out[out.length - 1];
        const joined = Boolean(prev && prev.type === "checklist" && prev.turn === from);
        if (joined) prev.joined = true;
        const ts = cur.flatMap((b) => b.items || []).map((it) => it.ts || 0).filter(Boolean);
        out.push({ type: "live", id: "live", items: rows, from, opener: opener || "",
          joined, start: openerTs || (ts.length ? Math.min(...ts) : 0),
          phases, errors: said.map((b) => b.item) });
        return;
      }
      if (live && (tail === "steps" || tail === "board" || tail === "checklist")) {
        // While the turn works it keeps one fixed area below what it has said so far, showing its
        // latest steps; messages to and from other agents are rows there too, and once the turn
        // ends they stay in the transcript as message panels.
        const rows = cur.filter((b) => b.type === "steps" || b.type === "board").flatMap((b) => b.items);
        for (const b of cur) {
          if (b.type === "steps" || b.type === "board") continue;
          if (b.type === "agent" && (isNoReply(b.item.text) || !String(b.item.text || "").trim())) continue;
          pushContent(Object.assign(b, { turn: from }));
        }
        // A checklist right above the live area shares one pane with it.
        const prev = out[out.length - 1];
        const joined = Boolean(prev && prev.type === "checklist" && prev.turn === from);
        if (joined) prev.joined = true;
        const ts = cur.flatMap((b) => b.items || []).map((it) => it.ts || 0).filter(Boolean);
        const start = openerTs || (ts.length ? Math.min(...ts) : 0);
        out.push({ type: "live", id: "live", items: rows, from, opener: opener || "",
          joined, start, phases });
        return;
      }
      const agentBlocks = cur.filter((b) => b.type === "agent");
      const hasVisibleAgent = agentBlocks.some((b) => String(b.item.text || "").trim() && !isNoReply(b.item.text));
      const lastAgent = agentBlocks[agentBlocks.length - 1];
      const isSilentReply = Boolean(!hasVisibleAgent && lastAgent && isNoReply(lastAgent.item.text));
      // A turn whose only reply starts with NO_REPLY hides its agent text (even during the brief
      // window before working flips to false) and folds into the resting avatar's status line.
      // If an earlier visible agent reply already exists in the same turn, drop only NO_REPLY blocks
      // so a trailing silent reply can never swallow visible text (app-bugs#332).
      const content = isSilentReply
        ? cur.filter((b) => b.type !== "steps" && b.type !== "agent" && b.type !== "checklist")
        : cur.filter((b) => b.type !== "steps" && !(b.type === "agent" && (isNoReply(b.item.text) || !String(b.item.text || "").trim())));
      if (!content.length) {
        const popped = (!live || isSilentReply) ? popOrphanSource() : null;
        if (isSilentReply || (!live && (popped || process.length))) {
          const ends = cur.flatMap((b) => b.items || []).map((it) => it.ts || 0).filter(Boolean);
          const ts = ends.length ? Math.max(...ends) : openerTs;
          trailingSilent.push({ from: process.length || isSilentReply ? from : "", sources: openerSources, ts });
        }
        return;
      }
      trailingSilent = [];
      for (const b of content) pushContent(Object.assign(b, { turn: from }));
      out.push(meta());
      // Still working after what it wrote (the user, 2026-11-30: "working but no reasoning steps"): the
      // card rests while the text may be the turn's end, then says it is working (liveArea.update).
      if (live && working) {
        const said = cur[cur.length - 1];
        const it = said.item || (said.items || [])[said.items ? said.items.length - 1 : 0] || {};
        out.push({ type: "live", id: "live", items: [], from, opener: opener || "",
          joined: false, start: 0, phases: null, rest: true,
          after: `${it.id || said.id}:${String(it.text || "").length}`, silent: [] });
      }
    }

    for (const block of flat) {
      if (block.type === "turn-break") {
        closeTurn(false);
        opener = `${block.id}:`;
        openerTs = 0;
        openerSources = [];
      } else if (block.type === "user" || block.type === "inbox" || block.type === "source") {
        closeTurn(false);
        if (block.type === "user" || block.type === "inbox") trailingSilent = [];
        out.push(block);
        opener = block.id;
        openerItem = block.item || null;
        openerTs = (block.item && block.item.ts) || 0;
        openerSources = block.type === "source" || block.type === "inbox" ? (block.items || []) : [];
      } else {
        turn.push(block);
      }
    }
    // Only a send in the transcript can start the footer clock. Queued sends wait in the tray.
    const mine = phases && openerItem && (openerItem.id === phases.local || (phases.copies || []).includes(openerItem.id));
    // Stop belongs to the turn it was pressed in; the next message starts a turn without it.
    let stop = stopState && stopState.session === appState.sessionId ? stopState : null;
    if (stop && stop.opener === undefined) stop.opener = opener;
    if (stop && stop.opener !== opener) stop = stopState = null;
    closeTurn(Boolean(working) || Boolean(mine), mine ? phases : null, true, stop);
    // Preserve the footer slot even when the turn left no visible content.
    if (appState.look && appState.look.shape && !out.some((b) => b.type === "live")) {
      out.push({ type: "live", id: "live", items: [], from: "", joined: false, start: 0, phases: null, rest: true,
        silent: trailingSilent });
    }
    const footer = out.find((b) => b.type === "live");
    if (footer) {
      const current = summaryTurn(flat, Boolean(working || mine));
      if (working) keepInterruptedText(out, current);
      // An uncommitted wake occupies the avatar row until it has content
      // to introduce. Rebuilding from flat promotes it with the first reply.
      const source = out.at(-2);
      if (working && source?.type === "source" && source.id === opener && out.at(-1) === footer) {
        footer.source = source;
        out.splice(-2, 1);
      }
      footer.summaryTurn = current;
      // The list is session-wide. Only this turn's own progress can drive its avatar status.
      footer.checklist = progressRows(appState.progress);
      footer.topRows = footer.checklist.filter(r => r.step.status !== "cancelled");
      footer.progressRows = turnProgress(current, appState.progress, footer.topRows);
      if (footer.rest && !current.working) {
        footer.lastSteps = { items: current.steps, from: current.from };
      } else if (current.steps.length || (current.working && footer.progressRows.length)) {
        footer.items = current.steps;
        footer.from = current.from || footer.from;
        // Keep the footer resting while the reply takes over. Earlier tool
        // calls remain available in Steps but are no longer the current step.
        if (!footer.after || activeSummaryEntries(footer).length) footer.rest = false;
        footer.waiting = false;
        if (!footer.stop) footer.phases = null;
      }
    }
    return out;
  }

  // ---- Application State ----------------------------------------------------

  const appState = {
    platform: "ios",
    hardwareKeyboard: false,
    theme: "auto", // "light" | "dark" | "auto"
    screen: "none", // "chat" | "home" | "artifact" | "none"
    sessionId: null,
    title: "",
    working: false,
    linkDown: false, // this device's own link to the runner is down (the Reconnecting pill)
    closedThrough: null,
    question: null,
    readOnly: false,
    model: null,
    models: [],
    members: [],
    // Every board agent's name by its id (from the app, `Mentions.labels`), for "@id" in sent messages.
    agentLabels: {},
    // Every board agent's mark ({shape, face, color, name, label, conversation}) by its id and by its
    // conversation, from the app (`Mentions.labels`, i.e. AppModel.look(of:)). The page never makes a mark.
    agentLooks: {},
    artifacts: [],
    progress: null,
    liveSummary: null,
    look: null, // the conversation's own avatar ({shape, face, color, state, pose})
    nextWake: null,
    nextWakeTitle: null,
    backgroundTasks: [],
    artifactKey: "",
    artifact: null,
    insetTop: 0,
    insetBottom: 0,
    hasOlder: false,
    loading: false,
    error: null,
    itemsMap: new Map(),
    itemsOrder: [],
    // Display options from the conversation details (Swift UserDefaults)
    display: { showEvents: false, hideThinking: true, hideRevive: false, showAgentMessages: false },
    // Home state
    home: {
      mode: "chat",
      model: null,
      models: [],
      active: [],
      error: null,
    },
  };

  // ---- Theme, Sandboxed Generative UI (<agent-embed>) & Rich Hydration ------

  const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");
  const liveEmbeds = new Map(); // embedId -> { iframe, mode, url, lastHeight }
  let embedSeq = 0;

  function effectiveTheme() {
    if (appState.theme === "light" || appState.theme === "dark") return appState.theme;
    return darkMedia.matches ? "dark" : "light";
  }

  function semanticThemeVars(theme, platform) {
    const dark = theme === "dark";
    const mac = platform === "mac";
    if (dark) {
      return {
        "--background": mac ? "#1e1e1e" : "#000000",
        "--content": mac ? "#1e1e1e" : "#0c0c0e",
        "--card": mac ? "#262629" : "#1c1c1e",
        "--sidebar": mac ? "#222225" : "#141416",
        "--card-border": "rgba(255, 255, 255, 0.12)",
        "--border": "rgba(84, 84, 88, 0.65)",
        "--foreground": "#ffffff",
        "--muted-foreground": "rgba(235, 235, 245, 0.62)",
        "--placeholder": "rgba(235, 235, 245, 0.36)",
        "--code-foreground": "#f2f2f7",
        "--primary": "#0a84ff",
        "--primary-foreground": "#ffffff",
        "--secondary": "#2c2c2e",
        "--secondary-foreground": "#ffffff",
        "--accent": "#0a84ff",
        "--link": "#0a84ff",
        "--success": "#30d158",
        "--warning": "#ff9f0a",
        "--error": "#ff453a",
        "--chart-1": "#0a84ff",
        "--chart-2": "#30d158",
        "--chart-3": "#ff9f0a",
        "--chart-4": "#bf5af2",
        "--chart-5": "#ff375f",
        "--chart-6": "#64d2ff",
      };
    }
    return {
      "--background": "#ffffff",
      "--content": "#ffffff",
      "--card": "#f2f2f7",
      "--sidebar": "#f5f5f7",
      "--card-border": "rgba(60, 60, 67, 0.14)",
      "--border": "rgba(60, 60, 67, 0.18)",
      "--foreground": "#000000",
      "--muted-foreground": "rgba(60, 60, 67, 0.62)",
      "--placeholder": "rgba(60, 60, 67, 0.36)",
      "--code-foreground": "#1c1c1e",
      "--primary": "#007aff",
      "--primary-foreground": "#ffffff",
      "--secondary": "#e5e5ea",
      "--secondary-foreground": "#000000",
      "--accent": "#007aff",
      "--link": "#007aff",
      "--success": "#34c759",
      "--warning": "#ff9500",
      "--error": "#ff3b30",
      "--chart-1": "#007aff",
      "--chart-2": "#34c759",
      "--chart-3": "#ff9500",
      "--chart-4": "#af52de",
      "--chart-5": "#ff2d55",
      "--chart-6": "#5ac8fa",
    };
  }

  const EMBED_CSP = "default-src 'none'; script-src 'unsafe-inline' https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js; style-src 'unsafe-inline'; img-src data: swarm: blob:; font-src data:; connect-src 'none'; media-src data: blob:; frame-src 'none'; form-action 'none'; base-uri 'none';";

  function buildSandboxedHtml(rawHtml, opts) {
    const mode = opts.mode === "standalone" ? "standalone" : "inline";
    const theme = opts.theme === "dark" ? "dark" : "light";
    const platform = opts.platform || appState.platform;
    const embedId = String(opts.embedId || "");
    const vars = semanticThemeVars(theme, platform);
    const varsCss = Object.entries(vars).map(([k, v]) => `${k}:${v}`).join(";");
    const topInset = mode === "standalone" ? Math.max(0, Number(opts.insetTop) || 0) : 0;
    const bottomInset = mode === "standalone" ? Math.max(0, Number(opts.insetBottom) || 0) : 0;

    const headInject =
      `<meta charset="utf-8">` +
      `<meta name="viewport" content="width=device-width, initial-scale=1">` +
      `<meta http-equiv="Content-Security-Policy" content="${EMBED_CSP}">` +
      `<style data-swarm-embed-base="1">` +
      `:root{${varsCss};color-scheme:${theme};--swarm-inset-top:${topInset}px;--swarm-inset-bottom:${bottomInset}px;}` +
      `html,body{margin:0;padding:0;color:var(--foreground);font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif;font-size:14px;line-height:1.5;-webkit-font-smoothing:antialiased;}` +
      (mode === "inline"
        ? `html,body{background:transparent;overflow-x:hidden;height:auto!important;min-height:0!important;}`
        : `html,body{background:var(--background);min-height:100%;}`) +
      `</style>` +
      `<script data-swarm-embed-boot="1">(function(){` +
      `var id=${JSON.stringify(embedId)};var mode=${JSON.stringify(mode)};` +
      `var root=document.documentElement;root.classList.toggle("light",${theme === "light" ? "true" : "false"});` +
      `window.addEventListener("message",function(e){` +
      `var d=e&&e.data;if(!d||typeof d!=="object")return;` +
      `if(d.type==="swarm-theme"){` +
      `var isLight=d.theme==="light";root.classList.toggle("light",isLight);root.style.colorScheme=isLight?"light":"dark";` +
      `if(d.vars){for(var k in d.vars){if(Object.prototype.hasOwnProperty.call(d.vars,k))root.style.setProperty(k,d.vars[k]);}}` +
      `window.dispatchEvent(new CustomEvent("themechange",{detail:{theme:d.theme}}));` +
      `}else if(d.type==="swarm-inset"){` +
      `if(typeof d.top==="number")root.style.setProperty("--swarm-inset-top",Math.max(0,d.top)+"px");` +
      `if(typeof d.bottom==="number")root.style.setProperty("--swarm-inset-bottom",Math.max(0,d.bottom)+"px");` +
      `}});` +
      (mode === "inline"
        ? `var lastH=0,raf=0;` +
          `function measure(){raf=0;if(!document.body)return;` +
          `var h=Math.ceil(Math.max(document.body.scrollHeight,document.body.offsetHeight));` +
          `if(h>0&&Math.abs(h-lastH)>=1){lastH=h;try{window.parent.postMessage({type:"swarm-embed-height",embedId:id,height:h},"*");}catch(_){}}}` +
          // A hidden frame may hold its animation frames back: a timer measures anyway.
          `var pt=0;function ping(){if(!raf)raf=requestAnimationFrame(measure);clearTimeout(pt);pt=setTimeout(function(){raf=0;measure();},100);}` +
          `document.addEventListener("DOMContentLoaded",function(){` +
          `if(window.ResizeObserver&&document.body){new ResizeObserver(ping).observe(document.body);}` +
          `if(window.MutationObserver&&document.body){new MutationObserver(ping).observe(document.body,{childList:true,subtree:true,attributes:true,characterData:true});}` +
          `ping();setTimeout(ping,120);setTimeout(ping,400);});` +
          `window.addEventListener("load",function(){ping();setTimeout(ping,120);});`
        : "") +
      `})();<` + `/script>`;

    const src = String(rawHtml || "");
    if (/<head\b[^>]*>/i.test(src)) {
      return src.replace(/<head\b([^>]*)>/i, `<head$1>${headInject}`);
    }
    if (/<html\b[^>]*>/i.test(src)) {
      return src.replace(/<html\b([^>]*)>/i, `<html$1><head>${headInject}</head>`);
    }
    return `<!DOCTYPE html><html class="${theme === "light" ? "light" : ""}"><head>${headInject}</head><body>${src}</body></html>`;
  }

  function pruneDisconnectedEmbeds() {
    for (const [id, entry] of liveEmbeds.entries()) {
      if (!entry.iframe || !entry.iframe.isConnected) {
        liveEmbeds.delete(id);
      }
    }
  }

  function broadcastThemeToEmbeds() {
    pruneDisconnectedEmbeds();
    const theme = effectiveTheme();
    const vars = semanticThemeVars(theme, appState.platform);
    for (const entry of liveEmbeds.values()) {
      try {
        if (entry.iframe.contentWindow) {
          entry.iframe.contentWindow.postMessage({ type: "swarm-theme", theme, vars }, "*");
        }
      } catch (_) {}
    }
  }

  function broadcastInsetToEmbeds() {
    pruneDisconnectedEmbeds();
    for (const entry of liveEmbeds.values()) {
      if (entry.mode !== "standalone") continue;
      try {
        if (entry.iframe.contentWindow) {
          entry.iframe.contentWindow.postMessage({
            type: "swarm-inset",
            top: appState.insetTop,
            bottom: appState.insetBottom,
          }, "*");
        }
      } catch (_) {}
    }
  }

  function syncThemeDependents() {
    broadcastThemeToEmbeds();
    window.SwarmMarkdown.renderMermaid(root, effectiveTheme(), () => {
      if (appState.screen === "chat") {
        stabilize();
        followBottom(120);
      }
    });
  }

  function applyTheme(theme) {
    const next = (theme === "light" || theme === "dark") ? theme : "auto";
    appState.theme = next;
    if (next === "auto") {
      delete document.documentElement.dataset.theme;
    } else {
      document.documentElement.dataset.theme = next;
    }
    syncThemeDependents();
  }

  if (darkMedia && typeof darkMedia.addEventListener === "function") {
    darkMedia.addEventListener("change", () => {
      if (appState.theme === "auto") syncThemeDependents();
    });
  }

  window.addEventListener("message", (e) => {
    const d = e && e.data;
    if (!d || d.type !== "swarm-embed-height" || !d.embedId) return;
    const entry = liveEmbeds.get(d.embedId);
    if (!entry || !entry.iframe || !entry.iframe.isConnected) return;
    if (entry.iframe.contentWindow && e.source !== entry.iframe.contentWindow) return;
    const rawH = Math.ceil(Number(d.height) || 0);
    if (rawH <= 0) return;
    const clamped = Math.min(800, Math.max(48, rawH));
    if (entry.lastHeight === clamped) return;
    entry.lastHeight = clamped;
    if (appState.screen === "chat" && !loopRaf) pinBlock();
    entry.iframe.style.height = `${clamped}px`;
    entry.iframe.setAttribute("scrolling", rawH > 800 ? "auto" : "no");
    if (appState.screen === "chat") {
      stabilize();
      followBottom(120);
    }
  });

  function sameOriginFetchUrl(url) {
    if (!url) return "";
    if (window.location && window.location.protocol === "swarm:") {
      if (/^swarm:\/\/api\//i.test(url)) {
        return `swarm://app/__api/${url.slice("swarm://api/".length)}`;
      }
      if (url.startsWith("/v1/")) {
        return `swarm://app/__api${url}`;
      }
    }
    return url;
  }

  function resolveEmbedFetchUrl(baseUrl, relPath) {
    if (!baseUrl) return "";
    let out = baseUrl;
    const art = findSessionArtifact(relPath);
    const stamp = art && (art.updatedAt || art.mtime);
    if (stamp && /^swarm:\/\/api\//i.test(out) && !out.includes("?")) {
      out = `${out}?v=${encodeURIComponent(String(stamp))}`;
    }
    return sameOriginFetchUrl(out);
  }

  function hydrateEmbeds(container) {
    if (!container) return;
    pruneDisconnectedEmbeds();
    const nodes = container.querySelectorAll(".agent-embed");
    for (const wrap of nodes) {
      if (wrap.dataset.embedBound) continue;
      const frame = wrap.querySelector("iframe.agent-embed-frame");
      const rawUrl = wrap.dataset.embedUrl || "";
      const relPath = wrap.dataset.embedPath || "";
      if (!frame || !rawUrl) continue;
      const embedId = `emb-${++embedSeq}`;
      wrap.dataset.embedBound = embedId;
      liveEmbeds.set(embedId, { iframe: frame, mode: "inline", url: rawUrl, lastHeight: 0 });

      const inlineOverride = window.__swarmEmbedContent && (window.__swarmEmbedContent[relPath] || window.__swarmEmbedContent[rawUrl]);
      const loadPromise = typeof inlineOverride === "string"
        ? Promise.resolve(inlineOverride)
        : fetch(resolveEmbedFetchUrl(rawUrl, relPath)).then((r) => {
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            return r.text();
          });

      loadPromise.then((html) => {
        if (!frame.isConnected) {
          liveEmbeds.delete(embedId);
          return;
        }
        frame.srcdoc = buildSandboxedHtml(html, {
          mode: "inline",
          theme: effectiveTheme(),
          platform: appState.platform,
          embedId,
        });
      }).catch(() => {
        if (!wrap.isConnected) return;
        liveEmbeds.delete(embedId);
        const stage = wrap.querySelector(".agent-embed-stage");
        if (stage) {
          stage.innerHTML = `<div class="agent-embed-error">Unable to load widget</div>`;
        }
      });
    }
  }

  function applyCarouselNavState(carousel, idx, count) {
    carousel.dataset.carouselIdx = String(idx);
    const prev = carousel.querySelector('[data-carousel-dir="-1"]');
    const next = carousel.querySelector('[data-carousel-dir="1"]');
    if (prev) prev.disabled = idx <= 0;
    if (next) next.disabled = idx >= count - 1;
    carousel.querySelectorAll(".md-carousel-dot").forEach((dot, i) => {
      const active = i === idx;
      dot.classList.toggle("active", active);
      dot.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  // A slide picked with the buttons or dots is the current one while the track glides to it: the
  // scroll position passes the slides in between (the dot went back to the first slide for the first
  // half of the glide). A drag or wheel on the track hands the index back to the scroll position.
  function goToSlide(carousel, track, idx, count) {
    applyCarouselNavState(carousel, idx, count);
    carousel.carouselTarget = idx;
    track.scrollTo({ left: idx * track.clientWidth, behavior: reduceMotion.matches ? "auto" : "smooth" });
  }

  function syncCarouselNav(carousel) {
    const track = carousel.querySelector(".md-carousel-track");
    if (!track) return;
    const width = track.clientWidth || 1;
    if (carousel.carouselTarget != null) {
      const goal = Math.min(carousel.carouselTarget * width, track.scrollWidth - track.clientWidth);
      if (Math.abs(track.scrollLeft - goal) >= 1) return;
      carousel.carouselTarget = null;
    }
    const count = track.querySelectorAll(".md-carousel-slide").length;
    const idx = Math.max(0, Math.min(count - 1, Math.round(track.scrollLeft / width)));
    applyCarouselNavState(carousel, idx, count);
  }

  function hydrateCarousels(container) {
    if (!container) return;
    for (const carousel of container.querySelectorAll(".md-carousel")) {
      const track = carousel.querySelector(".md-carousel-track");
      if (!track || track.dataset.carouselBound) continue;
      track.dataset.carouselBound = "1";
      let raf = 0;
      track.addEventListener("scroll", () => {
        if (raf) return;
        raf = requestAnimationFrame(() => {
          raf = 0;
          syncCarouselNav(carousel);
        });
      }, { passive: true });
      const handBack = () => { carousel.carouselTarget = null; };
      track.addEventListener("pointerdown", handBack, { passive: true });
      track.addEventListener("wheel", handBack, { passive: true });
      syncCarouselNav(carousel);
    }
  }

  function hydrateRichContent(container) {
    if (!container) return;
    if (container.querySelector(".md-carousel")) hydrateCarousels(container);
    if (container.querySelector(".agent-embed:not([data-embed-bound])")) hydrateEmbeds(container);
    if (container.querySelector(".md-mermaid:not(.is-rendered)")) {
      window.SwarmMarkdown.renderMermaid(container, effectiveTheme(), () => {
        if (appState.screen === "chat") {
          stabilize();
          followBottom(120);
        }
      });
    }
  }

  // ---- Inline Artifact Helpers ----------------------------------------------

  function findSessionArtifact(relPath) {
    if (!relPath || !Array.isArray(appState.artifacts)) return null;
    const norm = String(relPath).replace(/^\/+/, "");
    return appState.artifacts.find((a) => a && (a.relPath === norm || a.id === norm || a.name === norm)) || null;
  }

  function inferArtifactKind(nameOrPath) {
    const clean = String(nameOrPath || "").split("?")[0].split("#")[0].toLowerCase();
    if (/\.(md|markdown)$/.test(clean)) return "markdown";
    if (/\.(html?|htm)$/.test(clean)) return "html";
    if (/\.(png|jpe?g|webp|gif|svg|heic)$/.test(clean)) return "image";
    return "file";
  }

  function artifactIcon(kind) {
    switch (kind) {
      case "markdown": return "description";
      case "html": return "widgets";
      case "image": return "image";
      default: return "article";
    }
  }

  function extractToolArtifact(item) {
    if (!item || item.kind !== "tool" || !item.tool) return null;
    const raw = item.tool.artifact && typeof item.tool.artifact === "object" ? item.tool.artifact : null;
    if (!raw || raw.userFacing === false) return null;
    const relPath = String(raw.relPath || raw.name || "").replace(/^\/+/, "");
    if (!relPath) return null;
    const live = findSessionArtifact(relPath);
    const kind = (live && live.kind) || raw.kind || inferArtifactKind(relPath);
    const name = (live && live.name) || raw.name || relPath.split("/").pop();
    const requestFeedback = live ? Boolean(live.requestFeedback) : Boolean(raw.requestFeedback);
    const approved = live ? Boolean(live.approved) : Boolean(raw.approved);
    const convId = raw.sessionId || appState.sessionId || "";
    const url = resolveMediaUrl((live && live.url) || raw.url || (convId ? window.SwarmMarkdown.brainMediaUrl(convId, relPath) : ""));
    return { name, relPath, kind, requestFeedback, approved, sessionId: convId, url };
  }

  function renderArtifactCardHtml(block) {
    const art = block.artifact;
    if (!art) return "";
    const needsReview = Boolean(art.requestFeedback) && !art.approved;
    const icon = artifactIcon(art.kind);
    return `<button class="artifact-card" type="button"` +
      ` data-open-artifact-conv="${esc(art.sessionId || appState.sessionId || "")}"` +
      ` data-open-artifact-path="${esc(art.relPath)}"` +
      ` data-open-artifact-url="${esc(art.url || "")}">` +
      `<span class="artifact-card-icon">${sym(icon, 18)}</span>` +
      `<span class="artifact-card-name">${esc(art.name)}</span>` +
      `${needsReview ? `<span class="artifact-card-review"><span class="artifact-review-dot"></span><span>Review</span></span>` : ""}` +
      `<span class="artifact-card-chev">${sym("chevron_right", 18)}</span>` +
      `</button>`;
  }

  // Persistent UI states across incremental patches
  const openFolds = new Set();
  const openQuoteFolds = new Set();
  const blockNodes = new Map(); // blockId -> { el, sig }
  const pendingNodes = new Map(); // itemId -> { el, sig, key }
  const itemSeenBatch = new Map(); // itemId -> batch number when first seen
  let patchBatch = 0;
  let pendingListEl = null;
  let lastPendingCount = 0;
  let transcriptEl = null;
  let stickToBottom = true;
  const OLDER_TIMEOUT_MS = 8000;
  const OLDER_MAX_RETRIES = 2;
  const OLDER_RETRY_BASE_MS = 2000;
  let olderFill = { session: null, waitingFor: undefined, since: 0, pages: 0, retries: 0, retryAfter: 0 };
  // Older items that arrived while the reader's finger or momentum still moved the page: the
  // transcript keeps starting at this item until the page has settled (see holdOlder).
  let olderHold = null;
  let olderHoldTimer = 0;
  let olderTimeoutTimer = 0;
  let olderRetryTimer = 0;
  let renderedFirst = null;
  let isAutoScrolling = false;
  let lastBlocks = [];
  let pendingRenderRaf = 0;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  function distanceFromBottom() {
    const doc = document.documentElement;
    return Math.max(0, doc.scrollHeight - (window.scrollY + window.innerHeight));
  }

  const glideMs = 80;
  let bottomJump = null;
  function scrollToBottom(smooth) {
    // The content's end, never the spacer's: jumping to the spacer's end while a turn worked (when
    // the spacer does not ease) left the whole screen blank until the chat was switched.
    floorTotal = 0;
    setFloor(0);
    floorTotal = contentHeight();
    stickToBottom = true;
    bottomJump = null;
    if (smooth) {
      // A tap ends the previous scroll gesture. Let the existing follower own the
      // glide so its writes cannot cancel a competing native smooth scroll.
      lastReaderScroll = -1e9;
      releasedAt = 0;
      const end = floorTotal - window.innerHeight;
      const jump = bottomJump = { start: performance.now(), end, gap: end - window.scrollY };
      // Start the glide at the tap, independent of any queued reader frame.
      if (loopRaf) cancelAnimationFrame(loopRaf);
      loopRaf = 0;
      followBottom();
      // After four time constants a tap should have covered 98% of the
      // distance. Advance the same follower if no display frame was available.
      setTimeout(() => {
        if (bottomJump === jump && performance.now() - loopLast >= glideMs) followNow(loopContent);
      }, 4 * glideMs);
    } else {
      setScroll(Math.max(0, document.documentElement.scrollHeight - window.innerHeight));
    }
    pinBlock();
  }

  // ---- Scroll position ------------------------------------------------------
  // Only three things move the transcript (measured in the iPhone simulator's WKWebView, build 44):
  // 1. Content that changes above what is on screen never moves what is on screen. WebKit has no CSS
  //    scroll anchoring (`overflow-anchor`), so the page does it: the first block on screen keeps its
  //    place, corrected in the same frame before paint. Without it a turn folding its steps above
  //    the screen threw the text being read about 100pt back.
  // 2. At the bottom, new content glides into view (time constant 80 ms).
  // 3. When the page's end comes up while following the bottom (the composer back to one line after
  //    a send, a block folding), a spacer under the transcript takes the lost height. It
  //    waits for what comes next (the sent message, the next tool step) to fill it, then eases away.
  //    Easing it away at once dropped the transcript 57pt in the 20 ms before the sent message arrived.
  // A finger, momentum or the rubber band owns scrolling until the reader stops.
  // While the keyboard moves only the layout correction below can follow the dock.
  let touching = false;
  let touchMoved = false;
  let releasedAt = 0;      // touchend time until the page has settled, then 0
  let lastNativeScroll = 0;
  let viewportBusyUntil = 0;
  let lastScrollY = 0;
  let lastReaderScroll = -1e9; // the reader's last scroll: wheel, trackpad (and its momentum), keys
  function readerScrolling(now) {
    return touching || now - lastReaderScroll < 160 ||
      (releasedAt > 0 && (now - releasedAt < 120 || now - lastNativeScroll < 160));
  }

  function settling(now) {
    return now < viewportBusyUntil || readerScrolling(now);
  }

  let ownScrollY = -1;     // where the page's own last write put it
  function setScroll(y, smooth) {
    isAutoScrolling = true;
    window.scrollTo({ left: 0, top: y, behavior: smooth ? "smooth" : "auto" });
    lastScrollY = ownScrollY = window.scrollY;
    requestAnimationFrame(() => { isAutoScrolling = false; });
  }

  const safeProbe = document.createElement("div");
  safeProbe.setAttribute("aria-hidden", "true");
  safeProbe.style.cssText = "position:fixed;top:0;left:0;width:0;height:0;visibility:hidden;pointer-events:none;padding-top:calc(var(--inset-top) + var(--safe-top));padding-bottom:calc(var(--inset-bottom) + var(--safe-bottom));";
  document.body.appendChild(safeProbe);

  function getSafeTop() {
    return parseFloat(getComputedStyle(safeProbe).paddingTop) || 0;
  }
  function getSafeBottom() {
    return parseFloat(getComputedStyle(safeProbe).paddingBottom) || 0;
  }

  let lastViewportWidth = window.innerWidth;
  let lastVvHeight = 0;
  // The software keyboard under the composer, as the app reports it with the composer (`dock`).
  let lastKbOpen = false;

  function hasHardwareKeyboard() {
    return appState.platform === "mac" || appState.hardwareKeyboard;
  }

  function setHardwareKeyboard(connected) {
    const next = Boolean(connected);
    document.documentElement.dataset.hwKeyboard = next ? "1" : "0";
    appState.hardwareKeyboard = next;
  }

  // The keyboard never resizes the page (the composer is native and rides above the keyboard on its
  // own): what changes the viewport here is the window or the pane.
  function syncVisualViewport() {
    const vv = window.visualViewport;
    const vw = window.innerWidth;
    const vh = vv ? vv.height : window.innerHeight;
    const widthChanged = Math.abs(vw - lastViewportWidth) > 20;
    if (widthChanged) {
      lastViewportWidth = vw;
      // Text reflowing at a new width (the window resized, the pane opened) is not content giving
      // way: a conversation whose lines now fit wider must give the height back instead of keeping
      // it as blank space under the turn. The pinned block holds the reading position through it.
      if (appState.screen === "chat") { floorGiving = true; floorTotal = contentHeight(); setFloor(0); }
    }
    setUserClampHeight(vh);
    const vhPx = Math.round(vh);
    const heightChanged = vhPx !== lastVvHeight;
    if (heightChanged) {
      lastVvHeight = vhPx;
      document.documentElement.style.setProperty("--vv-height", `${vhPx}px`);
    }
    if (widthChanged || heightChanged) {
      syncPendingScrollable();
      syncDock();
      if (appState.screen === "chat" && stickToBottom) followBottom();
    }
  }

  window.addEventListener("resize", syncVisualViewport);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", syncVisualViewport);
    window.visualViewport.addEventListener("scroll", syncVisualViewport);
  }

  // The pinned blocks: where they sat in the document, and the scroll position, when last seen.
  // Reading further up we anchor from the first visible block downward; at the bottom we anchor
  // from the last content block upward, skipping ephemeral turn-source lines (which collapse away
  // when a silent turn finishes) and keeping fallback anchors so a single removed/leaving block
  // never drops the scroll anchor.
  let pin = null;
  let foldAnchor = null;
  function pinBlock() {
    pin = null;
    if (appState.screen !== "chat" || !transcriptEl) return;
    const anchors = visiblePinAnchors(stickToBottom);
    if (anchors.length) {
      const y = window.scrollY;
      pin = { anchors: anchors.map((el) => ({ el, top: el.getBoundingClientRect().top + y })), y };
    }
  }
  // `lost`: the page just got shorter and WebKit pulled it back to its end. That is undone even while
  // the keyboard moves (the composer's bottom padding drops by the home indicator's 26pt once it is up).
  function holdPin(now, lost) {
    if (!pin || touching || (settling(now) && !lost)) return;
    const anchor = pin.anchors.find((a) => a.el.isConnected && !a.el.classList.contains("leaving") && !a.el.classList.contains("kept"));
    if (!anchor) return;
    // A fold can span many fractional steps. Measure against the answer's
    // original screen position so rounding each scroll write cannot add up.
    const top = anchor.el.getBoundingClientRect().top;
    const moved = stickToBottom && foldAnchor?.el === anchor.el
      ? top + window.scrollY - foldAnchor.top - pin.y
      : top + window.scrollY - anchor.top;
    // The spacer under the transcript keeps the page's height while new content fills it, which
    // would leave no room to scroll for a block growing above the pinned one: it grows by that much.
    const short = pin.y + moved - (document.documentElement.scrollHeight - window.innerHeight);
    if (short > 0.5 && floorHeight() > 0) { floorTotal += short; setFloor(floorTotal - contentHeight()); }
    const want = Math.max(0, Math.min(pin.y + moved, document.documentElement.scrollHeight - window.innerHeight));
    if (Math.abs(want - window.scrollY) >= 0.5) setScroll(want);
  }

  // The spacer under the transcript.
  let floorEl = null;
  // The conversation never gets shorter while a turn runs (the user): room that content gives up (the
  // work area resting, a progress list folding, the composer after a send) stays as the spacer until
  // new content fills it, so nothing above slides down. It is never blank space the reader keeps:
  // it holds only what the viewport can see, a draft box or a width reflow gives its room straight
  // back, and once the turn is idle and still it eases to nothing (app-bugs#97: 385pt of blank
  // stayed between the resting avatar and the composer).
  let floorTotal = 0;      // the page height the spacer keeps
  let floorKeepUntil = 0;  // a composer that gets shorter until here is a send, not an edited draft
  let floorLastN = -1;     // the content's height when it last changed
  let floorSteadyAt = 0;   // when the content's height last stopped changing
  // True from the spacer's first eased frame until anything else moves the page (new content, the
  // reader scrolling): the scroll it causes arrives in its own time, up to 200ms later on a busy
  // Mac, so what marks it is this state and not a window of milliseconds.
  let floorEasing = false;
  // True while the spacer is handing room back on purpose (cut away below the screen, a width
  // reflow, the ease): until the content's height changes again, a page that got shorter got
  // shorter because of this. Both reach the flight recorder, so a bug report reads the spacer's
  // own work as what it is instead of as the page getting shorter under the reader (trace.js).
  let floorGiving = false;
  function tellTrace() {
    if (window.SwarmTrace && window.SwarmTrace.spacer) window.SwarmTrace.spacer(floorGiving, floorEasing, floorHeight);
  }
  function setFloorEasing(on) {
    floorEasing = on;
    if (on) floorGiving = true;
    tellTrace();
  }
  function floorHeight() { return floorEl && floorEl.parentNode === root ? floorEl.offsetHeight : 0; }
  function contentHeight() {
    // The body's 100dvh minimum can still span the pre-keyboard viewport.
    // Following that empty space scrolls a short chat offscreen and the
    // working turn's spacer then preserves the wrong offset.
    const height = appState.screen === "chat" ? root.offsetHeight : document.documentElement.scrollHeight;
    return height - floorHeight();
  }
  function setFloor(h) {
    h = Math.max(0, Math.round(h));
    const was = floorHeight();
    if (h === was) return;
    if (h < was && !floorGiving) { floorGiving = true; tellTrace(); }
    if (!floorEl) {
      floorEl = document.createElement("div");
      floorEl.setAttribute("aria-hidden", "true");
    }
    if (floorEl.parentNode !== root) root.appendChild(floorEl);
    floorEl.style.height = `${h}px`;
  }
  tellTrace(); // the flight recorder reads the spacer's height from the start
  // Before an element shrinks or leaves in-flow layout, hand its room to the spacer first so
  // documentElement.scrollHeight never dips during a synchronous layout (WebKit clamps scrollY).
  let inRenderChat = false;
  function preserveFloor(delta) {
    if (appState.screen !== "chat" || reduceMotion.matches || !(delta > 0.5)) return;
    if (!inRenderChat) floorTotal = Math.max(floorTotal, contentHeight());
    setFloor(floorHeight() + delta);
  }
  function holdFloor(now) {
    const n = contentHeight();
    if (Math.abs(n - floorLastN) > 0.5) {
      floorLastN = n;
      floorSteadyAt = now;
      floorEasing = false;
      floorGiving = false;
      tellTrace();
    }
    // If even the previous height fits, there is no scroll range to preserve.
    // Adding a spacer here would resize the root inside its own ResizeObserver.
    if (appState.screen !== "chat" || reduceMotion.matches || n >= floorTotal ||
        floorTotal <= document.documentElement.clientHeight) {
      floorTotal = n;
      setFloor(0);
      return false;
    }
    const wanted = floorTotal;
    // The spacer stands in for a block or two that just went (a work area, progress list, composer
    // lines), never a whole screenful: a resync that dropped many messages must not leave a blank page.
    floorTotal = Math.min(floorTotal, n + window.innerHeight * 0.6);
    // All the spacer has to do is keep the page's end below the viewport's, so WebKit never pulls
    // the view back: what sits under the viewport is blank space nobody needs. Scrolling up cuts it
    // away in the same frame (the cut is all below the screen, so nothing visible moves) and coming
    // back down lands on the conversation's end instead of scrolling into a blank page.
    // The position to keep is the pinned one, not where the view sits: WebKit has already pulled it
    // back by then, and cutting to there would leave holdPin nothing to put it back with.
    const keepY = pin ? Math.max(pin.y, window.scrollY) : window.scrollY;
    floorTotal = Math.min(floorTotal, Math.max(n, keepY + window.innerHeight));
    // A cap that bit is the page giving room back on purpose, even when the spacer itself grows
    // (an element still folding away takes more room than the cap leaves it).
    if (floorTotal < wanted - 0.5 && !floorGiving) { floorGiving = true; tellTrace(); }
    const lost = floorTotal - n > floorHeight() + 0.5;
    setFloor(floorTotal - n);
    return lost;
  }
  // The turn is over: the spacer gives the room back. Once nothing works, nothing is leaving, the
  // content has held its height for a moment and the reader is not scrolling, it eases to nothing
  // (at most 18px a frame, so the conversation settles down instead of snapping) and the page
  // follows it down. While a turn works, a card collapses or a send lands, it stays put: that is
  // what keeps the text being read from moving.
  function easeFloor(now) {
    const h = floorHeight();
    if (h <= 0 || appState.screen !== "chat" || reduceMotion.matches) return;
    if (appState.working || arriveUntil || now < snapUntil || now < floorKeepUntil) return;
    // A block still folding away is the turn still collapsing, even when it no longer changes the
    // page's height (a row inside the card): it holds the clock back, so the ease starts a clear
    // beat after the collapse has finished instead of blending into its last frames.
    if (document.querySelector(".leaving")) { floorSteadyAt = now; return; }
    if (now - floorSteadyAt < 400 || settling(now)) return;
    const n = contentHeight();
    // Per frame, not per millisecond: what must not jump is the frame the reader sees.
    floorTotal = Math.max(n, floorTotal - Math.max(2, Math.min(18, h * 0.12)));
    if (!floorEasing) setFloorEasing(true);
    setFloor(floorTotal - n);
    const end = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    if (window.scrollY > end + 0.5) setScroll(end);
    pinBlock();
  }
  // Layout changed (a render, an animation frame, a resize): keep the spacer and the pinned block.
  function stabilize() {
    if (appState.screen !== "chat") { pin = null; return; }
    const now = performance.now();
    holdPin(now, holdFloor(now));
    pinBlock();
  }

  // The page transition (DESIGN.md "Page transitions"): natively the previous chat fades out from
  // the tap (a still picture of it, `ChatWebHost.swap`); here the new transcript fades in once it
  // is ready (`#root` in app.css).
  // Opening a chat: its transcript stays hidden until it sits at its end. The native scroll view
  // learns of the new page's height a frame or more late, so the first write to the bottom of a
  // longer chat was cut short at the old chat's end, and the follower then glided the rest of the
  // way: every chat switch looked like a scroll. Hidden, it jumps there instead (at most 300 ms).
  let arriveUntil = 0;
  let arriveOk = 0;
  // What still settles just after (images, fonts, rich content) jumps too instead of gliding.
  let snapUntil = 0;
  // A chat whose cached transcript is being refetched (`refreshing`, after the app was away) waits
  // for the fetched one, up to 500 ms, so the switch shows one transcript instead of the cached one
  // replaced a moment later.
  function reportArrival(sessionId) {
    if (appState.screen !== "chat" || appState.sessionId !== sessionId) return;
    postToSwift({ action: "arrived", sessionId, loading: appState.loading && !appState.itemsMap.size });
  }
  function arrive() {
    if (reduceMotion.matches) {
      const id = appState.sessionId;
      requestAnimationFrame(() => reportArrival(id));
      return;
    }
    snapUntil = performance.now() + 800;
    // A chat opened before its transcript is loaded waits for it too, up to 1 s (--t-wait): only
    // then does its spinner show, and the messages fade in when they come (`fromPlaceholder`).
    arriveUntil = performance.now() + (appState.refreshing ? 500 : appState.loading ? 1000 : 300);
    arriveOk = 0;
    root.classList.add("arriving");
    followBottom(300);
  }
  function arrived() {
    if (!arriveUntil) return;
    arriveUntil = 0;
    root.classList.remove("arriving");
    // A web view that was not on screen is hidden natively until this message, and fades in with it.
    reportArrival(appState.sessionId);
  }
  // The transcript's place shows a spinner: the messages that replace it fade in like a new chat.
  let fromPlaceholder = false;

  // One frame loop does all of it, running while anything moves.
  let loopRaf = 0;
  let loopLast = 0;
  let loopUntil = 0;
  let loopContent = 0; // the content's height at the last frame
  function followBottom(holdMs) {
    if (reduceMotion.matches) {
      if (stickToBottom) scrollToBottom(false);
      return;
    }
    loopUntil = Math.max(loopUntil, performance.now() + (holdMs || 0));
    if (!loopRaf) {
      loopLast = performance.now();
      loopContent = contentHeight();
      loopRaf = requestAnimationFrame(scrollFrame);
    }
  }
  // Text that grew inside an animation frame is followed in that same frame: the follower's own
  // frame may already have run, and the end of the conversation showed pushed down for a frame.
  // `before`: the content's height before it grew.
  function followNow(before) {
    if (reduceMotion.matches) { scrollToBottom(false); return; }
    if (loopRaf) cancelAnimationFrame(loopRaf);
    else { loopLast = performance.now(); loopContent = before; }
    scrollFrame(performance.now());
  }
  function scrollFrame(now) {
    loopRaf = 0;
    if (appState.screen !== "chat") { bottomJump = null; pin = null; arrived(); return; }
    if (arriveUntil) {
      const target = Math.max(0, contentHeight() - window.innerHeight);
      if (!stickToBottom || now > arriveUntil) arrived();
      else if (appState.refreshing || (appState.loading && !appState.itemsMap.size)) { arriveOk = 0; if (Math.abs(window.scrollY - target) >= 1) setScroll(target); }
      else if (Math.abs(window.scrollY - target) < 1) { if (++arriveOk >= 2) arrived(); }
      else { arriveOk = 0; setScroll(target); }
    }
    // Keep the 80 ms glide on the clock even on busy frames. As in streamStep,
    // discard excess time after a long suspension.
    const dt = Math.min(250, Math.max(0, now - loopLast));
    loopLast = now;
    holdPin(now, holdFloor(now));
    easeFloor(now);
    let gliding = false;
    if (!stickToBottom || settling(now)) bottomJump = null;
    else {
      releasedAt = 0;
      // The content's end, not the spacer's: the follower never moves back.
      const target = Math.max(0, contentHeight() - window.innerHeight);
      const y = window.scrollY;
      const d = target - y;
      // What the content grew since the last frame is taken at once: a block growing in above the
      // resting avatar would otherwise push it down the screen while the glide catches up.
      const grew = loopContent ? Math.max(0, contentHeight() - loopContent) : 0;
      // An earlier render callback can leave the frame timestamp hundreds of
      // milliseconds behind. Only the explicit tap follows the wall clock.
      // Streaming content beyond the tapped end keeps the normal 250 ms cap.
      let jumpStep = 0;
      if (bottomJump) {
        const { start, gap, end } = bottomJump;
        if (Math.min(target, end) - y < 2) bottomJump = null;
        else jumpStep = end - gap * Math.exp(-(performance.now() - start) / glideMs) - y;
      }
      if (d >= 0.5) {
        // At least a whole pixel a frame: WebKit rounds scroll positions, and a smaller step never lands.
        setScroll(d < 2 || now < snapUntil ? target : y + Math.min(d, Math.max(1, grew, jumpStep, d * (1 - Math.exp(-dt / glideMs)))));
        gliding = true;
      }
    }
    pinBlock();
    loopContent = contentHeight();
    // A spacer still standing after the turn keeps the loop running until it has eased away.
    if (gliding || arriveUntil || now < loopUntil || (stickToBottom && settling(now)) ||
        (floorHeight() > 0 && !appState.working)) {
      loopRaf = requestAnimationFrame(scrollFrame);
    }
  }

  window.addEventListener("touchstart", () => { touching = true; touchMoved = false; }, { passive: true });
  window.addEventListener("touchmove", () => { touchMoved = true; }, { passive: true });
  const untouch = () => {
    touching = false;
    lastNativeScroll = performance.now();
    releasedAt = !touchMoved && lastNativeScroll < viewportBusyUntil ? 0 : lastNativeScroll;
    if (appState.screen === "chat") followBottom();
  };
  window.addEventListener("touchend", untouch, { passive: true });
  window.addEventListener("touchcancel", untouch, { passive: true });

  // Only the reader scrolls the transcript: a finger (and the momentum after it), a wheel or
  // trackpad, a scrolling key. Their moves let go of the bottom when they go up, and the pinned
  // block's scroll position follows them. Any other scroll is WebKit's and is undone by the pin:
  // pulling the page back to its end after it got shorter, or the native scroll view, which learns
  // of a new page height a frame late, sending back a stale position (measured: opening a chat
  // scrolled to the end, then came back as 0, which let go of the bottom).
  //
  // On the Mac a wheel or trackpad moves the native scroll view first; the page hears of it frames
  // later, and the bottom follower, writing every frame while new text streams in, used to put the
  // old position back before the page saw the move: scrolling up while an answer streamed barely
  // moved and shook (measured, build 50 on Mac Catalyst). So a wheel or key that goes up lets go of
  // the bottom at once, and nothing writes the scroll position until the reader's scrolling (with
  // its momentum, which comes without wheel events) has been quiet for 160 ms.
  let lastWheel = -1e9;
  let wheelPending = false;
  let lastScrollKey = -1e9;
  function readerGoesUp() {
    if (appState.screen !== "chat" || (distanceFromBottom() <= 0 && window.scrollY <= 0)) return;
    stickToBottom = false;
  }
  window.addEventListener("wheel", (e) => {
    lastWheel = lastReaderScroll = performance.now();
    if (e.deltaY < 0) readerGoesUp();
    // On a slow display the first scroll can arrive after the momentum
    // timeout. Give it a full frame before letting the old pin take over.
    // A wheel at the edge may never produce a scroll.
    const start = lastWheel;
    wheelPending = true;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (lastWheel === start) wheelPending = false;
    }));
  }, { passive: true });
  window.addEventListener("keydown", (e) => {
    const typing = e.target && e.target.closest && e.target.closest("input, textarea, [contenteditable]");
    if (!/^(PageUp|PageDown|Home|End|ArrowUp|ArrowDown| )$/.test(e.key) || typing) return;
    lastScrollKey = lastReaderScroll = performance.now();
    if (/^(PageUp|Home|ArrowUp)$/.test(e.key) || (e.key === " " && e.shiftKey)) readerGoesUp();
  }, true);
  window.addEventListener("scroll", () => {
    const y = window.scrollY;
    const now = performance.now();
    const own = isAutoScrolling && Math.abs(y - ownScrollY) < 1;
    const reader = !own && (touching || releasedAt > 0 || wheelPending || now - lastWheel < 300 || now - lastScrollKey < 600 ||
      now - lastReaderScroll < 160);
    if (reader) {
      wheelPending = false;
      if (touching || releasedAt > 0) lastNativeScroll = now;
      else lastReaderScroll = now;
      // Going up lets go of the bottom at once, even a few pixels from it (a rubber band easing back
      // from past the end does not count); coming back down within 60px of the end takes it again.
      const end = document.documentElement.scrollHeight - window.innerHeight;
      if (y < lastScrollY - 0.5 && y < end - 1) stickToBottom = false;
      else if (distanceFromBottom() <= 60) stickToBottom = true;
      if (pin) pin.y = y;
      else pinBlock();
      // Going up gives back the spacer that is now below the screen, in this same event: coming
      // back down lands on the conversation's end, never in blank space (app-bugs#97).
      if (floorEasing) setFloorEasing(false);
      if (floorHeight() > 0) holdFloor(now);
      // Near the top, the page before loads by itself (fillOlder); the reader scrolling starts a new run.
      if (appState.screen === "chat" && appState.hasOlder && !stickToBottom) {
        olderFill.pages = 0;
        fillOlder();
      }
    } else if (!own && appState.screen === "chat") {
      followBottom(120);
    }
    lastScrollY = y;
    scheduleNavSync();
  }, { passive: true });

  window.addEventListener("resize", () => {
    if (appState.screen === "chat") {
      followBottom(120);
      syncBackBottom();
    }
  });

  // Content that grows or shrinks after a render (images loading, a fold settling, the composer's
  // padding): handled before paint, then the frame loop takes over.
  const contentObserver = new ResizeObserver(() => {
    if (appState.screen !== "chat") return;
    stabilize();
    const now = performance.now();
    if (stickToBottom && !settling(now) && now < snapUntil) {
      const target = Math.max(0, contentHeight() - window.innerHeight);
      if (target - window.scrollY >= 0.5) { setScroll(target); pinBlock(); }
    }
    followBottom(120);
  });
  // Border box: the bottom padding follows the composer's height, and a padding change alone must count too.
  contentObserver.observe(root, { box: "border-box" });

  // ---- The composer ----------------------------------------------------------
  // The composer is native (Composer.swift), laid over the foot of the page and held above the
  // keyboard by UIKit. The page hears how much of its foot it covers, with the keyboard under it
  // (`dock`), and keeps the transcript, the queued messages and the progress card clear of it.
  // --dock-height (the transcript's padding) changes at once: the app moves a pinned chat's end in
  // the keyboard's own animation. --dock-float (what hangs above the composer) and --kb-offset
  // (New Chat on iPhone) glide in that animation's time instead (app.css, `@property`).
  const dockState = { covers: 0, keyboard: 0, panel: null, mask: 0 };
  let dockReported = -1;
  function trayHeight() {
    return pendingTray && !pendingTray.hidden ? Math.ceil(pendingTray.getBoundingClientRect().height) + 8 : 0;
  }
  function syncDock(duration) {
    const rootStyle = document.documentElement.style;
    const covers = dockState.covers;
    const h = covers > 0 ? Math.round(covers + trayHeight()) : 0;
    rootStyle.setProperty("--dock-dur", `${Math.max(0, Math.round((duration || 0) * 1000))}ms`);
    rootStyle.setProperty("--native-dock", `${covers}px`);
    rootStyle.setProperty("--dock-float", `${h}px`);
    rootStyle.setProperty("--kb-offset", `${dockState.keyboard}px`);
    if (dockState.panel) {
      const [x, w, ph] = dockState.panel;
      rootStyle.setProperty("--panel-x", `${x}px`);
      rootStyle.setProperty("--panel-w", `${w}px`);
      // The transcript fades out under the panel from its midline down (`.composer-mask`).
      const mask = covers > 0 ? Math.max(0, covers - ph / 2) : 0;
      rootStyle.setProperty("--composer-mask-height", `${mask}px`);
      rootStyle.setProperty("--composer-mask-fade", `${Math.min(mask, ph / 2)}px`);
      if (composerMask) composerMask.hidden = mask <= 0;
    }
    if (h === dockReported) return;
    // A composer that gets shorter by itself (a line deleted, a recording cancelled, the keyboard
    // going down) hands the page its room back: keeping it as the spacer left blank space under the
    // turn (app-bugs#97). A send is the exception, where the sent message lands in the next moment.
    if (appState.screen === "chat" && dockReported >= 0 && h < dockReported - 0.5 && performance.now() > floorKeepUntil) {
      floorTotal = Math.max(contentHeight() - (dockReported - h), floorTotal - (dockReported - h));
    }
    dockReported = h;
    rootStyle.setProperty("--dock-height", `${h}px`);
    if (appState.screen !== "chat") return;
    stabilize();
    followBottom(120);
  }
  function receiveDock(msg) {
    dockState.covers = Math.max(0, Number(msg.height) || 0);
    dockState.keyboard = Math.max(0, Number(msg.keyboard) || 0);
    if (Array.isArray(msg.panel) && msg.panel.length >= 3) dockState.panel = msg.panel.map((v) => Number(v) || 0);
    const kbOpen = dockState.keyboard > 0;
    if (kbOpen !== lastKbOpen) {
      lastKbOpen = kbOpen;
      document.documentElement.classList.toggle("keyboard-open", kbOpen);
    }
    const duration = Number(msg.duration) || 0;
    // The app moves a pinned chat with the keyboard; the page's own follower waits until the app says
    // the move is over (`settled`). Not the duration on the page's clock: a slow frame came after it
    // had run out and before the app's offset landed, and the follower moved the chat (release#836).
    // The limit only covers a `settled` that never comes.
    if (msg.settled) {
      viewportBusyUntil = 0;
    } else if (duration > 0) {
      if (!touchMoved) releasedAt = 0;
      viewportBusyUntil = performance.now() + duration * 1000 + 1000;
    }
    syncDock(duration);
    if (msg.settled && appState.screen === "chat") followBottom(120);
    if (kbOpen) liveArea.dismissCard();
  }
  if (pendingTray) new ResizeObserver(() => syncDock()).observe(pendingTray);

  // A picture that had to load fades in when it comes (DESIGN.md "Page transitions"). One that has
  // shown before (a re-render, the cache) and small marks do not: only what arrives late and large.
  const shownPictures = new Set();
  document.addEventListener("load", (e) => {
    const img = e.target;
    if (!(img instanceof HTMLImageElement)) return;
    const src = img.currentSrc || img.src;
    if (!src || src.startsWith("data:") || shownPictures.has(src)) return;
    shownPictures.add(src);
    if (img.width < 48 || img.height < 48 || root.classList.contains("arriving")) return;
    img.classList.add("arrive");
  }, true);

  // What the composer shows of the chat: Continue after a failed turn, Stopping, the progress
  // button, and the user's earlier messages for ↑ (`composerState`).
  const composerState = { canContinue: false, stopping: false, progress: null, history: [], homeActive: false };
  let composerStateKey = "";
  let composerStateQueued = false;
  function userHistory() {
    const out = [];
    for (let i = appState.itemsOrder.length - 1; i >= 0 && out.length < 50; i -= 1) {
      const it = appState.itemsOrder[i];
      if (it.kind !== "user" || !it.text) continue;
      const t = String(it.text).trim();
      if (!t || (out.length && out[out.length - 1] === t)) continue;
      out.push(t);
    }
    return out;
  }
  function pushComposerState() {
    if (composerStateQueued) return;
    composerStateQueued = true;
    queueMicrotask(() => {
      composerStateQueued = false;
      composerState.history = appState.screen === "chat" ? userHistory() : [];
      composerState.homeActive = appState.screen === "home" && (appState.home.active || []).length > 0;
      const key = JSON.stringify(composerState);
      if (key === composerStateKey) return;
      composerStateKey = key;
      postToSwift(Object.assign({ action: "composerState" }, composerState));
    });
  }
  const composer = {
    setCanContinue(on) { composerState.canContinue = Boolean(on); pushComposerState(); },
    setStopping(on) { composerState.stopping = Boolean(on); pushComposerState(); },
    setProgress(steps, expanded, hasProgress = false) {
      const count = steps?.length ? steps.filter((r) => r.step.status === "completed").length + "/" + steps.length : hasProgress ? "进度" : "";
      composerState.progress = steps ? { count, expanded: Boolean(expanded), wide: steps.length >= 10 } : null;
      pushComposerState();
    },
    // Adds a "> " quote to the draft. `unique`: not again if the draft holds it; `focus: false`
    // (a swipe on touch) leaves the keyboard down.
    insertQuote(text, opts = {}) {
      if (appState.screen !== "chat" || appState.readOnly) return;
      postToSwift({ action: "composerQuote", text: String(text || ""), focus: opts.focus !== false, unique: Boolean(opts.unique) });
    },
    syncHeight: () => syncDock(),
  };
  function continueTurn() {
    if (appState.screen !== "chat" || appState.readOnly || appState.working) return;
    floorKeepUntil = performance.now() + 900;
    composer.setCanContinue(false);
    postToSwift({ action: "send", sessionId: appState.sessionId, text: "继续", mode: "steer", attachments: [] });
  }

  // Files dropped anywhere on the page go to the composer (the native panel takes its own drops).
  if (dropRing) {
    let dragDepth = 0;
    const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
    const canDrop = () => appState.screen !== "none" && !appState.readOnly;
    window.addEventListener("dragenter", (e) => {
      if (!hasFiles(e) || !canDrop()) return;
      dragDepth += 1;
      dropRing.hidden = false;
    });
    window.addEventListener("dragover", (e) => {
      if (hasFiles(e) && canDrop()) e.preventDefault();
    });
    const resetDrag = () => { dragDepth = 0; dropRing.hidden = true; };
    window.addEventListener("dragleave", (e) => {
      // Leaving the window (no element to enter) ends the drag, however the enters and leaves counted.
      if (e.relatedTarget == null) { resetDrag(); return; }
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) dropRing.hidden = true;
    });
    window.addEventListener("dragend", resetDrag);
    window.addEventListener("blur", resetDrag);
    window.addEventListener("drop", (e) => {
      resetDrag();
      if (!hasFiles(e) || !canDrop()) return;
      e.preventDefault();
      const files = Array.from(e.dataTransfer.files || []).slice(0, 10);
      Promise.all(files.map((f) => new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = () => resolve({ name: f.name, mime: f.type || "application/octet-stream", data: String(reader.result).replace(/^data:[^,]*,/, "") });
        reader.onerror = () => resolve(null);
        reader.readAsDataURL(f);
      }))).then((list) => {
        const out = list.filter(Boolean);
        if (out.length) postToSwift({ action: "composerFiles", files: out });
      });
    });
  }

  // ---- Back-to-Bottom Bloub Avatar ------------------------------------------

  let backBottomVisible = false;
  let backBottomUnread = false;
  let backBottomKey = "";
  let lastTailKey = "";
  let navSyncRaf = 0;

  function hasBloubStatusBadge() {
    if (appState.question) return true;
    const st = appState.look && appState.look.state ? String(appState.look.state) : "";
    return st === "asking";
  }

  function latestTurnFailed(blocks) {
    if (appState.screen !== "chat" || appState.working || appState.readOnly) return false;
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      const b = blocks[i];
      if (!b || b.type === "meta") continue;
      if (b.type === "failure") return true;
      if (b.type === "live") {
        if (b.stop === "failed") return true;
        if (Array.isArray(b.errors) && b.errors.length > 0) return true;
        if (Array.isArray(b.phases) && b.phases.some((p) => p && p.error)) return true;
        continue;
      }
      return false;
    }
    return false;
  }

  function transcriptTailKey(blocks) {
    for (let i = blocks.length - 1; i >= 0; i -= 1) {
      const b = blocks[i];
      if (!b || b.type === "meta" || b.type === "user") continue;
      if (b.type === "agent") return `a:${b.id}:${(b.item && b.item.text ? b.item.text.length : 0)}`;
      if (b.type === "failure") return `f:${b.id}:${(b.items || []).length}`;
      if (b.type === "board") return `b:${b.id}:${(b.posts || []).length}`;
      if (b.type === "asked") return `q:${b.id}`;
      if (b.type === "artifact") return `art:${b.id}`;
    }
    return appState.question ? `question:${appState.question.id}` : "";
  }

  function renderBackBottomContent(force) {
    if (!backBottomBtn) return;
    const size = appState.platform === "mac" ? 24 : 28;
    const look = appState.look;
    const lookKey = look && look.shape ? `${look.conversation || ""}/${look.shape}/${look.face}/${look.color}` : "";
    const statusBadge = hasBloubStatusBadge();
    const key = `${size}|${lookKey}|${backBottomUnread ? 1 : 0}|${statusBadge ? 1 : 0}`;
    if (!force && key === backBottomKey) return;
    backBottomKey = key;
    const avatarHtml = look && look.shape && window.Bloub
      ? window.Bloub.svg(look, size, { tier: "page" })
      : sym("arrow_downward", 18);
    const dotHtml = backBottomUnread
      ? `<span class="back-bottom-unread${statusBadge ? " has-status" : ""}" aria-hidden="true"></span>`
      : "";
    backBottomBtn.innerHTML = `${avatarHtml}${dotHtml}`;
    const dotEl = backBottomBtn.querySelector(".back-bottom-unread");
    const badgeEl = backBottomBtn.querySelector(".bloub-badge");
    if (dotEl && badgeEl) {
      dotEl.classList.toggle("has-status", statusBadge || badgeEl.childElementCount > 0);
    }
    if (window.Bloub && window.Bloub.wake) window.Bloub.wake();
  }

  function hideChatNav() {
    backBottomVisible = false;
    backBottomUnread = false;
    backBottomKey = "";
    lastTailKey = "";
    if (backBottomBtn) {
      backBottomBtn.classList.remove("visible");
      backBottomBtn.hidden = true;
    }
    composer.setCanContinue(false);
  }

  function syncBackBottom() {
    if (!backBottomBtn) return;
    if (appState.screen !== "chat" || !transcriptEl) {
      backBottomBtn.classList.remove("visible");
      backBottomBtn.hidden = true;
      backBottomVisible = false;
      backBottomUnread = false;
      return;
    }
    const dist = distanceFromBottom();
    if (stickToBottom || dist <= 60) {
      if (backBottomUnread) {
        backBottomUnread = false;
        const dot = backBottomBtn.querySelector(".back-bottom-unread");
        if (dot) dot.remove();
        backBottomKey = "";
      }
    }
    const tall = contentHeight() > window.innerHeight + 120;
    const shouldShow = !stickToBottom && dist > 140 && tall;
    backBottomBtn.hidden = false;
    if (shouldShow) renderBackBottomContent(false);
    if (shouldShow !== backBottomVisible) {
      backBottomVisible = shouldShow;
      backBottomBtn.classList.toggle("visible", shouldShow);
      backBottomBtn.tabIndex = shouldShow ? 0 : -1;
    } else if (shouldShow) {
      renderBackBottomContent(false);
    }
  }

  function scheduleNavSync() {
    if (navSyncRaf) return;
    navSyncRaf = requestAnimationFrame(() => {
      navSyncRaf = 0;
      if (appState.screen !== "chat") return;
      syncBackBottom();
    });
  }

  if (backBottomBtn) {
    backBottomBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      backBottomUnread = false;
      const dot = backBottomBtn.querySelector(".back-bottom-unread");
      if (dot) dot.remove();
      backBottomKey = "";
      scrollToBottom(!reduceMotion.matches);
      syncBackBottom();
    });
  }

  // ---- Block Renderers ------------------------------------------------------

  function renderStateGlyph(st, color) {
    if (st === "working") {
      return `<span class="state-glyph"><span class="spinner sm" aria-label="Working"></span></span>`;
    }
    if (st === "asking") {
      return `<span class="state-glyph"><span class="state-dot" style="background:var(--warn)"></span></span>`;
    }
    if (st === "waiting") {
      return `<span class="state-glyph"><span class="state-ring" style="--glyph-color:${esc(color)}"></span></span>`;
    }
    return `<span class="state-glyph"><span class="state-ring" style="--glyph-color:var(--ink3)"></span></span>`;
  }

  function resolveMediaUrl(url) {
    if (!url) return "";
    if (/^(swarm:|https?:|blob:|data:|demo\/)/i.test(url)) return url;
    if (url.startsWith("/v1/")) return `swarm://api${url}`;
    return url;
  }
  // update_steps' checklist, in the live area's rows. In progress shimmers while the turn runs; a
  // tap opens the turn's Reasoning sheet, like the live area.
  const CHECK_GLYPHS = { pending: "pending", in_progress: "working", done: "completed", skipped: "cancelled", failed: "failed" };
  function renderChecklistHtml(block) {
    const rows = block.steps.map((st) => {
      const status = CHECK_GLYPHS[st.status] ? st.status : "pending";
      const moving = status === "in_progress" && block.live;
      return `<div class="check-row ${status}"><span class="live-icon">${statusGlyph(CHECK_GLYPHS[status], null)}</span>` +
        `<span class="check-title${moving ? " shimmer" : ""}">${esc(st.title)}</span></div>`;
    }).join("");
    return `<button class="checklist${block.joined ? " joined" : ""}" type="button" data-open-reasoning="${esc(block.turn || "")}">${rows}</button>`;
  }

  // A member's mark wherever its name appears: its bloub in its color, as the app sent it.
  // Its identity goes with it: the badge and motion are that agent's own, never another's that
  // hashed to the same look (app-bugs#100).
  function memberMarkHtml(member, size) {
    const look = { conversation: member.conversation, id: member.id, name: member.name,
      shape: member.shape, face: member.face, color: member.color, hollow: !!member.hollow };
    return `<span class="member-ref-icon">${window.Bloub.svg(look, size || 18)}</span>`;
  }

  // The one resolver from an @id, a board id, a conversation id or a display name to the agent:
  // a member of this swarm first, else any board agent the app knows (`agentLooks`, from
  // `/v1/agent-labels`, with the mark `AppModel.look(of:)` decided). Every chip on every page asks here.
  // `byLabel`: allow display-name fallback (for board sender names, not `@id` mentions where a
  // coincidental label like "Codex" on `@Codex 异源审计` would hijack an unrelated agent).
  function agentRef(token, byLabel = true) {
    const id = String(token || "").trim().replace(/^@/, "");
    if (!id) return null;
    const member = appState.members.find((m) => m.name === id || (m.conversation || m.id) === id) ||
      (byLabel ? appState.members.find((m) => m.label && m.label === id) : null);
    if (member && member.name) {
      return { id: member.name, conv: member.conversation || member.id || "", label: member.label || member.name, look: member, known: true };
    }
    const looks = appState.agentLooks || {};
    const agent = looks[id] || (byLabel ? Object.values(looks).find((a) => a.label === id) : null);
    if (agent) return { id: agent.name || id, conv: agent.conversation || "", label: agent.label || agent.name || id, look: agent, known: true };
    agentLabelsMissed();
    return { id, conv: "", label: id, look: {}, known: false };
  }

  // An agent named in running text: its mark and name as one token that never breaks between them.
  function agentChipHtml(ref, labelHtml, markHtml, extraClass) {
    const name = labelHtml != null ? labelHtml : esc(ref.label);
    const open = ref.conv ? ` role="link" data-open-member="${esc(ref.conv)}"` : "";
    return `<span class="member-ref${ref.known ? "" : " unknown"}${extraClass ? ` ${extraClass}` : ""}"${open} title="@${esc(ref.id)}">` +
      `${markHtml || memberMarkHtml(ref.look)}<span class="member-ref-name">${name}</span></span>`;
  }

  // An @id, bare or alone in backticks (agents write `@id`); the backticks go with it. An agent's id is what
  // swarmd makes of its name: letters, digits and hyphens, so it may start with a digit or be one character
  // (@c). The characters that make an @id something else (a word, a path, an address) are spelled out rather
  // than \w, to stay the same expression as `markdown.js` and `AppModel.agentIDPattern`, where \w would also
  // count the Chinese character before a mention (回帖@parser) as a word.
  const AGENT_ID_RE = /(^|[^A-Za-z0-9_@./&#-])(`?)@([A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)\2/g;
  // Plain text (a tool row, a post title or preview) escaped, with every @id of an agent the app
  // knows as its chip. Unknown @words stay plain text rather than fabricating ghost chips.
  function agentTextHtml(text, { interactive = true } = {}) {
    let out = "";
    let last = 0;
    const src = String(text || "");
    AGENT_ID_RE.lastIndex = 0;
    for (let m; (m = AGENT_ID_RE.exec(src));) {
      const ref = agentRef(m[3], false);
      if (!ref?.known) continue;
      const at = m.index + m[1].length;
      out += esc(src.slice(last, at)) + agentChipHtml(interactive ? ref : { ...ref, conv: "" });
      last = m.index + m[0].length;
    }
    return out + esc(src.slice(last));
  }

  // @id (bare, or alone in inline code): a member of this swarm, else any board agent the app knows,
  // with its mark. Other inline code stays literal, a member's name in it too.
  window.SwarmMarkdown.mention = (id) => {
    const ref = agentRef(id, false);
    return ref && ref.known ? agentChipHtml(ref) : null;
  };
  // [name](conversation://<id>) (how agy names a worker) shows as that agent with its mark; a
  // conversation the app does not know still opens, under the link's own text.
  window.SwarmMarkdown.conversationLink = (conv, labelHtml) => {
    const ref = agentRef(conv);
    if (ref.known) return agentChipHtml(Object.assign({}, ref, { conv: ref.conv || conv }));
    return agentChipHtml(Object.assign({}, ref, { conv, known: true }), labelHtml);
  };
  // Message text renders again when the members change, so names turn into links as members arrive.
  function membersKey() {
    return (appState.agentLooksKey || "") + "|" + appState.members.map((m) => `${m.name}:${m.label || ""}:${m.conversation || m.id || ""}:${m.color || ""}:${m.shape || ""}:${m.face || ""}`).join(",");
  }
  function relevantMembersKey(text, requireBacktick) {
    if (!text || (!appState.members.length && !appState.agentLooksKey)) return "";
    if (requireBacktick && !text.includes("`") && !text.includes("@") && !text.includes("conversation://")) return "";
    let out = "";
    for (const m of appState.members) {
      const conv = m.conversation || m.id || "";
      if ((m.name && text.includes(m.name)) || (conv && text.includes(conv))) {
        out += `${m.name}:${m.label || ""}:${m.conversation || m.id || ""}:${m.color || ""}:${m.shape || ""}:${m.face || ""},`;
      }
    }
    return out + (appState.agentLooksKey || "");
  }

  // A member's name in a board card's headline or beside a post: its mark, and a
  // link into that member's conversation when it is still in the swarm.
  // `subagent`: a subagent's report, whose sender is gone once its call returned: this agent's hollow clone.
  function memberChipHtml(name, extraClass, subagent) {
    const ref = agentRef(boardWho(name)) || { id: "", conv: "", label: "", look: {}, known: false };
    const isMember = ref.known && appState.members.some((m) => m.name === ref.id);
    const clone = !isMember && subagent ? cloneHtml(18) : "";
    const mark = clone ? `<span class="member-ref-icon">${clone}</span>` : "";
    return agentChipHtml(ref, null, mark, `board-who${extraClass ? ` ${extraClass}` : ""}`);
  }

  // Board messages are frequent and mostly read in passing, so each one is a quiet row: a
  // direction glyph (↙ received, ↗ sent, + spawned), who it is from or for, and its first
  // paragraph. Writers put the point first and the detail after it, so the rest of the message
  // only shows once the block is opened (a tap anywhere on it). No fill, border or headline.
  const BOARD_DIR_GLYPH = { in: "south_west", out: "north_east", spawn: "person_add" };

  function leadingMentions(text) {
    const m = String(text || "").match(/^\s*(?:@[\w.#-]+[ \t,，]*)+/);
    return m ? mentionsIn(m[0]) : [];
  }

  function boardWhoHtml(post) {
    if (post.dir !== "out") {
      const who = boardWho(post.agent || "");
      if (!who) return "";
      const done = post.done ? `<span class="msg-done" aria-label="Done">${sym("check", 14)}</span>` : "";
      return memberChipHtml(who, "lead", post.subagent) + done;
    }
    const to = (leadingMentions(post.text).length ? leadingMentions(post.text) : (post.to || [])).map(boardWho);
    if (!to.length) return `<span class="board-who lead plain">Board</span>`;
    return to.map((w) => (w === "all" || w.startsWith("#")
      ? `<span class="board-who lead plain">${esc(w === "all" ? "All" : w)}</span>`
      : memberChipHtml(w, "lead"))).join("");
  }

  // A message as plain text, for its row. Writers put the
  // point first; the rest opens in the native board pane.
  function plainMarkdown(text) {
    return String(text || "")
      .replace(/```[\s\S]*?(```|$)/g, " ")
      .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .replace(/^\s{0,3}(#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)/gm, "")
      .replace(/(\*\*|__|`|~~)/g, "")
      .replace(/(^|\s)[*_]([^*_\n]+)[*_](?=\s|$)/g, "$1$2");
  }

  // A message row shows the message's first line; when more follows, the line's closing
  // punctuation gives way to an ellipsis.
  function firstLine(body) {
    const text = plainMarkdown(body).trim();
    if (!text) return { line: "", more: false };
    const cut = text.indexOf("\n");
    const line = (cut < 0 ? text : text.slice(0, cut)).replace(/\s+/g, " ").trim();
    const more = cut >= 0 && text.slice(cut).trim().length > 0;
    return { line: more ? line.replace(/[\s.,;:!?。，、；：！？…]+$/u, "") : line, more };
  }

  function renderBoardRowHtml(post, key) {
    // A post's title is its row; older posts show their first line.
    const { line, more } = post.title ? { line: post.title, more: false } : firstLine(boardBody(post));
    boardMessages.set(key, post);
    return `<div class="bpanel-row msg-row dir-${esc(post.dir)}" role="button" data-open-board-msg="${esc(key)}">` +
      `<span class="msg-dir">${sym(BOARD_DIR_GLYPH[post.dir] || "forum", 15)}</span>` +
      `<div class="bpanel-text">${boardWhoHtml(post)}` +
      `${line ? `<span class="bpanel-line">${agentTextHtml(line)}${more ? "…" : ""}</span>` : ""}</div></div>`;
  }

  const BOARD_PANEL_ROWS = 5;

  // Board messages on screen, by row key, for the native pane a tap on one opens.
  const boardMessages = new Map();

  function boardMessagePayload(p) {
    const out = p.dir === "out";
    const who = out ? (leadingMentions(p.text).length ? leadingMentions(p.text) : (p.to || [])).map(boardWho)
      : [boardWho(p.agent || "")];
    return {
      dir: p.dir || "in",
      who: who.filter(Boolean).map((w) => (w === "all" ? "All" : w)),
      seq: typeof p.seq === "number" ? p.seq : -1,
      done: Boolean(p.done),
      ts: typeof p.ts === "number" ? p.ts : 0,
      title: p.title || "",
      text: boardBody(p),
    };
  }

  // Board messages in a row of steps share one bordered panel, a hairline between messages.
  // The panel shows each message's first line; a tap on one opens it in the native pane.
  function renderBoardHtml(block, ctx) {
    const posts = block.posts || [];
    const rows = block.rows || posts.map((p) => ({ post: p }));
    // Keep the newest rows: the last one is what the agent is doing now.
    const shown = rows.length > BOARD_PANEL_ROWS ? rows.slice(rows.length - BOARD_PANEL_ROWS) : rows;
    const hidden = rows.length - shown.length;
    return `<div class="bpanel">` +
      `${hidden > 0 ? `<div class="bpanel-row bpanel-more">${hidden} earlier</div>` : ""}` +
      shown.map((r, i) => renderBoardRowHtml(r.post, `${block.id}:${hidden + i}`)).join("") +
      `</div>`;
  }

  function splitLeadingQuote(raw) {
    const text = String(raw || "").replace(/\r\n?/g, "\n");
    const lines = text.split("\n");
    if (!lines.length || !/^>\s?/.test(lines[0])) return { quote: "", body: text };
    let i = 0;
    const qLines = [];
    while (i < lines.length && /^>\s?/.test(lines[i])) {
      qLines.push(lines[i].replace(/^>\s?/, ""));
      i += 1;
    }
    while (i < lines.length && lines[i].trim() === "") i += 1;
    const quote = qLines.join("\n").trim();
    if (!quote) return { quote: "", body: text };
    return { quote, body: lines.slice(i).join("\n") };
  }

  function isPendingUserItem(item) {
    return Boolean(
      item &&
      item.kind === "user" &&
      (item.local === "sending" || item.local === "failed" || item.queued === true || item.live === true)
    );
  }

  function pendingKind(item) {
    if (item.local === "failed") return "failed";
    if (item.queued) return "queued";
    return "sending";
  }

  function userAttachmentCount(item) {
    const media = Array.isArray(item.media) ? item.media : [];
    const mediaNames = new Set(media.map((m) => m.name));
    const extraFiles = (Array.isArray(item.attachments) ? item.attachments : []).filter((n) => !mediaNames.has(n));
    return media.length + extraFiles.length;
  }

  function pendingContentKey(item) {
    return `${squash(item.text)}|${userAttachmentCount(item)}`;
  }

  // A sent message goes into the transcript at once, as the newest bubble, and stays there while the
  // agent is still busy and has not taken it in yet (agy only writes it at its next step, which in a
  // long session can be a minute away). Only queued and failed sends float in the tray above the
  // composer. An in-flight local "sending" copy is dropped once the server's live/queued or saved
  // copy for that send arrives (SSE often delivers the runner's copy before the HTTP send response
  // clears the local placeholder), so the message never shows twice.
  function partitionItems(itemsOrder) {
    const rawPending = [];
    const committedUsers = [];
    const serverPending = [];

    for (const item of itemsOrder) {
      if (isPendingUserItem(item)) {
        rawPending.push(item);
        if (!item.local) serverPending.push(item);
      } else if (item.kind === "user") {
        committedUsers.push(item);
      }
    }

    const usedCandidates = new Set();
    const suppressedLocal = new Set();
    for (const item of rawPending) {
      if (item.local !== "sending") continue;
      const key = pendingContentKey(item);
      const locBatch = itemSeenBatch.get(item.id) || 0;
      let match = serverPending.find((cand) =>
        !usedCandidates.has(cand.id) &&
        pendingContentKey(cand) === key &&
        (itemSeenBatch.get(cand.id) || 0) >= locBatch
      );
      if (!match) {
        match = committedUsers.find((cand) =>
          !usedCandidates.has(cand.id) &&
          pendingContentKey(cand) === key &&
          (itemSeenBatch.get(cand.id) || 0) > locBatch
        );
      }
      if (match) {
        usedCandidates.add(match.id);
        suppressedLocal.add(item.id);
      }
    }

    const inTray = (item) => pendingKind(item) !== "sending";
    const pendingItems = [];
    const activeTrayIds = new Set();
    for (const item of rawPending) {
      if (suppressedLocal.has(item.id) || !inTray(item)) continue;
      pendingItems.push(item);
      activeTrayIds.add(item.id);
    }

    // A queued or failed send in the tray still closes the turn before it when later transcript
    // items follow it.
    let lastTranscriptIdx = -1;
    for (let i = itemsOrder.length - 1; i >= 0; i -= 1) {
      const item = itemsOrder[i];
      if (!isPendingUserItem(item) || (!suppressedLocal.has(item.id) && !inTray(item))) {
        lastTranscriptIdx = i;
        break;
      }
    }
    const transcriptItems = [];
    for (let i = 0; i < itemsOrder.length; i += 1) {
      const item = itemsOrder[i];
      if (!isPendingUserItem(item)) {
        transcriptItems.push(item);
      } else if (suppressedLocal.has(item.id)) {
        continue;
      } else if (!inTray(item)) {
        transcriptItems.push(item);
      } else if (activeTrayIds.has(item.id) && i < lastTranscriptIdx) {
        transcriptItems.push({ id: `tb:${item.id}`, ord: item.ord, kind: "turn-break" });
      }
    }

    return { transcriptItems, pendingItems };
  }

  // A sent message as text with its Markdown styled but every marker kept (SwarmMarkdown.renderSource):
  // a leading /command stands out, and "@<id>" naming an agent reads as "@<its name>", as the composer
  // showed it when it was written.
  const MENTION_ATOM = Object.assign(/@([A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)/y, {
    html(m) {
      const member = appState.members.find((x) => x.name === m[1]);
      const label = (member && member.label) || appState.agentLabels[m[1]];
      return label && label !== m[1]
        ? `<span class="mention-chip" title="${esc(m[1])}">@${esc(label)}</span>`
        : esc(m[0]);
    },
  });
  // A brief (an agent's words in a blue bubble): every agent it names, as @id or as
  // [name](conversation://<id>), is the agent span (DESIGN.md "Agent span"), as in a reply.
  const BRIEF_AGENT_ATOM = Object.assign(/@([A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)|\[([^\]\n]+)\]\(conversation:\/\/([A-Za-z0-9_-]+)\/?\)/y, {
    html(m) {
      if (m[3]) return window.SwarmMarkdown.conversationLink(m[3], esc(m[2]));
      return window.SwarmMarkdown.mention(m[1]) || MENTION_ATOM.html(m);
    },
  });
  // What the app answers at `path` (ChatWebHost serves it); outside the app (web-shots) SwarmDemoComplete stands in.
  function appJSON(path) {
    if (window.location && window.location.protocol === "swarm:") {
      return fetch(sameOriginFetchUrl(path)).then((r) => (r.ok ? r.json() : null));
    }
    return Promise.resolve(window.SwarmDemoComplete ? window.SwarmDemoComplete(path) : null);
  }
  // Every board agent's name and mark (`Mentions.labels`). Asked again when text names an agent the
  // page does not know yet (one spawned since), at most every 20 s, and retried while the host is
  // not ready. Pages that drew chips render again when it arrives (`agentlooks`).
  var agentLabelsAt = 0;
  function loadAgentLabels(tries) {
    agentLabelsAt = Date.now();
    appJSON("/v1/agent-labels").then((res) => {
      if (!res) throw new Error("no labels");
      if (res.labels) appState.agentLabels = res.labels;
      if (res.looks) {
        // Keyed by the whole list (a color can change at the same length).
        const json = JSON.stringify(res.looks);
        let h = 5381;
        for (let i = 0; i < json.length; i += 1) h = ((h * 33) ^ json.charCodeAt(i)) >>> 0;
        const key = Object.keys(res.looks).length + ":" + h.toString(36);
        if (key !== appState.agentLooksKey) {
          appState.agentLooks = res.looks;
          appState.agentLooksKey = key;
          window.SwarmMarkdown.contextKey = membersKey();
          if (appState.screen === "chat") scheduleChatRender({});
          window.dispatchEvent(new Event("agentlooks"));
        }
      }
      // Some workers' marks wait on their lead's swarm loading in the app: ask again.
      if (res.pending && (tries || 0) < 6) setTimeout(() => loadAgentLabels((tries || 0) + 1), 2000);
    }).catch(() => {
      if ((tries || 0) < 5) setTimeout(() => loadAgentLabels((tries || 0) + 1), 1500);
    });
  }
  function agentLabelsMissed() {
    if (Date.now() - agentLabelsAt <= 20000) return;
    agentLabelsAt = Date.now();
    setTimeout(() => loadAgentLabels(4), 0);
  }
  loadAgentLabels();
  const QUOTE_CHEVRON_SVG = `<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 4.25L6 7.75l3.5-3.5"/></svg>`;

  function renderUserSegment(src, atom, allowSlash) {
    const html = window.SwarmMarkdown.renderSource(src, atom);
    return allowSlash ? html.replace(/^\/([A-Za-z0-9][\w:.-]*)/, (all) => `<span class="slash-chip">${all}</span>`) : html;
  }

  function userTextHtml(text, brief, id) {
    const raw = String(text || "").replace(/\r\n?/g, "\n");
    const atom = brief ? BRIEF_AGENT_ATOM : MENTION_ATOM;
    if (!id || !/^\s*>/m.test(raw)) {
      return renderUserSegment(raw, atom, true);
    }
    const lines = raw.split("\n");
    const segs = [];
    let fence = "";
    let buf = [];
    let kind = "";
    const flush = () => {
      if (!buf.length) return;
      segs.push({ kind, lines: buf });
      buf = [];
    };
    for (const line of lines) {
      const fm = FENCE_RE.exec(line);
      if (fm) {
        if (!fence) fence = fm[1][0].repeat(fm[1].length);
        else if (line.trimStart().startsWith(fence) && !line.trimStart().slice(fence.length).trim()) fence = "";
        if (kind !== "text") { flush(); kind = "text"; }
        buf.push(line);
        continue;
      }
      const nextKind = !fence && /^\s*(?:>\s?)+/.test(line) ? "quote" : "text";
      if (nextKind !== kind) { flush(); kind = nextKind; }
      buf.push(line);
    }
    flush();
    if (!segs.some((s) => s.kind === "quote")) return renderUserSegment(raw, atom, true);

    let quoteIdx = 0;
    const out = [];
    for (let i = 0; i < segs.length; i += 1) {
      const seg = segs[i];
      const sep = i > 0 ? ((segs[i - 1].kind === "quote" || seg.kind === "quote") ? `<span class="user-quote-nl">\n</span>` : "\n") : "";
      if (seg.kind === "quote") {
        const foldKey = `${id}:${quoteIdx++}`;
        const isOpen = openQuoteFolds.has(foldKey);
        const qHtml = window.SwarmMarkdown.renderSource(seg.lines.join("\n"), atom);
        out.push(sep +
          `<span class="user-quote-fold${isOpen ? " open" : ""}" data-quote-fold="${esc(foldKey)}">` +
            `<span class="user-quote-body">${qHtml}</span>` +
            `<span class="user-quote-toggle" role="button" tabindex="0" aria-label="Toggle quote" aria-expanded="${isOpen ? "true" : "false"}">${QUOTE_CHEVRON_SVG}</span>` +
          `</span>`);
      } else {
        let leadBlank = 0;
        if (i > 0 && segs[i - 1].kind === "quote") {
          while (leadBlank < seg.lines.length && seg.lines[leadBlank].trim() === "") leadBlank += 1;
        }
        if (leadBlank > 0 && leadBlank < seg.lines.length) {
          out.push(sep + `<span class="user-quote-gap">${"\n".repeat(leadBlank)}</span>` +
            renderUserSegment(seg.lines.slice(leadBlank).join("\n"), atom, false));
        } else {
          out.push(sep + renderUserSegment(seg.lines.join("\n"), atom, i === 0));
        }
      }
    }
    return out.join("");
  }

  // A lone picture's box, from the size the runner or the composer gave it: fitted into 280 × 260
  // (never enlarged), at least 80 × 60, so the conversation keeps its length while the picture loads.
  const MEDIA_MAX_W = 280, MEDIA_MAX_H = 260, MEDIA_MIN_W = 80, MEDIA_MIN_H = 60;
  function singleMediaBox(m) {
    const w = Number(m.w), h = Number(m.h);
    if (!(w > 0 && h > 0)) return null;
    const scale = Math.min(1, MEDIA_MAX_W / w, MEDIA_MAX_H / h);
    return {
      w: Math.round(Math.min(MEDIA_MAX_W, Math.max(MEDIA_MIN_W, w * scale))),
      h: Math.round(Math.min(MEDIA_MAX_H, Math.max(MEDIA_MIN_H, h * scale))),
    };
  }

  // iOS 26 Messages-style bottom-right bubble tail (0 px right overhang, tangent to --sq-20 squircle).
  const USER_TAIL_SVG = `<svg viewBox="0 0 24 16" fill="currentColor" aria-hidden="true"><path d="M2 6 L16 4.1 C13.8 6.0 13.4 8.9 14.2 11.6 C14.8 13.3 15.7 14.2 15.5 14.7 C15.3 15.2 14.6 15.2 13.7 14.7 C10.2 13.1 6.5 10.3 2.6 8.5 Z"/></svg>`;

  function renderUserHtml(item, since, id) {
    const parts = [];
    const media = Array.isArray(item.media) ? item.media : [];
    const images = media.filter((m) => (m.mime || "").toLowerCase().startsWith("image/") || m.isImage);
    const nonImgMedia = media.filter((m) => !images.includes(m));
    const mediaNames = new Set(media.map((m) => m.name));
    const extraFiles = (Array.isArray(item.attachments) ? item.attachments : []).filter((n) => !mediaNames.has(n));

    if (images.length) {
      const cls = images.length === 1 ? "count-1" : (images.length === 2 ? "count-2" : "count-many");
      const fullUrls = images.map((m) => resolveMediaUrl(m.url || m.thumbUrl));
      parts.push(`<div class="user-media-grid ${cls}" data-media-urls="${esc(JSON.stringify(fullUrls))}">` +
        images.map((m, idx) => {
          const thumb = resolveMediaUrl(m.thumbUrl || m.url);
          const box = images.length === 1 ? singleMediaBox(m) : null;
          const style = box ? ` style="width:${box.w}px;height:${box.h}px"` : "";
          return `<button class="user-media-tile${box ? " sized" : ""}" type="button" data-media-idx="${idx}" aria-label="${esc(m.name || "Image")}"${style}>` +
            `<img src="${esc(thumb)}" alt="${esc(m.name || "Image")}" loading="lazy"></button>`;
        }).join("") + `</div>`);
    }

    const fileChips = [...nonImgMedia.map((m) => m.name), ...extraFiles];
    if (fileChips.length) {
      parts.push(`<div class="user-files">${fileChips.map((name) =>
        `<span class="user-file-chip">${sym("attach_file", 15)}<span>${esc(name)}</span></span>`
      ).join("")}</div>`);
    }

    const citedText = typeof item.cite === "string" ? item.cite.trim() : "";
    const relayNote = citedText ? String(item.text || "").trim() : "";
    if (citedText || item.text) {
      // Markdown as typed: a reply's "> " lines stay text in the bubble, styled, not a quote box.
      // Show More / Show Less lives inside `.user-card` (app-bugs#230) so consecutive user bubbles
      // keep their tight 4 px burst spacing and clamped bubbles keep their bottom tail.
      const moreBtn = id
        ? `<button class="user-more" type="button" data-user-more="${esc(id)}">` +
          `<span class="more">Show More</span><span class="less">Show Less</span></button>`
        : "";
      const inner = citedText
        ? `<div class="user-cited">${userTextHtml(citedText, false, id ? `${id}:cite` : "")}</div>` +
          (relayNote ? `<div class="user-relay-note">${userTextHtml(relayNote, true, id ? `${id}:note` : "")}</div>` : "")
        : userTextHtml(item.text, item.brief, id);
      const body = `<div class="user-bubble"><div class="user-card">` +
        `<div class="user-text${citedText ? " has-cite" : ""}">${inner}</div>${moreBtn}</div>` +
        `<span class="user-tail" aria-hidden="true">${USER_TAIL_SVG}</span></div>`;
      parts.push(body);
    }

    const day = daySepLabel(item.ts, since);
    const clock = formatClock(item.ts);
    let hasHeader = false;
    if ((item.brief || citedText) && item.sender) {
      const ref = agentRef(boardWho(item.sender));
      const who = ref ? agentChipHtml(ref) : "";
      const when = clock ? `<span class="turn-source-time">${esc(clock)}</span>` : "";
      if (who || when) {
        parts.unshift(`<div class="user-from">${who}${when}</div>`);
        hasHeader = true;
      }
    } else if (needsTimeGap(item.ts, since, day)) {
      parts.unshift(`<div class="user-time">${esc(clock)}</div>`);
      hasHeader = true;
    }
    const open = id && openFolds.has(id) ? " open" : "";
    const withTime = day || hasHeader ? " with-time" : "";
    return (day ? `<div class="time-sep">${esc(day)}</div>` : "") + `<div class="block-user${open}${withTime}">${parts.join("")}</div>`;
  }

  // A message of yours taller than ~32% of the screen shows its top, with Show More under it
  // (app-bugs#217, reduced 36% from the old 50% cap). Long "> " quote runs fold independently to
  // 3 lines first so your reply underneath stays visible instead of being clipped away.
  const USER_CLAMP_RATIO = 0.32;
  const USER_CLAMP_SLACK = 44;
  const USER_CLAMP_HYSTERESIS = 16;
  const USER_QUOTE_LINES = 3;
  const USER_QUOTE_SLACK_LINES = 0.75;
  const USER_QUOTE_HYSTERESIS = 4;
  let userClampHeight = 0;
  const userClampSeen = new WeakSet();
  const userClampObserver = typeof ResizeObserver === "function"
    ? new ResizeObserver((entries) => syncUserClamps(entries.map((e) => e.target)))
    : null;

  function setUserClampHeight(viewHeight) {
    const h = Math.round(viewHeight * USER_CLAMP_RATIO);
    if (!h || h === userClampHeight) return;
    userClampHeight = h;
    document.documentElement.style.setProperty("--user-clamp-h", `${h}px`);
    syncUserClamps(Array.from(document.querySelectorAll(".block-user .user-text")));
  }

  // Pass 1 folds long quote runs inside each bubble; Pass 2 clamps whole bubbles that still exceed
  // the 32% cap (exempting bubbles that only crossed the cap because the user opened a quote).
  // Measurement normalizes out `.clamp`'s reduced `padding-bottom` (8.5px/7px -> 2px) and applies
  // hysteresis (`USER_CLAMP_HYSTERESIS`) so boundary-height bubbles never oscillate in ResizeObserver
  // (app-bugs#363).
  function syncUserClamps(textEls) {
    const connected = textEls.filter((el) => el && el.isConnected);
    if (!connected.length) return;
    const quoteJobs = [];
    for (const el of connected) {
      const folds = el.querySelectorAll(".user-quote-fold");
      if (!folds.length) continue;
      const lineH = parseFloat(getComputedStyle(el).lineHeight) || 23;
      const limit = Math.round(lineH * (USER_QUOTE_LINES + USER_QUOTE_SLACK_LINES));
      folds.forEach((fold) => {
        const body = fold.querySelector(".user-quote-body");
        if (!body) { quoteJobs.push([fold, false]); return; }
        const wasClamped = fold.classList.contains("clamp");
        const cutoff = wasClamped ? (limit - USER_QUOTE_HYSTERESIS) : limit;
        quoteJobs.push([fold, body.scrollHeight > cutoff]);
      });
    }
    for (const [fold, isLong] of quoteJobs) {
      if (fold.classList.contains("clamp") !== isLong) fold.classList.toggle("clamp", isLong);
    }
    if (!userClampHeight) return;
    const threshold = userClampHeight + USER_CLAMP_SLACK;
    const decisions = connected.map((el) => {
      const block = el.closest(".block-user");
      if (!block) return [null, false];
      const wasClamped = block.classList.contains("clamp");
      if (!wasClamped && el.querySelector(".user-quote-fold.open")) return [null, false];
      const cs = getComputedStyle(el);
      const padTop = parseFloat(cs.paddingTop) || 0;
      const padBottom = parseFloat(cs.paddingBottom) || 0;
      const measuredH = el.scrollHeight - padBottom + padTop;
      const shouldClamp = wasClamped
        ? measuredH > threshold - USER_CLAMP_HYSTERESIS
        : measuredH > threshold;
      return [block, shouldClamp];
    });
    for (const [block, shouldClamp] of decisions) {
      if (block && block.classList.contains("clamp") !== shouldClamp) {
        block.classList.toggle("clamp", shouldClamp);
      }
    }
  }

  function watchUserClamp(blockEl, pending) {
    const textEl = blockEl.querySelector(".block-user .user-text");
    if (!textEl || userClampSeen.has(textEl)) return;
    userClampSeen.add(textEl);
    pending.push(textEl);
    if (userClampObserver) userClampObserver.observe(textEl);
  }

  function renderPendingCardInnerHtml(item) {
    const kind = pendingKind(item);
    const content = [];
    const media = Array.isArray(item.media) ? item.media : [];
    const images = media.filter((m) => (m.mime || "").toLowerCase().startsWith("image/") || m.isImage);
    const nonImgMedia = media.filter((m) => !images.includes(m));
    const mediaNames = new Set(media.map((m) => m.name));
    const extraFiles = (Array.isArray(item.attachments) ? item.attachments : []).filter((n) => !mediaNames.has(n));

    if (item.text) {
      const parsed = splitLeadingQuote(item.text);
      if (parsed.quote) {
        content.push(`<div class="pending-quote"><span class="pending-quote-bar"></span>` +
          `<span class="pending-quote-icon">${sym("reply", 12)}</span>` +
          `<span class="pending-quote-text">${esc(parsed.quote)}</span></div>`);
      }
      if (images.length) {
        const shown = images.slice(0, 4);
        const extra = images.length - shown.length;
        const fullUrls = images.map((m) => resolveMediaUrl(m.url || m.thumbUrl));
        content.push(`<div class="pending-media" data-media-urls="${esc(JSON.stringify(fullUrls))}">` +
          shown.map((m, idx) => {
            const thumb = resolveMediaUrl(m.thumbUrl || m.url);
            return `<button class="pending-media-tile" type="button" data-media-idx="${idx}" aria-label="${esc(m.name || "Image")}">` +
              `<img src="${esc(thumb)}" alt="${esc(m.name || "Image")}" loading="lazy"></button>`;
          }).join("") +
          (extra > 0 ? `<span class="pending-media-more">+${extra}</span>` : "") +
          `</div>`);
      }
      const fileChips = [...nonImgMedia.map((m) => m.name), ...extraFiles];
      if (fileChips.length) {
        content.push(`<div class="pending-files">${fileChips.map((name) =>
          `<span class="pending-file-chip">${sym("attach_file", 13)}<span>${esc(name)}</span></span>`
        ).join("")}</div>`);
      }
      if (parsed.body) {
        content.push(`<div class="pending-text">${userTextHtml(parsed.body)}</div>`);
      }
    } else {
      if (images.length) {
        const shown = images.slice(0, 4);
        const extra = images.length - shown.length;
        const fullUrls = images.map((m) => resolveMediaUrl(m.url || m.thumbUrl));
        content.push(`<div class="pending-media" data-media-urls="${esc(JSON.stringify(fullUrls))}">` +
          shown.map((m, idx) => {
            const thumb = resolveMediaUrl(m.thumbUrl || m.url);
            return `<button class="pending-media-tile" type="button" data-media-idx="${idx}" aria-label="${esc(m.name || "Image")}">` +
              `<img src="${esc(thumb)}" alt="${esc(m.name || "Image")}" loading="lazy"></button>`;
          }).join("") +
          (extra > 0 ? `<span class="pending-media-more">+${extra}</span>` : "") +
          `</div>`);
      }
      const fileChips = [...nonImgMedia.map((m) => m.name), ...extraFiles];
      if (fileChips.length) {
        content.push(`<div class="pending-files">${fileChips.map((name) =>
          `<span class="pending-file-chip">${sym("attach_file", 13)}<span>${esc(name)}</span></span>`
        ).join("")}</div>`);
      }
    }

    const lead = kind === "queued" ? `<span class="pending-badge">Queued</span>` : "";

    const failedBar = kind === "failed"
      ? `<div class="pending-failed-bar">` +
        `<span class="pending-failed-label">${sym("error", 14)}<span>Not sent</span></span>` +
        `<div class="pending-failed-actions">` +
        `<button class="pending-retry" type="button" data-retry="${esc(item.id)}">Retry</button>` +
        `<button class="pending-discard" type="button" data-discard="${esc(item.id)}" aria-label="Delete">${sym("close", 15)}</button>` +
        `</div></div>`
      : "";

    return `<div class="pending-surface">` +
      `<div class="pending-main">${lead}<div class="pending-content">${content.join("")}</div></div>` +
      `${failedBar}</div>`;
  }

  function pendingSignature(item) {
    const kind = pendingKind(item);
    const idPart = kind === "failed" ? item.id : "";
    return `${kind}|${idPart}|${item.text || ""}|${JSON.stringify(item.media || [])}|${JSON.stringify(item.attachments || [])}`;
  }

  function syncPendingScrollable() {
    if (!pendingListEl || !pendingTray || pendingTray.hidden) return;
    const prevScrollTop = pendingListEl.scrollTop;
    pendingListEl.classList.remove("scrollable");
    if (pendingListEl.scrollHeight > pendingListEl.clientHeight + 1) {
      pendingListEl.classList.add("scrollable");
      if (prevScrollTop > 0) pendingListEl.scrollTop = prevScrollTop;
    }
  }

  function clearPendingTray() {
    const wasVisible = Boolean(pendingTray && !pendingTray.hidden);
    const hadItems = pendingNodes.size > 0 || lastPendingCount > 0;
    if (!wasVisible && !hadItems) return false;
    pendingNodes.clear();
    lastPendingCount = 0;
    if (pendingListEl) {
      pendingListEl.classList.remove("scrollable");
      pendingListEl.innerHTML = "";
    }
    if (pendingTray) {
      pendingTray.hidden = true;
    }
    return true;
  }

  function renderPendingTray(items, animate) {
    if (!pendingTray) return false;
    if (appState.screen !== "chat" || !items.length) {
      return clearPendingTray();
    }

    if (!pendingListEl || !pendingTray.contains(pendingListEl)) {
      pendingTray.innerHTML = `<div class="pending-list"></div>`;
      pendingListEl = pendingTray.firstElementChild;
    }

    const nextIds = new Set(items.map((it) => it.id));
    const orphans = new Map();
    for (const [id, entry] of pendingNodes.entries()) {
      if (nextIds.has(id)) continue;
      if (entry.key && !orphans.has(entry.key)) orphans.set(entry.key, id);
    }

    const keepIds = new Set();
    let changed = pendingTray.hidden;
    let addedAny = false;
    let cursor = pendingListEl.firstElementChild;

    for (const item of items) {
      const kind = pendingKind(item);
      const sig = pendingSignature(item);
      const key = pendingContentKey(item);
      keepIds.add(item.id);

      let entry = pendingNodes.get(item.id);
      if (!entry && key && orphans.has(key)) {
        const oldId = orphans.get(key);
        orphans.delete(key);
        entry = pendingNodes.get(oldId);
        if (entry) {
          pendingNodes.delete(oldId);
          pendingNodes.set(item.id, entry);
          entry.el.dataset.pendingId = item.id;
        }
      }

      if (!entry) {
        const el = document.createElement("div");
        const enterPending = animate && !reduceMotion.matches && !document.hidden;
        el.className = `pending-card glass is-${kind}${enterPending ? " pending-in" : ""}`;
        el.dataset.pendingId = item.id;
        el.dataset.pendingState = kind;
        el.innerHTML = renderPendingCardInnerHtml(item);
        if (enterPending) setTimeout(() => el.classList.remove("pending-in"), 260);
        entry = { el, sig, key };
        pendingNodes.set(item.id, entry);
        addedAny = true;
        changed = true;
      } else {
        entry.el.classList.remove("pending-in");
        if (entry.sig !== sig) {
          entry.el.className = `pending-card glass is-${kind}`;
          entry.el.dataset.pendingState = kind;
          entry.el.innerHTML = renderPendingCardInnerHtml(item);
          entry.sig = sig;
          entry.key = key;
          changed = true;
        }
      }

      if (entry.el !== cursor) {
        pendingListEl.insertBefore(entry.el, cursor);
        changed = true;
      } else if (cursor) {
        cursor = cursor.nextElementSibling;
      }
    }

    for (const [id, entry] of pendingNodes.entries()) {
      if (keepIds.has(id)) continue;
      pendingNodes.delete(id);
      entry.el.remove();
      changed = true;
    }

    pendingTray.hidden = false;
    lastPendingCount = items.length;
    syncPendingScrollable();
    if (addedAny && pendingListEl.scrollHeight > pendingListEl.clientHeight) {
      pendingListEl.scrollTop = pendingListEl.scrollHeight;
    }
    return changed;
  }

  // Every message one agent sends another is the same kind of row, shown only when Display >
  // Show Agent Messages is on, whoever sent it. Only what the user typed is a blue bubble.
  function hiddenAgentInbox() {
    return !appState.display.showAgentMessages;
  }

  function inboxPost(block) {
    const it = block.item;
    return { id: it.id, dir: "in", agent: String(it.sender || "").replace(/^@/, ""), text: formatInbox(it.text || ""), ts: it.ts,
      subagent: Boolean(it.subagent) };
  }

  // A turn the user did not start opens with one quiet line saying what started it (the user picked A,
  // 2026-12-02): a short link mark, then the agents whose posts woke it (a tap opens the post), an
  // alarm for a wake-up it set itself or a timer of its own, a terminal for a background job of its
  // own, a worker whose turn failed in the warning color; the time at its end.
  // A quarter circle: from above the first letter of the turn's text up to the middle of the line.
  // Agentix's own mark (the app icon's pointer), for swarmd's notices.
  const AGENTIX_MARK = `<svg class="turn-source-mark" viewBox="0 0 24 24" aria-hidden="true"><path d="M4.6 10.4L18.2 5.5c.8-.3 1.5.5 1.2 1.3L13.9 19.6c-.3.8-1.4.9-1.8.1L9.4 15c-.1-.2-.3-.4-.5-.5L4.4 12.2c-.8-.4-.7-1.5.2-1.8z"/></svg>`;
  const SOURCE_LINK = `<svg class="turn-source-link" viewBox="0 0 10 10" aria-hidden="true"><path d="M0.75 10A9.25 9.25 0 0 1 10 0.75"/></svg>`;

  function sourceClock(ts) {
    return formatClock(ts);
  }

  function agentPrefixParts(ts, since, afterSource) {
    const day = daySepLabel(ts, since);
    const showClock = needsTimeGap(ts, since, day) && (Boolean(day) || !afterSource);
    return { day, clock: showClock ? formatClock(ts) : "" };
  }

  function agentPrefixHtml(ts, since, afterSource) {
    const { day, clock } = agentPrefixParts(ts, since, afterSource);
    return (day ? `<div class="time-sep">${esc(day)}</div>` : "") +
      (clock ? `<div class="turn-source turn-time">${SOURCE_LINK}<span class="turn-source-time">${esc(clock)}</span></div>` : "");
  }

  function renderSourceHtml(block, since, inline = false) {
    const seen = new Set();
    const parts = block.items.map((it) => {
      // swarmd's own posts (sender agentix), whatever they say: the Agentix mark and System.
      const glyph = it.kind === "wake" ? (it.source === "task" ? "terminal" : "alarm") : it.source === "wake" ? "alarm"
        : it.sender === "agentix" ? "system" : "";
      const who = boardWho(it.sender);
      const id = glyph ? `g:${glyph}` : `a:${who}`;
      if (seen.has(id)) return "";
      seen.add(id);
      if (glyph === "system") return `<span class="turn-source-glyph">${AGENTIX_MARK}</span><span class="turn-source-system">System</span>`;
      if (glyph) return `<span class="turn-source-glyph">${sym(glyph, 15)}</span>`;
      // The chip opens that agent's conversation, as a chip in the text does. A sender the app cannot
      // name shows nothing: the line keeps only its time.
      const ref = agentRef(who);
      if (!ref || (!ref.known && !it.subagent)) return "";
      const member = ref.known && appState.members.some((m) => m.name === ref.id);
      const clone = it.subagent && !member ? cloneHtml(18) : "";
      const chip = agentChipHtml(ref, null, clone ? `<span class="member-ref-icon">${clone}</span>` : "");
      return `<span class="turn-source-who">${chip}</span>`;
    }).join("");
    const day = !inline && daySepLabel(block.item.ts, since);
    return (day ? `<div class="time-sep">${esc(day)}</div>` : "") +
      `<div class="turn-source">${inline ? "" : SOURCE_LINK}${parts}<span class="turn-source-time">${esc(sourceClock(block.item.ts))}</span></div>`;
  }

  function renderInboxHtml(block, since) {
    const post = inboxPost(block);
    const day = daySepLabel(block.item.ts, since);
    return (day ? `<div class="time-sep">${esc(day)}</div>` : "") +
      `<div class="bpanel inbox-card">` +
      renderBoardRowHtml(post, `${block.id}:0`).replace('class="bpanel-text"', 'class="bpanel-text inbox-body"') +
      `</div>`;
  }

  function renderBlockHtml(block, ctx) {
    switch (block.type) {
      case "user":
        return renderUserHtml(block.item, ctx.since, block.id);
      case "inbox":
        return renderInboxHtml(block, ctx.since);
      case "source":
        return renderSourceHtml(block, ctx.since);
      case "agent": {
        return agentPrefixHtml(block.item.ts, ctx.since, ctx.afterSource) +
          `<div class="agent-body md">${window.SwarmMarkdown.render(block.item.text || "")}</div>`;
      }
      case "meta":
        // A finished turn's time, steps and Markdown, read by the message menu (turnOfMessage). It
        // shows nothing and takes no room: consecutive turns read like one reply's paragraphs.
        return "";
      case "live":
        return "";
      case "board":
        return renderBoardHtml(block, ctx);
      case "note":
        return `<div class="block-note">${esc(formatNote(block.item.text))}</div>`;
      case "failure": {
        const count = (block.items && block.items.length) || 1;
        const badge = count > 1 ? ` <span class="block-failure-count">×${count}</span>` : "";
        const conn = Boolean(block.item.conn);
        return `<div class="block-failure${conn ? " conn" : ""}">${sym(conn ? "cloud_off" : "error", 16)}` +
          `<span class="block-failure-text">${esc(conn ? CONN_TEXT : block.item.text || "")}${badge}</span></div>`;
      }
      case "asked":
        return renderAskedHtml(block.item);
      case "artifact":
        return renderArtifactCardHtml(block);
      case "checklist":
        return renderChecklistHtml(block);
      default:
        return "";
    }
  }

  // An answered ask_question: each question with what was picked or typed. agy's output is one
  // line per question, "A<n>: <picked options and typed text, comma separated>".
  function renderAskedHtml(item) {
    let questions = [];
    try { questions = (JSON.parse(item.tool.args || "{}").questions || []); } catch (e) { questions = []; }
    const answers = {};
    for (const line of String(item.tool.output || "").split("\n")) {
      const m = /^A(\d+):\s?(.*)$/.exec(line);
      if (m) answers[Number(m[1])] = m[2];
    }
    const rows = questions.length ? questions.map((q, i) => ({ title: q.question || "", answer: answers[i + 1] }))
      : [{ title: "", answer: item.tool.output || "" }];
    return answeredCardHtml(rows.map((r) => ({ title: r.title, answer: String(r.answer || "").replace(/\(recommended\)\s*/gi, "").trim() })));
  }

  function answeredCardHtml(rows) {
    return `<div class="question-card answered">` + rows.map((r) =>
      `<div class="question-item">` +
      (r.title ? `<div class="question-title">${esc(r.title)}</div>` : "") +
      `<div class="question-answer${r.answer ? "" : " empty"}">${esc(r.answer || "No answer")}</div>` +
      `</div>`).join("") + `</div>`;
  }

  const RECOMMENDED_RE = /^\s*\(recommended\)\s*/i;

  function renderQuestionHtml(q) {
    const qs = q.questions || [];
    if (!qs.length) {
      // A permission-style question: one tap answers it.
      return `<div class="question-card live">` +
        `<div class="question-title">${esc(q.title || "")}</div>` +
        `<div class="question-options inline">${(q.options || []).map((o, idx) =>
          `<button class="question-btn${idx === 0 ? " primary" : ""}" type="button" data-answer-q="${esc(q.id)}" data-answer-v="${esc(o.id || o.value || o.name || "")}">${esc(o.name || o.label || "OK")}</button>`
        ).join("")}</div></div>`;
    }
    const items = qs.map((it) => {
      const opts = (it.options || []).map((o) => {
        const name = String(o.name || o.id || "").replace(RECOMMENDED_RE, "");
        return `<button class="question-opt" type="button" aria-pressed="false" data-q-key="${esc(it.key)}" data-q-opt="${esc(o.id)}"${it.multi ? " data-q-multi=\"1\"" : ""}>` +
          `<span class="question-mark">${sym(it.multi ? "check_box_outline_blank" : "radio_button_unchecked", 20)}</span>` +
          `<span class="question-opt-name">${esc(name)}` +
          (o.recommended ? `<span class="question-rec">Recommended</span>` : "") +
          `</span></button>`;
      }).join("");
      const free = it.other || (!(it.options || []).length ? it.key : null);
      return `<div class="question-item">` +
        `<div class="question-title">${esc(it.title || "")}</div>` +
        (opts ? `<div class="question-options">${opts}</div>` : "") +
        (free ? `<textarea class="question-other" rows="1" data-q-text="${esc(free)}" placeholder="${opts ? "Other" : "Answer"}"></textarea>` : "") +
        `</div>`;
    }).join("");
    return `<div class="question-card live" data-q-card="${esc(q.id)}">` + items +
      `<div class="question-actions">` +
      `<button class="question-btn" type="button" data-q-skip="${esc(q.id)}">Skip</button>` +
      `<button class="question-btn primary" type="button" data-q-submit="${esc(q.id)}" disabled>Submit</button>` +
      `</div></div>`;
  }

  function questionAnswers(card) {
    const answers = {};
    let any = false;
    card.querySelectorAll(".question-opt[aria-pressed='true']").forEach((b) => {
      const key = b.dataset.qKey;
      any = true;
      if (b.dataset.qMulti) (answers[key] = answers[key] || []).push(b.dataset.qOpt);
      else answers[key] = b.dataset.qOpt;
    });
    card.querySelectorAll("[data-q-text]").forEach((t) => {
      const v = t.value.trim();
      if (v) { answers[t.dataset.qText] = v; any = true; }
    });
    return any ? answers : null;
  }

  function syncQuestionCard(card) {
    const submit = card.querySelector("[data-q-submit]");
    if (submit && !card.classList.contains("sending")) submit.disabled = !questionAnswers(card);
  }

  // The answer just sent, as the read-only card it will become. It takes the live card's place as soon
  // as the runner has the answer and stays until the answered ask_question step arrives, which then grows
  // from its height: the page does not collapse and slide when the live card goes.
  let answered = null;

  function answeredSnapshot(card, payload) {
    const rows = [...card.querySelectorAll(".question-item")].map((it) => {
      const title = (it.querySelector(".question-title") || {}).textContent || "";
      if (payload.decline) return { title, answer: "" };
      const picked = [...it.querySelectorAll(".question-opt[aria-pressed='true'] .question-opt-name")].map((n) => {
        const c = n.cloneNode(true);
        c.querySelectorAll(".question-rec").forEach((r) => r.remove());
        return c.textContent.trim();
      });
      const typed = [...it.querySelectorAll("[data-q-text]")].map((t) => t.value.trim()).filter(Boolean);
      return { title, answer: picked.concat(typed).join(", ") };
    });
    return answeredCardHtml(rows.length ? rows : [{ title: "", answer: "" }]);
  }

  function takeAnswered() {
    const qSlot = transcriptEl && transcriptEl.querySelector("[data-slot='question']");
    if (!answered || !qSlot || answered.done) return 0;
    answered.done = true;
    if (qSlot.hidden || qSlot.dataset.qid !== answered.id) return 0;
    const h = qSlot.offsetHeight;
    qSlot.hidden = true;
    qSlot.innerHTML = "";
    return h;
  }

  function sendQuestion(card, qid, payload) {
    // The step this answers is an ask_question still running now.
    const steps = new Set(appState.itemsOrder.filter((it) => it.tool && it.tool.name === "ask_question" && it.tool.status !== "done").map((it) => it.id));
    const mine = { id: qid, steps, html: answeredSnapshot(card, payload) };
    answered = mine;
    setTimeout(() => {
      if (answered !== mine) return;
      answered = null;
      if (appState.screen === "chat") scheduleChatRender({});
    }, 30000);
    card.classList.add("sending");
    card.querySelectorAll("button, textarea").forEach((el) => { el.disabled = true; });
    postToSwift({ action: "answer", questionId: qid, payload: JSON.stringify(payload) });
    // Still on screen after a while: the answer did not get through, so it can be sent again.
    setTimeout(() => {
      if (!card.isConnected || !card.classList.contains("sending")) return;
      card.classList.remove("sending");
      card.querySelectorAll("button, textarea").forEach((el) => { el.disabled = false; });
      syncQuestionCard(card);
    }, 8000);
  }

  function blockSignature(block, ctx) {
    if (block.type === "user") {
      const it = block.item;
      const day = daySepLabel(it.ts, ctx.since);
      const isRelayed = Boolean(it.brief || (typeof it.cite === "string" && it.cite.trim()));
      const clock = isRelayed || needsTimeGap(it.ts, ctx.since, day) ? formatClock(it.ts) : "";
      return `u:${isRelayed ? `${it.sender}|${membersKey()}` : ""}|${day}|${clock}|${openFolds.has(block.id) ? 1 : 0}|${it.cite || ""}|${it.text || ""}|${it.local || ""}|${it.queued ? 1 : 0}|${it.live ? 1 : 0}|${JSON.stringify(it.media || [])}|${JSON.stringify(it.attachments || [])}`;
    }
    if (block.type === "agent") {
      const { day, clock } = agentPrefixParts(block.item.ts, ctx.since, ctx.afterSource);
      return `a:${day}|${clock}|${block.item.text || ""}|${block.item.live ? 1 : 0}|${relevantMembersKey(block.item.text, true)}`;
    }
    if (block.type === "inbox") {
      return `i:${daySepLabel(block.item.ts, ctx.since)}|${block.item.text || ""}|${block.item.sender || ""}|${openFolds.has(block.id) ? 1 : 0}|${membersKey()}`;
    }
    if (block.type === "source") {
      return `s:${daySepLabel(block.item.ts, ctx.since)}|${block.items.map((it) => `${it.id}:${it.sender || ""}:${it.source || ""}`).join(";")}|${sourceClock(block.item.ts)}|${membersKey()}`;
    }
    if (block.type === "board") {
      return `b:${membersKey()}|` +
        (block.rows || []).map((r) => `${r.post.id}:${r.post.dir}:${r.post.seq || ""}:${r.post.done ? 1 : 0}:${(r.post.text || "").length}`).join(";");
    }
    if (block.type === "asked") {
      return `q:${block.item.tool.output || ""}`;
    }
    if (block.type === "artifact") {
      const a = block.artifact || {};
      const review = a.requestFeedback && !a.approved ? 1 : 0;
      return `art:${a.relPath || ""}|${a.name || ""}|${a.kind || ""}|${review}`;
    }
    if (block.type === "checklist") {
      return `cl:${block.live ? 1 : 0}|${block.joined ? 1 : 0}|${block.turn || ""}|` + block.steps.map((st) => `${st.status}:${st.title}`).join(";");
    }
    if (block.type === "meta") {
      return `m:${block.from}|${block.pending ? 1 : 0}|${block.steps}|${block.ts}|${Math.round(block.secs || 0)}|${block.md ? 1 : 0}`;
    }
    if (block.type === "failure") {
      return `f:${block.item ? block.item.text || "" : ""}|${(block.items || []).length}`;
    }
    if (block.type === "live") {
      return "live"; // the live area updates itself (liveArea.update)
    }
    return `${block.type}:${block.item ? block.item.text || "" : ""}`;
  }


  // ---- Live area and turn meta ----------------------------------------------
  // A single status line follows the transcript. The composer opens Progress or the latest
  // steps in an overlay, with row actions routed to the same turn's Reasoning sheet.
  const LIVE_ROWS = 5;

  function liveSecs(item) {
    const s = item.tool && item.tool.secs;
    return typeof s === "number" && s >= 1 ? formatSpan(s) : "";
  }

  // Whether a phase or head line is actively running (carries shimmer on the avatar's row).
  function liveRunning(item) {
    if (item.kind === "phase") return Boolean(item.running);
    if (item.kind === "thought-line" || item.kind === "summary") return true;
    const t = item.tool || {};
    return t.status === "running" && !stepWaits(item);
  }

  function liveRowHtml(item, done) {
    const t = item.tool || {};
    const waits = t.status === "running" && stepWaits(item);
    const running = !done && t.status === "running" && !waits;
    const [act, detail] = stepParts(item, running);
    let right = `<span class="live-time">${esc(liveSecs(item))}</span>`;
    if (waits) right = `<span class="live-time">${item.ts ? `since ${esc(metaClock(item.ts))}` : ""}</span>`;
    else if (t.status === "failed") right = `<span class="live-state failed">${sym("error", 14)}</span>`;
    else if (t.status === "canceled") right = `<span class="live-state">${sym("block", 14)}</span>`;
    const code = t.name === "run_command" || (Array.isArray(t.act) && /^(Run|Ran|Running) on /.test(t.act[running ? 0 : 1] || ""));
    // Running tool calls replace their fixed 16px left icon slot with the 8-spoke spinner (zero shift, no shimmer).
    const icon = running
      ? `<span class="spinner sm"></span>`
      : ((subagentCall(item) && cloneHtml(16)) || toolIconHtml(stepIcon(item), 16));
    return `<span class="live-icon">${icon}</span>` +
      `<span class="live-act">${toolTextHtml(t, act)}</span>` +
      `<span class="live-detail${code && t.name !== "run_command" ? " mono" : ""}">${toolTextHtml(t, detail)}</span>${right}`;
  }

  // A tool row's words, with the known agents it names as chips. Unknown @words (including failed
  // board tool calls or mistyped display names) stay plain text instead of fabricating ghost chips
  // (app-bugs#381).
  function toolTextHtml(_t, text) {
    return agentTextHtml(text);
  }

  function phaseRowHtml(item) {
    return `<span class="live-icon">${sym(item.icon, 16)}</span><span class="live-act">${esc(item.act)}</span>` +
      `<span class="live-detail"></span><span class="live-time">${esc(item.secs || "")}</span>`;
  }

  // A thought's lines in the live area, one per paragraph: the paragraph's own **heading** if it has
  // one, else its first sentence (the summaries agy gets have no headings and lead with their point).
  // A paragraph still being written shows once its first sentence is whole, or once anything follows.
  function thoughtLines(item, done) {
    const sections = thoughtSections(item.text || "");
    const out = [];
    sections.forEach((sec, k) => {
      const lines = sec.split("\n");
      const head = /^\s*\*\*([^*\n]+)\*\*\s*$/.exec(lines[0] || "");
      const body = (head ? lines.slice(1) : lines).join(" ").replace(/\*\*/g, "").replace(/\s+/g, " ").trim()
        .replace(/\s*(?:\.\.\.|…)$/, "");
      const whole = done || k < sections.length - 1;
      let text = head ? head[1].trim() : "";
      if (!text) {
        // A paragraph that starts inside a sentence (cut) starts at its first whole one.
        let from = 0;
        if (/^[a-z]/.test(body)) {
          const m = /[.!?](?:["')\]]*)\s+|[。！？]\s*/.exec(body);
          from = m ? m.index + m[0].length : body.length;
        }
        const rest = body.slice(from);
        const m = /^[\s\S]*?[.!?。！？](?:["')\]]*)(?=\s|$)/.exec(rest);
        if (!m && !whole) return;
        text = (m ? m[0] : rest).trim();
      }
      // A filler line some summaries open with says nothing.
      if (!text || /^I'm thinking through how to approach this\.?$/i.test(text)) return;
      out.push({ id: `${item.id}#${k}`, kind: "thought-line", text, ts: item.ts });
    });
    return out;
  }

  // Entries come in one at a time at a steady pace, whatever the real gaps: the model often writes
  // several paragraphs or starts several tools at once, then works quietly for many seconds (in
  // agy's logs the median gap between steps is 7 s, and 28% come within 0.3 s of the one before).
  // A step every 3 s, a thought line 5 s (the user); a backlog of more than four halves it. The queue
  // never holds up the answer: once the turn writes text the area goes (see closeTurn), whatever it
  // had still to show.
  const LIVE_BEAT = 3000;
  const THOUGHT_BEAT = 5000;

  // The newest send's latency, timed on this device so the clocks agree: tapped (the local copy's
  // time), sent (the runner's copy of it came, or its reply replaced the local copy), taken (agy wrote it
  // into the conversation, so the runner's live or queued copy became the saved one: until then it waits
  // behind the running step or turn), first token (the first item after the saved copy came). It
  // lasts until the turn that took the message stops working. Kept per conversation, so looking at
  // another chat and coming back neither loses the send's times nor starts its clock again
  // (app-bugs#198: a message waiting behind a long step showed "Hand over 3.3s" after two minutes).
  const sendPhasesBy = new Map();
  const currentSendPhases = () => {
    const p = sendPhasesBy.get(appState.sessionId);
    return p && !p.done ? p : null;
  };

  // Stop shows the moment it is pressed: the button spins and the reasoning card gets a Stopping line
  // (its times freeze there) until the runner reports the turn over, then Stopped. Pressed again
  // after STOP_RETRY with the turn still going, it asks the runner again.
  const STOP_RETRY = 6000;
  let stopState = null; // {session, at, opener, phases, done, failed}
  function requestStop() {
    if (appState.readOnly || appState.screen !== "chat" || !appState.working) return;
    const cur = stopState && stopState.session === appState.sessionId && !stopState.done ? stopState : null;
    if (cur && !cur.failed && Date.now() - cur.at < STOP_RETRY) return;
    const p = currentSendPhases();
    stopState = { session: appState.sessionId, at: Date.now(), opener: cur ? cur.opener : undefined,
      phases: cur ? cur.phases : p, done: 0, failed: false };
    postToSwift({ action: "stop", sessionId: appState.sessionId });
    syncStop();
    scheduleChatRender();
  }
  function syncStop() {
    const st = stopState && stopState.session === appState.sessionId ? stopState : null;
    if (st && !st.done && !st.failed && !appState.working) st.done = Date.now();
    const left = st && !st.done && !st.failed ? STOP_RETRY - (Date.now() - st.at) : 0;
    composer.setStopping(left > 0);
    clearTimeout(syncStop.timer);
    if (left > 0) syncStop.timer = setTimeout(syncStop, left + 50);
  }

  // What the model itself wrote: a thought or text with words in it, a tool call, a question, an error.
  function modelOutput(it) {
    if (it.kind === "thought" || it.kind === "agent" || it.kind === "commentary") return Boolean(String(it.text || "").trim());
    return it.kind === "tool" || it.kind === "question" || it.kind === "error";
  }

  function trackSend(items) {
    const now = Date.now();
    const local = items.filter((it) => it.kind === "user" && it.local === "sending" && !it.queued).pop();
    const had = sendPhasesBy.get(appState.sessionId);
    if (local && !(had && had.local === local.id)) {
      sendPhasesBy.set(appState.sessionId, {
        session: appState.sessionId, local: local.id, key: pendingContentKey(local), busy: appState.working,
        before: new Set(items.filter((it) => it.id !== local.id).map((it) => it.id)),
        t0: local.ts ? Math.min(now, local.ts * 1000) : now, sent: 0, taken: 0, first: 0, worked: false, done: false,
      });
    } else if (!local && appState.working && !had) {
      // A chat that opens on a message sent from somewhere else (the first message of a new chat,
      // sent from the home screen, or this device before the page was loaded again) has no local
      // copy to time: its card starts from the runner's copy, as long as nothing has come after it
      // yet. A copy the agent has not taken in yet (live) is timed from when the runner got it,
      // however long ago that was; a saved one only when it is recent.
      const last = items[items.length - 1];
      const at = last && last.ts ? Math.min(now, last.ts * 1000) : 0;
      if (last && last.kind === "user" && !last.local && !last.queued && at && (last.live || now - at < 120000)) {
        sendPhasesBy.set(appState.sessionId, {
          session: appState.sessionId, local: last.id, key: pendingContentKey(last), busy: false, adopted: true,
          before: new Set(items.filter((it) => it.id !== last.id).map((it) => it.id)),
          t0: at, sent: last.live ? at : now, taken: last.live ? 0 : now, first: 0, worked: false, done: false,
        });
      }
    }
    const p = sendPhasesBy.get(appState.sessionId);
    if (!p || p.done) return null;
    const isNew = (it) => !p.before.has(it.id) && it.id !== p.local;
    const copies = items.filter((it) => isNew(it) && it.kind === "user" && !it.local && pendingContentKey(it) === p.key);
    const mine = items.find((it) => it.id === p.local);
    const saved = copies.find((it) => !it.live && !it.queued) || (p.adopted && mine && !mine.live ? mine : undefined);
    if (mine && mine.local === "failed") { p.done = true; return null; }
    if (!p.sent && (copies.length || !mine)) p.sent = now;
    // The runner had to start agy, or load the conversation into it, before handing the message on.
    // The runner handed the message into a turn that was still at work (agy takes it in at its next
    // step, which may be minutes away while the model writes a long tool call): it waits behind that
    // step, it is not stuck on the way.
    // Claude Code and Codex take a steer in at once ("held"), but read it only after the model call in
    // flight, which can run for minutes: the same wait (app-bugs#495).
    const live = copies.find((it) => it.live) || (mine && mine.live ? mine : undefined);
    if (live && !p.taken) p.behind = Boolean(live.behind || live.held);
    for (const c of copies.concat(saved ? [saved] : [])) {
      if (c.starting && !p.starting) { p.starting = c.starting; p.startT0 = now; }
      if (c.startSecs != null) { p.startMs = c.startSecs * 1000; p.startKind = c.startKind || p.starting; }
    }
    if (!p.taken && saved) p.taken = now;
    // agy's own time to first token for the first model call after the message, once that call is
    // over: it replaces the time this device saw between the message being taken and the first item.
    if (saved && saved.ttft) {
      p.ttft = saved.ttft * 1000;
      // And from agy's times, where the wait before the call went: the message waiting to be
      // recorded, then agy getting ready to call the model.
      if (saved.pendingSecs != null) p.pendingMs = saved.pendingSecs * 1000;
      if (saved.prepSecs != null) p.prepMs = saved.prepSecs * 1000;
    }
    const after = saved ? items.slice(items.indexOf(saved) + 1) : p.busy ? [] : items;
    if (!p.first) {
      // Only what comes after the message counts: the running turn's own next steps do not. And only
      // what the model wrote: a notice, another agent's message or an empty step came before it did.
      if (after.some((it) => isNew(it) && modelOutput(it))) {
        p.first = now;
        // The message was taken and answered between two looks (the app was away, or both came in one
        // update): this device never saw the wait, so it shows no time until agy's own comes.
        if (!p.taken || p.taken === now) p.blind = true;
      }
    }
    if (p.first && !p.taken) p.taken = p.first;
    if (p.taken && !p.sent) p.sent = p.taken;
    p.copies = copies.map((it) => it.id);
    if (p.taken && appState.working) p.worked = true;
    // Close out immediately when returning to a session whose turn already finished in the background
    // (`app-bugs#275`): never reset the 120 s timeout clock via a freshly-stamped `p.taken = now`.
    const answeredAndIdle = !appState.working && Boolean(p.first) && !after.some((it) => isNew(it) && it.live);
    const savedAt = saved && saved.ts ? saved.ts * 1000 : 0;
    const refTs = savedAt && savedAt <= now ? Math.min(p.t0 || savedAt, savedAt) : (p.sent || p.t0 || now);
    const idle = !appState.working && (p.worked || answeredAndIdle || now - refTs > 120000);
    if (idle && (p.taken || (!mine && !copies.length))) { p.done = true; sendPhasesBy.delete(p.session); return null; }
    return p;
  }

  function phaseSpan(ms) {
    const s = Math.max(0, ms) / 1000;
    if (s < 1) return `${Math.round(s * 1000)}ms`;
    if (s < 10) return `${s.toFixed(1)}s`;
    return formatSpan(s);
  }

  // The send's phases as entries of the live area, oldest first: send, start the agent or load the
  // conversation (only when the runner had to), hand over (until the agent took the message in), wait
  // for the model's first token. Plain verbs like the step rows (the user 2026-11-30). A phase in progress counts its time on the right; a finished one keeps it.
  // How long a send phase may run before it shows as failed instead of waiting forever. A late
  // answer still moves the card on: the phase then ends as usual.
  // Full-lifecycle Chinese verb phrases beside the avatar (avatar is the subject; the user 2026-12-06).
  // Past Sending the runner has the message, so the words say it was received: a lost link on this
  // device never reaches them (it shows the Reconnecting pill instead), and "没接上" read as exactly
  // that (app-bugs#495). A third entry is what it says once nothing runs any more.
  const PHASE_LIMIT = {
    "ph:send": [30000, "消息没发出去"],
    "ph:start": [120000, "一直没启动起来"],
    "ph:prep": [90000, "收到了，但一直没开始处理"],
    // Behind a running step the wait is as long as that step: a model writing a whole file takes minutes.
    "ph:behind": [600000, "收到了，还排在上一步后面", "收到了，但一直没开始处理"],
    "ph:ttft": [300000, "等了太久没回应"],
  };

  // A phase past its limit stops counting. It is red only when nothing runs any more: while the turn
  // still runs (Stop shows) the wait is long, not failed, and stays in quiet ink. While this device
  // has lost its own link (the Reconnecting pill) it cannot see the turn move, so no phase times out
  // (the user, 2026-12-14, app-bugs#446). Sending is about this device alone and stays red.
  function timedOutPhase(id, ms) {
    const failed = id === "ph:send" || !appState.working;
    const limit = PHASE_LIMIT[id];
    return { kind: "phase", id, icon: failed ? "error" : "hourglass_top", running: false, error: failed, quiet: !failed,
      act: (failed && limit[2]) || limit[1], secs: phaseSpan(ms), since: 0 };
  }

  function phaseEntries(p, now) {
    const out = [];
    const add = (id, icon, running, doing, done, ms) => {
      const limit = running && !appState.linkDown && PHASE_LIMIT[id];
      if (limit && ms > limit[0]) {
        if (!p.timedOut) { p.timedOut = id; postToSwift({ action: "retryLoad" }); }
        out.push(timedOutPhase(id, ms));
        return;
      }
      out.push({ kind: "phase", id, icon, running, act: running ? doing : done, secs: ms == null ? "" : phaseSpan(ms), since: running ? now - ms : 0 });
    };
    add("ph:send", "arrow_upward", !p.sent, "收到你的消息", "收到你的消息", p.sent ? p.sent - p.t0 : null);
    if (!p.sent) return out;
    const startKind = p.startKind || p.starting;
    const starting = Boolean(p.starting) && p.startMs == null && !p.taken;
    if (startKind) {
      const load = startKind === "load";
      const label = load ? "正在载入上次上下文" : "正在启动";
      add("ph:start", "rocket_launch", starting, label, label,
        p.startMs != null ? p.startMs : now - (p.startT0 || p.sent));
      if (starting) return out;
    }
    const startMs = p.startMs || 0;
    const from = p.sent + startMs;
    const hand = p.behind ? ["ph:behind", "还在处理上一步"] : ["ph:prep", "准备开始处理"];
    if (!p.taken) {
      add(hand[0], "hourglass_top", true, hand[1], hand[1], now - from);
      return out;
    }
    const pending = (p.pendingMs != null ? p.pendingMs : p.taken - p.sent) - startMs;
    add(hand[0], "hourglass_top", false, hand[1], hand[1], Math.max(0, pending) + (p.prepMs || 0));
    if (!p.first) add("ph:ttft", "bolt", true, "正在组织思路", "正在组织思路", now - p.taken);
    else add("ph:ttft", "bolt", false, "正在组织思路", "正在组织思路", p.ttft || (p.blind ? null : p.first - p.taken));
    return out;
  }

  function waitPhaseEntry(st, now) {
    const ms = Math.max(0, now - st.waitStart);
    const limit = !appState.linkDown && PHASE_LIMIT["ph:ttft"];
    if (limit && ms > limit[0]) {
      if (!st.waitTimedOut) { st.waitTimedOut = true; postToSwift({ action: "retryLoad" }); }
      return timedOutPhase("ph:ttft", ms);
    }
    return { kind: "phase", id: "ph:ttft", icon: "bolt", running: true, act: "正在组织思路", secs: phaseSpan(ms), since: st.waitStart };
  }

  let hostHidden = false;

  function formatWakeClock(ts) {
    const d = new Date(ts * 1000);
    const now = new Date();
    const hm = formatClock(ts);
    if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) {
      return hm;
    }
    return `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
  }

  // When a status that already happened did so (DESIGN.md "Avatar side status"): HH:MM today,
  // M/D HH:MM on another day, in --ink3 right after the clause it dates.
  function pastStampHtml(ts) {
    if (typeof ts !== "number" || !ts) return "";
    return `<span class="live-status-time"> ${esc(formatWakeClock(ts))}</span>`;
  }

  // The quiet line beside the resting bottom-left avatar: only facts the runner reports (the user, 2026-12-14:
  // no model writes status lines). A background task first; after a silent turn, its own progress with the next wake.
  function avatarStatus(block) {
    const bg = Array.isArray(appState.backgroundTasks) ? appState.backgroundTasks.filter((t) => t && t.title) : [];
    const nowSec = Date.now() / 1000;

    if (bg.length) {
      const first = bg[0];
      const more = bg.length > 1 ? ` 等 ${bg.length} 项` : "";
      return {
        key: `bg:${bg.map((t) => `${t.id}:${t.title}`).join("|")}`,
        html: `等 ${agentTextHtml(first.title, { interactive: false })}${esc(more)}跑完`,
        hasIcon: false,
        activeWait: true,
        wakeAt: 0,
      };
    }

    // A scheduled wake may be unrelated to the task. Never infer continuation or expose its title.
    const rows = block.progressRows;
    if (block.silent?.length && !block.summaryTurn.working && !appState.question && !appState.error &&
        rows.some(({ step }) => step.status === "working" || step.status === "pending")) {
      const done = rows.filter(({ step }) => step.status === "completed").length;
      const wakeAt = appState.nextWake > nowSec ? appState.nextWake : 0;
      const text = `进度 ${done}/${rows.length}` + (wakeAt ? `，下次唤醒 ${formatWakeClock(wakeAt)}` : "");
      return { key: `progress:${text}`, html: agentTextHtml(text, { interactive: false }), hasIcon: false, activeWait: false, wakeAt };
    }

    return null;
  }

  const SUMMARY_PLAYED_KEY = "agentix.liveSummary.played";
  function readPlayedSeq(sid) {
    if (!sid) return 0;
    try {
      const map = JSON.parse(localStorage.getItem(SUMMARY_PLAYED_KEY) || "{}");
      return typeof map[sid] === "number" ? map[sid] : 0;
    } catch (_) { return 0; }
  }
  function writePlayedSeq(sid, seq) {
    if (!sid || typeof seq !== "number" || seq <= 0) return;
    try {
      const map = JSON.parse(localStorage.getItem(SUMMARY_PLAYED_KEY) || "{}");
      if ((map[sid] || 0) >= seq) return;
      map[sid] = seq;
      const keys = Object.keys(map);
      if (keys.length > 80) for (const k of keys.slice(0, keys.length - 80)) delete map[k];
      localStorage.setItem(SUMMARY_PLAYED_KEY, JSON.stringify(map));
    } catch (_) {}
  }

  function currentTurnAnchorId(block) {
    if (block && block.opener) return String(block.opener);
    for (let i = appState.itemsOrder.length - 1; i >= 0; i--) {
      const it = appState.itemsOrder[i];
      if (!it) continue;
      if (it.kind === "user" || it.kind === "wake" || (it.kind === "inbox" && !hiddenRevive(it.text))) {
        if (it.kind === "inbox") {
          while (i > 0 && appState.itemsOrder[i - 1] && appState.itemsOrder[i - 1].kind === "inbox" &&
            !appState.itemsOrder[i - 1].brief && !(typeof appState.itemsOrder[i - 1].cite === "string" && appState.itemsOrder[i - 1].cite.trim()) &&
            !hiddenRevive(appState.itemsOrder[i - 1].text)) {
            i -= 1;
          }
          return String(appState.itemsOrder[i].id || appState.itemsOrder[i].ord || "");
        }
        return String(it.id || it.ord || "");
      }
    }
    return "";
  }

  function activeSummaryEntries(block) {
    const sum = appState.liveSummary;
    if (!sum || !Array.isArray(sum.entries) || !sum.entries.length) return [];
    const turnId = String(sum.turnId || sum.turn_id || "");
    const anchor = currentTurnAnchorId(block);
    const openerIds = block.summaryTurn.openerIds;
    const matched = !turnId || !anchor || turnId === anchor || openerIds.includes(turnId);
    if (!matched) return [];
    return sum.entries.filter((e) => e && typeof e.text === "string" && e.text.trim());
  }

  function headRowHtml(it) {
    if (it.kind === "summary") {
      return `<span class="live-head-text">${esc(it.text)}</span>`;
    }
    if (it.kind === "thought-line") {
      return `<span class="live-head-text">${esc(it.text)}</span>`;
    }
    if (it.kind === "phase") {
      const icon = it.error || it.quiet ? `<span class="live-icon">${sym(it.icon || "error", 16)}</span>` : "";
      const badge = it.id === "ph:error" && it.secs ? `<span class="live-time">${esc(it.secs)}</span>` : "";
      return `${icon}<span class="live-head-text">${esc(it.act)}</span>${badge}`;
    }
    if (it.kind === "tool") {
      const t = it.tool || {};
      const [act, detail] = stepParts(it, t.status === "running" && !stepWaits(it));
      return `<span class="live-head-text">${toolTextHtml(t, [act, detail].filter(Boolean).join(" "))}</span>`;
    }
    return `<span class="live-head-text">${esc(it.text || "")}</span>`;
  }

  const AFTER_TEXT_MS = 3000;
  const liveArea = {
    states: new WeakMap(), // each card's own state, by its element
    tracked: new Set(),    // live states that may need a phase clock

    stopClock(st) {
      if (st && st.clock) {
        clearInterval(st.clock);
        st.clock = 0;
      }
    },

    needsClock(st) {
      if (!st || !st.el.isConnected || st.done || st.rest || st.restingCard || hostHidden || document.hidden) return false;
      if (st.phases) return phaseEntries(st.phases, Date.now()).some((it) => it.running);
      return Boolean(st.waiting && st.waitStart && !st.waitTimedOut);
    },

    syncClock(st) {
      if (!st) return;
      if (!st.el.isConnected) {
        this.stopClock(st);
        this.tracked.delete(st);
        return;
      }
      if (this.needsClock(st)) {
        this.tracked.add(st);
        if (!st.clock) st.clock = setInterval(() => this.tick(st), 100);
      } else {
        this.stopClock(st);
        if ((!st.phases && !st.waiting) || st.done) this.tracked.delete(st);
      }
    },

    setHidden(hidden) {
      for (const st of Array.from(this.tracked)) {
        if (!st.el.isConnected) {
          this.stopClock(st);
          this.tracked.delete(st);
          continue;
        }
        if (hidden || document.hidden) {
          this.stopClock(st);
        } else {
          this.tick(st);
          this.syncClock(st);
        }
      }
    },

    cleanup(el) {
      const st = this.states.get(el);
      if (st) {
        this.stopClock(st);
        clearTimeout(st.afterTimer);
        clearTimeout(st.wakeTimer);
        clearTimeout(st.timer);
        clearTimeout(st.summaryTimer);
        this.tracked.delete(st);
        this.states.delete(el);
      }
      composer.setProgress(null, false);
    },

    dismissCard() {
      const el = blockNodes.get("live")?.el;
      if (this.states.get(el)?.expanded) this.toggleCard(el);
    },

    toggleCard(el = blockNodes.get("live")?.el) {
      const st = this.states.get(el);
      if (!st) return;
      const motion = !reduceMotion.matches && !document.hidden;
      st.expanded = !st.expanded;
      this.render(st, motion);
    },

    update(el, block, animate) {
      let st = this.states.get(el);
      const fresh = !st;
      const phases = block.phases || null;
      const opener = block.summaryTurn.first || block.opener || "";
      const sameSendOpener = Boolean(
        phases && st && st.phases === phases && opener &&
        ((phases.copies || []).includes(opener) || opener === phases.local)
      );
      if (!st || (!block.rest && opener && st.opener && st.opener !== opener && !sameSendOpener)) {
        const oldLook = st ? st.look : "";
        if (st) {
          this.stopClock(st);
          clearTimeout(st.afterTimer);
          clearTimeout(st.wakeTimer);
          clearTimeout(st.timer);
          clearTimeout(st.summaryTimer);
          this.tracked.delete(st);
        }
        st = {
          el, phases, opener, rows: new Map(), block: null, seen: new Set(), items: new Map(), order: [],
          last: -1e9, lastKind: "", timer: 0, clock: 0, wakeTimer: 0, summaryTimer: 0,
          summaryPlaying: null, summaryQueue: [], summarySession: appState.sessionId || "",
          headKey: "", headId: "", headRow: null,
          expanded: st?.expanded ?? false,
          look: "", statusKey: "",
        };
        const prev = el.querySelector(".live-area");
        if (prev && prev.querySelector(".live-head-right") && prev.querySelector(".live-head-pane") && prev.querySelector(".live-card")) {
          prev.querySelector(".live-pane").replaceChildren();
          prev.querySelector(".live-head-pane").replaceChildren();
          prev.classList.add("no-card");
          prev.classList.remove("collapsed");
          st.look = oldLook;
          const headRight = prev.querySelector(".live-head-right");
          if (headRight && !headRight.querySelector(".live-status")) {
            const s = document.createElement("div");
            s.className = "live-status";
            s.hidden = true;
            headRight.appendChild(s);
          }
        } else {
          el.innerHTML = `<div class="live-area paned no-card">` +
            `<div class="live-head"><span class="live-avatar"></span>` +
            `<div class="live-source"></div><div class="live-head-right"><div class="live-head-pane"></div><div class="live-status" hidden></div></div></div>` +
            `<div class="live-card glass" data-open-reasoning=""><div class="live-pane live-tools"></div></div></div>`;
        }
        this.states.set(el, st);
      } else if (opener && (!st.opener || sameSendOpener)) {
        st.opener = opener;
        if (!sameSendOpener) st.last = -1e9;
      }
      st.phases = phases;
      st.block = block;
      const sourceKey = block.source ? blockSignature(block.source, {}) : "";
      if (sourceKey !== st.sourceKey) {
        el.querySelector(".live-source").innerHTML = block.source ? renderSourceHtml(block.source, null, true) : "";
        st.sourceKey = sourceKey;
      }
      const area = el.querySelector(".live-area");
      const card = el.querySelector(".live-card");
      let rest = Boolean(block.rest);
      clearTimeout(st.afterTimer);
      if (block.after && appState.working) {
        if (st.after !== block.after) { st.after = block.after; st.afterAt = Date.now(); }
        const left = st.afterAt + AFTER_TEXT_MS - Date.now();
        if (left > 0) st.afterTimer = setTimeout(() => { if (this.states.get(el) === st && st.block === block) this.update(el, block, animate); }, left + 20);
        else rest = false;
      } else {
        st.after = "";
      }
      const steps = block.items.filter((it) => it.kind === "tool" || it.kind === "thought");
      st.progress = block.checklist;
      const statusInfo = rest ? avatarStatus(block) : null;
      const restingCard = rest && st.progress.length > 0;
      st.rest = rest && !restingCard;
      st.restingCard = restingCard;
      // Idle last-turn Steps (when no active Progress card): up to LIVE_ROWS (5) recent tool/thought entries,
      // available from the composer.
      const idleStepEntries = [];
      if (st.rest && !block.after && block.lastSteps && Array.isArray(block.lastSteps.items) && block.lastSteps.items.length) {
        const idleCopies = new Map();
        for (const it of block.lastSteps.items) {
          if (it.kind === "tool") { idleStepEntries.push(it); continue; }
          if (it.kind === "thought") {
            for (const line of thoughtLines(it, true)) {
              const n = (idleCopies.get(line.text) || 0) + 1;
              idleCopies.set(line.text, n);
              idleStepEntries.push(Object.assign(line, { id: `it:${n}:${line.text}` }));
            }
          }
        }
      }
      st.idleStepRows = idleStepEntries.slice(-LIVE_ROWS).reverse();
      st.idleStepFrom = st.idleStepRows.length && block.lastSteps && block.lastSteps.from ? block.lastSteps.from : "";
      area.classList.toggle("rest", st.rest);
      area.classList.toggle("rest-progress", restingCard);
      const latestSilent = Array.isArray(block.silent) ? [...block.silent].reverse().find((s) => s && s.from) : null;
      const silentFrom = latestSilent ? latestSilent.from : "";
      let cardOpenReasoning = "";
      if (st.rest) {
        cardOpenReasoning = st.idleStepFrom || silentFrom || (block.after ? block.from : "");
      } else if (isPendingLook(appState.look)) {
        cardOpenReasoning = "";
      } else {
        cardOpenReasoning = block.from || "";
      }
      if (card) {
        const checklist = st.progress.length > 0;
        card.classList.toggle("checklist-card", checklist);
        card.dataset.openReasoning = checklist ? "" : cardOpenReasoning;
        card.tabIndex = card.dataset.openReasoning ? 0 : -1;
      }
      area.classList.toggle("has-silent-steps", Boolean(st.rest && silentFrom));
      area.classList.toggle("pending", isPendingLook(appState.look));
      area.classList.toggle("static", restingCard && !cardOpenReasoning);
      area.classList.toggle("joined", Boolean(block.joined));
      st.statusInfo = statusInfo;
      this.avatar(st);
      st.waiting = Boolean(block.waiting) && !phases && !rest && !steps.length && !(block.errors && block.errors.length) && !block.stop;
      if (st.waiting) {
        if (!st.waitStart || st.waitFrom !== block.from) {
          st.waitFrom = block.from;
          st.waitTimedOut = false;
          const now = Date.now();
          const startedMs = block.start ? block.start * 1000 : 0;
          st.waitStart = startedMs > 0 && now >= startedMs && now - startedMs < PHASE_LIMIT["ph:ttft"][0] ? startedMs : now;
        }
      } else {
        st.waitStart = 0;
        st.waitFrom = "";
        st.waitTimedOut = false;
      }
      const entries = phases ? phaseEntries(phases, block.stop ? block.stopAt : Date.now()) : [];
      if (st.waiting) entries.push(waitPhaseEntry(st, Date.now()));
      for (const it of entries) st.seen.add(it.id);
      const copies = new Map();
      steps.forEach((it, k) => {
        if (it.kind === "tool") { entries.push(it); return; }
        for (const line of thoughtLines(it, !it.live || k < steps.length - 1)) {
          const n = (copies.get(line.text) || 0) + 1;
          copies.set(line.text, n);
          entries.push(Object.assign(line, { id: `t:${n}:${line.text}` }));
        }
      });
      const errs = block.errors || [];
      st.done = errs.length > 0;
      if (errs.length) {
        const lastErr = errs[errs.length - 1];
        entries.push({
          kind: "phase",
          id: "ph:error",
          icon: lastErr.conn ? "cloud_off" : "error",
          error: !lastErr.conn,
          quiet: Boolean(lastErr.conn),
          running: false,
          act: lastErr.conn ? CONN_TEXT : lastErr.text || "执行出错",
          secs: errs.length > 1 ? `×${errs.length}` : "",
        });
        st.seen.add("ph:error");
      }
      if (block.stop) {
        st.done = true;
        const stopping = block.stop === "stopping";
        const failed = block.stop === "failed";
        entries.push({ kind: "phase", id: "ph:stop", icon: "stop_circle", running: stopping, error: failed,
          act: failed ? "没能停下来" : stopping ? "正在停下来" : "已停下",
          secs: block.stopSecs != null ? phaseSpan(block.stopSecs * 1000) : "" });
        st.seen.add("ph:stop");
      }
      if (st.done) for (const it of entries) if (it.kind === "phase" && it.id !== "ph:stop") it.running = false;
      if (!entries.length && !rest) {
        entries.push({ kind: "phase", id: "ph:work", icon: "more_horiz", running: true, act: "开始处理你的请求", secs: "" });
        st.seen.add("ph:work");
      }
      st.items = new Map(entries.map((it) => [it.id, it]));
      st.order = entries.map((it) => it.id);
      const motion = animate !== false && !reduceMotion.matches && !document.hidden;
      if (!motion || !st.primed) {
        const recent = Date.now() / 1000 - 5;
        for (const it of entries) {
          if (it.kind === "phase" || (motion && (it.ts || 0) > recent)) continue;
          st.seen.add(it.id);
          st.last = performance.now();
          st.lastKind = it.kind;
        }
        st.primed = true;
      }
      if (st.last === -1e9 && !st.timer) {
        const firstUnseen = st.order.find((i) => !st.seen.has(i));
        if (firstUnseen) {
          st.seen.add(firstUnseen);
          st.lastKind = st.items.get(firstUnseen).kind;
          st.last = performance.now();
        }
      }
      this.syncSummary(st, motion);
      this.render(st, motion);
      if (!fresh && !stickToBottom) holdFloor(performance.now());
      this.pump(st);
      this.syncClock(st);
    },

    // Quietly plays unseen buffered Chinese summaries beside the working avatar (no extra chrome).
    syncSummary(st, motion) {
      const sid = appState.sessionId || "";
      if (st.summarySession !== sid) {
        clearTimeout(st.summaryTimer);
        st.summaryTimer = 0;
        st.summaryPlaying = null;
        st.summaryQueue = [];
        st.summarySession = sid;
      }
      const list = activeSummaryEntries(st.block);
      if (!list.length || st.rest || st.restingCard || st.done) {
        clearTimeout(st.summaryTimer);
        st.summaryTimer = 0;
        // The runner may clear liveSummary as a steer changes its opener.
        // Hold the last line until the same turn supplies a replacement.
        st.summaryQueue = [];
        if (!st.block.summaryTurn.working || !st.block.summaryTurn.steps.length || st.done) st.summaryPlaying = null;
        return;
      }
      const played = readPlayedSeq(sid);
      const unseen = list.filter((e) => e.seq > played).slice(-8);
      const canPlay = !reduceMotion.matches && !document.hidden;
      if (st.summaryPlaying) {
        const curSeq = st.summaryPlaying.seq;
        const more = list.filter((e) => e.seq > curSeq);
        st.summaryQueue = more;
        if (!st.summaryTimer && more.length) this.scheduleNextSummary(st, canPlay);
        return;
      }
      if (!canPlay || unseen.length <= 1) {
        const latest = list[list.length - 1];
        st.summaryPlaying = latest;
        st.summaryQueue = [];
        writePlayedSeq(sid, latest.seq);
        return;
      }
      st.summaryPlaying = unseen[0];
      st.summaryQueue = unseen.slice(1);
      writePlayedSeq(sid, unseen[0].seq);
      this.scheduleNextSummary(st, canPlay);
    },

    scheduleNextSummary(st, motion) {
      clearTimeout(st.summaryTimer);
      st.summaryTimer = 0;
      if (!st.summaryQueue.length) return;
      const curText = (st.summaryPlaying && st.summaryPlaying.text) || "";
      const delay = Math.min(2500, Math.max(1500, 1150 + curText.length * 48));
      st.summaryTimer = setTimeout(() => {
        st.summaryTimer = 0;
        if (this.states.get(st.el) !== st || !st.el.isConnected || st.rest || st.restingCard || st.done) return;
        const next = st.summaryQueue.shift();
        if (!next) return;
        st.summaryPlaying = next;
        writePlayedSeq(appState.sessionId || "", next.seq);
        this.render(st, motion && !reduceMotion.matches && !document.hidden);
        if (st.summaryQueue.length) this.scheduleNextSummary(st, motion);
      }, delay);
    },

    avatar(st) {
      const look = appState.look;
      const pending = isPendingLook(look);
      const key = pending ? "pending" : (look && look.shape ? `${look.conversation || ""}/${look.shape}/${look.face}/${look.color}` : "");
      if (st.look === key) return;
      const wasPending = st.look === "pending";
      st.look = key;
      const slot = st.el.querySelector(".live-avatar");
      if (slot) {
        slot.classList.toggle("pending", pending);
        if (!pending && look?.shape) {
          slot.setAttribute("role", "button");
          slot.setAttribute("aria-label", "Agent menu");
          slot.tabIndex = 0;
        } else {
          slot.removeAttribute("role");
          slot.removeAttribute("aria-label");
          slot.removeAttribute("tabindex");
        }
        if (pending) {
          slot.innerHTML = `<span class="spinner" aria-hidden="true"></span>`;
        } else if (look && look.shape) {
          slot.innerHTML = window.Bloub.svg(look, 32, { badge: false, tier: "page" });
          if (wasPending && !reduceMotion.matches && !document.hidden) {
            const mark = slot.firstElementChild;
            if (mark) mark.classList.add("arrive");
          }
          if (window.Bloub && window.Bloub.wake) window.Bloub.wake();
        } else {
          slot.innerHTML = "";
        }
      }
    },

    // Single quiet Chinese status line right of the resting avatar (whether bare or with a card below).
    status(st, block, animate, statusInfo) {
      clearTimeout(st.wakeTimer);
      st.wakeTimer = 0;
      const slot = st.el.querySelector(".live-status");
      const headPane = st.el.querySelector(".live-head-pane");
      const isResting = st.rest || st.restingCard;
      const info = statusInfo !== undefined ? statusInfo : (isResting ? avatarStatus(block) : null);
      if (info && info.wakeAt) {
        const delay = Math.max(500, Math.round(info.wakeAt * 1000 - Date.now()) + 1000);
        if (delay < 2147483647) {
          st.wakeTimer = setTimeout(() => {
            if (this.states.get(st.el) === st && st.block === block) this.update(st.el, block, animate);
          }, delay);
        }
      }
      if (!slot) return;
      if (!isResting || !info) {
        slot.hidden = true;
        slot.classList.remove("active-wait");
        if (headPane) headPane.hidden = false;
        if (st.statusKey) {
          slot.replaceChildren();
          st.statusKey = "";
        }
        return;
      }
      slot.hidden = false;
      slot.classList.toggle("active-wait", Boolean(info.activeWait));
      if (headPane) headPane.hidden = true;
      if (st.statusKey !== info.key) {
        const wasEmpty = !st.statusKey;
        st.statusKey = info.key;
        const lineCls = info.hasIcon ? "live-status-line with-icon" : "live-status-line";
        slot.innerHTML = `<span class="live-status-plain"><span class="${lineCls}">${info.html}</span></span>`;
        if (wasEmpty && animate !== false && !reduceMotion.matches && !document.hidden) {
          const inner = slot.firstElementChild;
          if (inner) inner.classList.add("arrive");
        }
        if (window.Bloub && window.Bloub.wake) window.Bloub.wake();
      }
    },

    // A phase in progress counts its time on the avatar's head row.
    tick(st) {
      if (!st.el.isConnected) { this.stopClock(st); this.tracked.delete(st); return; }
      if ((!st.phases && !st.waiting) || st.done || st.rest || st.restingCard || hostHidden || document.hidden) { this.stopClock(st); return; }
      const now = Date.now();
      const list = st.phases ? phaseEntries(st.phases, now) : st.waitStart ? [waitPhaseEntry(st, now)] : [];
      let anyRunning = false;
      for (const it of list) {
        const shown = st.items.get(it.id);
        if ((it.error || it.quiet) && shown && !shown.error && !shown.quiet) { if (st.block) this.update(st.el, st.block); return; }
        if (!it.running) continue;
        anyRunning = true;
        if (st.headRow && st.headId === it.id) {
          st.headRow.dataset.elapsed = it.secs || "";
        }
      }
      if (!anyRunning) {
        this.stopClock(st);
        this.tracked.delete(st);
      }
    },

    pump(st) {
      if (st.timer) return;
      const backlog = st.order.filter((i) => !st.seen.has(i)).length;
      if (!backlog) return;
      const beat = (st.lastKind === "thought-line" ? THOUGHT_BEAT : LIVE_BEAT) / (backlog > 4 ? 2 : 1);
      const wait = st.last + beat - performance.now();
      st.timer = setTimeout(() => { st.timer = 0; this.step(st); }, Math.max(0, wait));
    },

    step(st) {
      if (this.states.get(st.el) !== st || !st.el.isConnected) return;
      const id = st.order.find((i) => !st.seen.has(i));
      if (!id) return;
      st.seen.add(id);
      st.lastKind = st.items.get(id).kind;
      st.last = performance.now();
      this.render(st, !reduceMotion.matches && !document.hidden);
      this.pump(st);
    },

    renderHead(st, headItem, motion) {
      const pane = st.el.querySelector(".live-head-pane");
      if (!pane) return;
      if (!headItem) {
        pane.replaceChildren();
        st.headKey = "";
        st.headId = "";
        st.headRow = null;
        return;
      }
      const running = headItem.id === "ph:stop"
        ? Boolean(headItem.running)
        : (!st.done && !headItem.error && liveRunning(headItem));
      const errBadge = headItem.id === "ph:error" ? (headItem.secs || "") : "";
      const key = `${headItem.kind}|${headItem.id}|${headItem.text || headItem.act || ""}|${headItem.error ? 1 : 0}|${headItem.quiet ? 1 : 0}|${running ? 1 : 0}|${errBadge}`;
      if (st.headKey === key) {
        if (headItem.kind === "phase" && st.headRow) {
          st.headRow.dataset.elapsed = headItem.secs || "";
        }
        return;
      }
      const prevRow = st.headRow;
      const sameId = st.headId === headItem.id && prevRow && prevRow.isConnected;
      st.headKey = key;
      st.headId = headItem.id;

      if (sameId) {
        prevRow.innerHTML = headRowHtml(headItem);
        prevRow.dataset.elapsed = headItem.kind === "phase" ? (headItem.secs || "") : "";
        prevRow.classList.toggle("running", running);
        prevRow.classList.toggle("live-error", Boolean(headItem.error));
        prevRow.classList.toggle("live-quiet", Boolean(headItem.quiet));
        return;
      }

      const nextRow = document.createElement("div");
      nextRow.className = "live-head-row" + (running ? " running" : "") + (headItem.error ? " live-error" : "") + (headItem.quiet ? " live-quiet" : "");
      nextRow.innerHTML = headRowHtml(headItem);
      if (headItem.kind === "phase" && headItem.secs) nextRow.dataset.elapsed = headItem.secs;
      pane.appendChild(nextRow);
      st.headRow = nextRow;

      if (!motion || !prevRow || !prevRow.isConnected) {
        if (prevRow && prevRow !== nextRow) prevRow.remove();
        return;
      }
      prevRow.classList.add("leaving");
      const outAnim = prevRow.animate(
        [{ opacity: 1, transform: "translateY(0)" }, { opacity: 0, transform: "translateY(-4px)" }],
        { duration: 200, easing: "cubic-bezier(.2,.8,.2,1)", fill: "forwards" },
      );
      outAnim.onfinish = outAnim.oncancel = () => prevRow.remove();
      nextRow.animate(
        [{ opacity: 0, transform: "translateY(5px)" }, { opacity: 1, transform: "translateY(0)" }],
        { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" },
      );
    },

    render(st, motion) {
      const all = st.order.filter((id) => st.seen.has(id)).map((id) => st.items.get(id));
      const hasTool = all.some((it) => it.kind === "tool");
      const terminal = all.slice().reverse().find((it) => it.id === "ph:error" || it.id === "ph:stop");

      // 1. Head row beside the standalone avatar:
      //    - Resting (bare or with progress below): cleared so `.live-status` occupies that slot.
      //    - Error / Stop: shown in head row.
      //    - Live summary (triggers for both tool calls AND pure-thinking turns): replaces raw
      //      thought line as soon as it arrives.
      //    - Otherwise the raw current step: the newest tool call or thought line, else the send phases.
      let headItem = null;
      if (st.rest || st.restingCard) {
        headItem = null;
      } else if (terminal) {
        headItem = terminal;
      } else if (st.summaryPlaying) {
        headItem = { kind: "summary", id: `sum:${st.summaryPlaying.seq}`, text: st.summaryPlaying.text };
      } else if (hasTool) {
        headItem = all.slice().reverse().find((it) => it.kind === "tool" || it.kind === "thought-line");
      } else {
        headItem = all[all.length - 1] || null;
      }
      this.renderHead(st, headItem, motion);

      const recent = all.filter((it) => it.kind === "tool" || it.kind === "thought-line");
      const cardRows = st.progress.length ? st.progress : st.rest && !st.block.after ? st.idleStepRows : recent.slice(-LIVE_ROWS).reverse();
      this.status(st, st.block, motion, st.statusInfo);
      this.patchRows(st, cardRows, motion, !st.expanded);
      composer.setProgress(st.block.topRows, st.expanded, st.progress.length > 0);
    },

    sig(st, it) {
      if (it.kind === "progress") return JSON.stringify(it.step);
      if (it.kind === "phase") return `ph|${it.act}|${it.running ? "" : it.secs}`;
      const rowDone = Boolean(st.done || st.rest);
      return it.kind === "thought-line" ? `t|${it.text}` : `${rowDone ? 1 : 0}|${liveRowSig(it)}`;
    },

    fill(st, r, it) {
      r.dataset.sig = this.sig(st, it);
      if (it.kind === "progress") {
        r.className = `live-row progress-row ${["working", "completed", "cancelled"].includes(it.step.status) ? it.step.status : "pending"}`;
        r.innerHTML = progressRowHtml(it);
        return;
      }
      // Thinking rows inside the Steps card carry the lightbulb icon so all left icons align flush.
      r.className = "live-row";
      r.innerHTML = it.kind === "thought-line"
        ? `<span class="live-icon">${sym("lightbulb", 16)}</span><span class="live-thought-line">${esc(it.text)}</span>`
        : it.kind === "phase" ? phaseRowHtml(it) : liveRowHtml(it, Boolean(st.done || st.rest));
      r.classList.toggle("live-error", Boolean(it.error));
      r.classList.toggle("live-quiet", Boolean(it.quiet));
    },

    row(st, it) {
      const r = document.createElement("div");
      r.className = "live-row";
      r.dataset.id = it.id;
      st.rows.set(it.id, r);
      return r;
    },

    patchRows(st, shown, animate, collapsed) {
      const pane = st.el.querySelector(".live-pane");
      const area = st.el.querySelector(".live-area");
      const card = st.el.querySelector(".live-card");
      const keep = new Set(shown.map((it) => it.id));
      const opening = !collapsed && area.classList.contains("no-card");
      const motion = !opening && !st.progress.length && !pane.querySelector(".progress-row") && animate !== false && !reduceMotion.matches && !document.hidden;
      const hideCard = Boolean(collapsed);
      area.classList.toggle("collapsed", hideCard);
      card.inert = hideCard;
      card.style.setProperty("--shown-rows", Math.max(1, shown.length));
      const before = new Map();
      if (motion && !hideCard) for (const [id, r] of st.rows) before.set(id, r.getBoundingClientRect().top);
      const leaving = [];
      for (const [id, r] of st.rows) {
        if (keep.has(id)) continue;
        st.rows.delete(id);
        if (!motion || hideCard) { r.remove(); continue; }
        r.style.top = `${r.offsetTop}px`;
        r.classList.add("leaving");
        leaving.push(r);
      }
      const entering = [];
      shown.forEach((it, i) => {
        let r = st.rows.get(it.id);
        if (!r) { r = this.row(st, it); entering.push(r); }
        if (pane.children[i] !== r) pane.insertBefore(r, pane.children[i] || null);
        if (r.dataset.sig !== this.sig(st, it)) this.fill(st, r, it);
        const newest = i === 0 && !st.progress.length;
        r.classList.toggle("newest", newest);
      });
      area.classList.toggle("no-card", hideCard);
      if (st.progress.length) {
        pane.classList.remove("over");
        if (opening) card.scrollTop = 0;
        return;
      }
      const row = parseFloat(getComputedStyle(pane).getPropertyValue("--live-row")) || 26;
      const content = [...pane.children].reduce((h, r) => h + (r.classList.contains("leaving") ? 0 : (r.offsetHeight || row)), 0);
      const max = LIVE_ROWS * row;
      pane.classList.toggle("over", content > max + 1 || leaving.length > 0);
      if (!motion || hideCard) {
        if (!motion && !opening) {
          area.classList.add("still");
          void area.offsetHeight;
          area.classList.remove("still");
        }
        return;
      }
      const ease = { duration: 320, easing: "cubic-bezier(.2,.8,.2,1)" };
      const done = (r) => { r.remove(); pane.classList.toggle("over", [...pane.children].reduce((h, x) => h + x.offsetHeight, 0) > max + 1); };
      let shift = 0;
      const moves = [];
      for (const [id, r] of st.rows) {
        const from = before.get(id);
        if (from === undefined) continue;
        const dy = from - r.getBoundingClientRect().top;
        shift = Math.max(shift, -dy);
        if (Math.abs(dy) > 0.5) moves.push([r, dy]);
      }
      if (!shift) shift = entering.reduce((h, r) => h + r.offsetHeight, 0);
      for (const [r, dy] of moves) r.animate([{ transform: `translateY(${dy}px)` }, { transform: "none" }], ease);
      for (const r of leaving) {
        const a = r.animate([{ transform: "none", opacity: 1 }, { transform: `translateY(${shift}px)`, opacity: 0 }],
          Object.assign({ fill: "forwards" }, ease));
        a.onfinish = a.oncancel = () => done(r);
      }
      for (const r of entering) {
        r.animate([{ transform: `translateY(${-shift}px)`, opacity: 0 }, { transform: "none", opacity: 1 }], ease);
      }
    },
  };

  // The conversation's progress is its engine's latest checklist: one flat list of steps.
  function progressRows(progress) {
    return (progress?.groups || []).flatMap((g, gi) => (Array.isArray(g.steps) ? g.steps : [])
      .map(step => ({ kind: "progress", id: `p:${gi}:${step.id}`, step })));
  }

  // One mark for a step's state wherever steps are listed (a progress, update_steps' checklist):
  // every state fills the same 14px circle in a 16px box. Not started is a hollow circle, working a
  // ring filled as far as its figure goes or, with no figure, the system's spinner, done a filled
  // circle with a check, cancelled a circle with a bar.
  function statusGlyph(state, fraction) {
    const open = `<svg class="glyph ${state}" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">`;
    if (state === "completed") return `${open}<circle cx="8" cy="8" r="7" class="fill"/><path d="M4.9 8.2l2.1 2.1 4.1-4.5" fill="none" class="mark" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
    if (state === "failed") return `${open}<circle cx="8" cy="8" r="7" class="fill"/><path d="M8 4.6v4.2M8 11.3v.1" fill="none" class="mark" stroke-width="1.6" stroke-linecap="round"/></svg>`;
    if (state === "cancelled") return `${open}<circle cx="8" cy="8" r="6.25" fill="none" class="line" stroke-width="1.5"/><path d="M5.3 8h5.4" fill="none" class="line" stroke-width="1.5" stroke-linecap="round"/></svg>`;
    if (state === "working" && fraction !== null && fraction !== undefined) {
      const c = 2 * Math.PI * 5.9;
      return `${open}<circle cx="8" cy="8" r="5.9" fill="none" stroke-width="2.2" class="track"/>` +
        `<circle cx="8" cy="8" r="5.9" fill="none" stroke-width="2.2" stroke-linecap="round" class="arc" stroke-dasharray="${(c * Math.max(0.04, fraction)).toFixed(2)} ${c.toFixed(2)}" transform="rotate(-90 8 8)"/></svg>`;
    }
    if (state === "working") {
      return `<span class="glyph working" aria-hidden="true"><span class="spinner sm"></span></span>`;
    }
    return `${open}<circle cx="8" cy="8" r="6.25" fill="none" class="line" stroke-width="1.5"/></svg>`;
  }

  // A step's state mark and its title; an @id in the title is a link to that agent.
  function progressRowHtml({ step }) {
    const state = ["working", "completed", "cancelled"].includes(step.status) ? step.status : "pending";
    return `<span class="progress-marks">${statusGlyph(state, null)}</span><span class="progress-title">${agentTextHtml(step.title)}</span>`;
  }

  function liveRowSig(it) {
    const t = it.tool || {};
    return `${t.status}|${(t.act || []).join("/")}|${t.detail || ""}|${t.secs || ""}|${t.doing || ""}|${t.done || ""}`;
  }

  function metaClock(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const now = new Date();
    const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    if (d.toDateString() === now.toDateString()) return hm;
    const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    return `${months[d.getMonth()]} ${d.getDate()} ${hm}`;
  }


  // ---- Keyed Transcript Reconciliation --------------------------------------

  function ensureTranscriptShell() {
    if (transcriptEl && root.contains(transcriptEl)) return;
    blockNodes.clear();
    root.innerHTML = `<div class="transcript">` +
      `<div class="earlier-wrap" data-slot="earlier" hidden>` +
      `<button class="earlier-btn" type="button" data-load-older="1">Earlier messages</button>` +
      `<span class="earlier-wait waits" aria-hidden="true"><span class="spinner"></span></span></div>` +
      `<div class="transcript-blocks" data-slot="blocks" style="display:flex;flex-direction:column;gap:8px"></div>` +
      `<div data-slot="question" hidden></div>` +
      `</div>`;
    transcriptEl = root.querySelector(".transcript");
  }

  function renderChat(opts) {
    const forceScrollBottom = Boolean(opts && opts.forceScrollBottom);
    const preservePrepend = Boolean(opts && opts.preservePrepend);
    const noAnimate = Boolean(opts && opts.noAnimate);

    if (appState.error && appState.itemsOrder.length === 0) {
      if (fromPlaceholder) {
        fromPlaceholder = false;
        arrive();
      }
      transcriptEl = null;
      blockNodes.clear();
      clearPendingTray();
      hideChatNav();
      composer.syncHeight();
      root.innerHTML = `<div class="empty-state">${sym("sync", 28)}` +
        `<div class="empty-title">Couldn't load</div>` +
        `<div class="empty-detail">${esc(appState.error)}</div>` +
        `<button class="empty-retry" type="button" data-retry-load="1">Retry</button></div>`;
      return;
    }

    if (appState.loading && appState.itemsOrder.length === 0) {
      transcriptEl = null;
      blockNodes.clear();
      clearPendingTray();
      hideChatNav();
      composer.syncHeight();
      root.innerHTML = `<div class="empty-state"><span class="spinner"></span></div>`;
      fromPlaceholder = true;
      return;
    }
    if (fromPlaceholder) {
      fromPlaceholder = false;
      queueMicrotask(() => { if (appState.screen === "chat") arrive(); });
    }

    const wasSticky = forceScrollBottom || stickToBottom;
    // The pinned block keeps its place through this render (see holdPin); blocks above the first one
    // on screen change without animating, since nobody sees them.
    if (!loopRaf) pinBlock();
    if (preservePrepend) unpinFirstBlock();
    if (!reduceMotion.matches) floorTotal = Math.max(floorTotal, contentHeight());
    const onScreen = firstVisibleBlock();
    inRenderChat = true;
    try {

    ensureTranscriptShell();
    // New blocks fade in only on incremental patches, never on a fresh transcript, older-page
    // prepend, or same-session full snapshot resync.
    const rawAnimate = blockNodes.size > 0 && !preservePrepend && !forceScrollBottom && !noAnimate;

    const parts = partitionItems(appState.itemsOrder);
    const pendingItems = parts.pendingItems;
    const transcriptItems = holdOlder(parts.transcriptItems, preservePrepend, forceScrollBottom);
    if (renderPendingTray(pendingItems, rawAnimate)) {
      composer.syncHeight();
    }

    syncEarlier();

    const blocksSlot = transcriptEl.querySelector("[data-slot='blocks']");
    syncStop();
    const blocks = buildBlocks(transcriptItems, appState.working, trackSend(appState.itemsOrder));
    const previous = lastBlocks;
    lastBlocks = blocks;
    composer.setCanContinue(latestTurnFailed(blocks));
    const nextTailKey = transcriptTailKey(blocks);
    if (rawAnimate && !stickToBottom && distanceFromBottom() > 80 && nextTailKey && nextTailKey !== lastTailKey) {
      backBottomUnread = true;
    }
    lastTailKey = nextTailKey;

    const keepIds = new Set();
    // A block whose id changes but whose content doesn't (a sent message once stored, live text
    // once saved) keeps its element instead of disappearing and coming back.
    const nextIds = new Set(blocks.map((b) => b.id));
    for (const [id, entry] of blockNodes.entries()) {
      if (entry.kept && nextIds.has(id)) {
        entry.kept = false;
        entry.el.classList.remove("kept");
      }
    }
    const orphans = new Map();
    // A board card or collapsed failure under a new id keeps its element when it shares an item:
    // the window moving on drops a block's first items.
    const sharedByItem = new Map();
    for (const [id, entry] of blockNodes.entries()) {
      if (nextIds.has(id) || entry.kept) continue;
      if (entry.key && !orphans.has(entry.key)) orphans.set(entry.key, id);
      const kind = id.startsWith("b:") ? "board" : entry.el.dataset.blockType === "failure" ? "failure" : "";
      if (kind) {
        for (const itemId of entry.itemIds || []) sharedByItem.set(`${kind}:${itemId}`, id);
      }
    }
    // Remap renamed ids before walking the DOM cursor so in-place reused nodes keep their exact
    // sibling position without calling insertBefore() (which restarts WebKit CSS animations).
    for (let i = 0; i < blocks.length; i += 1) {
      const block = blocks[i];
      if (blockNodes.has(block.id)) continue;
      const key = blockKey(block);
      const orphanKey = key ? (orphans.has(key) ? key : similarAgentOrphan(key, orphans)) : null;
      let oldId = orphanKey ? orphans.get(orphanKey) : null;
      if (orphanKey) orphans.delete(orphanKey);
      if (!oldId && (block.type === "board" || block.type === "failure") && block.items && block.items.length) {
        for (const it of block.items) {
          const hit = sharedByItem.get(`${block.type}:${it.id}`);
          if (hit) { oldId = hit; break; }
        }
        if (oldId) {
          for (const [k, v] of sharedByItem) if (v === oldId) sharedByItem.delete(k);
        }
      }
      if (oldId && blockNodes.has(oldId)) {
        const entry = blockNodes.get(oldId);
        blockNodes.delete(oldId);
        blockNodes.set(block.id, entry);
        entry.el.dataset.blockId = block.id;
      }
    }
    let enteringCount = 0;
    for (let i = 0; i < blocks.length; i += 1) {
      if (!blockNodes.has(blocks[i].id)) enteringCount += 1;
    }
    let leavingCount = 0;
    for (const [id, entry] of blockNodes.entries()) {
      if (!nextIds.has(id) && !entry.kept && !(rawAnimate && keptAtTop(entry.el))) {
        leavingCount += 1;
      }
    }
    // Bulk snapshot/replay replacements must settle in place instead of fading the transcript out and in.
    const animate = rawAnimate && leavingCount < 3 && enteringCount < 4;
    // Finishing a turn can retire many rows at once, including hidden meta
    // blocks. This is a single fold, even above the bulk replacement limit.
    const fold = new Set();
    // A refresh of this same chat can also deliver the finish. A fresh
    // transcript, older-page load or a row evicted by pagination cannot.
    if (!forceScrollBottom && !preservePrepend && !reduceMotion.matches && !document.hidden && leavingCount) {
      for (const b of previous) {
        if (b.type !== "agent" || nextIds.has(b.id) || !blockNodes.has(b.id)) continue;
        const saved = appState.itemsMap.get(b.id);
        if (saved?.kind === "commentary" || (!appState.working && b.item.live && !saved)) fold.add(b.id);
      }
      if (fold.size) {
        for (const b of previous) {
          if (b.type === "source" && !nextIds.has(b.id) && appState.itemsMap.has(b.id)) fold.add(b.id);
        }
      }
    }
    // Blocks on their way out stay where they are while the others are placed, so a dropped block
    // at the top is still at the top when it is time to decide whether it stays.
    const skipStale = (el) => {
      el = skipLeaving(el);
      while (el && !nextIds.has(el.dataset.blockId)) el = skipLeaving(el.nextElementSibling);
      return el;
    };
    let cursor = skipStale(blocksSlot.firstElementChild);
    const grown = [];
    const newUserTexts = [];
    let replacing = null; // the text block that takes the work area's place in this render

    // The time of the latest message so far: what a time stamp measures the pause from. A turn's
    // meta block (its tool steps) is not a message.
    let lastTs = 0;
    let prevVisibleType = "";
    for (let i = 0; i < blocks.length; i += 1) {
      const block = blocks[i];
      const since = lastTs || null;
      const afterSource = prevVisibleType === "source";
      if (block.type !== "meta" && block.type !== "live") {
        for (const it of block.items || []) if (it.ts > lastTs) lastTs = it.ts;
        prevVisibleType = block.type;
      }
      const ctx = { isLast: i === blocks.length - 1, since, afterSource };
      const sig = blockSignature(block, ctx);
      keepIds.add(block.id);

      const key = blockKey(block);
      let entry = blockNodes.get(block.id);
      const text = block.type === "agent" ? block.item.text || "" : null;
      const sepHtml = text !== null ? agentPrefixHtml(block.item.ts, since, afterSource) : "";
      if (!entry) {
        const el = document.createElement("div");
        el.dataset.blockId = block.id;
        entry = { el, sig, key };
        if (text !== null && block.item.live && animate) streamText(entry, text, true, 0, sepHtml);
        else el.innerHTML = renderBlockHtml(block, ctx);
        entry.textLength = text === null ? 0 : text.length;
        const fromAnswer = block.type === "asked" && answered && answered.steps.has(block.id) ? takeAnswered() : 0;
        if (fromAnswer && animate) {
          grown.push([el, fromAnswer]);
        } else if (animate) {
          if (!reduceMotion.matches && !document.hidden) {
            if (block.type === "user") {
              el.className = "user-in";
              setTimeout(() => el.classList.remove("user-in"), 360);
            } else {
              el.className = "fade-in";
              setTimeout(() => el.classList.remove("fade-in"), 320);
            }
          }
          // The turn's first text taking the work area's place appears where the area was, with no
          // growing: the area fades out over it (below), its room held by the spacer.
          // When the card stays, resting under the text, the text appears without growing too: only
          // the card eases to its resting size.
          const handoff = text !== null && block.item.live && !reduceMotion.matches && blockNodes.has("live");
          const liveNext = handoff && blocks.find((b) => b.type === "live");
          if (handoff && !liveNext) replacing = el;
          else if (!(liveNext && liveNext.rest)) grown.push([el, 0]);
        }
        blockNodes.set(block.id, entry);
      } else {
        // Only animationend (or its fallback timer) retires a running fade.
        // Another stream patch may arrive just one frame into the entrance.
        if (entry.sig !== sig) {
          if (entry.el.classList.contains("user-in")) entry.el.classList.remove("user-in");
          if (text !== null && (entry.stream || (block.item.live && animate))) {
            if (!animate && !block.item.live) {
              streams.delete(entry);
              delete entry.stream;
              entry.el.innerHTML = renderBlockHtml(block, ctx);
            } else {
              // Text that was already on screen stays as it is; only what follows it streams in.
              streamText(entry, text, Boolean(block.item.live), entry.stream ? null : entry.textLength, sepHtml);
            }
          } else if (animate && text === null && entry.el.isConnected) {
            // A block that changes height (thinking replaced by a tool step) eases to its new height.
            const from = entry.el.offsetHeight;
            preserveFloor(from);
            entry.el.innerHTML = renderBlockHtml(block, ctx);
            grown.push([entry.el, from]);
          } else {
            if (text === null && entry.el.isConnected) preserveFloor(entry.el.offsetHeight);
            entry.el.innerHTML = renderBlockHtml(block, ctx);
          }
          entry.textLength = text === null ? 0 : text.length;
          entry.sig = sig;
          entry.key = key;
        }
      }

      entry.itemIds = (block.items || []).map((it) => it.id);
      entry.el.dataset.blockType = block.type;
      entry.el.classList.toggle("meta-host", block.type === "meta");
      if (entry.el !== cursor) {
        blocksSlot.insertBefore(entry.el, cursor);
      } else {
        cursor = skipStale(cursor.nextElementSibling);
      }
      if (block.type === "live") liveArea.update(entry.el, block, animate);
      if (block.type === "user") watchUserClamp(entry.el, newUserTexts);
    }
    // Before anything measures the new blocks' heights (growHeight below), so a long message grows
    // in already folded.
    syncUserClamps(newUserTexts);

    const folding = [];

    for (const [id, entry] of blockNodes.entries()) {
      if (keepIds.has(id)) continue;
      // The app shows the last 80 items, so each new item drops the oldest. Taking that block out
      // shortened the page above the reader: on iOS the scroll view then sat past its end until the
      // page was pulled back, an instant jump on every new message. A dropped block at the top
      // stays where it is (it is still a real, older message) until older messages load or the
      // chat changes.
      if (!fold.has(id) && !preservePrepend && (entry.kept || (animate && keptAtTop(entry.el)))) {
        entry.kept = true;
        entry.el.classList.add("kept");
        continue;
      }
      blockNodes.delete(id);
      if (fold.has(id)) {
        streams.delete(entry);
        folding.push(entry.el);
        continue;
      }
      if (id === "live") {
        // The work area gives way to the text taking its place (its room kept by the spacer), so
        // that text starts where the area was.
        liveArea.cleanup(entry.el);
        if (replacing && !preservePrepend && entry.el.isConnected) {
          crossfadeOut(entry.el);
          continue;
        }
        if (entry.el.parentNode === blocksSlot) blocksSlot.appendChild(entry.el);
      }
      leave(entry.el, animate && !preservePrepend && !anchorAbove(entry.el, onScreen));
    }
    if (folding.length) foldCommentary(folding);
    for (const [el, from] of grown) growHeight(el, from, true);
    hydrateRichContent(blocksSlot);
    if (window.Bloub && window.Bloub.wake) window.Bloub.wake();

    // Question card
    const qSlot = transcriptEl.querySelector("[data-slot='question']");
    if (appState.question && !(answered && answered.done && answered.id === appState.question.id)) {
      const q = appState.question;
      qSlot.hidden = false;
      if (qSlot.dataset.qid !== q.id || qSlot.dataset.answered) {
        delete qSlot.dataset.answered;
        qSlot.dataset.qid = q.id;
        qSlot.innerHTML = renderQuestionHtml(q);
      }
    } else if (!appState.question && answered && !answered.done && qSlot.dataset.qid === answered.id) {
      if (!qSlot.dataset.answered) {
        qSlot.dataset.answered = "1";
        qSlot.innerHTML = answered.html;
      }
    } else {
      if (!qSlot.hidden && qSlot.offsetHeight > 0) preserveFloor(qSlot.offsetHeight);
      delete qSlot.dataset.answered;
      qSlot.hidden = true;
      qSlot.innerHTML = "";
      delete qSlot.dataset.qid;
    }

    if (wasSticky && !animate && !folding.length && !(preservePrepend && !forceScrollBottom)) {
      scrollToBottom(false);
    } else {
      // Older messages loaded above, a turn folding, a block leaving above: the pinned block stays put.
      stabilize();
      followBottom(300);
    }
    fillOlder();
    syncBackBottom();
    } finally {
      inRenderChat = false;
    }
  }

  // Earlier messages load by themselves (app-bugs#130): while the transcript is shorter than two
  // screens (folds and hidden events can make a page of items look like almost nothing), and when the
  // reader scrolls up to within a screen of its top. One request at a time, until the first item
  // changes; at most 12 in a row without the reader scrolling. A request that brings nothing in 8 s
  // stops them, and the slot at the top shows the Earlier messages button instead of the spinner
  // (which itself only shows after 1 s, DESIGN.md "Placeholders wait"). The slot keeps one height
  // whichever it shows, so nothing above the reader moves when it changes.
  function resetOlderFill(sessionId) {
    clearTimeout(olderTimeoutTimer);
    olderTimeoutTimer = 0;
    clearTimeout(olderRetryTimer);
    olderRetryTimer = 0;
    olderFill = { session: sessionId, waitingFor: undefined, since: 0, pages: 0, retries: 0, retryAfter: 0 };
  }
  function expireOlderWait(now) {
    if (olderFill.session !== appState.sessionId || olderFill.waitingFor === undefined) return false;
    if (now - olderFill.since < OLDER_TIMEOUT_MS) return false;
    clearTimeout(olderTimeoutTimer);
    olderTimeoutTimer = 0;
    olderFill.waitingFor = undefined;
    olderFill.retries += 1;
    if (olderFill.retries <= OLDER_MAX_RETRIES) {
      const sid = olderFill.session;
      const delay = olderFill.retries * OLDER_RETRY_BASE_MS;
      olderFill.retryAfter = now + delay;
      clearTimeout(olderRetryTimer);
      olderRetryTimer = setTimeout(() => {
        olderRetryTimer = 0;
        if (olderFill.session === sid) olderFill.retryAfter = 0;
        fillOlder();
      }, delay);
    } else {
      olderFill.retryAfter = Infinity;
    }
    return true;
  }
  function fillingOlder() {
    return olderFill.session === appState.sessionId && olderFill.waitingFor !== undefined && Date.now() - olderFill.since < OLDER_TIMEOUT_MS;
  }
  function olderNearTop() {
    return !stickToBottom && window.scrollY <= Math.max(600, window.innerHeight);
  }
  function requestOlder() {
    clearTimeout(olderRetryTimer);
    olderRetryTimer = 0;
    olderFill.session = appState.sessionId;
    olderFill.waitingFor = appState.itemsOrder[0] ? appState.itemsOrder[0].id : null;
    olderFill.since = Date.now();
    olderFill.retryAfter = 0;
    olderFill.pages += 1;
    postToSwift({ action: "loadOlder", sessionId: appState.sessionId });
    clearTimeout(olderTimeoutTimer);
    olderTimeoutTimer = setTimeout(() => {
      olderTimeoutTimer = 0;
      expireOlderWait(Date.now());
      syncEarlier();
    }, OLDER_TIMEOUT_MS + 50);
    syncEarlier();
  }
  function fillOlder() {
    if (appState.screen !== "chat" || !transcriptEl) return;
    if (olderFill.session !== appState.sessionId) resetOlderFill(appState.sessionId);
    const first = appState.itemsOrder[0] ? appState.itemsOrder[0].id : null;
    if (olderFill.waitingFor !== undefined && olderFill.waitingFor !== first) {
      clearTimeout(olderTimeoutTimer);
      olderTimeoutTimer = 0;
      clearTimeout(olderRetryTimer);
      olderRetryTimer = 0;
      olderFill.waitingFor = undefined;
      olderFill.retries = 0;
      olderFill.retryAfter = 0;
    }
    const now = Date.now();
    if (olderFill.waitingFor !== undefined && now - olderFill.since >= OLDER_TIMEOUT_MS) {
      expireOlderWait(now);
    }
    const short = document.documentElement.scrollHeight < window.innerHeight * 2;
    if (appState.hasOlder && !olderHold && olderFill.waitingFor === undefined && olderFill.pages < 12 &&
        olderFill.retries <= OLDER_MAX_RETRIES && now >= olderFill.retryAfter &&
        (short || olderNearTop())) {
      requestOlder();
    }
    syncEarlier();
  }
  function syncEarlier() {
    const slot = transcriptEl && transcriptEl.querySelector("[data-slot='earlier']");
    if (!slot) return;
    slot.hidden = !appState.hasOlder;
    const state = fillingOlder() || olderHold ? "load" : "button";
    if (slot.dataset.state !== state) slot.dataset.state = state;
  }
  // Older items never go in above the reader while the page still moves under the finger or its
  // momentum: nothing may write the scroll position then (see "Scroll position"), so the block on
  // screen could not be kept in place and would jump down by everything added. They wait, off
  // screen, until the page has settled, and then go in with the pinned block held in the same frame.
  function holdOlder(items, prepend, fresh) {
    if (fresh) olderHold = null;
    else if (!olderHold && prepend && renderedFirst && settling(performance.now())) olderHold = renderedFirst;
    if (olderHold) {
      const at = items.findIndex((it) => it.id === olderHold);
      if (at > 0) {
        items = items.slice(at);
        if (!olderHoldTimer) olderHoldTimer = setTimeout(releaseOlder, 80);
      } else {
        olderHold = null;
      }
    }
    renderedFirst = items[0] ? items[0].id : null;
    return items;
  }
  function releaseOlder() {
    olderHoldTimer = 0;
    if (!olderHold) return;
    if (appState.screen !== "chat") { olderHold = null; return; }
    if (settling(performance.now())) { olderHoldTimer = setTimeout(releaseOlder, 80); return; }
    olderHold = null;
    renderChat({ preservePrepend: true, noAnimate: true });
  }

  // What a block shows, for recognizing the same message under a new id.
  function blockKey(block) {
    // A turn's time line is named by the message that opened the turn; when that message drops out
    // of the window the line keeps its element under the turn's own first item.
    if (block.type === "meta") return `m:${block.from}`;
    const it = block.item;
    if (!it) return null;
    // Whitespace and media URLs differ between a live copy and the saved one; the words don't.
    if (block.type === "user") return `u:${squash(it.text)}|${(it.media || []).length}`;
    if (block.type === "agent") return `a:${squash(it.text)}`;
    if (block.type === "inbox") return `i:${it.sender || ""}|${it.text || ""}`;
    if (block.type === "failure") return `f:${squash(it.text)}`;
    return null;
  }

  // Older messages were loaded above only when the old first item is still there, now further down.
  // The app shows the last 80 items, so each new item at the bottom also drops the first one: that
  // window moving forward is an ordinary update, not a prepend (which renders without animation and
  // scrolls by the height added above).
  function olderAbove(prevFirst, nextFirst) {
    return Boolean(prevFirst && nextFirst && prevFirst !== nextFirst && appState.itemsMap.has(prevFirst));
  }

  function squash(text) {
    return String(text || "").replace(/\s+/g, " ").trim();
  }

  // An orphaned agent block whose text the new one continues (or that continues the new one):
  // the saved answer can differ from the streamed one in its last characters.
  function similarAgentOrphan(key, orphans) {
    if (!key.startsWith("a:")) return null;
    const text = key.slice(2);
    for (const [k, id] of orphans) {
      if (!k.startsWith("a:")) continue;
      const other = k.slice(2);
      const n = Math.min(text.length, other.length, 120);
      if (n >= 12 && text.slice(0, n) === other.slice(0, n)) return k;
    }
    return null;
  }

  function skipLeaving(el) {
    while (el && (el.classList.contains("leaving") || el.classList.contains("kept"))) el = el.nextElementSibling;
    return el;
  }

  // A dropped block can stay only above the screen with nothing but other kept blocks above it.
  function keptAtTop(el) {
    if (!el.isConnected || el.getBoundingClientRect().bottom > 0) return false;
    for (let p = el.previousElementSibling; p; p = p.previousElementSibling) {
      if (!p.classList.contains("kept")) return false;
    }
    return true;
  }

  function visiblePinAnchors(fromBottom) {
    if (!transcriptEl) return [];
    const slot = transcriptEl.querySelector("[data-slot='blocks']");
    if (!slot) return [];
    const out = [];
    if (fromBottom) {
      for (let el = slot.lastElementChild; el && out.length < 6; el = el.previousElementSibling) {
        // A turn's meta block, turn-source line and the agent's card are not what is being read:
        // the text above them is (and an orphan source line collapses when a silent turn ends).
        if (el.classList.contains("leaving") || el.classList.contains("kept") || el.classList.contains("meta-host") ||
            el.dataset.blockId === "live" || el.dataset.blockType === "source") continue;
        if (el.getBoundingClientRect().top < window.innerHeight) out.push(el);
      }
    } else {
      for (const el of slot.children) {
        if (out.length >= 6) break;
        if (el.classList.contains("leaving") || el.classList.contains("kept") || el.classList.contains("meta-host")) continue;
        if (el.getBoundingClientRect().bottom > 0) out.push(el);
      }
    }
    return out;
  }

  // Older items going in above take the date line (and the time over the user's bubble) from the old
  // first block, so its top moves by that much against everything under it: kept in place it threw
  // the text being read 39 px up (measured, iPhone width). The block under it is kept instead.
  function unpinFirstBlock() {
    if (!pin || pin.anchors.length < 2) return;
    const slot = transcriptEl && transcriptEl.querySelector("[data-slot='blocks']");
    let top = slot && slot.firstElementChild;
    while (top && (top.classList.contains("leaving") || top.classList.contains("kept") || top.classList.contains("meta-host"))) top = top.nextElementSibling;
    if (top && pin.anchors[0].el === top) pin.anchors.shift();
  }

  function firstVisibleBlock() {
    return visiblePinAnchors(false)[0] || null;
  }

  // True when el sits above the anchor block, where an animated collapse would move what is read.
  function anchorAbove(el, anchor) {
    return Boolean(anchor && (el.compareDocumentPosition(anchor) & Node.DOCUMENT_POSITION_FOLLOWING));
  }

  // Keep the rows in flow. The scroll loop pins the answer (or the first
  // visible history row) as the height and inter-row gaps shrink together.
  function foldCommentary(rows) {
    // Include the first gap even on a silent wake above the resting avatar.
    const gap = parseFloat(getComputedStyle(rows[0].parentNode).rowGap) || 0;
    const sizes = rows.map((el) => [el, el.getBoundingClientRect().height, el.nextElementSibling ? gap : 0]);
    const joins = [];
    for (const [el, height, after] of sizes) {
      el.inert = true;
      el.classList.remove("fade-in");
      for (const a of el.getAnimations()) a.cancel();
      el.style.setProperty("--fold-height", `${height}px`);
      el.style.setProperty("--fold-gap", `${-after}px`);
      el.classList.add("leaving", "folding");
    }
    const answer = stickToBottom && visiblePinAnchors(true)[0];
    const fixed = answer && answer.dataset.blockType === "agent" && { el: answer, top: answer.getBoundingClientRect().top };
    foldAnchor = fixed;
    // When the fold brings a Steer next to the previous user bubble,
    // close their extra spacing now, not in a jump on the last frame.
    for (const el of rows) {
      const prev = el.previousElementSibling;
      if (prev?.dataset.blockType !== "user") continue;
      const next = skipLeaving(el);
      if (next?.querySelector(":scope > .block-user:not(.with-time)")) {
        prev.classList.add("joins-next");
        next.classList.add("joins-prev");
        joins.push(prev, next);
      }
    }
    Promise.allSettled(rows.flatMap((el) => el.getAnimations().map((a) => a.finished))).then(() => {
      if (foldAnchor === fixed) foldAnchor = null;
      if (!rows[0].isConnected) return;
      for (const el of rows) el.remove();
      for (const el of joins) el.classList.remove("joins-next", "joins-prev");
      stabilize();
    });
    followBottom(300);
  }

  // A removed block fades out and folds its height away, so nothing below it jumps.
  function leave(el, animated) {
    if (!animated || !el.isConnected || reduceMotion.matches) {
      if (el.isConnected) preserveFloor(el.offsetHeight + gapAbove(el));
      el.remove();
      return;
    }
    // At the bottom of a scrolled chat, shrinking an in-flow block via CSS height transition dips
    // scrollHeight between JS ticks and WebKit clamps scrollY. Hand its room to the spacer first
    // and fade it out of flow so scrollHeight never shrinks by a pixel.
    if (stickToBottom && appState.screen === "chat") {
      crossfadeOut(el);
      return;
    }
    el.classList.remove("fade-in", "user-in");
    el.classList.add("leaving");
    el.style.height = `${el.offsetHeight}px`;
    el.getBoundingClientRect();
    // All of it goes, padding and the gap above it too: what was left snapped away on removal.
    el.style.height = "0px";
    el.style.paddingTop = el.style.paddingBottom = "0px";
    el.style.borderTopWidth = el.style.borderBottomWidth = "0px";
    el.style.marginTop = `${-gapAbove(el)}px`;
    el.style.opacity = "0";
    setTimeout(() => {
      if (el.isConnected) preserveFloor(el.offsetHeight + gapAbove(el));
      el.remove();
      if (appState.screen === "chat") stabilize();
    }, 260);
    followBottom(300);
  }

  // The work area giving way to the turn's text: it leaves the flow and fades out in place, laid
  // over the text that starts where it was, so nothing folds or moves; the text fades in under it.
  function crossfadeOut(el) {
    // Its room goes to the spacer first, so the page is never shorter for a layout (WebKit would
    // pull the scroll position back to the shorter page's end).
    const top = el.offsetTop; // where it is, and where the text (after it) moves up to
    floorTotal = Math.max(floorTotal, contentHeight());
    if (stickToBottom && appState.screen === "chat") setFloor(floorHeight() + el.offsetHeight + gapAbove(el));
    el.classList.remove("fade-in", "user-in");
    el.classList.add("leaving");
    el.style.position = "absolute";
    el.style.left = "0";
    el.style.right = "0";
    el.style.top = `${top}px`;
    el.style.zIndex = "1";
    holdFloor(performance.now());
    const a = el.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(-6px)" }],
      { duration: 240, easing: "cubic-bezier(.4, 0, .2, 1)", fill: "forwards" });
    a.onfinish = a.oncancel = () => el.remove();
    followBottom(300);
  }

  // A block that appears or changes size grows from its old height (0 when new) to the new one,
  // so content never jumps by a whole block. Its gap above grows with it.
  function gapAbove(el) {
    return el.previousElementSibling && el.parentNode ? parseFloat(getComputedStyle(el.parentNode).rowGap) || 0 : 0;
  }
  function growHeight(el, from, inGap) {
    if (reduceMotion.matches || !el.isConnected) return;
    const to = el.offsetHeight;
    if (Math.abs(to - from) < 2) return;
    let frames = [{ height: `${from}px` }, { height: `${to}px` }];
    if (from === 0) {
      // From nothing at all: no padding, and the gap above it closed.
      const cs = getComputedStyle(el);
      const gap = inGap ? gapAbove(el) : 0;
      frames = [
        { height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: `${-gap}px` },
        { height: `${to}px`, paddingTop: cs.paddingTop, paddingBottom: cs.paddingBottom, marginTop: "0px" },
      ];
    }
    for (const frame of frames) frame.overflow = "hidden";
    const a = el.animate(frames, { duration: !inGap ? TEXT_FADE_MS : from === 0 ? 260 : 220, easing: "cubic-bezier(.2, .8, .2, 1)" });
    followBottom(300);
    return a;
  }

  // ---- Streaming text --------------------------------------------------------
  // the runner pushes live text every 125 ms, so it arrives in bursts. A pacer releases it at a steady
  // rate (at least 35 characters a second, catching up on a backlog within about 0.28 s), only the
  // top-level Markdown block that changed is rebuilt, and new characters fade in. Each character
  // keeps the time it first showed, so a rebuilt block carries on its fade instead of restarting it.
  const TEXT_FADE_MS = 220;
  const streams = new Set();
  let streamRaf = 0;
  let streamLast = 0;
  const graphemes = window.Intl && Intl.Segmenter ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null;

  function splitChars(str) {
    if (graphemes && /[\u0300-\u036f\u200d\ufe0f\ud800-\udfff]/.test(str)) return Array.from(graphemes.segment(str), (g) => g.segment);
    return Array.from(str);
  }

  // What can be shown of text cut off mid-stream: a last line that is only the start of some
  // syntax waits, a table waits for its divider row, and unclosed ** or ` on the last line are
  // closed, so what is on screen only ever grows and a block never changes kind under the reader.
  function streamSafe(text) {
    const nl = text.lastIndexOf("\n");
    let last = text.slice(nl + 1);
    let body = text.slice(0, nl + 1);
    if (/^\s*(#{1,6}|[-*+_]+|\d+[.)]?|`{1,2}|~{1,2}|>|(`{3,}|~{3,}).*|\$|\\)\s*$/.test(last)) last = "";
    if (/^\s*<agent-embed\b/i.test(last) && !/(\/>|<\/agent-embed>)\s*$/i.test(last)) last = "";
    body += last;
    const mathAt = openMathLine(body);
    if (mathAt >= 0) return body.split("\n").slice(0, mathAt).join("\n");
    const lines = body.split("\n");
    const open = !body.endsWith("\n");
    const end = open ? lines.length : lines.length - 1;
    let k = end;
    while (k > 0 && lines[k - 1].trim().startsWith("|")) k -= 1;
    if (end > k && end - k - (open ? 1 : 0) < 2) {
      body = lines.slice(0, k).join("\n") + (k > 0 ? "\n" : "");
      last = "";
    }
    if (!last) return body;
    const fences = lines.filter((l) => /^\s*(`{3,}|~{3,})/.test(l)).length;
    if (fences % 2) return body;
    // An opener with nothing after it yet waits; one with text after it is closed for now. A
    // formula waits whole until it closes, so its TeX never shows as text first.
    let tail = last.replace(/(^|[^*])\*$/, "$1");
    // A "$" before a digit is a price, unless a TeX command follows in the same word ($9.6\text{e-}3$).
    const math = /\$\$|\\\[|\\\(|(?<!\\)\$(?=[^\s\d$]|\d[^\s$]*\\)/g;
    const done = tail.replace(/\$\$.+?\$\$|\\\[.+?\\\]|\\\(.+?\\\)|\\\$|\$(?=\S)(?:\\.|[^$\\])*?[^\s\\]\$(?!\d)/g, (m) => "\u0001".repeat(m.length));
    const opener = math.exec(done);
    if (openMathLine(body.slice(0, body.length - last.length)) < 0) {
      if (opener) tail = tail.slice(0, opener.index);
      else if (/[$\\]$/.test(done)) tail = tail.replace(/(\$+|\\)$/, "");
    }
    if (((tail.match(/`/g) || []).length) % 2) tail = tail.endsWith("`") ? tail.slice(0, -1) : `${tail}\``;
    if (((tail.match(/\*\*/g) || []).length) % 2) {
      // Closed after its last non-space character: "**每 **" is not bold, so its asterisks showed
      // until the next character made it bold and they went (the shown text shrank).
      const at = tail.lastIndexOf("**");
      tail = /^\s*$/.test(tail.slice(at + 2)) ? tail.slice(0, at) : `${tail.replace(/\s+$/, "")}**`;
    }
    return body.slice(0, body.length - last.length) + tail;
  }

  // The line where a displayed formula ($$ or \[ on its own line) opens and has not closed yet, or -1.
  function openMathLine(text) {
    const lines = text.split("\n");
    let fence = false;
    let at = -1;
    for (let i = 0; i < lines.length; i += 1) {
      const t = lines[i].trim();
      if (at < 0 && /^(`{3,}|~{3,})/.test(t)) { fence = !fence; continue; }
      if (fence) continue;
      if (at >= 0) {
        if (t.endsWith(lines[at].trim().startsWith("$$") ? "$$" : "\\]")) at = -1;
      } else if (/^(\$\$|\\\[)/.test(t)) {
        const close = t.startsWith("$$") ? "$$" : "\\]";
        const rest = t.slice(2);
        if (!rest.endsWith(close) && !rest.includes(close)) at = i;
      }
    }
    return at;
  }

  // entry: a transcript block. shownFrom: how much of the text is already on screen (null: keep the
  // stream's own position).
  function streamText(entry, text, live, shownFrom, sepHtml = "") {
    let s = entry.stream;
    if (!s) {
      entry.el.innerHTML = `${sepHtml}<div class="agent-body md"></div>`;
      s = entry.stream = { entry, body: entry.el.querySelector(".agent-body"), text: "", shown: Math.min(shownFrom || 0, text.length), painted: -1, parts: [], ts: [], initial: shownFrom > 0 };
      // A run that has faded in goes back to plain text at once: every running opacity animation on
      // an inline span is its own compositing layer in WebKit.
      s.body.addEventListener("animationend", (e) => {
        const t = e.target;
        if (t.classList && t.classList.contains("text-in") && t.parentNode) t.replaceWith(t.textContent);
      });
    }
    // A different text (not a continuation) keeps what it shares with the old one.
    if (!text.startsWith(s.text.slice(0, Math.floor(s.shown)))) {
      let i = 0;
      while (i < s.shown && text[i] === s.text[i]) i += 1;
      s.shown = i;
    }
    s.text = text;
    s.live = live;
    paintStream(s);
    if (s.shown < text.length) {
      streams.add(entry);
      if (!streamRaf) {
        streamLast = performance.now();
        streamRaf = requestAnimationFrame(streamStep);
      }
    } else if (!live) {
      streams.delete(entry);
      setTimeout(() => settleStream(s), TEXT_FADE_MS + 40);
    }
  }

  function streamStep(now) {
    streamRaf = 0;
    // On the clock, not per frame: with 100 ms frames (a busy Mac) the text came in at half speed and
    // the reasoning card had collapsed before the reply's first words were there. A stall longer than
    // 250 ms is not caught up at once.
    const dt = Math.min(250, Math.max(0, now - streamLast));
    streamLast = now;
    let grew = false;
    const follow = stickToBottom && appState.screen === "chat";
    const before = follow ? contentHeight() : 0;
    for (const entry of streams) {
      const s = entry.stream;
      const backlog = s.text.length - s.shown;
      if (!entry.el.isConnected || backlog <= 0) { streams.delete(entry); continue; }
      s.shown = Math.min(s.text.length, s.shown + Math.max(35, backlog / 0.28) * dt / 1000);
      if (Math.floor(s.shown) !== s.painted) {
        // Open space for each new line at the same pace as the text fades in.
        // Measure the natural body inside the animated block, so another line
        // can retarget an unfinished expansion from its presentation height.
        const ease = follow && !reduceMotion.matches && !document.hidden && !settling(now);
        const height = ease ? s.body.offsetHeight : 0;
        const from = ease ? entry.el.offsetHeight : 0;
        paintStream(s);
        // A late first frame may already contain several lines. The first
        // replaces the status in place, only the extra lines need to expand.
        const firstLine = ease && !height ? parseFloat(getComputedStyle(s.body).lineHeight) : 0;
        if (ease && s.body.offsetHeight > height + firstLine) {
          s.growth?.cancel();
          s.growth = growHeight(entry.el, from + firstLine, false);
        }
        grew = true;
      }
      if (s.shown >= s.text.length) {
        streams.delete(entry);
        setTimeout(() => settleStream(s), TEXT_FADE_MS + 40);
      }
    }
    if (grew && follow) followNow(before);
    if (streams.size) streamRaf = requestAnimationFrame(streamStep);
  }

  // More characters than this appearing in one frame (a long reply arriving at once, a reconnect) show
  // without the fade.
  const TEXT_FADE_MAX = 240;
  function paintStream(s) {
    const n = Math.floor(s.shown);
    const bulk = n - Math.max(0, s.painted) > TEXT_FADE_MAX;
    s.painted = n;
    const src = n >= s.text.length && !s.live ? s.text : streamSafe(s.text.slice(0, n));
    const parts = window.SwarmMarkdown.renderBlocks(src);
    const now = performance.now();
    const kids = s.body.children;
    for (let i = 0; i < parts.length; i += 1) {
      if (s.parts[i] === parts[i] && kids[i]) continue;
      const tpl = document.createElement("template");
      tpl.innerHTML = parts[i];
      let node = tpl.content.firstElementChild;
      if (!node || tpl.content.childNodes.length !== 1) {
        node = document.createElement("div");
        node.append(tpl.content);
      }
      fadeNewText(node, s.ts[i] || (s.ts[i] = []), now, s.initial || bulk);
      // A table growing row by row keeps its box: WebKit lays out a new size container (the
      // table's wrap, for its container queries) in a second pass that put the page's scroll
      // position back where it was, so following the bottom shook while a table streamed in.
      if (kids[i] && kids[i].className === node.className && node.classList.contains("md-table-wrap")) {
        kids[i].replaceChildren(...node.childNodes);
        s.parts[i] = parts[i];
        continue;
      }
      if (kids[i]) kids[i].replaceWith(node);
      else s.body.append(node);
      s.parts[i] = parts[i];
    }
    while (s.body.children.length > parts.length) s.body.lastElementChild.remove();
    s.parts.length = parts.length;
    s.ts.length = Math.min(s.ts.length, parts.length);
    s.initial = false;
    if (!s.live || n >= s.text.length) {
      hydrateRichContent(s.body);
    }
    if (window.Bloub && window.Bloub.wake) window.Bloub.wake();
  }

  // Once the text has caught up and faded in, its leftover spans go back to plain text.
  function settleStream(s) {
    if (s.shown < s.text.length || !s.body.isConnected) return;
    hydrateRichContent(s.body);
    const spans = s.body.querySelectorAll(".text-in");
    for (const span of spans) span.replaceWith(span.textContent);
    if (spans.length) s.body.normalize();
    if (!s.live && s.entry && s.entry.stream === s && !streams.has(s.entry)) {
      delete s.entry.stream;
    }
  }

  // Wraps only the characters still fading in, one span per run shown in the same frame; the rest stay
  // plain text, so a block holds a handful of spans. Build 50 wrapped every character: a long Markdown
  // reply on the Mac ran over 6,000 opacity animations at once, the web view stalled for 20 s with the
  // text drawn as grey boxes, and its process was killed and reloaded (telemetry, 2026-11-22).
  function fadeNewText(node, ts, now, initial) {
    const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT, {
      acceptNode: (t) => (t.parentElement && t.parentElement.closest(".katex, .md-mermaid, .agent-embed, .md-carousel-nav, .sym") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    const texts = [];
    while (walker.nextNode()) texts.push(walker.currentNode);
    const still = reduceMotion.matches;
    let j = 0;
    for (const t of texts) {
      let frag = null;
      let buf = "";
      let span = null;
      let spanTs = NaN;
      for (const ch of splitChars(t.data)) {
        if (ts[j] === undefined) ts[j] = initial ? -Infinity : now;
        const age = now - ts[j];
        j += 1;
        if (still || age >= TEXT_FADE_MS) { span = null; buf += ch; continue; }
        if (span && ts[j - 1] === spanTs) { span.textContent += ch; continue; }
        if (!frag) frag = document.createDocumentFragment();
        if (buf) { frag.append(buf); buf = ""; }
        span = document.createElement("span");
        spanTs = ts[j - 1];
        span.className = "text-in";
        span.textContent = ch;
        if (age > 0) span.style.animationDelay = `${-age}ms`;
        frag.append(span);
      }
      if (frag) {
        if (buf) frag.append(buf);
        t.replaceWith(frag);
      }
    }
  }

  function scheduleChatRender(opts) {
    if (opts && (opts.forceScrollBottom || opts.preservePrepend)) {
      cancelAnimationFrame(pendingRenderRaf);
      pendingRenderRaf = 0;
      renderChat(opts);
      return;
    }
    if (pendingRenderRaf) return;
    pendingRenderRaf = requestAnimationFrame(() => {
      pendingRenderRaf = 0;
      if (appState.screen === "chat") renderChat();
    });
  }

  // ---- Home View ------------------------------------------------------------

  let lastHomeActiveHtml = null;
  let lastHomeErrorText = null;

  function renderHome() {
    pushComposerState();
    const existing = root.querySelector(".home-view");
    const active = appState.home.active || [];
    const activeRowsHtml = active.length
      ? active.map((s) =>
          `<button class="home-active-row" type="button" data-open-session="${esc(s.id)}">` +
          `${renderStateGlyph(s.waitingOnYou ? "asking" : (s.working ? "working" : "waiting"), "var(--ink3)")}` +
          `<span class="home-active-text"><span class="home-active-title">${esc(s.title || "")}</span>` +
          `${(s.preview || s.machine || s.unsynced) ? `<span class="home-active-sub">` +
            `${s.machine ? `<span class="machine-tag" title="${esc(s.cwd ? s.machine + " · " + s.cwd : s.machine)}">${esc(s.machine)}</span>` : ""}` +
            `${s.unsynced ? `<span class="unsynced-tag" title="${esc(s.unsynced)}" aria-label="${esc(s.unsynced)}">未同步</span>` : ""}` +
            `${s.preview ? agentTextHtml(s.preview) : ""}</span>` : ""}</span></button>`
        ).join("")
      : "";
    const errorText = appState.home.error || "";
    const placeText = appState.home.place || "";

    if (existing) {
      const placeEl = existing.querySelector(".home-place");
      if (placeEl && placeEl.textContent !== placeText) placeEl.textContent = placeText;
      if (activeRowsHtml !== lastHomeActiveHtml) {
        lastHomeActiveHtml = activeRowsHtml;
        let activeEl = existing.querySelector(".home-active");
        if (activeRowsHtml) {
          if (!activeEl) {
            activeEl = document.createElement("div");
            activeEl.className = "home-active";
            const errEl = existing.querySelector(".home-error");
            existing.insertBefore(activeEl, errEl || null);
          }
          activeEl.innerHTML = activeRowsHtml;
        } else if (activeEl) {
          activeEl.remove();
        }
      }
      if (errorText !== lastHomeErrorText) {
        lastHomeErrorText = errorText;
        let errEl = existing.querySelector(".home-error");
        if (errorText) {
          if (!errEl) {
            errEl = document.createElement("div");
            errEl.className = "home-error";
            existing.appendChild(errEl);
          }
          errEl.textContent = errorText;
        } else if (errEl) {
          errEl.remove();
        }
      }
      return;
    }

    transcriptEl = null;
    blockNodes.clear();
    clearPendingTray();
    composer.syncHeight();
    lastHomeActiveHtml = activeRowsHtml;
    lastHomeErrorText = errorText;

    const activeHtml = activeRowsHtml ? `<div class="home-active">${activeRowsHtml}</div>` : "";
    const errorHtml = errorText ? `<div class="home-error">${esc(errorText)}</div>` : "";

    // Where the new conversation will run (machine · folder), chosen in the composer's "+" menu.
    const placeHtml = `<span class="home-place">${esc(placeText)}</span>`;
    root.innerHTML = `<div class="home-view"><h1 class="home-title">What are we working on?${placeHtml}</h1>${activeHtml}${errorHtml}</div>`;
    window.scrollTo(0, 0);
  }

  // ---- Standalone Artifact Preview Host (?mode=artifact / setArtifact) ------

  let artifactFetchToken = 0;

  function langFromPath(filePath) {
    const ext = (String(filePath || "").split(".").pop() || "").toLowerCase();
    const map = {
      js: "js", mjs: "js", cjs: "js", ts: "ts", tsx: "tsx", jsx: "jsx",
      py: "python", swift: "swift", rs: "rust", go: "go", sh: "bash", zsh: "zsh",
      json: "json", yaml: "yaml", yml: "yaml", toml: "toml", css: "css",
      html: "html", htm: "html", xml: "xml", diff: "diff", patch: "diff",
      sql: "sql", md: "markdown", txt: "text",
    };
    return map[ext] || "text";
  }

  function enterArtifactChrome() {
    document.documentElement.dataset.mode = "artifact";
    hideChatNav();
    if (dock) dock.hidden = true;
    if (composerMask) composerMask.hidden = true;
    if (pendingTray) pendingTray.hidden = true;
    hideSelectionPill();
    hideContextMenu();
    syncNativeSelectionState(false);
    lastValidSelectionText = "";
  }

  function renderArtifact(msg) {
    enterArtifactChrome();
    appState.screen = "artifact";
    transcriptEl = null;
    blockNodes.clear();
    clearPendingTray();

    if (msg.sessionId) {
      appState.sessionId = msg.sessionId;
      window.SwarmMarkdown.sessionId = msg.sessionId;
    }
    if (msg.theme) applyTheme(msg.theme);

    const relPath = String(msg.relPath || msg.name || "");
    const name = String(msg.name || relPath.split("/").pop() || "Artifact");
    const kind = msg.kind || inferArtifactKind(relPath || name);
    const url = resolveMediaUrl(msg.url || (appState.sessionId && relPath ? window.SwarmMarkdown.brainMediaUrl(appState.sessionId, relPath) : ""));
    const hasInlineContent = typeof msg.content === "string";
    let contentSig = "";
    if (hasInlineContent) {
      let h = 2166136261 >>> 0;
      for (let i = 0; i < msg.content.length; i += 1) {
        h ^= msg.content.charCodeAt(i);
        h = Math.imul(h, 16777619) >>> 0;
      }
      contentSig = `${msg.content.length}:${h}`;
    }
    const key = `${appState.sessionId || ""}|${relPath}|${kind}|${msg.updatedAt || ""}|${contentSig}|${url}`;
    if (appState.artifactKey === key && root.childElementCount > 0) {
      return;
    }
    appState.artifactKey = key;
    appState.artifact = { sessionId: appState.sessionId, relPath, name, kind, url, updatedAt: msg.updatedAt || "" };

    const token = ++artifactFetchToken;
    if (window.SwarmFileView) window.SwarmFileView.clear();
    root.classList.toggle("artifact-kind-html", kind === "html");

    if (kind === "image") {
      root.innerHTML = `<div class="artifact-image-wrap">` +
        `<img class="artifact-image" src="${esc(url)}" alt="${esc(name)}" data-artifact-img="1">` +
        `</div>`;
      window.scrollTo(0, 0);
      return;
    }

    const paintLoaded = (text) => {
      if (token !== artifactFetchToken || appState.screen !== "artifact") return;
      if (kind === "html") {
        pruneDisconnectedEmbeds();
        const embedId = `art-emb-${++embedSeq}`;
        root.innerHTML = `<div class="artifact-html-wrap"><iframe class="artifact-html-frame" sandbox="allow-scripts" title="${esc(name)}"></iframe></div>`;
        const frame = root.querySelector("iframe.artifact-html-frame");
        if (frame) {
          liveEmbeds.set(embedId, { iframe: frame, mode: "standalone", url, lastHeight: 0 });
          frame.srcdoc = buildSandboxedHtml(text, {
            mode: "standalone",
            theme: effectiveTheme(),
            platform: appState.platform,
            embedId,
            insetTop: appState.insetTop,
            insetBottom: appState.insetBottom,
          });
        }
        return;
      }
      if (kind === "markdown") {
        root.innerHTML = `<article class="artifact-doc md">${window.SwarmMarkdown.render(text)}</article>`;
        hydrateRichContent(root);
        window.scrollTo(0, 0);
        return;
      }
      // Structured data (CSV/TSV/JSON/JSONL/Diff) or code artifacts share SwarmFileView.
      if (window.SwarmFileView) {
        window.SwarmFileView.set({
          path: relPath || name,
          name,
          text,
          size: text.length,
        });
        return;
      }
      // Plain text / code / JSON fallback
      const lang = langFromPath(relPath || name);
      const highlighted = window.SwarmMarkdown.highlight(text, lang);
      root.innerHTML = `<article class="artifact-doc md"><div class="md-code">` +
        `<div class="md-code-head"><span class="md-code-lang">${esc(lang)}</span>` +
        `<button class="md-copy-btn" type="button" data-copy-code="1">` +
        `<span class="sym" style="--sym-size:13px" aria-hidden="true">content_copy</span><span>Copy</span></button></div>` +
        `<pre><code>${highlighted}</code></pre></div></article>`;
      window.scrollTo(0, 0);
    };

    if (hasInlineContent) {
      paintLoaded(msg.content);
      return;
    }

    if (!url) {
      root.innerHTML = `<div class="empty-state"><div class="empty-title">Empty artifact</div></div>`;
      return;
    }

    root.innerHTML = `<div class="empty-state waits"><span class="spinner"></span></div>`;
    const versionedUrl = msg.updatedAt && /^swarm:\/\/api\//i.test(url) && !url.includes("?")
      ? `${url}?v=${encodeURIComponent(String(msg.updatedAt))}`
      : url;
    const fetchUrl = sameOriginFetchUrl(versionedUrl);
    fetch(fetchUrl)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.text();
      })
      .then((text) => {
        paintLoaded(text);
        // The document replaces the spinner: it fades in where it stands.
        if (token === artifactFetchToken && appState.screen === "artifact" && root.firstElementChild) root.firstElementChild.classList.add("arrive");
      })
      .catch((err) => {
        if (token !== artifactFetchToken || appState.screen !== "artifact") return;
        root.classList.remove("artifact-kind-html");
        root.innerHTML = `<div class="empty-state">${sym("error", 24)}` +
          `<div class="empty-title">Couldn't load artifact</div>` +
          `<div class="empty-detail">${esc(err && err.message ? err.message : "Failed to load")}</div></div>`;
      });
  }

  // ---- Event Delegation on Transcript & Home --------------------------------

  // Strip one-shot entrance classes once finished so WebKit never replays them on later layout/DOM updates.
  root.addEventListener("animationend", (e) => {
    if (e.animationName === "swarm-fade-in" && e.target && e.target.classList && e.target.classList.contains("fade-in")) {
      e.target.classList.remove("fade-in");
    } else if (e.animationName === "user-bubble-in" && e.target && e.target.closest) {
      const host = e.target.closest(".user-in");
      if (host) host.classList.remove("user-in");
    }
  });
  if (pendingTray) {
    pendingTray.addEventListener("animationend", (e) => {
      if (e.animationName === "pending-in" && e.target && e.target.classList && e.target.classList.contains("pending-in")) {
        e.target.classList.remove("pending-in");
      }
    });
  }

  root.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target && e.target.closest) {
      const toggle = e.target.closest(".user-quote-toggle");
      if (toggle) {
        e.preventDefault();
        toggle.click();
      }
    }
  });

  // Keep an open checklist through Steer, including keyboard submission.
  document.addEventListener("pointerdown", (e) => {
    if (!e.target.closest(".live-card, .live-head")) liveArea.dismissCard();
  }, true);

  root.addEventListener("click", (e) => {
    // Copy code block
    const copyBtn = e.target.closest("[data-copy-code]");
    if (copyBtn) {
      const codeEl = copyBtn.closest(".md-code") && copyBtn.closest(".md-code").querySelector("pre code");
      const text = codeEl ? codeEl.textContent || "" : "";
      // The app writes plain text to the pasteboard itself; WebKit's own write would land after
      // it and replace it with an item other apps cannot read.
      postToSwift({ action: "copyText", text });
      if (!nativeHandler && navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).catch(() => {});
      if (copyBtn.classList.contains("copied")) return;
      copyBtn.classList.add("copied");
      const label = copyBtn.querySelector("span:last-child");
      const icon = copyBtn.querySelector(".sym");
      const glyph = icon && icon !== label ? icon.textContent : null;
      if (label && label.textContent === "Copy") label.textContent = "Copied";
      if (glyph) icon.textContent = "check";
      setTimeout(() => {
        copyBtn.classList.remove("copied");
        if (label && label.textContent === "Copied") label.textContent = "Copy";
        if (glyph) icon.textContent = glyph;
      }, 1400);
      return;
    }

    // Artifact card, brain artifact link, or <agent-embed> expand button
    const artifactEl = e.target.closest("[data-open-artifact-path]");
    if (artifactEl) {
      e.preventDefault();
      const relPath = artifactEl.dataset.openArtifactPath || "";
      const sessionId = artifactEl.dataset.openArtifactConv || appState.sessionId || "";
      const url = artifactEl.dataset.openArtifactUrl || "";
      if (relPath) {
        const msg = { action: "openArtifact", sessionId, relPath };
        if (url) msg.url = url;
        postToSwift(msg);
      }
      return;
    }

    // Swarm sidecar / Overview jump link (sidecar://swarm/..., or Progress card "展开全部进度" row)
    const swarmEl = e.target.closest("[data-open-swarm-target]");
    if (swarmEl) {
      e.preventDefault();
      e.stopPropagation();
      const msg = { action: "openSwarmPane", target: swarmEl.dataset.openSwarmTarget || "board" };
      if (swarmEl.dataset.openSwarmSeq) msg.seq = Number(swarmEl.dataset.openSwarmSeq);
      if (swarmEl.dataset.openSwarmChannel) msg.channel = swarmEl.dataset.openSwarmChannel;
      if (swarmEl.dataset.openSwarmFocus) msg.focus = swarmEl.dataset.openSwarmFocus;
      postToSwift(msg);
      return;
    }

    // Code file reference link (file:///...#L10-L20)
    const fileLinkEl = e.target.closest("[data-open-file-path]");
    if (fileLinkEl) {
      e.preventDefault();
      const msg = {
        action: "openFileLink",
        path: fileLinkEl.dataset.openFilePath || "",
        href: fileLinkEl.getAttribute("href") || "",
      };
      if (fileLinkEl.dataset.lineStart) msg.lineStart = Number(fileLinkEl.dataset.lineStart);
      if (fileLinkEl.dataset.lineEnd) msg.lineEnd = Number(fileLinkEl.dataset.lineEnd);
      postToSwift(msg);
      return;
    }

    // Carousel navigation (prev/next/dots)
    const carDirBtn = e.target.closest("[data-carousel-dir]");
    if (carDirBtn && !carDirBtn.disabled) {
      const carousel = carDirBtn.closest(".md-carousel");
      const track = carousel && carousel.querySelector(".md-carousel-track");
      if (track) {
        const slides = track.querySelectorAll(".md-carousel-slide");
        const cur = Number(carousel.dataset.carouselIdx || "0");
        const next = Math.max(0, Math.min(slides.length - 1, cur + Number(carDirBtn.dataset.carouselDir || "0")));
        goToSlide(carousel, track, next, slides.length);
      }
      return;
    }
    const carDotBtn = e.target.closest("[data-carousel-to]");
    if (carDotBtn) {
      const carousel = carDotBtn.closest(".md-carousel");
      const track = carousel && carousel.querySelector(".md-carousel-track");
      if (track) {
        const slides = track.querySelectorAll(".md-carousel-slide");
        const next = Math.max(0, Math.min(slides.length - 1, Number(carDotBtn.dataset.carouselTo || "0")));
        goToSlide(carousel, track, next, slides.length);
      }
      return;
    }

    // Markdown or artifact image lightbox preview
    const mdImg = e.target.closest("img[data-md-img], img[data-artifact-img]");
    if (mdImg && !e.target.closest("a")) {
      const scope = mdImg.closest(".md-carousel") || mdImg.closest(".md") || mdImg.parentElement;
      const imgs = scope ? Array.from(scope.querySelectorAll("img[data-md-img], img[data-artifact-img]")) : [mdImg];
      const urls = imgs.map((im) => im.getAttribute("src") || im.currentSrc || "").filter(Boolean);
      const idx = Math.max(0, imgs.indexOf(mdImg));
      if (urls.length) {
        postToSwift({ action: "previewImage", urls, index: idx });
      }
      return;
    }

    // A member's name opens that member, also inside a header that folds.
    const memberBtn = e.target.closest("[data-open-member]");
    if (memberBtn && !memberBtn.disabled && memberBtn.dataset.openMember) {
      postToSwift({ action: "openMember", sessionId: memberBtn.dataset.openMember });
      return;
    }

    // Independent quote fold inside a user bubble: tap anywhere on a collapsed quote (or its
    // chevron when expanded) to toggle without affecting whole-bubble folding or text selection.
    const quoteToggle = e.target.closest(".user-quote-toggle");
    const collapsedQuote = !quoteToggle && !e.target.closest("a, .member-ref")
      ? e.target.closest(".user-quote-fold.clamp:not(.open)")
      : null;
    if (quoteToggle || collapsedQuote) {
      const sel = window.getSelection();
      if (collapsedQuote && sel && !sel.isCollapsed) return;
      const fold = (quoteToggle || collapsedQuote).closest(".user-quote-fold");
      if (fold && fold.classList.contains("clamp")) {
        const key = fold.dataset.quoteFold;
        const beforeBottom = fold.getBoundingClientRect().bottom;
        const opening = !fold.classList.contains("open");
        if (key) {
          if (opening) openQuoteFolds.add(key);
          else openQuoteFolds.delete(key);
        }
        fold.classList.toggle("open", opening);
        const btn = fold.querySelector(".user-quote-toggle");
        if (btn) btn.setAttribute("aria-expanded", String(opening));
        const textEl = fold.closest(".user-text");
        if (textEl) syncUserClamps([textEl]);
        if (!opening) {
          const moved = fold.getBoundingClientRect().bottom - beforeBottom;
          if (Math.abs(moved) >= 1) setScroll(Math.max(0, window.scrollY + moved));
        }
      }
      return;
    }

    // Show More / Show Less under a long message of yours. Folding keeps the button where it was
    // on screen, so the reader stays at the message instead of somewhere far below it.
    const moreBtn = e.target.closest("[data-user-more]");
    if (moreBtn) {
      const id = moreBtn.dataset.userMore;
      const box = moreBtn.closest(".block-user");
      const before = moreBtn.getBoundingClientRect().top;
      const opening = !openFolds.has(id);
      if (opening) openFolds.add(id);
      else openFolds.delete(id);
      if (box) box.classList.toggle("open", opening);
      if (!opening) {
        const moved = moreBtn.getBoundingClientRect().top - before;
        if (Math.abs(moved) >= 1) setScroll(Math.max(0, window.scrollY + moved));
      }
      pinBlock();
      return;
    }

    // A board message opens in full in the native pane.
    const boardEl = e.target.closest("[data-open-board-msg]");
    if (boardEl) {
      const post = boardMessages.get(boardEl.dataset.openBoardMsg);
      if (post) postToSwift({ action: "openBoardMessage", message: boardMessagePayload(post) });
      return;
    }

    // A tap on `.live-avatar` opens the native AgentMenu (the pending placeholder ignores taps).
    const liveAvatar = e.target.closest(".live-avatar");
    if (liveAvatar) {
      e.preventDefault();
      e.stopPropagation();
      if (!liveAvatar.classList.contains("pending")) {
        openLiveAvatarMenu(liveAvatar);
      }
      return;
    }

    // One step's detail sheet.
    const stepBtn = e.target.closest("[data-open-step]");
    if (stepBtn && stepBtn.dataset.openStep) {
      postToSwift({ action: "openStep", itemId: stepBtn.dataset.openStep });
      return;
    }

    // The Reasoning sheet: every step of a turn.
    const reasonBtn = e.target.closest("[data-open-reasoning]");
    if (reasonBtn && reasonBtn.dataset.openReasoning) {
      postToSwift({ action: "openReasoning", fromId: reasonBtn.dataset.openReasoning });
      return;
    }

    // Open member / active session
    const sessionBtn = e.target.closest("[data-open-session]");
    if (sessionBtn && sessionBtn.dataset.openSession) {
      postToSwift({ action: "openSession", sessionId: sessionBtn.dataset.openSession });
      return;
    }

    // Image thumbnail preview
    const mediaBtn = e.target.closest("[data-media-idx]");
    if (mediaBtn) {
      const grid = mediaBtn.closest("[data-media-urls]");
      if (grid) {
        try {
          const urls = JSON.parse(grid.dataset.mediaUrls || "[]");
          postToSwift({ action: "previewImage", urls, index: Number(mediaBtn.dataset.mediaIdx) || 0 });
        } catch (_) {}
      }
      return;
    }

    // Retry / Discard failed user message
    const retryBtn = e.target.closest("[data-retry]");
    if (retryBtn) {
      postToSwift({ action: "retry", itemId: retryBtn.dataset.retry });
      return;
    }
    const discardBtn = e.target.closest("[data-discard]");
    if (discardBtn) {
      handleDiscardClick(discardBtn);
      return;
    }

    // Retry load after error empty state
    const retryLoadBtn = e.target.closest("[data-retry-load]");
    if (retryLoadBtn) {
      postToSwift({ action: "retryLoad" });
      return;
    }

    // Earlier messages
    const olderBtn = e.target.closest("[data-load-older]");
    if (olderBtn) {
      olderFill.pages = 0;
      olderFill.retries = 0;
      olderFill.retryAfter = 0;
      olderFill.waitingFor = undefined;
      requestOlder();
      return;
    }

    // Question card
    const ansBtn = e.target.closest("[data-answer-q]");
    if (ansBtn) {
      const card = ansBtn.closest(".question-card");
      sendQuestion(card, ansBtn.dataset.answerQ, { option: ansBtn.dataset.answerV });
      return;
    }
    const optBtn = e.target.closest("[data-q-opt]");
    if (optBtn) {
      const card = optBtn.closest(".question-card");
      const on = optBtn.getAttribute("aria-pressed") !== "true";
      if (!optBtn.dataset.qMulti) {
        card.querySelectorAll(`.question-opt[data-q-key="${CSS.escape(optBtn.dataset.qKey)}"]`).forEach((b) => {
          b.setAttribute("aria-pressed", "false");
          b.querySelector(".question-mark").innerHTML = sym("radio_button_unchecked", 20);
        });
      }
      optBtn.setAttribute("aria-pressed", on ? "true" : "false");
      optBtn.querySelector(".question-mark").innerHTML = optBtn.dataset.qMulti
        ? sym(on ? "check_box" : "check_box_outline_blank", 20)
        : sym(on ? "radio_button_checked" : "radio_button_unchecked", 20);
      syncQuestionCard(card);
      return;
    }
    const submitBtn = e.target.closest("[data-q-submit]");
    if (submitBtn) {
      const card = submitBtn.closest(".question-card");
      const answers = questionAnswers(card);
      if (answers) sendQuestion(card, submitBtn.dataset.qSubmit, { answers });
      return;
    }
    const skipBtn = e.target.closest("[data-q-skip]");
    if (skipBtn) {
      sendQuestion(skipBtn.closest(".question-card"), skipBtn.dataset.qSkip, { decline: true });
      return;
    }
  });

  let armedDiscardBtn = null;
  let armedDiscardTimer = 0;
  function disarmDiscard(btn) {
    const target = btn || armedDiscardBtn;
    if (!target) return;
    if (target === armedDiscardBtn) {
      clearTimeout(armedDiscardTimer);
      armedDiscardTimer = 0;
      armedDiscardBtn = null;
    }
    if (target.dataset.armed) {
      delete target.dataset.armed;
      target.classList.remove("armed");
      if (typeof target._origHtml === "string") target.innerHTML = target._origHtml;
      target.setAttribute("aria-label", "Discard");
    }
  }
  function handleDiscardClick(btn) {
    if (!btn || !btn.dataset.discard) return;
    if (btn.dataset.armed === "1") {
      const id = btn.dataset.discard;
      disarmDiscard(btn);
      postToSwift({ action: "discard", itemId: id });
      return;
    }
    disarmDiscard();
    armedDiscardBtn = btn;
    btn._origHtml = btn.innerHTML;
    btn.dataset.armed = "1";
    btn.classList.add("armed");
    btn.textContent = "Delete";
    btn.setAttribute("aria-label", "Confirm delete");
    armedDiscardTimer = setTimeout(() => disarmDiscard(btn), 3000);
  }

  if (pendingTray) {
    pendingTray.addEventListener("click", (e) => {
      const retryBtn = e.target.closest("[data-retry]");
      if (retryBtn) {
        e.stopPropagation();
        disarmDiscard();
        postToSwift({ action: "retry", itemId: retryBtn.dataset.retry });
        return;
      }
      const discardBtn = e.target.closest("[data-discard]");
      if (discardBtn) {
        e.stopPropagation();
        handleDiscardClick(discardBtn);
        return;
      }
      const mediaBtn = e.target.closest("[data-media-idx]");
      if (mediaBtn) {
        const grid = mediaBtn.closest("[data-media-urls]");
        if (grid) {
          try {
            const urls = JSON.parse(grid.dataset.mediaUrls || "[]");
            postToSwift({ action: "previewImage", urls, index: Number(mediaBtn.dataset.mediaIdx) || 0 });
          } catch (_) {}
        }
      }
    });
  }

  // ---- Selection Floating Reply Pill & Context Menu -------------------------

  const MSG_SELECTABLE_SELECTOR = ".agent-body, .user-text, .inbox-body, .question-title, .question-answer, .block-user, .inbox-card";

  // Typing in a question's free-form field: grow with the text, enable Submit, ⌘⏎ sends.
  document.addEventListener("input", (e) => {
    const t = e.target.closest && e.target.closest("[data-q-text]");
    if (!t) return;
    t.style.height = "auto";
    t.style.height = `${t.scrollHeight}px`;
    syncQuestionCard(t.closest(".question-card"));
  });
  document.addEventListener("keydown", (e) => {
    const t = e.target.closest && e.target.closest("[data-q-text]");
    if (!t || e.isComposing || e.keyCode === 229 || e.which === 229) return;
    if (e.key !== "Enter" || !(e.metaKey || e.ctrlKey)) return;
    e.preventDefault();
    const submit = t.closest(".question-card").querySelector("[data-q-submit]");
    if (submit && !submit.disabled) submit.click();
  });
  const MSG_CONTEXT_SELECTOR = ".block-user, .agent-body, .inbox-card";

  let lastCanReplySent = "";
  let lastValidSelectionText = "";
  let selectionRaf = 0;
  let activeContextText = "";
  let activeContextCode = "";
  let activeContextTurn = null;
  let contextMenuScrollY = 0;
  let lastPointerType = "";

  document.addEventListener("pointerdown", (e) => {
    if (e && e.pointerType) lastPointerType = e.pointerType;
  }, { capture: true, passive: true });
  document.addEventListener("touchstart", () => {
    lastPointerType = "touch";
  }, { capture: true, passive: true });

  function clampNum(v, lo, hi) {
    return Math.min(Math.max(v, lo), Math.max(lo, hi));
  }

  function trimSelectionText(raw) {
    const lines = String(raw || "").replace(/\r\n?/g, "\n").split("\n");
    while (lines.length && lines[0].trim() === "") lines.shift();
    while (lines.length && lines[lines.length - 1].trim() === "") lines.pop();
    return lines.join("\n").trim();
  }

  // Text of a rendered subtree as the reader sees it, with each formula as its TeX and each agent
  // chip as the agent's name.
  function plainText(nodeOrFragment) {
    const box = document.createElement("div");
    box.className = "md";
    box.style.cssText = "position:fixed;left:-10000px;top:0;width:600px;white-space:normal";
    box.append(nodeOrFragment);
    window.SwarmMarkdown.mathToTex(box);
    for (const ref of box.querySelectorAll(".member-ref")) {
      const name = ref.querySelector(".member-ref-name");
      ref.replaceWith(document.createTextNode(name ? name.textContent : ref.textContent));
    }
    document.body.append(box);
    const text = box.innerText;
    box.remove();
    return text;
  }

  // Formulas and agent chips leave the selection's own text: a formula reads as glyphs, and a chip
  // can't be selected (a tap opens the agent) so WebKit drops its name. Those selections are read
  // from the rendered nodes instead, with each formula as its TeX and each chip as the agent's name.
  const RICH_SELECTION = ".katex, .member-ref";
  function richSelection(range) {
    const root = range.commonAncestorContainer;
    const el = root.nodeType === 1 ? root : root.parentElement;
    return Boolean(el && (el.closest(RICH_SELECTION) || el.querySelector(RICH_SELECTION)));
  }

  function selectedText(sel) {
    const range = sel.getRangeAt(0);
    if (!richSelection(range)) return sel.toString();
    const startEl = elementOf(range.startContainer);
    const endEl = elementOf(range.endContainer);
    const startKatex = startEl && startEl.closest(".katex-display, .katex");
    const endKatex = endEl && endEl.closest(".katex-display, .katex");
    if (startKatex && startKatex === endKatex) {
      return plainText(startKatex.cloneNode(true));
    }
    if (startKatex || endKatex) {
      const expanded = range.cloneRange();
      if (startKatex) expanded.setStartBefore(startKatex);
      if (endKatex) expanded.setEndAfter(endKatex);
      return plainText(expanded.cloneContents());
    }
    return plainText(range.cloneContents());
  }

  document.addEventListener("copy", (e) => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount || !e.clipboardData) return;
    const range = sel.getRangeAt(0);
    const el = elementOf(range.commonAncestorContainer);
    if (!el || !richSelection(range)) return;
    e.clipboardData.setData("text/plain", trimSelectionText(selectedText(sel)));
    e.preventDefault();
  });

  function elementOf(node) {
    if (!node) return null;
    return node.nodeType === 1 ? node : node.parentElement;
  }

  function getMessageSelection() {
    if (appState.screen !== "chat" || appState.readOnly) return null;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null;
    const range = sel.getRangeAt(0);
    const text = trimSelectionText(selectedText(sel));
    if (!text) return null;

    const startEl = elementOf(range.startContainer);
    const endEl = elementOf(range.endContainer);
    if (!startEl || !endEl) return null;
    if (startEl.closest("#composer-dock, .md-code-head") ||
        endEl.closest("#composer-dock, .md-code-head")) {
      return null;
    }
    if (!startEl.closest("#root") || !endEl.closest("#root")) return null;
    if (!startEl.closest(MSG_SELECTABLE_SELECTOR) && !endEl.closest(MSG_SELECTABLE_SELECTOR)) return null;

    const rect = range.getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)) return null;
    if (rect.bottom < 0 || rect.top > window.innerHeight) return null;
    return { text, rect, startEl, endEl };
  }

  // Swift adds Reply to the system edit menu of a selection in a message, and for a selection in the
  // agent's text the turn's own actions too (Copy Message, View Markdown, its steps), so a long press
  // selects text like anywhere else and the menu still reaches the whole turn.
  let selectionTurn = null;
  function syncNativeSelectionState(canReply, info) {
    const msgEl = canReply && info ? info.startEl.closest(".agent-body") : null;
    const turn = msgEl && info.endEl.closest(".agent-body") === msgEl ? turnOfMessage(msgEl) : null;
    const actions = [];
    if (turn && turn.md) {
      actions.push({ id: "copy-md", title: "Copy Message", icon: "doc.on.doc" });
      actions.push({ id: "view-md", title: "View Markdown", icon: "doc.plaintext" });
    }
    if (turn && turn.steps) {
      actions.push({ id: "reasoning", title: `${turn.steps} step${turn.steps === 1 ? "" : "s"}`, icon: "list.bullet" });
    }
    selectionTurn = turn;
    const key = JSON.stringify([canReply, actions]);
    if (key === lastCanReplySent) return;
    lastCanReplySent = key;
    postToSwift({ action: "selectionState", canReply, actions });
  }

  function pickSelectionAction(id) {
    const turn = selectionTurn;
    if (!turn) return;
    if (id === "copy-md") postToSwift({ action: "copyText", text: turn.md });
    else if (id === "view-md") postToSwift({ action: "showMarkdown", text: turn.md });
    else if (id === "reasoning") postToSwift({ action: "openReasoning", fromId: turn.from });
  }

  function hideSelectionPill() {
    if (!selectionReplyBtn) return;
    selectionReplyBtn.classList.remove("visible");
    selectionReplyBtn.hidden = true;
  }

  function hideContextMenu() {
    if (!msgContextMenu) return;
    msgContextMenu.hidden = true;
    msgContextMenu.innerHTML = "";
    activeContextText = "";
    activeContextCode = "";
    activeContextTurn = null;
  }

  function positionSelectionPill(rect) {
    if (!selectionReplyBtn) return;
    selectionReplyBtn.hidden = false;
    const pillW = selectionReplyBtn.offsetWidth || 78;
    const pillH = selectionReplyBtn.offsetHeight || 32;
    const vh = window.visualViewport ? window.visualViewport.height : window.innerHeight;
    const dockRect = dock.hidden ? null : dock.getBoundingClientRect();
    const bottomLimit = dockRect ? dockRect.top - 10 : vh - getSafeBottom() - 16;
    const topLimit = getSafeTop() + 10;

    const isCoarse = lastPointerType === "mouse"
      ? false
      : (appState.platform === "ios" ||
        (window.matchMedia && window.matchMedia("(pointer: coarse)").matches));

    const aboveTop = rect.top - pillH - 8;
    const belowTop = rect.bottom + (isCoarse ? 10 : 8);

    let top;
    if (isCoarse) {
      // On iOS touch, the native callout appears above the selection; prefer below to avoid overlap.
      top = (belowTop + pillH <= bottomLimit) ? belowTop : Math.max(topLimit, aboveTop);
    } else {
      top = (aboveTop >= topLimit) ? aboveTop : Math.min(bottomLimit - pillH, belowTop);
    }
    top = clampNum(top, topLimit, Math.max(topLimit, bottomLimit - pillH));
    const left = clampNum(rect.left + rect.width / 2 - pillW / 2, 12, window.innerWidth - pillW - 12);

    selectionReplyBtn.style.left = `${Math.round(left)}px`;
    selectionReplyBtn.style.top = `${Math.round(top)}px`;
    selectionReplyBtn.classList.add("visible");
  }

  function syncSelectionUI() {
    selectionRaf = 0;
    const info = getMessageSelection();
    syncNativeSelectionState(Boolean(info), info);
    if (!info) {
      hideSelectionPill();
      return;
    }
    lastValidSelectionText = info.text;
    // On native iOS touch selection, SwarmWebView.buildMenu injects Reply into the system edit menu;
    // showing the web pill too clashes with the system selection handles and callout.
    // On iPad trackpad/mouse drag selection (pointerType === "mouse"), WebKit does not show the
    // touch callout, so show the floating Reply pill just like on macOS.
    if (appState.platform === "ios" && nativeHandler && lastPointerType !== "mouse") {
      hideSelectionPill();
      return;
    }
    // Keep floating pill hidden while our custom context menu is visible
    if (msgContextMenu && !msgContextMenu.hidden) {
      hideSelectionPill();
      return;
    }
    positionSelectionPill(info.rect);
  }

  function scheduleSelectionSync() {
    const ae = document.activeElement;
    if (ae && (ae.tagName === "TEXTAREA" || ae.tagName === "INPUT")) {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || (sel.anchorNode && ae.contains(sel.anchorNode))) {
        if (selectionReplyBtn && !selectionReplyBtn.hidden) hideSelectionPill();
        if (lastCanReplySent && lastCanReplySent !== "[false,[]]") syncNativeSelectionState(false);
        return;
      }
    }
    if (selectionRaf) return;
    selectionRaf = requestAnimationFrame(syncSelectionUI);
  }

  function applyQuoteReply(explicitText) {
    const info = getMessageSelection();
    const text = trimSelectionText(explicitText || (info && info.text) || lastValidSelectionText);
    hideSelectionPill();
    hideContextMenu();
    syncNativeSelectionState(false);
    lastValidSelectionText = "";
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) sel.removeAllRanges();
    if (!text || appState.screen !== "chat" || appState.readOnly) return;
    composer.insertQuote(text);
  }

  function extractMessageText(msgEl) {
    if (!msgEl) return "";
    if (msgEl.classList.contains("block-user")) {
      const bodyEl = msgEl.querySelector(".user-text");
      // Replying to a reply quotes what it said, not what it quoted.
      const text = bodyEl ? bodyEl.innerText || bodyEl.textContent || "" : "";
      const parsed = splitLeadingQuote(text);
      return trimSelectionText(parsed.body.trim() ? parsed.body : text);
    }
    if (msgEl.classList.contains("inbox-card")) {
      const bodyEl = msgEl.querySelector(".inbox-body");
      return bodyEl ? trimSelectionText(bodyEl.innerText || bodyEl.textContent || "") : "";
    }
    // Agent message: clone and drop code block headers ("swift / Copy") so copied/quoted text is clean
    const clone = msgEl.cloneNode(true);
    clone.querySelectorAll(".md-code-head, .md-carousel-nav, .embed-expand-btn").forEach((n) => n.remove());
    if (!clone.querySelector(".katex")) return trimSelectionText(clone.innerText || clone.textContent || "");
    return trimSelectionText(plainText(clone));
  }

  // The finished (or running) turn a message belongs to: its time line, holding the turn's time,
  // steps and Markdown, follows the turn's last block.
  function turnOfMessage(msgEl) {
    let el = msgEl && msgEl.closest("[data-block-id]");
    for (; el; el = el.nextElementSibling) {
      const id = el.dataset.blockId || "";
      if (id.startsWith("m:")) return (lastBlocks || []).find((b) => b.id === id && b.type === "meta") || null;
      if (el.querySelector(".block-user")) return null;
    }
    return null;
  }

  function showContextMenu(x, y, text, codeText, turn) {
    if (!msgContextMenu || (!text && !codeText && !turn)) return;
    activeContextText = text || "";
    activeContextCode = codeText || "";
    activeContextTurn = turn || null;
    const items = [];
    if (turn && turn.ts) {
      const took = turn.secs >= 1 ? `, took ${formatSpan(turn.secs)}` : "";
      items.push(`<div class="pop-item pop-meta" role="presentation">${sym("schedule", 16)}<span class="pop-item-label">${esc(metaClock(turn.ts) + took)}</span></div>`);
    }
    if (text && appState.screen === "chat" && !appState.readOnly) {
      items.push(`<button class="pop-item" type="button" role="menuitem" data-ctx-action="reply">` +
        `${sym("reply", 16)}<span class="pop-item-label">Reply</span></button>`);
    }
    if (turn && turn.md) {
      items.push(`<button class="pop-item" type="button" role="menuitem" data-ctx-action="copy-md">` +
        `${sym("content_copy", 16)}<span class="pop-item-label">Copy</span></button>`);
      items.push(`<button class="pop-item" type="button" role="menuitem" data-ctx-action="view-md">` +
        `${sym("article", 16)}<span class="pop-item-label">View Markdown</span></button>`);
    } else if (text) {
      items.push(`<button class="pop-item" type="button" role="menuitem" data-ctx-action="copy">` +
        `${sym("content_copy", 16)}<span class="pop-item-label">Copy</span></button>`);
    }
    if (activeContextCode) {
      items.push(`<button class="pop-item" type="button" role="menuitem" data-ctx-action="copy-code">` +
        `${sym("code", 16)}<span class="pop-item-label">Copy Code</span></button>`);
    }
    if (turn && turn.steps) {
      items.push(`<button class="pop-item" type="button" role="menuitem" data-ctx-action="reasoning">` +
        `${sym("format_list_bulleted", 16)}<span class="pop-item-label">${turn.steps} step${turn.steps === 1 ? "" : "s"}</span></button>`);
    }

    if (nativeHandler) {
      // The system's own menu at the pointer (an NSMenu on the Mac); menuPick comes back with the id.
      const actions = [];
      const add = (id, title, icon) => actions.push({ id, title, icon });
      if (text && appState.screen === "chat" && !appState.readOnly) add("reply", "Reply", "arrowshape.turn.up.left");
      if (turn && turn.md) {
        add("copy-md", "Copy", "doc.on.doc");
        add("view-md", "View Markdown", "doc.plaintext");
      } else if (text) {
        add("copy", "Copy", "doc.on.doc");
      }
      if (activeContextCode) add("copy-code", "Copy Code", "chevron.left.forwardslash.chevron.right");
      if (turn && turn.steps) add("reasoning", `${turn.steps} step${turn.steps === 1 ? "" : "s"}`, "list.bullet");
      if (!actions.length) return;
      let title;
      if (turn && turn.ts) title = metaClock(turn.ts) + (turn.secs >= 1 ? `, took ${formatSpan(turn.secs)}` : "");
      hideSelectionPill();
      postToSwift({ action: "menu", menu: "message", rect: { x: Math.round(x), y: Math.round(y), w: 1, h: 1 }, title, items: actions });
      return;
    }
    msgContextMenu.innerHTML = items.join("");
    msgContextMenu.hidden = false;
    contextMenuScrollY = window.scrollY;
    hideSelectionPill();

    const menuW = msgContextMenu.offsetWidth || 150;
    const menuH = msgContextMenu.offsetHeight || 76;
    const vh = window.visualViewport ? window.visualViewport.height : window.innerHeight;
    const dockRect = dock.hidden ? null : dock.getBoundingClientRect();
    const topLimit = getSafeTop() + 10;
    const bottomLimit = dockRect ? dockRect.top - 10 : vh - getSafeBottom() - 10;
    const left = clampNum(x, 10, window.innerWidth - menuW - 10);
    const top = clampNum(y, topLimit, Math.max(topLimit, bottomLimit - menuH));
    msgContextMenu.style.left = `${Math.round(left)}px`;
    msgContextMenu.style.top = `${Math.round(top)}px`;
  }

  if (selectionReplyBtn) {
    const keepSelection = (e) => e.preventDefault();
    selectionReplyBtn.addEventListener("mousedown", keepSelection);
    selectionReplyBtn.addEventListener("pointerdown", keepSelection);
    selectionReplyBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      applyQuoteReply();
    });
  }

  // ---- Swipe to quote ------------------------------------------------------
  // A block of a message (paragraph, list item, heading, table row, code block, displayed formula; a
  // bubble or inbox message as a whole) dragged to the left follows the finger, a reply mark fades in
  // beside it, and past SWIPE_QUOTE_AT it is added to the composer as a "> " quote (once: the same
  // block again adds nothing). Nothing is sent and the keyboard stays down. Vertical scrolling, the
  // drawers' edge strips, a selection, and a code block, table or formula that can still scroll to
  // the left keep the gesture. The Mac and an iPad trackpad get the same from a two-finger swipe.
  const SWIPE_QUOTE_AT = 60;
  // The drawers' edge strips (--edge-swipe, Space.edgeSwipe): a touch starting there is theirs.
  const swipeEdge = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--edge-swipe")) || 56;
  const swipeMark = document.createElement("div");
  swipeMark.className = "swipe-mark";
  swipeMark.innerHTML = sym("reply", 18);
  swipeMark.hidden = true;
  document.body.append(swipeMark);

  function swipeBlockAt(target) {
    const el = target && target.closest ? target : target && target.parentElement;
    if (!el || appState.screen !== "chat" || appState.readOnly) return null;
    if (el.closest("a, button, input, textarea, [contenteditable], .member-ref, [data-open-member], .user-quote-toggle, details > summary")) return null;
    const bubble = el.closest(".block-user .user-bubble, .inbox-card");
    if (bubble) return { el: bubble, kind: bubble.classList.contains("user-bubble") ? "user" : "inbox" };
    const body = el.closest(".agent-body");
    if (!body) return null;
    const unit = el.closest(".md-code, .md-mermaid, .md-math, .katex-display, tr, li, h1, h2, h3, h4, h5, h6, p, .md-alert, blockquote");
    if (unit && body.contains(unit)) {
      if (unit.classList.contains("katex-display")) return { el: unit.closest(".md-math") || unit, kind: "block" };
      return { el: unit, kind: unit.tagName === "TR" ? "row" : "block" };
    }
    let top = el;
    while (top.parentElement && top.parentElement !== body) top = top.parentElement;
    return top !== body ? { el: top, kind: "block" } : null;
  }

  function swipeQuoteText(hit) {
    const el = hit.el;
    if (hit.kind === "user" || hit.kind === "inbox") return extractMessageText(el.closest(".block-user") || el);
    if (el.classList.contains("md-code")) {
      const code = (el.querySelector("pre code")?.textContent || "").replace(/\n+$/, "");
      const lang = (el.querySelector(".md-code-lang")?.textContent || "").trim();
      return code ? "```" + (lang && lang !== "code" ? lang : "") + "\n" + code + "\n```" : "";
    }
    if (el.classList.contains("md-mermaid")) {
      const src = el.dataset.mermaidSrc || "";
      return src ? "```mermaid\n" + src.trim() + "\n```" : "";
    }
    if (hit.kind === "row") {
      // Each cell on its own line under its column's name, when the table has one.
      const table = el.closest("table");
      const heads = el.parentElement && el.parentElement.tagName === "TBODY"
        ? [...(table?.querySelectorAll("thead th") || [])].map((th) => trimSelectionText(plainText(th.cloneNode(true))))
        : [];
      return [...el.children].map((cell, i) => {
        const value = trimSelectionText(plainText(cell.cloneNode(true))).replace(/\s*\n\s*/g, " ");
        return heads[i] ? `${heads[i]}: ${value}` : value;
      }).filter(Boolean).join("\n");
    }
    const clone = el.cloneNode(true);
    if (el.tagName === "LI") clone.querySelectorAll("ul, ol").forEach((n) => n.remove());
    clone.querySelectorAll(".md-code-head, .md-carousel-nav, .embed-expand-btn").forEach((n) => n.remove());
    return trimSelectionText(plainText(clone));
  }

  // What moves: a table row's cells (a row itself takes no transform in WebKit), else the block.
  const swipeTargets = (hit) => (hit.kind === "row" ? [...hit.el.children] : [hit.el]);

  // A horizontal scroller around the touch (a wide table, code, a formula) that can still scroll
  // toward the swipe (content to its right) keeps the swipe for itself.
  function swipeScrollerWants(target) {
    const stop = target.closest && target.closest(".agent-body, .block-user, .inbox-card");
    for (let el = target.closest ? target : target.parentElement; el && el !== stop; el = el.parentElement) {
      if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflowX !== "visible" &&
          el.scrollLeft + el.clientWidth < el.scrollWidth - 1) return true;
    }
    return false;
  }

  let swipe = null;

  // A trackpad's travel past the threshold: the block goes at most this much further, and each
  // point harder to win than the last.
  const SWIPE_WHEEL_OVER = 24;

  function swipeMove(dx) {
    if (!swipe) return;
    const pull = Math.max(0, -dx);
    const over = pull - SWIPE_QUOTE_AT;
    // 1:1 up to the threshold, then a rubber band (a finger: linear; a trackpad: to a limit).
    const shown = over <= 0 ? pull : SWIPE_QUOTE_AT + (swipe.touch ? over * 0.3 : SWIPE_WHEEL_OVER * (1 - Math.exp(-over / SWIPE_WHEEL_OVER)));
    for (const t of swipe.targets) t.style.transform = shown ? `translateX(${-shown}px)` : "";
    const armed = pull >= SWIPE_QUOTE_AT;
    if (armed !== swipe.armed) {
      swipe.armed = armed;
      if (armed) postToSwift({ action: "haptic", style: "light" });
    }
    const r = swipe.rect;
    const p = Math.min(1, shown / SWIPE_QUOTE_AT);
    swipeMark.hidden = false;
    swipeMark.style.left = `${Math.round(r.right - 14 - Math.min(shown, SWIPE_QUOTE_AT) / 2)}px`;
    swipeMark.style.top = `${Math.round(Math.max(r.top, Math.min(r.bottom, r.top + r.height / 2)) - 14)}px`;
    swipeMark.style.opacity = String(p);
    swipeMark.style.transform = `scale(${0.6 + 0.4 * p})`;
    swipeMark.classList.toggle("armed", armed);
  }

  function swipeEnd(commit) {
    const s = swipe;
    swipe = null;
    if (!s) return;
    if (s.engaged) window.SwarmTrace?.log("swipe", { end: s.touch ? "touch" : fingersDown ? "fingers down" : "wheel", armed: s.armed, quote: Boolean(commit && s.armed) });
    if (s.engaged) {
      for (const t of s.targets) {
        t.classList.add("swipe-back");
        t.style.transform = "";
        const done = () => { t.classList.remove("swipe-back"); t.removeEventListener("transitionend", done); };
        t.addEventListener("transitionend", done);
        setTimeout(done, 400); // design-lint: allow (fallback for a transition that never ends, past --t-slow)
      }
      swipeMark.classList.add("swipe-back");
      swipeMark.style.opacity = "0";
      swipeMark.style.transform = "scale(0.6)";
      setTimeout(() => { if (!swipe) { swipeMark.hidden = true; swipeMark.classList.remove("swipe-back", "armed"); } }, 300); // design-lint: allow (hides the mark after its --t-slow fade)
    }
    if (commit && s.armed) {
      const text = swipeQuoteText(s.hit);
      if (text) composer.insertQuote(text, { focus: !s.touch, unique: true });
    }
  }

  function swipeBegin(target, x, y, touch) {
    if (swipe) return;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && sel.toString().trim()) return;
    const hit = swipeBlockAt(target);
    if (!hit) return;
    swipe = { hit, x0: x, y0: y, touch, engaged: false, armed: false, scroller: swipeScrollerWants(target.closest ? target : target.parentElement),
      targets: swipeTargets(hit), rect: null };
  }

  // Engages once the move is clearly horizontal and to the left; any clear vertical move first gives
  // the touch to the scroll view for good.
  function swipeDecide(dx, dy) {
    if (!swipe || swipe.engaged) return Boolean(swipe && swipe.engaged);
    const ax = Math.abs(dx), ay = Math.abs(dy);
    if (ay > 10 && ay >= ax) { swipe = null; return false; }
    if (ax < 10) return false;
    // A selection being made or dragged is not a swipe. (A long press that starts one cancels the
    // touch in WebKit, which ends the swipe as well.)
    const sel = window.getSelection();
    if (dx > 0 || ax < ay * 1.5 || swipe.scroller || (sel && !sel.isCollapsed && sel.toString().trim())) { swipe = null; return false; }
    swipe.engaged = true;
    swipe.rect = swipe.hit.el.getBoundingClientRect();
    hideSelectionPill();
    return true;
  }

  document.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1) { swipeEnd(false); return; }
    const t = e.touches[0];
    const edge = swipeEdge();
    if (t.clientX < edge || t.clientX > window.innerWidth - edge) return;
    swipeBegin(e.target, t.clientX, t.clientY, true);
  }, { passive: true });
  document.addEventListener("touchmove", (e) => {
    if (!swipe || !swipe.touch) return;
    if (e.touches.length !== 1) { swipeEnd(false); return; }
    const t = e.touches[0];
    const dx = t.clientX - swipe.x0, dy = t.clientY - swipe.y0;
    if (!swipeDecide(dx, dy)) return;
    if (e.cancelable) e.preventDefault();
    swipeMove(dx);
  }, { passive: false });
  document.addEventListener("touchend", () => { if (swipe && swipe.touch) swipeEnd(true); }, { passive: true });
  document.addEventListener("touchcancel", () => { if (swipe && swipe.touch) swipeEnd(false); }, { passive: true });
  // A swipe is not a tap on the link or member chip it started on.
  let swipeSwallowClick = -1e9;
  document.addEventListener("touchend", () => { if (swipe && swipe.engaged) swipeSwallowClick = performance.now(); }, { capture: true, passive: true });
  document.addEventListener("click", (e) => {
    if (performance.now() - swipeSwallowClick < 400) { e.preventDefault(); e.stopPropagation(); } // design-lint: allow (a tap's click follows its touchend within this)
  }, true);

  // Two fingers on a trackpad: wheel events with deltaX, which carry no phase. On the Mac the app
  // reads the phases of the real events and tells the page (`trackpad`) before the wheel event:
  // while the fingers are down the block follows them, however slow or still; when they lift it
  // springs back, and the momentum that follows is swallowed instead of pushing the block or
  // starting a new swipe. Without that (iPad, a mouse's side wheel) a short quiet spell ends it.
  let wheelQuiet = 0;
  let fingersDown = false;
  let wheelCoasting = false;
  function quietThen(fn) {
    clearTimeout(wheelQuiet);
    wheelQuiet = setTimeout(fn, 140); // design-lint: allow (a wheel gesture without phases has no end event; quiet this long ends it)
  }
  function trackpad(state) {
    window.SwarmTrace?.log("trackpad", { state, swipe: swipe && !swipe.touch ? Math.round(-swipe.wheelX) : undefined });
    fingersDown = state === "down";
    if (state === "down") { clearTimeout(wheelQuiet); wheelCoasting = false; return; }
    if (swipe && !swipe.touch) swipeEnd(true);
    wheelCoasting = state === "lift";
    if (wheelCoasting) quietThen(() => { wheelCoasting = false; });
  }
  window.addEventListener("wheel", (e) => {
    if (e.ctrlKey) return;
    const horizontal = Math.abs(e.deltaX) > Math.abs(e.deltaY) * 1.5;
    if (wheelCoasting) {
      if (horizontal && e.cancelable) e.preventDefault();
      quietThen(() => { wheelCoasting = false; });
      return;
    }
    if (!swipe) {
      if (!horizontal || e.deltaX <= 0) return;
      swipeBegin(e.target, 0, 0, false);
      if (!swipe) return;
      swipe.wheelX = 0;
      if (!swipeDecide(-11, 0)) return;
    } else if (swipe.touch) return;
    if (e.cancelable) e.preventDefault();
    // Never further than the rubber band can show, so a swipe back answers at once.
    swipe.wheelX = Math.max(-(SWIPE_QUOTE_AT + 4 * SWIPE_WHEEL_OVER), Math.min(0, swipe.wheelX - e.deltaX));
    swipeMove(swipe.wheelX);
    if (fingersDown) clearTimeout(wheelQuiet);
    else quietThen(() => swipeEnd(true));
  }, { passive: false });

  function pickContextAction(action) {
    const text = activeContextText;
    const code = activeContextCode;
    const turn = activeContextTurn;
    hideContextMenu();
    if (action === "reply") {
      applyQuoteReply(text);
    } else if (action === "copy" && text) {
      postToSwift({ action: "copyText", text });
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).catch(() => {});
      }
    } else if (action === "copy-md" && turn) {
      postToSwift({ action: "copyText", text: turn.md });
    } else if (action === "view-md" && turn) {
      postToSwift({ action: "showMarkdown", text: turn.md });
    } else if (action === "reasoning" && turn) {
      postToSwift({ action: "openReasoning", fromId: turn.from });
    } else if (action === "copy-code" && code) {
      postToSwift({ action: "copyText", text: code });
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(code).catch(() => {});
      }
    }
  }

  if (msgContextMenu) {
    msgContextMenu.addEventListener("mousedown", (e) => e.preventDefault());
    msgContextMenu.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-ctx-action]");
      if (btn) pickContextAction(btn.dataset.ctxAction);
    });
  }

  document.addEventListener("selectionchange", scheduleSelectionSync);
  document.addEventListener("mouseup", scheduleSelectionSync);
  document.addEventListener("keyup", scheduleSelectionSync);

  document.addEventListener("mousedown", (e) => {
    if (msgContextMenu && !msgContextMenu.hidden && !e.target.closest("#msg-context-menu")) {
      hideContextMenu();
    }
    if (selectionReplyBtn && !selectionReplyBtn.hidden && !e.target.closest("#selection-reply")) {
      // selectionchange will re-show if a new drag selection finishes
      hideSelectionPill();
    }
  });

  // Keys while the page has the keyboard focus (the transcript was clicked) and no field or button of
  // its own takes them: Enter sends the draft or stops a recording, Escape ends the composer's state.
  function pageOwnsKey() {
    const el = document.activeElement;
    return Boolean(el && el !== document.body && el !== document.documentElement &&
      (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT|BUTTON|A)$/.test(el.tagName)));
  }
  document.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229 || e.which === 229) return;
    if (e.key === "Enter" && !e.shiftKey && !e.altKey && !e.ctrlKey && !e.metaKey) {
      if (!pageOwnsKey()) {
        e.preventDefault();
        postToSwift({ action: "composerKey", key: "enter" });
      }
      return;
    }
    if (e.key !== "Escape") return;
    if (msgContextMenu && !msgContextMenu.hidden) {
      e.preventDefault();
      hideContextMenu();
      return;
    }
    if ((selectionReplyBtn && !selectionReplyBtn.hidden) || getMessageSelection()) {
      e.preventDefault();
      hideSelectionPill();
      syncNativeSelectionState(false);
      lastValidSelectionText = "";
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed) sel.removeAllRanges();
      return;
    }
    if (root.querySelector(".live-area:not(.no-card)")) {
      liveArea.dismissCard();
      e.preventDefault();
      return;
    }
    if (!pageOwnsKey()) postToSwift({ action: "composerKey", key: "escape" });
  });

  window.addEventListener("scroll", () => {
    if (isAutoScrolling) return;
    hideSelectionPill();
    if (msgContextMenu && !msgContextMenu.hidden && Math.abs(window.scrollY - contextMenuScrollY) > 6) {
      hideContextMenu();
    }
  }, { passive: true });

  window.addEventListener("blur", () => {
    hideSelectionPill();
    hideContextMenu();
  });

  // A tap or right-click on `.live-avatar` opens the native AgentMenu.
  function liveAvatarFrom(target) {
    const el = target && target.closest ? target : target && target.parentElement;
    return el && el.closest ? el.closest(".live-avatar") : null;
  }

  function openLiveAvatarMenu(avatar) {
    if (!avatar || avatar.classList.contains("pending") || appState.screen !== "chat" || !appState.sessionId || !appState.look || !appState.look.shape) return;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) sel.removeAllRanges();
    const r = avatar.getBoundingClientRect();
    postToSwift({
      action: "agentMenu",
      sessionId: appState.sessionId,
      rect: {
        x: Math.round(r.left),
        y: Math.round(r.top),
        w: Math.max(1, Math.round(r.width)),
        h: Math.max(1, Math.round(r.height)),
      },
    });
  }

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const t = e.target;
    if (!t || !t.matches) return;
    if (t.matches(".live-avatar[role=button]")) {
      e.preventDefault();
      t.click();
    }
  });

  // Context menu integration:
  // - Inside composer: keep native edit menu.
  // - Inside WKWebView with selected message text on the clicked message: keep native menu (SwarmWebView.buildMenu injects Reply).
  // - Right-click on another message while message A is selected: clear A's selection and target B.
  // - Right-click on unselected message bubble / code block (or standalone browser): show Liquid Glass Reply/Copy(/Copy Code) menu.
  // - Blank area inside WKWebView: suppress WebKit Reload menu.
  document.addEventListener("contextmenu", (e) => {
    const liveAvatar = liveAvatarFrom(e.target);
    if (liveAvatar) {
      e.preventDefault();
      openLiveAvatarMenu(liveAvatar);
      return;
    }
    // A link gets the system's link menu (open, open in browser, copy link) from ChatWebHost.
    if (nativeHandler && e.target.closest && e.target.closest("a[href]")) return;
    const msgEl = e.target.closest && e.target.closest(MSG_CONTEXT_SELECTOR);
    const codeBlockEl = e.target.closest && e.target.closest(".md-code");
    const codeText = codeBlockEl ? (codeBlockEl.querySelector("pre code")?.textContent || "") : "";
    let selInfo = getMessageSelection();
    const selInClickedMsg = Boolean(selInfo && msgEl &&
      msgEl.contains(selInfo.startEl) && msgEl.contains(selInfo.endEl));

    if (selInfo && msgEl && !selInClickedMsg) {
      const sel = window.getSelection();
      if (sel && !sel.isCollapsed) sel.removeAllRanges();
      syncNativeSelectionState(false);
      lastValidSelectionText = "";
      hideSelectionPill();
      selInfo = null;
    }

    if (nativeHandler && selInfo) {
      lastValidSelectionText = selInfo.text;
      syncNativeSelectionState(true, selInfo);
      hideSelectionPill();
      return;
    }
    if (msgEl) {
      const text = selInfo ? selInfo.text : extractMessageText(msgEl);
      if (text || codeText) {
        e.preventDefault();
        showContextMenu(e.clientX, e.clientY, text, codeText, msgEl.classList.contains("agent-body") ? turnOfMessage(msgEl) : null);
        return;
      }
    }
    if (nativeHandler) e.preventDefault();
  });

  // The iPad's trackpad selects by dragging and gets the web Reply pill; touch uses the system menu.
  document.addEventListener("pointerdown", (e) => {
    document.documentElement.classList.toggle("pointer-mouse", e.pointerType === "mouse");
  }, { passive: true, capture: true });

  // ---- Swift -> JS Message Router -------------------------------------------

  document.addEventListener("visibilitychange", () => {
    liveArea.setHidden(hostHidden || document.hidden);
  });

  function applySessionMeta(msg) {
    if (typeof msg.title === "string") appState.title = msg.title;
    if (typeof msg.isWorker === "boolean") appState.isWorker = msg.isWorker;
    if (typeof msg.readOnly === "boolean") appState.readOnly = msg.readOnly;
    if (typeof msg.readOnlyText === "string") appState.readOnlyText = msg.readOnlyText;
    if (typeof msg.hasOlder === "boolean") appState.hasOlder = msg.hasOlder;
    if (typeof msg.refreshing === "boolean") appState.refreshing = msg.refreshing;
    if (typeof msg.loading === "boolean") appState.loading = msg.loading;
    if ("error" in msg) appState.error = msg.error || null;
    if ("model" in msg) appState.model = msg.model || null;
    if (Array.isArray(msg.models)) appState.models = msg.models;
    if (typeof msg.engine === "string") appState.engine = msg.engine;
    if ("chip" in msg) appState.chip = msg.chip || null;
    const hasMembers = Array.isArray(msg.members);
    if (hasMembers) {
      appState.members = msg.members;
      const key = membersKey();
      // Another chat or a member came or went: the board's names and marks again (at most every 20 s).
      if (key !== window.SwarmMarkdown.contextKey) agentLabelsMissed();
      window.SwarmMarkdown.contextKey = key;
    }
    // The page's own look is this conversation's mark: keyed by it, so it matches its member row
    // (when it is in `members`) and never another agent's that shares its look.
    if ("look" in msg) appState.look = msg.look ? Object.assign({ conversation: appState.sessionId || "" }, msg.look) : null;
    if (hasMembers || ("look" in msg && appState.look && appState.look.shape)) {
      // Always the whole set: a mark whose agent is not in it rests.
      const batch = appState.members.slice();
      if (appState.look && appState.look.shape) batch.push(appState.look);
      window.Bloub.setMembers(batch);
    }
    if (Array.isArray(msg.artifacts)) appState.artifacts = msg.artifacts;
    if ("progress" in msg) appState.progress = msg.progress || null;
    if ("liveSummary" in msg) appState.liveSummary = msg.liveSummary || null;
    if ("nextWake" in msg) appState.nextWake = typeof msg.nextWake === "number" ? msg.nextWake : null;
    if ("nextWakeTitle" in msg) appState.nextWakeTitle = typeof msg.nextWakeTitle === "string" && msg.nextWakeTitle.trim() ? msg.nextWakeTitle.trim() : null;
    if (Array.isArray(msg.backgroundTasks)) appState.backgroundTasks = msg.backgroundTasks;
    if (typeof msg.connection === "string") renderConnection(msg.connection);

    // Support string state ("loading" | "working" | "asking" | "idle" | "error") and object state
    if (typeof msg.state === "string") {
      appState.loading = msg.state === "loading";
      if (typeof msg.working !== "boolean") appState.working = msg.state === "working";
    } else if (msg.state && typeof msg.state === "object") {
      if (typeof msg.state.working === "boolean") appState.working = msg.state.working;
      if ("question" in msg.state) appState.question = msg.state.question || null;
      if (msg.state.canSend === false) appState.readOnly = true;
      else if (msg.state.canSend === true && typeof msg.readOnly !== "boolean") appState.readOnly = false;
    }
    if (typeof msg.working === "boolean") appState.working = msg.working;
    if ("question" in msg) appState.question = msg.question || null;
    if (backBottomVisible) renderBackBottomContent(false);
  }

  /// Reconnecting or offline: a small pill floating above the composer, not in the header.
  function renderConnection(text) {
    appState.linkDown = Boolean(text);
    if (!connPill) return;
    if (connPill.textContent !== text) connPill.textContent = text;
    connPill.hidden = !text;
  }

  function rebuildSortedItems() {
    appState.itemsOrder = Array.from(appState.itemsMap.values()).sort((a, b) => a.ord - b.ord);
  }

  function handleCommand(name, payload) {
    switch (name) {
      case "menuPick":
        if (payload && payload.menu === "message") pickContextAction(payload.id);
        else if (payload && payload.menu === "selection") pickSelectionAction(payload.id);
        break;
      case "submitQueue": {
        // ⌘⏎ in a question's free-form field answers it; the composer takes it otherwise.
        const qInput = document.activeElement && document.activeElement.closest && document.activeElement.closest("[data-q-text]");
        const btn = qInput && qInput.closest(".question-card")?.querySelector("[data-q-submit]");
        if (btn && !btn.disabled) btn.click();
        else if (!qInput) postToSwift({ action: "composerKey", key: "queue" });
        break;
      }
      case "continueTurn":
        continueTurn();
        break;
      case "toggleProgress":
        liveArea.toggleCard();
        break;
      case "dismissProgress":
        liveArea.dismissCard();
        break;
      case "stop":
        requestStop();
        break;
      case "stopFailed":
        if (stopState && stopState.session === appState.sessionId && !stopState.done) {
          stopState.failed = true;
          syncStop();
          scheduleChatRender();
        }
        break;
      case "replySelection":
        applyQuoteReply(typeof payload === "string" ? payload : undefined);
        break;
      default:
        break;
    }
  }

  // Settings > Display > Text Size: scales the transcript's text, not the app's controls.
  function applyTextScale() {
    const scale = Number(appState.display.textScale) || 1;
    document.documentElement.style.setProperty("--text-scale", String(Math.min(1.5, Math.max(0.7, scale))));
  }

  function receive(rawMsg) {
    const msg = typeof rawMsg === "string" ? JSON.parse(rawMsg) : rawMsg;
    if (!msg || typeof msg !== "object") return;

    switch (msg.type) {
      case "init":
        appState.platform = msg.platform === "mac" ? "mac" : "ios";
        document.documentElement.dataset.platform = appState.platform;
        document.documentElement.dataset.phone = (typeof msg.phone === "boolean" ? msg.phone : (appState.platform === "ios" && window.innerWidth < 500)) ? "1" : "0";
        // The iPhone's composer sits concentric with the screen's corners while it rests at the bottom.
        if (typeof msg.screenRadius === "number" && msg.screenRadius > 0) {
          document.documentElement.style.setProperty("--screen-radius", `${msg.screenRadius}px`);
        }
        appState.hardwareKeyboard = typeof msg.hardwareKeyboard === "boolean"
          ? msg.hardwareKeyboard
          : (appState.platform === "mac");
        document.documentElement.dataset.hwKeyboard = appState.hardwareKeyboard ? "1" : "0";
        if (msg.display) appState.display = Object.assign({}, appState.display, msg.display);
        if (typeof msg.theme === "string") applyTheme(msg.theme);
        applyTextScale();
        syncVisualViewport();
        break;

      case "hardwareKeyboard":
        setHardwareKeyboard(Boolean(msg.connected));
        break;

      case "setTheme":
        applyTheme(msg.theme);
        break;

      case "setHidden": {
        const nextHidden = Boolean(msg.hidden);
        if (hostHidden === nextHidden) break;
        hostHidden = nextHidden;
        document.documentElement.classList.toggle("host-hidden", hostHidden);
        if (window.Bloub && window.Bloub.setPaused) window.Bloub.setPaused(hostHidden);
        liveArea.setHidden(hostHidden);
        break;
      }

      case "display":
        appState.display = Object.assign({}, appState.display, msg.display || {});
        applyTextScale();
        if (appState.screen === "chat") renderChat({});
        break;

      case "dock":
        receiveDock(msg);
        break;

      case "composerSent":
        // The draft box emptied: its room is held for the moment the sent message takes to come back,
        // so the conversation does not drop while it is on its way.
        floorKeepUntil = performance.now() + 900;
        break;

      case "inset":
        if (typeof msg.top === "number") {
          appState.insetTop = msg.top;
          document.documentElement.style.setProperty("--inset-top", `${msg.top}px`);
        }
        if (typeof msg.bottom === "number") {
          appState.insetBottom = msg.bottom;
          document.documentElement.style.setProperty("--inset-bottom", `${msg.bottom}px`);
        }
        broadcastInsetToEmbeds();
        composer.syncHeight();
        break;

      case "setArtifact":
          renderArtifact(msg);
        break;

      case "setFile":
          enterArtifactChrome();
        document.documentElement.dataset.mode = "artifact";
        appState.screen = "file";
        appState.artifactKey = "";
        root.classList.remove("artifact-kind-html");
        transcriptEl = null;
        blockNodes.clear();
        clearPendingTray();
        if (msg.theme) applyTheme(msg.theme);
        if (window.SwarmFileView) window.SwarmFileView.set(msg);
        break;

      case "fileCommand":
        if (window.SwarmFileView) window.SwarmFileView.command(msg);
        break;

      case "setSession": {
        if (window.SwarmFileView) window.SwarmFileView.clear();
        const promoted = Boolean(
          appState.screen === "chat" &&
          msg.promotedFrom &&
          appState.sessionId === msg.promotedFrom &&
          msg.sessionId &&
          msg.sessionId !== msg.promotedFrom
        );
        const changed = (appState.screen !== "chat" || appState.sessionId !== msg.sessionId) && !promoted;
        if (changed || promoted) agentLabelsMissed();
        delete document.documentElement.dataset.mode;
        root.classList.remove("artifact-kind-html");
        appState.artifactKey = "";
        appState.artifact = null;
        appState.screen = "chat";
        if (dock) dock.hidden = false;
        delete root.dataset.pane;
        appState.sessionId = msg.sessionId || null;
        window.SwarmMarkdown.sessionId = appState.sessionId;
        appState.question = null;
        appState.error = null;
        appState.loading = false;
        if (changed) {
          fromPlaceholder = false;
          appState.refreshing = false;
          appState.closedThrough = null;
          appState.progress = null;
          appState.artifacts = [];
          appState.nextWake = null;
          appState.nextWakeTitle = null;
          appState.liveSummary = null;
          appState.backgroundTasks = [];
          if (!("look" in msg)) appState.look = null;
          if (window.Bloub && window.Bloub.reset) window.Bloub.reset();
        } else if (promoted) {
          const prevPhases = sendPhasesBy.get(msg.promotedFrom);
          if (prevPhases && !sendPhasesBy.has(appState.sessionId)) {
            prevPhases.session = appState.sessionId;
            sendPhasesBy.delete(msg.promotedFrom);
            sendPhasesBy.set(appState.sessionId, prevPhases);
          }
          if (stopState && stopState.session === msg.promotedFrom) {
            stopState.session = appState.sessionId;
          }
        }
        applySessionMeta(msg);

        if (changed) {
          hideChatNav();
          floorTotal = 0;
          setFloor(0);
          openFolds.clear();
          openQuoteFolds.clear();
          const prevLive = blockNodes.get("live");
          if (prevLive) liveArea.cleanup(prevLive.el);
          blockNodes.clear();
          clearPendingTray();
          itemSeenBatch.clear();
          transcriptEl = null;
          stickToBottom = true;
          hideSelectionPill();
          hideContextMenu();
          syncNativeSelectionState(false);
          lastValidSelectionText = "";
        }

        const prevFirst = appState.itemsOrder[0] ? appState.itemsOrder[0].id : null;
        patchBatch += 1;
        appState.itemsMap.clear();
        for (const raw of (msg.items || [])) {
          const it = normalizeItem(raw);
          appState.itemsMap.set(it.id, it);
          if (!itemSeenBatch.has(it.id)) itemSeenBatch.set(it.id, patchBatch);
        }
        for (const id of Array.from(itemSeenBatch.keys())) {
          if (!appState.itemsMap.has(id)) itemSeenBatch.delete(id);
        }
        rebuildSortedItems();
        if (!appState.working) appState.closedThrough = appState.itemsOrder.at(-1)?.id;
        const nextFirst = appState.itemsOrder[0] ? appState.itemsOrder[0].id : null;
        const prepended = !changed && olderAbove(prevFirst, nextFirst);


        renderChat({ forceScrollBottom: changed, preservePrepend: prepended, noAnimate: true });
        if (changed) arrive();
        break;
      }

      case "patch": {
        if (appState.screen !== "chat") break;
        if (msg.sessionId && msg.sessionId !== appState.sessionId) break;
        const hasRemove = Array.isArray(msg.remove) && msg.remove.length > 0;
        const hasUpsert = Array.isArray(msg.upsert) && msg.upsert.length > 0;
        const checkQuestion = "question" in msg || (msg.state && typeof msg.state === "object" && "question" in msg.state);
        const checkProgress = "progress" in msg;
        const checkLiveSummary = "liveSummary" in msg;
        const checkLook = "look" in msg;
        const checkWake = "nextWake" in msg;
        const checkWakeTitle = "nextWakeTitle" in msg;
        const checkBg = Array.isArray(msg.backgroundTasks);
        const checkMembers = Array.isArray(msg.members);
        const checkArtifacts = Array.isArray(msg.artifacts);
        const prevHasOlder = appState.hasOlder;
        const prevLoading = appState.loading;
        const prevError = appState.error;
        const prevWorking = appState.working;
        const prevQuestion = checkQuestion ? JSON.stringify(appState.question) : "";
        const prevProgress = checkProgress ? JSON.stringify(appState.progress) : "";
        const prevLiveSummary = checkLiveSummary ? JSON.stringify(appState.liveSummary) : "";
        const prevLook = checkLook ? lookSig(appState.look) : "";
        const prevWake = checkWake ? appState.nextWake : null;
        const prevWakeTitle = checkWakeTitle ? appState.nextWakeTitle : null;
        const prevBg = checkBg ? JSON.stringify(appState.backgroundTasks) : "";
        const prevMembers = checkMembers ? membersKey() : "";
        const prevArtifacts = checkArtifacts ? JSON.stringify(appState.artifacts) : "";

        applySessionMeta(msg);

        const prevFirst = appState.itemsOrder[0] ? appState.itemsOrder[0].id : null;
        patchBatch += 1;
        if (hasRemove) {
          for (const id of msg.remove) {
            appState.itemsMap.delete(id);
            itemSeenBatch.delete(id);
          }
        }
        if (hasUpsert) {
          for (const raw of msg.upsert) {
            const it = normalizeItem(raw);
            appState.itemsMap.set(it.id, it);
            if (!itemSeenBatch.has(it.id)) itemSeenBatch.set(it.id, patchBatch);
          }
        }
        if (hasRemove || hasUpsert) {
          rebuildSortedItems();
        }
        // State and item events can arrive separately. Remember a finish,
        // never a new text chunk that arrived ahead of its working state.
        if (prevWorking && !appState.working) appState.closedThrough = appState.itemsOrder.at(-1)?.id;
        const nextFirst = appState.itemsOrder[0] ? appState.itemsOrder[0].id : null;
        const prepended = olderAbove(prevFirst, nextFirst);


        const nextLook = checkLook ? lookSig(appState.look) : "";
        const transcriptDirty = hasRemove || hasUpsert ||
          appState.hasOlder !== prevHasOlder ||
          appState.loading !== prevLoading ||
          appState.error !== prevError ||
          appState.working !== prevWorking ||
          (checkQuestion && JSON.stringify(appState.question) !== prevQuestion) ||
          (checkProgress && JSON.stringify(appState.progress) !== prevProgress) ||
          (checkLiveSummary && JSON.stringify(appState.liveSummary) !== prevLiveSummary) ||
          (checkLook && nextLook !== prevLook) ||
          (checkWake && appState.nextWake !== prevWake) ||
          (checkWakeTitle && appState.nextWakeTitle !== prevWakeTitle) ||
          (checkBg && JSON.stringify(appState.backgroundTasks) !== prevBg) ||
          (checkMembers && membersKey() !== prevMembers) ||
          (checkArtifacts && JSON.stringify(appState.artifacts) !== prevArtifacts);
        if (transcriptDirty) {
          scheduleChatRender({ preservePrepend: prepended });
        }
        break;
      }

      case "setHome": {
          hideChatNav();
        const changed = appState.screen !== "home";
        delete document.documentElement.dataset.mode;
        root.classList.remove("artifact-kind-html");
        appState.artifactKey = "";
        appState.artifact = null;
        appState.screen = "home";
        if (dock) dock.hidden = false;
        delete root.dataset.pane;
        appState.sessionId = null;
        window.SwarmMarkdown.sessionId = null;
        appState.artifacts = [];
        appState.itemsMap.clear();
        appState.itemsOrder = [];
        itemSeenBatch.clear();
        hideSelectionPill();
        hideContextMenu();
        syncNativeSelectionState(false);
        lastValidSelectionText = "";
        if (changed) {
          const prevLive = blockNodes.get("live");
          if (prevLive) liveArea.cleanup(prevLive.el);
          if (window.Bloub && window.Bloub.reset) window.Bloub.reset();
        }
        appState.home = {
          mode: (typeof msg.mode === "string" && msg.mode) ? msg.mode : "chat",
          model: msg.model || null,
          models: Array.isArray(msg.models) ? msg.models : [],
          engines: Array.isArray(msg.engines) ? msg.engines : [],
          chip: msg.chip || null,
          place: typeof msg.place === "string" ? msg.place : "",
          active: Array.isArray(msg.active) ? msg.active : [],
          sending: Boolean(msg.sending),
          error: msg.error || null,
        };
        renderHome();
        break;
      }

      case "command":
        handleCommand(msg.name, msg.payload);
        break;

      default:
        break;
    }
  }

  window.SwarmChat = {
    receive,
    trackpad,
    setArtifact: (msg) => receive(Object.assign({ type: "setArtifact" }, msg)),
    setFile: (msg) => receive(Object.assign({ type: "setFile" }, msg)),
    fileCommand: (msg) => receive(Object.assign({ type: "fileCommand" }, msg)),
    setTheme: (theme) => receive({ type: "setTheme", theme }),
    getState: () => ({
      platform: appState.platform,
      hardwareKeyboard: appState.hardwareKeyboard,
      hasHardwareKeyboard: hasHardwareKeyboard(),
      theme: effectiveTheme(),
      screen: appState.screen,
      sessionId: appState.sessionId,
      working: appState.working,
      openFolds: Array.from(openFolds),
      stickToBottom,
      // True while the spacer is giving its room back, so a test can tell the turn's own frames
      // and scrolls (nothing may move) from the ease's that follow it (`easeFloor`).
      floorEasing,
      itemCount: appState.itemsOrder.length,
      artifactCount: appState.artifacts.length,
      embedCount: liveEmbeds.size,
      pendingCount: lastPendingCount,
      kbOpen: lastKbOpen,
      dock: Object.assign({}, dockState),
    }),
  };

  // Notify Swift or enter standalone preview mode
  const initialParams = new URLSearchParams(location.search);
  const initialMode = initialParams.get("mode");
  if (initialMode === "artifact") {
    enterArtifactChrome();
    appState.screen = initialMode;
  }

  if (nativeHandler) {
    postToSwift({ action: "ready" });
  } else {
    document.documentElement.classList.add("standalone");
    window.SwarmMarkdown.allowDemoEmbed = true;
    const platform = initialParams.get("platform") || (window.innerWidth >= 700 ? "mac" : "ios");
    const hwParam = initialParams.get("hwKeyboard");
    const theme = initialParams.get("theme");
    const initMsg = { type: "init", platform };
    if (theme) initMsg.theme = theme;
    if (hwParam === "1" || hwParam === "true") initMsg.hardwareKeyboard = true;
    else if (hwParam === "0" || hwParam === "false") initMsg.hardwareKeyboard = false;
    receive(initMsg);
    const demoName = initialParams.get("demo") || (initialMode === "artifact" ? "none" : "chat");
    if (demoName !== "none") {
      fetch(`demo/${demoName}.json`)
        .then((r) => r.json())
        .then((payload) => {
          if (Array.isArray(payload)) {
            for (const msg of payload) receive(msg);
          } else {
            receive(payload);
          }
        })
        .catch(() => {});
    }
  }
})();
