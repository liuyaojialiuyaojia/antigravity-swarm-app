// Unit tests for AgentOrder.overviewList / rankSignature / rankRows:
// Overview's Agents list includes Parent, regular workers (pinned first), and direct subagents
// without dropping direct subagents, duplicating rows, or flattening second-level subagents
// (app-bugs#85).
// Run by scripts/agent-state-check.js, compiled with Swarm/AgentOrder.swift, Swarm/RecentUse.swift,
// and Swarm/Models.swift.
import Foundation

var failures = 0
func check(_ cond: Bool, _ what: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(what)") }
}

func worker(
    _ name: String,
    conv: String? = nil,
    parent: String? = nil,
    state: String = "waiting",
    updated: Double? = nil
) -> Member {
    Member(
        name: name,
        kind: "worker",
        parent: parent,
        role: "worker",
        conversation: conv ?? "conv-\(name)",
        state: state,
        updated: updated
    )
}

func subagent(
    _ name: String,
    conv: String? = nil,
    parent: String? = "coordinator",
    state: String = "working",
    since: Double? = nil,
    updated: Double? = nil
) -> Member {
    Member(
        name: name,
        kind: "subagent",
        parent: parent,
        since: since,
        conversation: conv ?? "sub-\(name)",
        state: state,
        updated: updated
    )
}

let now: Double = 1_700_000_000

// 1. Worker with Parent and 4 direct subagents (the app-bugs#85 screenshot scenario).
do {
    let lead = Member(name: "coordinator", conversation: "coord-1", state: "waiting", updated: now - 30)
    let focus = worker("compat-audit", conv: "conv-compat", parent: "coordinator", state: "working", updated: now - 5)
    let subs = [
        subagent("Runner Core Auditor", parent: "compat-audit", since: now - 240, updated: now - 20),
        subagent("iOS Swift Compat Auditor", parent: "compat-audit", since: now - 200, updated: now - 10),
        subagent("Runner & Runtime Auditor", parent: "compat-audit", since: now - 180, updated: now - 60),
        subagent("Web Frontend Compat Auditor", parent: "compat-audit", since: now - 120, updated: now - 5),
    ]
    let members = [focus] + subs
    let rank = AgentOrder.rank(AgentOrder.rankRows(for: members), opens: [:], now: now)
    let listed = AgentOrder.overviewList(
        members: members,
        focusName: focus.name,
        parent: lead,
        pinnedIDs: [],
        rank: rank,
        isStopped: { $0.state == "stopped" }
    )
    check(listed.count == 5, "expected Parent + 4 direct subagents, got \(listed.count)")
    check(listed.first?.name == "coordinator", "Parent stays first")
    check(Set(listed.dropFirst().map(\.name)) == Set(subs.map(\.name)), "all 4 direct subagents listed")
    check(Set(listed.map(\.id)).count == listed.count, "no duplicate ids")
}

// 2. Coordinator with pinned workers, unpinned workers, direct subagents, 2nd-level subagents, and archived workers.
do {
    let wPin1 = worker("w-pin-1", conv: "c-pin-1", updated: now - 3600)
    let wPin2 = worker("w-pin-2", conv: "c-pin-2", updated: now - 7200)
    let wOld = worker("w-old", conv: "c-old", updated: now - 1800)
    let wRecent = worker("w-recent", conv: "c-recent", updated: now - 300)
    let wStopped = worker("w-stopped", conv: "c-stopped", state: "stopped", updated: now - 10)
    let subDirect = subagent("Direct Research", conv: "c-sub-direct", parent: "coordinator", since: now - 120, updated: 0)
    let subNested = subagent("Nested Helper", conv: "c-sub-nested", parent: "w-recent", since: now - 30, updated: now - 30)
    let members = [wOld, wPin2, wRecent, wPin1, wStopped, subDirect, subNested]

    let rank = AgentOrder.rank(AgentOrder.rankRows(for: members), opens: [:], now: now)
    let listed = AgentOrder.overviewList(
        members: members,
        focusName: "coordinator",
        parent: nil,
        pinnedIDs: ["c-pin-1", "c-pin-2", "c-sub-direct"],
        rank: rank,
        isStopped: { $0.state == "stopped" }
    )
    let names = listed.map(\.name)
    // Pinned workers first in pin order (subagent ignores pin list), then Direct Research (since -120),
    // then w-recent (-300), then w-old (-1800). w-stopped and Nested Helper excluded.
    check(names == ["w-pin-1", "w-pin-2", "Direct Research", "w-recent", "w-old"],
          "unexpected coordinator order: \(names)")
}

