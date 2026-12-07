import Foundation

/// What a conversation or an agent is doing, shown as a mark on its icon.
enum AgentState: Hashable { case speaking, working, watching, asking, idle, stopped }

extension AgentState {
    /// From a swarm member row's `state` and `pose` (the runner's `swarm_detail`).
    init(member state: String, pose: String? = nil) {
        switch state {
        case "working": self = pose == "speaking" ? .speaking : .working
        case "asking": self = .asking
        case "waiting": self = pose == "watching" || pose == "parked" ? .watching : .idle
        default: self = .stopped
        }
    }

    /// Speaking, working, or watching: a background task, or parked until a wait or an alarm wakes it
    /// (the user: the same eyes scanning below); nil when it is doing none of these.
    static func live(pose: String?, working: Bool) -> AgentState? {
        switch pose {
        case "speaking" where working: return .speaking
        case "watching": return .watching
        case "parked" where !working: return .watching
        default: return working ? .working : nil
        }
    }

    /// The state and pose in the members' terms, which the web views read (`Bloub.js` motionOf,
    /// `board.js`). Every member, coordinator and look sent to a page goes through this.
    var wire: (state: String, pose: String) {
        switch self {
        case .speaking: ("working", "speaking")
        case .working: ("working", "")
        case .watching: ("waiting", "watching")
        case .asking: ("asking", "")
        case .stopped: ("stopped", "")
        case .idle: ("waiting", "")
        }
    }

    /// Short label for a member row.
    var label: String {
        switch self {
        case .speaking, .working: "Working"
        case .watching: "Watching"
        case .asking: "Asking"
        case .idle: "Idle"
        case .stopped: "Stopped"
        }
    }

    var isBusy: Bool { self == .working || self == .speaking }
}

/// The one place an agent's state is decided (the user, 2026-11-30: the same agent showed working in
/// the agent list and idle on its chip in the chat, because each place read a different copy).
///
/// A conversation's own runner reports its state in every `state` event, in the session list and in
/// its detail; that report is the truth and is kept here for every conversation, opened or not, in
/// the list or not (workers are not). A swarm's member rows carry a second copy made by the
/// coordinator's runner, which lags and does not see workers on other machines, so they only count
/// for what they alone know (stopped or killed) and for agents that have not reported yet.
/// Every view, native or web, asks `AppModel.agentState`, which asks this.
struct AgentStates: Equatable {
    struct Report: Hashable {
        var working: Bool
        var pose: String?
        var asking: Bool
    }

    private(set) var reports: [String: Report] = [:]
    /// The stream position of each report, where known: a snapshot fetched over HTTP (the list, a
    /// detail) that is older than an event already applied is left out.
    private var seqs: [String: Int] = [:]

    /// Records what conversation `id` says about itself. `seq` is the main machine's stream position
    /// it was true at (nil for events relayed from other machines, which count as newest).
    /// Returns whether anything changed.
    @discardableResult
    mutating func report(_ id: String, working: Bool, pose: String?, asking: Bool, seq: Int? = nil) -> Bool {
        if let seq {
            if let last = seqs[id], seq < last { return false }
            seqs[id] = seq
        }
        let r = Report(working: working, pose: pose?.isEmpty == true ? nil : pose, asking: asking)
        guard reports[id] != r else { return false }
        reports[id] = r
        return true
    }

    /// The runner restarted: its stream starts over, so earlier positions mean nothing.
    mutating func restartStream() { seqs.removeAll() }

    @discardableResult
    mutating func report(_ s: SessionSummary, seq: Int? = nil) -> Bool {
        report(s.id, working: s.working, pose: s.pose, asking: s.waitingOnYou, seq: seq)
    }

    /// The state of conversation `id`. `member` is its row in a swarm, if it is in one; `pinAsking` the
    /// chat list's pin of a worker that asked, which is all the app knows before either arrives.
    func state(_ id: String, member: (state: String, pose: String?)? = nil, pinAsking: Bool = false) -> AgentState? {
        // Archive only files an agent away, and a post or a message wakes it again: a conversation that
        // says it is in a turn is not stopped, whatever an older member row still says.
        if let member, member.state == "stopped" || member.state == "killed",
           !(reports[id].map { $0.working || $0.asking } ?? false) { return .stopped }
        if let r = reports[id] {
            if r.asking { return .asking }
            return AgentState.live(pose: r.pose, working: r.working) ?? .idle
        }
        if let member { return AgentState(member: member.state, pose: member.pose) }
        return pinAsking ? .asking : nil
    }
}

