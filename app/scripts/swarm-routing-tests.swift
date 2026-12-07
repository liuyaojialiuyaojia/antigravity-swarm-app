// Unit tests for SwarmRouting: workers (even with running subagents) never shadow their swarm
// or open in the main column via member references (app-bugs#14).
// Run by scripts/agent-state-check.js, compiled with Swarm/SwarmRouting.swift and Swarm/Models.swift.
import Foundation

var failures = 0
func check(_ cond: Bool, _ what: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(what)") }
}

func summary(
    _ id: String,
    role: String = "chat",
    swarm: String? = nil,
    subagent: Bool? = nil,
    members: Int? = nil,
    subagents: Int? = nil
) -> SessionSummary {
    SessionSummary(
        id: id,
        title: id,
        cwd: nil,
        role: role,
        source: "claude",
        swarm: swarm,
        working: false,
        waitingOnYou: false,
        pinned: nil,
        section: nil,
        updated: 0,
        preview: "",
        model: nil,
        members: members,
        subagents: subagents,
        subagent: subagent
    )
}

// 1. Unpinned worker with running subagents (the app-bugs#14 regression: @file-home).
// Even if a stale self-keyed `swarms[worker]` exists, its owning swarm is its coordinator
// and tapping its chip MUST NOT open it in the main column.
do {
    let w = summary("worker-1", role: "worker", swarm: "coord-1", subagents: 2)
    check(SwarmRouting.isWorker("worker-1", summary: w, memberCoordinator: "coord-1", pinnedCoordinator: nil),
          "unpinned worker with subagents is still a worker")
    let owner = SwarmRouting.owningSwarmID(
        for: "worker-1", summary: w, memberCoordinator: "coord-1", pinnedCoordinator: nil, hasOwnSwarm: true
    )
    check(owner == "coord-1", "worker with subagents resolves to coordinator swarm, got \(String(describing: owner))")
    check(!SwarmRouting.opensInMain(
        "worker-1", summary: w, memberCoordinator: "coord-1", pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: false
    ), "unpinned worker with subagents must not open in main")
}

// 2. Unpinned worker before its session detail loads (summary == nil), known only from member index,
// even with a stale self-keyed `swarms[worker]`.
do {
    let owner = SwarmRouting.owningSwarmID(
        for: "worker-2", summary: nil, memberCoordinator: "coord-1", pinnedCoordinator: nil, hasOwnSwarm: true
    )
    check(owner == "coord-1", "unloaded worker resolves to memberCoordinator, got \(String(describing: owner))")
    check(!SwarmRouting.opensInMain(
        "worker-2", summary: nil, memberCoordinator: "coord-1", pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: false
    ), "unloaded worker must not open in main")
}

// 3. Worker whose summary lacks `swarm` but has role=="worker" and subagents>0: never claims itself.
do {
    let w = summary("worker-3", role: "worker", swarm: nil, subagents: 2)
    let owner = SwarmRouting.owningSwarmID(
        for: "worker-3", summary: w, memberCoordinator: nil, pinnedCoordinator: nil, hasOwnSwarm: true
    )
    check(owner == nil, "worker without known coordinator must not claim self as swarm, got \(String(describing: owner))")
    check(!SwarmRouting.opensInMain(
        "worker-3", summary: w, memberCoordinator: nil, pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: false
    ), "worker without known coordinator must not open in main")
}

// 4. Pinned worker: pinning only adds a sidebar row; tapping a chip/Overview/Board still opens in pane.
do {
    let w = summary("worker-pin", role: "worker", swarm: "coord-1", subagents: 1)
    let owner = SwarmRouting.owningSwarmID(
        for: "worker-pin", summary: w, memberCoordinator: "coord-1", pinnedCoordinator: "coord-1", hasOwnSwarm: true
    )
    check(owner == "coord-1", "pinned worker resolves to coordinator swarm")
    check(!SwarmRouting.opensInMain(
        "worker-pin", summary: w, memberCoordinator: "coord-1", pinnedCoordinator: "coord-1",
        owningSwarmID: owner, isTopLevelListed: false
    ), "pinned worker chip opens in pane, not main")
    // Before swarm or detail loads, pinnedCoordinator alone still identifies it as a worker.
    let earlyOwner = SwarmRouting.owningSwarmID(
        for: "worker-pin", summary: nil, memberCoordinator: nil, pinnedCoordinator: "coord-1", hasOwnSwarm: true
    )
    check(earlyOwner == "coord-1", "pinned worker before swarm load resolves via pinnedCoordinator")
    check(!SwarmRouting.opensInMain(
        "worker-pin", summary: nil, memberCoordinator: nil, pinnedCoordinator: "coord-1",
        owningSwarmID: earlyOwner, isTopLevelListed: false
    ), "pinned worker before swarm load still opens in pane")
}

