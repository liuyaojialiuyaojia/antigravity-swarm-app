// @ts-ignore: node:sqlite has no types here; the test only needs a real SQLite.
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it, vi } from "vitest";
import { Hub } from "../src/hub";
import { person, setPerson } from "../src/text";

if (typeof (globalThis as any).WebSocketRequestResponsePair === "undefined") {
  (globalThis as any).WebSocketRequestResponsePair = class {
    constructor(public request: string, public response: string) {}
  };
}

interface CapturedHttp {
  machine: string;
  method: string;
  path: string;
  contentType: string | null;
  body: string;
}

function makeHub(env: Record<string, unknown> = {}) {
  const db = new DatabaseSync(":memory:");
  const sql = {
    exec(query: string, ...bindings: any[]) {
      if (!bindings.length && query.includes(";")) { db.exec(query); return { toArray: () => [] }; }
      const statement = db.prepare(query);
      const rows = /^\s*(SELECT|INSERT[^;]*RETURNING)/i.test(query) ? statement.all(...bindings) : (statement.run(...bindings), []);
      return { toArray: () => rows as any[] };
    },
  };

  const sockets: { ws: any; tags: string[] }[] = [];
  let alarmAt: number | null = null;
  const ctx = {
    storage: {
      sql,
      transactionSync<T>(fn: () => T) { return fn(); },
      async getAlarm() { return alarmAt; },
      async setAlarm(at: number) { alarmAt = at; },
    },
    setWebSocketAutoResponse() {},
    acceptWebSocket(ws: any, tags: string[] = []) {
      sockets.push({ ws, tags });
    },
    getWebSockets(tag?: string) {
      return (tag ? sockets.filter((s) => s.tags.includes(tag)) : sockets).map((s) => s.ws);
    },
    getTags(ws: any) {
      return sockets.find((s) => s.ws === ws)?.tags ?? [];
    },
    getWebSocketAutoResponseTimestamp() { return new Date(); },
    waitUntil(_p: Promise<unknown>) {},
  };

  const hub = new Hub(ctx as any, env as any);
  const requests: CapturedHttp[] = [];

  function connectRunner(
    machine: string,
    hello: Record<string, unknown>,
    handler: (req: CapturedHttp) => { status?: number; body?: unknown },
  ) {
    let attachment: unknown = null;
    const pending = new Map<number, { method: string; path: string; contentType: string | null; chunks: number; parts: string[] }>();
    const ws = {
      readyState: 1,
      serializeAttachment(v: unknown) { attachment = v; },
      deserializeAttachment() { return attachment; },
      close() {
        ws.readyState = 3;
        const idx = sockets.findIndex((s) => s.ws === ws);
        if (idx >= 0) sockets.splice(idx, 1);
      },
      send(raw: string) {
        const m = JSON.parse(raw);
        if (m.type === "http") {
          // Ignore background event-stream follows and shared-state pushes in these tests.
          if (m.path.startsWith("/v1/events")) return;
          if (m.chunks === 0) {
            respond(m.id, { machine, method: m.method, path: m.path, contentType: m.content_type ?? null, body: "" });
          } else {
            pending.set(m.id, { method: m.method, path: m.path, contentType: m.content_type ?? null, chunks: m.chunks, parts: [] });
          }
        } else if (m.type === "http_data") {
          const p = pending.get(m.id);
          if (!p) return;
          p.parts.push(Buffer.from(m.data, "base64").toString("utf8"));
          if (p.parts.length >= p.chunks) {
            pending.delete(m.id);
            respond(m.id, { machine, method: p.method, path: p.path, contentType: p.contentType, body: p.parts.join("") });
          }
        }
      },
    };
    function respond(id: number, req: CapturedHttp) {
      requests.push(req);
      const out = handler(req);
      const status = out.status ?? 200;
      const text = JSON.stringify(out.body ?? {});
      queueMicrotask(() => {
        hub.webSocketMessage(ws as any, JSON.stringify({ type: "http_head", id, status, headers: { "Content-Type": "application/json" } }));
        hub.webSocketMessage(ws as any, JSON.stringify({ type: "http_body", id, data: Buffer.from(text).toString("base64") }));
        hub.webSocketMessage(ws as any, JSON.stringify({ type: "http_end", id }));
      });
    }
    // Replace any existing socket for the same machine name.
    for (let i = sockets.length - 1; i >= 0; i--) {
      if (sockets[i].tags[0] === machine) sockets.splice(i, 1);
    }
    sockets.push({ ws, tags: [machine] });
    hub.webSocketMessage(ws as any, JSON.stringify({ type: "hello", home: "~", engines: {}, busy: [], ...hello }));
    return ws;
  }

  return { hub, requests, connectRunner, sockets };
}

