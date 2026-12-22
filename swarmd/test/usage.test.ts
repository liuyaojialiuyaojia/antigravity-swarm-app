import { describe, expect, it } from "vitest";
import { mergeAgents, mergeUsage, USAGE_STALE_MAX_MS, type StoredUsage } from "../src/usage";

describe("mergeUsage", () => {
  it("preserves plan from previous snapshot when a setup-token runner succeeds with plan: null", () => {
    const prev: StoredUsage = {
      at: 1000,
      accounts: {
        "claude:a@example.com": {
          savedAt: 1000,
          account: {
            name: "Claude 1",
            plan: "Max 5x",
            limits: [{ id: "weekly_all", title: "Week", remaining: 0.8, key: true }],
            note: "a@example.com",
          },
        },
      },
    };
    const { payload } = mergeUsage(
      [[
        "cloud",
        {
          accounts: [
            { name: "Claude 1", plan: null, limits: [{ id: "weekly_all", title: "Week", remaining: 0.72, key: true }], note: "a@example.com" },
          ],
        },
      ]],
      prev,
      2000,
    );
    expect(payload.accounts).toHaveLength(1);
    expect(payload.accounts[0]).toMatchObject({ name: "Claude 1", plan: "Max 5x" });
    expect(payload.accounts[0].limits[0].remaining).toBe(0.72);
  });

  it("keeps 401 auth errors honest instead of masking them with stale data", () => {
    const prev: StoredUsage = {
      at: 1000,
      accounts: {
        "claude:b@example.com": {
          savedAt: 1000,
          account: {
            name: "Claude 2",
            plan: "Max 20x",
            limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, key: true }],
            note: "b@example.com",
          },
        },
      },
    };
    const { payload } = mergeUsage(
      [[
        "mac",
        {
          accounts: [
            { name: "Claude 2", plan: "Max 20x", limits: [], note: "b@example.com", error: "Claude usage answered 401" },
          ],
        },
      ]],
      prev,
      2000,
    );
    expect(payload.accounts[0].error).toBe("Claude usage answered 401");
    expect(payload.accounts[0].limits).toEqual([]);
  });

  it("expires persisted snapshots older than 24 hours", () => {
    const prev: StoredUsage = {
      at: 1000,
      accounts: {
        "claude:b@example.com": {
          savedAt: 1000,
          account: {
            name: "Claude 2",
            plan: "Max 20x",
            limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, key: true }],
            note: "b@example.com",
          },
        },
      },
    };
    const { payload } = mergeUsage(
      [[
        "cloud",
        {
          accounts: [
            { name: "Antigravity 1", kind: "antigravity", email: "one@example.com", plan: "Google AI Ultra", limits: [{ id: "g", title: "Gemini, Week", remaining: 0.5, key: true }], note: "" },
          ],
        },
      ]],
      prev,
      1000 + USAGE_STALE_MAX_MS + 1,
    );
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity 1"]);
  });
});

