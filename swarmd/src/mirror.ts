// A copy of every machine's conversations as the runners serve them (summaries and slim transcript items),
// so they can be read while the machine is off. Filled by server/uplink.py.

import type { Row, Sql } from "./board";

const SCHEMA = `
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, machine TEXT NOT NULL, summary TEXT NOT NULL, detail TEXT NOT NULL,
  archived INTEGER NOT NULL, worker INTEGER NOT NULL, sort REAL NOT NULL, stamp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (session TEXT NOT NULL, id TEXT NOT NULL, ord REAL NOT NULL, body TEXT NOT NULL, PRIMARY KEY (session, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS items_ord ON items (session, ord);
`;

/** One request of the uplink: a conversation's record and a run of its items. `first` starts the conversation over. */
export interface Push {
  machine: string; id: string; summary: Row; detail: Row; archived?: boolean; worker?: boolean; stamp: string;
  first: boolean; items: Row[]; remove?: string[];
}

export interface SearchHit {
  id: string;
  title: string;
  snippet: string;
  ts: number;
}

// Keep the app window in step with runner.py, including when the machine is offline.
const PAGE_VISIBLE = 40;
const PAGE_BYTES = 128 * 1024;
const PAGE_RAW_MIN = 800;
const PAGE_RAW_MAX = 1600;