describe("Hub /v1/sessions and /v1/meta", () => {
  it("times out one GET without disconnecting its runner or failing other requests", async () => {
    vi.useFakeTimers();
    try {
      const { hub, connectRunner } = makeHub();
      const ws = connectRunner("mac", { always_on: true, default: true }, () => ({ body: { ok: true } }));
      const send = ws.send.bind(ws);
      const messages: any[] = [];
      ws.send = (raw) => {
        const m = JSON.parse(raw);
        messages.push(m);
        if (!m.path?.endsWith("/slow")) send(raw);
      };
      const get = (id: string) => hub.fetch(new Request("https://hub.test/v1/sessions/" + id));
      const slow = get("slow");
      await vi.advanceTimersByTimeAsync(30_000);
      expect((await get("fast")).status).toBe(200);
      await vi.advanceTimersByTimeAsync(15_000);
      const id = messages.find(m => m.path?.endsWith("/slow")).id;
      const timeout = await slow;
      expect(timeout.status).toBe(504);
      expect(await timeout.json()).toEqual({ error: "runner request timed out" });
      expect(messages.filter(m => m.type === "http_abort")).toEqual([{ type: "http_abort", id }]);
      expect(ws.readyState).toBe(1);
      hub.webSocketMessage(ws as any, JSON.stringify({ type: "http_head", id, status: 200 }));
      expect((await get("still-live")).status).toBe(200);
    } finally {
      vi.useRealTimers();
    }
  });

  it("delivers and persists App roles before the first turn and rejects invalid input before dispatch", async () => {
    const {hub, connectRunner, requests} = makeHub();
    connectRunner("mac", {always_on:true, default:true}, req => ({
      body: {session: {id:"role-session"}, seen: JSON.parse(req.body || "{}")},
    }));
    const create = (roles: string[]) => hub.fetch(new Request("https://hub.test/v1/sessions", {
      method:"POST", body: JSON.stringify({engine:"codex", text:"go", roles}),
    }));
    const count = requests.length;
    expect((await create(["invalid"])).status).toBe(400);
    expect(requests).toHaveLength(count);
    const roles = ["orchestrate", "discussion"];
    const data: any = await (await create(roles)).json();
    expect(data.seen.roles).toEqual(roles);
    const stored: any = await (await hub.fetch(new Request("https://hub.test/api/agents/" + data.agent))).json();
    expect(JSON.parse(stored.roles)).toEqual(roles);
  });

  it("passes engine defaults or an explicit override before the first App turn", async () => {
    const { hub, connectRunner } = makeHub();
    let id = 0;
    connectRunner("mac", { always_on: true, default: true }, (req) => ({
      body: { session: { id: "session-" + ++id }, seen: JSON.parse(req.body || "{}") },
    }));
    for (const [engine, override, expected] of [
      ["claude-code-2", undefined, 400000], ["antigravity", 0, 400000],
      ["codex-2", undefined, 400000], ["codex", 0, 400000], ["codex", 500000, 500000], ["claude-code", 650000, 650000],
    ] as const) {
      const res = await hub.fetch(new Request("https://hub.test/v1/sessions", {
        method: "POST", body: JSON.stringify({ engine, text: "go", compact_at: override }),
      }));
      expect(res.status).toBe(200);
      const data: any = await res.json();
      expect(data.seen.compact_at).toBe(expected);
      const agent = await hub.fetch(new Request("https://hub.test/api/agents/" + data.agent));
      expect((await agent.json() as any).compact_at).toBe(override ?? 0);
    }
  });

  it("POST /v1/sessions routes to the default cloud runner and forwards cwd as given (~/workspace when absent)", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, () => ({ body: { session: { id: "mac-s" } } }));
    connectRunner("cloud", { always_on: true, default: true }, (req) => ({ body: { session: { id: "cloud-s" }, seen: JSON.parse(req.body || "{}") } }));

    for (const [payload, cwd] of [
      [{ text: "hello" }, "~/workspace"],
      [{ text: "empty cwd", cwd: "" }, "~/workspace"],
      [{ text: "tilde cwd", cwd: "~" }, "~"],
      [{ text: "named folder", cwd: "~/Research/paper" }, "~/Research/paper"],
      [{ text: "abs path", cwd: "/Users/ada/Projects/infra" }, "/Users/ada/Projects/infra"],
    ] as [Record<string, unknown>, string][]) {
      const res = await hub.fetch(new Request("https://hub.test/v1/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }));
      expect(res.status).toBe(200);
      const data: any = await res.json();
      expect(data.session.id).toBe("cloud-s");
      expect(data.seen).toEqual({ text: payload.text, cwd, compact_at: 400000 });
    }
    expect(requests.filter((r) => r.path === "/v1/sessions").every((r) => r.machine === "cloud")).toBe(true);
  });

  it("POST /v1/sessions with machine routes to that machine and strips machine from the body", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, (req) => ({ body: { session: { id: "mac-s" }, seen: JSON.parse(req.body || "{}") } }));
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { session: { id: "cloud-s" } } }));
    const res = await hub.fetch(new Request("https://hub.test/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "on the mac", machine: "mac", cwd: "~/Documents" }),
    }));
    expect(res.status).toBe(200);
    const data: any = await res.json();
    expect(data.session.id).toBe("mac-s");
    expect(data.seen).toEqual({ text: "on the mac", cwd: "~/Documents", compact_at: 400000 });
    const sessionReqs = requests.filter((r) => r.path === "/v1/sessions");
    expect(sessionReqs).toHaveLength(1);
    expect(sessionReqs[0].machine).toBe("mac");
  });

  it("POST /v1/sessions with an offline machine answers 503 without contacting any runner", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { session: { id: "cloud-s" } } }));
    const res = await hub.fetch(new Request("https://hub.test/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "hi", machine: "mac" }),
    }));
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ error: "machine mac is offline" });
    expect(requests.filter((r) => r.path === "/v1/sessions")).toHaveLength(0);
  });

  it("POST /v1/sessions still targets the default machine during on_demand fallback", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, () => ({ body: { session: { id: "mac-s" } } }));
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { session: { id: "cloud-1" } } }));
    // Cloud reconnects as on_demand fallback (default: false, on_demand: true).
    connectRunner("cloud", { always_on: true, default: false, on_demand: true }, () => ({ body: { session: { id: "cloud-od" } } }));

    const res = await hub.fetch(new Request("https://hub.test/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "fallback chat" }),
    }));
    expect(res.status).toBe(200);
    const created: any = await res.json();
    expect(created).toMatchObject({
      agent: expect.stringMatching(/^[a-z0-9-]+$/),
      session: { id: "cloud-od", pin: "toplevel", pin_order: 1000, pin_folded: false },
    });
    const sessionReqs = requests.filter((r) => r.path === "/v1/sessions");
    expect(sessionReqs).toHaveLength(1);
    expect(sessionReqs[0].machine).toBe("cloud");
    expect(JSON.parse(sessionReqs[0].body)).toEqual({ text: "fallback chat", cwd: "~/workspace", compact_at: 400000 });
  });

  it("shares manual project order, appends new folders and ignores subsequent activity", async () => {
    const { hub, connectRunner, sockets } = makeHub();
    const sessions: { id: string; cwd: string; updated: number }[] = [];
    connectRunner("mac", { always_on: true, default: true }, req => {
      if (req.method === "POST" && req.path === "/v1/sessions") {
        const { cwd } = JSON.parse(req.body!);
        const session = { id: "s" + sessions.length, cwd, updated: sessions.length + 1 };
        sessions.push(session);
        return { body: { session } };
      }
      return { body: { sessions } };
    });
    const post = (path: string, body: object) => hub.fetch(new Request("https://hub.test/v1/" + path, {
      method: "POST", body: JSON.stringify(body),
    }));
    const order = async () => (await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json() as any).projectOrder;
    for (const cwd of ["/Users/a/work/A", "/home/b/work/B/", "/Users/a/other/B"]) {
      expect((await post("sessions", { cwd, text: "hello" })).status).toBe(200);
    }
    expect(await order()).toEqual(["B", "A"]);
    sessions[0].updated = 100;
    expect(await order()).toEqual(["B", "A"]);
    const events: string[] = [];
    sockets.push({ ws: { readyState: 1, send(raw: string) { events.push(raw); }, close() {} }, tags: ["feed"] });
    expect((await post("projects/reorder", { order: ["A", "B"] })).status).toBe(200);
    expect(events.some(raw => JSON.parse(raw).e.includes('"type":"list"'))).toBe(true);
    expect((await post("projects/reorder", { order: ["A", "A"] })).status).toBe(400);
    expect((await post("sessions", { cwd: "~/workspace", text: "new" })).status).toBe(200);
    sessions[3].updated = 300;
    expect(await order()).toEqual(["A", "B", "Workspace"]);
  });

  it("POST /v1/sessions returns the adopted board agent id matching GET /v1/sessions?v=2 agents map", async () => {
    const { hub, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.method === "POST" && req.path === "/v1/sessions") {
        return { body: { session: { id: "cloud-new-1", title: "New chat", model: "opus", engine: "claude" } } };
      }
      if (req.method === "GET" && (req.path === "/v1/sessions" || req.path.startsWith("/v1/sessions?"))) {
        return { body: { boot: "c1", seq: 1, sessions: [{ id: "cloud-new-1", title: "New chat", updated: 1000 }], archived: [] } };
      }
      return { status: 404, body: { error: "not found" } };
    });

    const createRes = await hub.fetch(new Request("https://hub.test/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "hello avatar" }),
    }));
    expect(createRes.status).toBe(200);
    const created: any = await createRes.json();
    expect(typeof created.agent).toBe("string");
    expect(created.agent.length).toBeGreaterThan(0);
    expect(created.session).toMatchObject({ id: "cloud-new-1", pin: "toplevel" });

    const listRes = await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"));
    expect(listRes.status).toBe(200);
    const list: any = await listRes.json();
    expect(list.agents?.["cloud-new-1"]).toBe(created.agent);
  });

  it("GET /v1/meta asks the default cloud machine, or the machine named by ?machine=, and returns its folders", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, () => ({
      body: { models: ["mac-m"], folders: [{ path: "~/workspace", name: "workspace" }, { path: "~/Documents", name: "Documents" }] },
    }));
    connectRunner("cloud", { always_on: true, default: true }, () => ({
      body: { models: ["cloud-m"], folders: [{ path: "~/workspace", name: "workspace" }] },
    }));

    const res = await hub.fetch(new Request("https://hub.test/v1/meta"));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ models: ["cloud-m"], machine: "cloud", folders: [{ path: "~/workspace", name: "workspace" }] });
    let metaReqs = requests.filter((r) => r.path === "/v1/meta");
    expect(metaReqs).toHaveLength(1);
    expect(metaReqs[0].machine).toBe("cloud");

    const mac = await hub.fetch(new Request("https://hub.test/v1/meta?machine=mac"));
    expect(mac.status).toBe(200);
    expect(await mac.json()).toEqual({
      models: ["mac-m"], machine: "mac",
      folders: [{ path: "~/workspace", name: "workspace" }, { path: "~/Documents", name: "Documents" }],
    });
    metaReqs = requests.filter((r) => r.path.startsWith("/v1/meta"));
    expect(metaReqs.map((r) => r.machine)).toEqual(["cloud", "mac"]);

    const offline = await hub.fetch(new Request("https://hub.test/v1/meta?machine=gone"));
    expect(offline.status).toBe(503);
    expect(await offline.json()).toEqual({ error: "machine gone is offline" });
    expect(requests.filter((r) => r.path.startsWith("/v1/meta"))).toHaveLength(2);
  });

  it("GET /v1/meta defaults folders to [] when the runner sends none", async () => {
    const { hub, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { models: ["cloud-m"] } }));
    const res = await hub.fetch(new Request("https://hub.test/v1/meta"));
    expect(await res.json()).toEqual({ models: ["cloud-m"], machine: "cloud", folders: [] });
  });

  it("GET /v1/machines lists connected machines, default first, with online/always_on/last", async () => {
    const { hub, connectRunner, sockets } = makeHub();
    connectRunner("zeta", { always_on: false, default: false }, () => ({ body: {} }));
    connectRunner("mac", { always_on: false, default: false }, (req) => ({ body: req.path === "/v1/sessions" ? { session: { id: "mac-s" } } : {} }));
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
    const made = await hub.fetch(new Request("https://hub.test/v1/sessions", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: "x", machine: "mac", agent: "someone" }),
    }));
    expect(made.status).toBe(200);
    // zeta goes away: it is still known only while connected or mirrored, so it drops out of the list.
    sockets.find((s) => s.tags[0] === "zeta")!.ws.close();
    const res = await hub.fetch(new Request("https://hub.test/v1/machines"));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      machines: [
        { name: "cloud", online: true, default: true, always_on: true, last: false },
        { name: "mac", online: true, default: false, always_on: false, last: true },
      ],
    });
  });
});

