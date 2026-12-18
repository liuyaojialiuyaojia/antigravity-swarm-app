// Unit tests for AgentStates, the one source of every agent's mark (flat model, no .stopped/AskingWorkers).
// Run by scripts/agent-state-check.js, compiled with Swarm/AgentStates.swift and Swarm/Models.swift.
import Foundation

var failures = 0
func check(_ cond: Bool, _ what: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(what)") }
}

func summary(_ id: String, working: Bool, pose: String? = nil, waiting: Bool = false) -> SessionSummary {
    SessionSummary(id: id, title: id, working: working, pose: pose, waitingOnYou: waiting,
                   updated: 0, preview: "")
}

// The agent's own report wins over a peer snapshot, which can lag slightly.
var s = AgentStates()
s.report(summary("w", working: true))
check(s.state("w", peer: ("waiting", nil)) == .working, "own report beats a stale peer row")
s.report(summary("w", working: false))
check(s.state("w", peer: ("working", nil)) == .idle, "a finished agent is idle even if its peer row says working")

// Stopped / killed map to idle (no separate stopped state in the flat model).
check(AgentState(peer: "stopped", pose: nil) == .idle, "stopped maps to idle")
check(AgentState(peer: "killed", pose: nil) == .idle, "killed maps to idle")

// Nothing reported yet: peer snapshot, else nil.
check(s.state("x", peer: ("working", "speaking")) == .speaking, "peer row before any report")
check(s.state("x", peer: ("waiting", "working")) == .working, "active-wait peer row reads as working")
check(s.state("x", peer: ("waiting", "watching")) == .idle, "legacy watching peer row reads as idle")
check(s.state("z") == nil, "unknown")

// Poses.
s.report(summary("p", working: true, pose: "speaking"))
check(s.state("p") == .speaking, "speaking")
s.report(summary("p", working: false, pose: "working"))
check(s.state("p") == .working, "resting active-wait pose reads as working")
s.report(summary("p", working: false, pose: "parked"))
check(s.state("p") == .idle, "legacy parked reads as idle")
s.report(summary("p", working: false, pose: "watching"))
check(s.state("p") == .idle, "legacy watching reads as idle")
s.report(summary("p", working: false, waiting: true))
check(s.state("p", peer: ("waiting", nil)) == .asking, "asking from its own report")

// An HTTP snapshot older than an event already applied is left out; a restart resets positions.
var q = AgentStates()
q.report(summary("a", working: true), seq: 10)
check(!q.report(summary("a", working: false), seq: 9), "older snapshot ignored")
check(q.state("a") == .working, "still working after older snapshot")
check(q.report(summary("a", working: false)), "relayed event (no seq) applies")
check(q.state("a") == .idle, "relayed event applied")
q.restartStream()
check(q.report(summary("a", working: true), seq: 1), "after restart a low seq applies")

// The page sees the same state through `wire`, and reading it back gives the same state.
for st in [AgentState.speaking, .working, .asking, .idle] {
    check(AgentState(peer: st.wire.state, pose: st.wire.pose) == st, "wire round trip \(st)")
}

// A thin state update must use the matching catalog, including older per-family responses.
let legacy = EngineAccount(id: "claude", name: "Claude", models: [ModelInfo(id: "legacy")])
let unified = EngineAccount(id: "codex", name: "Codex", models: [ModelInfo(id: "unified")])
let meta = Meta(models: [ModelInfo(id: "base")], engines: [unified], claudeEngines: [legacy])
check(meta.fallbackModels(for: "codex") == unified.models, "unified Codex catalog")
check(meta.fallbackModels(for: "claude") == legacy.models, "legacy Claude catalog")
check(meta.fallbackModels(for: "cli") == meta.models, "default catalog")
check(Meta(models: meta.models).fallbackModels(for: "codex") == nil, "no cross-family fallback")

// A silent compact reaches the Overview through either the live state or /info.
let decoder = JSONDecoder()
decoder.keyDecodingStrategy = .convertFromSnakeCase
let pendingState = try decoder.decode(SessionState.self, from: Data("""
{"id":"g","title":"g","working":false,"waiting_on_you":false,"updated":1,"preview":"","context_pending":true}
""".utf8))
check(pendingState.summary.contextPending == true, "silent compact survives state to summary conversion")
let pendingInfo = try decoder.decode(SessionInfo.self, from: Data("""
{"id":"g","messages":1,"steps":2,"context_pending":true}
""".utf8))
check(pendingInfo.contextPending == true && pendingInfo.context == nil, "pending usage needs no token count")
let freshInfo = try decoder.decode(SessionInfo.self, from: Data("""
{"id":"g","messages":2,"steps":3,"context":{"used":23000,"max":512000,"groups":[]}}
""".utf8))
check(freshInfo.contextPending == nil && freshInfo.context?.used == 23000, "regular usage without a pending flag")

if failures > 0 { print("agent states: \(failures) FAILED"); exit(1) }
print("agent states: PASSED")
