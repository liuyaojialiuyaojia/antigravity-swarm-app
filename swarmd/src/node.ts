// swarmd on Node: the same Hub object that runs as a Cloudflare Durable Object, hosted by one Node process.
//
// The Hub only uses a small part of the Durable Object runtime: SQLite (`ctx.storage.sql`), one alarm, WebSockets it
// accepts with tags (dispatched back to `webSocketMessage`/`webSocketClose`), a ping/pong auto-response and
// `WebSocketPair` with 101 responses. This file supplies exactly that, so `hub.ts` and `board.ts` run unchanged:
// one process, one SQLite file, no Cloudflare account. R2 (conversation copies, artifacts), APNs push and the Cloud
// Container fallback are Workers-only extras and stay off here; the Hub already treats them as optional.
//
//   node dist/hub-node.cjs [--port 41100] [--host 127.0.0.1] [--data ~/.agentix/hub] [--user id --name Name --pronoun they]
//
// One token (AGENTIX_TOKEN, or `<data>/token`, created on first start) stands in for the Worker's keys: runners,
// the app and the MCP address (/mcp/<token>) all use it.

import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import crypto from "node:crypto";
import { Readable } from "node:stream";
// @ts-ignore: node:sqlite has no types in this project.
import { DatabaseSync } from "node:sqlite";
import { WebSocketServer, type WebSocket as NodeSocket } from "ws";
import { Hub } from "./hub";
import { fsPage } from "./fspage";
import { feedResponse } from "./feed";
import { setPerson } from "./text";
import { setAblation } from "./ablation";

type Listener = (event: any) => void;
const OPEN = 1;
const CLOSED = 3;

/** One end of an in-process `WebSocketPair`. What one end sends, the other end receives. */
class PairEnd {
  peer!: PairEnd;
  readyState = OPEN;
  private attachment: unknown = null;
  private listeners = new Map<string, Listener[]>();
  /** Set by `acceptWebSocket` on the end the Hub keeps: where its incoming messages and remote close go. */
  onMessage?: (data: string | ArrayBuffer) => void;
  onRemoteClose?: (code: number, reason: string) => void;

  private accepted = false;
  private early: (string | ArrayBuffer)[] = [];

  /** As in Workers, what arrives before `accept()` waits, and is handed over once listeners can be attached. */
  accept(): void {
    if (this.accepted) return;
    this.accepted = true;
    queueMicrotask(() => {
      for (const data of this.early.splice(0)) this.emit("message", { data });
    });
  }
  addEventListener(type: string, listener: Listener): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }
  private emit(type: string, event: unknown): void {
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }
  send(data: string | ArrayBuffer): void {
    if (this.readyState !== OPEN) throw new Error("WebSocket is closed");
    this.peer.receive(data);
  }
  private receive(data: string | ArrayBuffer): void {
    if (this.readyState !== OPEN) return;
    if (this.onMessage) this.onMessage(data);
    else if (this.accepted) this.emit("message", { data });
    else this.early.push(data);
  }
  close(code = 1000, reason = ""): void {
    if (this.readyState === CLOSED) return;
    this.readyState = CLOSED;
    this.emit("close", { code, reason });
    this.peer.closedByPeer(code, reason);
  }
  private closedByPeer(code: number, reason: string): void {
    if (this.readyState === CLOSED) return;
    this.readyState = CLOSED;
    this.emit("close", { code, reason });
    this.onRemoteClose?.(code, reason);
  }
  serializeAttachment(value: unknown): void {
    this.attachment = value === undefined ? undefined : structuredClone(value);
  }
  deserializeAttachment(): unknown {
    return this.attachment;
  }
}

function installRuntime(): void {
  const g = globalThis as any;
  g.WebSocketPair ??= function WebSocketPair() {
    const a = new PairEnd();
    const b = new PairEnd();
    a.peer = b;
    b.peer = a;
    return { 0: a, 1: b };
  };
  g.WebSocketRequestResponsePair ??= class {
    constructor(public request: string, public response: string) {}
  };
  // Node's Response refuses status 101. A 101 here only carries the client end of a pair back to this host.
  const Base: typeof Response = g.Response;
  if (!(Base as any).agentix) {
    class HostResponse extends Base {
      static agentix = true;
      private upgraded?: { webSocket: PairEnd };
      constructor(body?: BodyInit | null, init?: ResponseInit & { webSocket?: PairEnd }) {
        const upgrade = init?.status === 101;
        super(body, upgrade ? { ...init, status: 200 } : init);
        if (upgrade) this.upgraded = { webSocket: init!.webSocket! };
      }
      get status(): number {
        return this.upgraded ? 101 : super.status;
      }
      get webSocket(): any {
        return this.upgraded?.webSocket ?? null;
      }
    }
    g.Response = HostResponse;
  }
}

