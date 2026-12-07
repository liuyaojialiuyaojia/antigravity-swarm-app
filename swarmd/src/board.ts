// The board itself: agents, posts, conversations, the wake rule and the nine tools.
// It knows nothing about Workers; hub.ts gives it SQLite and the runners' sockets.

import { channelOf, cut, mentions, parseModel, sameEngineFamily, slug, stamp, uniqueName } from "./text";
import type { EngineInfo } from "./text";

export type Row = Record<string, any>;
export interface Sql { exec(query: string, ...bindings: any[]): { toArray(): Row[] } }
/** The runners' connections, by machine name. */
export interface Link {
  connected(machine: string): boolean; send(machine: string, message: object): boolean;
  /** The default cloud machine, when known from hub state before its next hello. */
  defaultMachine?(): string | undefined;
  /** Configured repository names from `environment.repos` (for `spawn(repo=...)`). */
  repos?(): string[];
  /** Asks to be woken (`due`) at this time, in ms, if nothing earlier is set. */
  alarm?(at: number): void;
}

const PAGE = 30;
/** Auto-resume cap for turns interrupted by a machine/runner restart or engine crash (`agy restarted`). */
const AUTO_RESUME_MAX = 2;
const AUTO_RESUME_WINDOW = 30 * 60_000;
/** A turn the runner could not hand over (machine busy switching accounts, runner unreachable) is sent again after
 *  RETRY_BASE, doubling each time, at most RETRY_MAX times; then it waits for the next thing that wakes the agent. */
const RETRY_BASE = 5_000;
const RETRY_MAX = 6;
/** Grace window so a delayed `own_turn` arriving right after an app Stop still respects the stop. */
const STOP_GRACE = 30_000;