extension AgentStates {
    /// Sets only whether `id` waits on a question, keeping what else it last reported: a coordinator's row
    /// names its asking workers (`asking_workers`) before any of them reported anything here. A worker
    /// with no report yet is only ever marked asking, never idle. Returns whether anything changed.
    @discardableResult
    mutating func asking(_ id: String, _ asking: Bool, seq: Int? = nil) -> Bool {
        let r = reports[id]
        guard r != nil || asking, r?.asking != asking else { return false }
        return report(id, working: r?.working ?? false, pose: r?.pose, asking: asking, seq: seq)
    }
}

/// Workers waiting on a question, by the coordinator they work for (app-bugs#100). The chat list floats an
/// unpinned one under its coordinator's row until it is answered, so the user sees who asks even before he
/// opened that group and when the worker runs on another machine. It is never a pin: nothing here is
/// written to `pinned_workers`, the menu still offers Pin, and the Overview's order does not read it.
///
/// Who works for whom comes from the coordinator's row (`asking_workers`, which swarmd completes with the
/// workers of other machines) and from each worker's own report (its `swarm`); whether one still asks is
/// `AgentStates`, like every other mark.
struct AskingWorkers: Equatable {
    struct Owner: Hashable {
        var coord: String
        var name: String
    }

    private(set) var owners: [String: Owner] = [:]

    func coordinator(of id: String) -> String? { owners[id]?.coord }

    /// Learns from what a conversation says of itself. Returns the coordinators whose asking workers may have changed.
    mutating func learn(_ s: SessionSummary) -> Set<String> {
        var touched: Set<String> = []
        for w in s.askingWorkers ?? [] where w.id != s.id {
            let name = w.name.isEmpty ? (owners[w.id]?.name ?? "worker") : w.name
            if owners[w.id] != Owner(coord: s.id, name: name) { owners[w.id] = Owner(coord: s.id, name: name) }
            touched.insert(s.id)
        }
        if s.askingWorkers != nil { touched.insert(s.id) }
        if let coord = s.swarm, !coord.isEmpty, coord != s.id, !s.isSubagent {
            let name = s.title.isEmpty ? (owners[s.id]?.name ?? "worker") : s.title
            if let old = owners[s.id]?.coord, old != coord { touched.insert(old) }
            owners[s.id] = Owner(coord: coord, name: name)
            touched.insert(coord)
        }
        return touched
    }

    /// The asking workers of `coord`: its loaded swarm's members (`members`, with their own names) first,
    /// then those learned here. `state` is `AppModel.agentState`; an archived member never shows.
    /// `previous` keeps the order rows already show in: a new one is only ever added below.
    func of(_ coord: String, members: [Member], previous: [PinnedWorker] = [],
            state: (String, Member?) -> AgentState?) -> [PinnedWorker] {
        var now: [PinnedWorker] = []
        var seen: Set<String> = [coord]
        for m in members where !m.isSubagent {
            guard let id = m.conversation, seen.insert(id).inserted else { continue }
            if state(id, m) == .asking { now.append(PinnedWorker(id: id, name: m.label, asking: true)) }
        }
        for (id, o) in owners.sorted(by: { $0.key < $1.key }) where o.coord == coord && seen.insert(id).inserted {
            if state(id, nil) == .asking { now.append(PinnedWorker(id: id, name: o.name, asking: true)) }
        }
        let byID = Dictionary(now.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        let kept = previous.compactMap { byID[$0.id] }
        let keptIDs = Set(kept.map(\.id))
        return kept + now.filter { !keptIDs.contains($0.id) }
    }

    /// What the chat list floats under a coordinator: its asking workers that are not pinned there. A
    /// pinned one lights its own pinned row instead, never a second row.
    static func floating(_ asking: [PinnedWorker], pinned: [PinnedWorker]) -> [PinnedWorker] {
        let pins = Set(pinned.map(\.id))
        return asking.filter { !pins.contains($0.id) }
    }
}