/** `ctx.storage.sql` over node:sqlite, with the Durable Object's `exec(...).toArray()` shape. */
function sqlOver(db: any) {
  return {
    exec(query: string, ...bindings: any[]) {
      if (!bindings.length && query.trim().replace(/;\s*$/, "").includes(";")) {
        db.exec(query);
        return { toArray: () => [] };
      }
      const statement = db.prepare(query);
      const rows = statement.columns().length ? statement.all(...bindings) : (statement.run(...bindings), []);
      return { toArray: () => rows };
    },
  };
}

/** The Durable Object state the Hub sees: storage, tagged WebSockets, auto-response, waitUntil. */
export function hostState(db: any, getHub: () => Pick<Hub, "alarm" | "webSocketMessage" | "webSocketClose">) {
  const sql = sqlOver(db);
  db.exec("CREATE TABLE IF NOT EXISTS host_alarm (id INTEGER PRIMARY KEY CHECK (id = 1), at INTEGER NOT NULL)");
  // A remote close drops the live entry before Hub handles the event.
  const socketTags = new WeakMap<PairEnd, string[]>();
  const sockets: { ws: PairEnd; tags: string[]; pong: Date | null }[] = [];
  let auto: { request: string; response: string } | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const alarmAt = (): number | null => (db.prepare("SELECT at FROM host_alarm WHERE id = 1").get() as any)?.at ?? null;
  const arm = (): void => {
    clearTimeout(timer);
    const at = alarmAt();
    if (at === null) return;
    // setTimeout tops out near 24.8 days; a later alarm re-arms when this one wakes.
    timer = setTimeout(fire, Math.min(Math.max(0, at - Date.now()), 2 ** 31 - 1));
  };
  const fire = async (): Promise<void> => {
    const at = alarmAt();
    if (at === null) return;
    if (at > Date.now()) return arm();
    db.prepare("DELETE FROM host_alarm WHERE id = 1").run();
    try {
      await getHub().alarm();
    } catch (e) {
      console.error("alarm failed", e);
    }
    arm();
  };

  const drop = (ws: PairEnd): void => {
    const i = sockets.findIndex((s) => s.ws === ws);
    if (i >= 0) sockets.splice(i, 1);
  };

  const state = {
    storage: {
      sql,
      transactionSync<T>(fn: () => T): T {
        db.exec("BEGIN IMMEDIATE");
        try {
          const value = fn();
          db.exec("COMMIT");
          return value;
        } catch (error) {
          db.exec("ROLLBACK");
          throw error;
        }
      },
      async getAlarm() { return alarmAt(); },
      async setAlarm(at: number | Date) {
        db.prepare("INSERT INTO host_alarm (id, at) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET at = excluded.at").run(Number(at));
        arm();
      },
      async deleteAlarm() {
        db.prepare("DELETE FROM host_alarm WHERE id = 1").run();
        arm();
      },
    },
    setWebSocketAutoResponse(pair: { request: string; response: string }) { auto = pair; },
    acceptWebSocket(ws: PairEnd, tags: string[] = []) {
      const entry = { ws, tags, pong: null as Date | null };
      sockets.push(entry);
      socketTags.set(ws, tags);
      ws.onMessage = (data) => {
        if (auto && data === auto.request) {
          entry.pong = new Date();
          try { ws.send(auto.response); } catch { /* closed */ }
          return;
        }
        try {
          getHub().webSocketMessage(ws as any, data);
        } catch (e) {
          console.error("webSocketMessage failed", e);
        }
      };
      ws.onRemoteClose = () => {
        drop(ws);
        try { getHub().webSocketClose(ws as any); } catch (e) { console.error("webSocketClose failed", e); }
      };
      // The Hub closing its own end: forget it without telling the Hub, as the Workers runtime does.
      const close = ws.close.bind(ws);
      ws.close = (code?: number, reason?: string) => { drop(ws); close(code, reason); };
    },
    getWebSockets(tag?: string) {
      return sockets.filter((s) => s.ws.readyState === OPEN && (!tag || s.tags.includes(tag))).map((s) => s.ws);
    },
    getTags(ws: PairEnd) { return socketTags.get(ws) ?? []; },
    getWebSocketAutoResponseTimestamp(ws: PairEnd) { return sockets.find((s) => s.ws === ws)?.pong ?? null; },
    waitUntil(promise: Promise<unknown>) { promise.catch((e) => console.error("waitUntil failed", e)); },
    /** Host only: stop the alarm timer before the database closes. */
    stop() { clearTimeout(timer); },
  };
  arm();
  return state;
}

