import { describe, expect, it } from "vitest";
import { FS_COOKIE, fsPage } from "../src/fspage";

const APP_KEY = "app-key-123";
const HUB_KEY = "hub-key-456";

function bucket(files: Record<string, { body: string; contentType?: string }> = {}) {
  return {
    async get(key: string) {
      const f = files[key];
      if (!f) return null;
      return {
        key,
        body: new TextEncoder().encode(f.body),
        httpMetadata: f.contentType ? { contentType: f.contentType } : undefined,
        customMetadata: {},
      };
    },
  } as unknown as R2Bucket;
}

/** A stand-in Hub: records what was asked of `/v1/fs` and answers from a table of files per machine. */
function hubWith(files: Record<string, { body: string; type: string }>, status = 200) {
  const asked: { path: string; machine: string | null; auth: string | null }[] = [];
  const hub = async (request: Request): Promise<Response> => {
    const url = new URL(request.url);
    asked.push({ path: url.pathname, machine: url.searchParams.get("machine"), auth: request.headers.get("Authorization") });
    const f = files[url.pathname];
    if (!f) return new Response("not found\n", { status });
    return new Response(f.body, { status: 200, headers: { "Content-Type": f.type } });
  };
  return { hub, asked };
}

const env = { APP_KEY, HUB_KEY, STATE: bucket() };

const call = (
  address: string,
  opts: { env?: Record<string, unknown>; cookie?: string; bearer?: string; method?: string; hub?: (r: Request) => Promise<Response> } = {},
) => {
  const headers: Record<string, string> = {};
  if (opts.cookie) headers.Cookie = opts.cookie;
  if (opts.bearer) headers.Authorization = `Bearer ${opts.bearer}`;
  const request = new Request(address, { method: opts.method ?? "GET", headers });
  const hub = opts.hub ?? (async () => new Response("not found\n", { status: 404 }));
  return fsPage(request, (opts.env ?? env) as never, new URL(address), hub);
};

const openURL = (machine: string, path: string, token = APP_KEY) =>
  `https://agentix.example.com/__fs/open?machine=${machine}&path=${encodeURIComponent(path)}&token=${token}`;

describe("/__fs/open", () => {
  it("sets a cookie scoped to /__fs/ and sends the page to /__fs/<machine><path>, token out of the address", async () => {
    const answer = await call(openURL("cloud", "/home/alice/artifacts/memory-polish/wiki-ui-mockups.html"));
    expect(answer.status).toBe(302);
    const location = answer.headers.get("Location")!;
    expect(location).toBe("/__fs/cloud/home/alice/artifacts/memory-polish/wiki-ui-mockups.html");
    expect(location).not.toContain(APP_KEY);
    const cookie = answer.headers.get("Set-Cookie")!;
    expect(cookie).toContain(`${FS_COOKIE}=${APP_KEY}`);
    expect(cookie).toContain("Path=/__fs/");
    expect(cookie).toContain("HttpOnly");
    expect(cookie).toContain("Secure");
    expect(cookie).toContain("SameSite=Lax");
  });

  it("keeps a query and encodes a space in the path", async () => {
    const answer = await call(openURL("gce", "/home/alice/artifacts/a b/page.html?tab=2"));
    expect(answer.status).toBe(302);
    expect(answer.headers.get("Location")).toBe("/__fs/gce/home/alice/artifacts/a%20b/page.html?tab=2");
  });

  it("takes the hub key as well, and refuses anything else", async () => {
    expect((await call(openURL("cloud", "/tmp/a.html", HUB_KEY))).status).toBe(302);
    expect((await call(openURL("cloud", "/tmp/a.html", "wrong"))).status).toBe(401);
    expect((await call(openURL("cloud", "/tmp/a.html", ""))).status).toBe(401);
    // An empty key in the environment must not let an empty token in.
    expect((await call(openURL("cloud", "/tmp/a.html", ""), { env: { APP_KEY: "", HUB_KEY: "" } })).status).toBe(401);
  });

  it("refuses a bad machine, a relative path, a climbing path and an address off this site", async () => {
    expect((await call(openURL("../etc", "/tmp/a.html"))).status).toBe(400);
    expect((await call(openURL("cloud", "tmp/a.html"))).status).toBe(400);
    expect((await call(openURL("cloud", "/home/alice/../../etc/passwd"))).status).toBe(400);
    expect((await call(openURL("cloud", "/home/%2e%2e/etc/passwd"))).status).toBe(400);
    expect((await call(openURL("cloud", "//evil.example.com/x"))).status).toBe(400);
  });
});

