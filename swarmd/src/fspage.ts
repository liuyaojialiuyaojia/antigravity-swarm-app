// The `file://` pages an agent links (HTML, PDF, SVG) opened in the app's web pane straight from swarmd:
//
//   GET      /__fs/open?machine=<m>&path=</abs/p>&token=<APP_KEY|HUB_KEY>
//     checks the token, sets the cookie and sends a 302 to /__fs/<m>/<abs/p>, so the token never stays in the
//     address the page keeps.
//   GET|HEAD /__fs/<machine>/<abs path...>
//     the file itself, read from that machine's runner (`/v1/fs/<abs path>`, the Hub picks the machine). The
//     machine is in the address rather than the cookie, so a page's relative files (`./app.js`, `img/a.png`)
//     land back on /__fs/<machine>/… by themselves and this stays stateless across instances and restarts.
//
// Before this the app sent such pages through a port proxy, which only reaches machines that
// run its agent; `cloud` only connects to swarmd, so every file:// page on it answered 502 "The machine is
// not connected." (app-bugs#118). Only file:// pages moved here: `http://localhost:<port>` still goes through
// the ports site.
//
// A file under `~/artifacts/<scope>/<rel>` (or legacy `~/durable/<scope>/<rel>`) is also in the STATE bucket
// as `artifacts/<scope>/<rel>` (with legacy `durable/<scope>/<rel>` fallback, src/state.ts), so it is served
// from R2 when its machine is offline or no longer has it.

export interface FsEnv {
  STATE?: R2Bucket;
  APP_KEY?: string;
  HUB_KEY?: string;
}

export const FS_COOKIE = "fs_auth";
const COOKIE_DAYS = 30;
const MACHINE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
/** `~/artifacts/<scope>/<rel>` (or legacy `~/durable/<scope>/<rel>`) on any machine (`/home/<user>` on Linux, `/Users/<user>` on Mac). */
const ARTIFACT_PATH = /^\/(?:home|Users)\/[^/]+\/(?:artifacts|durable)\/(.+)$/;
const ARTIFACT_ROOT = /^\/(?:home|Users)\/[^/]+\/(?:artifacts|durable)$/;

const MIME: Record<string, string> = {
  html: "text/html; charset=utf-8",
  htm: "text/html; charset=utf-8",
  pdf: "application/pdf",
  svg: "image/svg+xml",
  css: "text/css; charset=utf-8",
  js: "text/javascript; charset=utf-8",
  mjs: "text/javascript; charset=utf-8",
  json: "application/json; charset=utf-8",
  map: "application/json; charset=utf-8",
  md: "text/markdown; charset=utf-8",
  txt: "text/plain; charset=utf-8",
  csv: "text/csv; charset=utf-8",
  tsv: "text/tab-separated-values; charset=utf-8",
  jsonl: "application/x-ndjson; charset=utf-8",
  ndjson: "application/x-ndjson; charset=utf-8",
  yaml: "text/yaml; charset=utf-8",
  yml: "text/yaml; charset=utf-8",
  toml: "application/toml; charset=utf-8",
  xml: "application/xml; charset=utf-8",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  gif: "image/gif",
  webp: "image/webp",
  avif: "image/avif",
  heic: "image/heic",
  ico: "image/x-icon",
  mp4: "video/mp4",
  mov: "video/quicktime",
  m4v: "video/x-m4v",
  webm: "video/webm",
  mp3: "audio/mpeg",
  m4a: "audio/mp4",
  wav: "audio/wav",
  aac: "audio/aac",
  flac: "audio/flac",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  rtf: "application/rtf",
  epub: "application/epub+zip",
  woff: "font/woff",
  woff2: "font/woff2",
  ttf: "font/ttf",
  otf: "font/otf",
  zip: "application/zip",
};

export function mimeOf(path: string): string {
  const base = path.split("/").pop() ?? "";
  const dot = base.lastIndexOf(".");
  const ext = dot > 0 ? base.slice(dot + 1).toLowerCase() : "";
  return MIME[ext] ?? "application/octet-stream";
}