describe("Hub /v1/usage", () => {
  it("merges accounts across runners, prefers healthy OAuth over 429, drops unsigned placeholders, and caches", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, () => ({
      body: {
        groups: [{ name: "Gemini Models", models: "Gemini 4 Neon", buckets: [{ id: "gemini-weekly", window: "weekly", remaining: 0.45, reset: 100 }] }],
        note: "quota note",
        accounts: [
          { name: "Claude 1", kind: "claude", plan: null, limits: [], note: "a@example.com", error: "Claude usage answered 429" },
          { name: "Antigravity", kind: "antigravity", email: "g@example.com", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: 0.45, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));
    connectRunner("mac", { always_on: false, default: false }, () => ({
      body: {
        groups: [{ name: "Gemini Models", models: "Gemini 4 Neon", buckets: [{ id: "gemini-weekly", window: "weekly", remaining: 0.53, reset: 100 }] }],
        note: "quota note",
        accounts: [
          { name: "Claude 1", kind: "claude", plan: "Max 5x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.75, reset: 200, key: true }], note: "a@example.com", updated: 1000 },
          { name: "Claude 2", kind: "claude", plan: "Max 20x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, reset: 200, key: true }], note: "b@example.com", updated: 1000 },
          { name: "Antigravity", kind: "antigravity", email: "g@example.com", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: 0.53, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));
    connectRunner("codelab", { always_on: true, default: false }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude", kind: "claude", plan: null, limits: [], note: "", error: "Claude Code is not signed in" },
          { name: "Antigravity", kind: "antigravity", email: "g@example.com", plan: null, limits: [], note: "", error: "Antigravity quota unavailable: agy is not running" },
        ],
      },
    }));

    const res1 = await hub.fetch(new Request("https://hub.test/v1/usage"));
    expect(res1.status).toBe(200);
    const body1: any = await res1.json();
    expect(body1.accounts.map((a: any) => [a.name, a.plan, a.limits[0]?.remaining, a.error ?? null])).toEqual([
      ["Claude 1", "Max 5x", 0.75, null],
      ["Claude 2", "Max 20x", 0.9, null],
      ["Antigravity", "Google AI Ultra", 0.45, null],
    ]);
    const usageCountAfterFirst = requests.filter((r) => r.path === "/v1/usage").length;
    expect(usageCountAfterFirst).toBe(3);

    // Second request immediately uses hub cache without polling any runner again.
    const res2 = await hub.fetch(new Request("https://hub.test/v1/usage"));
    expect(res2.status).toBe(200);
    expect(await res2.json()).toEqual(body1);
    expect(requests.filter((r) => r.path === "/v1/usage")).toHaveLength(usageCountAfterFirst);
  });

  it("falls back to persisted snapshot when Mac goes offline and cloud still answers 429", async () => {
    const { hub, connectRunner } = makeHub();
    let cloudAg = 0.45;
    connectRunner("cloud", { always_on: true, default: true }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude 1", kind: "claude", plan: null, limits: [], note: "a@example.com", error: "Claude usage answered 429" },
          { name: "Antigravity", kind: "antigravity", email: "g@example.com", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: cloudAg, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));
    const macWs = connectRunner("mac", { always_on: false, default: false }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude 1", kind: "claude", plan: "Max 5x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.75, reset: 200, key: true }], note: "a@example.com", updated: 1000 },
          { name: "Claude 2", kind: "claude", plan: "Max 20x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, reset: 200, key: true }], note: "b@example.com", updated: 1000 },
        ],
      },
    }));

    const first = await hub.fetch(new Request("https://hub.test/v1/usage"));
    expect(first.status).toBe(200);

    // Mac disconnects, cloud reconnects (clearing short-term memory cache) and still returns 429 for Claude 1.
    macWs.close();
    cloudAg = 0.44;
    connectRunner("cloud", { always_on: true, default: true }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude 1", kind: "claude", plan: null, limits: [], note: "a@example.com", error: "Claude usage answered 429" },
          { name: "Antigravity", kind: "antigravity", email: "g@example.com", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: cloudAg, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));

    const second = await hub.fetch(new Request("https://hub.test/v1/usage"));
    expect(second.status).toBe(200);
    const body2: any = await second.json();
    expect(body2.accounts.map((a: any) => [a.name, a.plan, a.limits[0]?.remaining, a.error ?? null])).toEqual([
      ["Claude 1", "Max 5x", 0.75, null],
      ["Claude 2", "Max 20x", 0.9, null],
      ["Antigravity", "Google AI Ultra", 0.44, null],
    ]);
  });

  it("POST /v1/sessions/<id>/cancel marks the agent stopped so an immediate runner restart never auto-resumes it", async () => {
    const { hub, connectRunner } = makeHub();
    const received: any[] = [];
    const ws = connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.path === "/v1/sessions/S-TOP/cancel") return { status: 200, body: { ok: true } };
      return { status: 200, body: {} };
    });
    const origSend = ws.send.bind(ws);
    ws.send = (data: string) => {
      try { received.push(JSON.parse(data)); } catch { /* ignore */ }
      origSend(data);
    };

    // Adopt top-level chat and start an app turn (working=2)
    await hub.fetch(new Request("https://hub.test/sync/agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Agentix-Machine": "cloud" },
      body: JSON.stringify({ session_id: "S-TOP", cwd: "~", engine: "antigravity", model: "gemini-4-neon-high" }),
    }));
    hub.webSocketMessage(ws as any, JSON.stringify({ type: "own_turn", session_id: "S-TOP" }));

    // Ada clicks Stop in the app
    const res = await hub.fetch(new Request("https://hub.test/v1/sessions/S-TOP/cancel", { method: "POST" }));
    expect(res.status).toBe(200);

    // Runner immediately reconnects with empty busy/own
    const before = received.length;
    hub.webSocketMessage(ws as any, JSON.stringify({ type: "hello", home: "~", engines: {}, busy: [], own: [], always_on: true, default: true }));
    const sends = received.slice(before).filter((m) => m.type === "send");
    expect(sends).toEqual([]);
  });

  it("POST /v1/sessions/<id>/engine switches a board agent through the board and forwards other conversations", async () => {
    const { hub, requests, connectRunner } = makeHub();
    const received: any[] = [];
    const engines = {
      "claude-code": { models: ["opus", "haiku"], default: "opus", family: "claude-code" },
      "claude-code-2": { models: ["opus", "haiku"], default: "opus", family: "claude-code" },
    };
    const ws = connectRunner("cloud", { always_on: true, default: true, engines }, (req) => {
      if (req.path === "/v1/sessions/LONE/model") return { status: 200, body: { ok: true } };
      return { status: 200, body: {} };
    });
    const origSend = ws.send.bind(ws);
    ws.send = (data: string) => {
      try { received.push(JSON.parse(data)); } catch { /* ignore */ }
      origSend(data);
    };
    await hub.fetch(new Request("https://hub.test/sync/agent?machine=cloud", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: "S-AG", cwd: "~", engine: "claude-code", model: "opus" }),
    }));
    const before = received.length;
    const res = await hub.fetch(new Request("https://hub.test/v1/sessions/S-AG/engine", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ engine: "claude-code-2", model: "haiku" }),
    }));
    const got: any = await res.json();
    expect(got.error ?? null).toBeNull();
    expect(got).toMatchObject({ engine: "claude-code-2", model: "haiku", moved: false });
    expect(received.slice(before)).toContainEqual({ type: "set_engine", session_id: "S-AG", engine: "claude-code-2", model: "haiku" });

    const lone = await hub.fetch(new Request("https://hub.test/v1/sessions/LONE/engine", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ engine: "claude-code-2", model: "opus" }),
    }));
    expect(lone.status).toBe(200);
    const fwd = requests.find((r: any) => r.path === "/v1/sessions/LONE/model");
    expect(fwd && JSON.parse(fwd.body)).toEqual({ model: "opus", engine: "claude-code-2" });
  });

  it("forwards /v1/instructions?target=... and preserves raw string values for instructions:* in settings", async () => {
    const { hub, requests, connectRunner } = makeHub();
    const stored: Record<string, string> = {
      agentix: "shared",
      gemini: "gemini style",
      claude: "claude notes",
    };
    connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.path.startsWith("/v1/instructions")) {
        const u = new URL("https://x" + req.path);
        const target = u.searchParams.get("target") ?? "gemini";
        if (req.method === "POST") {
          const body = JSON.parse(req.body || "{}");
          stored[body.target ?? target] = body.text;
          return { status: 200, body: { target: body.target ?? target, text: body.text, max: 24000 } };
        }
        return { status: 200, body: { target, text: stored[target] ?? "", max: 24000 } };
      }
      if (req.path === "/v1/control") {
        if (req.method === "POST") {
          const body = JSON.parse(req.body || "{}");
          const key = body.key === "instructions" ? "instructions:gemini" : body.key;
          const target = key.replace(/^instructions:/, "");
          stored[target] = body.value;
          return { status: 200, body: { key, group: "Instructions", label: target, value: body.value } };
        }
        return {
          status: 200,
          body: {
            settings: [
              { key: "instructions:agentix", group: "Instructions", label: "agentix", value: stored.agentix },
              { key: "instructions:gemini", group: "Instructions", label: "gemini", value: stored.gemini },
              { key: "instructions:claude", group: "Instructions", label: "claude", value: stored.claude },
            ],
          },
        };
      }
      return { status: 200, body: {} };
    });

    const getRes = await hub.fetch(new Request("https://hub.test/v1/instructions?target=agentix"));
    expect(getRes.status).toBe(200);
    expect(await getRes.json()).toEqual({ target: "agentix", text: "shared", max: 24000 });
    expect(requests.some((r) => r.method === "GET" && r.path === "/v1/instructions?target=agentix")).toBe(true);

    // MCP `settings` read with legacy `instructions` alias maps to `instructions:gemini`.
    const readAlias: any = await (hub as any).settings({ key: "instructions" });
    expect(readAlias.isError).toBe(false);
    expect(readAlias.text).toContain("instructions:gemini");
    expect(readAlias.text).toContain("gemini style");

    // MCP `settings` write to `instructions:agentix` keeps `"true"` as a string (not JSON-parsed to boolean).
    const writeAgentix: any = await (hub as any).settings({ key: "instructions:agentix", value: "true" });
    expect(writeAgentix.isError).toBe(false);
    expect(stored.agentix).toBe("true");
    expect(typeof stored.agentix).toBe("string");
  });
});