describe("/__fs/<machine>/<path>", () => {
  const page = "/__fs/cloud/home/alice/artifacts/memory-polish/wiki-ui-mockups.html";

  it("reads the main document from the named machine's runner with its content type", async () => {
    const { hub, asked } = hubWith({
      "/v1/fs/home/alice/artifacts/memory-polish/wiki-ui-mockups.html": { body: "<html><style>b{}</style></html>", type: "text/html; charset=utf-8" },
    });
    const answer = await call(`https://agentix.example.com${page}`, { cookie: `${FS_COOKIE}=${APP_KEY}`, hub });
    expect(answer.status).toBe(200);
    expect(answer.headers.get("Content-Type")).toBe("text/html; charset=utf-8");
    expect(await answer.text()).toContain("<style>");
    expect(asked).toEqual([{
      path: "/v1/fs/home/alice/artifacts/memory-polish/wiki-ui-mockups.html",
      machine: "cloud",
      auth: `Bearer ${APP_KEY}`,
    }]);
  });

  it("reads a relative file of the page on the same machine", async () => {
    const { hub, asked } = hubWith({ "/v1/fs/home/alice/artifacts/memory-polish/app.js": { body: "x=1", type: "text/javascript; charset=utf-8" } });
    const answer = await call("https://agentix.example.com/__fs/cloud/home/alice/artifacts/memory-polish/app.js", { cookie: `${FS_COOKIE}=${APP_KEY}`, hub });
    expect(answer.status).toBe(200);
    expect(answer.headers.get("Content-Type")).toBe("text/javascript; charset=utf-8");
    expect(asked[0].machine).toBe("cloud");
  });

  it("takes a bearer token too, for tools", async () => {
    const { hub } = hubWith({ "/v1/fs/tmp/a.html": { body: "hi", type: "text/html" } });
    expect((await call("https://agentix.example.com/__fs/cloud/tmp/a.html", { bearer: HUB_KEY, hub })).status).toBe(200);
  });

  it("answers HEAD without a body", async () => {
    const { hub } = hubWith({ "/v1/fs/tmp/a.html": { body: "hi", type: "text/html" } });
    const answer = await call("https://agentix.example.com/__fs/cloud/tmp/a.html", { cookie: `${FS_COOKIE}=${APP_KEY}`, method: "HEAD", hub });
    expect(answer.status).toBe(200);
    expect(answer.body).toBeNull();
  });

  it("refuses no cookie, a wrong cookie, a bad machine and a climbing path", async () => {
    expect((await call(`https://agentix.example.com${page}`)).status).toBe(401);
    expect((await call(`https://agentix.example.com${page}`, { cookie: `${FS_COOKIE}=wrong` })).status).toBe(401);
    expect((await call(`https://agentix.example.com${page}`, { bearer: "wrong" })).status).toBe(401);
    expect((await call("https://agentix.example.com/__fs/..%2Fetc/tmp/a.html", { cookie: `${FS_COOKIE}=${APP_KEY}` })).status).toBe(400);
    // A slash hidden inside one segment survives the URL parser, so it is refused here.
    expect((await call("https://agentix.example.com/__fs/cloud/home/%2e%2e%2fetc/passwd", { cookie: `${FS_COOKIE}=${APP_KEY}` })).status).toBe(400);
    expect((await call("https://agentix.example.com/__fs/cloud/tmp/a.html", { cookie: `${FS_COOKIE}=${APP_KEY}`, method: "POST" })).status).toBe(405);
  });

  it("resolves a climbing path before asking the runner, so `..` never reaches it", async () => {
    const { hub, asked } = hubWith({});
    await call("https://agentix.example.com/__fs/cloud/home/alice/../../etc/passwd", { cookie: `${FS_COOKIE}=${APP_KEY}`, hub });
    expect(asked[0].path).toBe("/v1/fs/etc/passwd");
    expect(asked[0].path).not.toContain("..");
  });

  it("points a folder's redirect back at this site, never at /v1/fs", async () => {
    const hub = async () => new Response(null, { status: 301, headers: { Location: "/v1/fs/home/alice/artifacts/memory-polish/" } });
    const answer = await call("https://agentix.example.com/__fs/cloud/home/alice/artifacts/memory-polish", { cookie: `${FS_COOKIE}=${APP_KEY}`, hub });
    expect(answer.status).toBe(301);
    expect(answer.headers.get("Location")).toBe("/__fs/cloud/home/alice/artifacts/memory-polish/");
  });

  it("serves ~/artifacts and legacy ~/durable files from R2 when the machine is offline", async () => {
    const offline = async () => new Response(JSON.stringify({ error: "机器离线" }), { status: 503, headers: { "Content-Type": "application/json" } });
    const kept = {
      APP_KEY,
      HUB_KEY,
      STATE: bucket({
        "artifacts/memory-polish/wiki-ui-mockups.html": { body: "<html>kept</html>", contentType: "text/html; charset=utf-8" },
        "artifacts/memory-polish/img/a.png": { body: "png-bytes" },
        "durable/old-thread/legacy.html": { body: "<html>legacy</html>", contentType: "text/html; charset=utf-8" },
      }),
    };
    const answer = await call(`https://agentix.example.com${page}`, { cookie: `${FS_COOKIE}=${APP_KEY}`, env: kept, hub: offline });
    expect(answer.status).toBe(200);
    expect(answer.headers.get("Content-Type")).toBe("text/html; charset=utf-8");
    expect(await answer.text()).toBe("<html>kept</html>");

    // Legacy ~/durable/ chat link resolves seamlessly to R2 artifacts/!
    const legacyLink = await call("https://agentix.example.com/__fs/cloud/home/alice/durable/memory-polish/wiki-ui-mockups.html", {
      cookie: `${FS_COOKIE}=${APP_KEY}`, env: kept, hub: offline,
    });
    expect(legacyLink.status).toBe(200);
    expect(await legacyLink.text()).toBe("<html>kept</html>");

    // Legacy R2 durable/ object is still served for both ~/artifacts/ and ~/durable/ links.
    const legacyObj = await call("https://agentix.example.com/__fs/cloud/home/alice/durable/old-thread/legacy.html", {
      cookie: `${FS_COOKIE}=${APP_KEY}`, env: kept, hub: offline,
    });
    expect(legacyObj.status).toBe(200);
    expect(await legacyObj.text()).toBe("<html>legacy</html>");

    // A file R2 kept without a content type is typed from its extension.
    const img = await call("https://agentix.example.com/__fs/cloud/home/alice/artifacts/memory-polish/img/a.png", {
      cookie: `${FS_COOKIE}=${APP_KEY}`, env: kept, hub: offline,
    });
    expect(img.status).toBe(200);
    expect(img.headers.get("Content-Type")).toBe("image/png");
  });

  it("falls back to R2 on a 404 too, and on a Mac path", async () => {
    const kept = { APP_KEY, HUB_KEY, STATE: bucket({ "artifacts/memory-polish/a.html": { body: "mac", contentType: "text/html" } }) };
    const gone = async () => new Response("not found\n", { status: 404 });
    const answer = await call("https://agentix.example.com/__fs/personal-mac/Users/alice/artifacts/memory-polish/a.html", {
      cookie: `${FS_COOKIE}=${APP_KEY}`, env: kept, hub: gone,
    });
    expect(answer.status).toBe(200);
    expect(await answer.text()).toBe("mac");
  });

  it("keeps the runner's 404 for a file outside ~/artifacts, and for one R2 does not have", async () => {
    const gone = async () => new Response("not found\n", { status: 404 });
    expect((await call("https://agentix.example.com/__fs/cloud/home/alice/workspace/x.html", { cookie: `${FS_COOKIE}=${APP_KEY}`, hub: gone })).status).toBe(404);
    const kept = { APP_KEY, HUB_KEY, STATE: bucket({}) };
    expect((await call(`https://agentix.example.com${page}`, { cookie: `${FS_COOKIE}=${APP_KEY}`, env: kept, hub: gone })).status).toBe(404);
    // `~/artifacts/<file>` with no scope folder is not an R2 key.
    expect((await call("https://agentix.example.com/__fs/cloud/home/alice/artifacts/loose.html", { cookie: `${FS_COOKIE}=${APP_KEY}`, hub: gone })).status).toBe(404);
  });
});