/** Joins a real WebSocket from the network to the client end the Hub handed back. */
function bridge(real: NodeSocket, end: PairEnd): void {
  end.addEventListener("message", (event) => {
    if (real.readyState === real.OPEN) real.send(event.data);
  });
  end.addEventListener("close", (event) => {
    if (real.readyState === real.OPEN || real.readyState === real.CONNECTING) real.close(event.code ?? 1000, event.reason ?? "");
  });
  real.on("message", (data, isBinary) => {
    if (end.readyState !== OPEN) return;
    const payload = isBinary ? new Uint8Array(data as Buffer).buffer : data.toString();
    try { end.send(payload as any); } catch { /* closed */ }
  });
  real.on("close", (code, reason) => end.close(code || 1000, reason.toString()));
  real.on("error", () => end.close(1011, "error"));
  end.accept();
}

function toRequest(req: http.IncomingMessage, base: string): Request {
  const headers = new Headers();
  for (const [key, value] of Object.entries(req.headers)) {
    if (value === undefined) continue;
    for (const v of Array.isArray(value) ? value : [value]) headers.append(key, v);
  }
  const method = req.method ?? "GET";
  const body = method === "GET" || method === "HEAD" ? undefined : (Readable.toWeb(req) as any);
  return new Request(new URL(req.url ?? "/", base), { method, headers, body, duplex: "half" } as any);
}

async function reply(res: http.ServerResponse, answer: Response): Promise<void> {
  const headers: Record<string, string> = {};
  answer.headers.forEach((value, key) => { headers[key] = value; });
  res.writeHead(answer.status, headers);
  if (!answer.body) return void res.end();
  const stream = Readable.fromWeb(answer.body as any);
  res.on("close", () => stream.destroy());
  stream.on("error", () => res.end());
  stream.pipe(res);
}

export interface HostOptions {
  port: number;
  host: string;
  data: string;
  token?: string;
  /** The person the board works for: id (what agents write in `from=`), name, pronoun (he, she, they). */
  person?: { id: string; name: string; pronoun?: string; lang?: string };
  /** The paper's ablation switches, comma-separated (src/ablation.ts). */
  ablate?: string;
}

