// @ts-ignore: node:sqlite has no types here; the test only needs a real SQLite.
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { Hub } from "../src/hub";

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

function makeHub() {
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

  const hub = new Hub(ctx as any, {});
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
  it("POST /v1/sessions always routes to the default cloud runner with cwd ~ (including legacy app cwd values)", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, () => ({ body: { session: { id: "mac-s" } } }));
    connectRunner("cloud", { always_on: true, default: true }, (req) => ({ body: { session: { id: "cloud-s" }, seen: JSON.parse(req.body || "{}") } }));

    for (const payload of [
      { text: "hello" },
      { text: "empty cwd", cwd: "" },
      { text: "tilde cwd", cwd: "~" },
      { text: "legacy mac folder", cwd: "mac:~/Projects/infra" },
      { text: "legacy abs path", cwd: "/Users/alice/Projects/infra" },
    ]) {
      const res = await hub.fetch(new Request("https://agentix.example.com/v1/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }));
      expect(res.status).toBe(200);
      const data: any = await res.json();
      expect(data.session.id).toBe("cloud-s");
      expect(data.seen).toMatchObject({ text: payload.text, cwd: "~/workspace" });
    }
    expect(requests.filter((r) => r.path === "/v1/sessions").every((r) => r.machine === "cloud")).toBe(true);
  });

  it("POST /v1/sessions still targets the default machine during on_demand fallback", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, () => ({ body: { session: { id: "mac-s" } } }));
    connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { session: { id: "cloud-1" } } }));
    // Cloud reconnects as on_demand fallback (default: false, on_demand: true).
    connectRunner("cloud", { always_on: true, default: false, on_demand: true }, () => ({ body: { session: { id: "cloud-od" } } }));

    const res = await hub.fetch(new Request("https://agentix.example.com/v1/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: "fallback chat", cwd: "mac:~/Projects/infra" }),
    }));
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ session: { id: "cloud-od" } });
    const sessionReqs = requests.filter((r) => r.path === "/v1/sessions");
    expect(sessionReqs).toHaveLength(1);
    expect(sessionReqs[0].machine).toBe("cloud");
    expect(JSON.parse(sessionReqs[0].body)).toEqual({ text: "fallback chat", cwd: "~/workspace" });
  });

  it("GET /v1/meta queries only the default cloud machine and returns empty folders", async () => {
    const { hub, requests, connectRunner } = makeHub();
    connectRunner("mac", { always_on: false, default: false }, () => ({
      body: { models: ["mac-m"], folders: [{ path: "~/Projects/infra", name: "infra", mtime: 1 }] },
    }));
    connectRunner("cloud", { always_on: true, default: true }, () => ({
      body: { models: ["cloud-m"], folders: [{ path: "~/Projects/infra", name: "infra", mtime: 2 }] },
    }));

    const res = await hub.fetch(new Request("https://agentix.example.com/v1/meta"));
    expect(res.status).toBe(200);
    const meta: any = await res.json();
    expect(meta).toEqual({ models: ["cloud-m"], machine: "cloud", folders: [] });
    const metaReqs = requests.filter((r) => r.path === "/v1/meta");
    expect(metaReqs).toHaveLength(1);
    expect(metaReqs[0].machine).toBe("cloud");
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
          { name: "Claude 1", plan: null, limits: [], note: "a@example.com", error: "Claude usage answered 429" },
          { name: "Antigravity", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: 0.45, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));
    connectRunner("mac", { always_on: false, default: false }, () => ({
      body: {
        groups: [{ name: "Gemini Models", models: "Gemini 4 Neon", buckets: [{ id: "gemini-weekly", window: "weekly", remaining: 0.53, reset: 100 }] }],
        note: "quota note",
        accounts: [
          { name: "Claude 1", plan: "Max 5x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.75, reset: 200, key: true }], note: "a@example.com", updated: 1000 },
          { name: "Claude 2", plan: "Max 20x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, reset: 200, key: true }], note: "b@example.com", updated: 1000 },
          { name: "Antigravity", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: 0.53, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));
    connectRunner("codelab", { always_on: true, default: false }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude", plan: null, limits: [], note: "", error: "Claude Code is not signed in" },
          { name: "Antigravity", plan: null, limits: [], note: "", error: "Antigravity quota unavailable: agy is not running" },
        ],
      },
    }));

    const res1 = await hub.fetch(new Request("https://agentix.example.com/v1/usage"));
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
    const res2 = await hub.fetch(new Request("https://agentix.example.com/v1/usage"));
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
          { name: "Claude 1", plan: null, limits: [], note: "a@example.com", error: "Claude usage answered 429" },
          { name: "Antigravity", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: cloudAg, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));
    const macWs = connectRunner("mac", { always_on: false, default: false }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude 1", plan: "Max 5x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.75, reset: 200, key: true }], note: "a@example.com", updated: 1000 },
          { name: "Claude 2", plan: "Max 20x", limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, reset: 200, key: true }], note: "b@example.com", updated: 1000 },
        ],
      },
    }));

    const first = await hub.fetch(new Request("https://agentix.example.com/v1/usage"));
    expect(first.status).toBe(200);

    // Mac disconnects, cloud reconnects (clearing short-term memory cache) and still returns 429 for Claude 1.
    macWs.close();
    cloudAg = 0.44;
    connectRunner("cloud", { always_on: true, default: true }, () => ({
      body: {
        groups: [],
        note: "",
        accounts: [
          { name: "Claude 1", plan: null, limits: [], note: "a@example.com", error: "Claude usage answered 429" },
          { name: "Antigravity", plan: "Google AI Ultra", limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: cloudAg, reset: 100, key: true }], note: "Gemini 4 Neon" },
        ],
      },
    }));

    const second = await hub.fetch(new Request("https://agentix.example.com/v1/usage"));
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
    await hub.fetch(new Request("https://agentix.example.com/sync/agent", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Agentix-Machine": "cloud" },
      body: JSON.stringify({ session_id: "S-TOP", cwd: "~", engine: "antigravity", model: "gemini-4-neon-high" }),
    }));
    hub.webSocketMessage(ws as any, JSON.stringify({ type: "own_turn", session_id: "S-TOP" }));

    // the user clicks Stop in the app
    const res = await hub.fetch(new Request("https://agentix.example.com/v1/sessions/S-TOP/cancel", { method: "POST" }));
    expect(res.status).toBe(200);

    // Runner immediately reconnects with empty busy/own
    const before = received.length;
    hub.webSocketMessage(ws as any, JSON.stringify({ type: "hello", home: "~", engines: {}, busy: [], own: [], always_on: true, default: true }));
    const sends = received.slice(before).filter((m) => m.type === "send");
    expect(sends).toEqual([]);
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

    const getRes = await hub.fetch(new Request("https://agentix.example.com/v1/instructions?target=agentix"));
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
    const res = await hub.fetch(new Request("https://agentix.example.com/mcp", {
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

    const okRes = await hub.fetch(new Request("https://agentix.example.com/v1/meta"));
    expect(okRes.status).toBe(200);
    expect(staleSent).toBe(0);

    // When the only socket is CLOSED, /v1/meta returns 503 offline instead of 500.
    sockets.splice(0, 1);
    sockets[0].ws.readyState = 3;
    const offlineRes = await hub.fetch(new Request("https://agentix.example.com/v1/meta"));
    expect(offlineRes.status).toBe(503);
    expect(staleSent).toBe(0);
  });

  it("Hub.carry() catches send() after close and falls back to copied() instead of throwing 500", async () => {
    const { hub, connectRunner } = makeHub();
    const ws = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: { sessions: [], archived: [] } }));
    // Simulate a socket whose readyState still looks OPEN at selection time, then throws on send().
    ws.send = () => { throw new TypeError("Can't call WebSocket send() after close()."); };

    const listRes = await hub.fetch(new Request("https://agentix.example.com/v1/sessions"));
    expect(listRes.status).toBe(200);
    const listBody: any = await listRes.json();
    expect(Array.isArray(listBody.sessions)).toBe(true);

    // Re-attach a socket that throws on send() for an unmirrored POST endpoint: must fall back to 503, not 500.
    const ws2 = connectRunner("cloud", { always_on: true, default: true }, () => ({ body: {} }));
    ws2.send = () => { throw new TypeError("Can't call WebSocket send() after close()."); };
    const presRes = await hub.fetch(new Request("https://agentix.example.com/v1/presence", {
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

    const res = await hub.fetch(new Request("https://agentix.example.com/sync/shared?machine=cloud", {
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
    const badRes = await hub.fetch(new Request("https://agentix.example.com/exec/cloud"));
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
      const res = await hub.fetch(new Request("https://agentix.example.com/exec/cloud", {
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
    const putRes = await hub.fetch(new Request("https://agentix.example.com/v1/configs/environment", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        body: {
          machine: "cloud",
          repos: [
            { name: "infra", url: "https://github.com/example/infra", branch: "main" },
            { url: "https://github.com/example/app-repo.git", branch: "main" },
          ],
        },
      }),
    }));
    expect(putRes.status).toBe(200);

    // Adopt a top-level agent and call spawn via admin /board/tool (same Board instance).
    const adopted = await (await hub.fetch(new Request("https://agentix.example.com/sync/agent?machine=cloud", {
      method: "POST",
      body: JSON.stringify({ session_id: "S-TOP", cwd: "~/workspace", engine: "claude-code", model: "opus" }),
    }))).json() as { name: string };

    const agentsRes = await (await hub.fetch(new Request(`https://agentix.example.com/api/agents/${adopted.name}/call`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool: "agents", args: {} }),
    }))).json() as { text: string; isError: boolean };
    expect(agentsRes.isError).toBe(false);
    expect(agentsRes.text).toContain("## Repos (repo)");
    expect(agentsRes.text).toContain("- infra");
    expect(agentsRes.text).toContain("- app-repo");

    const spawnRes = await (await hub.fetch(new Request(`https://agentix.example.com/api/agents/${adopted.name}/call`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        tool: "spawn",
        args: { id: "worker-1", name: "Worker 1", channel: "ch-1", brief_title: "Do", brief: "Work", repo: "app-repo" },
      }),
    }))).json() as { text: string; isError: boolean };
    expect(spawnRes.isError).toBe(false);
    expect(spawnRes.text).toContain("cloud:~/worktrees/worker-1/app-repo");
    expect(sent.some((m) => m.type === "send" && m.agent === "worker-1" && m.cwd === "~/worktrees/worker-1/app-repo" && m.repo === "app-repo")).toBe(true);
  });
});
