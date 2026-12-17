// @ts-ignore: node:sqlite has no types here.
import { DatabaseSync } from "node:sqlite";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import WebSocket from "ws";
import { hostState, start } from "../src/node";

const dirs: string[] = [];
const tmp = () => { const d = fs.mkdtempSync(path.join(os.tmpdir(), "agentix-node-")); dirs.push(d); return d; };
afterEach(() => { for (const d of dirs.splice(0)) fs.rmSync(d, { recursive: true, force: true }); });

describe("swarmd on Node", () => {
  it("serves the board with one token, takes a runner over WebSocket and answers MCP", async () => {
    const host = start({ port: 0, host: "127.0.0.1", data: tmp(), token: "tok" });
    await new Promise((r) => host.server.once("listening", r));
    const base = `http://127.0.0.1:${(host.server.address() as any).port}`;
    try {
      expect(await (await fetch(base + "/")).text()).toBe("agentix\n");
      expect((await fetch(base + "/api/machines")).status).toBe(401);
      const mcp = await fetch(base + "/mcp/tok", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json, text/event-stream" },
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list" }),
      });
      const tools = ((await mcp.json()) as any).result.tools.map((t: any) => t.name);
      expect(tools).toEqual(expect.arrayContaining(["post", "spawn", "read", "subscribe", "forward"]));
      expect((await fetch(base + "/mcp/wrong", { method: "POST", body: "{}" })).status).toBe(401);

      const runner = new WebSocket(base.replace("http", "ws") + "/exec/m1", { headers: { Authorization: "Bearer tok" } });
      await new Promise((r, j) => { runner.once("open", r); runner.once("error", j); });
      const pong = new Promise((r) => runner.on("message", (d) => String(d) === "pong" && r(true)));
      runner.send("ping");
      expect(await pong).toBe(true);
      runner.send(JSON.stringify({ type: "hello", home: "~", engines: {}, busy: [] }));
      await new Promise((r) => setTimeout(r, 50));
      const machines = await (await fetch(base + "/api/machines", { headers: { Authorization: "Bearer tok" } })).json();
      expect(Object.keys(machines as object)).toContain("m1");
      runner.close();
    } finally {
      await host.close();
    }
  });

  it("keeps its alarm across a restart of the process", async () => {
    const file = path.join(tmp(), "hub.db");
    const fired: number[] = [];
    const hub = { alarm: async () => void fired.push(Date.now()), webSocketMessage() {}, webSocketClose() {} };
    const first = new DatabaseSync(file);
    const before = hostState(first, () => hub as any);
    await before.storage.setAlarm(Date.now() + 80);
    before.stop();
    first.close(); // the process stops before the alarm is due
    const second = new DatabaseSync(file);
    const state = hostState(second, () => hub as any);
    expect(await state.storage.getAlarm()).not.toBeNull();
    await new Promise((r) => setTimeout(r, 200));
    expect(fired.length).toBe(1);
    expect(await state.storage.getAlarm()).toBeNull();
    state.stop();
    second.close();
  });
});