/** How many agents outside the caller's group `agents` lists, one line each. */
const OTHERS = 60;
const SYSTEM = "agentix";
const USER = "user";
const NO_REPLY_RE = /^[\s`*_]*NO_REPLY/;
const NO_REPLY_FAKE = /<USER_REQUEST>|<ADDITIONAL_METADATA>|New posts for you on the board/;

/** A NO_REPLY the model wrote on past (app-bugs#167/#168): on a long context Antigravity sometimes misses the end of
 *  the turn after it and invents board input (`NO_REPLYCP\n<USER_REQUEST>\nNew posts for you…`) for hundreds of
 *  thousands of tokens. Kept, or handed to a new conversation, it makes the next silent turns do the same. */
export function noReplyRunaway(text: string): boolean {
  const m = NO_REPLY_RE.exec(text);
  if (!m) return false;
  const rest = text.slice(m[0].length);
  if (NO_REPLY_FAKE.test(rest)) return true;
  if (/^[A-Za-z0-9]/.test(rest) && (rest.includes("\n") || rest.length > 8)) return true;
  return rest.replace(/[^\p{L}\p{N}]+/gu, "").length > 48;
}

/** What is kept of a step: a runaway NO_REPLY is kept as the plain NO_REPLY it meant. */
function cleanStep(role: string, text: string): string {
  return role === "assistant" && noReplyRunaway(text) ? "NO_REPLY" : text;
}
/** Cap non-user subscription wakes per (agent, channel, sender) within a short window to break ping-pong loops. */
const SUB_LOOP_MAX = 8;
const SUB_LOOP_WINDOW = 5 * 60_000;

// An agent's `name` column is its id: unique, what `to` and every tool's `agent` argument use. `display_name` is
// what the app calls it (the id when empty), `brief_title` one line on what it is doing, shown under the name.
const SCHEMA = `
CREATE TABLE IF NOT EXISTS agents (
  name TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, parent TEXT, channel TEXT NOT NULL,
  machine TEXT NOT NULL, cwd TEXT NOT NULL, engine TEXT NOT NULL, model TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '', brief_title TEXT NOT NULL DEFAULT '', session_id TEXT, working INTEGER NOT NULL DEFAULT 0, turn INTEGER NOT NULL DEFAULT 0,
  delivered INTEGER NOT NULL, wait_channel TEXT, wait_since INTEGER, last_post INTEGER,
  created INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
  pin_pending INTEGER NOT NULL DEFAULT 0, pinned REAL NOT NULL DEFAULT 0,
  look TEXT NOT NULL DEFAULT '{}', archive_pending INTEGER NOT NULL DEFAULT 0,
  taken TEXT, stopped_at INTEGER NOT NULL DEFAULT 0, resumes TEXT NOT NULL DEFAULT '[]',
  chat_step INTEGER NOT NULL DEFAULT 0, repo TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS posts (seq INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, sender TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS posts_channel ON posts (channel, n);
CREATE TABLE IF NOT EXISTS mentions (name TEXT NOT NULL, seq INTEGER NOT NULL, PRIMARY KEY (name, seq)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS subscriptions (agent TEXT NOT NULL, channel TEXT NOT NULL, sender TEXT NOT NULL DEFAULT '', since INTEGER NOT NULL, once INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, wakes TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (agent, channel, sender)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS subscriptions_channel ON subscriptions (channel, sender);
CREATE TABLE IF NOT EXISTS steps (agent TEXT NOT NULL, step INTEGER NOT NULL, role TEXT NOT NULL, tool TEXT, text TEXT NOT NULL, ts INTEGER NOT NULL, key TEXT, PRIMARY KEY (agent, step)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS steps_key ON steps (agent, key) WHERE key IS NOT NULL;
CREATE TABLE IF NOT EXISTS inbox (id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, text TEXT NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS progress (agent TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seen (agent TEXT NOT NULL, channel TEXT NOT NULL, PRIMARY KEY (agent, channel)) WITHOUT ROWID;
-- Posts written for later (the post tool's at), sent by due() when their time comes.
CREATE TABLE IF NOT EXISTS later (id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT NOT NULL, channel TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, recipients TEXT NOT NULL, at INTEGER NOT NULL);
-- Conversations an agent left by moving, and the agent they belonged to. Their machine is told to archive and unpin
-- them on every hello for a week, so the message is not lost when that machine was offline or its link dropped at the
-- time of the move. The row outlives that week: the app resolves a conversation://<retired id> an older message
-- still carries to the agent that wrote it, and opens the conversation it has now (app-bugs#114).
CREATE TABLE IF NOT EXISTS retired (session TEXT PRIMARY KEY, machine TEXT NOT NULL, at INTEGER NOT NULL, agent TEXT);
CREATE TABLE IF NOT EXISTS machines (name TEXT PRIMARY KEY, home TEXT NOT NULL, engines TEXT NOT NULL, seen INTEGER NOT NULL, is_default INTEGER NOT NULL DEFAULT 0);
`;

const STATUSES = ["pending", "working", "completed", "cancelled"];
export interface Step {
  id: string; title: string; status: string; indent?: number; involved?: string[];
  count?: { current: number; total: number; unit: string }; progress?: number; eta?: number; path?: string;
  /** When the step last changed, in seconds: the app greys a working step's figures that have gone stale. */
  updated: number;
}
export interface Progress { updated: number; groups: { title: string; steps: Step[] }[] }

export class Refusal extends Error {}
const refuse = (message: string): never => { throw new Refusal(message); };

/** A title or name: one line, at most 80 characters. */
function oneLine(value: unknown): string {
  return String(value ?? "").replace(/\s+/g, " ").trim().slice(0, 80);
}

function integer(value: unknown, name: string): number | undefined {
  if (value === undefined || value === null || value === "") return undefined;
  const n = Number(value);
  return Number.isInteger(n) && n >= 0 ? n : refuse(`${name} must be a whole number`);
}

function list(value: unknown): string[] {
  if (value === undefined || value === null) return [];
  return (Array.isArray(value) ? value.map(String) : String(value).split(/[\s,]+/)).filter(Boolean);
}

/** claude-code-2 and claude-code are one engine with two accounts; so are antigravity and antigravity-2. */
function family(engine: string): string {
  return engine.startsWith("claude") ? "claude" : engine.startsWith("antigravity") ? "antigravity" : engine;
}

function integers(value: unknown, name: string): number[] | undefined {
  if (value === undefined || value === null) return undefined;
  return list(value).map((x) => integer(x, name) as number);
}

export class Board {
  constructor(private sql: Sql, private link: Link, private now: () => number = Date.now) {
    sql.exec(SCHEMA);
    try { sql.exec("ALTER TABLE agents ADD COLUMN chat_step INTEGER NOT NULL DEFAULT 0"); } catch { /* already present */ }
    try { sql.exec("ALTER TABLE agents ADD COLUMN retries INTEGER NOT NULL DEFAULT 0"); } catch { /* already present */ }
    try { sql.exec("ALTER TABLE agents ADD COLUMN retry_at INTEGER NOT NULL DEFAULT 0"); } catch { /* already present */ }
    try { sql.exec("ALTER TABLE agents ADD COLUMN repo TEXT NOT NULL DEFAULT ''"); } catch { /* already present */ }
    // A table from before its newest column, in a database that already holds rows: asking for the column is
    // how this knows, since a Durable Object's SQLite answers no PRAGMA. Once it is there, nothing throws.
    let retiredMigrated = true;
    try { sql.exec("SELECT agent FROM retired LIMIT 0"); } catch { retiredMigrated = false; }
    if (!retiredMigrated) {
      sql.exec("ALTER TABLE retired ADD COLUMN agent TEXT");
      this.backfillRetired();
    }
    // Migrate legacy single-channel wait registrations into one-shot subscriptions.
    for (const w of this.all("SELECT name, wait_channel, wait_since FROM agents WHERE wait_channel IS NOT NULL")) {
      this.sql.exec(
        "INSERT OR IGNORE INTO subscriptions (agent, channel, sender, since, once, created) VALUES (?, ?, '', ?, 1, ?)",
        w.name, w.wait_channel, Number(w.wait_since) || 0, this.now(),
      );
      this.sql.exec("UPDATE agents SET wait_channel = NULL, wait_since = NULL WHERE name = ?", w.name);
    }
  }

  private all(query: string, ...bindings: any[]): Row[] { return this.sql.exec(query, ...bindings).toArray(); }
  private one(query: string, ...bindings: any[]): Row | undefined { return this.all(query, ...bindings)[0]; }

  // Records --------------------------------------------------------------------------------------

  agent(name: string): Row | undefined { return this.one("SELECT * FROM agents WHERE name = ?", name); }
  /** The agent whose conversation this is. */
  bySession(session: string): Row | undefined { return this.one("SELECT * FROM agents WHERE session_id = ?", session); }
  /** The number of a channel's newest post. */
  head(channel: string): number { return this.one("SELECT max(n) AS n FROM posts WHERE channel = ?", channel)?.n ?? 0; }
  /** The global seq of a channel's newest post. */
  private headSeq(channel: string): number { return this.one("SELECT max(seq) AS seq FROM posts WHERE channel = ?", channel)?.seq ?? 0; }
  /** The board's newest post, in the order agents never see. */
  private top(): number { return this.one("SELECT max(seq) AS seq FROM posts")?.seq ?? 0; }
  /** An agent has seen a channel once it has read it, posted in it or been handed a post from it. */
  private touch(agent: string, channel: string): void { this.sql.exec("INSERT OR IGNORE INTO seen (agent, channel) VALUES (?, ?)", agent, channel); }
  /** A post as agents cite it: its number inside `home`, channel#n elsewhere. */
  private cite(p: Row, home: string): number | string { return p.channel === home ? p.n : `${p.channel}#${p.n}`; }
  private chatChannel(a: Row): string { return String(a.channel || a.name); }
  private isNoReply(text: string): boolean { return NO_REPLY_RE.test(text); }
  private isSystemInput(text: string): boolean {
    const t = text.trim();
    return !t || t.startsWith("New posts for you") || t.startsWith("[agentix]");
  }
  private subsOf(agent: string): Row[] {
    return this.all("SELECT * FROM subscriptions WHERE agent = ? ORDER BY created, channel, sender", agent);
  }
  private matchingSubscribers(channel: string, sender: string, exclude: Set<string>): string[] {
    const rows = this.all(
      "SELECT DISTINCT agent FROM subscriptions WHERE channel = ? AND (sender = '' OR sender = ?) ORDER BY agent",
      channel, sender,
    );
    return rows.map((r) => String(r.agent)).filter((name) => !exclude.has(name));
  }
  private formatSub(s: Row): string {
    const parts = [s.sender ? `from ${s.sender}` : "", s.once ? "once" : ""].filter(Boolean);
    return parts.length ? `${s.channel} (${parts.join(", ")})` : String(s.channel);
  }

  machines(): Record<string, { home: string; engines: Record<string, EngineInfo> }> {
    return Object.fromEntries(this.all("SELECT * FROM machines ORDER BY name").map((m) => [m.name, { home: m.home, engines: JSON.parse(m.engines) }]));
  }

  /** The machines of the conversations the user started himself (no agent above it), the newest first. */
  topMachines(): string[] {
    return this.all("SELECT machine FROM agents WHERE parent IS NULL GROUP BY machine ORDER BY max(created) DESC").map((r) => String(r.machine));
  }

  /** How many agents are working on each machine. */
  busy(): Record<string, number> {
    return Object.fromEntries(this.all("SELECT machine, sum(working) AS n FROM agents WHERE archived = 0 GROUP BY machine").map((r) => [r.machine, Number(r.n) || 0]));
  }

  /** Each agent's id by the id of its conversation. */
  idsBySession(): Record<string, string> {
    return Object.fromEntries(this.all("SELECT session_id, name FROM agents WHERE session_id IS NOT NULL").map((a) => [a.session_id, a.name]));
  }

  /** Conversation ids of every worker agent (under a parent): never top-level rows in the sidebar. */
  workerSessions(): Set<string> {
    return new Set(
      this.all("SELECT session_id FROM agents WHERE parent IS NOT NULL AND session_id IS NOT NULL")
        .map((a) => String(a.session_id)),
    );
  }

  /** The machine that runs the conversation with this id, when it is an agent's. */
  machineOf(session: string): string | undefined {
    return this.one("SELECT machine FROM agents WHERE session_id = ?", session)?.machine;
  }

  state(a: Row): string {
    return !this.link.connected(a.machine) ? "offline" : a.working ? "working" : "idle";
  }

  /** An agent as tools show it: a list item of two lines.
   *  - parser (Parser): idle, under lead, waiting on login-timeout. 排查登录超时的根因
   *    mac:~/w, claude-code/opus, last post login-timeout#2, conversation 3f2a… */
  record(a: Row, me?: Row): string {
    const last = a.last_post && this.one("SELECT channel, n FROM posts WHERE seq = ?", a.last_post);
    const where = [
      `${a.machine}:${a.cwd}`, `${a.engine}/${a.model}`, last ? `last post ${this.cite(last, "")}` : "",
      a.session_id ? `conversation ${a.session_id}` : "",
    ].filter(Boolean).join(", ");
    return `${this.line(a, me)}\n  ${where}`;
  }

  /** The first line of a record, alone for agents outside the caller's group.
   *  - parser (Parser): idle, under lead. 排查登录超时的根因 */
  private line(a: Row, me?: Row): string {
    const label = [a.display_name && a.display_name !== a.name ? a.display_name : "", me?.name === a.name ? "you" : ""].filter(Boolean).join(", ");
    // What a monitor needs to see that nobody holds a piece of work: how long an idle agent has been quiet, and
    // whether it has a wake-up of its own coming.
    const wake = this.one("SELECT min(at) AS at FROM later WHERE sender = ? AND recipients LIKE ?", a.name, `%"${a.name}"%`)?.at as number | null;
    const last = this.one("SELECT max(ts) AS ts FROM steps WHERE agent = ?", a.name)?.ts as number | null;
    const quiet = !a.working && last ? Math.floor((this.now() - last) / 60_000) : 0;
    const subs = this.subsOf(a.name);
    const subText = !subs.length ? ""
      : subs.length <= 3 ? `subscribed to ${subs.map((s) => this.formatSub(s)).join(", ")}`
      : `subscribed to ${subs.slice(0, 2).map((s) => this.formatSub(s)).join(", ")} and ${subs.length - 2} more`;
    const state = [
      this.state(a), a.parent ? `under ${a.parent}` : "", subText,
      quiet >= 30 ? `quiet for ${quiet >= 120 ? `${Math.floor(quiet / 60)} h` : `${quiet} min`}` : "",
      wake ? `wakes itself at ${stamp(wake)}` : "",
      a.archived ? "archived" : a.archive_pending ? "archiving when turn ends" : "",
    ].filter(Boolean).join(", ");
    return `- @${a.name}${label ? ` (${label})` : ""}: ${state}.${a.brief_title ? ` ${a.brief_title}` : ""}`;
  }

  private availableRepos(): string[] {
    const raw = this.link.repos?.() ?? [];
    const out: string[] = [];
    const seen = new Set<string>();
    for (const r of raw) {
      const name = String(r ?? "").trim();
      if (!name || name.toLowerCase() === "none" || seen.has(name)) continue;
      seen.add(name);
      out.push(name);
    }
    return out;
  }

  private create(base: string, from: Row | null, place: { machine: string; path: string }, model: { engine: string; model: string }, channel: string | null, repo = ""): Row {
    const name = uniqueName(base, (n) => !!this.agent(n));
    const token = [...crypto.getRandomValues(new Uint8Array(20))].map((b) => b.toString(16).padStart(2, "0")).join("");
    const cwd = repo ? `~/worktrees/${name}/${repo}` : place.path;
    this.sql.exec(
      "INSERT INTO agents (name, token, parent, channel, machine, cwd, engine, model, repo, delivered, created) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
      name, token, from?.name ?? null, channel ?? "", place.machine, cwd, model.engine, model.model, repo, this.top(), this.now(),
    );
    return this.agent(name)!;
  }

  /** Every new agent starts in the default cloud machine's home (`~`): prefer the machine whose hello marked
   *  `default`, falling back to an online machine (caller's machine first) or the caller's own machine. */
  private defaultPlace(own: Row | null): { machine: string; path: string } {
    const rows = this.all("SELECT name, is_default, seen FROM machines ORDER BY is_default DESC, seen DESC");
    const known = new Set(rows.map((r) => String(r.name)));
    const fixed = rows.find((r) => r.is_default)?.name as string | undefined;
    if (fixed) return { machine: fixed, path: "~/workspace" };
    const hinted = this.link.defaultMachine?.();
    if (hinted && known.has(hinted)) return { machine: hinted, path: "~/workspace" };
    if (own && known.has(own.machine) && this.link.connected(own.machine)) return { machine: own.machine, path: "~/workspace" };
    const online = rows.find((r) => this.link.connected(String(r.name)))?.name as string | undefined;
    if (online) return { machine: online, path: "~/workspace" };
    if (own && known.has(own.machine)) return { machine: own.machine, path: "~/workspace" };
    if (rows[0]) return { machine: String(rows[0].name), path: "~/workspace" };
    return refuse("no machine has connected yet");
  }

  private model(input: unknown, own: Row | null, machine: string): { engine: string; model: string } {
    const engines = this.machines()[machine]?.engines ?? {};
    const model = parseModel(input as string | undefined, own && { engine: own.engine, model: own.model }, engines);
    const known = Object.entries(engines).flatMap(([engine, info]) => info.models.map((m) => `${engine}/${m}`)).join(", ");
    if (typeof model === "string") return refuse(`${model}. ${machine} has: ${known || "no engines"}`);
    if (!(model.engine in engines)) return refuse(`${machine} does not run ${model.engine}. It has: ${known || "no engines"}`);
    return model;
  }

  // Posts and waking -----------------------------------------------------------------------------

  /** Appends a post and wakes whoever it is addressed to, and whoever subscribes to it. An @name in the text
   *  calls nobody. Returns its number in the channel, each addressee's state before waking, and any subscribers woken. */
  post(sender: string, channel: string, title: string, text: string, to: string[], self = false): { seq: number; to?: Record<string, string>; sub?: string[] } {
    const n = this.head(channel) + 1;
    const seq: number = this.one("INSERT INTO posts (channel, n, sender, title, text, ts) VALUES (?, ?, ?, ?, ?, ?) RETURNING seq", channel, n, sender, title, text, this.now())!.seq;
    this.sql.exec("UPDATE agents SET last_post = ? WHERE name = ?", seq, sender);
    this.touch(sender, channel);
    const states: Record<string, string> = {};
    const wake: string[] = [];
    const ids = to.map((t) => t.replace(/^@/, "").trim()).filter(Boolean).map((t) => this.find(t)?.name ?? t);
    for (const name of new Set(ids)) {
      if (name === sender && !self) continue;
      const a = this.agent(name);
      states[name] = a ? this.state(a) : "unknown";
      if (!a) continue;
      // An archived worker woken into another channel adopts that channel for future the user chats.
      if (a.parent && a.archived && a.channel !== channel) {
        this.sql.exec("UPDATE agents SET channel = ? WHERE name = ?", channel, a.name);
      }
      this.sql.exec("INSERT OR IGNORE INTO mentions (name, seq) VALUES (?, ?)", name, seq);
      wake.push(name);
    }
    const subWake = this.matchingSubscribers(channel, sender, new Set([sender, ...wake]));
    for (const name of subWake) wake.push(name);
    for (const name of wake) this.pump(name);
    for (const lead of new Set([sender, ...wake].map((n) => this.lead(n)).filter(Boolean))) this.show(lead as string);
    return { seq: n, to: Object.keys(states).length ? states : undefined, sub: subWake.length ? subWake : undefined };
  }

  /** Records a the user <-> agent dialogue turn in the agent's channel. Direct the user messages never wake the target
   *  agent again (it already received the message natively), but do wake matching subscribers. */
  private recordChat(sender: string, channel: string, text: string, to: string[], skipWake?: string): void {
    const trimmed = text.trim();
    if (!trimmed || !channel) return;
    const n = this.head(channel) + 1;
    const seq: number = this.one(
      "INSERT INTO posts (channel, n, sender, title, text, ts) VALUES (?, ?, ?, '', ?, ?) RETURNING seq",
      channel, n, sender, trimmed, this.now(),
    )!.seq;
    if (sender !== USER) this.sql.exec("UPDATE agents SET last_post = ? WHERE name = ?", seq, sender);
    this.touch(sender, channel);
    for (const name of new Set(to)) {
      this.sql.exec("INSERT OR IGNORE INTO mentions (name, seq) VALUES (?, ?)", name, seq);
      if (name !== USER) this.touch(name, channel);
    }
    const exclude = new Set<string>([sender, ...(skipWake ? [skipWake] : [])]);
    const wake = this.matchingSubscribers(channel, sender, exclude);
    for (const name of wake) this.pump(name);
    for (const lead of new Set([sender, ...to, ...wake].filter((x) => x !== USER).map((x) => this.lead(x)).filter(Boolean))) {
      this.show(lead as string);
    }
  }

  /** Records the agent's final visible reply to the user when a turn finishes normally (skipping NO_REPLY). */
  private recordFinalReply(a: Row): void {
    const turnStart = Number(this.one("SELECT max(step) AS step FROM steps WHERE agent = ? AND role IN ('user', 'system')", a.name)?.step ?? 0);
    const floor = Math.max(Number(a.chat_step) || 0, turnStart);
    const last = this.one(
      "SELECT step, text FROM steps WHERE agent = ? AND role = 'assistant' AND step > ? ORDER BY step DESC LIMIT 1",
      a.name, floor,
    );
    if (!last) return;
    this.sql.exec("UPDATE agents SET chat_step = ? WHERE name = ?", last.step, a.name);
    const text = String(last.text ?? "").trim();
    if (!text || this.isNoReply(text)) return;
    this.recordChat(a.name, this.chatChannel(a), text, [USER]);
  }

  /** Sends the posts whose time has come and returns when the next one is due, in ms, or null. */
  due(): number | null {
    const rows = this.all("SELECT * FROM later WHERE at <= ? ORDER BY at, id", this.now());
    for (const p of rows) {
      this.sql.exec("DELETE FROM later WHERE id = ?", p.id);
      // A post one wrote for later may be addressed to oneself: that is how an agent sets its own wake-up.
      if (this.one("SELECT 1 FROM agents WHERE name = ? AND archived = 0", p.sender)) this.post(p.sender, p.channel, p.title, p.text, JSON.parse(p.recipients), true);
    }
    if (rows.length) this.names();
    // Undelivered turns whose backoff is over: send them again.
    for (const r of this.all("SELECT name FROM agents WHERE retry_at > 0 AND retry_at <= ?", this.now())) {
      this.sql.exec("UPDATE agents SET retry_at = 0 WHERE name = ?", r.name);
      this.pump(r.name, true);
    }
    const at = this.one("SELECT min(at) AS at FROM (SELECT at FROM later UNION ALL SELECT retry_at AS at FROM agents WHERE retry_at > 0)")?.at;
    return at ?? null;
  }

  // The group as the app shows it ----------------------------------------------------------------

  /** An agent's group is everyone under the conversation the user started: the agents it started, and theirs. */
  private group(lead: string): Row[] {
    return this.all(
      "SELECT * FROM agents WHERE name IN (WITH RECURSIVE tree(name) AS (SELECT ? UNION SELECT a.name FROM agents a JOIN tree t ON a.parent = t.name) SELECT name FROM tree) ORDER BY created",
      lead,
    );
  }

  /** The agent whose conversation the app shows a group under: the one at the top, which nobody started. */
  lead(name: string): string | undefined {
    let a = this.agent(name);
    for (let i = 0; a?.parent && i < 50; i++) a = this.agent(a.parent) ?? { ...a, parent: null };
    return a?.name;
  }

  /** Names an agent's conversation in the app after its board name, at once: the sidebar row, the chat's title capsule and
   *  the member rows all read the conversation's title, which otherwise stays the engine's own summary of the first message
   *  (2026-12-01: an agent renamed itself Personal and the app kept "个人事务协调总控接管"). The title is the one the user
   *  sets with Rename in the app, so the later rename wins; an empty name gives the engine's title back. */
  private retitle(name: string): void {
    const a = this.agent(name);
    if (a?.session_id) this.link.send(a.machine, { type: "organize", session: a.session_id, title: a.display_name });
  }

  /** Every agent's conversation, display name, and earliest scheduled wake (unix seconds), to one machine or all:
   *  the runner turns an @id an agent writes into a link to that conversation, whichever group or machine it is in,
   *  and shows an upcoming wake beside the agent's resting avatar. Sent whole, on hello and when any of those change. */
  names(machine?: string): void {
    const wakes = new Map<string, { at: number; title: string }>();
    for (const row of this.all(
      "SELECT l.recipients, l.at, l.title FROM later l JOIN agents s ON s.name = l.sender WHERE l.at > ? AND s.archived = 0 ORDER BY l.at",
      this.now(),
    )) {
      for (const raw of JSON.parse(row.recipients) as string[]) {
        const cleaned = String(raw).replace(/^@/, "").trim();
        const name = this.find(cleaned)?.name ?? cleaned;
        if (name && !wakes.has(name)) {
          wakes.set(name, { at: Math.round(row.at / 1000), title: String(row.title ?? "").trim() });
        }
      }
    }
    const agents = Object.fromEntries(this.all("SELECT name, session_id, display_name FROM agents WHERE session_id IS NOT NULL")
      .map((a) => [a.name, {
        session: a.session_id,
        label: a.display_name || undefined,
        wake: wakes.get(a.name)?.at,
        wake_title: wakes.get(a.name)?.title || undefined,
      }]));
    for (const m of machine ? [machine] : Object.keys(this.machines())) if (this.link.connected(m)) this.link.send(m, { type: "names", agents });
  }

  /** Sends a group (its members, the posts of the channels they were started in) to the lead's machine, where the runner shows it the
   *  way it shows an Antigravity swarm. A whole snapshot each time, so a lost one is made up by the next. */
  show(leadName: string): void {
    const lead = this.agent(leadName);
    if (!lead?.session_id || !this.link.connected(lead.machine)) return;
    const members = this.group(lead.name).filter((m) => m.name !== lead.name);
    if (!members.length) return;
    const channels = [...new Set(members.map((m) => m.channel).filter(Boolean))];
    const posts = channels.length
      ? this.all(
          `SELECT * FROM posts p WHERE p.channel IN (SELECT value FROM json_each(?))
             AND p.sender != ? AND NOT EXISTS (SELECT 1 FROM mentions m WHERE m.seq = p.seq AND m.name = ?)
           ORDER BY p.seq DESC LIMIT 300`,
          JSON.stringify(channels), USER, USER,
        ).reverse()
      : [];
    this.link.send(lead.machine, {
      type: "swarm", session: lead.session_id, name: lead.name, title: lead.brief_title, model: lead.model,
      members: members.map((m) => ({
        name: m.name, display_name: m.display_name || undefined, brief_title: m.brief_title || undefined, session: m.session_id, model: m.model,
        archived: m.archived ? true : undefined,
        pinned: m.pinned && !m.archived ? m.pinned : undefined,
        // A worker started by another worker: the app draws who sits under whom. Under the lead it is left out.
        parent: m.parent && m.parent !== lead.name ? m.parent : undefined,
      })),
      posts: posts.map((p) => ({
        seq: p.seq, agent: p.sender, title: p.title || undefined, time: new Date(p.ts).toISOString(),
        // The app reads who a post is for from @names at its start, as in an Antigravity swarm.
        text: [...this.all("SELECT name FROM mentions WHERE seq = ? ORDER BY name", p.seq).map((m) => `@${m.name}`).filter((at) => !p.text.includes(at)), p.text].join(" "),
      })),
    });
  }

  // Progress: what an agent says of its own work, step by step ----------------------------------------

  /** An agent's progress as stored. */
  progressOf(name: string): Progress | null {
    const row = this.one("SELECT body FROM progress WHERE agent = ?", name);
    return row ? JSON.parse(row.body) : null;
  }

  /** Sends an agent's progress to its machine, where the runner shows it in the agent's conversation. */
  tell(name: string): void {
    const a = this.agent(name);
    if (!a?.session_id || !this.link.connected(a.machine)) return;
    const progress = this.progressOf(a.name);
    if (progress) this.link.send(a.machine, { type: "progress", session: a.session_id, progress });
  }

  /** Stores an agent's progress and returns it as the checklist The user sees:
   *  - [ ] 改连接池 (fix), working: 3/8 files, parser */
  private keep(me: Row, progress: Progress): string {
    this.sql.exec("INSERT INTO progress (agent, body) VALUES (?, ?) ON CONFLICT (agent) DO UPDATE SET body = excluded.body", me.name, JSON.stringify(progress));
    this.tell(me.name);
    const box: Record<string, string> = { pending: "[ ]", working: "[ ]", completed: "[x]", cancelled: "[-]" };
    const groups = progress.groups.map((g) => [
      ...(g.title ? [`## ${g.title}`] : []),
      ...g.steps.map((s) => {
        const extra = [
          s.count ? `${s.count.current}/${s.count.total} ${s.count.unit}`.trim() : "",
          s.progress !== undefined ? `${Math.round(s.progress * 100)}%` : "",
          s.eta ? `expected ${stamp(s.eta * 1000)}` : "",
          s.involved?.length ? s.involved.join(", ") : "",
          s.path ? `output ${s.path}` : "",
        ].filter(Boolean).join(", ");
        const state = s.status === "working" || s.status === "cancelled" ? `, ${s.status}` : "";
        return `${s.indent ? "  " : ""}- ${box[s.status]} ${s.title} (${s.id})${state}${extra ? `${state ? ":" : ","} ${extra}` : ""}`;
      }),
    ].join("\n"));
    return `Progress saved. The user sees:\n\n${groups.join("\n\n")}`;
  }

  /** One step as given to a tool, checked. At most one of count, progress and eta is kept, in that order. */
  private progressStep(raw: Row, id: string, before?: Step): Step {
    const title = oneLine(raw.title ?? before?.title);
    if (!title) refuse("every step needs a title");
    const status = String(raw.status ?? before?.status ?? "pending");
    if (!STATUSES.includes(status)) refuse(`status is one of ${STATUSES.join(", ")}`);
    const step: Step = { id, title, status, updated: 0 };
    const indent = raw.indent === undefined ? before?.indent : integer(raw.indent, "indent");
    if (indent) step.indent = 1;
    const involved = raw.involved === undefined ? before?.involved : list(raw.involved).map((n) => this.find(n)?.name ?? n.replace(/^@/, ""));
    if (involved?.length) step.involved = involved;
    const given = (k: string) => raw[k] !== undefined && raw[k] !== null && raw[k] !== "";
    const fresh = given("count") || given("progress") || given("eta");
    const from = fresh ? raw : before ?? {};
    if (given("count") || (!fresh && before?.count)) {
      const c = from.count as Row;
      const current = Number(c?.current), total = Number(c?.total);
      if (!Number.isFinite(current) || !Number.isFinite(total) || total <= 0) refuse("count needs current and total, as numbers");
      step.count = { current, total, unit: oneLine(c.unit).slice(0, 16) };
    } else if (given("progress") || (!fresh && before?.progress !== undefined)) {
      const p = Number(from.progress);
      if (!(p >= 0 && p <= 1)) refuse("progress is a number from 0 to 1");
      step.progress = p;
    } else if (given("eta") || (!fresh && before?.eta)) {
      const at = typeof from.eta === "number" ? from.eta * 1000 : Date.parse(String(from.eta));
      if (!Number.isFinite(at)) refuse("eta is a time such as 2026-11-30T14:30+08:00");
      step.eta = Math.round(at / 1000);
    }
    const path = raw.path === undefined ? before?.path : String(raw.path ?? "").trim();
    if (path) step.path = path.slice(0, 400);
    const same = before && JSON.stringify({ ...before, updated: 0 }) === JSON.stringify(step);
    step.updated = same ? before.updated : Math.round(this.now() / 1000);
    return step;
  }

  /** Posts as a reader in `home` sees them, oldest first: a heading with the post's number (#12 in its own channel,
   *  channel#12 in another) and title, a line with sender, addressees and time, then the text as written. The runner
   *  reads them back the same way (runner.py md_posts). */
  private posts(rows: Row[], home: string): string {
    return rows.map((p) => {
      const to = this.all("SELECT name FROM mentions WHERE seq = ? ORDER BY name", p.seq).map((m) => m.name);
      const ref = p.channel === home ? `#${p.n}` : `${p.channel}#${p.n}`;
      return `## ${ref}${p.title ? ` ${p.title}` : ""}\nFrom ${p.sender}${to.length ? ` to ${to.join(", ")}` : ""}, ${stamp(p.ts)}\n\n${p.text}`;
    }).join("\n\n");
  }

  /** Starts a turn for an idle agent when something is due to it: the user's own messages first, then posts. */
  pump(name: string, retrying = false): void {
    const a = this.agent(name);
    if (!a || a.working || !this.link.connected(a.machine)) return;
    // Backing off after an undelivered turn: due() sends it again when the time comes.
    if (Number(a.retry_at) > this.now()) return;
    const direct = this.all("SELECT id, text FROM inbox WHERE agent = ? ORDER BY id", name);
    // An agent moved to another engine has no conversation there yet: its first turn starts
    // with the handoff, at once, whether or not anything else is due.
    const handoff = a.session_id ? null : this.one("SELECT text FROM steps WHERE agent = ? AND (key = 'engine' OR key LIKE 'move:%') AND step = (SELECT max(step) FROM steps WHERE agent = ?)", name, name)?.text as string | undefined;
    // A turn cut short by a restart: resume it before anything new arrives.
    const resumed = handoff || !a.session_id ? undefined : this.one("SELECT text FROM steps WHERE agent = ? AND key LIKE 'resume:%' AND step = (SELECT max(step) FROM steps WHERE agent = ?)", name, name)?.text as string | undefined;
    const intro = handoff ? this.handoff(a, handoff) : resumed;
    let text: string;
    let delivered: number = a.delivered;
    const prevSubs = this.subsOf(name);
    let subUpdates: { channel: string; sender: string; remove?: boolean; since?: number; wakes?: string }[] = [];
    if (intro) {
      text = intro;
    } else if (direct.length) {
      text = direct.map((d) => d.text).join("\n\n");
    } else {
      const due = this.all(
        // Direct mentions (never the user's own direct messages to this agent, which it already got natively;
        // self-addressed scheduled wake-ups still match) OR matching channel subscriptions (never self, never
        // the user's direct messages in this agent's own conversation).
        `SELECT p.*,
           (p.seq > ? AND p.sender != ? AND EXISTS (SELECT 1 FROM mentions m WHERE m.name = ? AND m.seq = p.seq)) AS is_direct
         FROM posts p
         WHERE (
           (p.seq > ? AND p.sender != ? AND EXISTS (SELECT 1 FROM mentions m WHERE m.name = ? AND m.seq = p.seq))
           OR (
             p.sender != ?
             AND NOT (p.sender = ? AND EXISTS (SELECT 1 FROM mentions m WHERE m.name = ? AND m.seq = p.seq))
             AND EXISTS (
               SELECT 1 FROM subscriptions s
               WHERE s.agent = ? AND s.channel = p.channel AND (s.sender = '' OR s.sender = p.sender) AND p.seq > s.since
             )
           )
         )
         ORDER BY p.seq LIMIT ?`,
        a.delivered, USER, name,
        a.delivered, USER, name,
        name, USER, name, name,
        PAGE + 1,
      );
      if (!due.length) return;
      const batch = due.slice(0, PAGE);
      delivered = Math.max(delivered, batch[batch.length - 1].seq);
      for (const channel of new Set(batch.map((p) => p.channel))) this.touch(name, channel);
      const isSubOnly = batch.every((p) => !p.is_direct);
      const loopNotices: string[] = [];
      const now = this.now();
      for (const s of prevSubs) {
        const matched = batch.filter((p) =>
          p.channel === s.channel
          && (!s.sender || s.sender === p.sender)
          && p.seq > s.since
          && p.sender !== name
          && !(p.sender === USER && this.one("SELECT 1 FROM mentions WHERE name = ? AND seq = ?", name, p.seq)),
        );
        if (!matched.length) continue;
        const maxSeq = matched[matched.length - 1].seq as number;
        if (s.once) {
          subUpdates.push({ channel: s.channel, sender: s.sender, remove: true });
          continue;
        }
        // Short-window loop breaker for agent-to-agent subscriptions (never throttle human messages from user).
        if (isSubOnly && s.sender !== USER && matched.every((p) => p.sender !== USER)) {
          const recent = this.parseWindow(s.wakes, now, SUB_LOOP_WINDOW);
          recent.push(now);
          if (recent.length >= SUB_LOOP_MAX) {
            subUpdates.push({ channel: s.channel, sender: s.sender, remove: true });
            loopNotices.push(`[agentix] Unsubscribed from ${this.formatSub(s)} after ${SUB_LOOP_MAX} subscription wakes in 5 minutes to prevent a loop; subscribe again if still needed.`);
            continue;
          }
          subUpdates.push({ channel: s.channel, sender: s.sender, since: maxSeq, wakes: JSON.stringify(recent) });
        } else {
          subUpdates.push({ channel: s.channel, sender: s.sender, since: maxSeq });
        }
      }
      const selfWake = batch.every((p) => p.sender === name);
      text = (selfWake
        ? `New posts for you on the board, ${name} (scheduled wake-up). Answer on the board with the post tool if anyone needs to act. Only end your turn once your work is done (or while waiting on a background task): your final message goes to the user, so if there is nothing to add for them, end with only NO_REPLY.\n\n`
        : `New posts for you on the board, ${name}. Answer on the board with the post tool. Do not stop early on unfinished work—NO_REPLY only replaces your final message to the user once your work is done (or while waiting on a background task/reply): if there is nothing to add for them, the message is not for them, or they asked you to stay quiet, end with only NO_REPLY.\n\n`)
        + this.posts(batch, "")
        + (due.length > PAGE ? "\n\nMore posts came than fit here: read their channels for the rest." : "")
        + (loopNotices.length ? `\n\n${loopNotices.join("\n")}` : "");
    }
    // The standing instructions reach the model outside the conversation: Claude Code reads them from the MCP server,
    // Antigravity from the mcp-instructions SessionStart hook (plugins/_mcp_instructions_hook.py).
    const leadName = this.lead(name);
    const lead = leadName && leadName !== name ? this.agent(leadName) : null;
    const sent = this.link.send(a.machine, {
      type: "send", agent: name, turn: a.turn + 1, engine: a.engine, cwd: a.cwd, model: a.model,
      ...(a.repo ? { repo: a.repo } : {}),
      session_id: a.session_id, text,
      // For a new conversation, carry its swarm ownership, display name and initial pin right in `send`
      // so the runner classifies it as a worker (and pins it under its lead) before the first list push.
      ...(!a.session_id ? {
        worker: Boolean(a.parent),
        swarm: lead?.session_id ?? null,
        ...(a.display_name ? { title: a.display_name } : {}),
        pinned: Boolean((a.pin_pending || a.pinned) && !a.archived && !a.archive_pending),
      } : {}),
      // The user's own words, held while the agent was busy, stay his message in its transcript; posts do not. The first
      // posts of an agent that has never had a conversation hold its brief, which its transcript shows as where it starts.
      by: resumed ? "runner" : direct.length && !intro ? null : !intro && !a.session_id ? "brief" : "board",
    });
    if (!sent) return;
    const taken = { delivered: a.delivered, subs: prevSubs, inbox: intro ? [] : direct.map((d) => d.text) };
    this.sql.exec("UPDATE agents SET taken = ? WHERE name = ?", JSON.stringify(taken), name);
    if (intro) {}  // what was due stays due: it comes in the next turn
    else if (direct.length) this.sql.exec("DELETE FROM inbox WHERE agent = ? AND id <= ?", name, direct[direct.length - 1].id);
    else {
      for (const u of subUpdates) {
        if (u.remove) this.sql.exec("DELETE FROM subscriptions WHERE agent = ? AND channel = ? AND sender = ?", name, u.channel, u.sender);
        else if (u.wakes !== undefined) this.sql.exec("UPDATE subscriptions SET since = max(since, ?), wakes = ? WHERE agent = ? AND channel = ? AND sender = ?", u.since, u.wakes, name, u.channel, u.sender);
        else this.sql.exec("UPDATE subscriptions SET since = max(since, ?) WHERE agent = ? AND channel = ? AND sender = ?", u.since, name, u.channel, u.sender);
      }
    }
    this.sql.exec("UPDATE agents SET working = 1, turn = turn + 1, delivered = ?, stopped_at = 0 WHERE name = ?", delivered, name);
    // A resend of an undelivered turn carries the same input: its transcript already shows it once.
    const resend = Number(a.retries) > 0 && this.one("SELECT text FROM steps WHERE agent = ? AND role = 'user' ORDER BY step DESC LIMIT 1", name)?.text === text;
    if (!resend) this.step(name, "user", null, text, null);
    // Archive only files a worker away: whatever wakes it brings it back under its lead (or cancels a pending archive).
    if (a.archived) this.archive(this.agent(name)!, false, true);
    else if (a.archive_pending && !retrying && !resumed) this.sql.exec("UPDATE agents SET archive_pending = 0 WHERE name = ?", name);
  }

  /** Every move an agent ever made is in its record, as the line `move` wrote: the conversations it left before this
   *  database kept them. Run once, when the `agent` column arrives, so older messages naming a retired conversation
   *  resolve too. The time is the move's, so the week of archive messages in `hello` stays over for them. */
  private backfillRetired(): void {
    for (const r of this.all("SELECT agent, text, ts FROM steps WHERE key LIKE 'move:%'")) {
      const old = /\(?conversation ([A-Za-z0-9][A-Za-z0-9_-]+)\)/.exec(String(r.text ?? ""));
      if (!old || old[1] === "none") continue;
      const machine = this.agent(String(r.agent))?.machine;
      if (!machine) continue;
      // The row may still be there from the week of archive messages, with no agent on it yet.
      this.sql.exec("INSERT INTO retired (session, machine, at, agent) VALUES (?, ?, ?, ?) "
                    + "ON CONFLICT (session) DO UPDATE SET agent = excluded.agent",
                    old[1], machine, Number(r.ts) || 0, r.agent);
    }
  }

  /** Moves an idle agent to another engine, machine or directory. A conversation cannot cross engines, machines or
   *  directories, so the agent keeps its id, channels and record on the board and gets a new conversation, which
   *  starts at once with the handoff. The old conversation is cancelled (its timers die with it) and archived in the app. */
  private move(a: Row, place: { machine: string; path: string }, model: { engine: string; model: string }): void {
    const placeChanged = place.machine !== a.machine || place.path !== a.cwd;
    const summary = placeChanged
      ? `Moved from ${a.machine}:${a.cwd} (${a.engine}/${a.model}, conversation ${a.session_id ?? "none"}) to ${place.machine}:${place.path} (${model.engine}/${model.model}).`
      : `Moved from ${a.engine}/${a.model} (conversation ${a.session_id ?? "none"}) to ${model.engine}/${model.model}.`;
    if (a.session_id) {
      this.link.send(a.machine, { type: "cancel", agent: a.name, session_id: a.session_id });
      this.link.send(a.machine, { type: "organize", session: a.session_id, archived: true, pinned: false });
      this.sql.exec("INSERT OR REPLACE INTO retired (session, machine, at, agent) VALUES (?, ?, ?, ?)", a.session_id, a.machine, this.now(), a.name);
    }
    this.sql.exec(
      "UPDATE agents SET machine = ?, cwd = ?, engine = ?, model = ?, session_id = NULL WHERE name = ?",
      place.machine, place.path, model.engine, model.model, a.name,
    );
    this.step(a.name, "system", null, summary, `move:${this.now()}`);
    this.pump(a.name);
  }

  /** The first turn of a new conversation that takes over an agent on another engine: the old conversation's record
   *  from the board is in it, so the new one starts informed instead of paging through read_conversation. */
  private handoff(a: Row, moved: string): string {
    const record = this.transcript(a.name);
    return [
      `[agentix] You are ${a.name}${a.display_name ? ` (${a.display_name})` : ""} on the board: ${a.brief_title || "no brief title yet"}. ${moved} `
        + "This is a new conversation that takes over from the old one: you do not remember it, but its record is below and the work is yours now.",
      "Take over its role, the open work and every promise it made. Timers and background waits of the old conversation stopped with it: set "
        + "again with your own tools whatever is still due. Where it used tools you do not have, use your own equivalents. "
        + (record.omitted
          ? `The record leaves out tool results and the oldest steps (1 to ${record.omitted}); read_conversation(agent="${a.name}", steps=[...]) fetches any step in full when you need it.`
          : `The record leaves out tool results; read_conversation(agent="${a.name}", steps=[...]) fetches any step in full when you need it.`),
      "Anything addressed to you meanwhile arrives in your next turn. End this turn with two or three lines to the user: what you hold and what comes next.",
      record.text,
    ].join("\n\n");
  }

  /** An agent's conversation as the board recorded it, for the conversation that takes over: the latest turns in
   *  full (tool calls as one line each), before them each turn's input and final reply, shortened; what does not fit
   *  is left out from the oldest end. */
  transcript(name: string, full = 40_000, short = 30_000): { text: string; omitted: number } {
    const rows = this.all("SELECT step, role, tool, text, ts FROM steps WHERE agent = ? ORDER BY step", name)
      .map((r): Row => ({ ...r, text: cleanStep(String(r.role), String(r.text)) }));  // a runaway kept before it was cleaned
    // Turns: each starts at an input (a user step); system notes stand on their own.
    const turns: Row[][] = [];
    for (const r of rows) {
      if (r.role === "user" || r.role === "system" || !turns.length) turns.push([r]);
      else turns[turns.length - 1].push(r);
    }
    const clip = (text: string, limit: number) => text.length <= limit ? text : `${text.slice(0, limit)} … (step cut, ${text.length} characters in full)`;
    const input = (r: Row, limit: number) => {
      const t = String(r.text);
      // An earlier handoff or move notice carries a record of its own: its first lines are enough.
      if (t.startsWith("[agentix]")) return clip(t, 400);
      return clip(t, t.startsWith("New posts for you") ? limit : limit * 2);
    };
    const head = (r: Row) => `### step ${r.step}, ${r.role === "user" ? (String(r.text).startsWith("New posts for you") || String(r.text).startsWith("[agentix]") ? "board" : "the user") : r.role}, ${stamp(r.ts)}`;
    const whole = (turn: Row[]) => turn.map((r) => r.role === "tool"
      ? `- ${r.tool ?? "tool"} (step ${r.step}): ${clip(String(r.text).replace(/\s+/g, " "), 240)}`
      : `${head(r)}\n${r.role === "user" ? input(r, 6000) : clip(String(r.text), 6000)}`).join("\n\n");
    const brief = (turn: Row[]) => {
      const said = turn.filter((r) => r.role === "assistant");
      const tools = turn.filter((r) => r.role === "tool").length;
      const first = turn[0];
      const parts = [`${head(first)}\n${first.role === "user" ? input(first, 1500) : clip(String(first.text), 1500)}`];
      if (said.length) parts.push(`${head(said[said.length - 1])}${tools ? ` (after ${tools} tool calls)` : ""}\n${clip(String(said[said.length - 1].text), 2000)}`);
      return parts.join("\n\n");
    };
    const recent: string[] = [], earlier: string[] = [];
    let used = 0, i = turns.length - 1;
    for (; i >= 0; i--) {
      const text = whole(turns[i]);
      if (used + text.length > full && recent.length) break;
      recent.unshift(text);
      used += text.length;
    }
    used = 0;
    for (; i >= 0; i--) {
      const text = brief(turns[i]);
      if (used + text.length > short) break;
      earlier.unshift(text);
      used += text.length;
    }
    const omitted = i >= 0 ? turns[i][turns[i].length - 1].step : 0;
    // Its own posts are what it told others, and a tool call shows only their title: the latest ones go in whole.
    const posts = this.all("SELECT * FROM posts WHERE sender = ? ORDER BY seq DESC LIMIT 12", name).reverse()
      .map((p) => ({ ...p, text: clip(String(p.text), 3000) }));
    const text = [
      `# Record of the old conversation (${rows.length} steps)`,
      ...(omitted ? [`Steps 1 to ${omitted} are left out here.`] : []),
      ...(earlier.length ? ["## Earlier turns: input and final reply", ...earlier] : []),
      "## The latest turns in full", ...recent,
      ...(posts.length ? ["## Its latest posts on the board", this.posts(posts, "")] : []),
    ].join("\n\n");
    return { text, omitted };
  }

  // Runner messages ------------------------------------------------------------------------------

  /** Scope legacy transcript step keys (`h-<itemId>`) to the active conversation so keys never collide across sessions. */
  private static scopeStepKey(key: unknown, sessionId: unknown): string | null {
    if (key === undefined || key === null) return null;
    const raw = String(key);
    if (!raw) return null;
    const sid = typeof sessionId === "string" ? sessionId.trim() : "";
    if (sid && raw.startsWith("h-") && raw.length > 2 && !raw.includes(":")) {
      return `h-${sid}:${raw.slice(2)}`;
    }
    return raw;
  }

  step(agent: string, role: string, tool: string | null, text: string, key: string | null): boolean {
    text = cleanStep(role, text);
    if (key) {
      // Only match keys within the current conversation (after the last engine/move migration), so an unscoped or
      // reused key from a new conversation can never overwrite history from an earlier one.
      const floor = this.one(
        "SELECT max(step) AS step FROM steps WHERE agent = ? AND (key = 'engine' OR key LIKE 'move:%')",
        agent,
      )?.step ?? 0;
      const old = this.one(
        "SELECT step FROM steps WHERE agent = ? AND key = ? AND step > ? ORDER BY step DESC LIMIT 1",
        agent, key, floor,
      );
      if (old) {
        this.sql.exec("UPDATE steps SET text = ?, tool = coalesce(?, tool) WHERE agent = ? AND step = ?", text, tool, agent, old.step);
        return false;
      }
    }
    const next = (this.one("SELECT max(step) AS step FROM steps WHERE agent = ?", agent)?.step ?? 0) + 1;
    this.sql.exec("INSERT INTO steps (agent, step, role, tool, text, ts, key) VALUES (?, ?, ?, ?, ?, ?, ?)", agent, next, role, tool, text, this.now(), key);
    return true;
  }

  private static isRestartError(error: unknown): boolean {
    return String(error ?? "").trim().toLowerCase() === "agy restarted";
  }

  private parseWindow(raw: unknown, now: number, windowMs: number): number[] {
    try {
      const parsed = JSON.parse(String(raw || "[]"));
      if (!Array.isArray(parsed)) return [];
      return parsed.map(Number).filter((ts) => Number.isFinite(ts) && ts > now - windowMs);
    } catch {
      return [];
    }
  }

  private parseResumes(raw: unknown, now: number): number[] {
    return this.parseWindow(raw, now, AUTO_RESUME_WINDOW);
  }

  private restoreTaken(agent: string, raw: unknown): void {
    const t = JSON.parse(String(raw));
    this.sql.exec("UPDATE agents SET delivered = ? WHERE name = ?", t.delivered, agent);
    if (Array.isArray(t.subs)) {
      for (const s of t.subs) {
        this.sql.exec(
          "INSERT OR REPLACE INTO subscriptions (agent, channel, sender, since, once, created, wakes) VALUES (?, ?, ?, ?, ?, ?, ?)",
          agent, s.channel, s.sender ?? "", s.since ?? 0, s.once ? 1 : 0, s.created ?? this.now(), s.wakes ?? "[]",
        );
      }
    } else if (t.wait_channel) {
      this.sql.exec(
        "INSERT OR REPLACE INTO subscriptions (agent, channel, sender, since, once, created) VALUES (?, ?, '', ?, 1, ?)",
        agent, t.wait_channel, t.wait_since ?? 0, this.now(),
      );
    }
    for (const text of t.inbox ?? []) this.sql.exec("INSERT INTO inbox (agent, text, ts) VALUES (?, ?, ?)", agent, text, this.now());
  }

  private resumeNotice(reason: "runner_restart" | "agy_restart", attempt: number): string {
    const why = reason === "agy_restart" ? "引擎进程（agy/Claude）重启" : "机器或服务重启";
    return `[agentix] 上一轮因${why}中途中断，系统已自动续跑（30 分钟内第 ${attempt}/${AUTO_RESUME_MAX} 次）。请先核对重启前已完成到哪一步、避免重复发帖或重复执行对外操作，未完成的部分接着做完；若重启前刚好已做完，直接收尾即可。`;
  }

  /** Handles a turn cut short by a runner/machine restart or an engine (`agy restarted`) crash.
   *  Manually stopped turns are never resumed; exceeding AUTO_RESUME_MAX within AUTO_RESUME_WINDOW
   *  stops auto-resuming, records a visible error (and notifies the parent for board workers). */
  private handleInterruptedTurn(a: Row, reason: "runner_restart" | "agy_restart"): boolean {
    this.sql.exec("UPDATE agents SET working = 0, stopped_at = 0 WHERE name = ?", a.name);
    if (a.archived || Number(a.stopped_at) > 0) return false;
    const now = this.now();
    const recent = this.parseResumes(a.resumes, now);
    if (recent.length >= AUTO_RESUME_MAX) {
      this.sql.exec("UPDATE agents SET resumes = ? WHERE name = ?", JSON.stringify(recent), a.name);
      const why = reason === "agy_restart" ? "引擎进程重启" : "机器或服务重启";
      const msg = `回合因${why}中断，30 分钟内已自动续跑 ${AUTO_RESUME_MAX} 次，已停止自动续跑。请检查当前进度后手动继续。`;
      this.step(a.name, "system", null, msg, null);
      if (a.session_id && this.link.connected(a.machine)) {
        this.link.send(a.machine, { type: "error", session: a.session_id, text: msg });
      }
      if (a.parent && a.channel) {
        this.post(
          SYSTEM,
          a.channel,
          `${a.name} 的回合多次被中断`,
          `@${a.name} 的回合因${why}中断，30 分钟内已达到自动续跑上限（${AUTO_RESUME_MAX} 次），已停止自动续跑。请检查其进度后决定是否继续。`,
          [a.parent],
        );
      }
      return false;
    }
    recent.push(now);
    this.sql.exec("UPDATE agents SET resumes = ? WHERE name = ?", JSON.stringify(recent), a.name);
    if (!a.session_id && a.taken) {
      this.restoreTaken(a.name, a.taken);
      this.step(a.name, "system", null, `Turn interrupted before session started (${reason}), retrying (${recent.length}/${AUTO_RESUME_MAX}).`, null);
      return true;
    }
    if (!a.session_id) return false;
    this.step(a.name, "system", null, this.resumeNotice(reason, recent.length), `resume:${now}:${a.turn}:${recent.length}`);
    return true;
  }

  /** A runner connected: remember what it offers, resume turns cut short by a restart, deliver what waited. */
  hello(machine: string, m: Row): void {
    if (m.default) {
      this.sql.exec("UPDATE machines SET is_default = 0 WHERE name != ?", machine);
      this.sql.exec(
        "INSERT INTO machines (name, home, engines, seen, is_default) VALUES (?, ?, ?, ?, 1) ON CONFLICT (name) DO UPDATE SET home = excluded.home, engines = excluded.engines, seen = excluded.seen, is_default = 1",
        machine, m.home ?? "~", JSON.stringify(m.engines ?? {}), this.now(),
      );
    } else {
      this.sql.exec(
        "INSERT INTO machines (name, home, engines, seen, is_default) VALUES (?, ?, ?, ?, 0) ON CONFLICT (name) DO UPDATE SET home = excluded.home, engines = excluded.engines, seen = excluded.seen, is_default = CASE WHEN ? THEN machines.is_default ELSE 0 END",
        machine, m.home ?? "~", JSON.stringify(m.engines ?? {}), this.now(), m.on_demand ? 1 : 0,
      );
    }
    const busyOnly = new Set<string>(m.busy ?? []);
    const ownSet = new Set<string>(m.own ?? []);
    for (const a of this.all("SELECT * FROM agents WHERE machine = ?", machine)) {
      let retrying = false;
      if (a.working === 1 && !busyOnly.has(a.name) && a.session_id && ownSet.has(a.session_id)) {
        // Runner-only restart while agyhost kept the turn alive: link now tracks it via `own` and ends it with `own_end`.
        this.sql.exec("UPDATE agents SET working = 2 WHERE name = ?", a.name);
      } else if ((a.working === 1 || a.working === 2) && !busyOnly.has(a.name) && !(a.session_id && ownSet.has(a.session_id))) {
        retrying = this.handleInterruptedTurn(a, "runner_restart");
      }
      this.pump(a.name, retrying);
      this.finishTurn(a.name);
      if (!a.parent) this.show(a.name);
      this.tell(a.name);
    }
    // Every conversation this machine should keep archived, at any age: one left by a move, and an archived agent's. A
    // disk rebuilt from R2 brought back unarchived and pinned what was archived after its last turn (app-bugs#172).
    const archived = this.all(
      "SELECT session FROM retired WHERE machine = ? UNION SELECT session_id AS session FROM agents WHERE machine = ? AND archived = 1 AND session_id IS NOT NULL",
      machine, machine,
    ).map((r) => String(r.session));
    if (archived.length) this.link.send(machine, { type: "archived", sessions: archived });
    // Past the week of archive messages a row only maps its old conversation to its agent: it goes when that agent does.
    this.sql.exec("DELETE FROM retired WHERE at <= ? AND (agent IS NULL OR agent NOT IN (SELECT name FROM agents))",
                  this.now() - 7 * 86400_000);
    this.names(machine);
  }

  /** A new conversation of an agent takes the look, place and pin its agent had: the first one of a spawned agent
   *  asked to be pinned, and the one a move starts. */
  private dress(a: Row, machine: string, session: string): void {
    const look = JSON.parse(a.look || "{}");
    const pin = a.archived || a.archive_pending ? 0 : a.pinned || (a.pin_pending ? this.now() / 1000 : 0);
    if (Object.keys(look).length || pin) this.link.send(machine, { type: "organize", session, ...look, ...(pin ? { pinned: pin } : {}) });
  }

  receive(machine: string, m: Row): void {
    if (m.type === "hello") return this.hello(machine, m);
    if (m.type === "engines") {
      this.sql.exec("UPDATE machines SET engines = ? WHERE name = ?", JSON.stringify(m.engines), machine);
      return;
    }
    // What a runner says of a turn the user started from the app names the conversation, not the agent. Such a turn
    // is `working = 2`: nothing is delivered to the agent until it ends, as in a turn started from here.
    const a = m.agent ? this.agent(m.agent) : this.one("SELECT * FROM agents WHERE session_id = ? AND machine = ?", m.session_id, machine);
    if (!a || a.machine !== machine) return;
    if (m.type === "title") {  // the conversation's own title, from its engine: for an agent that was given no brief title
      if (a.brief_title) return;
      this.sql.exec("UPDATE agents SET brief_title = ? WHERE name = ?", String(m.title).slice(0, 80), a.name);
      return this.show(this.lead(a.name)!);
    }
    if (m.type === "model") {
      // The conversation moved to another model by itself (Claude Code retried a refused turn on its fallback model,
      // or the user switched it in the app): the agent is on that model now, or its next turn would switch it back.
      const model = String(m.model ?? "");
      if (model === a.model || !this.machines()[machine]?.engines?.[a.engine]?.models.includes(model)) return;
      this.sql.exec("UPDATE agents SET model = ? WHERE name = ?", model, a.name);
      return this.show(this.lead(a.name)!);
    }
    if (!m.agent) {
      if (m.type === "own_end") {
        if (a.working !== 2) return;
        let retrying = false;
        if (m.stop === "error" && Board.isRestartError(m.error)) {
          retrying = this.handleInterruptedTurn(a, "agy_restart");
        } else {
          this.sql.exec("UPDATE agents SET working = 0, stopped_at = 0 WHERE name = ?", a.name);
          if (m.stop !== "error" && m.stop !== "cancelled") this.recordFinalReply(this.agent(a.name)!);
        }
        this.pump(a.name, retrying);
        this.finishTurn(a.name);
        return;
      }
      if (!a.working) {
        const keepStop = Number(a.stopped_at) > 0 && this.now() - Number(a.stopped_at) < STOP_GRACE;
        this.sql.exec("UPDATE agents SET working = 2, stopped_at = ? WHERE name = ?", keepStop ? a.stopped_at : 0, a.name);
        // the user wrote to an archived (or pending-archive) agent in the app: bring it back / cancel pending archive.
        if (a.archived) this.archive(this.agent(a.name)!, false);
        else if (a.archive_pending) this.sql.exec("UPDATE agents SET archive_pending = 0 WHERE name = ?", a.name);
      }
      if (m.type !== "step") return;
    }
    if (m.type === "session") {
      this.sql.exec("UPDATE agents SET session_id = ?, pin_pending = 0 WHERE name = ?", m.session_id, a.name);
      if (a.session_id !== m.session_id) this.dress(a, machine, m.session_id);
      if (a.display_name) this.retitle(a.name);
      this.names();
      this.show(this.lead(a.name)!);
      this.tell(a.name);
    }

    else if (m.type === "step") {
      const text = String(m.text ?? "");
      const inserted = this.step(a.name, m.role, m.tool ?? null, text, Board.scopeStepKey(m.key, m.session_id ?? a.session_id));
      if (inserted && m.role === "user" && !this.isSystemInput(text)) {
        this.recordChat(USER, this.chatChannel(a), text, [a.name], a.name);
      }
    }
    else if (m.type === "turn_end") {
      if (m.turn !== a.turn) return;
      let retrying = false;
      if (m.stop === "error" && m.undelivered && a.taken) {
        this.sql.exec("UPDATE agents SET working = 0, stopped_at = 0 WHERE name = ?", a.name);
        // The runner could not hand the input over: put back what the turn took and send it again after a backoff.
        this.restoreTaken(a.name, a.taken);
        const retries = Number(a.retries) + 1;
        const error = cut(String(m.error ?? "unknown error"), 300);
        if (retries > RETRY_MAX) {
          // Out of tries: what it was given stays due and goes with the next thing that wakes it.
          this.sql.exec("UPDATE agents SET retries = 0, retry_at = 0 WHERE name = ?", a.name);
          this.step(a.name, "system", null, `Not delivered after ${RETRY_MAX} tries, stopped retrying: ${error}`, null);
          if (a.parent && a.channel) this.post(SYSTEM, a.channel, `${a.name} 的输入送不进去`, `${a.name} could not be given its input after ${RETRY_MAX} tries and stopped retrying; it is kept and goes with the next post to it: ${error}`, [a.parent]);
        } else {
          const at = this.now() + RETRY_BASE * 2 ** (retries - 1);
          this.sql.exec("UPDATE agents SET retries = ?, retry_at = ? WHERE name = ?", retries, at, a.name);
          if (retries === 1) this.step(a.name, "system", null, `Not delivered, sending again shortly: ${error}`, null);
          this.link.alarm?.(at);
          return;  // a pending archive waits for the resend to finish
        }
        this.finishTurn(a.name);
        return;
      }
      if (Number(a.retries) || Number(a.retry_at)) this.sql.exec("UPDATE agents SET retries = 0, retry_at = 0 WHERE name = ?", a.name);
      if (m.stop === "error" && Board.isRestartError(m.error)) {
        retrying = this.handleInterruptedTurn(a, "agy_restart");
      } else if (m.stop === "error") {
        this.sql.exec("UPDATE agents SET working = 0, stopped_at = 0 WHERE name = ?", a.name);
        // The input reached the conversation: no automatic resend, and whoever started the agent hears about it once.
        this.step(a.name, "system", null, `Turn failed: ${m.error ?? "unknown error"}`, null);
        if (a.parent && a.channel) this.post(SYSTEM, a.channel, `${a.name} 的回合失败`, `${a.name}'s turn failed and what it was given was not resent: ${cut(String(m.error ?? "unknown error"), 300)}`, [a.parent]);
      } else {
        this.sql.exec("UPDATE agents SET working = 0, stopped_at = 0 WHERE name = ?", a.name);
        if (m.stop !== "cancelled") this.recordFinalReply(this.agent(a.name)!);
      }
      this.pump(a.name, retrying);
      this.finishTurn(a.name);
    }
  }

  // the user's side (the app) -----------------------------------------------------------------------

  /** A new top-level agent in its own channel, started by the user's first message. */
  start(input: { name?: string; text: string; cwd?: string; model: string }): Row {
    const place = this.defaultPlace(null);
    const a = this.create(input.name || this.id(), null, place, this.model(input.model, null, place.machine), null);
    this.say(a.name, input.text);
    return this.agent(a.name)!;
  }

  /** A conversation that reached the board on its own: one the user started in the app (the runner reports it once it
   *  exists), or any conversation that has the agentix plugin and called a board tool or started (the plugin's MCP
   *  server and hooks). It becomes the same top-level agent `start` makes, once: asked again for the same conversation,
   *  the agent it already is. `name` is the older way, an agent asked for before its conversation existed. */
  adopt(machine: string, input: { name?: string; cwd?: string; engine?: string; model?: string; session_id?: string; display_name?: string }): Row {
    const sid = input.session_id ? String(input.session_id) : "";
    // A conversation an agent left when it moved stays left: a late call from it (a cron still running in the old
    // engine process) once took dx-km-watch back to it, with the new engine's name and the old model (app-bugs#155).
    if (sid && this.isRetired(sid) && !this.bySession(sid)) refuse(`conversation ${sid} was retired when its agent moved`);
    if (input.name) {
      const a = this.existing(input.name);
      // The board starts an agent's conversation and learns its id later: only an agent without one takes it, and only
      // a conversation of its own engine.
      if (sid && a.session_id && a.session_id !== sid) return { name: a.name };
      if (input.engine && family(String(input.engine)) !== family(String(a.engine))) return { name: a.name };
      this.sql.exec("UPDATE agents SET session_id = ?, model = ?, pin_pending = 0 WHERE name = ?", String(input.session_id), String(input.model || a.model), a.name);
      if (a.session_id !== String(input.session_id)) this.dress(a, a.machine, String(input.session_id));
      this.names();
      return { name: a.name };
    }
    const known = input.session_id ? this.bySession(String(input.session_id)) : undefined;
    if (known) {
      if (input.model && input.model !== known.model) this.sql.exec("UPDATE agents SET model = ? WHERE name = ?", String(input.model), known.name);
      return { name: known.name };
    }
    const rawCwd = String(input.cwd || "~/workspace");
    const normCwd = (machine === this.link.defaultMachine?.() && (rawCwd === "~/Projects" || rawCwd.startsWith("~/Projects/")))
      ? "~/workspace"
      : rawCwd;
    const a = this.create(this.id(), null, { machine, path: normCwd }, { engine: String(input.engine || "unknown"), model: String(input.model ?? "") }, null);
    if (input.display_name) this.sql.exec("UPDATE agents SET display_name = ? WHERE name = ?", oneLine(input.display_name), a.name);
    if (input.session_id) {
      this.sql.exec("UPDATE agents SET session_id = ? WHERE name = ?", String(input.session_id), a.name);
      this.show(a.name);
      this.names();
    }
    return { name: a.name };
  }

  /** A conversation an agent left by moving to another engine, machine or folder. */
  isRetired(sid: string): boolean {
    return Boolean(this.one("SELECT 1 FROM retired WHERE session = ?", sid));
  }

  /** A top-level agent's name, which is also its channel, is only an id: five random letters that can be said (tovik). */
  private id(): string {
    const letters = "bdfgklmnprstvzaeiou";
    return [...crypto.getRandomValues(new Uint8Array(5))].map((b, i) => letters[i % 2 ? 14 + (b % 5) : b % 14]).join("");
  }

  say(name: string, text: string): void {
    const a = this.agent(name);
    this.sql.exec("INSERT INTO inbox (agent, text, ts) VALUES (?, ?, ?)", name, text, this.now());
    if (a && !this.isSystemInput(text)) this.recordChat(USER, this.chatChannel(a), text, [a.name], a.name);
    this.pump(name);
  }

  /** Admin-only: move an idle agent to another machine, directory, or engine/model via Board.move() handoff. */
  adminMove(name: string, opts: { machine?: string; cwd?: string; model?: string }): Row {
    const a = this.existing(name);
    if (a.working) refuse(`${a.name} is in a turn; stop it first, then move it`);
    const targetPlace = {
      machine: typeof opts.machine === "string" && opts.machine.trim() ? opts.machine.trim() : String(a.machine),
      path: typeof opts.cwd === "string" && opts.cwd.trim() ? opts.cwd.trim() : String(a.cwd),
    };
    const targetModel = opts.model !== undefined
      ? this.model(opts.model, a, targetPlace.machine)
      : { engine: String(a.engine), model: String(a.model) };
    this.move(a, targetPlace, targetModel);
    return this.agent(a.name)!;
  }

  /** Admin-only: update an agent's recorded cwd in place (without resetting session_id), for lossless cwd repair. */
  adminSetCwd(name: string, cwd: string): Row {
    const a = this.existing(name);
    const next = cwd.trim();
    if (!next) refuse("cwd is required");
    this.sql.exec("UPDATE agents SET cwd = ? WHERE name = ?", next, a.name);
    return this.agent(a.name)!;
  }

  /** Admin-only: archive stale/offline/test agents in bulk without requiring their original machine to be online. */
  adminArchiveBatch(names: string[]): { archived: string[]; skipped: string[] } {
    const archived: string[] = [];
    const skipped: string[] = [];
    const leads = new Set<string>();
    for (const raw of names) {
      const a = this.agent(String(raw ?? ""));
      if (!a || a.archived) {
        skipped.push(String(raw ?? ""));
        continue;
      }
      this.sql.exec(
        "UPDATE agents SET archived = 1, archive_pending = 0, pinned = 0, pin_pending = 0, working = 0, wait_channel = NULL, wait_since = NULL WHERE name = ?",
        a.name,
      );
      this.sql.exec("DELETE FROM later WHERE sender = ?", a.name);
      this.sql.exec("DELETE FROM subscriptions WHERE agent = ?", a.name);
      if (a.session_id) {
        this.link.send(a.machine, { type: "organize", session: a.session_id, archived: true, pinned: false });
      }
      const lead = this.lead(a.name);
      if (lead) leads.add(lead);
      archived.push(a.name);
    }
    for (const lead of leads) this.show(lead);
    if (archived.length) this.names();
    return { archived, skipped };
  }

  stop(a: Row): void {
    if (a.working) {
      this.sql.exec("UPDATE agents SET stopped_at = ? WHERE name = ?", this.now(), a.name);
      this.link.send(a.machine, { type: "cancel", agent: a.name, session_id: a.session_id });
    }
    const top = this.top();
    this.sql.exec("DELETE FROM subscriptions WHERE agent = ? AND once = 1", a.name);
    this.sql.exec("UPDATE subscriptions SET since = max(since, ?) WHERE agent = ?", top, a.name);
    this.sql.exec("UPDATE agents SET wait_channel = NULL, wait_since = NULL, delivered = ? WHERE name = ?", top, a.name);
  }

  /** the user pressed Stop on a conversation in the app: mark it stopped so a concurrent restart never auto-resumes it. */
  markStopped(session: string): void {
    const a = this.bySession(session);
    if (a) this.sql.exec("UPDATE agents SET stopped_at = ? WHERE name = ?", this.now(), a.name);
  }

  /** If an agent finished its turn with nothing new to do and had a pending archive, archive and unpin it now. */
  private finishTurn(name: string): void {
    const a = this.agent(name);
    if (!a || a.working || !a.archive_pending) return;
    if (a.parent) {
      this.archive(a, true, true);
    } else {
      this.sql.exec("UPDATE agents SET archive_pending = 0, pin_pending = 0, pinned = 0 WHERE name = ?", a.name);
      if (a.session_id) this.link.send(a.machine, { type: "organize", session: a.session_id, archived: true, pinned: false });
    }
  }

  /** the user sent a message to a conversation from the app: cancel any pending archive and clear manual stop. */
  cancelPendingArchive(session: string): void {
    const a = this.bySession(session);
    if (a && (a.archive_pending || a.stopped_at)) {
      this.sql.exec("UPDATE agents SET archive_pending = 0, stopped_at = 0 WHERE name = ?", a.name);
    }
  }

  /** The app changed a conversation's mark or section (the hub passes its organize on to the conversation's machine). */
  restyleConversation(session: string, change: Row): void {
    const a = this.bySession(session);
    if (a) this.restyle(a, Object.fromEntries(["shape", "face", "color", "section"].filter((k) => k in change).map((k) => [k, change[k]])));
  }

  /** Records the mark and section a conversation was given; an empty value goes back to automatic. */
  private restyle(a: Row, change: Row): void {
    if (!Object.keys(change).length) return;
    const look = JSON.parse(this.agent(a.name)?.look || "{}");
    for (const [k, v] of Object.entries(change)) {
      if (v === null || v === undefined || String(v).trim() === "") delete look[k];
      else look[k] = String(v).trim();
    }
    this.sql.exec("UPDATE agents SET look = ? WHERE name = ?", JSON.stringify(look), a.name);
  }

  /** The app pinned or unpinned a conversation (the hub passes its organize on to the conversation's machine too). */
  pinConversation(session: string, value: unknown): void {
    const a = this.bySession(session);
    if (a) this.pinned(a, typeof value === "number" ? value : value === true ? this.now() / 1000 : false);
  }

  /** Records a worker's pin and shows its group again, so the lead's machine draws the pinned row even when the
   *  worker runs on another machine. Pinning again keeps the first time, which orders the pinned rows. */
  private pinned(a: Row, at: number | false): void {
    const value = at === false ? 0 : a.pinned || at;
    if (value === a.pinned) return;
    this.sql.exec("UPDATE agents SET pinned = ? WHERE name = ?", value, a.name);
    const lead = a.parent ? this.lead(a.name) : undefined;
    if (lead) this.show(lead);
  }

  /** The app archived or brought back a conversation: archiving a working agent is deferred until its turn ends
   *  (returns "pending" so the hub holds off sending archived:true to the runner). An idle worker is archived here
   *  and on its machine; an idle top-level agent is archived on its machine. */
  archiveConversation(session: string, archived: boolean): "archived" | "pending" | "unarchived" | "cancelled" | "unchanged" | "none" {
    const a = this.bySession(session);
    if (!a) return "none";
    if (a.parent) {
      const res = this.archive(a, archived);
      return res === "already_pending" ? "pending" : res;
    }
    if (archived && a.working) {
      this.sql.exec("UPDATE agents SET archive_pending = 1, pin_pending = 0 WHERE name = ?", a.name);
      return "pending";
    }
    if (!archived && a.archive_pending) {
      this.sql.exec("UPDATE agents SET archive_pending = 0 WHERE name = ?", a.name);
      return "cancelled";
    }
    return "none";
  }

  /** Archive or bring back a worker: one flag, the same one the app's Archive sets, only for display. Archiving never
   *  stops a running turn: if the worker is in a turn, it is marked pending archive and archived (and unpinned) once
   *  the turn ends naturally; an idle worker is archived at once. A post or a message to it later wakes it and brings
   *  it back (or cancels a pending archive). */
  archive(a: Row, archived: boolean, fromTool = false): "archived" | "pending" | "already_pending" | "unarchived" | "cancelled" | "unchanged" {
    if (archived) {
      if (a.working) {
        if (a.archive_pending) return "already_pending";
        this.sql.exec("UPDATE agents SET archive_pending = 1, pin_pending = 0 WHERE name = ?", a.name);
        return "pending";
      }
      if (a.archived) {
        if (a.archive_pending) this.sql.exec("UPDATE agents SET archive_pending = 0 WHERE name = ?", a.name);
        return "unchanged";
      }
      this.sql.exec("UPDATE agents SET archived = 1, archive_pending = 0, pin_pending = 0, pinned = 0, wait_channel = NULL, wait_since = NULL WHERE name = ?", a.name);
      this.sql.exec("DELETE FROM subscriptions WHERE agent = ?", a.name);
      if (fromTool && a.session_id) {
        this.link.send(a.machine, { type: "organize", session: a.session_id, archived: true, pinned: false });
      }
      if (this.one("SELECT 1 FROM later WHERE sender = ?", a.name)) this.names();
      const lead = this.lead(a.name);
      if (lead) this.show(lead);
      return "archived";
    }
    if (!a.archived && !a.archive_pending) return "unchanged";
    const wasArchived = !!a.archived;
    this.sql.exec("UPDATE agents SET archived = 0, archive_pending = 0 WHERE name = ?", a.name);
    if (wasArchived) {
      if (fromTool && a.session_id) this.link.send(a.machine, { type: "organize", session: a.session_id, archived: false });
      if (this.one("SELECT 1 FROM later WHERE sender = ?", a.name)) this.names();
      const lead = this.lead(a.name);
      if (lead) this.show(lead);
      return "unarchived";
    }
    return "cancelled";
  }

  list(): Row[] {
    const retired = this.retiredByAgent();
    return this.all("SELECT * FROM agents ORDER BY channel, created")
      .map((a) => ({ ...a, state: this.state(a), retired: retired[String(a.name)] ?? [] }));
  }

  /** The conversations each agent left behind (newest first), by agent id: an older message naming a worker as
   *  `conversation://<id>` still points at one of these, and the app has to find the agent it means. */
  retiredByAgent(): Record<string, string[]> {
    const out: Record<string, string[]> = {};
    for (const r of this.all("SELECT agent, session FROM retired WHERE agent IS NOT NULL ORDER BY at DESC")) {
      (out[String(r.agent)] ??= []).push(String(r.session));
    }
    return out;
  }
  /** Posts after `since` and, with `before`, before that seq (one channel's, or every channel's), each with `to`: the
   *  agents it was addressed to. With `limit`, only the newest of them: `before` pages back through history. */
  feed(channel: string, since: number, limit = 0, before = 0, includeUser = true): Row[] {
    let where = "seq > ?";
    const args: unknown[] = [since];
    if (before > 0) { where += " AND seq < ?"; args.push(before); }
    if (channel) { where += " AND channel = ?"; args.push(channel); }
    if (!includeUser) {
      where += " AND sender != ? AND NOT EXISTS (SELECT 1 FROM mentions m WHERE m.seq = posts.seq AND m.name = ?)";
      args.push(USER, USER);
    }
    const rows = limit > 0
      ? this.all(`SELECT * FROM (SELECT * FROM posts WHERE ${where} ORDER BY seq DESC LIMIT ?) ORDER BY seq`, ...args, limit)
      : this.all(`SELECT * FROM posts WHERE ${where} ORDER BY seq`, ...args);
    const to = new Map<number, string[]>();
    if (rows.length) {
      for (const m of this.all("SELECT name, seq FROM mentions WHERE seq >= ? AND seq <= ? ORDER BY name", rows[0].seq, rows[rows.length - 1].seq)) {
        if (!to.has(m.seq)) to.set(m.seq, []);
        to.get(m.seq)!.push(m.name);
      }
    }
    return rows.map((p) => ({ ...p, to: to.get(p.seq) ?? [] }));
  }

  /** The Channels page: every channel (posts, posts in the last `hours` as `recent`, newest post, everyone who posted in it or was addressed there), and who
   *  wrote to whom in the last `hours` across all channels (`links`, a pair once, with its count and channels). */
  channels(hours: number, includeUser = false): Row {
    const filter = includeUser
      ? ""
      : " AND p.sender != ? AND NOT EXISTS (SELECT 1 FROM mentions mw WHERE mw.seq = p.seq AND mw.name = ?)";
    const fargs = includeUser ? [] : [USER, USER];
    const channels = this.all(
      `SELECT p.channel AS name, count(*) AS posts, max(p.ts) AS last FROM posts p WHERE 1=1${filter} GROUP BY p.channel ORDER BY last DESC`,
      ...fargs,
    );
    const people = new Map<string, Set<string>>();
    const add = (channel: string, name: string) => { if (!people.has(channel)) people.set(channel, new Set()); people.get(channel)!.add(name); };
    for (const r of this.all(`SELECT DISTINCT p.channel, p.sender FROM posts p WHERE 1=1${filter}`, ...fargs)) add(r.channel, r.sender);
    for (const r of this.all(`SELECT DISTINCT p.channel, m.name FROM mentions m JOIN posts p ON p.seq = m.seq WHERE 1=1${filter}`, ...fargs)) add(r.channel, r.name);
    const since = this.now() - hours * 3_600_000;
    const links = new Map<string, { a: string; b: string; n: number; last: number; channels: Set<string> }>();
    for (const r of this.all(`SELECT p.sender, m.name, p.channel, p.ts FROM posts p JOIN mentions m ON m.seq = p.seq WHERE p.ts >= ? AND m.name != p.sender${filter}`, since, ...fargs)) {
      const [a, b] = [r.sender, r.name].sort();
      const key = `${a}\u0000${b}`;
      const l = links.get(key) ?? { a, b, n: 0, last: 0, channels: new Set<string>() };
      l.n += 1;
      l.last = Math.max(l.last, r.ts);
      l.channels.add(r.channel);
      links.set(key, l);
    }
    const active = this.all(`SELECT p.sender AS name, count(*) AS posts, max(p.ts) AS last FROM posts p WHERE p.ts >= ?${filter} GROUP BY p.sender`, since, ...fargs);
    const recent = new Map(this.all(`SELECT p.channel, count(*) AS n FROM posts p WHERE p.ts >= ?${filter} GROUP BY p.channel`, since, ...fargs).map((r) => [r.channel, r.n]));
    return {
      now: this.now(),
      channels: channels.map((c) => ({ ...c, recent: recent.get(c.name) ?? 0, agents: [...(people.get(c.name) ?? [])].sort() })),
      links: [...links.values()].map((l) => ({ ...l, channels: [...l.channels].sort() })),
      active,
    };
  }
  conversation(name: string, from: number): Row[] {
    return this.all("SELECT step, role, tool, text, ts FROM steps WHERE agent = ? AND step >= ? ORDER BY step", name, from);
  }

  // The nine tools -------------------------------------------------------------------------------

  call(me: Row, tool: string, args: Row): { text: string; isError: boolean } {
    try {
      const handler = (this.tools as Record<string, (me: Row, args: Row) => string>)[tool];
      if (!handler) refuse(`no tool named ${tool}`);
      return { text: handler(me, args ?? {}), isError: false };
    } catch (error) {
      if (error instanceof Refusal) return { text: error.message, isError: true };
      throw error;
    }
  }

  /** A channel that is on the board. Only `spawn` begins one. */
  private channel(input: unknown): string {
    const channel = channelOf(String(input ?? "")) ?? refuse("channel is required: the name of a channel, such as the one your brief came from");
    return this.head(channel) ? channel : refuse(`there is no channel named ${channel}. A channel begins when an agent is spawned into it.`);
  }

  /** The agent a model means: its id, its name (what the app calls it), or its conversation id, whole or a unique
   *  prefix of at least 8 characters. Models see all three (the app, transcripts, brain/<id>/ paths), so every tool
   *  takes any of them. Ids win over names, names over conversations; an ambiguous name or prefix finds nobody. */
  find(ref: unknown): Row | undefined {
    const wanted = String(ref ?? "").trim().replace(/^@/, "");
    if (!wanted) return undefined;
    const exact = this.agent(wanted) ?? this.agent(wanted.toLowerCase()) ?? this.bySession(wanted) ?? this.bySession(wanted.toLowerCase());
    if (exact) return exact;
    const only = (rows: Row[]) => {
      const live = rows.filter((r) => !r.archived);
      return live.length === 1 ? live[0] : rows.length === 1 ? rows[0] : undefined;
    };
    return only(this.all("SELECT * FROM agents WHERE display_name != '' AND lower(display_name) = lower(?)", wanted))
      ?? (wanted.length >= 8 && /^[0-9a-f-]+$/i.test(wanted)
        ? only(this.all("SELECT * FROM agents WHERE session_id LIKE ? ESCAPE '\\'", `${wanted.toLowerCase().replace(/[%_\\]/g, "\\$&")}%`))
        : undefined);
  }

  private existing(ref: unknown): Row {
    const wanted = String(ref ?? "").trim().replace(/^@/, "");
    const names = this.all("SELECT name, display_name FROM agents WHERE archived = 0 ORDER BY name")
      .map((a) => (a.display_name && a.display_name !== a.name ? `${a.name} (${a.display_name})` : a.name));
    return this.find(wanted) ?? refuse(`no agent with the id, name or conversation id "${wanted}". Agents: ${names.join(", ")}`);
  }

  /** A sender in `read(from)` or `subscribe(from)`: `user`, `agentix`, or any agent id/name/conversation id. */
  private resolveSender(ref: unknown): string {
    const wanted = String(ref ?? "").trim().replace(/^@/, "");
    if (!wanted) refuse("from cannot be empty");
    if (wanted.toLowerCase() === USER) return USER;
    if (wanted.toLowerCase() === SYSTEM) return SYSTEM;
    return this.existing(wanted).name;
  }

  private tools = {
    post: (me: Row, args: Row) => {
      const text = String(args.text ?? "").trim();
      const title = oneLine(args.title);
      if (!text || !title) refuse("title and text are required");
      const channel = this.channel(args.channel);
      if (args.at !== undefined && args.at !== null && args.at !== "") {
        const at = Date.parse(String(args.at));
        if (!Number.isFinite(at)) refuse("at is a time with its zone, such as 2026-11-30T14:30+08:00");
        if (at > this.now()) {
          this.sql.exec("INSERT INTO later (sender, channel, title, text, recipients, at) VALUES (?, ?, ?, ?, ?, ?)", me.name, channel, title, text, JSON.stringify(list(args.to)), at);
          this.link.alarm?.(at);
          this.names();
          return `Will post in ${channel} at ${stamp(at)} (UTC+8)${list(args.to).length ? ` and wake ${list(args.to).join(", ")}` : ""}. Nothing is posted until then, and it is dropped if you are archived first.`;
        }
      }
      const made = this.post(me.name, channel, title, text, list(args.to));
      const says: Record<string, string> = {
        idle: "was idle and is woken now", working: "is working and gets it when its turn ends",
        offline: "is offline and gets it when its machine reconnects",
        unknown: "is not an agent on the board and got nothing (see `agents`)",
      };
      const to = Object.entries(made.to ?? {}).map(([name, state]) => `@${name} ${says[state] ?? state}.`);
      const subNote = made.sub?.length ? `Subscribers woken: ${made.sub.map((n) => `@${n}`).join(", ")}.` : "";
      const summary = [to.join(" "), subNote].filter(Boolean).join(" ") || "It woke nobody.";
      const lines = [`Posted ${channel}#${made.seq}. ${summary}`];
      // Models write @id out of habit and expect it to ring: say who was named in the text and not woken.
      const named = mentions(text).filter((name) => name !== me.name && !(name in (made.to ?? {})) && this.agent(name));
      if (named.length) lines.push(`${named.map((n) => `@${n}`).join(", ")} ${named.length > 1 ? "are" : "is"} named in the text but not in \`to\`, so not woken. Post again with \`to\` if ${named.length > 1 ? "they have" : "it has"} to act.`);
      return lines.join("\n");
    },

    read: (me: Row, args: Row) => {
      const since = integer(args.since, "since");
      const cited = list(args.seqs);
      const from = args.from !== undefined && args.from !== null && String(args.from).trim() !== "" ? this.resolveSender(args.from) : undefined;
      const channel = cited.length && cited.every((c) => c.includes("#") && !c.startsWith("#")) ? "" : this.channel(args.channel);
      let rows: Row[];
      let more = false;
      if (cited.length) {
        rows = cited.flatMap((text) => {
          const [, other, n] = /^(?:(.+)#)?(\d+)$/.exec(text.replace(/^#/, "")) ?? refuse(`"${text}" is not a post: write 12, or channel#12 for another channel`);
          return this.all("SELECT * FROM posts WHERE channel = ? AND n = ?", other ? this.channel(other) : channel, Number(n));
        });
      } else if (from) {
        rows = since === undefined
          ? this.all("SELECT * FROM posts WHERE channel = ? AND sender = ? ORDER BY n DESC LIMIT ?", channel, from, PAGE).reverse()
          : this.all("SELECT * FROM posts WHERE channel = ? AND sender = ? AND n > ? ORDER BY n LIMIT ?", channel, from, since, PAGE + 1);
        more = rows.length > PAGE;
        rows = rows.slice(0, PAGE);
      } else {
        rows = since === undefined
          ? this.all("SELECT * FROM posts WHERE channel = ? ORDER BY n DESC LIMIT ?", channel, PAGE).reverse()
          : this.all("SELECT * FROM posts WHERE channel = ? AND n > ? ORDER BY n LIMIT ?", channel, since, PAGE + 1);
        more = rows.length > PAGE;
        rows = rows.slice(0, PAGE);
      }
      for (const seen of new Set(rows.map((p) => p.channel).concat(channel || []))) this.touch(me.name, seen);
      const head = channel ? this.head(channel) : 0;
      const fromLabel = from ? ` from ${from}` : "";
      const about = cited.length ? ""
        : !rows.length ? (since !== undefined ? `No posts${fromLabel} after #${since}; the newest is #${head}.` : `No posts${fromLabel}; the newest is #${head}.`)
        : since === undefined
          ? (from ? `Latest ${rows.length} post${rows.length === 1 ? "" : "s"}${fromLabel} (channel newest is #${head}).`
            : rows[0].n > 1 ? `The latest ${rows.length} of ${head} posts. Older ones: read with since.` : `All ${head} post${head === 1 ? "" : "s"}.`)
        : `Posts${fromLabel} after #${since}; the newest is #${head}.`;
      const tail = more ? [`More posts follow: read again with since=${rows[rows.length - 1].n}.`] : [];
      return [...(channel ? [`# ${channel}`] : []), ...(about ? [about] : []), ...(rows.length ? [this.posts(rows, channel)] : []), ...tail].join("\n\n");
    },

    subscribe: (me: Row, args: Row) => {
      const hasChannel = args.channel !== undefined && args.channel !== null && String(args.channel).trim() !== "";
      const hasFrom = args.from !== undefined && args.from !== null && String(args.from).trim() !== "";
      const remove = args.remove === true || args.remove === "true";
      const once = args.once === true || args.once === "true";
      const sinceArg = integer(args.since, "since");
      if (!hasChannel && !hasFrom && !remove && !once && sinceArg === undefined) {
        const subs = this.subsOf(me.name);
        return subs.length
          ? `Active subscriptions:\n${subs.map((s) => `- ${this.formatSub(s)}`).join("\n")}`
          : "No active subscriptions.";
      }
      const rawChannel = channelOf(String(args.channel ?? "")) ?? refuse("channel is required");
      const sender = hasFrom ? this.resolveSender(args.from) : "";
      if (remove) {
        const before = this.subsOf(me.name).length;
        if (hasFrom) this.sql.exec("DELETE FROM subscriptions WHERE agent = ? AND channel = ? AND sender = ?", me.name, rawChannel, sender);
        else this.sql.exec("DELETE FROM subscriptions WHERE agent = ? AND channel = ?", me.name, rawChannel);
        const removed = before - this.subsOf(me.name).length;
        return removed
          ? `Unsubscribed from ${rawChannel}${sender ? ` (from ${sender})` : ""}.`
          : `No matching subscription for ${rawChannel}${sender ? ` (from ${sender})` : ""}.`;
      }
      // Allow subscribing to any existing channel, or to one's own id channel even before the first post.
      const channel = rawChannel === me.name ? rawChannel : this.channel(rawChannel);
      const existing = this.one("SELECT * FROM subscriptions WHERE agent = ? AND channel = ? AND sender = ?", me.name, channel, sender);
      const since = sinceArg !== undefined
        ? (this.one("SELECT max(seq) AS seq FROM posts WHERE channel = ? AND n <= ?", channel, sinceArg)?.seq ?? 0)
        : existing ? Number(existing.since) : this.headSeq(channel);
      this.sql.exec(
        "INSERT INTO subscriptions (agent, channel, sender, since, once, created, wakes) VALUES (?, ?, ?, ?, ?, ?, '[]') ON CONFLICT (agent, channel, sender) DO UPDATE SET since = excluded.since, once = excluded.once, wakes = '[]'",
        me.name, channel, sender, since, once ? 1 : 0, this.now(),
      );
      this.touch(me.name, channel);
      const label = this.formatSub({ channel, sender, once: once ? 1 : 0 });
      if (once) return `Subscribed to ${label}${sinceArg !== undefined ? ` after #${sinceArg}` : ""}. End your turn now: the next matching post wakes you once.`;
      return existing && sinceArg === undefined && Boolean(existing.once) === once
        ? `Already subscribed to ${label}.`
        : `Subscribed to ${label}${sinceArg !== undefined ? ` after #${sinceArg}` : ""}. Matching posts will wake you.`;
    },

    // Legacy compatibility alias for in-flight sessions still calling `wait`.
    wait: (me: Row, args: Row) => {
      const since = integer(args.since, "since") ?? refuse("since is required: the seq of the last post you have read in that channel");
      const channel = this.channel(args.channel);
      const seen = this.one("SELECT max(seq) AS seq FROM posts WHERE channel = ? AND n <= ?", channel, since)?.seq ?? 0;
      this.sql.exec(
        "INSERT INTO subscriptions (agent, channel, sender, since, once, created, wakes) VALUES (?, ?, '', ?, 1, ?, '[]') ON CONFLICT (agent, channel, sender) DO UPDATE SET since = excluded.since, once = 1, wakes = '[]'",
        me.name, channel, seen, this.now(),
      );
      this.touch(me.name, channel);
      return `Waiting for the next post in ${channel} after #${since}. End your turn now: that post wakes you.`;
    },

    spawn: (me: Row, args: Row) => {
      const brief = String(args.brief ?? "").trim();
      const briefTitle = oneLine(args.brief_title);
      const required = "id, name, brief_title, channel and brief are required";
      const channel = channelOf(String(args.channel ?? "")) ?? refuse(`${required}; a channel is letters, digits and hyphens`);
      if (!String(args.id ?? "").trim() || !oneLine(args.name) || !brief || !briefTitle) refuse(required);
      const head = this.head(channel);
      if (head && !this.one("SELECT 1 FROM seen WHERE agent = ? AND channel = ?", me.name, channel)) {
        refuse(`A channel named ${channel} already exists (${head} posts) and you have not read it. Call read(channel="${channel}") first: if it is the right place for this agent, spawn again with the same channel; if it is someone else's work, choose another name.`);
      }
      const repos = this.availableRepos();
      const rawRepo = args.repo === undefined || args.repo === null ? "" : String(args.repo).trim();
      let repo = "";
      if (!rawRepo) {
        if (me.repo) {
          repo = String(me.repo);
        } else {
          const choices = [...repos, "none"].join(", ");
          refuse(`repo is required when spawning from a non-repo agent. Choose one of: ${choices} (use "none" for non-code tasks).`);
        }
      } else if (rawRepo.toLowerCase() === "none") {
        repo = "";
      } else if (repos.includes(rawRepo)) {
        repo = rawRepo;
      } else {
        const known = repos.length ? repos.join(", ") : "(none configured in environment.repos)";
        refuse(`unknown repo "${rawRepo}". Available repos: ${known}, or "none" for non-code tasks.`);
      }
      const place = this.defaultPlace(me);
      const model = this.model(args.model, me, place.machine);
      const a = this.create(String(args.id), me, place, model, channel, repo);
      const pinned = args.pinned === true || args.pinned === "true";
      this.sql.exec("UPDATE agents SET display_name = ?, brief_title = ?, pin_pending = ?, pinned = ? WHERE name = ?", oneLine(args.name), briefTitle, Number(pinned), pinned ? this.now() / 1000 : 0, a.name);
      const { seq, to } = this.post(me.name, channel, briefTitle, brief, [a.name]);
      const renamed = a.name === slug(String(args.id)) ? "" : `The id ${String(args.id).trim()} was taken, so its id is ${a.name}. `;
      const state = to?.[a.name] === "offline" ? `${place.machine} is offline: it starts when the machine reconnects.` : "It is working on it now.";
      const shown = pinned ? "Pinned: The user sees it in the sidebar and is notified when it finishes a turn." : "Not pinned: it runs silently in the background (no notifications), and the user opens it from the agent list.";
      return `${renamed}Started @${a.name} on ${place.machine}:${a.cwd} with ${model.engine}/${model.model}. Its brief is ${channel}#${seq}. ${state} ${shown}`;
    },

    agents: (me: Row, args: Row) => {
      // In a channel: whoever posted there or was called on there. Without one: the caller's own group in full, then
      // every other agent on the board in one line, the most recently active first.
      const channel = args.channel ? this.channel(args.channel) : undefined;
      const sections: string[] = [];
      if (channel) {
        const rows = this.all(
          `SELECT * FROM agents WHERE archived = 0 AND (name IN (SELECT sender FROM posts WHERE channel = ?)
             OR name IN (SELECT m.name FROM mentions m JOIN posts p ON p.seq = m.seq WHERE p.channel = ?)) ORDER BY created`, channel, channel);
        sections.push(`## Agents in ${channel}`, rows.map((a) => this.record(a, me)).join("\n") || "None.");
      } else {
        const group = this.group(this.lead(me.name)!);
        const mine = new Set(group.map((a) => a.name));
        const others = this.all(
          `SELECT a.*, coalesce((SELECT ts FROM posts WHERE seq = a.last_post), a.created) AS active
             FROM agents a WHERE archived = 0 ORDER BY working DESC, active DESC`,
        ).filter((a) => !mine.has(a.name));
        const shown = others.slice(0, OTHERS);
        sections.push(
          "## Your group", group.map((a) => this.record(a, me)).join("\n"),
          "## Other agents", shown.map((a) => this.line(a)).join("\n") || "None.",
        );
        if (others.length > shown.length) sections.push(`${others.length - shown.length} less recently active agents are not listed; any tool still finds them by id, name or conversation id.`);
      }
      const machines = this.machines();
      const models: string[] = [];
      for (const machine of Object.values(machines)) {
        for (const [engine, info] of Object.entries(machine.engines)) {
          for (const m of info.models) {
            const line = `- ${engine}/${m}${m === info.default ? " (default)" : ""}`;
            if (!models.includes(line)) models.push(line);
          }
        }
      }
      const repos = this.availableRepos();
      const repoLines = [...repos.map((r) => `- ${r}`), "- none (no repo, ~/workspace)"];
      return [
        ...sections,
        "## Models (model)", models.join("\n") || "None.",
        "## Repos (repo)", repoLines.join("\n"),
      ].join("\n\n");
    },

    update: (me: Row, args: Row) => {
      const a = args.agent ? this.existing(args.agent) : me;
      // Checked before anything is written, so a refused call changes nothing.
      const targetPlace = { machine: a.machine, path: a.cwd };
      const model = args.model !== undefined ? this.model(args.model, a, a.machine) : undefined;
      const targetModel = model ?? { engine: a.engine, model: a.model };
      const engineChanged = targetModel.engine !== a.engine;
      const moving = engineChanged && !sameEngineFamily(a.engine, targetModel.engine);
      if (moving && a.working) refuse(`${a.name} is in a turn; stop it first, then move it`);
      const over = args.under === undefined || !String(args.under).replace(/^@/, "").trim() ? null : this.existing(args.under);
      if (over && this.group(a.name).some((m) => m.name === over.name)) refuse(`${over.name} is ${a.name} or sits under it`);
      const archive = args.archive === undefined ? undefined : args.archive === true || args.archive === "true";
      const pin = args.pinned === undefined ? undefined : args.pinned === true || args.pinned === "true";
      // Archived (or pending-archive) agents cannot be pinned: archiving clears pin and bringing one back does not re-pin it.
      if (pin === true && (archive === true || (archive !== false && (!!a.archived || !!a.archive_pending)))) {
        refuse(archive === true
          ? "an archived agent cannot be pinned"
          : a.archive_pending
            ? `${a.name} is waiting to be archived when its turn ends; cancel archive (archive=false) before pinning`
            : `${a.name} is archived; unarchive it before pinning`);
      }
      // How the conversation looks and sits in the chat list: kept on its machine, as the app's own menu sets it.
      const look = lookOf(args);
      const section = args.section === undefined ? undefined : oneLine(args.section);
      if (section && a.parent) refuse(`${a.name} is shown under ${a.parent}; only a top-level conversation sits in a section`);
      // An agent with no conversation (an outside client) has nothing in the app to archive: the board's own flag is
      // all there is, as for a worker.
      const boardArchive = !!a.parent || !a.session_id;
      const deferTopArchive = !boardArchive && archive === true && !!a.working;
      const cancelTopPending = !a.parent && archive === false && !!a.archive_pending;
      const app = {
        ...look,
        ...(section === undefined ? {} : { section }),
        ...(archive !== undefined && !boardArchive && !deferTopArchive && !cancelTopPending
          ? (archive ? { archived: true, pinned: false } : { archived: false })
          : {}),
      };
      if ((pin !== undefined || Object.keys(app).length) && (!a.session_id || moving)) {
        refuse(moving
          ? `${a.name} is moving to a new conversation; change pin, section or appearance after the new conversation starts`
          : `${a.name} has no conversation yet, so there is nothing to change in the app`);
      }
      const changed: string[] = [];
      if (args.name !== undefined) {
        this.sql.exec("UPDATE agents SET display_name = ? WHERE name = ?", oneLine(args.name), a.name);
        this.retitle(a.name);
        this.names();
        changed.push(`name ${oneLine(args.name) || "cleared (the app shows the id)"}`);
      }
      if (args.brief_title !== undefined) {
        this.sql.exec("UPDATE agents SET brief_title = ? WHERE name = ?", oneLine(args.brief_title), a.name);
        changed.push(`brief title ${oneLine(args.brief_title)}`);
      }
      if (moving) {
        this.move(a, targetPlace, targetModel);
        changed.push(`engine ${targetModel.engine}/${targetModel.model}: a new conversation that picks up from its record starts now`);
      } else if (model) {
        this.sql.exec("UPDATE agents SET engine = ?, model = ? WHERE name = ?", model.engine, model.model, a.name);
        if (engineChanged && a.session_id && !a.working) {
          this.link.send(a.machine, { type: "set_engine", session_id: a.session_id, engine: model.engine, model: model.model });
        }
        changed.push(`model ${model.engine}/${model.model} from its next turn`);
      }
      const before = this.lead(a.name);
      if (args.under !== undefined) {
        // Who an agent sits under is only how the app groups conversations; posts and channels are untouched.
        this.sql.exec("UPDATE agents SET parent = ? WHERE name = ?", over?.name ?? null, a.name);
        changed.push(over ? `now under ${over.name} (was ${a.parent ?? "top level"})` : `now at the top level (was under ${a.parent ?? "nobody"})`);
      }
      if (args.name !== undefined || args.brief_title !== undefined || args.under !== undefined) for (const lead of new Set([before, this.lead(a.name)])) if (lead) this.show(lead);
      const stopped = args.stop === true || args.stop === "true";
      if (stopped) {
        this.stop(a);
        changed.push(a.working ? "its turn stopped" : "stop: it was not in a turn");
      }
      if (archive !== undefined && boardArchive) {
        const res = this.archive(a, archive, !(archive === false && pin === true));
        if (res === "archived") changed.push("archived: the app lists it under Archived; a post to it wakes it and brings it back");
        else if (res === "pending") changed.push("will archive when its current turn ends (the running turn is not stopped)");
        else if (res === "already_pending") changed.push("archive: already waiting for its turn to end");
        else if (res === "unarchived") changed.push("brought back from the archive");
        else if (res === "cancelled") changed.push("archive cancelled (was waiting for its turn to end)");
        else changed.push(archive ? "archive: it already was" : "unarchive: it was not archived");
      } else if (deferTopArchive) {
        const already = !!a.archive_pending;
        this.sql.exec("UPDATE agents SET archive_pending = 1, pin_pending = 0 WHERE name = ?", a.name);
        changed.push(already ? "archive: already waiting for its turn to end" : "will archive in the app when its current turn ends");
      } else if (cancelTopPending) {
        this.sql.exec("UPDATE agents SET archive_pending = 0 WHERE name = ?", a.name);
        changed.push("archive cancelled (was waiting for its turn to end)");
      }
      if (pin !== undefined) {
        // The same pin the app's Pin sets, kept on the agent's machine: a new pin goes last in pin order, pinning again keeps its place.
        const extra = a.parent && archive === false && pin ? { archived: false } : {};
        this.link.send(a.machine, { type: "organize", session: a.session_id, ...extra, pinned: pin ? this.now() / 1000 : false });
        this.pinned(a, pin ? this.now() / 1000 : false);
        changed.push(pin ? (a.parent ? "pinned under its lead in the chat list (the user is notified when it finishes a turn)" : "pinned in the chat list")
          : (a.parent ? "unpinned (it no longer notifies the user)" : "unpinned"));
      }
      this.restyle(a, { ...look, ...(section === undefined ? {} : { section }) });
      if (Object.keys(app).length) {
        this.link.send(a.machine, { type: "organize", session: a.session_id, ...app });
        if (section !== undefined) changed.push(section ? `in section ${section}` : "out of its section");
        for (const key of ["shape", "face", "color"] as const) if (key in look) changed.push(look[key] ? `${key} ${look[key]}` : `${key} back to automatic`);
        if ("archived" in app) changed.push(archive ? "archived in the app" : "brought back from the archive");
      }
      return `${changed.length ? `Updated ${a.name}: ${changed.join("; ")}.` : `Nothing to change on ${a.name}.`}\n\n${this.record(this.agent(a.name)!, me)}`;
    },

    progress: (me: Row, args: Row) => {
      const groups = (Array.isArray(args.groups) ? args.groups : []).filter((g: Row) => g && Array.isArray(g.steps) && g.steps.length);
      if (!groups.length) refuse("groups needs at least one group with steps");
      const old = new Map((this.progressOf(me.name)?.groups ?? []).flatMap((g) => g.steps).map((s) => [s.id, s]));
      const ids = new Set<string>();
      let n = 0;
      const progress: Progress = {
        updated: Math.round(this.now() / 1000),
        groups: groups.slice(0, 6).map((g: Row) => ({
          title: oneLine(g.title),
          steps: g.steps.slice(0, 40).map((raw: Row) => {
            n += 1;
            let id = oneLine(raw.id).replace(/\s+/g, "-").slice(0, 24) || String(n);
            while (ids.has(id)) id = `${id}-${n}`;
            ids.add(id);
            const before = old.get(id);
            // Sent whole, a step is what was sent: nothing is carried over from before but when it last changed.
            const step = this.progressStep({ indent: 0, involved: [], path: "", ...raw }, id);
            if (before && JSON.stringify({ ...before, updated: 0 }) === JSON.stringify({ ...step, updated: 0 })) step.updated = before.updated;
            return step;
          }),
        })),
      };
      return this.keep(me, progress);
    },

    progress_step: (me: Row, args: Row) => {
      const progress = this.progressOf(me.name) ?? refuse("you have no progress yet: call `progress` first");
      const id = String(args.step ?? "").trim();
      for (const g of progress.groups) {
        const i = g.steps.findIndex((s) => s.id === id);
        if (i < 0) continue;
        const { step: _step, ...change } = args;
        g.steps[i] = this.progressStep(change, id, g.steps[i]);
        progress.updated = Math.round(this.now() / 1000);
        return this.keep(me, progress);
      }
      return refuse(`no step with the id ${id}; the ids are ${progress.groups.flatMap((g) => g.steps.map((s) => s.id)).join(", ")}`);
    },

    read_conversation: (_me: Row, args: Row) => {
      const a = this.existing(args.agent);
      const steps = integers(args.steps, "steps");
      const from = integer(args.from_step, "from_step");
      const head = `# ${a.name}\n\n${this.state(a)}, ${a.engine}/${a.model}.`;
      const show = (s: Row, text: string) => `## Step ${s.step}, ${s.role}${s.tool ? ` ${s.tool}` : ""}\n\n${text}`;
      if (steps?.length) {
        const rows = this.all("SELECT * FROM steps WHERE agent = ? AND step IN (SELECT value FROM json_each(?)) ORDER BY step", a.name, JSON.stringify(steps));
        return [head, ...rows.map((s) => show(s, s.text))].join("\n\n") + (rows.length ? "" : " No such steps.");
      }
      let rows = from === undefined
        ? this.all("SELECT * FROM steps WHERE agent = ? ORDER BY step DESC LIMIT ?", a.name, PAGE).reverse()
        : this.all("SELECT * FROM steps WHERE agent = ? AND step >= ? ORDER BY step LIMIT ?", a.name, from, PAGE + 1);
      const more = rows.length > PAGE;
      rows = rows.slice(0, PAGE);
      if (!rows.length) return `${head} No steps yet.`;
      const about = ` Steps ${rows[0].step} to ${rows[rows.length - 1].step}, each cut to about 300 characters; read_conversation with steps=[...] gives them in full.`;
      const tail = more ? [`More steps follow: from_step=${rows[rows.length - 1].step + 1}.`] : [];
      return [head + about, ...rows.map((s) => show(s, cut(s.text, 300))), ...tail].join("\n\n");
    },
  };
}

// The marks the app can draw (apps/swarm/ios/Swarm/Bloub.swift, Icons.swift): an English word or the app's own name.
const SHAPES: Record<string, string> = { round: "cercle", pebble: "galet", squircle: "squircle", capsule: "capsule", hexagon: "hexagone", drop: "goutte", cloud: "nuage", triangle: "triangle" };
const FACES: Record<string, string> = { neutral: "neutre", attentive: "attentif", happy: "heureux", curious: "curieux", proud: "fier", shy: "timide", excited: "excite", surprised: "surpris", bored: "blase" };
const COLORS: Record<string, string> = {
  red: "#E63329", orange: "#ED7D0F", yellow: "#FAB800", green: "#2BA159", teal: "#00A89E", blue: "#0099D4", indigo: "#5E6AD2",
  purple: "#8F5EA3", pink: "#ED70A6", brown: "#A2845E", lime: "#84B819", navy: "#2F4B9C", magenta: "#B8309A", gray: "#8E8E93",
};

/** The shape, face and color given to `update`, as the app stores them; an empty string goes back to automatic. */
function lookOf(args: Row): { shape?: string; face?: string; color?: string } {
  const out: { shape?: string; face?: string; color?: string } = {};
  const pick = (key: "shape" | "face", table: Record<string, string>) => {
    if (args[key] === undefined) return;
    const raw = oneLine(args[key]).toLowerCase();
    const value = !raw ? "" : table[raw] ?? (Object.values(table).includes(raw) ? raw : undefined);
    if (value === undefined) refuse(`${key} must be one of ${Object.keys(table).join(", ")}, or "" for automatic`);
    out[key] = value;
  };
  pick("shape", SHAPES);
  pick("face", FACES);
  if (args.color !== undefined) {
    const raw = oneLine(args.color);
    const value = !raw ? "" : COLORS[raw.toLowerCase()] ?? (/^#[0-9a-f]{6}$/i.test(raw) ? raw.toUpperCase() : undefined);
    if (value === undefined) refuse(`color must be one of ${Object.keys(COLORS).join(", ")}, a hex color like #0099D4, or "" for automatic`);
    out.color = value;
  }
  return out;
}