describe("Claude quota access denied", () => {
  const ok = {
    kind: "claude", slot: "claude-code", name: "Claude", account_id: "claude:default",
    email: "a@example.com", plan: "Max 20x",
    limits: [{ id: "weekly_all", title: "Week", remaining: 0.9, key: true }],
  };
  const other = { ...ok, account_id: "claude:work" };
  const failed = { ...ok, email: "", error: "Claude usage answered 403", limits: [] };
  const denied = { ...failed, account_id: other.account_id };
  const first = mergeUsage([["mac", { accounts: [ok] }], ["server", { accounts: [other] }]], undefined, 0);

  it("replaces both machines' anonymous 403s and the last good snapshot with one status", () => {
    const poll = (previous: StoredUsage, now: number) =>
      mergeUsage([["server", { accounts: [denied] }], ["mac", { accounts: [failed] }]], previous, now);
    const one = poll(first.stored, 1000);
    const two = poll(one.stored, 2000);
    for (const { payload, stored } of [one, two]) {
      expect(payload.accounts).toHaveLength(1);
      expect(payload.accounts[0]).toMatchObject({ error: expect.stringContaining("403"), plan: null, limits: [] });
      expect(payload.accounts[0].stale).toBeFalsy();
      expect(stored.accounts["claude:a@example.com"].account.limits).toEqual([]);
      expect(mergeUsage([], stored, 3000).payload.accounts).toEqual([]);
    }
    const restored = mergeUsage([["mac", { accounts: [ok] }]], two.stored, 4000);
    expect(restored.payload.accounts).toEqual([ok]);
    expect(restored.stored.accounts["claude:a@example.com"].denied).toBeUndefined();
  });

  it("prefers a fresh answer to a denial but never a stale allowance", () => {
    for (const stale of [false, true]) {
      const { payload } = mergeUsage([
        ["server", { accounts: [denied] }], ["mac", { accounts: [{ ...ok, stale }] }],
      ], first.stored, 1000);
      expect(payload.accounts).toHaveLength(1);
      expect(payload.accounts[0].limits).toEqual(stale ? [] : ok.limits);
    }
  });

  it("keeps different logins in the same slot on different machines separate", () => {
    const b = { ...ok, email: "b@example.com" };
    const before = mergeUsage([["mac", { accounts: [ok] }], ["server", { accounts: [b] }]], undefined, 0);
    const after = mergeUsage([["server", { accounts: [failed] }], ["mac", { accounts: [ok] }]], before.stored, 1000);
    expect(after.payload.accounts).toHaveLength(2);
    expect(after.payload.accounts).toContainEqual(ok);
    expect(after.stored.accounts["claude:b@example.com"].denied).toBe(true);
    const switched = mergeUsage([["mac", { accounts: [{ ...failed, email: b.email }] }]], first.stored, 1000);
    expect(switched.payload.accounts).toHaveLength(2);
    expect(switched.payload.accounts).toContainEqual({ ...ok, stale: true });
  });

  it("does not attribute a new machine or another slot to the old account", () => {
    for (const [machine, slot] of [["new", ok.slot], ["mac", "claude-code-2"]]) {
      const { payload } = mergeUsage([[machine, { accounts: [{ ...failed, slot }] }]], first.stored, 1000);
      expect(payload.accounts).toHaveLength(2);
      expect(payload.accounts).toContainEqual({ ...ok, stale: true });
    }
  });

  it("collapses anonymous 403s on the same default slot across machines even after snapshots expire", () => {
    const { payload } = mergeUsage(
      [["mac", { accounts: [failed] }], ["server", { accounts: [denied] }]],
      undefined,
      1000,
    );
    expect(payload.accounts).toHaveLength(1);
    expect(payload.accounts[0]).toMatchObject({ error: expect.stringContaining("403"), plan: null, limits: [] });
  });

  it("resolves a machine's anonymous Antigravity timeout via its prior slot snapshot without adding a red tile", () => {
    const macAgy = {
      name: "Antigravity", kind: "antigravity", slot: "antigravity", account_id: "agy:default",
      email: "user@example.com", plan: "Google AI Ultra",
      limits: [{ id: "gemini-weekly", title: "Gemini, Week", remaining: 0.64, key: true }],
      note: "user@example.com",
    };
    const srvAgy = { ...macAgy, account_id: "agy:antigravity", plan: null };
    const seeded = mergeUsage([["mac", { accounts: [macAgy] }], ["server", { accounts: [srvAgy] }]], undefined, 0);
    const srvTimeout = {
      name: "Antigravity", kind: "antigravity", slot: "antigravity", account_id: "agy:antigravity",
      email: "", plan: null, limits: [], note: "", error: "agy usage timed out",
    };
    // Both answer: Mac's healthy tile wins cleanly (no duplicate red tile).
    const both = mergeUsage([["server", { accounts: [srvTimeout] }], ["mac", { accounts: [macAgy] }]], seeded.stored, 1000);
    expect(both.payload.accounts).toHaveLength(1);
    expect(both.payload.accounts[0].email).toBe("user@example.com");
    expect(both.payload.accounts[0].error).toBeUndefined();
    // Only server answers with timeout: falls back to stale snapshot instead of red error tile.
    const onlySrv = mergeUsage([["server", { accounts: [srvTimeout] }]], seeded.stored, 2000);
    expect(onlySrv.payload.accounts).toHaveLength(1);
    expect(onlySrv.payload.accounts[0]).toMatchObject({ email: "user@example.com", stale: true });
    expect(onlySrv.payload.accounts[0].error).toBeUndefined();
  });
});

