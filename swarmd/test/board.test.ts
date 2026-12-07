// @ts-ignore: node:sqlite has no types here; the test only needs a real SQLite.
import { DatabaseSync } from "node:sqlite";
import { beforeEach, describe, expect, it } from "vitest";
import { Board } from "../src/board";
import { instructions, TOOLS } from "../src/prompts";
import { channelOf, mentions, parseModel, uniqueName } from "../src/text";

function setup(prepare?: (db: any) => void, configuredRepos: string[] = ["infra", "app-repo"]) {
  const db = new DatabaseSync(":memory:");
  prepare?.(db);
  const sql = {
    exec(query: string, ...bindings: any[]) {
      // Match Cloudflare Durable Objects SQLite's hard 100-variable-per-query limit.
      if (bindings.length > 100) throw new Error(`too many SQL variables (${bindings.length} > 100)`);
      if (!bindings.length && query.includes(";")) { db.exec(query); return { toArray: () => [] }; }
      const statement = db.prepare(query);
      const rows = /^\s*(SELECT|INSERT[^;]*RETURNING)/i.test(query) ? statement.all(...bindings) : (statement.run(...bindings), []);
      return { toArray: () => rows as any[] };
    },
  };
  const sent: any[] = [];
  const named: any[] = [];  // the agent directory each machine gets, kept apart from the turns and snapshots
  const online = new Set(["mac"]);
  let clock = 1_800_000_000_000;
  const alarms: number[] = [];
  const board = new Board(sql, {
    connected: (m) => online.has(m), send: (m, message: any) => online.has(m) && ((message.type === "names" ? named : sent).push(message), true),
    repos: () => configuredRepos,
    alarm: (at) => alarms.push(at),
  }, () => (clock += 1000));
  const tick = (ms: number) => { clock += ms; };
  const engines = {
    antigravity: { models: ["gemini-3.8-flash-low", "gemini-3.8-pro-high"], default: "gemini-3.8-pro-high" },
    "claude-code": { models: ["opus", "haiku"], default: "opus" },
  };
  board.receive("mac", { type: "hello", home: "~", engines, busy: [] });
  const end = (agent: string, stop = "end_turn", error?: string) => board.receive("mac", { type: "turn_end", agent, turn: board.agent(agent)!.turn, stop, error });
  const call = (agent: string, tool: string, args: any = {}) => board.call(board.agent(agent)!, tool, args);
  return { board, sql, sent, named, online, end, call, engines, alarms, tick, now: () => clock };
}

describe("text", () => {
  it("names, channels and mentions", () => {
    expect(uniqueName("Parser", (n) => n === "parser")).toBe("parser-2");
    expect(uniqueName("user", () => false)).toBe("user-2");
    expect(channelOf("/infra-ops")).toBe("infra-ops");
    expect(channelOf("#infra")).toBe("infra");
    expect(channelOf("infra/x")).toBeNull();
    expect(mentions("@lead done, see a@b.com and ~/x/@y; cc @parser-2.")).toEqual(["lead", "parser-2"]);
  });
  it("model spellings", () => {
    const engines = { "claude-code": { models: ["opus", "haiku"], default: "opus" } };
    expect(parseModel("claude-code", null, engines)).toEqual({ engine: "claude-code", model: "opus" });
    expect(parseModel("haiku", { engine: "claude-code", model: "opus" }, engines)).toEqual({ engine: "claude-code", model: "haiku" });
    expect(parseModel("claude-code/gpt", null, engines)).toMatch(/no model/);
  });
  it("tool schemas omit cwd from spawn and update and drop cwd options from agents", () => {
    const byName = Object.fromEntries(TOOLS.map((t) => [t.name, t]));
    expect(byName.spawn.inputSchema.properties).not.toHaveProperty("cwd");
    expect(byName.spawn.inputSchema.properties).toHaveProperty("repo");
    expect(byName.spawn.inputSchema.required).toContain("repo");
    expect(byName.spawn.description).not.toContain("`cwd`");
    expect(byName.update.inputSchema.properties).not.toHaveProperty("cwd");
    expect(byName.update.inputSchema.properties).not.toHaveProperty("repo");
    expect(byName.update.description).not.toContain("cwd");
    expect(byName.agents.description).not.toContain("`cwd`");
    for (const kept of ["model", "name", "brief_title", "under", "stop", "pinned", "archive", "section", "shape", "face", "color"]) {
      expect(byName.update.inputSchema.properties).toHaveProperty(kept);
    }
  });
});

