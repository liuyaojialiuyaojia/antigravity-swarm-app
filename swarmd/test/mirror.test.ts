// @ts-ignore: node:sqlite has no types here; the test only needs a real SQLite.
import { DatabaseSync } from "node:sqlite";
import { describe, expect, it } from "vitest";
import { Mirror, attachAskingWorkers, mergeSessionLists } from "../src/mirror";

function makeMirror() {
  const db = new DatabaseSync(":memory:");
  const sql = {
    exec(query: string, ...bindings: any[]) {
      if (!bindings.length && query.includes(";")) { db.exec(query); return { toArray: () => [] }; }
      const statement = db.prepare(query);
      const rows = /^\s*(SELECT|INSERT[^;]*RETURNING)/i.test(query) ? statement.all(...bindings) : (statement.run(...bindings), []);
      return { toArray: () => rows as any[] };
    },
  };
  return new Mirror(sql);
}

describe("mergeSessionLists", () => {
  it("deduplicates live runner sessions against stale mirror rows from another machine name", () => {
    // Reproduces app-bugs#9 (2026-12-03): work-mac accidentally connected under the name
    // "main", so cloud-box became primary, "main" answered with work-mac's live chats,
    // and mirror.list(["cloud-box", "main"]) also returned work-mac's mirrored chats.
    const mirror = makeMirror();
    mirror.push({
      machine: "work-mac",
      id: "mac-infra",
      summary: { id: "mac-infra", title: "Infra (stale)", pinned: true, pinned_at: 100, updated: 500 },
      detail: { id: "mac-infra" },
      archived: false,
      worker: false,
      stamp: "1",
      first: true,
      items: [{ id: "i1", ord: 1, kind: "user", text: "hi" }],
    });
    mirror.push({
      machine: "work-mac",
      id: "mac-recent",
      summary: { id: "mac-recent", title: "Recent (stale)", updated: 400 },
      detail: { id: "mac-recent" },
      archived: false,
      worker: false,
      stamp: "1",
      first: true,
      items: [{ id: "i1", ord: 1, kind: "user", text: "hi" }],
    });
    mirror.push({
      machine: "cloud-box",
      id: "gce-personal",
      summary: { id: "gce-personal", title: "Personal", pinned: true, pinned_at: 200, updated: 600 },
      detail: { id: "gce-personal" },
      archived: false,
      worker: false,
      stamp: "1",
      first: true,
      items: [{ id: "i1", ord: 1, kind: "user", text: "hi" }],
    });

    const primary = {
      boot: "gce-boot",
      seq: 42,
      sections: ["Work"],
      prefs: { voice: true },
      sessions: [{ id: "gce-personal", title: "Personal", pinned: true, pinned_at: 200, updated: 600 }],
      archived: [],
    };
    const otherLive = {
      sessions: [
        { id: "mac-infra", title: "Infra (live)", pinned: true, pinned_at: 100, updated: 550 },
        { id: "mac-recent", title: "Recent (live)", updated: 450 },
      ],
      archived: [],
    };
    const copies = mirror.list(["cloud-box", "main"]);
    // Without deduplication, mirror.list still returns both work-mac sessions.
    expect(copies.sessions.map((s: any) => s.id)).toEqual(["mac-infra", "mac-recent"]);

    const merged = mergeSessionLists(primary, [otherLive], copies);
    expect(merged.boot).toBe("gce-boot");
    expect(merged.seq).toBe(42);
    expect(merged.sections).toEqual(["Work"]);
    expect(merged.sessions.map((s: any) => [s.id, s.title])).toEqual([
      ["mac-infra", "Infra (live)"],
      ["gce-personal", "Personal"],
      ["mac-recent", "Recent (live)"],
    ]);
    expect(merged.archived).toEqual([]);
  });

  it("lets live archive state win over stale mirror rows across active and archived lists", () => {
    const primary = {
      boot: "b1",
      seq: 1,
      sessions: [{ id: "unarchived-live", title: "Back", updated: 300 }],
      archived: [{ id: "archived-live", title: "Done", updated: 200 }],
    };
    const copies = {
      sessions: [
        { id: "archived-live", title: "Done (stale active)", updated: 150 },
        { id: "offline-only", title: "Offline", updated: 250 },
      ],
      archived: [
        { id: "unarchived-live", title: "Back (stale archived)", updated: 100 },
        { id: "offline-archived", title: "Old", updated: 50 },
      ],
    };

    const merged = mergeSessionLists(primary, [], copies);
    expect(merged.sessions.map((s: any) => s.id)).toEqual(["unarchived-live", "offline-only"]);
    expect(merged.archived.map((s: any) => s.id)).toEqual(["archived-live", "offline-archived"]);
  });

  it("sorts pinned by pinned_at ascending and unpinned by sort_at/updated descending", () => {
    const merged = mergeSessionLists(
      {
        sessions: [
          { id: "p2", pinned: true, pinned_at: 200, updated: 900 },
          { id: "r1", sort_at: 100, updated: 999 },
        ],
        archived: [{ id: "a1", updated: 10 }],
      },
      [
        {
          sessions: [
            { id: "p1", pinned: true, pinned_at: 100, updated: 100 },
            { id: "r2", updated: 500 },
          ],
          archived: [{ id: "a2", sort_at: 30, updated: 5 }],
        },
      ],
      { sessions: [], archived: [] },
    );
    expect(merged.sessions.map((s: any) => s.id)).toEqual(["p1", "p2", "r2", "r1"]);
    expect(merged.archived.map((s: any) => s.id)).toEqual(["a2", "a1"]);
  });
});

describe("attachAskingWorkers", () => {
  it("adds a worker asking on another machine to its coordinator's row, once, and drops `asking`", () => {
    // app-bugs#100: an unpinned worker asked on the work Mac while its coordinator ran on the cloud; the
    // coordinator's runner could not see it, so neither its row nor the chat list showed who was asking.
    const cloud = {
      boot: "b", seq: 3,
      sessions: [
        { id: "lead", title: "Agentix", waiting_on_you: false, asking_workers: [{ id: "w-local", name: "local" }] },
        { id: "other", title: "Other", waiting_on_you: false, asking_workers: [] },
      ],
      archived: [],
      asking: [{ id: "w-local", name: "local", swarm: "lead" }],
    };
    const mac = { sessions: [], archived: [], asking: [
      { id: "w-mac", name: "floor-spacer-gap", swarm: "lead" },
      { id: "w-orphan", name: "gone", swarm: "not-listed" },
    ] };
    const list = attachAskingWorkers(mergeSessionLists(cloud, [mac], { sessions: [], archived: [] }), [cloud, mac]);
    const lead = list.sessions.find((s: any) => s.id === "lead");
    expect(lead.asking_workers).toEqual([{ id: "w-local", name: "local" }, { id: "w-mac", name: "floor-spacer-gap" }]);
    expect(lead.waiting_on_you).toBe(true);
    const other = list.sessions.find((s: any) => s.id === "other");
    expect(other.asking_workers).toEqual([]);
    expect(other.waiting_on_you).toBe(false);
    expect("asking" in list).toBe(false);
  });

  it("never serves a copied row's asking workers", () => {
    const mirror = makeMirror();
    mirror.push({
      machine: "mac", id: "lead",
      summary: { id: "lead", title: "Lead", updated: 10, asking_workers: [{ id: "w", name: "w" }] },
      detail: { id: "lead" }, archived: false, worker: false, stamp: "s", first: true,
      items: [{ id: "i1", ord: 1, kind: "user", text: "hi" }],
    });
    expect(mirror.list().sessions[0].asking_workers).toBeUndefined();
  });
});