// 5. Subagent: always a worker, never opens in main.
do {
    let sub = summary("worker-1~sub1", role: "worker", swarm: "coord-1", subagent: true)
    let owner = SwarmRouting.owningSwarmID(
        for: "worker-1~sub1", summary: sub, memberCoordinator: "coord-1", pinnedCoordinator: nil, hasOwnSwarm: false
    )
    check(owner == "coord-1", "subagent resolves to coordinator swarm")
    check(!SwarmRouting.opensInMain(
        "worker-1~sub1", summary: sub, memberCoordinator: "coord-1", pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: false
    ), "subagent must not open in main")
}

// 6. Coordinator: opens in main even if listed as coordinator in its own swarm.
do {
    let c = summary("coord-1", role: "coordinator", swarm: nil, members: 5)
    check(!SwarmRouting.isWorker("coord-1", summary: c, memberCoordinator: "coord-1", pinnedCoordinator: nil),
          "coordinator is not a worker")
    let owner = SwarmRouting.owningSwarmID(
        for: "coord-1", summary: c, memberCoordinator: "coord-1", pinnedCoordinator: nil, hasOwnSwarm: true
    )
    check(owner == "coord-1", "coordinator owns its own swarm")
    check(SwarmRouting.opensInMain(
        "coord-1", summary: c, memberCoordinator: "coord-1", pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: true
    ), "coordinator opens in main")
}

// 7. Standalone top-level chat with running subagents: keeps its own Overview and opens in main.
do {
    let chat = summary("chat-subs", role: "chat", swarm: nil, subagents: 2)
    check(!SwarmRouting.isWorker("chat-subs", summary: chat, memberCoordinator: nil, pinnedCoordinator: nil),
          "standalone chat with subagents is not a worker")
    let owner = SwarmRouting.owningSwarmID(
        for: "chat-subs", summary: chat, memberCoordinator: nil, pinnedCoordinator: nil, hasOwnSwarm: true
    )
    check(owner == "chat-subs", "standalone chat with subagents keeps its own swarm")
    check(SwarmRouting.opensInMain(
        "chat-subs", summary: chat, memberCoordinator: nil, pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: true
    ), "standalone chat with subagents opens in main")
}

// 8. Standalone top-level chat without swarm or subagents: opens in main when listed.
do {
    let chat = summary("chat-plain", role: "chat", swarm: nil)
    let owner = SwarmRouting.owningSwarmID(
        for: "chat-plain", summary: chat, memberCoordinator: nil, pinnedCoordinator: nil, hasOwnSwarm: false
    )
    check(owner == nil, "plain chat has no swarm")
    check(SwarmRouting.opensInMain(
        "chat-plain", summary: chat, memberCoordinator: nil, pinnedCoordinator: nil,
        owningSwarmID: owner, isTopLevelListed: true
    ), "listed standalone chat opens in main")
}

// 9. Unknown/unloaded id not in top-level list: defaults safely to pane, never hijacks main.
do {
    check(!SwarmRouting.opensInMain(
        "unknown-id", summary: nil, memberCoordinator: nil, pinnedCoordinator: nil,
        owningSwarmID: nil, isTopLevelListed: false
    ), "unknown id defaults safely to pane")
}

// 10. Top-level sidebar filter: workers and subagents must never appear in Recent.
do {
    let lead = summary("coord-1", role: "coordinator", swarm: nil, members: 3)
    let plain = summary("chat-1", role: "chat", swarm: nil)
    let workerByRole = summary("w-1", role: "worker", swarm: nil)
    let workerBySwarm = summary("w-2", role: "chat", swarm: "coord-1")
    let workerByMember = summary("w-3", role: "chat", swarm: nil)
    let workerByPin = summary("w-4", role: "chat", swarm: nil)
    let sub = summary("w-1~sub", role: "chat", swarm: nil, subagent: true)

    check(SwarmRouting.isTopLevelRow(lead, memberCoordinator: "coord-1", pinnedCoordinator: nil),
          "coordinator stays in top-level list")
    check(SwarmRouting.isTopLevelRow(plain, memberCoordinator: nil, pinnedCoordinator: nil),
          "plain top-level chat stays in top-level list")
    check(!SwarmRouting.isTopLevelRow(workerByRole, memberCoordinator: nil, pinnedCoordinator: nil),
          "worker by role excluded from top-level Recent")
    check(!SwarmRouting.isTopLevelRow(workerBySwarm, memberCoordinator: nil, pinnedCoordinator: nil),
          "worker by swarm excluded from top-level Recent")
    check(!SwarmRouting.isTopLevelRow(workerByMember, memberCoordinator: "coord-1", pinnedCoordinator: nil),
          "worker known from swarm members excluded from top-level Recent")
    check(!SwarmRouting.isTopLevelRow(workerByPin, memberCoordinator: nil, pinnedCoordinator: "coord-1"),
          "pinned worker excluded from top-level Recent")
    check(!SwarmRouting.isTopLevelRow(sub, memberCoordinator: nil, pinnedCoordinator: nil),
          "subagent excluded from top-level Recent")
}