describe("Hub MCP caller", () => {
  async function mcp(hub: any, body: Record<string, unknown>, session?: string): Promise<{ session: string; json: any }> {
    const res = await hub.fetch(new Request("https://hub.test/mcp", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(session ? { "Mcp-Session-Id": session } : {}) },
      body: JSON.stringify({ jsonrpc: "2.0", ...body }),
    }));
    return { session: res.headers.get("Mcp-Session-Id") ?? session ?? "", json: await res.json() };
  }

  function answering(hub: any, ws: any, answer: (m: any) => Record<string, unknown>) {
    const send = ws.send;
    ws.send = (raw: string) => {
      const m = JSON.parse(raw);
      if (m.type !== "whose") return send(raw);
      queueMicrotask(() => hub.webSocketMessage(ws, JSON.stringify({ type: "whose_answer", id: m.id, ...answer(m) })));
    };
  }

  it("a call alongside one that found its conversation keeps that agent instead of making an outside one", async () => {
    const { hub, connectRunner } = makeHub();
    const saved = Hub.TOOL_USE_RETRY;
    Hub.TOOL_USE_RETRY = [1, 1, 1, 1];
    try {
      const ws = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
      // Claude Code writes parallel tool calls to its transcript one after another: only the first is there yet.
      answering(hub, ws, (m) => (m.tool_use_id === "toolA" ? { session_id: "S-CC" } : {}));
      const name = (hub as any).board.adopt("cloud", { session_id: "S-CC", engine: "claude-code", model: "opus", cwd: "~" }).name;
      const { session } = await mcp(hub, { id: 1, method: "initialize", params: { clientInfo: { name: "claude-code", title: "Claude Code" } } });
      const call = (id: number, tool: string) => mcp(hub, { id, method: "tools/call", params: { name: "agents", arguments: {}, _meta: { "claudecode/toolUseId": tool } } }, session);
      const [a, b] = await Promise.all([call(2, "toolA"), call(3, "toolB")]);
      expect(a.json.result.content[0].text).toContain(`@${name} (you)`);
      expect(b.json.result.content[0].text).toContain(`@${name} (you)`);
      expect((hub as any).board.list().filter((x: any) => x.machine === "external")).toHaveLength(0);
    } finally {
      Hub.TOOL_USE_RETRY = saved;
    }
  });

  it("a retired conversation's calls are refused and never take its agent back (app-bugs#155)", async () => {
    const { hub, connectRunner } = makeHub();
    const ws = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
    const board = (hub as any).board;
    const name = board.adopt("cloud", { session_id: "OLD", engine: "antigravity-2", model: "gemini-4-neon-medium", cwd: "~" }).name;
    // The runner still maps the old conversation to the agent.
    answering(hub, ws, () => ({ session_id: "OLD", engine: "antigravity-2", model: "gemini-4-neon-medium", agent: name }));
    const sql = (hub as any).ctx.storage.sql;
    sql.exec("UPDATE agents SET engine = 'claude-code', model = 'sonnet@low', session_id = NULL WHERE name = ?", name);
    sql.exec("INSERT INTO retired (session, machine, at, agent) VALUES ('OLD', 'cloud', ?, ?)", Date.now(), name);
    const { session } = await mcp(hub, { id: 1, method: "initialize", params: { clientInfo: { name: "antigravity" } } });
    const res = await mcp(hub, { id: 2, method: "tools/call", params: { name: "agents", arguments: {}, _meta: { "antigravity.google/conversation_id": "OLD" } } }, session);
    expect(res.json.result.isError).toBe(true);
    expect(res.json.result.content[0].text).toContain("retired");
    expect(board.agent(name)).toMatchObject({ engine: "claude-code", model: "sonnet@low", session_id: null });
  });
});