describe("board", () => {
  let t: ReturnType<typeof setup>;
  beforeEach(() => { t = setup(); });

  it("tells every machine each agent's conversation and name, so an @id becomes a link anywhere", () => {
    t.board.start({ name: "lead", text: "hello", cwd: "mac:~/w", model: "antigravity/gemini-3.8-flash-low" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "s-lead" });
    expect(t.named.at(-1).agents).toEqual({ lead: { session: "s-lead" } });
    t.call("lead", "update", { name: "Lead" });
    expect(t.named.at(-1).agents).toEqual({ lead: { session: "s-lead", label: "Lead" } });
  });

  it("starts a top-level agent, which is in no channel, with the user's message", () => {
    const a = t.board.start({ name: "lead", text: "hello", model: "antigravity/gemini-3.8-flash-low" });
    expect(a.channel).toBe("");
    expect(t.sent).toHaveLength(1);
    expect(t.sent[0]).toMatchObject({ type: "send", agent: "lead", engine: "antigravity", model: "gemini-3.8-flash-low", cwd: "~/workspace", turn: 1, session_id: null });
    expect(t.sent[0].text).toBe("hello");
    // The user's own words stay his message in the transcript; posts are the board's.
    expect(t.sent[0].by).toBeNull();
    expect(() => t.board.start({ text: "x", model: "codex/x" })).toThrow(/unknown engine/);
  });

  it("a post written for later is sent at its time, and one to oneself wakes oneself", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/haiku" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "files", brief_title: "T", brief: "work" , repo: "none" });
    t.end("lead");
    t.end("w");
    const n = t.sent.length;
    const at = new Date(1_800_000_000_000 + 3_600_000).toISOString();
    expect(t.call("lead", "post", { channel: "files", title: "检查", to: ["lead"], text: "check the run", at }).text).toMatch(/^Will post in files at .* and wake lead\./);
    expect(t.alarms).toHaveLength(1);
    expect(t.call("w", "agents", {}).text).toMatch(/- @lead: idle, .*wakes itself at /);
    expect(t.board.due()).toBe(t.alarms[0]);
    expect(t.sent).toHaveLength(n);
    t.tick(3_600_000);
    expect(t.board.due()).toBeNull();
    expect(t.sent).toHaveLength(n + 1);
    expect(t.sent[n]).toMatchObject({ agent: "lead" });
    expect(t.sent[n].text).toContain("check the run");
    expect(t.call("lead", "post", { channel: "files", title: "T", text: "x", at: "soon" }).text).toMatch(/at is a time/);
  });

  it("spawn, report back, merge mentions that arrive mid-turn", () => {
    t.board.start({ name: "lead", text: "go", model: "claude-code/haiku" });
    const spawned = t.call("lead", "spawn", { id: "lead", name: "lead", channel: "files", brief_title: "T lead", brief: "write a.txt and report to lead", model: "antigravity" , repo: "none" });
    expect(spawned.text).toBe("The id lead was taken, so its id is lead-2. Started @lead-2 on mac:~/workspace with antigravity/gemini-3.8-pro-high. Its brief is files#1. It is working on it now. Not pinned: it runs silently in the background (no notifications), and the user opens it from the agent list.");
    expect(t.sent[1]).toMatchObject({ agent: "lead-2", turn: 1 });
    expect(t.sent[1].text).toContain("write a.txt");
    expect(t.sent[1].by).toBe("brief");
    // lead is still working: both posts wait for its turn to end, then arrive as one turn.
    expect(t.call("lead-2", "post", { channel: "files", title: "T", to: ["lead"], text: "halfway" }).text).toBe("Posted files#2. @lead is working and gets it when its turn ends.");
    t.call("lead-2", "post", { channel: "files", title: "T", to: ["lead", "nobody"], text: "a.txt written" });
    // An @name in the text refers to an agent and wakes nobody.
    expect(t.call("lead", "post", { channel: "files", title: "T", text: "as @lead-2 said" }).text).toBe("Posted files#4. It woke nobody.\n@lead-2 is named in the text but not in `to`, so not woken. Post again with `to` if it has to act.");
    expect(t.call("lead-2", "post", { channel: "nowhere", title: "T", text: "x" }).text).toMatch(/no channel named nowhere/);
    expect(t.sent).toHaveLength(2);
    t.end("lead");
    expect(t.sent).toHaveLength(3);
    expect(t.sent[2].text).toContain("halfway");
    expect(t.sent[2].text).toContain("a.txt written");
    expect(t.sent[2].text).not.toContain("You are lead");
    // The spawner's own brief never comes back to it, and nothing is sent twice.
    t.end("lead");
    expect(t.sent).toHaveLength(3);
  });

  it("the Channels page: each channel's people, posts with their addressees, and who wrote to whom lately", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/haiku" });
    expect(t.call("lead", "spawn", { id: "w", name: "w", channel: "files", brief_title: "T w", brief: "do it", model: "antigravity" , repo: "none" }).isError).toBe(false);
    t.call("w", "post", { channel: "files", title: "T", to: ["lead"], text: "done" });
    t.call("w", "post", { channel: "files", title: "T", to: ["lead"], text: "again" });
    const posts = t.board.feed("files", 0);
    expect(posts.map((p) => [p.sender, p.to])).toEqual([["lead", ["w"]], ["w", ["lead"]], ["w", ["lead"]]]);
    expect(t.board.feed("files", 0, 1).map((p) => p.text)).toEqual(["again"]);
    // `before` pages back: the newest one before the last post.
    expect(t.board.feed("files", 0, 1, posts[2].seq as number).map((p) => p.text)).toEqual(["done"]);
    const page = t.board.channels(24);
    expect(page.channels).toEqual([expect.objectContaining({ name: "files", posts: 3, recent: 3, agents: ["lead", "w"] })]);
    expect(page.links).toEqual([expect.objectContaining({ a: "lead", b: "w", n: 3, channels: ["files"] })]);
    t.tick(25 * 3_600_000);
    expect(t.board.channels(24).links).toEqual([]);
    expect(t.board.channels(24).channels[0].recent).toBe(0);
  });
  it("wait wakes once without a mention, and never on one's own post; each channel counts its own posts", () => {
    t.board.start({ name: "a", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.start({ name: "b", text: "go", cwd: "mac:~", model: "claude-code" });
    t.call("b", "spawn", { id: "w", name: "w", channel: "bees", brief_title: "B", brief: "hum" , repo: "none" });
    t.call("a", "spawn", { id: "v", name: "v", channel: "ants", brief_title: "B", brief: "dig" , repo: "none" });
    expect(t.sent).toHaveLength(4);
    // a has never read bees: joining it by accident is refused once.
    expect(t.call("a", "spawn", { id: "x", name: "x", channel: "bees", brief_title: "B", brief: "hum too" , repo: "none" }).text).toMatch(/already exists \(1 posts\) and you have not read it/);
    expect(t.call("a", "read", { channel: "bees" }).text).toMatch(/^# bees\n\nAll 1 post\.\n\n## #1 B\nFrom b to w, /);
    expect(t.call("a", "wait", { since: 1, channel: "bees" }).text).toBe("Waiting for the next post in bees after #1. End your turn now: that post wakes you.");
    expect(t.call("a", "post", { channel: "ants", title: "T", text: "anyone?" }).text).toBe("Posted ants#2. It woke nobody.");
    t.end("a");
    expect(t.sent).toHaveLength(4);
    t.call("b", "post", { channel: "bees", title: "T", text: "yes" });
    expect(t.sent).toHaveLength(5);
    expect(t.sent[4]).toMatchObject({ agent: "a" });
    expect(t.sent[4].text).toContain("\n## bees#2 T\nFrom b, ");
    expect(t.sent[4].text).not.toContain("hum");
    expect(t.call("a", "read", { seqs: ["bees#1", "ants#2"] }).text).toMatch(/^## bees#1 B\n[^]*\n## ants#2 T\n/);
    expect(t.call("a", "read", { channel: "ants", since: 1 }).text).toMatch(/^# ants\n\nPosts after #1; the newest is #2\.\n\n## #2 T\n/);
    t.end("a");
    t.call("b", "post", { channel: "bees", title: "T", text: "again" });
    t.end("a");
    expect(t.sent).toHaveLength(5);
    expect(t.call("a", "wait", { channel: "bees" }).isError).toBe(true);
    expect(t.call("a", "spawn", { id: "x", name: "x", channel: "bees", brief_title: "B", brief: "hum too" , repo: "none" }).text).toContain("Its brief is bees#4.");
  });

  it("offline agents get their posts when the machine returns; a failed turn tells the spawner", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.end("lead");
    t.end("w", "error", "quota exhausted");
    expect(t.sent[2].agent).toBe("lead");
    expect(t.sent[2].text).toContain("w's turn failed");
    t.end("lead");
    t.online.delete("mac");
    expect(t.call("lead", "post", { channel: "work", title: "T", to: "w", text: "again" }).text).toBe("Posted work#3. @w is offline and gets it when its machine reconnects.");
    t.online.add("mac");
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [] });
    expect(t.sent.at(-1)).toMatchObject({ agent: "w", turn: 2 });
    expect(t.board.agent("lead")!.working).toBe(0);
  });

  it("an input the runner could not hand over is sent again without telling the spawner", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.end("lead");
    const first = t.sent.at(-1)!;
    expect(first).toMatchObject({ agent: "w", turn: 1 });
    t.board.receive("mac", { type: "turn_end", agent: "w", turn: 1, stop: "error", error: "Connection reset by peer", undelivered: true });
    // Not at once: after a backoff the alarm brings it to due().
    expect(t.sent.at(-1)).toBe(first);
    expect(t.alarms.at(-1)!).toBeGreaterThan(t.now());
    t.tick(5_000);
    t.board.due();
    expect(t.sent.at(-1)).toMatchObject({ agent: "w", turn: 2, text: first.text });
    // The resend carries the same input, so the transcript shows it once.
    expect((t.sql.exec("SELECT count(*) AS n FROM steps WHERE agent = 'w' AND role = 'user'").toArray()[0] as any).n).toBe(1);
    expect(t.sent.some((m: any) => m.agent === "lead" && m.text?.includes("turn failed"))).toBe(false);
    t.end("w");
    t.call("lead", "post", { channel: "work", title: "T", to: "w", text: "next" });
    t.board.receive("mac", { type: "turn_end", agent: "w", turn: 3, stop: "error", error: "Connection reset by peer", undelivered: true });
    t.tick(5_000);
    t.board.due();
    expect(t.sent.at(-1)).toMatchObject({ agent: "w", turn: 4 });
    expect(t.sent.at(-1).text).toContain("next");
    t.end("w");
    expect(t.board.agent("w")!.working).toBe(0);
  });

  it("an input that keeps failing to be handed over backs off and stops after the last try", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.end("lead");
    const sends = () => t.sent.filter((m: any) => m.type === "send" && m.agent === "w").length;
    const gaps: number[] = [];
    for (let i = 0; i < 7; i++) {
      const before = t.now();
      t.board.receive("mac", { type: "turn_end", agent: "w", turn: t.board.agent("w")!.turn, stop: "error", error: "对话正在回复中，无法切换账号", undelivered: true });
      if (i < 6) {
        gaps.push(t.board.agent("w")!.retry_at - before);
        // Nothing wakes it early: a new post waits for the backoff too.
        const n = sends();
        t.board.pump("w");
        expect(sends()).toBe(n);
        t.tick(t.board.agent("w")!.retry_at - t.now());
        t.board.due();
      }
    }
    expect(sends()).toBe(7);
    expect(gaps.every((g, i) => i === 0 || g > gaps[i - 1] * 1.5)).toBe(true);
    expect(t.board.agent("w")).toMatchObject({ working: 0, retries: 0, retry_at: 0 });
    const system = t.sql.exec("SELECT text FROM steps WHERE agent = 'w' AND role = 'system'").toArray().map((r: any) => r.text);
    expect(system.filter((x: string) => x.startsWith("Not delivered"))).toHaveLength(2);
    expect(t.call("lead", "read", { channel: "work" }).text).toContain("stopped retrying");
    // What it was given is kept: the next post brings it along.
    t.call("lead", "post", { channel: "work", title: "T", to: "w", text: "later" });
    expect(sends()).toBe(8);
    expect(t.sent.at(-1).text).toContain("do it");
  });

  it("read, agents, update and read_conversation", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "step", agent: "w", role: "tool", tool: "Bash", key: "c1", text: "ls" });
    t.board.receive("mac", { type: "step", agent: "w", role: "tool", key: "c1", text: "ls\n" + "x".repeat(400) });
    t.board.receive("mac", { type: "step", agent: "w", role: "assistant", text: "done" });
    const read = t.call("w", "read", { channel: "work" }).text;
    expect(read).toMatch(/^# work\n\nAll 1 post\.\n\n## #1 T w\nFrom lead to w, \d{4}-\d\d-\d\d \d\d:\d\d\n\ndo it$/);
    expect(t.call("w", "read", { seqs: "work#1" }).text).toMatch(/^## work#1 T w\n/);
    const agents = t.call("lead", "agents").text;
    expect(agents).toMatch(/^## Your group\n\n- @lead \(you\): \w+\.\n  mac:~\/workspace, claude-code\/opus, last post work#1\n- @w: \w+, under lead\. T w\n/);
    expect(t.call("w", "agents", { channel: "work" }).text).toMatch(/^## Agents in work\n\n- @lead: /);
    expect(agents).not.toContain("## Where spawn can start agents (cwd)");
    expect(agents).toContain("## Models (model)");
    expect(agents).toContain("- claude-code/opus (default)");
    const convo = t.call("lead", "read_conversation", { agent: "w" }).text;
    expect(convo).toMatch(/\n## Step \d+, tool Bash\n/);
    expect(convo).toContain("(cut, 403 characters in full)");
    expect(t.call("lead", "read_conversation", { agent: "w", steps: [2] }).text).toContain("x".repeat(400));
    expect(t.call("lead", "update", { agent: "w", model: "antigravity" }).isError).toBe(true);
    const updated = t.call("lead", "update", { agent: "w", model: "haiku", name: "Worker", brief_title: "改模型", stop: true }).text;
    expect(updated).toMatch(/^Updated w: name Worker; brief title 改模型; model claude-code\/haiku from its next turn; (its turn stopped|stop: it was not in a turn)\.\n\n- @w \(Worker\): \w+, under lead\. 改模型\n  mac:~\/workspace, claude-code\/haiku/);
    expect(t.sent.at(-1)).toMatchObject({ type: "cancel", agent: "w" });
    expect(t.call("lead", "update", { agent: "ghost", stop: true }).text).toMatch(/no agent with the id, name or conversation id "ghost"/);
  });

  it("switches an agent between Claude Code accounts in place without handoff", () => {
    const dualEngines = {
      ...t.engines,
      "claude-code-2": { models: ["opus", "haiku"], default: "opus" },
    };
    t.board.receive("mac", { type: "hello", home: "~", engines: dualEngines, busy: [] });
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/opus" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "L1" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "T w", brief: "do it", model: "claude-code/opus" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "C1" });

    // Even while busy, switching between Claude Code accounts is allowed (no move/handoff) and defers set_engine.
    const busyBefore = t.sent.length;
    const busyRes = t.call("lead", "update", { agent: "w", model: "claude-code-2/haiku" });
    expect(busyRes.isError).toBe(false);
    expect(busyRes.text).toMatch(/^Updated w: model claude-code-2\/haiku from its next turn\./);
    expect(t.sent.slice(busyBefore)).toEqual([]);
    expect(t.board.agent("w")).toMatchObject({ engine: "claude-code-2", model: "haiku", session_id: "C1" });

    // Next turn uses the SAME session_id and the new account engine.
    t.end("w");
    t.call("lead", "post", { channel: "work", title: "T", to: ["w"], text: "keep going" });
    const nextSend = t.sent.filter((m) => m.type === "send").at(-1);
    expect(nextSend).toMatchObject({ type: "send", agent: "w", engine: "claude-code-2", model: "haiku", session_id: "C1" });
    expect(nextSend.text).toContain("keep going");
    expect(nextSend.text).not.toContain("read_conversation");
    t.end("w");

    // Switching an idle agent back notifies the runner immediately with set_engine (still no cancel/archive/handoff).
    const idleBefore = t.sent.length;
    const idleRes = t.call("lead", "update", { agent: "w", model: "claude-code/opus" });
    expect(idleRes.isError).toBe(false);
    expect(idleRes.text).toMatch(/^Updated w: model claude-code\/opus from its next turn\./);
    expect(t.sent.slice(idleBefore)).toEqual([
      { type: "set_engine", session_id: "C1", engine: "claude-code", model: "opus" },
    ]);
    expect(t.board.agent("w")).toMatchObject({ engine: "claude-code", model: "opus", session_id: "C1" });

    // True cross-engine switch (claude-code -> antigravity) still triggers move + handoff.
    const moveBefore = t.sent.length;
    expect(t.call("lead", "update", { agent: "w", model: "antigravity" }).text).toMatch(/^Updated w: engine antigravity\//);
    expect(t.sent.slice(moveBefore).map((m) => m.type)).toEqual(["cancel", "organize", "send"]);
    expect(t.board.agent("w")?.session_id).toBeNull();
  });

  it("moves an idle agent to another engine: a new conversation that starts with the handoff", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "work", brief_title: "T w", brief: "do it", model: "antigravity" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "OLD" });
    t.board.receive("mac", { type: "step", agent: "w", role: "assistant", text: "did it" });
    t.call("w", "post", { channel: "work", title: "结果", to: ["lead"], text: "the number is 472" });
    expect(t.call("lead", "update", { agent: "w", model: "claude-code/haiku" }).isError).toBe(true);  // still in its turn
    t.end("w");
    t.call("lead", "post", { channel: "work", title: "T", to: ["w"], text: "one more" });
    t.end("w");
    const before = t.sent.length;
    expect(t.call("lead", "update", { agent: "w", model: "claude-code/haiku" }).text).toMatch(/^Updated w: engine claude-code\/haiku: a new conversation/);
    const out = t.sent.slice(before);
    expect(out.map((m) => m.type)).toEqual(["cancel", "organize", "send"]);
    expect(out[1]).toMatchObject({ session: "OLD", archived: true });
    expect(out[2]).toMatchObject({ agent: "w", engine: "claude-code", model: "haiku", session_id: null, by: "board" });
    expect(out[2].text).toContain("Moved from antigravity/gemini-3.8-pro-high (conversation OLD)");
    // The old record comes inside the handoff: the brief it was given, its reply.
    expect(out[2].text).toContain("# Record of the old conversation");
    expect(out[2].text).toContain("do it");
    expect(out[2].text).toContain("did it");
    expect(out[2].text).toContain("## Its latest posts on the board");
    expect(out[2].text).toContain("the number is 472");
    // What came while it moved arrives in the next turn, in the new conversation.
    t.call("lead", "post", { channel: "work", title: "T", to: ["w"], text: "later" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "NEW" });
    t.end("w");
    expect(t.sent.at(-1)).toMatchObject({ type: "send", agent: "w", session_id: "NEW" });
    expect(t.sent.at(-1).text).toContain("later");
    expect(t.sent.at(-1).text).not.toContain("# Record of the old conversation");
  });

  it("a NO_REPLY the model ran on past is kept, and handed over, as a plain NO_REPLY (app-bugs#168)", () => {
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "work", brief_title: "T w", brief: "do it", model: "antigravity" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "OLD" });
    const runaway = "NO_REPLYCP\n<USER_REQUEST>\nNew posts for you on the board, w.\n" + "x".repeat(200_000);
    t.board.receive("mac", { type: "step", agent: "w", role: "assistant", text: runaway });
    t.board.receive("mac", { type: "step", agent: "w", role: "assistant", text: "NO_REPLY" });
    // One kept before steps were cleaned.
    (t.board as any).sql.exec("INSERT INTO steps (agent, step, role, tool, text, ts, key) VALUES ('w', 99, 'assistant', NULL, ?, 0, NULL)", runaway);
    const texts = (t.board as any).sql.exec("SELECT text FROM steps WHERE agent = 'w' AND role = 'assistant' AND step < 99").toArray().map((r: any) => r.text);
    expect(texts).toEqual(["NO_REPLY", "NO_REPLY"]);
    const record = t.board.transcript("w").text;
    expect(record).not.toContain("<USER_REQUEST>");
    expect(record).not.toContain("NO_REPLYCP");
    expect(record.length).toBeLessThan(20_000);
  });

  it("an engine move gives the new conversation the old mark and pin, and keeps telling the machine to archive the old one", () => {
    t.board.start({ name: "lead", text: "go", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "L1" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "T w", brief: "do it", pinned: true , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W1" });
    const pinnedAt = t.board.agent("w")!.pinned;
    t.call("lead", "update", { agent: "w", shape: "triangle", color: "#0099D4" });
    t.board.restyleConversation("W1", { face: "happy" });  // the app's Change Icon
    t.end("w");
    t.call("lead", "update", { agent: "w", model: "antigravity" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W2" });
    expect(t.sent.find((m) => m.type === "organize" && m.session === "W2" && "shape" in m))
      .toEqual({ type: "organize", session: "W2", shape: "triangle", color: "#0099D4", face: "happy", pinned: pinnedAt });
    // The machine's link had dropped: its next hello archives the old conversation again.
    const before = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [] });
    expect(t.sent.slice(before).filter((m) => m.type === "archived")).toEqual([{ type: "archived", sessions: ["W1"] }]);
    expect(t.sent.slice(before).some((m) => m.type === "organize" && m.session === "W2")).toBe(false);
  });

  it("every hello tells the machine which of its conversations stay archived: an archived agent's too (app-bugs#172)", () => {
    t.board.start({ name: "lead", text: "go", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W1" });
    t.end("w");
    t.call("lead", "update", { agent: "w", archive: true });
    expect(t.board.agent("w")!.archived).toBe(1);
    const before = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [] });
    expect(t.sent.slice(before).filter((m) => m.type === "archived")).toEqual([{ type: "archived", sessions: ["W1"] }]);
  });

  it("a retired conversation keeps the agent it belonged to, past the week of archive messages", () => {
    t.board.start({ name: "lead", text: "go", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W1" });
    t.end("w");
    t.call("lead", "update", { agent: "w", model: "antigravity" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W2" });
    expect(t.board.retiredByAgent()).toEqual({ w: ["W1"] });
    expect(t.board.list().find((a) => a.name === "w")).toMatchObject({ session_id: "W2", retired: ["W1"] });
    // A second move: the newest conversation it left is first.
    t.end("w");
    t.call("lead", "update", { agent: "w", model: "claude-code/haiku" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W3" });
    expect(t.board.retiredByAgent()).toEqual({ w: ["W2", "W1"] });
    // Past a week the mapping stays (an older message naming `conversation://W1` still has to resolve to @w and open
    // W3, app-bugs#114), and the machine is still told to keep both archived: a disk rebuilt from R2 brought such
    // conversations back unarchived (app-bugs#172).
    t.tick(8 * 86400_000);
    const before = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [] });
    expect(t.sent.slice(before).find((m) => m.type === "archived")?.sessions.sort()).toEqual(["W1", "W2"]);
    expect(t.board.retiredByAgent()).toEqual({ w: ["W2", "W1"] });
  });

  it("an older board gains the retired agent column and reads the moves back out of the record", () => {
    t.board.start({ name: "lead", text: "go", model: "claude-code" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W1" });
    t.end("w");
    t.call("lead", "update", { agent: "w", model: "antigravity" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W2" });
    // The database as it was before the column existed: the rows are there, the agent they belonged to is not.
    t.sql.exec("ALTER TABLE retired DROP COLUMN agent");
    expect(t.sql.exec("SELECT session FROM retired").toArray()).toEqual([{ session: "W1" }]);
    const again = new Board(t.sql, { connected: () => false, send: () => false, alarm: () => {} }, t.now);
    expect(again.retiredByAgent()).toEqual({ w: ["W1"] });
  });

  it("spawn always lands on the default cloud machine at ~/workspace, ignoring caller machine/cwd and any cwd arg", () => {
    t.online.add("cloud");
    t.board.receive("cloud", { type: "hello", home: "~", engines: t.engines, busy: [], default: true });
    // Existing legacy agent living on mac:~/Projects/infra.
    const legacy = t.board.adopt("mac", { session_id: "MAC-1", cwd: "~/Projects/infra", engine: "claude-code", model: "opus" }).name;
    // Spawning from the legacy mac agent (even with a stale cwd arg) lands on cloud:~.
    const res = t.call(legacy, "spawn", {
      repo: "none",
      id: "worker", name: "Worker", channel: "cloud-work", brief_title: "Run in cloud", brief: "do work",
      cwd: "mac:~/Projects/infra",
    });
    expect(res.isError).toBe(false);
    expect(res.text).toContain("Started @worker on cloud:~/workspace with claude-code/opus.");
    expect(t.board.agent("worker")).toMatchObject({ machine: "cloud", cwd: "~/workspace", engine: "claude-code", model: "opus" });
    expect(t.sent.filter((m) => m.type === "send" && m.agent === "worker").at(-1)).toMatchObject({ cwd: "~/workspace" });
    // Legacy agent keeps its own machine and cwd untouched.
    expect(t.board.agent(legacy)).toMatchObject({ machine: "mac", cwd: "~/Projects/infra" });

    // On-demand fallback hello for cloud keeps cloud as the default machine.
    t.board.receive("cloud", { type: "hello", home: "~", engines: t.engines, busy: [], default: false, on_demand: true });
    const res2 = t.call(legacy, "spawn", {
      repo: "none",
      id: "worker-2", name: "Worker 2", channel: "cloud-work", brief_title: "Fallback", brief: "still cloud",
    });
    expect(res2.isError).toBe(false);
    expect(t.board.agent("worker-2")).toMatchObject({ machine: "cloud", cwd: "~/workspace" });

    // Even an external caller spawns onto cloud:~.
    const ext = t.board.adopt("external", { engine: "agentix-cli", display_name: "CLI" }).name;
    t.call(ext, "read", { channel: "cloud-work" });
    const res3 = t.call(ext, "spawn", {
      repo: "none",
      id: "from-cli", name: "CLI Worker", channel: "cloud-work", brief_title: "From CLI", brief: "go", model: "antigravity",
    });
    expect(res3.isError).toBe(false);
    expect(t.board.agent("from-cli")).toMatchObject({ machine: "cloud", cwd: "~/workspace", engine: "antigravity" });
  });

  it("a conversation an agent moved away from never takes it back (app-bugs#155)", () => {
    const name = t.board.adopt("mac", { session_id: "OLD", cwd: "~/x", engine: "antigravity", model: "gemini-4-neon-medium" }).name;
    expect(t.call(name, "update", { model: "claude-code/opus" }).isError).toBe(false);
    expect(t.board.agent(name)).toMatchObject({ engine: "claude-code", session_id: null });
    expect(t.board.isRetired("OLD")).toBe(true);
    // A late call from the old conversation (a cron left running in the old engine process) asks for it by name.
    expect(() => t.board.adopt("mac", { name, session_id: "OLD", model: "gemini-4-neon-medium", engine: "antigravity" })).toThrow(/retired/);
    expect(() => t.board.adopt("mac", { session_id: "OLD", engine: "antigravity" })).toThrow(/retired/);
    expect(t.board.agent(name)).toMatchObject({ engine: "claude-code", model: "opus", session_id: null });
    // Nor does a conversation of another engine.
    t.board.adopt("mac", { name, session_id: "AGY", model: "gemini-4-neon-medium", engine: "antigravity-2" });
    expect(t.board.agent(name)).toMatchObject({ model: "opus", session_id: null });
    // Its own new conversation does, and then nothing else replaces it.
    t.board.adopt("mac", { name, session_id: "NEW", model: "opus", engine: "claude-code" });
    expect(t.board.agent(name)).toMatchObject({ session_id: "NEW" });
    t.board.adopt("mac", { name, session_id: "OTHER", model: "haiku", engine: "claude-code" });
    expect(t.board.agent(name)).toMatchObject({ session_id: "NEW", model: "opus" });
  });

  it("update ignores cwd and preserves legacy agents' original machine and cwd across cross-engine model switches", () => {
    t.online.add("cloud");
    t.board.receive("cloud", { type: "hello", home: "~", engines: t.engines, busy: [], default: true });
    const legacy = t.board.adopt("mac", { session_id: "MAC-OLD", cwd: "~/Projects/infra", engine: "claude-code", model: "opus" }).name;
    t.board.receive("mac", { type: "step", agent: legacy, role: "assistant", text: "legacy reply" });

    // Passing cwd alone does not trigger a move or change machine/cwd.
    const noMove = t.call(legacy, "update", { cwd: "cloud:~" });
    expect(noMove.isError).toBe(false);
    expect(noMove.text).toContain(`Nothing to change on ${legacy}.`);
    expect(t.board.agent(legacy)).toMatchObject({ machine: "mac", cwd: "~/Projects/infra", session_id: "MAC-OLD" });

    // Cross-engine model switch keeps original mac:~/Projects/infra while handing off to antigravity.
    const before = t.sent.length;
    const switched = t.call(legacy, "update", { model: "antigravity", cwd: "cloud:~" });
    expect(switched.isError).toBe(false);
    expect(switched.text).toMatch(new RegExp(`^Updated ${legacy}: engine antigravity/`));
    const out = t.sent.slice(before);
    expect(out.map((m) => m.type)).toEqual(["cancel", "organize", "send"]);
    expect(out[1]).toMatchObject({ session: "MAC-OLD", archived: true });
    expect(out[2]).toMatchObject({ agent: legacy, engine: "antigravity", cwd: "~/Projects/infra", session_id: null });
    expect(out[2].text).toContain("legacy reply");
    expect(t.board.agent(legacy)).toMatchObject({ machine: "mac", cwd: "~/Projects/infra", engine: "antigravity", session_id: null });

    // Existing legacy agent can still post, read_conversation, adopt, and archive normally.
    t.board.receive("mac", { type: "session", agent: legacy, session_id: "MAC-NEW" });
    t.board.receive("mac", { type: "turn_end", agent: legacy, turn: t.board.agent(legacy)!.turn, stop: "end_turn" });
    expect(t.call(legacy, "read_conversation", { agent: legacy }).text).toContain("legacy reply");
    expect(t.board.adopt("mac", { session_id: "MAC-NEW", cwd: "~/Projects/infra", engine: "antigravity" }).name).toBe(legacy);
    expect(t.call(legacy, "update", { archive: true }).isError).toBe(false);
  });
});

describe("mirror", () => {
  it("lists and pages conversations the way a runner does", async () => {
    const { Mirror } = await import("../src/mirror");
    const db = new DatabaseSync(":memory:");
    const sql = {
      exec(query: string, ...bindings: any[]) {
        if (!bindings.length && query.includes(";")) { db.exec(query); return { toArray: () => [] }; }
        const statement = db.prepare(query);
        const rows = /^\s*SELECT/i.test(query) ? statement.all(...bindings) : (statement.run(...bindings), []);
        return { toArray: () => rows as any[] };
      },
    };
    const mirror = new Mirror(sql);
    const items = [1, 2, 3, 4, 5].map((n) => ({ id: `s${n}`, ord: n * 4, kind: "agent", text: `t${n}` }));
    const push = (id: string, extra: object, summary: object) => mirror.push({
      machine: "mac", id, summary: { id, pinned: false, updated: 5, ...summary }, detail: { id, can_send: true }, archived: false, worker: false, stamp: "x", first: true, items, ...extra });
    expect(push("a", {}, { sort_at: 9 })).toEqual({ items: 5 });
    push("b", {}, { pinned: true });
    push("c", { archived: true }, {});
    push("d", { worker: true }, {});
    const list = mirror.list();
    expect(list.sessions.map((s: any) => s.id)).toEqual(["b", "a"]);
    expect(list.archived.map((s: any) => s.id)).toEqual(["c"]);
    expect(list.sections).toEqual([]);
    const last = mirror.page("a", 2, null)!;
    expect(last.session.items.map((i: any) => i.id)).toEqual(["s4", "s5"]);
    expect(last).toMatchObject({ has_older: true, oldest_id: "s4", session: { can_send: false } });
    expect(mirror.page("a", 80, "s4")!.session.items.map((i: any) => i.id)).toEqual(["s1", "s2", "s3"]);
    expect(mirror.page("a", null, "9")!.session.items.map((i: any) => i.id)).toEqual(["s1", "s2"]);
    expect(mirror.page("a", 2, "nope")!.session.items).toEqual([]);
    expect(mirror.page("zzz", 2, null)).toBeNull();
    push("a", { items: items.slice(0, 2) }, {});
    expect(mirror.page("a", null, null)!.session.items).toHaveLength(2);
    expect(mirror.manifest("mac").a).toBe("x");
  });

  it("a conversation that reaches the board by its id is adopted once", () => {
    const t = setup();
    const first = t.board.adopt("mac", { session_id: "C1", cwd: "~/x", engine: "antigravity", model: "gemini-3.8-flash-low" });
    const again = t.board.adopt("mac", { session_id: "C1", engine: "antigravity", model: "gemini-3.8-pro-high" });
    expect(again.name).toBe(first.name);
    expect(t.board.bySession("C1")).toMatchObject({ name: first.name, model: "gemini-3.8-pro-high", machine: "mac", cwd: "~/x" });
    const outside = t.board.adopt("external", { engine: "claude-ai" });
    expect(t.board.agent(outside.name)).toMatchObject({ machine: "external", engine: "claude-ai", session_id: null });
  });

  it("an outside client, which has no conversation, can be archived on the board", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { session_id: "L1", cwd: "~/x", engine: "antigravity", model: "m" });
    const cli = t.board.adopt("external", { engine: "agentix-cli" });
    const out = t.call(lead.name, "update", { agent: cli.name, archive: true });
    expect(out).toMatchObject({ isError: false, text: expect.stringContaining("archived") });
    expect(t.board.agent(cli.name)).toMatchObject({ archived: 1 });
    expect(t.call(lead.name, "agents").text).not.toContain(`@${cli.name}`);
  });

  it("an outside client is shown by its own name, not its random id", () => {
    const t = setup();
    const cli = t.board.adopt("external", { engine: "agentix-cli", display_name: "Work-Macbook CLI" });
    expect(t.board.agent(cli.name)).toMatchObject({ machine: "external", engine: "agentix-cli", display_name: "Work-Macbook CLI" });
  });

  it("a conversation started in the app is a top-level agent; its group is everyone started under it", () => {
    const t = setup();
    const made = t.board.adopt("mac", { cwd: "~/x", engine: "antigravity", model: "gemini-3.8-flash-low" });
    expect(made).toMatchObject({ name: expect.stringMatching(/^([bdfgklmnprstvz][aeiou]){2}[bdfgklmnprstvz]$/) });
    expect(t.sent).toHaveLength(0);
    const id = made.name;
    t.board.adopt("mac", { name: id, session_id: "S1", model: "gemini-3.8-flash-low" });
    t.call(id, "spawn", { id: "parser", name: "parser", channel: "parse", brief_title: "T parser", brief: "parse it" , repo: "none" });
    t.call("parser", "spawn", { id: "lexer", name: "lexer", channel: "lex", brief_title: "T lexer", brief: "lex it" , repo: "none" });
    expect(t.board.lead("lexer")).toBe(id);
    const shown = t.sent.filter((m) => m.type === "swarm").pop();
    expect(shown.members.map((m: any) => m.name)).toEqual(["parser", "lexer"]);
    // The conversation the user started takes its engine's title as its brief title, once; that starts no turn.
    t.board.receive("mac", { type: "title", session_id: "S1", title: "Waiting Around" });
    t.board.receive("mac", { type: "title", session_id: "S1", title: "Later" });
    expect(t.board.agent(id)).toMatchObject({ brief_title: "Waiting Around" });
    // A model the conversation moved to by itself (a refused turn retried on the fallback) becomes the agent's, so
    // its next turn does not switch it back; one the machine does not offer is ignored.
    t.board.adopt("mac", { name: id, session_id: "S1", model: "gemini-3.8-flash-low" });
    t.board.receive("mac", { type: "model", session_id: "S1", model: "gemini-3.8-pro-high" });
    expect(t.board.agent(id)).toMatchObject({ model: "gemini-3.8-pro-high" });
    t.board.receive("mac", { type: "model", session_id: "S1", model: "claude-opus-5" });
    expect(t.board.agent(id)).toMatchObject({ model: "gemini-3.8-pro-high" });
    t.call(id, "spawn", { id: "untitled", name: "untitled", channel: "parse", brief_title: "B", brief: "wait" , repo: "none" });
    // A spawn needs an id, a name, a brief title and a brief; a post a title.
    expect(t.call(id, "spawn", { id: "x", name: "x", channel: "parse", brief: "no title" , repo: "none" }).text).toMatch(/id, name, brief_title, channel and brief are required/);
    expect(t.call(id, "spawn", { id: "y", channel: "parse", brief_title: "B", brief: "no name" , repo: "none" }).text).toMatch(/id, name, brief_title, channel and brief are required/);
    expect(t.call(id, "post", { channel: "parse", text: "@parser hi" }).text).toMatch(/title and text are required/);
    // the user rearranges who sits under whom; nothing else moves.
    expect(t.call(id, "update", { under: "lexer" }).text).toMatch(/sits under it/);
    t.call("lexer", "update", { under: "" });
    expect(t.board.lead("lexer")).toBe("lexer");
    expect(t.sent.filter((m) => m.type === "swarm").pop().members.map((m: any) => m.name)).toEqual(["parser", "untitled"]);
    t.call("lexer", "update", { under: id });
    const last = t.sent.filter((m) => m.type === "swarm").pop();
    expect(last.members.map((m: any) => m.name)).toEqual(["parser", "lexer", "untitled"]);
    expect(last.posts.map((p: any) => p.text)).toEqual(["@parser parse it", "@lexer lex it", "@untitled wait"]);
  });

  it("a worker's pin reaches its lead's machine in the group, and archiving drops it", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "claude-code", model: "opus" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "opus" });
    t.call(lead, "spawn", { id: "far", name: "Far", channel: "x", brief_title: "F", brief: "f" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "far", session_id: "W1" });
    const pinOf = () => t.sent.filter((m) => m.type === "swarm").pop().members[0].pinned;
    expect(pinOf()).toBeUndefined();
    t.board.pinConversation("W1", 1796284099.5);  // the app's Pin, on its way to the worker's machine
    expect(pinOf()).toBe(1796284099.5);
    t.call(lead, "update", { agent: "far", pinned: true });  // pinned again: keeps its place
    expect(pinOf()).toBe(1796284099.5);
    t.board.pinConversation("W1", false);
    expect(pinOf()).toBeUndefined();
    t.call(lead, "update", { agent: "far", pinned: true });
    expect(pinOf()).toEqual(expect.any(Number));
    t.board.receive("mac", { type: "turn_end", agent: "far", turn: t.board.agent("far")!.turn });
    t.call(lead, "update", { agent: "far", archive: true });
    expect(t.board.agent("far")).toMatchObject({ archived: 1, pinned: 0 });
    expect(pinOf()).toBeUndefined();
  });

  it("a turn the user starts from the app: the agent is working, its steps are kept, posts wait for its end", () => {
    const t = setup();
    const id = t.board.adopt("mac", { cwd: "~/x", engine: "antigravity", model: "gemini-3.8-flash-low" }).name;
    t.board.adopt("mac", { name: id, session_id: "S1", model: "gemini-3.8-flash-low" });
    t.board.receive("mac", { type: "own_turn", session_id: "S1" });
    t.board.receive("mac", { type: "step", session_id: "S1", role: "user", text: "hello", key: "h-1" });
    t.board.receive("mac", { type: "step", session_id: "S1", role: "assistant", text: "hi", key: "h-2" });
    expect(t.board.state(t.board.agent(id)!)).toBe("working");
    t.board.say(id, "from the board");
    expect(t.sent.filter((m) => m.type === "send")).toHaveLength(0);
    // The runner dials again mid-turn: the turn is still its own.
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: ["S1"] });
    expect(t.board.state(t.board.agent(id)!)).toBe("working");
    t.board.receive("mac", { type: "own_end", session_id: "S1" });
    expect(t.sent.filter((m) => m.type === "send").map((m) => m.text)).toEqual(["from the board"]);
    expect(t.board.conversation(id, 0).map((s: any) => s.text).slice(0, 2)).toEqual(["hello", "hi"]);
    // During a turn started here, the same reports change nothing.
    t.board.receive("mac", { type: "own_turn", session_id: "S1" });
    t.board.receive("mac", { type: "own_end", session_id: "S1" });
    expect(t.board.state(t.board.agent(id)!)).toBe("working");
  });

  it("a lead's group goes to its machine as the app's swarm: members, posts", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/x", model: "antigravity" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S1" });
    t.call("lead", "spawn", { id: "parser", name: "parser", channel: "parse", brief_title: "T parser", brief: "parse it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "parser", session_id: "S2" });
    t.call("lead", "update", { agent: "parser", name: "Parser" });
    t.call("parser", "post", { channel: "parse", title: "解析完成", to: ["lead"], text: "parsed" });
    expect(t.call("lead", "read", { channel: "parse" }).text).toContain("\n## #2 解析完成\nFrom parser to lead, ");
    const shown = t.sent.filter((m) => m.type === "swarm").pop();
    expect(shown.session).toBe("S1");
    expect(shown.members).toEqual([{ name: "parser", display_name: "Parser", brief_title: "T parser", session: "S2", model: "gemini-3.8-pro-high" }]);
    expect(shown.posts.map((p: any) => [p.agent, p.title, p.text])).toEqual([["lead", "T parser", "@parser parse it"], ["parser", "解析完成", "@lead parsed"]]);
  });

  it("an agent's progress goes to its machine, and one step can change on its own", () => {
    const t = setup();
    t.board.start({ name: "solo", text: "go", cwd: "mac:~/x", model: "antigravity" });
    t.board.receive("mac", { type: "session", agent: "solo", session_id: "S1" });
    const set = t.call("solo", "progress", { groups: [{ title: "Ship", steps: [
      { id: "synth", title: "Make samples", status: "working", involved: ["@a", "b"], count: { current: 3, total: 10, unit: "个样本" }, progress: 0.5 },
      { title: "Report", indent: 1, eta: "2026-11-30T14:30+08:00", path: "out/report.md" },
    ] }] });
    expect(set.isError).toBe(false);
    expect(set.text).toContain("3/10 个样本");
    let shown = t.sent.filter((m) => m.type === "progress").pop();
    expect(shown.session).toBe("S1");
    const [synth, report] = shown.progress.groups[0].steps;
    expect([synth.id, synth.status, synth.involved, synth.count, synth.progress]).toEqual(["synth", "working", ["a", "b"], { current: 3, total: 10, unit: "个样本" }, undefined]);
    expect([report.id, report.status, report.indent, report.eta, report.path]).toEqual(["2", "pending", 1, Date.parse("2026-11-30T14:30+08:00") / 1000, "out/report.md"]);

    expect(t.call("solo", "progress_step", { step: "synth", count: { current: 7, total: 10 } }).text).toContain("7/10");
    expect(t.call("solo", "progress_step", { step: "2", status: "working", progress: 0.25 }).isError).toBe(false);
    shown = t.sent.filter((m) => m.type === "progress").pop();
    expect(shown.progress.groups[0].steps.map((s: any) => [s.status, s.count?.current, s.progress, s.eta, s.path])).toEqual([
      ["working", 7, undefined, undefined, undefined], ["working", undefined, 0.25, undefined, "out/report.md"],
    ]);
    expect(t.call("solo", "progress_step", { step: "nope", status: "completed" }).text).toContain("the ids are synth, 2");
    expect(t.call("solo", "progress", { groups: [{ steps: [{ title: "x", status: "done" }] }] }).isError).toBe(true);
  });

  it("archiving an idle worker shows it archived; archiving a working one waits for its turn to end", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "antigravity", model: "gemini-3.8-flash-low" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "gemini-3.8-flash-low" });
    t.call(lead, "spawn", { id: "monitor", name: "monitor", channel: "x", brief_title: "M", brief: "watch" , repo: "none" });
    t.board.adopt("mac", { name: "monitor", session_id: "W1", model: "gemini-3.8-flash-low" });
    // Still in its first turn: archive from the app defers without cancelling.
    expect(t.board.archiveConversation("W1", true)).toBe("pending");
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0, archive_pending: 1, working: 1 });
    expect(t.sent.some((m) => m.type === "cancel")).toBe(false);
    // Once the turn finishes naturally, it archives and unpins.
    t.end("monitor");
    expect(t.board.agent("monitor")).toMatchObject({ archived: 1, archive_pending: 0, working: 0 });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", archived: true, pinned: false });
    expect(t.sent.filter((m) => m.type === "swarm").pop().members.map((m: any) => m.archived)).toEqual([true]);
    t.board.archiveConversation("W1", false);
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0 });
    t.board.archiveConversation("C", true);
    expect(t.board.agent(lead)).toMatchObject({ archived: 0 });
  });
  it("an archived worker is woken by a post or by the user, and comes back out of the archive", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "L1" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "T w", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W1" });
    t.end("w");
    expect(t.call("lead", "update", { agent: "w", archive: true }).text).toContain("archived");
    expect(t.board.agent("w")).toMatchObject({ archived: 1 });
    const before = t.sent.length;
    expect(t.call("lead", "post", { channel: "work", title: "Again", to: ["w"], text: "one more" }).text).toContain("w was idle and is woken now");
    const out = t.sent.slice(before);
    expect(out.find((m) => m.type === "organize")).toEqual({ type: "organize", session: "W1", archived: false });
    expect(out.find((m) => m.type === "send")).toMatchObject({ agent: "w", session_id: "W1" });
    expect(out.find((m) => m.type === "send").text).toContain("one more");
    expect(t.board.agent("w")).toMatchObject({ archived: 0 });
    expect(t.sent.filter((m) => m.type === "swarm").pop().members.map((m: any) => m.archived)).toEqual([undefined]);
    t.end("w");
    // Archived from the app, then the user writes to it there: the board takes it back too.
    t.board.archiveConversation("W1", true);
    t.board.receive("mac", { type: "own_start", session_id: "W1" });
    expect(t.board.agent("w")).toMatchObject({ archived: 0, working: 2 });
    t.board.receive("mac", { type: "own_end", session_id: "W1" });
    // A message the user sends through the board does the same.
    t.board.archiveConversation("W1", true);
    t.board.say("w", "hello again");
    expect(t.board.agent("w")).toMatchObject({ archived: 0, working: 1 });
  });
  it("a rename names the agent's conversation in the app at once, and a new conversation gets the name too", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "claude-code", model: "opus" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "opus" });
    t.call(lead, "update", { name: "Personal" });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "C", title: "Personal" });
    t.call(lead, "update", { name: "" });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "C", title: "" });
    t.call(lead, "spawn", { id: "parser", name: "Parser", channel: "x", brief_title: "P", brief: "parse" , repo: "none" });
    expect(t.sent.filter((m) => m.type === "organize")).toHaveLength(2);
    t.board.receive("mac", { type: "session", agent: "parser", session_id: "W1" });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", title: "Parser" });
  });
  it("spawn pinned pins the new agent once its conversation exists; unpinned by default", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "claude-code", model: "opus" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "opus" });
    expect(t.call(lead, "spawn", { id: "a", name: "A", channel: "x", brief_title: "A", brief: "a", pinned: true , repo: "none" }).text).toContain("Pinned");
    expect(t.sent.some((m) => m.type === "organize" && "pinned" in m)).toBe(false);
    t.board.receive("mac", { type: "session", agent: "a", session_id: "W1" });
    expect(t.sent.find((m) => m.type === "organize" && "pinned" in m)).toMatchObject({ session: "W1", pinned: expect.any(Number) });
    t.call(lead, "spawn", { id: "b", name: "B", channel: "y", brief_title: "B", brief: "b", pinned: true , repo: "none" });
    t.board.adopt("mac", { name: "b", session_id: "W2", model: "opus" });
    t.call(lead, "spawn", { id: "c", name: "C", channel: "z", brief_title: "C", brief: "c" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "c", session_id: "W3" });
    t.board.receive("mac", { type: "session", agent: "a", session_id: "W1" });
    expect(t.sent.filter((m) => m.type === "organize" && "pinned" in m).map((m) => m.session)).toEqual(["W1", "W2"]);
  });
  it("update archive archives an idle worker immediately, defers a working one, and cancels pending archive on new work", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "antigravity", model: "gemini-3.8-flash-low" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "gemini-3.8-flash-low" });
    t.call(lead, "spawn", { id: "monitor", name: "monitor", channel: "x", brief_title: "M", brief: "watch" , repo: "none" });
    t.board.adopt("mac", { name: "monitor", session_id: "W1", model: "gemini-3.8-flash-low" });
    // Working: update(archive=true) defers, does not cancel, shows in agents, and refuses pin while pending.
    expect(t.call(lead, "update", { agent: "monitor", archive: true }).text).toContain("will archive when its current turn ends");
    expect(t.sent.some((m) => m.type === "cancel")).toBe(false);
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0, archive_pending: 1, working: 1 });
    expect(t.call(lead, "agents").text).toContain("archiving when turn ends");
    expect(t.call(lead, "update", { agent: "monitor", pinned: true }).isError).toBe(true);
    expect(t.call(lead, "update", { agent: "monitor", archive: true }).text).toContain("already waiting for its turn to end");
    // A new post arriving before turn_end wakes it for the next turn and cancels the pending archive.
    t.call(lead, "post", { channel: "x", title: "More", to: ["monitor"], text: "keep going" });
    t.end("monitor");
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0, archive_pending: 0, working: 1 });
    // Pending archive survives an undelivered retry and takes effect once the retried turn completes.
    expect(t.call(lead, "update", { agent: "monitor", archive: true }).text).toContain("will archive when its current turn ends");
    t.board.receive("mac", { type: "turn_end", agent: "monitor", turn: t.board.agent("monitor")!.turn, stop: "error", error: "reset", undelivered: true });
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0, archive_pending: 1, working: 0 });
    t.tick(5_000);
    t.board.due();
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0, archive_pending: 1, working: 1 });
    t.end("monitor");
    expect(t.board.agent("monitor")).toMatchObject({ archived: 1, archive_pending: 0, working: 0 });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", archived: true, pinned: false });
    expect(t.call(lead, "update", { agent: "monitor", archive: true }).text).toContain("archive: it already was");
    expect(t.call(lead, "update", { agent: "monitor", archive: false }).text).toContain("brought back from the archive");
    expect(t.board.agent("monitor")).toMatchObject({ archived: 0 });
    // Idle worker archives immediately.
    expect(t.call(lead, "update", { agent: "monitor", archive: true }).text).toContain("archived: the app lists it under Archived");
    expect(t.board.agent("monitor")).toMatchObject({ archived: 1, archive_pending: 0 });
    // Top-level idle archives immediately; top-level working defers until own_end.
    expect(t.call(lead, "update", { archive: true }).text).toContain("archived in the app");
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "C", archived: true, pinned: false });
    expect(t.board.agent(lead)).toMatchObject({ archived: 0 });
    t.board.receive("mac", { type: "own_turn", session_id: "C" });
    const before = t.sent.length;
    expect(t.call(lead, "update", { archive: true }).text).toContain("will archive in the app when its current turn ends");
    expect(t.sent.slice(before).some((m) => m.type === "organize")).toBe(false);
    t.board.receive("mac", { type: "own_end", session_id: "C" });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "C", archived: true, pinned: false });
  });
  it("archiving unpins an agent, unarchiving does not re-pin it, and archived agents cannot be pinned", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "claude-code", model: "opus" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "opus" });
    t.call(lead, "spawn", { id: "w", name: "Worker", channel: "x", brief_title: "W", brief: "work", pinned: true , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "W1" });
    t.end("w");
    // Archiving sends pinned: false along with archived: true.
    expect(t.call(lead, "update", { agent: "w", archive: true }).isError).toBe(false);
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", archived: true, pinned: false });
    // Cannot pin an archived worker, nor archive + pin in one call.
    expect(t.call(lead, "update", { agent: "w", pinned: true }).isError).toBe(true);
    expect(t.call(lead, "update", { agent: "w", archive: true, pinned: true }).isError).toBe(true);
    expect(t.call(lead, "update", { archive: true, pinned: true }).isError).toBe(true);
    // Unarchiving (directly or by waking with a post) does NOT restore pin.
    expect(t.call(lead, "update", { agent: "w", archive: false }).isError).toBe(false);
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", archived: false });
    expect(t.call(lead, "update", { agent: "w", archive: true }).isError).toBe(false);
    t.call(lead, "post", { channel: "x", title: "Wake", to: ["w"], text: "back" });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", archived: false });
    t.end("w");
    // Explicitly unarchiving and pinning in one call works in a single organize message.
    expect(t.call(lead, "update", { agent: "w", archive: true }).isError).toBe(false);
    expect(t.call(lead, "update", { agent: "w", archive: false, pinned: true }).isError).toBe(false);
    expect(t.sent.filter((m) => m.type === "organize").pop()).toMatchObject({ session: "W1", archived: false, pinned: expect.any(Number) });
    // Archiving a freshly spawned pinned worker before its session arrives defers archive and clears pin_pending.
    t.call(lead, "spawn", { id: "early", name: "Early", channel: "x", brief_title: "E", brief: "work", pinned: true , repo: "none" });
    expect(t.call(lead, "update", { agent: "early", archive: true }).isError).toBe(false);
    const before = t.sent.length;
    t.board.receive("mac", { type: "session", agent: "early", session_id: "W2" });
    expect(t.sent.slice(before).some((m) => m.type === "organize" && "pinned" in m)).toBe(false);
    expect(t.board.agent("early")).toMatchObject({ archived: 0, archive_pending: 1 });
    t.end("early");
    expect(t.board.agent("early")).toMatchObject({ archived: 1, archive_pending: 0 });
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W2", archived: true, pinned: false });
  });
  it("update sets the section and mark of an agent's conversation, as the app's menu does", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "antigravity", model: "gemini-3.8-flash-low" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "gemini-3.8-flash-low" });
    const last = () => t.sent.filter((m) => m.type === "organize").pop();
    expect(t.call(lead, "update", { section: "Work", shape: "Cloud", face: "happy", color: "blue" }).text).toContain("in section Work");
    expect(last()).toEqual({ type: "organize", session: "C", section: "Work", shape: "nuage", face: "heureux", color: "#0099D4" });
    t.call(lead, "update", { section: "", shape: "galet", color: "#5e6ad2", face: "" });
    expect(last()).toEqual({ type: "organize", session: "C", section: "", shape: "galet", face: "", color: "#5E6AD2" });
    expect(t.call(lead, "update", { shape: "star" }).isError).toBe(true);
    expect(t.call(lead, "update", { color: "beige" }).isError).toBe(true);
    t.call(lead, "spawn", { id: "monitor", name: "monitor", channel: "x", brief_title: "M", brief: "watch" , repo: "none" });
    t.board.adopt("mac", { name: "monitor", session_id: "W1", model: "gemini-3.8-flash-low" });
    expect(t.call(lead, "update", { agent: "monitor", section: "Work" }).isError).toBe(true);
    expect(t.call(lead, "update", { agent: "monitor", color: "red" }).text).toContain("color #E63329");
  });
  it("update pinned pins an agent's conversation on its machine, as the app's Pin does", () => {
    const t = setup();
    const lead = t.board.adopt("mac", { cwd: "~", engine: "antigravity", model: "gemini-3.8-flash-low" }).name;
    t.board.adopt("mac", { name: lead, session_id: "C", model: "gemini-3.8-flash-low" });
    t.call(lead, "spawn", { id: "monitor", name: "monitor", channel: "x", brief_title: "M", brief: "watch" , repo: "none" });
    expect(t.call(lead, "update", { agent: "monitor", pinned: true }).isError).toBe(true);
    t.board.adopt("mac", { name: "monitor", session_id: "W1", model: "gemini-3.8-flash-low" });
    expect(t.call(lead, "update", { agent: "monitor", pinned: true }).text).toContain("pinned under its lead in the chat list (the user is notified when it finishes a turn)");
    const pin = t.sent.filter((m) => m.type === "organize").pop();
    expect(pin).toMatchObject({ session: "W1" });
    expect(pin.pinned).toBeGreaterThan(0);
    expect(t.call(lead, "update", { pinned: true }).text).toContain("pinned in the chat list");
    expect(t.sent.filter((m) => m.type === "organize").pop()).toMatchObject({ session: "C" });
    expect(t.call(lead, "update", { agent: "monitor", pinned: false }).text).toContain("unpinned (it no longer notifies the user)");
    expect(t.sent.filter((m) => m.type === "organize").pop()).toEqual({ type: "organize", session: "W1", pinned: false });
  });
  it("any agent argument takes its id, its name or its conversation id; agents lists the whole board", () => {
    const t = setup();
    t.board.start({ name: "assistant", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "assistant", session_id: "aaaa1111-0000-4000-8000-000000000001" });
    const iris = t.board.adopt("mac", { cwd: "~", engine: "antigravity", model: "gemini-3.8-flash-low", session_id: "b9d3b66a-1234-4000-8000-00000000abcd" }).name;
    t.call(iris, "update", { name: "Iris" });
    // Iris sees assistant although it is in another group, with its conversation id.
    const listed = t.call(iris, "agents").text;
    expect(listed).toMatch(/^## Your group\n\n- @\w+ \(Iris, you\): idle\.\n  mac:~, antigravity\/gemini-3\.8-flash-low, conversation b9d3b66a-1234-4000-8000-00000000abcd\n\n## Other agents\n\n- @assistant: \w+\.\n/);
    // Its conversation id, a prefix of it, or a name all find the agent, and the result says where it now sits.
    expect(t.call(iris, "update", { under: "aaaa1111-0000-4000-8000-000000000001" }).text).toMatch(new RegExp(`^Updated ${iris}: now under assistant \\(was top level\\)\\.\\n\\n- @${iris} \\(Iris, you\\): idle, under assistant\\.`));
    expect(t.call("assistant", "read_conversation", { agent: "b9d3b66a" }).text).toMatch(new RegExp(`^# ${iris}\\n`));
    expect(t.call("assistant", "read_conversation", { agent: "iris" }).text).toMatch(new RegExp(`^# ${iris}\\n`));
    expect(t.call("assistant", "read_conversation", { agent: "b9d3" }).isError).toBe(true);
    // Posts addressed by name or conversation id reach the agent under its id.
    t.call("assistant", "spawn", { id: "helper", name: "helper", channel: "help", brief_title: "H", brief: "help" , repo: "none" });
    const posted = t.call("helper", "post", { channel: "help", title: "Done", text: "ok", to: ["aaaa1111-0000-4000-8000-000000000001"] }).text;
    expect(posted).toMatch(/^Posted help#2\. @assistant /);
    expect(t.call("assistant", "read", { channel: "help", seqs: "2" }).text).toContain("From helper to assistant,");
    expect(t.call("assistant", "update", { agent: "nobody" }).text).toContain(`${iris} (Iris)`);
  });
  it("board wakes remind about NO_REPLY, standing instructions fit under 4000 chars, and to: ['user'] is removed", () => {
    const t = setup();
    const doc = instructions({ name: "lead", parent: null });
    expect(doc.length).toBeLessThan(4000);
    expect(doc).toContain("NO_REPLY");
    expect(doc).toContain("unfinished");
    expect(doc).not.toContain("post to user");

    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/haiku" });
    t.call("lead", "spawn", { id: "w", name: "w", channel: "files", brief_title: "T", brief: "work" , repo: "none" });
    t.end("lead");
    t.end("w");

    // `user` is no longer treated as a special push recipient.
    const toUser = t.call("w", "post", { channel: "files", title: "Ping", to: ["user"], text: "hi" }).text;
    expect(toUser).toContain("is not an agent on the board");
    expect(toUser).not.toContain("push notification");

    // Post from another agent wakes with NO_REPLY reminder and preserves runner wake prefix.
    t.call("w", "post", { channel: "files", title: "Status", to: ["lead"], text: "still running" });
    const wakeOther = t.sent.filter((m) => m.type === "send" && m.agent === "lead").pop();
    expect(wakeOther.text).toMatch(/^New posts for you on the board, lead\..*end with only NO_REPLY\./);
    t.end("lead");

    // Scheduled self-wake includes scheduled wake-up framing + NO_REPLY reminder and keeps wake prefix.
    const at = new Date(1_800_000_000_000 + 60_000).toISOString();
    t.call("lead", "post", { channel: "files", title: "Check", to: ["lead"], text: "check status", at });
    t.tick(60_000);
    t.board.due();
    const wakeSelf = t.sent.filter((m) => m.type === "send" && m.agent === "lead").pop();
    expect(wakeSelf.text).toMatch(/^New posts for you on the board, lead \(scheduled wake-up\)\..*end with only NO_REPLY\./);
  });

  it("unaddressed channel posts wake only watchers waiting on that channel", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/haiku" });
    t.call("lead", "spawn", { id: "bug-watch", name: "Bug Watch", channel: "bugs", brief_title: "Watch bugs", brief: "watch" , repo: "none" });
    t.end("lead");
    t.end("bug-watch");

    // First post creates app-bugs with no recipients: nobody is woken.
    const first = t.board.post("agentix", "app-bugs", "App bug：first", "details 1", []);
    expect(first.seq).toBe(1);
    expect(first.to).toBeUndefined();
    expect(t.sent.filter((m) => m.type === "send" && m.agent === "lead").length).toBe(1);
    expect(t.sent.filter((m) => m.type === "send" && m.agent === "bug-watch").length).toBe(1);

    // Watcher subscribes with wait(channel="app-bugs", since=1); second unaddressed post wakes only the watcher.
    expect(t.call("bug-watch", "wait", { channel: "app-bugs", since: 1 }).isError).toBe(false);
    const second = t.board.post("agentix", "app-bugs", "App bug：second", "details 2", []);
    expect(second.seq).toBe(2);
    expect(t.sent.filter((m) => m.type === "send" && m.agent === "lead").length).toBe(1);
    const wakes = t.sent.filter((m) => m.type === "send" && m.agent === "bug-watch");
    expect(wakes.length).toBe(2);
    expect(wakes[1].text).toContain("app-bugs#2");
    expect(wakes[1].text).toContain("details 2");
  });

  it("names carries each agent's earliest scheduled wake and clears it when due or archived", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/haiku" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.call("lead", "spawn", { id: "mon", name: "Monitor", channel: "ops", brief_title: "Watch", brief: "watch" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "mon", session_id: "S-MON" });
    t.end("lead");
    t.end("mon");

    const lastNames = () => t.named.at(-1);
    const atLater = new Date(1_800_000_000_000 + 300_000).toISOString();
    const atEarlier = new Date(1_800_000_000_000 + 120_000).toISOString();
    t.call("mon", "post", { channel: "ops", title: "Check later", to: ["mon"], text: "check", at: atLater });
    expect(lastNames().agents.mon.wake).toBe(Math.round((1_800_000_000_000 + 300_000) / 1000));
    t.call("mon", "post", { channel: "ops", title: "Check sooner", to: ["mon"], text: "check", at: atEarlier });
    expect(lastNames().agents.mon.wake).toBe(Math.round((1_800_000_000_000 + 120_000) / 1000));

    // When the earlier wake fires, names updates to the remaining later wake.
    t.tick(120_000);
    t.board.due();
    expect(lastNames().agents.mon.wake).toBe(Math.round((1_800_000_000_000 + 300_000) / 1000));
    t.end("mon");

    // Archiving the sender drops its pending wake from names.
    t.call("lead", "update", { agent: "mon", archive: true });
    expect(lastNames().agents.mon.wake).toBeUndefined();
  });

  it("first send of a spawned worker carries swarm ownership, title and pin so it never flashes in Recent", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~/w", model: "claude-code/haiku" });
    const leadSend = t.sent.find((m) => m.type === "send" && m.agent === "lead");
    expect(leadSend).toMatchObject({ worker: false, swarm: null, pinned: false });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.end("lead");

    // Unpinned worker under lead
    t.call("lead", "spawn", { id: "bg-job", name: "后台任务", channel: "bg", brief_title: "Run bg", brief: "do it" , repo: "none" });
    const bgSend = t.sent.find((m) => m.type === "send" && m.agent === "bg-job");
    expect(bgSend).toMatchObject({ worker: true, swarm: "S-LEAD", title: "后台任务", pinned: false });
    t.board.receive("mac", { type: "session", agent: "bg-job", session_id: "S-BG" });
    t.end("bg-job");

    // Pinned worker under lead
    t.call("lead", "spawn", { id: "pin-job", name: "置顶任务", channel: "pin", brief_title: "Pinned", brief: "do it", pinned: true , repo: "none" });
    const pinSend = t.sent.find((m) => m.type === "send" && m.agent === "pin-job");
    expect(pinSend).toMatchObject({ worker: true, swarm: "S-LEAD", title: "置顶任务", pinned: true });
    t.board.receive("mac", { type: "session", agent: "pin-job", session_id: "S-PIN" });
    t.end("pin-job");

    // Grandchild spawned by a worker still points to the root lead's session_id
    t.call("bg-job", "spawn", { id: "sub-job", name: "子任务", channel: "sub", brief_title: "Sub", brief: "do sub" , repo: "none" });
    const subSend = t.sent.find((m) => m.type === "send" && m.agent === "sub-job");
    expect(subSend).toMatchObject({ worker: true, swarm: "S-LEAD", title: "子任务", pinned: false });
    t.board.receive("mac", { type: "session", agent: "sub-job", session_id: "S-SUB" });

    // workerSessions includes every worker and excludes top-level leads
    const workers = t.board.workerSessions();
    expect(workers.has("S-BG")).toBe(true);
    expect(workers.has("S-PIN")).toBe(true);
    expect(workers.has("S-SUB")).toBe(true);
    expect(workers.has("S-LEAD")).toBe(false);
  });
});