// 11. A worker of another group opened in this chat's pane stays open when this swarm's member
// list refreshes (app-bugs#31: @save-money under @kenil, opened from @agentix-lead, was pulled
// back to the Overview by the next swarm_members_delta).
do {
    let own = Member(name: "w-own", role: "worker", conversation: "conv-own", state: "idle")
    let lead = SwarmDetail(id: "coord-1", title: nil, members: [own], board: [])
    check(SwarmRouting.keepsMemberPane("conv-own", swarm: lead, listLoaded: true, isKnown: false),
          "own worker stays in the pane")
    check(SwarmRouting.keepsMemberPane("coord-1", swarm: lead, listLoaded: true, isKnown: false),
          "coordinator stays in the pane")
    check(SwarmRouting.keepsMemberPane("conv-other-group", swarm: lead, listLoaded: true, isKnown: true),
          "another group's worker stays in the pane after a member refresh")
    check(SwarmRouting.keepsMemberPane("conv-other-group", swarm: nil, listLoaded: true, isKnown: true),
          "a worker opened from a plain chat stays in the pane")
    check(SwarmRouting.keepsMemberPane("conv-pending", swarm: lead, listLoaded: false, isKnown: false),
          "restored worker page waits for the chat list before falling back")
    check(!SwarmRouting.keepsMemberPane("conv-deleted", swarm: lead, listLoaded: true, isKnown: false),
          "a conversation known nowhere falls back to the Overview")
}

// 12. Shortcut routing between main column and right member pane (app-bugs#70):
// live firstResponder always beats a stale `paneFocused` flag.
do {
    check(!SwarmRouting.isPaneActive(
        hasPaneMember: true, split: true, drawerIsSwarm: false, showPane: true,
        rootFirstResponder: true, paneFirstResponder: false, paneFocused: true
    ), "main composer first responder beats stale paneFocused=true")
    check(SwarmRouting.isPaneActive(
        hasPaneMember: true, split: true, drawerIsSwarm: false, showPane: true,
        rootFirstResponder: false, paneFirstResponder: true, paneFocused: false
    ), "pane composer first responder routes to right pane even if paneFocused=false")
    check(SwarmRouting.isPaneActive(
        hasPaneMember: true, split: true, drawerIsSwarm: false, showPane: true,
        rootFirstResponder: false, paneFirstResponder: false, paneFocused: true
    ), "falls back to paneFocused when neither web view is first responder")
    check(!SwarmRouting.isPaneActive(
        hasPaneMember: true, split: true, drawerIsSwarm: false, showPane: false,
        rootFirstResponder: false, paneFirstResponder: true, paneFocused: true
    ), "hidden right pane never receives shortcuts")
    check(!SwarmRouting.isPaneActive(
        hasPaneMember: false, split: true, drawerIsSwarm: false, showPane: true,
        rootFirstResponder: false, paneFirstResponder: true, paneFocused: true
    ), "Overview/Board pane without a member chat never routes as active member pane")
    check(SwarmRouting.isPaneActive(
        hasPaneMember: true, split: false, drawerIsSwarm: true, showPane: false,
        rootFirstResponder: true, paneFirstResponder: false, paneFocused: false
    ), "compact iPhone right drawer active routes to member")
}

// 13. Command Center ⌃N / ⌃P keyDown matching on Mac Catalyst (app-bugs#78).
do {
    let ctrl: UInt64 = 0x040000
    let shift: UInt64 = 0x020000
    let opt: UInt64 = 0x080000
    let cmd: UInt64 = 0x100000
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "n", keyCode: 45) == 1,
          "⌃N moves down")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "p", keyCode: 35) == -1,
          "⌃P moves up")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "\u{0E}", keyCode: 45) == 1,
          "control-char 0x0E moves down")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "\u{10}", keyCode: 35) == -1,
          "control-char 0x10 moves up")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "п", keyCode: 45) == 1,
          "non-ASCII layout falls back to ANSI N keyCode")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "", keyCode: 35) == -1,
          "empty characters falls back to ANSI P keyCode")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl, charactersIgnoringModifiers: "b", keyCode: 45) == nil,
          "Dvorak ASCII 'b' on ANSI N keyCode does not misfire")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl | cmd, charactersIgnoringModifiers: "n", keyCode: 45) == nil,
          "⌃⌘N ignored")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl | shift, charactersIgnoringModifiers: "N", keyCode: 45) == nil,
          "⌃⇧N ignored")
    check(SwarmRouting.paletteControlMove(modifierFlags: ctrl | opt, charactersIgnoringModifiers: "p", keyCode: 35) == nil,
          "⌃⌥P ignored")
    check(SwarmRouting.paletteControlMove(modifierFlags: 0, charactersIgnoringModifiers: "n", keyCode: 45) == nil,
          "plain 'n' ignored")
}

print(failures == 0 ? "swarm routing tests: ok" : "swarm routing tests: \(failures) failed")
exit(failures == 0 ? 0 : 1)