// 3. Newly started direct subagent not yet in `rank` floats ahead of older ranked workers, below pinned workers.
do {
    let wPin = worker("w-pin", conv: "c-pin", updated: now - 3600)
    let wRanked = worker("w-ranked", conv: "c-ranked", updated: now - 600)
    let subNew = subagent("Fresh Subagent", conv: "c-sub-new", parent: "coordinator", since: now - 5, updated: now - 5)
    let oldRank = AgentOrder.rank(AgentOrder.rankRows(for: [wPin, wRanked]), opens: [:], now: now)
    let listed = AgentOrder.overviewList(
        members: [wPin, wRanked, subNew],
        focusName: "coordinator",
        parent: nil,
        pinnedIDs: ["c-pin"],
        rank: oldRank,
        isStopped: { $0.state == "stopped" }
    )
    check(listed.map(\.name) == ["w-pin", "Fresh Subagent", "w-ranked"],
          "unranked new subagent should appear after pinned and before older ranked workers, got \(listed.map(\.name))")
}

// 4. Standalone chat (not a board coordinator) with running subagents still populates Agents list.
do {
    let sub1 = subagent("Explorer", conv: "c-exp", parent: "coordinator", since: now - 90, updated: now - 15)
    let sub2 = subagent("Reviewer", conv: "c-rev", parent: nil, since: now - 40, updated: now - 10)
    let members = [sub1, sub2]
    let rank = AgentOrder.rank(AgentOrder.rankRows(for: members), opens: [:], now: now)
    let listed = AgentOrder.overviewList(
        members: members,
        focusName: "coordinator",
        parent: nil,
        pinnedIDs: [],
        rank: rank,
        isStopped: { $0.state == "stopped" }
    )
    check(listed.map(\.name) == ["Explorer", "Reviewer"] || listed.map(\.name) == ["Reviewer", "Explorer"],
          "standalone chat direct subagents should appear in Agents list, got \(listed.map(\.name))")
    check(listed.count == 2, "expected 2 standalone subagents, got \(listed.count)")
}

// 5. Focused worker that spawned both a child worker and a direct subagent keeps 2nd-level subagents nested.
do {
    let lead = Member(name: "coordinator", conversation: "coord-1", state: "waiting", updated: now - 50)
    let focus = worker("lead-worker", conv: "c-focus", parent: "coordinator", updated: now - 20)
    let childWorker = worker("sub-worker", conv: "c-child", parent: "lead-worker", updated: now - 200)
    let directSub = subagent("Direct Auditor", conv: "c-direct", parent: "lead-worker", since: now - 100, updated: now - 100)
    let grandSub = subagent("Grandchild Sub", conv: "c-grand", parent: "sub-worker", since: now - 10, updated: now - 10)
    let members = [focus, childWorker, directSub, grandSub]
    let rank = AgentOrder.rank(AgentOrder.rankRows(for: members), opens: [:], now: now)
    let listed = AgentOrder.overviewList(
        members: members,
        focusName: focus.name,
        parent: lead,
        pinnedIDs: [],
        rank: rank,
        isStopped: { $0.state == "stopped" }
    )
    check(listed.map(\.name) == ["coordinator", "Direct Auditor", "sub-worker"],
          "worker should list parent, direct subagent, and child worker without grandchild subagent, got \(listed.map(\.name))")
}

// 6. Deduplication and rankSignature sensitivity to subagent lifecycle/state changes.
do {
    let w = worker("w1", conv: "c-w1", updated: now - 300)
    let s1 = subagent("Sub A", conv: "c-s1", parent: "coordinator", state: "working", since: now - 30)
    let s1Asking = subagent("Sub A", conv: "c-s1", parent: "coordinator", state: "asking", since: now - 30)
    let sigWithout = AgentOrder.rankSignature(for: [w])
    let sigWorking = AgentOrder.rankSignature(for: [w, s1])
    let sigAsking = AgentOrder.rankSignature(for: [w, s1Asking])
    check(sigWithout != sigWorking, "rankSignature changes when a subagent starts")
    check(sigWorking != sigAsking, "rankSignature changes when a subagent changes state")

    // Duplicate member id never appears twice, and an agent never lists itself as a child
    // (e.g., if `swarm.members` includes a `"coordinator"` entry with parent == nil).
    let coordSelf = Member(name: "coordinator", role: "coordinator", conversation: "coord-1", state: "waiting", updated: now)
    let dup = AgentOrder.overviewList(
        members: [coordSelf, w, s1, s1],
        focusName: "coordinator",
        parent: w,
        pinnedIDs: ["c-w1"],
        rank: [],
        isStopped: { _ in false }
    )
    check(dup.map(\.id) == ["c-w1", "c-s1"], "duplicate ids and self-entry must be excluded, got \(dup.map(\.id))")
}

print(failures == 0 ? "agent order tests: ok" : "agent order tests: \(failures) failed")
exit(failures == 0 ? 0 : 1)