describe("Hub WebSocket close resilience", () => {
  it("Hub.live() skips closing/closed sockets, preferring an open socket or falling back offline", async () => {
    const { hub, connectRunner, sockets } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { models: ["m1"], folders: [] } }));
    // Append a stale CLOSING socket after the open one (as getWebSockets() can retain during close handshake).
    let staleSent = 0;
    sockets.push({
      ws: {
        readyState: 2,
        deserializeAttachment: () => ({ always_on: true, default: true }),
        serializeAttachment() {},
        send() { staleSent += 1; throw new TypeError("Can't call WebSocket send() after close()."); },
        close() {},
      },
      tags: ["cloud"],
    });

    const okRes = await hub.fetch(new Request("https://hub.test/v1/meta"));
    expect(okRes.status).toBe(200);
    expect(staleSent).toBe(0);

    // When the only socket is CLOSED, /v1/meta returns 503 offline instead of 500.
    sockets.splice(0, 1);
    sockets[0].ws.readyState = 3;
    const offlineRes = await hub.fetch(new Request("https://hub.test/v1/meta"));
    expect(offlineRes.status).toBe(503);
    expect(staleSent).toBe(0);
  });

  it("Hub.carry() catches send() after close and falls back to copied() instead of throwing 500", async () => {
    const { hub, connectRunner } = makeHub();
    const ws = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { sessions: [], archived: [] } }));
    // Simulate a socket whose readyState still looks OPEN at selection time, then throws on send().
    ws.send = () => { throw new TypeError("Can't call WebSocket send() after close()."); };

    const listRes = await hub.fetch(new Request("https://hub.test/v1/sessions"));
    expect(listRes.status).toBe(200);
    const listBody: any = await listRes.json();
    expect(Array.isArray(listBody.sessions)).toBe(true);

    // Re-attach a socket that throws on send() for an unmirrored POST endpoint: must fall back to 503, not 500.
    const ws2 = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
    ws2.send = () => { throw new TypeError("Can't call WebSocket send() after close()."); };
    const presRes = await hub.fetch(new Request("https://hub.test/v1/presence", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ active: true }),
    }));
    expect(presRes.status).toBe(503);
  });

  it("POST /sync/shared ignores a peer socket that throws on send() and still notifies healthy peers", async () => {
    const { hub, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
    const brokenPeer = connectRunner("mac", { always_on: false, default: false }, () => ({ body: {} }));
    brokenPeer.send = () => { throw new TypeError("Can't call WebSocket send() after close()."); };
    const healthyPeer = connectRunner("linux", { always_on: false, default: false }, () => ({ body: {} }));
    const received: any[] = [];
    const origSend = healthyPeer.send.bind(healthyPeer);
    healthyPeer.send = (raw: string) => {
      received.push(JSON.parse(raw));
      origSend(raw);
    };

    const res = await hub.fetch(new Request("https://hub.test/sync/shared?machine=cloud", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ put: { "a.txt": { hash: "h1", body: "aGk=", exec: false } }, gone: [] }),
    }));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ ok: true });
    expect(received.some((m) => m.type === "shared")).toBe(true);
  });

  it("GET /exec/<machine> requires Upgrade: websocket (400) and handoff survives a dead on-demand socket", async () => {
    const { hub, connectRunner } = makeHub();
    const badRes = await hub.fetch(new Request("https://hub.test/exec/cloud"));
    expect(badRes.status).toBe(400);

    // On-demand runner whose serializeAttachment throws because the socket died mid-handoff.
    const onDemand = connectRunner("cloud", { always_on: true, default: false, on_demand: true }, () => ({ body: {} }));
    onDemand.serializeAttachment = () => { throw new TypeError("WebSocket is closed"); };
    const savedPair = (globalThis as any).WebSocketPair;
    const savedResp = globalThis.Response;
    let accepted = false;
    (globalThis as any).WebSocketPair = class {
      0 = { client: true };
      1 = { readyState: 1, close() {}, send() {}, serializeAttachment() {}, deserializeAttachment: () => null };
    };
    (globalThis as any).Response = class FakeResponse {
      constructor(public body: any, public init: any) {
        if (init?.status === 101 && init?.webSocket) accepted = true;
      }
      get status() { return this.init?.status ?? 200; }
    };
    try {
      const res = await hub.fetch(new Request("https://hub.test/exec/cloud", {
        headers: { Upgrade: "websocket" },
      }));
      expect(res.status).toBe(101);
      expect(accepted).toBe(true);
    } finally {
      (globalThis as any).WebSocketPair = savedPair;
      (globalThis as any).Response = savedResp;
    }
  });

  it("feeds environment.repos from configs into board spawn and agents", async () => {
    const { hub, connectRunner } = makeHub();
    const sent: any[] = [];
    const ws = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
    const origSend = ws.send.bind(ws);
    ws.send = (raw: string) => {
      sent.push(JSON.parse(raw));
      origSend(raw);
    };
    hub.webSocketMessage(ws as any, JSON.stringify({
      type: "hello",
      home: "~",
      default: true,
      engines: { "claude-code": { models: ["opus"], default: "opus" } },
      busy: [],
    }));

    // Seed environment config with both named and URL-only repos.
    const putRes = await hub.fetch(new Request("https://hub.test/v1/configs/environment", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        body: {
          machine: "cloud",
          repos: [
            { name: "infra", url: "https://github.com/ada/infra", branch: "main" },
            { url: "https://github.com/ada/bigrepo.git", branch: "main" },
          ],
        },
      }),
    }));
    expect(putRes.status).toBe(200);

    // Adopt a top-level agent and call spawn via admin /board/tool (same Board instance).
    const adopted = await (await hub.fetch(new Request("https://hub.test/sync/agent?machine=cloud", {
      method: "POST",
      body: JSON.stringify({ session_id: "S-TOP", cwd: "~/workspace", engine: "claude-code", model: "opus" }),
    }))).json() as { name: string };

    const agentsRes = await (await hub.fetch(new Request(`https://hub.test/api/agents/${adopted.name}/call`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool: "agents", args: {} }),
    }))).json() as { text: string; isError: boolean };
    expect(agentsRes.isError).toBe(false);
    expect(agentsRes.text).toContain("## Repos (repo)");
    expect(agentsRes.text).toContain("- infra");
    expect(agentsRes.text).toContain("- bigrepo");

    const spawnRes = await (await hub.fetch(new Request(`https://hub.test/api/agents/${adopted.name}/call`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        tool: "spawn",
        args: { id: "worker-1", name: "Worker 1", channel: "ch-1", brief_title: "Do", brief: "Work", repo: "bigrepo" },
      }),
    }))).json() as { text: string; isError: boolean };
    expect(spawnRes.isError).toBe(false);
    expect(spawnRes.text).toContain("cloud:~/worktrees/worker-1/bigrepo");
    expect(sent.some((m) => m.type === "send" && m.agent === "worker-1" && m.cwd === "~/worktrees/worker-1/bigrepo" && m.repo === "bigrepo")).toBe(true);
  });
});