describe("mergeUsage with two Antigravity accounts", () => {
  const limit = (remaining: number) => [{ id: "gemini-weekly", title: "Gemini, Week", remaining, key: true }];
  const ultra = {
    name: "Antigravity 1", kind: "antigravity", email: "one@example.com", plan: "Google AI Ultra",
    limits: limit(0.24), note: "one@example.com · Gemini 4 Neon",
  };
  const pro = {
    name: "Antigravity 2", kind: "antigravity", email: "two@example.com", plan: "Google AI Pro",
    limits: limit(1), note: "two@example.com · Gemini 4 Neon",
  };

  const named = { ...ultra, account_id: "agy:one", limits: [
    { ...limit(0.24)[0], reset: 1000 },
    { id: "gemini-5h", title: "Gemini, 5 Hours", key: false, remaining: 0.45, reset: 500 },
  ] };
  const fallback = { ...named, name: "Antigravity", email: "", account_id: "agy:default", note: "",
    limits: named.limits.map(l => ({ ...l, remaining: l.remaining + 0.01 })) };

  it("shows the configured identity for matching live and sleeping defaults, in either order", () => {
    for (const email of ["", named.email]) {
      const single = { ...fallback, email };
      const first = mergeUsage([["a", { accounts: [single] }], ["b", { accounts: [named, pro] }]], undefined);
      expect(first.payload.accounts).toEqual([named, pro]);
      const asleep = mergeUsage([["b", { accounts: [named, pro] }]], first.stored);
      expect(asleep.payload.accounts).toEqual([named, pro]);
    }
    const old = mergeUsage([["a", { accounts: [{ ...fallback, account_id: undefined }] }]], undefined);
    expect(mergeUsage([["b", { accounts: [named] }]], old.stored).payload.accounts).toEqual([named]);
    const prev = mergeUsage([["b", { accounts: [named] }]], undefined);
    const live = mergeUsage([["a", { accounts: [fallback] }]], prev.stored);
    expect(live.payload.accounts).toEqual([{ ...named, limits: fallback.limits }]);
  });

  it("keeps distinct, ambiguous and incomplete matches visible", () => {
    for (const other of [
      { ...fallback, email: pro.email },
      { ...fallback, account_id: "agy:other" },
      { ...fallback, plan: "Pro" },
      { ...fallback, limits: limit(0.24) },
      { ...fallback, limits: [fallback.limits[0], { ...fallback.limits[1], reset: 501 }] },
      { ...fallback, limits: [], error: "unavailable" },
    ]) {
      expect(mergeUsage([["a", { accounts: [other] }], ["b", { accounts: [named] }]], undefined).payload.accounts).toHaveLength(2);
    }
    const second = { ...named, email: pro.email, name: pro.name };
    expect(mergeUsage([["a", { accounts: [fallback] }], ["b", { accounts: [named, second] }]], undefined).payload.accounts).toHaveLength(3);
    expect(mergeUsage([["a", { accounts: [fallback, named] }]], undefined).payload.accounts).toHaveLength(2);
  });

  it("keeps each Google account its own section instead of folding them into one", () => {
    const { payload, stored } = mergeUsage([["cloud", { accounts: [ultra, pro] }]], undefined, 1000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity 1", "Antigravity 2"]);
    expect(payload.accounts.map((a) => a.plan)).toEqual(["Google AI Ultra", "Google AI Pro"]);
    expect(payload.accounts[0].limits[0].remaining).toBe(0.24);
    expect(payload.accounts[1].limits[0].remaining).toBe(1);
    expect(Object.keys(stored.accounts).sort()).toEqual(["antigravity:one@example.com", "antigravity:two@example.com"]);
  });

  it("does not fold an Antigravity account into a Claude one because its note has an email", () => {
    const claude = {
      name: "Claude 1", kind: "claude", email: "one@example.com", plan: "Max 5x",
      limits: limit(0.5), note: "one@example.com",
    };
    const { payload } = mergeUsage([["cloud", { accounts: [claude, ultra] }]], undefined, 1000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Claude 1", "Antigravity 1"]);
  });

  it("keeps a sleeping machine's account and prefers a live answer over a rate-limited one", () => {
    const stale = { ...pro, limits: [], error: "Antigravity quota answered 429" };
    const prev: StoredUsage = {
      at: 1000,
      accounts: { "antigravity:two@example.com": { savedAt: 1000, account: pro } },
    };
    const { payload } = mergeUsage([["cloud", { accounts: [ultra, stale] }]], prev, 2000);
    const two = payload.accounts.find((a) => a.name === "Antigravity 2");
    expect(two?.limits[0].remaining).toBe(1);
    expect(two?.stale).toBe(true);
    expect(two?.error).toBeUndefined();
  });

  it("re-keys snapshots persisted under older keys instead of leaking stale duplicates", () => {
    // Before swarmd recognized `Antigravity 1/2`, a runner reporting them got stored under
    // `claude:<note>` because the note contained an `@`. Re-keying collapses them into the live keys.
    const prev: StoredUsage = {
      at: 1000,
      accounts: {
        "claude:one@example.com · gemini 4 neon": { savedAt: 1000, account: ultra },
        "claude:two@example.com · gemini 4 neon": { savedAt: 1000, account: pro },
      },
    };
    const { payload, stored } = mergeUsage([["cloud", { accounts: [ultra, pro] }]], prev, 2000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity 1", "Antigravity 2"]);
    expect(payload.accounts.every((a) => !a.stale)).toBe(true);
    expect(Object.keys(stored.accounts).sort())
      .toEqual(["antigravity:one@example.com", "antigravity:two@example.com"]);
  });

  it("preserves canonical account_id and slot fields from unified runners", () => {
    const withIds = { ...pro, account_id: "agy:two", slot: "antigravity-2" };
    const { payload } = mergeUsage([["cloud", { accounts: [withIds] }]], undefined, 1000);
    expect(payload.accounts[0]).toMatchObject({
      account_id: "agy:two",
      slot: "antigravity-2",
      email: "two@example.com",
    });
  });

  it("keeps Codex accounts distinct from Claude and Antigravity and orders them after Antigravity", () => {
    const claude = {
      name: "Claude 1", kind: "claude", email: "one@example.com", plan: "Max 5x",
      limits: limit(0.5), note: "one@example.com",
    };
    const codex = {
      name: "Codex", kind: "codex", email: "bob@example.com", account_id: "codex:chatgpt", slot: "codex",
      plan: "ChatGPT Plus", limits: [{ id: "weekly_all", title: "Week", remaining: 1, key: true }], note: "bob@example.com",
    };
    const { payload, stored } = mergeUsage([["cloud", { accounts: [codex, ultra, claude] }]], undefined, 1000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Claude 1", "Antigravity 1", "Codex"]);
    expect(Object.keys(stored.accounts).sort()).toEqual([
      "antigravity:one@example.com",
      "claude:one@example.com",
      "codex:bob@example.com",
    ]);
  });
});

// app-bugs#391: the cloud's codex slot moved from one ChatGPT login to another, and Settings showed
// two Codex accounts for a day because the old login's snapshot looked like a sleeping machine's.
describe("mergeUsage when a machine switches or drops an account", () => {
  const week = (remaining: number) => [{ id: "weekly_all", title: "Week", remaining, key: true }];
  const codex = (email: string, plan: string, remaining: number) => ({
    name: "Codex", kind: "codex", email, account_id: "codex:chatgpt", slot: "codex", plan, limits: week(remaining), note: email,
  });
  const claude = (name: string, email: string, remaining: number) => ({
    name, kind: "claude", email, plan: "Max 5x", limits: week(remaining), note: email,
  });
  const H = 60 * 60 * 1000;

  it("drops the old login once the same machine reports the new one", () => {
    const first = mergeUsage([["cloud", { accounts: [codex("bob@example.com", "ChatGPT Plus", 0.9)] }]], undefined, 0);
    expect(first.stored.accounts["codex:bob@example.com"].machines).toEqual(["cloud"]);
    const { payload, stored } = mergeUsage(
      [["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }]], first.stored, 20 * H);
    expect(payload.accounts.map((a) => [a.name, a.email, a.stale ?? false])).toEqual([["Codex", "alice@example.com", false]]);
    expect(Object.keys(stored.accounts)).toEqual(["codex:alice@example.com"]);
  });

  it("drops an account its machine signed out of", () => {
    const first = mergeUsage([["mac", { accounts: [claude("Claude 1", "a@example.com", 0.5), claude("Claude 2", "b@example.com", 0.5)] }]], undefined, 0);
    const { payload } = mergeUsage([["mac", { accounts: [claude("Claude 1", "a@example.com", 0.4)] }]], first.stored, H);
    expect(payload.accounts.map((a) => a.email)).toEqual(["a@example.com"]);
  });

  it("keeps a sleeping machine's accounts for 24 h while another machine answers", () => {
    const first = mergeUsage([
      ["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }],
      ["mac", { accounts: [claude("Claude 1", "a@example.com", 0.5)] }],
    ], undefined, 0);
    const { payload, stored } = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.5)] }]], first.stored, 20 * H);
    expect(payload.accounts.map((a) => [a.email, a.stale ?? false])).toEqual([["a@example.com", true], ["alice@example.com", false]]);
    expect(stored.accounts["claude:a@example.com"].machines).toEqual(["mac"]);
    // Still asleep the next day: it expires as before.
    const later = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.5)] }]], stored, 24 * H + 1);
    expect(later.payload.accounts.map((a) => a.email)).toEqual(["alice@example.com"]);
  });

  it("keeps an account one machine dropped while another machine that held it sleeps", () => {
    const both = [claude("Claude 1", "a@example.com", 0.5)];
    const first = mergeUsage([["cloud", { accounts: both }], ["mac", { accounts: both }]], undefined, 0);
    expect(first.stored.accounts["claude:a@example.com"].machines).toEqual(["cloud", "mac"]);
    const { payload, stored } = mergeUsage([["cloud", { accounts: [] }]], first.stored, H);
    expect(payload.accounts.map((a) => [a.email, a.stale])).toEqual([["a@example.com", true]]);
    expect(stored.accounts["claude:a@example.com"].machines).toEqual(["mac"]);
    // The Mac wakes without it too: gone.
    const after = mergeUsage([["cloud", { accounts: [] }], ["mac", { accounts: [] }]], stored, 2 * H);
    expect(after.payload.accounts).toEqual([]);
  });

  it("keeps two real accounts with the same name on different machines apart", () => {
    const first = mergeUsage([
      ["cloud", { accounts: [claude("Claude 1", "a@example.com", 0.5)] }],
      ["mac", { accounts: [claude("Claude 1", "c@example.com", 0.7)] }],
    ], undefined, 0);
    expect(first.payload.accounts.map((a) => [a.name, a.email])).toEqual([["Claude 1", "a@example.com"], ["Claude 1", "c@example.com"]]);
    // The Mac sleeps: its Claude 1 stays, next to the cloud's.
    const { payload } = mergeUsage([["cloud", { accounts: [claude("Claude 1", "a@example.com", 0.4)] }]], first.stored, H);
    expect(payload.accounts.map((a) => [a.email, a.stale ?? false])).toEqual([["a@example.com", false], ["c@example.com", true]]);
  });

  it("keeps the last snapshot when its machine answers with a transient error", () => {
    const first = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }]], undefined, 0);
    const failing = { ...codex("alice@example.com", "ChatGPT Pro Lite", 0), limits: [], error: "Codex usage answered 429" };
    const { payload, stored } = mergeUsage([["cloud", { accounts: [failing] }]], first.stored, H);
    expect(payload.accounts.map((a) => [a.email, a.stale, a.limits[0]?.remaining])).toEqual([["alice@example.com", true, 0.55]]);
    expect(stored.accounts["codex:alice@example.com"]).toMatchObject({ savedAt: 0, machines: ["cloud"] });
  });

  it("keeps snapshots saved before machines were recorded until they expire", () => {
    const prev: StoredUsage = { at: 0, accounts: { "codex:bob@example.com": { savedAt: 0, account: codex("bob@example.com", "ChatGPT Plus", 0.9) } } };
    const now = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }]], prev, 20 * H);
    expect(now.payload.accounts.map((a) => a.email)).toEqual(["alice@example.com", "bob@example.com"]);
    const expired = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }]], now.stored, 24 * H + 1);
    expect(expired.payload.accounts.map((a) => a.email)).toEqual(["alice@example.com"]);
  });

  it("does not count a machine that answered without an account list", () => {
    const first = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }]], undefined, 0);
    const { payload, stored } = mergeUsage([["cloud", { error: "boom" }]], first.stored, H);
    expect(payload.accounts.map((a) => [a.email, a.stale])).toEqual([["alice@example.com", true]]);
    expect(stored.accounts["codex:alice@example.com"].machines).toEqual(["cloud"]);
  });

  it("keeps a slot's snapshot when its machine could not read that slot, even without its email", () => {
    const first = mergeUsage([["cloud", { accounts: [claude("Claude 2", "b@example.com", 0.5)] }]], undefined, 0);
    // The registry lost the email for a moment: the failure row keys differently, but names the same slot.
    const failing = { name: "Claude 2", kind: "claude", slot: "claude-code-2", email: "", plan: null, limits: [], note: "", error: "Claude usage unavailable" };
    const withSlot = mergeUsage([["cloud", { accounts: [{ ...claude("Claude 2", "b@example.com", 0.5), slot: "claude-code-2" }] }]], undefined, 0);
    const { payload } = mergeUsage([["cloud", { accounts: [failing] }]], withSlot.stored, H);
    expect(payload.accounts.some((a) => a.email === "b@example.com" && a.stale)).toBe(true);
    // Without a slot the name stands in for it.
    const noSlot = mergeUsage([["cloud", { accounts: [{ ...failing, slot: undefined }] }]], first.stored, H);
    expect(noSlot.payload.accounts.some((a) => a.email === "b@example.com" && a.stale)).toBe(true);
  });

  it("keeps everything when no machine answers", () => {
    const first = mergeUsage([["cloud", { accounts: [codex("alice@example.com", "ChatGPT Pro Lite", 0.55)] }]], undefined, 0);
    const { payload } = mergeUsage([], first.stored, H);
    expect(payload.accounts.map((a) => [a.email, a.stale])).toEqual([["alice@example.com", true]]);
  });
});

describe("mergeAgents", () => {
  it("adds up rows with the same id across machines and sorts by cost", () => {
    const merged = mergeAgents([
      [
        { id: "a", name: "Runtime", engine: "claude", cost: 3, plugins: [["plugin-a", 2]], calls: 2 },
        { id: "other:codex", name: "Other conversations", engine: "codex", cost: 0.5, plugins: [["plugin-b", 1]], calls: 1 },
      ],
      [
        { id: "b", name: "Builder", engine: "antigravity", cost: 10.004, plugins: [], calls: 0 },
        { id: "other:codex", name: "Other conversations", engine: "codex", cost: 0.25, plugins: [["plugin-b", 2], ["plugin-a", 4]], calls: 6 },
      ],
    ]);
    expect(merged.map((a) => [a.id, a.cost])).toEqual([["b", 10], ["a", 3], ["other:codex", 0.75]]);
    expect(merged[2].plugins).toEqual([["plugin-a", 4], ["plugin-b", 3]]);
    expect(merged[2].calls).toEqual(7);
  });
});