function isNoReply(text: unknown): boolean {
  return typeof text === "string" && text.replace(/^[ \t\r\n`*_]+/, "").startsWith("NO_REPLY");
}

/** Whether a mirrored item renders as a visible block in the chat transcript (matches runner.py & app.js). */
export function isVisiblePageItem(item: Row): boolean {
  const kind = item?.kind;
  if (kind === "user") return true;
  if (kind === "agent") {
    const text = item?.text;
    return typeof text === "string" && text.trim().length > 0 && !isNoReply(text);
  }
  if (kind === "inbox") return Boolean(item?.brief || (typeof item?.cite === "string" && item.cite.trim()));
  if (kind === "error" || kind === "question") return true;
  if (kind === "tool") {
    const tool = item?.tool;
    if (!tool || typeof tool !== "object") return false;
    if (tool.name === "ask_question" && tool.status === "done") return true;
    const art = tool.artifact;
    if (
      art && typeof art === "object" && art.userFacing !== false &&
      (art.relPath || art.name) && tool.status !== "failed" && tool.status !== "canceled"
    ) {
      return true;
    }
  }
  return false;
}

function isPageTurnOpener(item: Row): boolean {
  const kind = item?.kind;
  return kind === "user" || kind === "inbox" || kind === "wake" || kind === "turn-break";
}

function isNonBriefInbox(item: Row): boolean {
  return item?.kind === "inbox" && !item?.brief && !(typeof item?.cite === "string" && item.cite.trim());
}

function pageRawCap(limit: number): number {
  return Math.max(limit, Math.min(Math.max(limit * 10, PAGE_RAW_MIN), PAGE_RAW_MAX));
}

export function selectPageItems(window: Row[], limit: number | null): { items: Row[]; hasOlder: boolean } {
  if (limit === null) return { items: window, hasOlder: false };
  if (limit <= 0 || window.length === 0) return { items: [], hasOlder: false };
  if (limit === 1) return { items: window.slice(-1), hasOlder: window.length > 1 };

  const rawCap = pageRawCap(limit);
  const n = window.length;
  let visible = 0;
  let start = n;

  for (let i = n - 1; i >= 0; i -= 1) {
    start = i;
    if (isVisiblePageItem(window[i])) visible += 1;
    if (visible >= limit || (n - start) >= rawCap) break;
  }

  if (start > 0 && (n - start) < rawCap) {
    if (isNonBriefInbox(window[start])) {
      while (start > 0 && (n - start) < rawCap && isNonBriefInbox(window[start - 1])) {
        start -= 1;
      }
    } else if (!isPageTurnOpener(window[start])) {
      let j = start - 1;
      while (j >= 0 && (n - j) <= rawCap) {
        const it = window[j];
        if (isPageTurnOpener(it)) {
          start = j;
          if (isNonBriefInbox(it)) {
            while (start > 0 && (n - start) < rawCap && isNonBriefInbox(window[start - 1])) {
              start -= 1;
            }
          }
          break;
        }
        if (isVisiblePageItem(it)) break;
        start = j;
        j -= 1;
      }
    }
  }

  return { items: window.slice(start), hasOlder: start > 0 };
}

function escapeLike(term: string): string {
  return term.replace(/[\\%_]/g, "\\$&");
}

function extractSnippet(text: string, terms: string[], maxLen = 110): string {
  const clean = text.replace(/\s+/g, " ").trim();
  if (!clean) return "";
  if (clean.length <= maxLen) return clean;
  const low = clean.toLowerCase();
  let first = clean.length;
  for (const t of terms) {
    const idx = low.indexOf(t);
    if (idx >= 0 && idx < first) first = idx;
  }
  if (first >= clean.length) first = 0;
  const start = Math.max(0, first - 28);
  const end = Math.min(clean.length, start + maxLen);
  const prefix = start > 0 ? "…" : "";
  const suffix = end < clean.length ? "…" : "";
  return `${prefix}${clean.slice(start, end).trim()}${suffix}`;
}

export class Mirror {
  constructor(private sql: Sql) {
    sql.exec(SCHEMA);
  }

  private all(query: string, ...bindings: any[]): Row[] { return this.sql.exec(query, ...bindings).toArray(); }

  /** What is stored of a machine, for the uplink to skip conversations that have not changed. */
  manifest(machine: string): Record<string, string> {
    return Object.fromEntries(this.all("SELECT id, stamp FROM sessions WHERE machine = ?", machine).map((s) => [s.id, s.stamp]));
  }

  push(p: Push): { items: number } {
    if (p.first) this.sql.exec("DELETE FROM items WHERE session = ?", p.id);
    else if (p.remove?.length) {
      this.sql.exec("DELETE FROM items WHERE session = ? AND id IN (SELECT value FROM json_each(?))", p.id, JSON.stringify(p.remove));
    }
    for (const item of p.items) {
      this.sql.exec("INSERT OR REPLACE INTO items (session, id, ord, body) VALUES (?, ?, ?, ?)", p.id, String(item.id), Number(item.ord) || 0, JSON.stringify(item));
    }
    // The stamp is written with the last run of items, so a conversation cut short is pushed again.
    this.sql.exec(
      `INSERT INTO sessions (id, machine, summary, detail, archived, worker, sort, stamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT (id) DO UPDATE SET machine = excluded.machine, summary = excluded.summary, detail = excluded.detail,
         archived = excluded.archived, worker = excluded.worker, sort = excluded.sort, stamp = excluded.stamp`,
      p.id, p.machine, JSON.stringify(p.summary), JSON.stringify(p.detail), p.archived ? 1 : 0, p.worker ? 1 : 0,
      Number(p.summary.sort_at ?? p.summary.updated) || 0, p.stamp,
    );
    return { items: this.all("SELECT count(*) AS n FROM items WHERE session = ?", p.id)[0].n };
  }

  // The same answers a runner gives, from the copy, for when its machine is off -----------------------

  /** All mirrored session summaries (regardless of legacy worker/archived flags) for machines not in `except`. */
  allSummaries(except: string[] = []): Map<string, Row> {
    const out = new Map<string, Row>();
    const rows = this.all("SELECT id, summary, machine FROM sessions ORDER BY sort DESC")
      .filter((r) => !except.includes(r.machine));
    for (const r of rows) {
      const { asking_workers: _, pinned_workers: _p, ...summary } = JSON.parse(r.summary);
      out.set(String(r.id), { ...summary, machine: String(r.machine) });
    }
    return out;
  }

  /** `except`: the machines that answered for themselves. Flat list without worker/archived exclusion. */
  list(except: string[] = []): Row {
    const rows = this.all("SELECT summary, machine FROM sessions s WHERE EXISTS (SELECT 1 FROM items i WHERE i.session = s.id) ORDER BY sort DESC")
      .filter((r) => !except.includes(r.machine));
    const sessions = rows.map((r) => {
      const { asking_workers: _, pinned_workers: _p, ...row } = JSON.parse(r.summary);
      return row;
    });
    return { boot: "hub", seq: 0, sessions, appPrefs: {} };
  }

  /** One conversation with the newest `limit` visible items older than `before` (an item id or an ord), as a runner pages them. */
  page(id: string, limit: number | null, before: string | null): Row | null {
    const session = this.all("SELECT detail FROM sessions WHERE id = ?", id)[0];
    if (!session) return null;
    // Use the id as a tie-breaker so even a byte cut between equal ords is lossless.
    const at = before ? this.all("SELECT ord FROM items WHERE session = ? AND id = ?", id, before)[0] : null;
    const cutoff = before ? (Number.isFinite(Number(before)) ? Number(before) : -1e300) : 1e300;
    const args = at ? [id, at.ord, before] : [id, cutoff];
    const query = "SELECT body FROM items WHERE session = ? AND " +
      (at ? "(ord, id) < (?, ?)" : "ord < ?") + " ORDER BY ord DESC, id DESC";
    let items: Row[] = [];
    let hasOlder = false;
    if (limit === null) {
      items = this.all(query, ...args).reverse().map(r => JSON.parse(r.body));
    } else if (limit > 0) {
      limit = Math.min(limit, PAGE_VISIBLE);
      const fetchCap = limit === 1 ? 1 : pageRawCap(limit);
      const rows = this.all(query + " LIMIT ?", ...args, fetchCap + 1);
      const window: Row[] = [];
      const encoder = new TextEncoder();
      let bytes = 0;
      for (const row of rows) {
        bytes += encoder.encode(row.body).length + 2;
        if (window.length >= fetchCap || (window.length && bytes > PAGE_BYTES)) break;
        window.push(JSON.parse(row.body));
      }
      const paged = selectPageItems(window.reverse(), limit);
      items = paged.items;
      hasOlder = rows.length > window.length || paged.hasOlder;
    }
    return {
      boot: "hub", seq: 0, has_older: hasOlder, oldest_id: items[0]?.id ?? null,
      // Nothing can be sent while the machine that runs this conversation is off.
      session: { ...JSON.parse(session.detail), working: false, pose: "idle", question: null, can_send: false, offline: true, items },
    };
  }

  /** All slimmed transcript items for a session in ascending order (used for offline heuristic artifact extraction). */
  sessionItems(id: string): Row[] {
    return this.all("SELECT body FROM items WHERE session = ? ORDER BY ord ASC", id).map((r) => {
      try { return JSON.parse(String(r.body)); } catch { return null; }
    }).filter((x): x is Row => Boolean(x));
  }

  /** One slimmed transcript item as mirrored here, for expanding an item while its machine is offline. */
  item(sessionId: string, itemId: string): Row | null {
    const row = this.all("SELECT body FROM items WHERE session = ? AND id = ?", sessionId, itemId)[0];
    return row ? JSON.parse(row.body) : null;
  }

  /** Updates a mirrored conversation's visual/title fields in place when its owning machine is offline
   *  (or retired) and no online runner holds it. Pin state lives authoritatively in `agents` (Board). */
  organize(id: string, body: Row): boolean {
    const row = this.all("SELECT summary, detail FROM sessions WHERE id = ?", id)[0];
    if (!row) return false;
    const summary: Row = JSON.parse(String(row.summary));
    const detail: Row = JSON.parse(String(row.detail));

    if ("title" in body) {
      const val = typeof body.title === "string" ? body.title.trim() : "";
      if (val) {
        summary.title = val;
        detail.title = val;
      }
    }

    for (const key of ["shape", "face", "color"] as const) {
      if (key in body) {
        const val = typeof body[key] === "string" ? body[key].trim() : "";
        summary[key] = val || null;
        detail[key] = val || null;
      }
    }

    this.sql.exec(
      "UPDATE sessions SET summary = ?, detail = ?, stamp = '' WHERE id = ?",
      JSON.stringify(summary),
      JSON.stringify(detail),
      id,
    );
    return true;
  }

  /** Marks a mirrored conversation read when its owning machine is offline so stale unread dots clear. */
  markRead(id: string, nowSec = Date.now() / 1000): { read_at: number; changed: boolean } | null {
    const row = this.all("SELECT summary, detail FROM sessions WHERE id = ?", id)[0];
    if (!row) return null;
    const summary: Row = JSON.parse(String(row.summary));
    const detail: Row = JSON.parse(String(row.detail));
    const prevReadAt = Number(summary.read_at) || 0;
    const unreadAt = Number(summary.unread_at) || 0;
    const readAt = Math.max(prevReadAt, unreadAt, Number(summary.sort_at) || 0, nowSec);
    const changed = unreadAt > prevReadAt;
    summary.read_at = readAt;
    detail.read_at = readAt;
    this.sql.exec(
      "UPDATE sessions SET summary = ?, detail = ?, stamp = '' WHERE id = ?",
      JSON.stringify(summary),
      JSON.stringify(detail),
      id,
    );
    return { read_at: readAt, changed };
  }

  /** The machine a conversation lives on, as far as the copies here know. */
  owner(id: string): string | undefined {
    return this.sql.exec("SELECT machine FROM sessions WHERE id = ?", id).toArray()[0]?.machine as string | undefined;
  }

  /** Machines by how many conversations they have copied here, most first. */
  machines(): string[] {
    return this.sql.exec("SELECT machine, count(*) AS n FROM sessions GROUP BY machine ORDER BY n DESC").toArray().map((r: Row) => String(r.machine));
  }

  census(): Row {
    return {
      sessions: this.all("SELECT machine, count(*) AS sessions, sum(archived) AS archived, sum(worker) AS workers FROM sessions GROUP BY machine"),
      items: this.all("SELECT count(*) AS items, sum(length(body)) AS characters FROM items")[0],
    };
  }

  counts(machine: string): Record<string, number> {
    return Object.fromEntries(this.all("SELECT session, count(*) AS n FROM items WHERE session IN (SELECT id FROM sessions WHERE machine = ?) GROUP BY session", machine).map((r) => [r.session, r.n]));
  }

  /** Search across ALL mirrored conversations: titles first, then messages (user/agent/inbox), newest match per chat. */
  search(query: string, limit = 20, excludeIds?: Set<string>): SearchHit[] {
    const terms = String(query || "").trim().toLowerCase().split(/\s+/).filter(Boolean).slice(0, 5);
    if (!terms.length || limit <= 0) return [];
    const hits: SearchHit[] = [];
    const seen = new Set<string>();
    const titled = this.all(
      `SELECT id, summary FROM sessions WHERE ${terms.map(() => "summary LIKE ? ESCAPE '\\'").join(" AND ")} ORDER BY sort DESC LIMIT ?`,
      ...terms.map((t) => `%${escapeLike(t)}%`), limit * 4,
    );
    for (const r of titled) {
      const sid = String(r.id || "");
      if (!sid || excludeIds?.has(sid)) continue;
      let sum: any;
      try { sum = JSON.parse(String(r.summary || "{}")); } catch { continue; }
      const title = typeof sum.title === "string" ? sum.title.trim() : "";
      if (!title || !terms.every((t) => title.toLowerCase().includes(t))) continue;
      seen.add(sid);
      hits.push({ id: sid, title, snippet: typeof sum.preview === "string" ? sum.preview : "", ts: Number(sum.updated) || 0 });
      if (hits.length >= limit) return hits;
    }
    const where = terms.map(() => "i.body LIKE ? ESCAPE '\\'").join(" AND ");
    const bindings: unknown[] = terms.map((t) => `%${escapeLike(t)}%`);
    const scanLimit = Math.max(limit * 10, 160);
    bindings.push(scanLimit);
    const rows = this.all(
      `SELECT i.session, i.body, s.summary, s.sort
       FROM items i
       JOIN sessions s ON s.id = i.session
       WHERE ${where}
       ORDER BY s.sort DESC, i.ord DESC
       LIMIT ?`,
      ...bindings,
    );
    for (const r of rows) {
      const sid = String(r.session || "");
      if (!sid || seen.has(sid) || excludeIds?.has(sid)) continue;
      let item: any;
      try { item = JSON.parse(String(r.body || "{}")); } catch { continue; }
      if (!item || (item.kind !== "user" && item.kind !== "agent" && item.kind !== "inbox")) continue;
      const rawCite = typeof item.cite === "string" ? item.cite : "";
      const rawText = typeof item.text === "string" ? item.text : "";
      const combined = rawCite && rawText ? `${rawCite}\n${rawText}` : (rawCite || rawText);
      if (!combined) continue;
      const low = combined.toLowerCase();
      if (!terms.every((t) => low.includes(t))) continue;
      let title = sid;
      let fallbackTs = Number(r.sort) || 0;
      try {
        const sum = JSON.parse(String(r.summary || "{}"));
        if (typeof sum.title === "string" && sum.title.trim()) title = sum.title;
        if (typeof sum.updated === "number" && sum.updated > 0) fallbackTs = sum.updated;
      } catch {}
      const ts = typeof item.ts === "number" && item.ts > 0 ? item.ts : fallbackTs;
      seen.add(sid);
      hits.push({
        id: sid,
        title,
        snippet: extractSnippet(combined, terms),
        ts,
      });
      if (hits.length >= limit) break;
    }
    return hits;
  }
}