function text(status: number, body: string): Response {
  return new Response(body + "\n", { status, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" } });
}

function cookies(request: Request): Map<string, string> {
  const out = new Map<string, string>();
  for (const part of (request.headers.get("Cookie") ?? "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0) out.set(part.slice(0, i).trim(), decodeURIComponent(part.slice(i + 1).trim()));
  }
  return out;
}

/** The app's token or the hub key; both already reach `/v1`, so neither is a new secret. */
function signedIn(env: FsEnv, token: string): boolean {
  if (!token) return false;
  return token === env.APP_KEY || token === env.HUB_KEY;
}

/** An absolute path with no `..` or empty segment, split from an optional `?query`. */
export function splitPath(raw: string): { path: string; query: string } | null {
  const hash = raw.indexOf("#");
  const cut = hash < 0 ? raw : raw.slice(0, hash);
  const mark = cut.indexOf("?");
  const path = mark < 0 ? cut : cut.slice(0, mark);
  const query = mark < 0 ? "" : cut.slice(mark);
  // A path that does not start with one slash would make the 302 point off this site.
  if (!path.startsWith("/") || path.startsWith("//") || path.includes("\0")) return null;
  if (!safeSegments(path)) return null;
  return { path, query };
}

/** No segment may be empty, `.` or `..`, decoded or not (`%2e%2e` climbs just as well). */
function safeSegments(path: string): boolean {
  for (const raw of path.split("/").slice(1)) {
    if (raw === "") continue; // a trailing slash is a folder
    let seg: string;
    try { seg = decodeURIComponent(raw); } catch { return false; }
    if (seg === "." || seg === ".." || seg.includes("/") || seg.includes("\\") || seg.includes("\0")) return false;
  }
  return true;
}

const encodePath = (path: string) => path.split("/").map(encodeURIComponent).join("/");

/** 302 to `/__fs/<machine><path>` with the cookie that authorizes the page and everything it loads. */
function open(env: FsEnv, url: URL): Response {
  const machine = url.searchParams.get("machine") ?? "";
  const token = url.searchParams.get("token") ?? "";
  const split = splitPath(url.searchParams.get("path") ?? "");
  if (!MACHINE.test(machine) || !split) return text(400, "Bad machine or path.");
  if (!signedIn(env, token)) return text(401, "Not signed in.");
  const location = `/__fs/${encodeURIComponent(machine)}${encodePath(split.path)}${split.query}`;
  // WebKit drops a Secure cookie set over plain http, which is how the Node hub is reached.
  const secure = url.protocol === "https:" ? " Secure;" : "";
  return new Response(null, {
    status: 302,
    headers: {
      Location: location,
      "Cache-Control": "no-store",
      // Scoped to /__fs/ so the pages' cookie never rides on /v1 or /api.
      "Set-Cookie": `${FS_COOKIE}=${encodeURIComponent(token)}; Path=/__fs/; Max-Age=${COOKIE_DAYS * 86400};${secure} HttpOnly; SameSite=Lax`,
    },
  });
}

/** Candidate R2 keys (`artifacts/<scope>/<rel>`, then legacy `durable/<scope>/<rel>`) for a path under `~/artifacts/` (or legacy `~/durable/`). */
export function artifactKeys(path: string): string[] {
  const m = ARTIFACT_PATH.exec(path);
  if (!m) return [];
  const rel = m[1].replace(/\/+$/, "");
  return rel.includes("/") ? [`artifacts/${rel}`, `durable/${rel}`] : [];
}

/** Candidate R2 directory prefixes (`artifacts/.../`, then legacy `durable/.../`) for a directory path under `~/artifacts/` (or legacy `~/durable/`). */
export function artifactDirPrefixes(path: string): string[] {
  const clean = path.replace(/\/+$/, "");
  if (ARTIFACT_ROOT.test(clean)) return ["artifacts/", "durable/"];
  const m = ARTIFACT_PATH.exec(clean);
  if (!m) return [];
  const rel = m[1].replace(/\/+$/, "");
  return rel ? [`artifacts/${rel}/`, `durable/${rel}/`] : ["artifacts/", "durable/"];
}

async function fromR2(env: FsEnv, path: string): Promise<Response | null> {
  const keys = artifactKeys(path);
  if (!keys.length || !env.STATE) return null;
  let o: R2ObjectBody | null = null;
  for (const key of keys) {
    o = await env.STATE.get(key);
    if (o) break;
  }
  if (!o) return null;
  const type = o.httpMetadata?.contentType || o.customMetadata?.contentType || mimeOf(path);
  return new Response(o.body, { headers: { "Content-Type": type, "Cache-Control": "no-store", "X-Agentix-Source": "r2" } });
}

/** The file on `<machine>`: its runner answers, and R2 covers a `~/artifacts/` (or legacy `~/durable/`) file whose machine is away. */
async function serve(request: Request, env: FsEnv, url: URL, hub: (request: Request) => Promise<Response>): Promise<Response> {
  const m = /^\/__fs\/([^/]+)(\/.*)$/.exec(url.pathname);
  if (!m) return text(404, "Not found.");
  let machine: string;
  try { machine = decodeURIComponent(m[1]); } catch { return text(400, "Bad machine."); }
  if (!MACHINE.test(machine)) return text(400, "Bad machine.");
  if (!safeSegments(m[2])) return text(400, "Bad path.");
  // The cookie carries the sign-in for the page and every file it loads; a bearer token is for tools and tests.
  const token = cookies(request).get(FS_COOKIE) ?? request.headers.get("Authorization")?.replace(/^Bearer /, "") ?? "";
  if (!signedIn(env, token)) return text(401, "Not signed in. Open this page from Agentix.");

  const inner = new URL(url.toString());
  inner.pathname = `/v1/fs${m[2]}`;
  inner.searchParams.set("machine", machine);
  const innerHeaders: Record<string, string> = { Authorization: `Bearer ${token}` };
  const range = request.headers.get("Range");
  if (range) innerHeaders.Range = range;
  // The runner has no HEAD; its GET answer without the body is the same thing.
  const answer = await hub(new Request(inner.toString(), { method: "GET", headers: innerHeaders }));

  const decoded = decodeURIComponent(m[2]);
  if (answer.status === 404 || answer.status === 503 || answer.status >= 500) {
    const kept = await fromR2(env, decoded);
    if (kept) {
      await answer.body?.cancel();
      return request.method === "HEAD" ? bodyless(kept) : kept;
    }
  }
  return dress(answer, machine, request.method === "HEAD");
}

async function bodyless(answer: Response): Promise<Response> {
  await answer.body?.cancel();
  return new Response(null, { status: answer.status, headers: answer.headers });
}

/** The runner's answer as the page should see it: no internal address in a redirect, and nothing cached. */
async function dress(answer: Response, machine: string, head: boolean): Promise<Response> {
  const headers = new Headers(answer.headers);
  const location = headers.get("Location");
  // A folder redirects to its `index.html`: point that back at this site, not at `/v1/fs/`.
  if (location?.startsWith("/v1/fs/")) headers.set("Location", `/__fs/${encodeURIComponent(machine)}${location.slice("/v1/fs".length)}`);
  headers.set("Cache-Control", "no-store");
  headers.delete("Set-Cookie");
  const body = answer.status === 204 || answer.status === 304 || head ? null : answer.body;
  if (head) await answer.body?.cancel();
  return new Response(body, { status: answer.status, statusText: answer.statusText, headers });
}

/** Handles `/__fs/…`; the caller has already matched the prefix. */
export async function fsPage(request: Request, env: FsEnv, url: URL, hub: (request: Request) => Promise<Response>): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") return text(405, "Method not allowed.");
  if (url.pathname === "/__fs/open") return open(env, url);
  return serve(request, env, url, hub);
}