describe("Hub offline mirror fallback and organize (app-bugs#304)", () => {
  async function seedMirrored(hub: Hub, machine: string, id: string, opts: { title?: string; unread?: boolean; worker?: boolean; archived?: boolean } = {}) {
    const res = await hub.fetch(new Request(`https://hub.test/sync/session?machine=${encodeURIComponent(machine)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        machine,
        id,
        summary: {
          id,
          title: opts.title ?? "Offline Chat",
          updated: 1000,
          sort_at: 1000,
          unread_at: opts.unread ? 1050 : 0,
          read_at: opts.unread ? 900 : 1000,
          pinned: false,
          pinned_at: 0,
          section: null,
        },
        detail: {
          id,
          title: opts.title ?? "Offline Chat",
          updated: 1000,
          sort_at: 1000,
          unread_at: opts.unread ? 1050 : 0,
          read_at: opts.unread ? 900 : 1000,
          pinned: false,
          pinned_at: 0,
          section: null,
        },
        archived: opts.archived ?? false,
        worker: opts.worker ?? false,
        stamp: "s1",
        first: true,
        items: [
          { id: "m1", ord: 1, kind: "user", text: "first" },
          { id: "m2", ord: 2, kind: "agent", text: "second" },
          { id: "m3", ord: 3, kind: "user", text: "third" },
          { id: "m4", ord: 4, kind: "agent", text: "fourth" },
        ],
      }),
    }));
    expect(res.status).toBe(200);
  }

  it("falls back to Mirror on GET /v1/sessions/<id> (and pagination/item) when another machine is online and returns 404", async () => {
    const { hub, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.path === "/v1/sessions") return { status: 200, body: { boot: "c1", seq: 1, sessions: [], archived: [] } };
      return { status: 404, body: { error: "not found" } };
    });
    await seedMirrored(hub, "work-mac", "S-OFFLINE", { title: "资源监控" });

    // Full / paginated GET falls back to Mirror instead of returning cloud's 404.
    const page1Res = await hub.fetch(new Request("https://hub.test/v1/sessions/S-OFFLINE?limit=2"));
    expect(page1Res.status).toBe(200);
    expect(page1Res.headers.get("X-Agentix-Machine")).toBeNull();
    const page1: any = await page1Res.json();
    expect(page1.has_older).toBe(true);
    expect(page1.oldest_id).toBe("m3");
    expect(page1.session).toMatchObject({ id: "S-OFFLINE", title: "资源监控", offline: true, can_send: false });
    expect(page1.session.items.map((i: any) => i.id)).toEqual(["m3", "m4"]);

    const page2Res = await hub.fetch(new Request("https://hub.test/v1/sessions/S-OFFLINE?limit=2&before=m3"));
    expect(page2Res.status).toBe(200);
    const page2: any = await page2Res.json();
    expect(page2.has_older).toBe(false);
    expect(page2.session.items.map((i: any) => i.id)).toEqual(["m1", "m2"]);

    // Item expansion falls back to Mirror too.
    const itemRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-OFFLINE/items/m2"));
    expect(itemRes.status).toBe(200);
    expect(await itemRes.json()).toEqual({ item: { id: "m2", ord: 2, kind: "agent", text: "second" } });

    // Unsupported mutation on an offline mirrored session returns 503 (machine offline), not 404.
    const sendRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-OFFLINE/messages", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "hello" }),
    }));
    expect(sendRes.status).toBe(503);

    // Truly nonexistent session still returns 404.
    const missingRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-UNKNOWN?limit=10"));
    expect(missingRes.status).toBe(404);
  });

  it("supports POST /v1/sessions/<id>/organize (pin/rename) and /read on offline Mirror sessions while another runner is online, emitting pins/list events", async () => {
    const { hub, connectRunner, sockets } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.path === "/v1/sessions" || req.path.startsWith("/v1/sessions?")) return { status: 200, body: { boot: "c1", seq: 1, sessions: [], archived: [] } };
      return { status: 404, body: { error: "not found" } };
    });
    await seedMirrored(hub, "codelab-neo", "S-PONG", { title: "Reply with just the word pong", unread: true });

    // Attach a fake app feed socket to verify sidebar refresh events.
    const feedEvents: any[] = [];
    sockets.push({
      ws: {
        readyState: 1,
        send(raw: string) { feedEvents.push(JSON.parse(raw)); },
        close() {},
      },
      tags: ["feed"],
    });

    // Pin + rename offline mirror session brings it into the pin sidebar and broadcasts pins/list.
    const renameRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-PONG/organize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: "Old Pong", pin: "toplevel" }),
    }));
    expect(renameRes.status).toBe(200);
    expect(await renameRes.json()).toEqual({ ok: true });
    expect(feedEvents.some((e) => typeof e.e === "string" && e.e.includes('"type":"pins"'))).toBe(true);

    let list: any = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    expect(list.sessions.map((s: any) => s.id)).toEqual(["S-PONG"]);
    expect(list.sessions[0]).toMatchObject({ id: "S-PONG", title: "Old Pong", pin: "toplevel", pin_order: 1000 });
    expect(list.sessions[0].unread_at).toBeGreaterThan(list.sessions[0].read_at);

    // Marking read clears unread dot and broadcasts list.
    feedEvents.length = 0;
    const readRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-PONG/read", { method: "POST" }));
    expect(readRes.status).toBe(200);
    expect(feedEvents.some((e) => typeof e.e === "string" && e.e.includes('"type":"list"'))).toBe(true);
    list = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    expect(list.sessions[0].read_at).toBeGreaterThanOrEqual(list.sessions[0].unread_at);

    // Unpin removes it from the sidebar.
    feedEvents.length = 0;
    const unpinRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-PONG/organize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: "none" }),
    }));
    expect(unpinRes.status).toBe(200);
    expect(await unpinRes.json()).toEqual({ ok: true });
    expect(feedEvents.some((e) => typeof e.e === "string" && e.e.includes('"type":"pins"'))).toBe(true);

    list = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    expect(list.sessions).toEqual([]);
  });

  it("every session row carries its machine (runner rows and mirrored rows), and /v1/machines lists mirrored machines offline", async () => {
    const { hub, connectRunner } = makeHub();
    connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.method === "POST" && req.path === "/v1/sessions") return { body: { session: { id: "S-LIVE", engine: "claude" } } };
      if (req.path === "/v1/sessions" || req.path.startsWith("/v1/sessions?")) {
        return { body: { boot: "c1", seq: 1, sessions: [{ id: "S-LIVE", title: "Live", updated: 2000 }], archived: [] } };
      }
      return { status: 404, body: { error: "not found" } };
    });
    await seedMirrored(hub, "work-mac", "S-OFF", { title: "Offline" });
    expect((await hub.fetch(new Request("https://hub.test/v1/sessions", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: "hi" }),
    }))).status).toBe(200);
    expect((await hub.fetch(new Request("https://hub.test/v1/sessions/S-OFF/organize", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pin: "toplevel" }),
    }))).status).toBe(200);

    const list: any = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    const byId = Object.fromEntries(list.sessions.map((r: any) => [r.id, r]));
    expect(byId["S-LIVE"]).toMatchObject({ title: "Live", machine: "cloud" });
    expect(byId["S-OFF"]).toMatchObject({ title: "Offline", machine: "work-mac" });

    const machines: any = await (await hub.fetch(new Request("https://hub.test/v1/machines"))).json();
    expect(machines.machines).toEqual([
      { name: "cloud", online: true, default: true, always_on: true, last: true },
      { name: "work-mac", online: false, default: false, always_on: false, last: false },
    ]);
  });

  it("excludes unpinned retired sessions from pin sidebar while still allowing direct Mirror reads", async () => {
    const { hub, connectRunner } = makeHub();
    const ws = connectRunner("cloud", { always_on: true, default: true }, (req) => {
      if (req.path === "/v1/sessions" || req.path.startsWith("/v1/sessions?")) return { status: 200, body: { boot: "c1", seq: 1, sessions: [{ id: "S-LEAD", title: "大项目", updated: 2000 }], archived: [] } };
      return { status: 404, body: { error: "not found" } };
    });
    hub.webSocketMessage(ws as any, JSON.stringify({
      type: "hello", home: "~", default: true,
      engines: { antigravity: { models: ["gemini-4-neon-high"], default: "gemini-4-neon-high" } },
      busy: [],
    }));

    const board = (hub as any).board;
    board.adopt("cloud", { session_id: "S-LEAD", cwd: "~/workspace", engine: "antigravity", model: "gemini-4-neon-high", pin: "toplevel" });
    const sql = (hub as any).ctx.storage.sql;
    sql.exec(
      "INSERT INTO retired (session, machine, at, agent) VALUES ('S-OLD-RW', 'work-mac', ?, 'resource-watch')",
      Date.now(),
    );
    await seedMirrored(hub, "work-mac", "S-OLD-RW", { title: "资源监控", worker: false, archived: false });

    // Pin sidebar only lists pinned sessions.
    const list: any = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    expect(list.sessions.map((s: any) => s.id)).toEqual(["S-LEAD"]);

    // Opening the retired session directly still serves Mirror instead of 404.
    const detailRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-OLD-RW?limit=10"));
    expect(detailRes.status).toBe(200);
    const detail: any = await detailRes.json();
    expect(detail.session).toMatchObject({ id: "S-OLD-RW", title: "资源监控", offline: true, can_send: false });
  });

  it("supports POST /v1/sessions/<id>/organize even when every runner is offline", async () => {
    const { hub } = makeHub();
    await seedMirrored(hub, "work-mac", "S-SOLO", { title: "Solo Offline" });

    const pinRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-SOLO/organize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: "toplevel" }),
    }));
    expect(pinRes.status).toBe(200);
    expect(await pinRes.json()).toEqual({ ok: true });

    let list: any = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    expect(list.sessions.map((s: any) => s.id)).toEqual(["S-SOLO"]);

    const unpinRes = await hub.fetch(new Request("https://hub.test/v1/sessions/S-SOLO/organize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: "none" }),
    }));
    expect(unpinRes.status).toBe(200);
    list = await (await hub.fetch(new Request("https://hub.test/v1/sessions?v=2"))).json();
    expect(list.sessions).toEqual([]);
  });

  it("never routes requests into a pre-hello runner socket and routes immediately once hello completes", async () => {
    const { hub, sockets } = makeHub();
    const savedPair = (globalThis as any).WebSocketPair;
    const savedResp = globalThis.Response;
    let serverWs: any = null;
    const sent: any[] = [];
    (globalThis as any).WebSocketPair = class {
      0: any;
      1: any;
      constructor() {
        let attachment: unknown = null;
        const pending = new Map<number, { path: string }>();
        this[0] = {};
        this[1] = {
          readyState: 1,
          serializeAttachment(v: unknown) { attachment = v; },
          deserializeAttachment() { return attachment; },
          send(raw: string) {
            const msg = JSON.parse(raw);
            sent.push(msg);
            if (msg.type === "http") {
              pending.set(msg.id, { path: msg.path });
              if (msg.path === "/v1/meta") {
                const wsSelf = this;
                queueMicrotask(() => {
                  hub.webSocketMessage(wsSelf as any, JSON.stringify({
                    type: "http_head", id: msg.id, status: 200, headers: { "Content-Type": "application/json" },
                  }));
                  hub.webSocketMessage(wsSelf as any, JSON.stringify({
                    type: "http_body", id: msg.id, data: Buffer.from(JSON.stringify({ models: ["m1"], folders: [] })).toString("base64"),
                  }));
                  hub.webSocketMessage(wsSelf as any, JSON.stringify({ type: "http_end", id: msg.id }));
                });
              }
            }
          },
          close() { this.readyState = 3; },
        };
        serverWs = this[1];
      }
    };
    (globalThis as any).Response = class extends savedResp {
      constructor(body: BodyInit | null, init?: ResponseInit & { webSocket?: unknown }) {
        super(body, init?.status === 101 ? { ...init, status: 200 } : init);
      }
    };
    try {
      const up = await hub.fetch(new Request("https://hub.test/exec/cloud", { headers: { Upgrade: "websocket" } }));
      expect(up.status).toBe(200);
      expect(sockets.length).toBe(1);
      expect(serverWs.deserializeAttachment()).toMatchObject({ ready: false });

      // Before `hello`, Hub must NOT tunnel /v1/meta into the half-open socket (no hang; returns 503 immediately).
      const beforeMeta = await hub.fetch(new Request("https://hub.test/v1/meta"));
      expect(beforeMeta.status).toBe(503);
      expect(sent.filter((m) => m.type === "http")).toEqual([]);

      // Once `hello` arrives, Hub calls `follow(ws)` and marks the socket ready for routing.
      hub.webSocketMessage(serverWs, JSON.stringify({
        type: "hello", home: "~", engines: {}, busy: [], own: [], always_on: true, default: true,
      }));
      expect(serverWs.deserializeAttachment()).toMatchObject({ ready: true });
      expect(sent.some((m) => m.type === "http" && String(m.path).startsWith("/v1/events"))).toBe(true);

      const afterMeta = await hub.fetch(new Request("https://hub.test/v1/meta"));
      expect(afterMeta.status).toBe(200);
      expect(await afterMeta.json()).toMatchObject({ models: ["m1"] });
    } finally {
      (globalThis as any).WebSocketPair = savedPair;
      (globalThis as any).Response = savedResp;
    }
  });
});

describe("the person the board works for", () => {
  it("comes from PERSON, and the channels page shows their posts with ?person=1 or ?<id>=1", async () => {
    try {
      const { hub } = makeHub({ PERSON: "grace/Grace/he" });
      expect(person).toMatchObject({ id: "grace", name: "Grace", him: "him", his: "his" });
      const shown: boolean[] = [];
      (hub as any).board.channels = (_hours: number, withPerson: boolean) => (shown.push(withPerson), {});
      for (const query of ["", "?person=1", "?grace=1", "?ada=1"]) await hub.fetch(new Request(`https://hub.test/api/channels${query}`));
      expect(shown).toEqual([false, true, true, false]);
    } finally {
      setPerson("ada", "Ada", "she", "zh");
    }
  });
});