describe("auto-resume on restart", () => {
  it("hello() auto-resumes both working=1 board turns and working=2 app chats, without duplicating on reconnect", () => {
    const t = setup();
    // Board worker (working=1) with an existing session
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "Do work", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "S-W" });
    t.end("lead");

    // Pure top-level chat started in the app (adopted, working=2)
    const { name: chat } = t.board.adopt("mac", { session_id: "S-CHAT", cwd: "~", engine: "antigravity", model: "gemini-3.8-pro-high" });
    t.board.receive("mac", { type: "own_turn", session_id: "S-CHAT" });
    expect(t.board.agent("w")!.working).toBe(1);
    expect(t.board.agent(chat)!.working).toBe(2);

    const before = t.sent.length;
    // Machine restarted: runner reconnects with busy=[], own=[]
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    const resumed = t.sent.slice(before).filter((m) => m.type === "send");
    expect(resumed.map((m) => m.agent).sort()).toEqual([chat, "w"].sort());
    for (const msg of resumed) {
      expect(msg.by).toBe("runner");
      expect(msg.text).toMatch(/^\[agentix\] /);
      expect(msg.text).toContain("避免重复发帖或重复执行对外操作");
      expect(msg.text).toContain("第 1/2 次");
    }
    expect(t.board.agent("w")!.working).toBe(1);
    expect(t.board.agent(chat)!.working).toBe(1);

    // A subsequent network reconnect while both are genuinely busy must NOT trigger a second resume.
    const afterFirst = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: ["w", chat], own: [] });
    expect(t.sent.slice(afterFirst).filter((m) => m.type === "send")).toEqual([]);
  });

  it("runner-only restart with surviving engine host switches working=1 to working=2 instead of false-resuming", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    expect(t.board.agent("lead")!.working).toBe(1);

    const before = t.sent.length;
    // Runner restarted without killing agyhost: link reports S-LEAD in `own` (not `busy`).
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: ["S-LEAD"] });
    expect(t.sent.slice(before).filter((m) => m.type === "send")).toEqual([]);
    expect(t.board.agent("lead")!.working).toBe(2);

    // When the surviving turn finishes, own_end cleanly releases it to idle.
    t.board.receive("mac", { type: "own_end", session_id: "S-LEAD", stop: "end_turn", error: null });
    expect(t.board.agent("lead")!.working).toBe(0);
  });

  it("agy restarted auto-resumes both working=1 (turn_end) and working=2 (own_end), while other errors do not", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "Do work", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "S-W" });
    t.end("lead");

    // working=1 hits agy restarted -> auto-resumes, does NOT notify lead
    const b1 = t.sent.length;
    t.end("w", "error", "agy restarted");
    const sends1 = t.sent.slice(b1).filter((m) => m.type === "send");
    expect(sends1).toHaveLength(1);
    expect(sends1[0]).toMatchObject({ agent: "w", session_id: "S-W", by: "runner" });
    expect(sends1[0].text).toContain("引擎进程（agy/Claude）重启");
    expect(t.board.agent("lead")!.working).toBe(0);

    // Non-restart error still notifies lead and does NOT auto-resume
    const b2 = t.sent.length;
    t.end("w", "error", "rate limit exceeded");
    const sends2 = t.sent.slice(b2).filter((m) => m.type === "send");
    expect(sends2.map((m) => m.agent)).toEqual(["lead"]);
    expect(t.board.agent("w")!.working).toBe(0);
    t.end("lead");

    // working=2 (app chat) hits agy restarted via own_end -> auto-resumes
    const { name: chat } = t.board.adopt("mac", { session_id: "S-CHAT", cwd: "~", engine: "antigravity", model: "gemini-3.8-pro-high" });
    t.board.receive("mac", { type: "own_turn", session_id: "S-CHAT" });
    const b3 = t.sent.length;
    t.board.receive("mac", { type: "own_end", session_id: "S-CHAT", stop: "error", error: "agy restarted" });
    const sends3 = t.sent.slice(b3).filter((m) => m.type === "send");
    expect(sends3).toHaveLength(1);
    expect(sends3[0]).toMatchObject({ agent: chat, session_id: "S-CHAT", by: "runner" });
    expect(sends3[0].text).toContain("引擎进程（agy/Claude）重启");
  });

  it("caps auto-resume at 2 times per 30-minute rolling window (persisted in SQLite), surfaces error and notifies parent", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "Do work", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "S-W" });
    t.end("lead");

    // 1st restart -> auto-resume 1/2
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    expect(t.board.agent("w")!.working).toBe(1);
    expect(t.sent.filter((m) => m.type === "send" && m.agent === "w").at(-1).text).toContain("1/2");

    // Simulate swarmd DO restart (new Board instance on same SQLite DB) before 2nd restart
    let clock = t.now();
    const sent2: any[] = [];
    const board2 = new Board(t.sql, {
      connected: (m) => t.online.has(m),
      send: (m, msg: any) => t.online.has(m) && (sent2.push(msg), true),
    }, () => (clock += 1000));

    // 2nd restart (5 min later) -> auto-resume 2/2
    clock += 5 * 60_000;
    board2.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    expect(board2.agent("w")!.working).toBe(1);
    expect(sent2.filter((m) => m.type === "send" && m.agent === "w").at(-1).text).toContain("2/2");

    // 3rd restart (another 5 min later, within 30 min window) -> CAP HIT: stops auto-resuming, sends visible error & notifies parent
    clock += 5 * 60_000;
    const beforeCap = sent2.length;
    board2.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    const afterCap = sent2.slice(beforeCap);
    expect(board2.agent("w")!.working).toBe(0);
    expect(afterCap.filter((m) => m.type === "send" && m.agent === "w")).toEqual([]);
    // Visible error sent to runner for in-chat display
    const errMsg = afterCap.find((m) => m.type === "error" && m.session === "S-W");
    expect(errMsg).toBeDefined();
    expect(errMsg.text).toContain("已停止自动续跑");
    // Visible system step recorded in steps
    const steps = board2.conversation("w", 1);
    expect(steps.at(-1)!.role).toBe("system");
    expect(steps.at(-1)!.text).toContain("已停止自动续跑");
    // Parent notified on the board
    const leadWake = afterCap.find((m) => m.type === "send" && m.agent === "lead");
    expect(leadWake).toBeDefined();
    expect(leadWake.text).toContain("已达到自动续跑上限");

    // Once >30 minutes pass since the first resume, budget opens up again
    board2.receive("mac", { type: "turn_end", agent: "lead", turn: board2.agent("lead")!.turn, stop: "end_turn" });
    clock += 31 * 60_000;
    board2.call(board2.agent("lead")!, "post", { channel: "work", title: "Retry", to: ["w"], text: "try again" });
    expect(board2.agent("w")!.working).toBe(1);
    const beforeRefresh = sent2.length;
    board2.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    const afterRefresh = sent2.slice(beforeRefresh).filter((m) => m.type === "send" && m.agent === "w");
    expect(afterRefresh).toHaveLength(1);
    expect(afterRefresh[0].text).toContain("1/2");
  });

  it("never auto-resumes a manually stopped turn (update stop, app cancel, or cancel-before-own_turn race)", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.call("lead", "spawn", { id: "w", name: "Worker", channel: "work", brief_title: "Work", brief: "do it" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "S-W" });
    t.end("lead");

    // 1) Board update(stop=true) followed immediately by runner restart -> must NOT auto-resume
    t.call("lead", "update", { agent: "w", stop: true });
    const b1 = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    expect(t.board.agent("w")!.working).toBe(0);
    expect(t.sent.slice(b1).filter((m) => m.type === "send" && m.agent === "w")).toEqual([]);

    // 2) App Stop (markStopped) on working=2 followed by agy restarted -> must NOT auto-resume
    const { name: chat } = t.board.adopt("mac", { session_id: "S-CHAT", cwd: "~", engine: "antigravity", model: "gemini-3.8-pro-high" });
    t.board.receive("mac", { type: "own_turn", session_id: "S-CHAT" });
    t.board.markStopped("S-CHAT");
    const b2 = t.sent.length;
    t.board.receive("mac", { type: "own_end", session_id: "S-CHAT", stop: "error", error: "agy restarted" });
    expect(t.board.agent(chat)!.working).toBe(0);
    expect(t.sent.slice(b2).filter((m) => m.type === "send" && m.agent === chat)).toEqual([]);

    // 3) Race: App Stop arrives BEFORE delayed own_turn, then runner restarts -> must NOT auto-resume
    t.board.markStopped("S-CHAT");
    t.tick(1000);
    t.board.receive("mac", { type: "own_turn", session_id: "S-CHAT" });
    expect(t.board.agent(chat)!.working).toBe(2);
    const b3 = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    expect(t.board.agent(chat)!.working).toBe(0);
    expect(t.sent.slice(b3).filter((m) => m.type === "send" && m.agent === chat)).toEqual([]);

    // 4) Next user message clears stop flag -> subsequent genuine restart DOES auto-resume
    t.board.cancelPendingArchive("S-CHAT");
    t.board.receive("mac", { type: "own_turn", session_id: "S-CHAT" });
    const b4 = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    expect(t.board.agent(chat)!.working).toBe(1);
    expect(t.sent.slice(b4).filter((m) => m.type === "send" && m.agent === chat)).toHaveLength(1);
  });

  it("retries initial turn when interrupted before session_id is created, within the same cap", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.end("lead");
    t.call("lead", "spawn", { id: "fresh", name: "Fresh", channel: "init", brief_title: "Start", brief: "hello fresh" , repo: "none" });
    expect(t.board.agent("fresh")!.session_id).toBeNull();
    expect(t.board.agent("fresh")!.working).toBe(1);

    // Runner dies before reporting session_id -> hello() restores taken and resends brief
    const b1 = t.sent.length;
    t.board.receive("mac", { type: "hello", home: "~", engines: t.engines, busy: [], own: [] });
    const retry1 = t.sent.slice(b1).filter((m) => m.type === "send" && m.agent === "fresh");
    expect(retry1).toHaveLength(1);
    expect(retry1[0].text).toContain("hello fresh");
    expect(retry1[0].session_id).toBeNull();
  });

  it("isolates step keys across engine moves for both session-scoped and legacy unscoped runners", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", cwd: "mac:~", model: "claude-code" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "OLD-SID" });
    // Old conversation records steps with both a pre-upgrade unscoped key (inserted directly) and scoped keys.
    t.board.step("lead", "user", null, "old user prompt", "h-s1");
    t.board.receive("mac", { type: "step", agent: "lead", role: "assistant", text: "old reply v1", key: "h-OLD-SID:s2a" });
    // Same-session update with the same key still deduplicates in place.
    t.board.receive("mac", { type: "step", agent: "lead", role: "assistant", text: "old reply v2", key: "h-OLD-SID:s2a" });
    t.board.receive("mac", { type: "step", agent: "lead", role: "tool", tool: "Bash", text: "old tool", key: "c1" });
    t.end("lead");

    const beforeMove = t.board.conversation("lead", 1);
    const oldUserStep = beforeMove.find((s) => s.text === "old user prompt")!.step;
    const oldReplyStep = beforeMove.find((s) => s.text === "old reply v2")!.step;
    const oldToolStep = beforeMove.find((s) => s.text === "old tool")!.step;

    // Move to antigravity -> new conversation starts with local item ids from s0/s1 again.
    expect(t.call("lead", "update", { model: "antigravity" }).isError).toBe(false);
    // Even BEFORE the new session_id arrives, an unscoped legacy key or custom key must never overwrite pre-move history.
    t.board.receive("mac", { type: "step", agent: "lead", role: "tool", tool: "Bash", text: "new tool pre-session", key: "c1" });
    t.board.receive("mac", { type: "step", agent: "lead", role: "tool", tool: "Bash", text: "new tool pre-session updated", key: "c1" });

    // New session_id arrives; test both new scoped keys (h-NEW-SID:...) and legacy unscoped keys (h-s1 / h-s2a).
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "NEW-SID" });
    t.board.receive("mac", { type: "step", agent: "lead", role: "user", text: "new user prompt (legacy key)", key: "h-s1" });
    t.board.receive("mac", { type: "step", agent: "lead", role: "user", text: "new user prompt (updated via scoped key)", key: "h-NEW-SID:s1" });
    t.board.receive("mac", { type: "step", agent: "lead", role: "assistant", text: "new reply v1", key: "h-NEW-SID:s2a" });
    t.board.receive("mac", { type: "step", agent: "lead", role: "assistant", text: "new reply v2", key: "h-s2a" });
    t.end("lead");

    const allSteps = t.board.conversation("lead", 1);
    // Old history is completely untouched.
    expect(allSteps.find((s) => s.step === oldUserStep)?.text).toBe("old user prompt");
    expect(allSteps.find((s) => s.step === oldReplyStep)?.text).toBe("old reply v2");
    expect(allSteps.find((s) => s.step === oldToolStep)?.text).toBe("old tool");

    // New steps were appended at the tail (not overwriting old steps) and deduplicated in place within NEW-SID.
    expect(allSteps.filter((s) => s.text.includes("new tool pre-session"))).toHaveLength(1);
    expect(allSteps.filter((s) => s.text.includes("new user prompt"))).toHaveLength(1);
    expect(allSteps.filter((s) => s.text.includes("new reply"))).toHaveLength(1);
    const tail = allSteps.slice(-3).map((s) => s.text);
    expect(tail).toEqual([
      "new tool pre-session updated",
      "new user prompt (updated via scoped key)",
      "new reply v2",
    ]);

    // read_conversation shows the new tail steps cleanly.
    const rc = t.call("lead", "read_conversation", { agent: "lead" }).text;
    expect(rc).toContain("new user prompt (updated via scoped key)");
    expect(rc).toContain("new reply v2");
  });

  it("normalizes legacy h-<id> keys with session_id so non-move session switches also stay isolated", () => {
    const t = setup();
    const { name } = t.board.adopt("mac", { session_id: "S1", cwd: "~", engine: "antigravity", model: "gemini-3.8-pro-high" });
    t.board.receive("mac", { type: "step", session_id: "S1", role: "assistant", text: "from S1", key: "h-s1" });
    t.board.receive("mac", { type: "step", session_id: "S1", role: "assistant", text: "from S1 updated", key: "h-s1" });
    // Switch session_id without a move: the runner reports a new conversation for the agent.
    t.board.receive("mac", { type: "session", agent: name, session_id: "S2" });
    t.board.receive("mac", { type: "step", session_id: "S2", role: "assistant", text: "from S2", key: "h-s1" });

    const steps = t.board.conversation(name, 1);
    expect(steps.map((s) => s.text)).toEqual(["from S1 updated", "from S2"]);
  });

  it("exposes subscribe (replacing wait) and read(from) in TOOLS schema", () => {
    const byName = Object.fromEntries(TOOLS.map((tool) => [tool.name, tool]));
    expect(byName.subscribe).toBeDefined();
    expect(byName.wait).toBeUndefined();
    expect(Object.keys(byName.subscribe.inputSchema.properties)).toEqual(["channel", "from", "since", "once", "remove"]);
    expect(byName.read.inputSchema.properties).toHaveProperty("from");
    expect(instructions({ name: "lead", parent: null })).toContain("subscribe");
    expect(instructions({ name: "lead", parent: null })).toContain("user");
  });

  it("records the user <-> worker messages in the worker channel and wakes subscribers on from=user", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "start project", model: "claude-code/opus" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.call("lead", "spawn", { id: "worker", name: "Worker", channel: "design", brief_title: "Design", brief: "draft spec" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "worker", session_id: "S-W" });
    // Coordinator subscribes to the user in the worker's task channel (idempotent).
    expect(t.call("lead", "subscribe", { channel: "design", from: "user" }).text).toBe("Subscribed to design (from user). Matching posts will wake you.");
    expect(t.call("lead", "subscribe", { channel: "design", from: "user" }).text).toBe("Already subscribed to design (from user).");
    expect(t.call("lead", "subscribe").text).toBe("Active subscriptions:\n- design (from user)");
    expect(t.call("lead", "agents").text).toContain("subscribed to design (from user)");
    t.end("lead");
    // Worker finishes initial brief with a visible reply to the user -> recorded as from worker to user, does NOT wake lead.
    const beforeReply = t.sent.length;
    t.board.receive("mac", { type: "step", agent: "worker", role: "assistant", text: "方案 1 还是方案 2？" });
    t.end("worker");
    expect(t.sent.filter((m) => m.type === "send").slice(beforeReply)).toEqual([]);
    const afterReply = t.call("lead", "read", { channel: "design" }).text;
    expect(afterReply).toContain("## #2\nFrom worker to user,");
    expect(afterReply).toContain("方案 1 还是方案 2？");

    // the user speaks directly to worker in the app (own_turn) -> recorded as from user to worker, wakes lead immediately (never re-wakes worker!).
    const sendsBefore = t.sent.filter((m) => m.type === "send").length;
    t.board.receive("mac", { type: "own_turn", session_id: "S-W" });
    t.board.receive("mac", { type: "step", session_id: "S-W", role: "user", text: "选方案 1，顺手改中文", key: "h-S-W:u1" });
    // Key update for the same user step must not record a duplicate post.
    t.board.receive("mac", { type: "step", session_id: "S-W", role: "user", text: "选方案 1，顺手改中文", key: "h-S-W:u1" });
    const sendsAfterUser = t.sent.filter((m) => m.type === "send");
    expect(sendsAfterUser).toHaveLength(sendsBefore + 1);
    expect(sendsAfterUser.at(-1)).toMatchObject({ agent: "lead" });
    expect(sendsAfterUser.at(-1).text).toContain("## design#3\nFrom user to worker,");
    expect(sendsAfterUser.at(-1).text).toContain("选方案 1，顺手改中文");

    // Lead finishes silently with NO_REPLY -> must NOT be recorded in channel.
    t.board.receive("mac", { type: "step", agent: "lead", role: "assistant", text: "NO_REPLY" });
    t.end("lead");
    expect(t.call("lead", "read", { channel: "lead" }).text).not.toContain("NO_REPLY");

    // Worker finishes own_turn with a visible reply -> does not re-deliver the user's message to worker, does not wake lead.
    t.board.receive("mac", { type: "step", session_id: "S-W", role: "assistant", text: "明白，已改成方案 1。" });
    t.board.receive("mac", { type: "own_end", session_id: "S-W", stop: "end_turn" });
    expect(t.sent.filter((m) => m.type === "send")).toHaveLength(sendsBefore + 1);

    // Filtered read(from="user") returns only the user's messages in the channel.
    const onlyUser = t.call("lead", "read", { channel: "design", from: "user" }).text;
    expect(onlyUser).toContain("选方案 1，顺手改中文");
    expect(onlyUser).not.toContain("draft spec");
    expect(onlyUser).not.toContain("方案 1 还是方案 2？");

    // Persistent subscription wakes lead a second time when the user speaks again.
    t.board.receive("mac", { type: "own_turn", session_id: "S-W" });
    t.board.receive("mac", { type: "step", session_id: "S-W", role: "user", text: "再补一条单测", key: "h-S-W:u2" });
    expect(t.sent.filter((m) => m.type === "send")).toHaveLength(sendsBefore + 2);
    expect(t.sent.filter((m) => m.type === "send").at(-1).text).toContain("再补一条单测");
    t.end("lead");

    // Channels page API hides user by default and includes user when requested.
    const defaultChannels = t.board.channels(24);
    expect(defaultChannels.channels.map((c: any) => c.name)).toEqual(["design"]);
    expect(defaultChannels.channels[0].posts).toBe(1);
    expect(t.board.feed("design", 0, 0, 0, false)).toHaveLength(1);
    const withUser = t.board.channels(24, true);
    expect(withUser.channels.map((c: any) => c.name).sort()).toEqual(["design", "lead"]);
    expect(withUser.links.some((l: any) => l.a === "user" || l.b === "user")).toBe(true);
    expect(t.board.feed("design", 0, 0, 0, true).length).toBeGreaterThanOrEqual(4);
  });

  it("never double-wakes an agent on the user's direct message in its own conversation even if subscribed to user", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "hi", model: "claude-code/opus" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    expect(t.call("lead", "subscribe", { channel: "lead", from: "user" }).isError).toBe(false);
    t.end("lead");
    const sendsBefore = t.sent.filter((m) => m.type === "send").length;
    t.board.receive("mac", { type: "own_turn", session_id: "S-LEAD" });
    t.board.receive("mac", { type: "step", session_id: "S-LEAD", role: "user", text: "直接跟你说", key: "h-S-LEAD:u1" });
    t.board.receive("mac", { type: "own_end", session_id: "S-LEAD", stop: "end_turn" });
    expect(t.sent.filter((m) => m.type === "send")).toHaveLength(sendsBefore);
  });

  it("supports once subscriptions, remove, archive cleanup, undelivered restore, loop breaker, and archived worker channel switch", () => {
    const t = setup();
    t.board.start({ name: "a", text: "go", model: "claude-code/opus" });
    t.board.start({ name: "b", text: "go", model: "claude-code/opus" });
    t.call("a", "spawn", { id: "w", name: "W", channel: "ch1", brief_title: "T", brief: "start" , repo: "none" });
    t.board.receive("mac", { type: "session", agent: "w", session_id: "S-W" });
    t.end("a");
    t.end("b");
    t.end("w");

    // One-shot subscription wakes once and is removed; undelivered restores it.
    expect(t.call("b", "subscribe", { channel: "ch1", once: true }).text).toContain("wakes you once");
    const before = t.sent.filter((m) => m.type === "send").length;
    const postRes = t.call("a", "post", { channel: "ch1", title: "Ping", text: "hello subs" });
    expect(postRes.text).toContain("Subscribers woken: @b.");
    expect(t.sent.filter((m) => m.type === "send")).toHaveLength(before + 1);
    // Simulate undelivered error -> retries and delivers again.
    t.board.receive("mac", { type: "turn_end", agent: "b", turn: t.board.agent("b")!.turn, stop: "error", error: "reset", undelivered: true });
    t.tick(5_000);
    t.board.due();
    expect(t.sent.filter((m) => m.type === "send")).toHaveLength(before + 2);
    t.end("b");
    expect(t.call("b", "subscribe").text).toBe("No active subscriptions.");

    // Loop breaker unsubscribes agent-to-agent subscription after 8 wakes in 5 minutes.
    t.call("b", "subscribe", { channel: "ch1", from: "a" });
    let lastNotice = "";
    for (let i = 0; i < 8; i++) {
      t.call("a", "post", { channel: "ch1", title: `Msg ${i}`, text: `ping ${i}` });
      lastNotice = t.sent.filter((m) => m.type === "send" && m.agent === "b").at(-1).text;
      t.end("b");
    }
    expect(lastNotice).toContain("Unsubscribed from ch1 (from a)");
    expect(t.call("b", "subscribe").text).toBe("No active subscriptions.");

    // Remove and archive cleanup.
    t.call("w", "subscribe", { channel: "ch1", from: "a" });
    expect(t.call("w", "subscribe", { channel: "ch1", remove: true }).text).toBe("Unsubscribed from ch1.");
    t.call("w", "subscribe", { channel: "ch1", from: "a" });
    t.call("a", "update", { agent: "w", archive: true });
    expect(t.call("w", "subscribe").text).toBe("No active subscriptions.");

    // Reusing archived worker in ch2 updates its channel for future the user chats.
    t.call("a", "spawn", { id: "v", name: "V", channel: "ch2", brief_title: "T2", brief: "init ch2" , repo: "none" });
    t.end("v");
    t.call("a", "post", { channel: "ch2", title: "Reuse", to: ["w"], text: "take over ch2" });
    t.end("w");
    expect(t.board.agent("w")!.channel).toBe("ch2");
    t.board.receive("mac", { type: "own_turn", session_id: "S-W" });
    t.board.receive("mac", { type: "step", session_id: "S-W", role: "user", text: "在 ch2 里说话", key: "h-S-W:ch2" });
    expect(t.call("a", "read", { channel: "ch2", from: "user" }).text).toContain("在 ch2 里说话");
  });

  it("handles >105 channels in show() and >105 step ids in read_conversation() within DO SQLite's 100-variable limit", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", model: "claude-code/opus" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    for (let i = 1; i <= 120; i++) {
      const res = t.call("lead", "spawn", { id: `w${i}`, name: `W${i}`, channel: `ch-${i}`, brief_title: `T${i}`, brief: `work ${i}`, repo: "none" });
      expect(res.isError).toBe(false);
    }
    const postRes = t.call("w120", "post", { channel: "ch-120", title: "Done", to: ["lead"], text: "finished 120" });
    expect(postRes.isError).toBe(false);
    const swarmMsg = t.sent.filter((m) => m.type === "swarm" && m.name === "lead").at(-1);
    expect(swarmMsg.members).toHaveLength(120);
    expect(swarmMsg.posts.some((p: any) => p.text.includes("finished 120"))).toBe(true);

    // >105 step ids in read_conversation(steps=...) must also stay under the 100-variable limit.
    for (let i = 1; i <= 120; i++) {
      t.board.receive("mac", { type: "step", agent: "lead", role: "tool", tool: "Bash", text: `step-body-${i}` });
    }
    const allSteps = t.board.conversation("lead", 1).map((s) => Number(s.step));
    expect(allSteps.length).toBeGreaterThan(105);
    const full = t.call("lead", "read_conversation", { agent: "lead", steps: allSteps });
    expect(full.isError).toBe(false);
    expect(full.text).toContain("step-body-1");
    expect(full.text).toContain("step-body-120");
  });

  it("supports adminSetCwd, adminMove, adminArchiveBatch, and normalizes legacy ~/Projects on adopt", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", model: "claude-code/opus" });
    t.board.receive("mac", { type: "session", agent: "lead", session_id: "S-LEAD" });
    t.end("lead");

    // adminSetCwd preserves session_id in place.
    const updated = t.board.adminSetCwd("lead", "~/workspace");
    expect(updated.cwd).toBe("~/workspace");
    expect(updated.session_id).toBe("S-LEAD");

    // adminMove hands off to another machine/cwd/model and archives old session.
    t.board.receive("cloud", { type: "hello", engines: { "antigravity-2": { models: ["gemini-4-neon-high"], default: "gemini-4-neon-high" } } });
    const moved = t.board.adminMove("lead", { machine: "cloud", cwd: "~/workspace", model: "antigravity-2/gemini-4-neon-high" });
    expect(moved.machine).toBe("cloud");
    expect(moved.cwd).toBe("~/workspace");
    expect(moved.engine).toBe("antigravity-2");
    expect(moved.session_id).toBeNull();
    expect(t.sent.some((m) => m.type === "organize" && m.session === "S-LEAD" && m.archived === true)).toBe(true);

    // adminArchiveBatch archives offline/stale agents cleanly without needing their machine online.
    const offline = t.board.adopt("cloud-box", { session_id: "S-GCE", cwd: "~/scratch", engine: "claude-code", model: "haiku" });
    const res = t.board.adminArchiveBatch([offline.name, "nonexistent"]);
    expect(res.archived).toEqual([offline.name]);
    expect(res.skipped).toEqual(["nonexistent"]);
    expect(t.board.agent(offline.name)!.archived).toBe(1);
  });

  it("enforces spawn repo selection, opens per-worker worktree cwd, and inherits repo for sub-workers", () => {
    const t = setup();
    t.board.start({ name: "lead", text: "go", model: "claude-code/opus" });
    expect(t.board.agent("lead")!.cwd).toBe("~/workspace");
    expect(t.board.agent("lead")!.repo).toBe("");

    // Top-level spawn without repo is refused and lists available repos + none.
    const missing = t.call("lead", "spawn", { id: "feat", name: "Feat", channel: "feat", brief_title: "Work", brief: "do it" });
    expect(missing.isError).toBe(true);
    expect(missing.text).toContain("infra, app-repo, none");

    // Unknown repo is refused.
    const unknown = t.call("lead", "spawn", { id: "feat", name: "Feat", channel: "feat", brief_title: "Work", brief: "do it", repo: "bogus" });
    expect(unknown.isError).toBe(true);
    expect(unknown.text).toContain("unknown repo");

    // Concrete repo sets ~/worktrees/<id>/<repo> and sends repo to runner.
    const ok = t.call("lead", "spawn", { id: "feat", name: "Feat", channel: "feat", brief_title: "Work", brief: "do it", repo: "infra" });
    expect(ok.isError).toBe(false);
    expect(ok.text).toContain("mac:~/worktrees/feat/infra");
    expect(t.board.agent("feat")!.cwd).toBe("~/worktrees/feat/infra");
    expect(t.board.agent("feat")!.repo).toBe("infra");
    expect(t.sent.at(-1)).toMatchObject({ type: "send", agent: "feat", cwd: "~/worktrees/feat/infra", repo: "infra" });

    // Id collision uses the deduplicated id in the worktree path.
    const dup = t.call("lead", "spawn", { id: "feat", name: "Feat 2", channel: "feat", brief_title: "Work 2", brief: "do more", repo: "infra" });
    expect(dup.isError).toBe(false);
    expect(t.board.agent("feat-2")!.cwd).toBe("~/worktrees/feat-2/infra");

    // Worker with repo inherits repo when spawning a sub-worker without repo.
    const inherited = t.call("feat", "spawn", { id: "sub-a", name: "Sub A", channel: "sub-a", brief_title: "Sub", brief: "help" });
    expect(inherited.isError).toBe(false);
    expect(t.board.agent("sub-a")!.repo).toBe("infra");
    expect(t.board.agent("sub-a")!.cwd).toBe("~/worktrees/sub-a/infra");

    // Worker with repo can override to another repo or "none".
    const other = t.call("feat", "spawn", { id: "sub-b", name: "Sub B", channel: "sub-b", brief_title: "Sub B", brief: "other", repo: "app-repo" });
    expect(other.isError).toBe(false);
    expect(t.board.agent("sub-b")!.repo).toBe("app-repo");
    expect(t.board.agent("sub-b")!.cwd).toBe("~/worktrees/sub-b/app-repo");

    const none = t.call("feat", "spawn", { id: "sub-c", name: "Sub C", channel: "sub-c", brief_title: "Sub C", brief: "discuss", repo: "none" });
    expect(none.isError).toBe(false);
    expect(t.board.agent("sub-c")!.repo).toBe("");
    expect(t.board.agent("sub-c")!.cwd).toBe("~/workspace");
    expect(t.sent.at(-1).repo).toBeUndefined();

    // Non-repo worker spawning a child must specify repo explicitly.
    const nonRepoChild = t.call("sub-c", "spawn", { id: "sub-d", name: "Sub D", channel: "sub-d", brief_title: "Sub D", brief: "x" });
    expect(nonRepoChild.isError).toBe(true);

    // agents tool lists configured repos + none.
    const list = t.call("lead", "agents").text;
    expect(list).toContain("## Repos (repo)");
    expect(list).toContain("- infra");
    expect(list).toContain("- app-repo");
    expect(list).toContain("- none (no repo, ~/workspace)");
  });
});
