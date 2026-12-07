import { describe, expect, it } from "vitest";
import { mergeUsage, USAGE_STALE_MAX_MS, type StoredUsage } from "../src/usage";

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
            { name: "Antigravity", plan: "Google AI Ultra", limits: [{ id: "g", title: "Gemini, Week", remaining: 0.5, key: true }], note: "" },
          ],
        },
      ]],
      prev,
      1000 + USAGE_STALE_MAX_MS + 1,
    );
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity"]);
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

  it("drops the single-account snapshot of an older runner once the accounts are named", () => {
    const prev: StoredUsage = {
      at: 1000,
      accounts: {
        antigravity: { savedAt: 1000, account: { name: "Antigravity", plan: "Google AI Ultra", limits: limit(0.3) } },
      },
    };
    const { payload } = mergeUsage([["cloud", { accounts: [ultra, pro] }]], prev, 2000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity 1", "Antigravity 2"]);
  });

  it("drops a machine whose runner is not updated yet instead of showing its account twice", () => {
    // personal-mac on the old runner still reports one nameless "Antigravity": the same Ultra account
    // that cloud now reports as `antigravity:one@example.com`.
    const old = { name: "Antigravity", plan: "Google AI Ultra", limits: limit(0.3), note: "Gemini 4 Neon" };
    const { payload, stored } = mergeUsage(
      [["cloud", { accounts: [ultra, pro] }], ["personal-mac", { accounts: [old] }]], undefined, 1000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity 1", "Antigravity 2"]);
    expect(Object.keys(stored.accounts).sort())
      .toEqual(["antigravity:one@example.com", "antigravity:two@example.com"]);
  });

  it("drops the nameless account of an old runner that answers while the named machine sleeps", () => {
    const old = { name: "Antigravity", plan: "Google AI Ultra", limits: limit(0.3), note: "Gemini 4 Neon" };
    const prev: StoredUsage = {
      at: 1000,
      accounts: { "antigravity:one@example.com": { savedAt: 1000, account: ultra } },
    };
    const { payload } = mergeUsage([["personal-mac", { accounts: [old] }]], prev, 2000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity 1"]);
    expect(payload.accounts[0].limits[0].remaining).toBe(0.24);
  });

  it("still merges the unnamed account of an older runner with its own snapshot", () => {
    const old = { name: "Antigravity", plan: "Google AI Ultra", limits: limit(0.3), note: "Gemini 4 Neon" };
    const { payload, stored } = mergeUsage([["cloud", { accounts: [old] }]], undefined, 1000);
    expect(payload.accounts.map((a) => a.name)).toEqual(["Antigravity"]);
    expect(Object.keys(stored.accounts)).toEqual(["antigravity"]);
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
});