describe("runner health heartbeat", () => {
  it("expires a silent connection without an app request and preserves earlier alarms", async () => {
    const {hub, connectRunner, sockets} = makeHub();
    const ws = connectRunner("box", {always_on:true}, () => ({body:{}}));
    const ctx = (hub as any).ctx;
    await ctx.storage.setAlarm(Date.now() + 1_000);
    const due = await ctx.storage.getAlarm();
    await hub.alarm();
    expect(sockets.length).toBe(1);
    expect(await ctx.storage.getAlarm()).toBe(due);
    ctx.getWebSocketAutoResponseTimestamp = () => new Date(Date.now() - 75_000);
    await hub.alarm();
    expect(ws.readyState).toBe(3);
    expect(sockets.length).toBe(0);
  });
});

describe("idle handoff protocol", () => {
  it("negotiates app support, checks ownership, follows a single swap and rejects a stale send", async () => {
    const {hub, connectRunner, requests} = makeHub();
    const board = (hub as any).board;
    connectRunner("mac", {always_on:true, default:true}, () => ({status:202, body:{ok:true}}));
    const agent = board.adopt("mac", {session_id:"OLD",engine:"codex",model:"test"}).name;
    board.step(agent,"user",null,"original",null);
    (hub as any).ctx.storage.sql.exec("UPDATE steps SET ts = ? WHERE agent = ?", Date.now()-3700000, agent);
    const post = (path:string, body:object) => hub.fetch(new Request("https://hub.test"+path, {
      method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),
    }));
    const path = "/v1/sessions/OLD/messages";
    await post(path,{text:"old client",idle_hint:{agent:"forged"}});
    expect(JSON.parse(requests.at(-1)!.body).idle_hint).toBeUndefined();
    await post(path,{text:"continue",idle_recycle:true});
    const hint = JSON.parse(requests.at(-1)!.body).idle_hint;
    expect(hint).toMatchObject({agent,board:false});
    const claim = {...hint,from:"OLD",to:"NEW"};
    const swap = () => post("/sync/recycle?machine=mac",claim);
    expect(await (await post("/sync/recycle?machine=elsewhere",claim)).json()).toMatchObject({ok:false});
    expect(await (await swap()).json()).toMatchObject({ok:true,state:{agent}});
    expect(await (await swap()).json()).toMatchObject({ok:true});
    expect((await post(path,{text:"stale"})).status).toEqual(409);
    expect(board.bySession("NEW").name).toBe(agent);
    expect(requests.filter(m=>m.path===path)).toHaveLength(2);
  });

  it("executes armed manual recycle immediately on the next app message and auto-reopens archived agents on direct message", async () => {
    const { hub, connectRunner, requests } = makeHub();
    const board = (hub as any).board;
    connectRunner("mac", { always_on: true, default: true }, () => ({ status: 202, body: { ok: true } }));
    const lead = board.adopt("mac", { session_id: "S-LEAD", engine: "codex", model: "test" }).name;
    const agent = board.adopt("mac", { session_id: "OLD-M", engine: "codex", model: "test" }).name;
    board.step(agent, "user", null, "recent prompt", null);
    // 0ms idle -> update(recycle=true) arms force hint immediately on next App message
    expect(board.call(board.agent(lead)!, "update", { agent, recycle: true }).isError).toBe(false);
    const post = (path: string, body: object) => hub.fetch(new Request("https://hub.test" + path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }));
    await post("/v1/sessions/OLD-M/messages", { text: "start clean", idle_recycle: true });
    const hint = JSON.parse(requests.at(-1)!.body).idle_hint;
    expect(hint).toMatchObject({ agent, board: false, force: true });
    const swap = await (await post("/sync/recycle?machine=mac", { ...hint, from: "OLD-M", to: "NEW-M" })).json();
    expect(swap).toMatchObject({ ok: true, state: { agent, manual: true } });
    expect(board.bySession("NEW-M").name).toBe(agent);
    expect((await post("/v1/sessions/OLD-M/messages", { text: "stale" })).status).toBe(409);

    // Archiving then sending a direct App message reopens automatically without attaching idle_hint
    expect(board.call(board.agent(lead)!, "update", { agent, archived: true }).isError).toBe(false);
    expect(Number(board.agent(agent).archived_at)).toBeGreaterThan(0);
    await post("/v1/sessions/NEW-M/messages", { text: "hello again", idle_recycle: true });
    expect(JSON.parse(requests.at(-1)!.body).idle_hint).toBeUndefined();
    expect(Number(board.agent(agent).archived_at)).toBe(0);
  });

  it("blocks forced recycle when Stop arrives before claim and keeps archive intact on failed POST /messages or concurrent re-archive", async () => {
    const { hub, connectRunner, requests } = makeHub();
    const board = (hub as any).board;
    let runnerMode: "ok" | "bad" | "rearchive" = "ok";
    const lead = board.adopt("mac", { session_id: "S-LEAD", engine: "codex", model: "test" }).name;
    const agent = board.adopt("mac", { session_id: "OLD-STOP", engine: "codex", model: "test" }).name;
    board.step(agent, "user", null, "prompt", null);
    connectRunner("mac", { always_on: true, default: true }, () => {
      if (runnerMode === "bad") return { status: 400, body: { error: "text is empty" } };
      if (runnerMode === "rearchive") {
        // Simulate a newer archive landing while POST /messages is in flight
        board.call(board.agent(lead)!, "update", { agent, archived: true });
      }
      return { status: 202, body: { ok: true } };
    });
    const post = (path: string, body: object) => hub.fetch(new Request("https://hub.test" + path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }));

    // 1. Stop arriving between POST /messages (with force hint) and /sync/recycle rejects the swap
    expect(board.call(board.agent(lead)!, "update", { agent, recycle: true }).isError).toBe(false);
    await post("/v1/sessions/OLD-STOP/messages", { text: "run fresh", idle_recycle: true });
    const hint = JSON.parse(requests.at(-1)!.body).idle_hint;
    expect(hint).toMatchObject({ agent, force: true });
    await post("/v1/sessions/OLD-STOP/cancel", {});
    const swap = await (await post("/sync/recycle?machine=mac", { ...hint, from: "OLD-STOP", to: "NEW-STOP" })).json();
    expect(swap).toMatchObject({ ok: false });
    expect(board.bySession("OLD-STOP")?.name).toBe(agent);

    // 2. Empty/rejected POST /messages (HTTP 400) does NOT clear archived_at or stopped_at
    expect(board.call(board.agent(lead)!, "update", { agent, archived: true }).isError).toBe(false);
    const archivedBefore = Number(board.agent(agent).archived_at);
    expect(archivedBefore).toBeGreaterThan(0);
    runnerMode = "bad";
    const badRes = await post("/v1/sessions/OLD-STOP/messages", { text: "   " });
    expect(badRes.status).toBe(400);
    expect(Number(board.agent(agent).archived_at)).toBe(archivedBefore);
    expect(Number(board.agent(agent).stopped_at)).toBeGreaterThan(0);

    // 3. A newer archive landing while an active POST /messages is in flight is NOT overwritten on 202 return
    expect(board.call(board.agent(lead)!, "update", { agent, archived: false }).isError).toBe(false);
    runnerMode = "rearchive";
    const okRes = await post("/v1/sessions/OLD-STOP/messages", { text: "hi" });
    expect(okRes.status).toBe(202);
    expect(Number(board.agent(agent).archived_at)).toBeGreaterThan(0);

    // 4. App POST /messages returns 409 while an active turn is still finishing a Stop or archive cancel
    expect(board.call(board.agent(lead)!, "update", { agent, archived: false }).isError).toBe(false);
    runnerMode = "ok";
    board.say(agent, "board turn");
    expect(board.agent(agent).working).toBe(1);
    await post("/v1/sessions/OLD-STOP/cancel", {});
    const reqsBefore409 = requests.length;
    const conflictRes = await post("/v1/sessions/OLD-STOP/messages", { text: "too early" });
    expect(conflictRes.status).toBe(409);
    expect(requests.length).toBe(reqsBefore409); // never forwarded to runner while stop is settling
    board.receive("mac", { type: "turn_end", agent, turn: board.agent(agent).turn, stop: "error", error: "refused 503", undelivered: true });
    expect(board.agent(agent).working).toBe(0);
    const afterSettle = await post("/v1/sessions/OLD-STOP/messages", { text: "now ok" });
    expect(afterSettle.status).toBe(202);
  });
});
