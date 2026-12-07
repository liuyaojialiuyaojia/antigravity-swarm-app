import { describe, expect, it } from "vitest";
import { sameEngineFamily } from "../src/text";
import { retried } from "../src/text";

describe("retried", () => {
  it("asks again after each delay until there is an answer", async () => {
    const answers = [undefined, undefined, "c1"];
    const slept: number[] = [];
    const found = await retried(async () => answers.shift(), [500, 1500], async (ms) => { slept.push(ms); });
    expect(found).toBe("c1");
    expect(slept).toEqual([500, 1500]);
  });

  it("stops at the first answer and gives up after the last delay", async () => {
    const slept: number[] = [];
    expect(await retried(async () => "now", [500], async (ms) => { slept.push(ms); })).toBe("now");
    expect(slept).toEqual([]);
    expect(await retried(async () => undefined, [1, 2], async (ms) => { slept.push(ms); })).toBeUndefined();
    expect(slept).toEqual([1, 2]);
  });
});

describe("sameEngineFamily", () => {
  it("groups the accounts of one engine, so switching between them keeps the conversation", () => {
    expect(sameEngineFamily("claude-code", "claude-code-2")).toBe(true);
    expect(sameEngineFamily("antigravity", "antigravity-2")).toBe(true);
    expect(sameEngineFamily("antigravity-2", "antigravity")).toBe(true);
  });

  it("keeps the two engines apart, so moving across them opens a new conversation", () => {
    expect(sameEngineFamily("antigravity", "claude-code")).toBe(false);
    expect(sameEngineFamily("antigravity-2", "claude-code-2")).toBe(false);
  });
});