/** Starts swarmd on Node. Returns the server and the token clients must present. */
export function start(options: HostOptions): { server: http.Server; token: string; hub: Hub; close(): Promise<void> } {
  installRuntime();
  const who = options.person ?? { id: "user", name: "the user", pronoun: "they" };
  setPerson(who.id, who.name, who.pronoun, who.lang);
  setAblation(options.ablate);
  fs.mkdirSync(options.data, { recursive: true });
  const tokenFile = path.join(options.data, "token");
  let token = options.token ?? process.env.AGENTIX_TOKEN ?? (fs.existsSync(tokenFile) ? fs.readFileSync(tokenFile, "utf8").trim() : "");
  if (!token) {
    token = crypto.randomBytes(24).toString("base64url");
    fs.writeFileSync(tokenFile, token + "\n", { mode: 0o600 });
  }
  const db = new DatabaseSync(path.join(options.data, "hub.db"));
  db.exec("PRAGMA journal_mode = WAL");
  let hub!: Hub;
  const ctx = hostState(db, () => hub);
  hub = new Hub(ctx as any, {});
  const base = `http://${options.host}:${options.port}`;
  const sockets = new WebSocketServer({ noServer: true });

  const authorized = (request: Request, url: URL): boolean => {
    const bearer = request.headers.get("Authorization")?.replace(/^Bearer /, "") ?? url.searchParams.get("token");
    return bearer === token;
  };

  const handle = async (request: Request): Promise<Response> => {
    const url = new URL(request.url);
    const p = url.pathname;
    const plugin = /^\/mcp\/([^/]+)$/.exec(p);
    if (plugin) {
      if (plugin[1] !== token) return new Response("unauthorized\n", { status: 401 });
      url.pathname = "/mcp";
      return hub.fetch(new Request(url, request) as any);
    }
    // The `file://` pages an agent links (HTML, PDF, SVG), signed in by their own cookie (src/fspage.ts); no R2 here.
    if (p.startsWith("/__fs/")) return fsPage(request, { APP_KEY: token, HUB_KEY: token }, url, (inner) => hub.fetch(inner as any) as any);
    const known = ["/exec/", "/sync/", "/api/", "/v1/"].some((prefix) => p.startsWith(prefix));
    if (!known) return new Response(p.startsWith("/state/") ? "not available on this host\n" : "agentix\n", { status: p === "/" ? 200 : 404 });
    if (!authorized(request, url)) return new Response("unauthorized\n", { status: 401 });
    if (request.method === "GET" && p === "/v1/events") {
      const headers = new Headers(request.headers);
      headers.set("Upgrade", "websocket");
      const answer = await hub.fetch(new Request(url, { headers }) as any);
      const end = (answer as any).webSocket as PairEnd | null;
      return end ? feedResponse(end) : answer;
    }
    return hub.fetch(request as any);
  };

  const server = http.createServer((req, res) => {
    handle(toRequest(req, base))
      .then((answer) => reply(res, answer))
      .catch((e) => {
        console.error("request failed", req.method, req.url, e);
        if (!res.headersSent) res.writeHead(500, { "Content-Type": "text/plain" });
        res.end("internal error\n");
      });
  });

  // Runners dial /exec/<machine>: the Hub accepts its end of a pair, this side joins the other end to the network.
  server.on("upgrade", (req, socket, head) => {
    const request = toRequest(req, base);
    handle(request)
      .then((answer) => {
        const end = (answer as any).webSocket as PairEnd | null;
        if (answer.status !== 101 || !end) {
          socket.end(`HTTP/1.1 ${answer.status} ${http.STATUS_CODES[answer.status] ?? ""}\r\nConnection: close\r\n\r\n`);
          return;
        }
        sockets.handleUpgrade(req, socket, head, (real) => bridge(real, end));
      })
      .catch((e) => {
        console.error("upgrade failed", req.url, e);
        socket.destroy();
      });
  });

  server.listen(options.port, options.host);
  return {
    server,
    token,
    hub,
    close: () => new Promise<void>((resolve) => {
      for (const client of sockets.clients) client.terminate();
      server.close(() => {
        ctx.stop();
        db.close();
        resolve();
      });
      server.closeAllConnections?.();
    }),
  };
}

function arg(name: string, fallback: string): string {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

if (typeof require !== "undefined" && require.main === module) {
  if (process.argv.includes("--help") || process.argv.includes("-h")) {
    console.log("usage: hub-node.cjs [--port 41100] [--host 127.0.0.1] [--data ~/.agentix/hub] [--user id] [--name name] [--pronoun he|she|they] [--lang en|zh] [--ablate broadcast,fresh]");
    process.exit(0);
  }
  const data = arg("data", path.join(os.homedir(), ".agentix", "hub"));
  const options = {
    port: Number(arg("port", "41100")), host: arg("host", "127.0.0.1"), data,
    person: { id: arg("user", "user"), name: arg("name", "the user"), pronoun: arg("pronoun", "they"), lang: arg("lang", "en") },
    ablate: arg("ablate", ""),
  };
  const { token } = start(options);
  console.log(`swarmd listening on http://${options.host}:${options.port} (data ${data})`);
  console.log(`token in ${path.join(data, "token")}${process.env.AGENTIX_TOKEN ? " (from AGENTIX_TOKEN)" : ""}, MCP at /mcp/${token.slice(0, 4)}…`);
}
