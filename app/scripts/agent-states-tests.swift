// Unit tests for AgentStates, the one source of every agent's mark. Run by scripts/agent-state-check.js,
// which compiles this with Swarm/AgentStates.swift and Swarm/Models.swift.
import Foundation

var failures = 0
func check(_ cond: Bool, _ what: String, line: Int = #line) {
    if !cond { failures += 1; print("FAIL line \(line): \(what)") }
}

func summary(_ id: String, working: Bool, pose: String? = nil, waiting: Bool = false) -> SessionSummary {
    SessionSummary(id: id, title: id, role: "worker", working: working, pose: pose, waitingOnYou: waiting,
                   updated: 0, preview: "")
}

// The agent's own report wins over its member row, which the coordinator's runner makes and which
// lags (the 1129 case: the list said working, the chat chip said idle).
var s = AgentStates()
s.report(summary("w", working: true))
check(s.state("w", member: ("waiting", nil)) == .working, "own report beats a stale member row")
s.report(summary("w", working: false))
check(s.state("w", member: ("working", nil)) == .idle, "a finished agent is idle even if its row still says working")

// Stopped or killed only the member row knows.
check(s.state("w", member: ("stopped", nil)) == .stopped, "stopped member")
check(s.state("w", member: ("killed", nil)) == .stopped, "killed member")

// Nothing reported yet: the row, then a chat-list pin that asked, then nothing.
check(s.state("x", member: ("working", "speaking")) == .speaking, "row before any report")
check(s.state("x", member: ("waiting", "watching")) == .watching, "watching row")
check(s.state("y", pinAsking: true) == .asking, "pin that asked")
check(s.state("z") == nil, "unknown")

// Poses.
s.report(summary("p", working: true, pose: "speaking"))
check(s.state("p") == .speaking, "speaking")
s.report(summary("p", working: false, pose: "parked"))
check(s.state("p") == .watching, "parked reads as watching")
s.report(summary("p", working: false, pose: "watching"))
check(s.state("p") == .watching, "watching")
s.report(summary("p", working: false, waiting: true))
check(s.state("p", member: ("waiting", nil)) == .asking, "asking from its own report")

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
for st in [AgentState.speaking, .working, .watching, .asking, .idle, .stopped] {
    check(AgentState(member: st.wire.state, pose: st.wire.pose) == st, "wire round trip \(st)")
}

// app-bugs#100: an unpinned worker asking a question floats under its coordinator in the chat list until
// answered, learned from the coordinator's row (`asking_workers`, every machine) before its swarm loads.
var st = AgentStates()
var roster = AskingWorkers()
var lead = SessionSummary(id: "lead", title: "Agentix", role: "coordinator", working: false, waitingOnYou: true,
                          updated: 0, preview: "")
lead.askingWorkers = [PinnedWorker(id: "gap", name: "floor-spacer-gap", asking: true),
                      PinnedWorker(id: "pinned", name: "pinned-one", asking: true)]
check(roster.learn(lead) == ["lead"], "the coordinator's row is learned")
for w in lead.askingWorkers ?? [] { st.asking(w.id, true, seq: 5) }
let stateOf: (String, Member?) -> AgentState? = { id, m in st.state(id, member: m.map { ($0.state, $0.pose) }) }
var asking = roster.of("lead", members: [], state: stateOf)
check(asking.map(\.id) == ["gap", "pinned"], "both asking before the swarm loads")
let pins = [PinnedWorker(id: "pinned", name: "pinned-one", asking: true)]
check(AskingWorkers.floating(asking, pinned: pins).map(\.id) == ["gap"], "a pinned worker never floats a second row")
check(st.state("gap") == .asking, "the floated row draws the orange dot")
check(!st.asking("ghost", false), "never mark a worker idle that reported nothing")
check(st.state("ghost") == nil, "still unknown")

// A worker on another machine asks later: its own (relayed) report names its coordinator; it is added below.
var remote = SessionSummary(id: "remote", title: "remote-ask", role: "worker", swarm: "lead", working: true,
                            waitingOnYou: true, updated: 0, preview: "")
check(roster.learn(remote) == ["lead"], "a worker's report names its coordinator")
st.report(remote)
asking = roster.of("lead", members: [], previous: asking, state: stateOf)
check(asking.map(\.id) == ["gap", "pinned", "remote"], "a new asker is added below, nothing moves")
check(roster.coordinator(of: "remote") == "lead", "routing knows its coordinator without the swarm")

// Answered: gone at once. A loaded swarm's member row counts too, with its own name.
remote.waitingOnYou = false
st.report(remote)
check(st.asking("gap", false, seq: 6), "the list no longer names it")
var member = Member(name: "row-ask", state: "asking")
member.conversation = "m1"
member.displayName = "Row Ask"
asking = roster.of("lead", members: [member], previous: asking, state: stateOf)
check(asking.map(\.id) == ["pinned", "m1"], "answered ones leave; the member row adds its own")
check(asking.last?.name == "Row Ask", "named by its label")
check(!st.asking("gap", true, seq: 4), "an older snapshot is left out")
check(st.state("gap") == .idle, "still answered")

if failures > 0 { print("agent states: \(failures) FAILED"); exit(1) }
print("agent states: PASSED")
