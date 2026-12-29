import Foundation
import Observation
import UserNotifications
import UIKit
import Network

/// Everything the app shows, kept current from swarmd and the runner's event stream.
@MainActor
@Observable
final class AppModel {
    /// The settings sheet on iPhone and iPad (the Mac opens its Settings window instead).
    var showSettings = false
    /// The bug report being written (`BugReport`), shown as a sheet over the window.
    var bugDraft: BugDraft?
    /// Local optimistic read watermarks so unread dots vanish instantly before the `/read` round-trip.
    private var optimisticReadAt: [String: Double] = [:]
    @ObservationIgnored private var lastReadPostedAt: [String: Date] = [:]

    // MARK: Flat 2-level Pin Tree (single source of truth from swarmd)

    /// All pinned sessions (`pin == "toplevel"` and `pin == "<host_agent_name>"`).
    var sessions: [SessionSummary] = [] {
        didSet { indexSessions(was: oldValue) }
    }
    /// Top-level pinned sessions in manual `pin_order` order.
    private(set) var topLevelPins: [SessionSummary] = []
    private(set) var projectOrder: [String] = []
    @ObservationIgnored private var savingProjects = false
    @ObservationIgnored private var projectRevision = 0
    @ObservationIgnored private var hubOrdersProjects = false
    private var pendingOrderKey: String { "pendingProjectOrder." + base }

    var sidebarProjects: [(name: String, hosts: [SessionSummary])] {
        SidebarFolds.projects(topLevelPins, project: { SidebarFolds.project(of: $0.cwd) }, order: projectOrder)
    }

    func moveProjects(_ order: [String]) {
        let visible = sidebarProjects.map(\.name)
        guard order != visible, order.count == visible.count, Set(order) == Set(visible) else { return }
        projectOrder = order
        projectRevision += 1
        UserDefaults.standard.set(order, forKey: "sidebarProjectOrder." + base)
        UserDefaults.standard.set(order, forKey: pendingOrderKey)
        saveProjectOrder()
    }

    /// Serialize consecutive drags. Keep the latest intent through disconnects and older hubs.
    private func saveProjectOrder() {
        guard hubOrdersProjects, !savingProjects,
              let pending = UserDefaults.standard.stringArray(forKey: pendingOrderKey) else { return }
        let key = pendingOrderKey
        let client = api
        savingProjects = true
        Task {
            defer {
                savingProjects = false
                if key != pendingOrderKey || UserDefaults.standard.stringArray(forKey: key) != pending {
                    saveProjectOrder()
                }
            }
            do {
                try await client.post("/v1/projects/reorder", ["order": pending], timeout: 12)
                if UserDefaults.standard.stringArray(forKey: key) == pending {
                    UserDefaults.standard.removeObject(forKey: key)
                }
                projectRevision += 1
                try? await refreshList()
            } catch {
                if case APIError.status(400, _) = error,
                   UserDefaults.standard.stringArray(forKey: key) == pending {
                    UserDefaults.standard.removeObject(forKey: key)
                    try? await refreshList()
                }
                lastError = error.localizedDescription
            }
        }
    }

    /// Children pinned under each top-level host session id, in manual `pin_order` order.
    private(set) var childrenByHostID: [String: [SessionSummary]] = [:]
    /// Child session id -> host session id, for O(1) parent lookup.
    private(set) var hostByChildID: [String: String] = [:]

    /// The chat list's rows by id, observed per row (`Keyed`): `summary(_:)` is read by every chat
    /// view, header and pane, and none of them should wake when another chat's row changes.
    private let listed = Keyed<SessionSummary>()
    /// What `summary(_:)` answers, by id: kept apart from `details` so that a view showing a chat's
    /// title or icon is not woken by every item streamed into its transcript.
    private let summaries = Keyed<SessionSummary>()

    private func refreshSummary(_ id: String) {
        let row = listed.peek(id)
        guard var s = details.peek(id)?.state.summary else {
            summaries[id] = row
            return
        }
        if let t = row?.title, !t.isEmpty { s.title = t }
        if let row {
            s.pin = row.pin
            s.pinOrder = row.pinOrder
            s.pinFolded = row.pinFolded
            s.hasSubs = row.hasSubs
        }
        summaries[id] = s
    }

    /// Resolves a board agent name (used in `pin == "<host_agent_name>"`) to its session id.
    func sessionID(forAgentName name: String) -> String? {
        if let sid = boardIDs.first(where: { $0.value == name })?.key { return sid }
        if let sid = boardLabels[name]?.session { return sid }
        if listed.peek(name) != nil { return name }
        return nil
    }

    /// Resolves a host session id to the string accepted by `pin` and `POST /v1/pins/reorder` (`host`).
    func hostKey(for sessionID: String) -> String {
        boardIDs[sessionID] ?? sessionID
    }

    /// Children pinned under `hostID` in manual `pin_order` order.
    func pinnedChildren(of hostID: String) -> [SessionSummary] {
        childrenByHostID[hostID] ?? []
    }

    func hostSessionID(of childID: String) -> String? {
        hostByChildID[childID]
    }

    func isPinned(_ id: String) -> Bool {
        if let s = listed[id] { return s.isPinned }
        if let s = details[id]?.state { return (s.pin ?? "none") != "none" }
        return false
    }

    func isPinnedTopLevel(_ id: String) -> Bool {
        if let s = listed[id] { return s.isPinnedTopLevel }
        if let s = details[id]?.state { return s.pin == "toplevel" }
        return false
    }

    func isFolded(_ hostID: String) -> Bool {
        listed[hostID]?.isFolded == true
    }

    /// Pin state string (`"none"`, `"toplevel"`, or `"<host_agent_name>"`).
    func pinState(of id: String) -> String {
        if let s = listed[id] { return s.pinValue }
        if let p = details[id]?.state.pin, !p.isEmpty { return p }
        return "none"
    }

    private func pinSort(_ a: SessionSummary, _ b: SessionSummary) -> Bool {
        let oa = a.pinOrder ?? 0
        let ob = b.pinOrder ?? 0
        if oa != ob { return oa < ob }
        let na = boardIDs[a.id] ?? a.id
        let nb = boardIDs[b.id] ?? b.id
        if na != nb { return na < nb }
        return a.id < b.id
    }

    /// Rebuilds the 2-level pin tree and per-row `listed` cache, writing only when changed.
    private func indexSessions(was: [SessionSummary]) {
        let now = Set(sessions.map(\.id))
        for old in was where !now.contains(old.id) { listed[old.id] = nil }
        for s in sessions { listed[s.id] = s }

        let tops = sessions.filter(\.isPinnedTopLevel).sorted(by: pinSort)
        let topIDs = Set(tops.map(\.id))

        var nameToTopID: [String: String] = [:]
        for t in tops {
            if let agentName = boardIDs[t.id], !agentName.isEmpty { nameToTopID[agentName] = t.id }
            nameToTopID[t.id] = t.id
        }
        for (name, bl) in boardLabels {
            if let sid = bl.session, topIDs.contains(sid), nameToTopID[name] == nil {
                nameToTopID[name] = sid
            }
        }

        var kids: [String: [SessionSummary]] = [:]
        var hostMap: [String: String] = [:]
        for s in sessions {
            guard let hostName = s.pinHostName, let hostID = nameToTopID[hostName], hostID != s.id else { continue }
            kids[hostID, default: []].append(s)
            hostMap[s.id] = hostID
        }
        for hostID in kids.keys {
            kids[hostID]?.sort(by: pinSort)
        }

        if topLevelPins != tops { topLevelPins = tops }
        if childrenByHostID != kids { childrenByHostID = kids }
        if hostByChildID != hostMap { hostByChildID = hostMap }
    }

    /// Board id of each conversation that is an agent on the board, by conversation id: what agents
    /// address it by, so what Copy ID copies.
    var boardIDs: [String: String] = [:] {
        didSet {
            if boardIDs != oldValue {
                indexSessions(was: sessions)
            }
        }
    }
    /// Every board agent's display name and conversation by board id (`Mentions`), for `agentRef`.
    var boardLabels: [String: BoardLabel] = [:] {
        didSet {
            if boardLabels != oldValue {
                indexSessions(was: sessions)
            }
        }
    }
    /// The board id of each conversation an agent left behind (a move to another engine or machine), by that
    /// retired conversation's id: what an older `conversation://<id>` in a message still points at.
    var boardRetired: [String: String] = [:]

    func isInTurn(_ id: String) -> Bool {
        if details[id]?.state.working == true { return true }
        if let st = agentState(id), st == .working || st == .speaking { return true }
        return listed[id]?.working == true
    }

    // MARK: Marks

    /// The mark each conversation last showed, kept on the device so an agent draws the same mark at launch.
    @ObservationIgnored private var savedLooks: [String: [String]] =
        UserDefaults.standard.dictionary(forKey: "agentLooks") as? [String: [String]] ?? [:]

    /// An agent's mark by its conversation id. Every native view and every page that draws an agent
    /// gets the mark here (or from `looks(of:)` for peers) and nowhere else, so one agent has
    /// one mark everywhere. What nobody picked by hand is drawn from the agent's board id alone
    /// (`Looks`), so it holds through restarts and engine changes; a chat that is no agent draws
    /// from its conversation id.
    func look(of id: String) -> Look {
        if Self.isPendingNew(id) { return Look(hex: "#8E8E93") }
        if let s = summary(id) {
            if s.isSubagent, let parentID = details.peek(id)?.state.swarm {
                var l = look(of: parentID)
                l.hollow = true
                return l
            }
            return Looks.session(s, agent: boardIDs[id])
        }
        if let p = peer(for: id) {
            let parentLook = p.parentConversation.flatMap { $0 != id ? look(of: $0) : nil }
            return Looks.peer(p, parentLook: parentLook)
        }
        if let saved = savedLooks[id], saved.count == 3 { return Look(shape: saved[0], face: saved[1], hex: saved[2]) }
        if let agent = boardIDs[id] { return Look(shape: Look.firstWorkerShape(agent), face: Look.autoFace(agent), hex: Look.autoColor(agent)) }
        return Look(hex: Look.autoColor(id))
    }

    func hasSavedLook(_ id: String) -> Bool { savedLooks[id]?.count == 3 }

    /// Every peer's mark in a session's peer list, by peer name.
    func looks(of peers: [PeerAgent], parentID: String? = nil) -> [String: Look] {
        let parentLook = parentID.map { look(of: $0) }
        return Looks.peers(peers, parentLook: parentLook)
    }

    // MARK: Agent references

    /// The one resolver from an @id, a board id, a conversation id or a display name to the agent,
    /// for every native surface that shows an agent named in text (previews, tool rows, subtitles).
    /// Pass `byLabel: false` when resolving `@id` mentions so a coincidental display name cannot
    /// hijack an unrelated agent (app-bugs#381).
    func agentRef(_ token: String, byLabel: Bool = true) -> AgentRef {
        let id = token.hasPrefix("@") ? String(token.dropFirst()) : token
        if id.lowercased() == "user" {
            return AgentRef(id: "user", name: "User", conversation: nil,
                            look: Look(shape: "cercle", face: "heureux", hex: "#007AFF"), known: true)
        }
        var conv: String?
        var board = id
        if let name = boardIDs[id] { conv = id; board = name }
        else if let c = boardIDs.first(where: { $0.value == id })?.key { conv = c }
        else if let name = boardRetired[id] { board = name }
        else if byLabel, let a = boardLabels.first(where: { $0.value.label == id }) { board = a.key; conv = a.value.session }
        if conv == nil, let s = boardLabels[board]?.session { conv = s }
        let label = conv.flatMap { peer(for: $0)?.label } ?? boardLabels[board]?.label
            ?? conv.flatMap { summary($0) }.map { plain($0.title) }.flatMap { $0.isEmpty ? nil : $0 }
        guard let conv else {
            if let label { return AgentRef(id: board, name: label, conversation: nil, look: Look(hex: "#8E8E93"), known: true) }
            return AgentRef(id: id, name: id, conversation: nil, look: Look(hex: "#8E8E93"), known: false)
        }
        return AgentRef(id: board, name: label ?? board, conversation: conv, look: look(of: conv), known: true)
    }

    /// An @id, bare or alone in backticks (agents write `@id`); the backticks go with it.
    private static let agentIDPattern = try! NSRegularExpression(
        pattern: #"(?<![A-Za-z0-9_@./&#-])(`?)@([A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)\1"#)

    /// `text` split around the @ids of agents the app knows (`all`: every @id, as where the text is
    /// known to name agents, a board tool's target).
    func agentRuns(_ text: String, all: Bool = false) -> [(text: String, agent: AgentRef?)] {
        let ns = text as NSString
        var out: [(String, AgentRef?)] = []
        var last = 0
        for m in Self.agentIDPattern.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
            let ref = agentRef(ns.substring(with: m.range(at: 2)), byLabel: false)
            guard ref.known || all else { continue }
            if m.range.location > last { out.append((ns.substring(with: NSRange(location: last, length: m.range.location - last)), nil)) }
            out.append(("", ref))
            last = m.range.location + m.range.length
        }
        if last < ns.length { out.append((ns.substring(from: last), nil)) }
        return out
    }

    /// `text` with every agent's @id as its name, for a surface that only takes a string.
    func agentNames(_ text: String, all: Bool = false) -> String {
        agentRuns(text, all: all).map { $0.agent?.name ?? $0.text }.joined()
    }

    func setBoardLabels(_ rows: [String: BoardLabel]) {
        if boardLabels != rows { boardLabels = rows }
    }

    func setBoardRetired(_ rows: [String: String]) {
        if boardRetired != rows { boardRetired = rows }
    }

    private func rememberLooks(for peers: [PeerAgent], parentID: String) {
        guard !peers.isEmpty else { return }
        let looks = looks(of: peers, parentID: parentID)
        var changed = false
        for p in peers where !p.isSubagent {
            guard let conv = p.session, let look = looks[p.name] else { continue }
            let saved = [look.shape, look.face, look.hex]
            if savedLooks[conv] != saved { savedLooks[conv] = saved; changed = true }
        }
        if changed { UserDefaults.standard.set(savedLooks, forKey: "agentLooks") }
    }

    // MARK: Unread & Badge (strictly notifiable = pinned && not under folded host)

    /// RFC 1.2 notification eligibility:
    /// - `pin == "toplevel"` is always notifiable (folding hides children, never mutes the host), OR
    /// - `pin == "<host>"` where host is `toplevel` and `host.pin_folded == false`.
    /// Unpinned (`none`) and children under a folded host never notify and never count toward badge.
    func isNotifiable(_ s: SessionSummary) -> Bool {
        if s.isPinnedTopLevel { return true }
        guard let hostID = hostByChildID[s.id], let host = listed.peek(hostID) else { return false }
        return host.isPinnedTopLevel && !host.isFolded
    }

    func isUnread(_ s: SessionSummary) -> Bool {
        guard isNotifiable(s) else { return false }
        return (s.unreadAt ?? 0) > max(s.readAt ?? 0, optimisticReadAt[s.id] ?? 0)
    }

    var notifiableUnreadCount: Int {
        sessions.reduce(0) { $0 + (isUnread($1) ? 1 : 0) }
    }

    func syncBadge(force: Bool = false) {
        guard loadedOnce else { return }
        NotificationManager.shared.updateBadge(notifiableUnreadCount, force: force)
    }

    func markRead(_ id: String, force: Bool = false) {
        guard !id.isEmpty, !Self.isPendingNew(id) else { return }
        let idx = sessions.firstIndex(where: { $0.id == id })
        let existing = idx.map { sessions[$0] } ?? details[id]?.state.summary
        let wasUnread = existing.map { ( $0.unreadAt ?? 0 ) > max($0.readAt ?? 0, optimisticReadAt[id] ?? 0) } ?? false
        guard force || wasUnread else { return }

        let now = Date().timeIntervalSince1970
        let markTime = max(now, existing?.unreadAt ?? 0, existing?.effectiveSortAt ?? 0)
        optimisticReadAt[id] = max(optimisticReadAt[id] ?? 0, markTime)

        if let idx {
            sessions[idx].readAt = max(sessions[idx].readAt ?? 0, markTime)
        }
        if let detail = details[id] {
            details[id]?.state.readAt = max(detail.state.readAt ?? 0, markTime)
        }

        syncBadge(force: true)
        NotificationManager.shared.clearDelivered(sessionID: id)

        let lastPosted = lastReadPostedAt[id] ?? .distantPast
        if force || wasUnread || Date().timeIntervalSince(lastPosted) >= 1.0 {
            lastReadPostedAt[id] = Date()
            let deviceID = NotificationManager.deviceID
            let api = self.api
            Task {
                try? await api.markRead(id, deviceID: deviceID)
            }
        }
    }

    private func applyingOptimisticRead(_ s: SessionSummary) -> SessionSummary {
        var copy = s
        if let local = optimisticReadAt[s.id] {
            if let serverRead = copy.readAt, serverRead >= local {
                optimisticReadAt.removeValue(forKey: s.id)
            } else {
                copy.readAt = max(copy.readAt ?? 0, local)
            }
        }
        return copy
    }

    // MARK: Per-conversation Keyed stores

    /// Every loaded chat, by id. A view observes the chats it reads, not the others (`Keyed`).
    let details = Keyed<SessionDetail>()
    /// Interacted agents + running built-in subagents per conversation (`GET /v1/sessions/<id>/peers`).
    let peersBySession = Keyed<[PeerAgent]>()
    /// Incremented whenever `load(id, force: true)` replaces an already-loaded session detail so
    /// `ChatView` reconciles via a non-animated full snapshot instead of a mass animated patch.
    var detailSnapshotVersion: [String: Int] = [:]

    /// What every conversation's own runner last said it is doing: the single source of each agent's mark.
    @ObservationIgnored private var agentStates = AgentStates()
    private var agentStatesVersion = 0

    private func report(_ s: SessionSummary, seq: Int?) {
        let wasWorking = agentStates.reports[s.id]?.working == true
        if agentStates.report(s, seq: seq) {
            agentStatesVersion += 1
            if wasWorking && !s.working {
                // A peer may finish without posting a message. Refresh its last work once, off the stream path.
                Mentions.invalidate()
                for id in visibleSessionIDs where peersBySession.peek(id)?.contains(where: { $0.session == s.id }) == true {
                    Task { await self.loadPeers(id) }
                }
            }
        }
    }

    var artifactsBySession: [String: [ArtifactSummary]] = [:]
    /// What each conversation's agent reports with the board's `progress` tool.
    var progressBySession: [String: WorkProgress] = [:]
    /// Notices the engine reported beside each conversation's working avatar (per-chat `Keyed`).
    let liveSummaries = Keyed<LiveSummary>()
    var meta: Meta?
    var connected = false { didSet { if connected != oldValue { updateConnectionTrouble() } } }
    var reconnecting = false { didSet { if reconnecting != oldValue { updateConnectionTrouble() } } }
    var lastError: String?
    var loadedOnce = false
    /// True once the link has stayed down for `troubleDelay` seconds straight.
    private(set) var connectionTrouble = false
    @ObservationIgnored private var troubleTask: Task<Void, Never>?
    private static let troubleDelay: Duration = .seconds(3)
    private var linkDown: Bool { reconnecting || !connected }

    private func updateConnectionTrouble() {
        guard linkDown else {
            troubleTask?.cancel()
            troubleTask = nil
            if connectionTrouble { connectionTrouble = false }
            return
        }
        guard !connectionTrouble, troubleTask == nil else { return }
        troubleTask = Task { [weak self] in
            try? await Task.sleep(for: Self.troubleDelay)
            guard let self, !Task.isCancelled else { return }
            self.troubleTask = nil
            if self.linkDown { self.connectionTrouble = true }
        }
    }

    /// Unsent composer text keyed by session id (empty string for Home).
    var drafts: [String: String] = [:]
    /// Bumped whenever a failed background notification reply injects a draft.
    var draftRevision = 0
    /// Currently visible conversation ids (main column + right pane); ref-counted across transitions.
    @ObservationIgnored private var visibleCounts: [String: Int] = [:]
    /// Per-session auto-retry tasks for visible chats currently stuck on an offline mirror snapshot.
    @ObservationIgnored private var offlineRetryTasks: [String: Task<Void, Never>] = [:]
    var visibleSessionIDs: Set<String> { Set(visibleCounts.keys) }

    func retainVisible(_ id: String) {
        visibleCounts[id, default: 0] += 1
        touchDetail(id)
        if details[id]?.state.offline == true {
            stale.insert(id)
            scheduleOfflineRetry(id)
        }
        if NotificationManager.shared.isAppActive {
            markRead(id)
        }
    }

    func releaseVisible(_ id: String) {
        guard let n = visibleCounts[id] else { return }
        if n <= 1 {
            visibleCounts.removeValue(forKey: id)
            cancelOfflineRetry(id)
        } else {
            visibleCounts[id] = n - 1
        }
    }

    private func cancelOfflineRetry(_ id: String) {
        offlineRetryTasks.removeValue(forKey: id)?.cancel()
    }

    /// Gently re-fetches a visible conversation that fell back to an offline Mirror snapshot so a brief
    /// runner reconnect (3–15 s) clears "Machine offline" automatically without manual reload.
    private func scheduleOfflineRetry(_ id: String) {
        guard visibleCounts[id] != nil, details[id]?.state.offline == true else { return }
        guard offlineRetryTasks[id] == nil else { return }
        offlineRetryTasks[id] = Task { [weak self] in
            let delays: [Double] = [3, 4, 5, 8, 12, 15]
            var step = 0
            while !Task.isCancelled {
                let delay = delays[min(step, delays.count - 1)]
                step += 1
                try? await Task.sleep(for: .seconds(delay))
                guard !Task.isCancelled, let self else { return }
                guard self.visibleCounts[id] != nil, self.details[id]?.state.offline == true else { break }
                if self.loading[id] == nil {
                    await self.load(id, force: true)
                }
                guard !Task.isCancelled else { return }
                if self.details[id]?.state.offline != true { break }
            }
            if !Task.isCancelled {
                self?.offlineRetryTasks.removeValue(forKey: id)
            }
        }
    }

    /// Pulls any unsent text saved by a failed lock-screen / background notification Reply into `drafts`.
    func consumePendingNotificationDrafts() {
        let d = UserDefaults.standard
        guard let saved = d.dictionary(forKey: NotificationConstants.pendingDraftsKey) as? [String: String],
              !saved.isEmpty else { return }
        var changed = false
        for (sid, text) in saved where !text.isEmpty {
            let current = drafts[sid]?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if current.isEmpty {
                drafts[sid] = text
            } else if current != text {
                drafts[sid] = current + "\n" + text
            }
            changed = true
        }
        d.removeObject(forKey: NotificationConstants.pendingDraftsKey)
        if changed { draftRevision += 1 }
    }

    /// A model picked in the new-conversation composer, for the next conversation only.
    var newModel: String?
    static func isClaudeMode(_ mode: String) -> Bool {
        mode == "claude" || mode.hasPrefix("claude-")
    }
    static func isCodexMode(_ mode: String) -> Bool {
        mode == "codex" || mode.hasPrefix("codex-")
    }
    static func isAgyAccountMode(_ mode: String) -> Bool {
        mode == "antigravity" || mode.hasPrefix("antigravity-")
    }

    var newMode: String {
        didSet {
            UserDefaults.standard.set(newMode, forKey: "newMode")
            if newMode != oldValue { newModel = nil }
        }
    }
    private var newEngine: EngineAccount? {
        let meta = newMeta
        if let eng = meta?.resolvedClaudeEngines.first(where: { $0.id == newMode }) {
            return eng
        }
        if let eng = meta?.resolvedCodexEngines.first(where: { $0.id == newMode }) {
            return eng
        }
        return meta?.resolvedAgyEngines.first(where: { $0.id == newMode })
    }
    var newModels: [ModelInfo] {
        let meta = newMeta
        if let eng = newEngine { return eng.models }
        if Self.isClaudeMode(newMode) { return meta?.resolvedClaudeEngines.first?.models ?? [] }
        if Self.isCodexMode(newMode) { return meta?.resolvedCodexEngines.first?.models ?? [] }
        return meta?.models ?? []
    }
    var newDefaultModel: String? {
        let meta = newMeta
        if let eng = newEngine { return eng.model }
        if Self.isClaudeMode(newMode) { return meta?.resolvedClaudeEngines.first?.model }
        if Self.isCodexMode(newMode) { return meta?.resolvedCodexEngines.first?.model }
        return meta?.model
    }

    // MARK: Where a new conversation runs

    /// The machine a new conversation starts on; nil lets the hub choose (Auto). Kept across conversations.
    var newMachine: String? = UserDefaults.standard.string(forKey: "newMachine").flatMap { $0.isEmpty ? nil : $0 } {
        didSet {
            guard newMachine != oldValue else { return }
            UserDefaults.standard.set(newMachine, forKey: "newMachine")
            // A folder or model of one machine need not exist on another.
            newCwd = nil
            newModel = nil
            Task { await loadMachineMeta(newMachine) }
        }
    }
    /// The folder a new conversation starts in (`~/…`); nil is the machine's default. Kept across conversations.
    var newCwd: String? = UserDefaults.standard.string(forKey: "newCwd").flatMap { $0.isEmpty ? nil : $0 } {
        didSet { if newCwd != oldValue { UserDefaults.standard.set(newCwd, forKey: "newCwd") } }
    }
    /// Every machine the hub knows (`/v1/machines`), refreshed with meta and when the chooser opens.
    var machines: [MachineInfo] = []
    /// Each machine's own meta (`/v1/meta?machine=`), for a new conversation started there.
    var machineMetas: [String: Meta] = [:]

    /// The meta a new conversation's pickers use: the chosen machine's, or the hub's default machine's for Auto.
    var newMeta: Meta? { newMachine.flatMap { machineMetas[$0] } ?? meta }

    /// The folders offered for a new conversation, on the chosen machine (or the default one for Auto).
    var newFolders: [Meta.Folder] { newMeta?.folders ?? [] }

    /// What the new conversation's header says about where it will run: "Auto · Research".
    var newPlaceLabel: String {
        let folder: String
        if let cwd = newCwd {
            folder = Place.tilde(cwd)
        } else {
            folder = newFolders.first?.name ?? "Default folder"
        }
        return "\(newMachine ?? "Auto") · \(folder)"
    }

    func refreshMachines() async {
        if let list = try? await api.machines(), list != machines { machines = list }
    }

    func loadMachineMeta(_ machine: String?) async {
        guard let machine, !machine.isEmpty else { return }
        if let m = try? await api.meta(machine: machine) { machineMetas[machine] = m }
    }

    /// Where a conversation runs, for its header: "pslab-a800 · ~/Research/X".
    func placeLabel(_ id: String) -> String? {
        if Self.isPendingNew(id) {
            guard let p = pendingNew[id] else { return details[id] == nil ? nil : newPlaceLabel }
            let folder = p.cwd.map(Place.tilde) ?? newFolders.first?.name ?? "Default folder"
            return "\(p.machine ?? "Auto") · \(folder)"
        }
        let state = details[id]?.state
        let machine = state?.machine ?? summary(id)?.machine ?? API.machine(of: id)
        let place = Place.label(machine: machine, cwd: state?.cwd ?? summary(id)?.cwd)
        // Work in the folder not on GitHub yet: told to the user here, never to the agent.
        let unsynced = state != nil ? state?.unsynced : summary(id)?.unsynced
        guard unsynced != nil else { return place }
        return [place, "未同步"].compactMap { $0 }.joined(separator: " · ") // design-lint: allow (same separator as Place.label)
    }

    // MARK: Model picker (ModelPicker.swift)

    /// New chats take the account with the most left (Auto) unless the user pinned one in the picker.
    var newAuto: Bool = UserDefaults.standard.object(forKey: "newAuto") as? Bool ?? true {
        didSet { UserDefaults.standard.set(newAuto, forKey: "newAuto") }
    }
    /// Every account's plan as `/v1/usage` last said, for the picker and its chip.
    var pickerUsage: Usage?
    @ObservationIgnored private var pickerUsageAt: Date?

    var pickerCatalog: PickerCatalog { PickerCatalog(meta: meta, usage: pickerUsage) }
    /// The new conversation's catalog: the chosen machine's engines and models.
    var newPickerCatalog: PickerCatalog { PickerCatalog(meta: newMeta, usage: pickerUsage) }

    /// The hub caches usage for a minute; the picker asks at most that often.
    func refreshPickerUsage(force: Bool = false) async {
        if !force, let at = pickerUsageAt, Date().timeIntervalSince(at) < 60 { return }
        pickerUsageAt = Date()
        if let usage = try? await api.usage(), usage != pickerUsage {
            pickerUsage = usage
            await UsageResetReminders.schedule(for: usage.accounts)
        }
    }

    /// The new-chat mode for an engine slot: Antigravity's first account is the plain `chat` mode.
    func newChatMode(forSlot slot: String) -> String {
        slot == newMeta?.resolvedAgyEngines.first?.id ? "chat" : slot
    }

    private func slot(forNewMode mode: String) -> String {
        if mode == "chat" { return newMeta?.resolvedAgyEngines.first?.id ?? "antigravity" }
        return mode
    }

    var homeSelection: PickerSelection? {
        let catalog = newPickerCatalog
        var slot = slot(forNewMode: newMode)
        if catalog.account(slot) == nil, let first = catalog.kinds.first.flatMap({ catalog.accounts($0).first }) { slot = first.id }
        let kind = EngineKind.of(slot: slot)
        guard let m = newModel ?? newDefaultModel ?? catalog.account(slot)?.models.first?.id else { return nil }
        return PickerSelection(kind: kind, slot: newAuto ? nil : slot, model: m)
    }

    func applyHome(_ sel: PickerSelection) {
        let catalog = newPickerCatalog
        guard let slot = sel.slot ?? catalog.best(sel.kind, model: sel.model) else { return }
        newAuto = sel.slot == nil
        let mode = newChatMode(forSlot: slot)
        if newMode != mode { newMode = mode }
        newModel = sel.model
    }

    /// The mode a new chat starts in: with Auto, the account that has the most left right now.
    var resolvedNewMode: String {
        guard newAuto, let sel = homeSelection, let best = newPickerCatalog.best(sel.kind, model: sel.model) else { return newMode }
        return newChatMode(forSlot: best)
    }

    func chatSelection(_ id: String) -> PickerSelection? {
        let state = details[id]?.state
        let source = state?.source ?? summary(id)?.source
        let kind = EngineKind.of(source: source)
        let slot = state?.account ?? pickerCatalog.accounts(kind).first?.id
        guard let m = state?.model ?? summary(id)?.model else { return nil }
        return PickerSelection(kind: kind, slot: slot, model: m)
    }

    func chip(_ sel: PickerSelection?, models: [ModelInfo], new: Bool = false) -> ModelChip? {
        guard let sel else { return nil }
        return (new ? newPickerCatalog : pickerCatalog).chip(sel, models: models)
    }

    /// Another account of the conversation's engine (kept in place), or another engine: the agent then moves to a
    /// new conversation that picks up from its record, and the app follows it there.
    func switchEngine(_ id: String, slot: String, model m: String) async {
        let agent = boardIDs[id]
        await attempt {
            let moved = try await api.setEngine(id, engine: slot, model: m)
            if moved, let agent {
                followHandoff(from: id, agent: agent)
            } else {
                details[id]?.state.account = slot
                details[id]?.state.model = m
                if let i = sessions.firstIndex(where: { $0.id == id }) { sessions[i].model = m }
            }
        }
    }

    /// The agent's new conversation exists once its runner started it (a few seconds): open it in place of the old.
    private func followHandoff(from id: String, agent: String) {
        Task { [weak self] in
            for _ in 0..<40 {
                try? await Task.sleep(for: .seconds(1.5))
                guard let self else { return }
                try? await self.refreshList()
                if let next = self.boardIDs.first(where: { $0.value == agent && $0.key != id })?.key {
                    self.createdNew[id] = next
                    return
                }
            }
        }
    }

    var base: String {
        didSet {
            UserDefaults.standard.set(base, forKey: "base")
            hubOrdersProjects = false
            projectOrder = []
            restart()
            NotificationManager.shared.syncPushRegistrationIfNeeded()
        }
    }
    var token: String {
        didSet {
            UserDefaults.standard.set(token, forKey: "token")
            restart()
            NotificationManager.shared.syncPushRegistrationIfNeeded()
        }
    }

    private var boot = ""
    private var seq = 0
    private var loop: Task<Void, Never>?
    private var loading: [String: Task<Void, Never>] = [:]
    private var loadGeneration: [String: Int] = [:]
    private var loadingOlder = Set<String>()
    private var loadingPeers = Set<String>()
    /// Sessions invalidated by a reset or a stream gap. Keep the cache visible while fetching.
    private var stale = Set<String>()
    @ObservationIgnored private var watermarks = StreamWatermarks()
    @ObservationIgnored private var pendingSSEDuringLoad: [String: [(seq: Int?, upsert: [Item], remove: [String])]] = [:]
    @ObservationIgnored private var pendingStateDuringLoad: [String: (seq: Int?, state: SessionState)] = [:]
    @ObservationIgnored private var pendingProgressDuringLoad: [String: (seq: Int?, progress: WorkProgress?)] = [:]
    @ObservationIgnored private var itemsSinceState = Set<String>()
    @ObservationIgnored private var detailAccessOrder: [String] = []
    @ObservationIgnored private let maxCachedDetails = 150
    private var warmCount: Int { Cellular.now ? 15 : 40 }
    @ObservationIgnored private let warmStaleCount = 12
    @ObservationIgnored private nonisolated(unsafe) var memoryWarningObserver: NSObjectProtocol?
    @ObservationIgnored private nonisolated(unsafe) var prefsObserver: NSObjectProtocol?
    private var localSeq = 0
    private var unsent: [String: (String, String, [Attachment], Bool)] = [:]
    @ObservationIgnored private var awaitingReply: [String: Date] = [:]
    @ObservationIgnored private var removedItems = Set<String>()
    var failed: [String: String] = [:]

    var api: API {
        #if DEBUG
        if let deadBase { return API(base: deadBase, token: token) }
        #endif
        return API(base: base, token: token)
    }
    #if DEBUG
    @ObservationIgnored private var deadBase: String?
    #endif

    init() {
        _ = Cellular.now
        Task.detached(priority: .background) { ChatMediaCache.trimDisk() }
        let d = UserDefaults.standard
        base = API.configuredBase
        token = API.configuredToken
        let savedMode = d.string(forKey: "newMode") ?? "chat"
        newMode = (Self.isClaudeMode(savedMode) || Self.isCodexMode(savedMode) || Self.isAgyAccountMode(savedMode)) ? savedMode : "chat"
        Looks.sessionLook = { [weak self] id in self.flatMap { m in m.summary(id).map { Looks.session($0, agent: m.boardIDs[id]) } } }
        details.onChange = { [weak self] id in self?.refreshSummary(id) }
        listed.onChange = { [weak self] id in self?.refreshSummary(id) }
        prefsObserver = NotificationCenter.default.addObserver(
            forName: UserDefaults.didChangeNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.pushSharedPrefs() }
        }
        memoryWarningObserver = NotificationCenter.default.addObserver(
            forName: UIApplication.didReceiveMemoryWarningNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated { self?.handleMemoryWarning() }
        }
    }

    deinit {
        if let prefsObserver { NotificationCenter.default.removeObserver(prefsObserver) }
        if let memoryWarningObserver {
            NotificationCenter.default.removeObserver(memoryWarningObserver)
        }
    }

    private func handleMemoryWarning() {
        MarkdownText.clearCaches()
        evictDetails(keepLimit: 4)
    }

    private func touchDetail(_ id: String) {
        detailAccessOrder.removeAll { $0 == id }
        detailAccessOrder.append(id)
    }

    private func evictDetails(keepLimit: Int? = nil) {
        let limit = keepLimit ?? maxCachedDetails
        guard details.count > limit else { return }
        let protected = visibleSessionIDs.union(unsent.values.map(\.0))
        var kept: [String] = []
        var remaining = details.count
        for id in detailAccessOrder {
            if remaining > limit, !protected.contains(id), details.peek(id) != nil {
                details[id] = nil
                watermarks.evictDetail(id)
                itemsSinceState.remove(id)
                stale.remove(id)
                remaining -= 1
            } else {
                kept.append(id)
            }
        }
        detailAccessOrder = kept
    }

    // MARK: Connection

    func start() {
        Telemetry.shared.api = { [weak self] in self?.api ?? API(base: API.defaultBase, token: API.defaultToken) }
        VoiceDrafts.shared.api = { [weak self] in self?.api ?? API(base: API.defaultBase, token: API.defaultToken) }
        guard loop == nil else { return }
        updateConnectionTrouble()
        CrashReport.sendPending(api)
        loop = Task { [weak self] in await self?.run() }
    }

    func pauseForBackground() {
        loop?.cancel()
        loop = nil
    }

    func restart(fresh: Bool = false) {
        loop?.cancel()
        loop = nil
        if fresh {
            boot = ""
            watermarks.reset()
            agentStates.restartStream()
        }
        if loadedOnce {
            reconnecting = true
            lastError = nil
        }
        start()
    }

    private func run() async {
        var delay: Double = 1
        var needBootstrap = true
        while !Task.isCancelled {
            do {
                if needBootstrap {
                    if loadedOnce && lastError == nil { reconnecting = true }
                    let held = (boot: boot, seq: seq, loaded: loadedOnce)
                    let started = Date()
                    // The chats on screen are fetched again at once, beside the list. They used to wait for the
                    // list, meta and their peers, and the stream for all of that (2–6 s on the phone).
                    let onScreen: Set<String> = held.loaded ? visibleSessionIDs.filter { details[$0] != nil || failed[$0] != nil } : []
                    let shown = Task { [weak self] in
                        await withTaskGroup(of: Void.self) { group in
                            for id in onScreen { group.addTask { await self?.load(id, force: true) } }
                        }
                    }
                    try await refreshList()
                    let listMs = Date().timeIntervalSince(started) * 1000
                    let resumed = StreamWatermarks.canResume(
                        heldBoot: held.boot,
                        heldSeq: held.seq,
                        loaded: held.loaded,
                        currentBoot: boot,
                        currentSeq: seq
                    )
                    // A resumed stream replays everything missed. Otherwise it starts a little before the list's
                    // number, so what changed between the on-screen snapshots (asked for before the list) and the
                    // list is replayed too; the watermarks drop what a snapshot already has.
                    seq = StreamWatermarks.reconnectStart(heldSeq: held.seq, listSeq: seq, resumed: resumed, loaded: held.loaded)
                    let replayFrom = seq
                    if meta == nil {
                        await refreshMeta()
                    } else {
                        Task { [weak self] in await self?.refreshMeta() }
                    }
                    Task { [weak self] in
                        await shown.value
                        guard let self else { return }
                        if held.loaded {
                            Telemetry.log("resume", ms: Date().timeIntervalSince(started) * 1000,
                                          ["list_ms": (listMs * 10).rounded() / 10, "resumed": resumed, "chats": onScreen.count])
                        }
                        await self.refreshAfterReconnect(everything: !resumed, shown: onScreen, replayFrom: replayFrom)
                        await self.warmDetails()
                    }
                    needBootstrap = false
                }
                connected = true
                reconnecting = false
                lastError = nil
                delay = 1
                let streamStart = Date()
                var receivedAny = false
                for try await batch in api.events(since: seq, boot: boot) {
                    if Task.isCancelled { return }
                    receivedAny = true
                    applyBatch(batch)
                }
                if Date().timeIntervalSince(streamStart) >= 5 || receivedAny {
                    continue
                }
                needBootstrap = true
                connected = false
                reconnecting = loadedOnce && delay == 1
            } catch is CancellationError {
                return
            } catch {
                if Task.isCancelled { return }
                let firstDrop = connected || (loadedOnce && lastError == nil)
                needBootstrap = true
                connected = false
                reconnecting = firstDrop
                lastError = error.localizedDescription
                Telemetry.log("disconnect", ["error": error.localizedDescription, "retry_in": delay])
            }
            try? await Task.sleep(for: .seconds(delay))
            delay = min(delay * 2, 15)
        }
    }

    func isRefreshing(_ id: String) -> Bool {
        details[id] != nil && (stale.contains(id) || loading[id] != nil)
    }

    /// Loads pinned chats in the background in sidebar order so opening one is instant.
    private func warmDetails() async {
        var order: [String] = []
        var seen = Set<String>()
        func add(_ id: String) {
            guard !id.isEmpty, seen.insert(id).inserted else { return }
            order.append(id)
        }
        for top in topLevelPins {
            add(top.id)
            if !top.isFolded {
                for child in pinnedChildren(of: top.id) { add(child.id) }
            }
        }
        let ids = order.prefix(warmCount).enumerated().compactMap { i, id -> String? in
            if loading[id] != nil { return nil }
            if details.peek(id) == nil { return id }
            return i < warmStaleCount && stale.contains(id) ? id : nil
        }
        guard !ids.isEmpty else { return }
        await withTaskGroup(of: Void.self) { group in
            var queue = ids.makeIterator()
            for _ in 0..<3 {
                guard let id = queue.next() else { break }
                group.addTask { await self.load(id, force: self.details.peek(id) != nil, warm: true) }
            }
            while await group.next() != nil {
                if Task.isCancelled { return }
                guard let id = queue.next() else { continue }
                group.addTask { await self.load(id, force: self.details.peek(id) != nil, warm: true) }
            }
        }
    }

    private func refreshMeta() async {
        if let m = try? await api.meta() {
            meta = m
            API.mainMachine = m.machine
        }
        await refreshMachines()
        await loadMachineMeta(newMachine)
    }

    /// The rest of a reconnect, off the stream's path: the chats fetched with the list (`shown`) only again when
    /// their snapshot is older than where the stream starts, the other visible chats and their peers, and the
    /// recently opened ones.
    private func refreshAfterReconnect(everything: Bool, shown: Set<String>, replayFrom: Int) async {
        if everything {
            stale.formUnion(details.keys.filter { !shown.contains($0) })
        }
        let recent = detailAccessOrder.reversed().filter { !visibleSessionIDs.contains($0) }.prefix(6)
        Task {
            for id in recent where stale.contains(id) && loading[id] == nil {
                await load(id, force: true)
            }
        }
        await withTaskGroup(of: Void.self) { group in
            for id in visibleSessionIDs where details[id] != nil || failed[id] != nil {
                let fresh = shown.contains(id) && details[id] != nil && !watermarks.detailBehind(id, streamFrom: replayFrom)
                if !fresh { group.addTask { await self.load(id, force: true) } }
                group.addTask { await self.loadPeers(id) }
            }
        }
    }

    private func refreshActiveAfterReconnect(everything: Bool = true) async {
        if everything {
            stale.formUnion(details.keys)
        }
        guard everything else {
            await withTaskGroup(of: Void.self) { group in
                for id in visibleSessionIDs where details[id] != nil || failed[id] != nil {
                    group.addTask { await self.load(id, force: true) }
                }
            }
            return
        }
        let recent = detailAccessOrder.reversed().filter { !visibleSessionIDs.contains($0) }.prefix(6)
        Task {
            for id in recent where stale.contains(id) && loading[id] == nil {
                await load(id, force: true)
            }
        }
        let visible = Array(visibleSessionIDs)
        guard !visible.isEmpty else { return }
        await withTaskGroup(of: Void.self) { group in
            for id in visible where details[id] != nil || failed[id] != nil {
                group.addTask { await self.load(id, force: true) }
                group.addTask { await self.loadPeers(id) }
            }
        }
    }

    // MARK: Shared Prefs

    private func syncSharedPrefs(_ remote: [String: PrefValue]) {
        let defaults = UserDefaults.standard
        var missing: [String: Any] = [:]
        for key in Prefs.shared {
            if let value = remote[key] {
                sharedPrefs[key] = value
                if Prefs.value(key, in: defaults) != value { defaults.set(value.any, forKey: key) }
            } else if let local = Prefs.value(key, in: defaults) {
                sharedPrefs[key] = local
                missing[key] = local.any
            }
        }
        sharedPrefsSynced = true
        if !missing.isEmpty {
            let api = api
            Task { try? await api.setPrefs(missing) }
        }
    }

    @ObservationIgnored private var sharedPrefs: [String: PrefValue] = [:]
    @ObservationIgnored private var sharedPrefsSynced = false

    private func pushSharedPrefs() {
        guard sharedPrefsSynced else { return }
        var changed: [String: Any] = [:]
        for key in Prefs.shared {
            if let value = Prefs.value(key), sharedPrefs[key] != value {
                sharedPrefs[key] = value
                changed[key] = value.any
            }
        }
        if !changed.isEmpty {
            let api = api
            Task { try? await api.setPrefs(changed) }
        }
    }

    // MARK: List & Detail fetching

    func refreshList() async throws {
        let revision = projectRevision
        let origin = base
        let list = try await api.sessions()
        guard origin == base else { return }
        Perf.begin("refreshList")
        defer { Perf.end("refreshList") }

        if var ids = list.agents {
            let now = Date().timeIntervalSince1970
            var kept: [String: (agent: String, at: Double)] = [:]
            for (sid, entry) in recentCreatedBoardIDs where ids[sid] == nil && now - entry.at < 15 {
                ids[sid] = entry.agent
                kept[sid] = entry
            }
            recentCreatedBoardIDs = kept
            if boardIDs != ids {
                boardIDs = ids
                Mentions.invalidate()
                Task { await Mentions.refresh(self) }
                for id in visibleSessionIDs { Task { await self.loadPeers(id) } }
            }
        }

        let pinnedRows = list.sessions
            .filter { $0.isPinned && !$0.isSubagent }
            .map(applyingOptimisticRead)
        if sessions != pinnedRows { sessions = pinnedRows }

        if revision == projectRevision {
            hubOrdersProjects = list.projectOrder != nil
            let defaults = UserDefaults.standard
            let localKey = "sidebarProjectOrder." + base
            let pending = defaults.stringArray(forKey: pendingOrderKey)
            // During a staged rollout the old hub has no order yet. Freeze its initial activity order once.
            let saved = pending ?? list.projectOrder ?? defaults.stringArray(forKey: localKey)
            var groups = SidebarFolds.projects(topLevelPins, project: { SidebarFolds.project(of: $0.cwd) },
                                               order: saved ?? [])
            if saved == nil {
                func latest(_ hosts: [SessionSummary]) -> Double {
                    hosts.reduce(0) { current, host in
                        pinnedChildren(of: host.id).reduce(max(current, host.effectiveSortAt)) {
                            max($0, $1.effectiveSortAt)
                        }
                    }
                }
                groups.sort { latest($0.hosts) > latest($1.hosts) }
            }
            let names = groups.map(\.name)
            if projectOrder != names {
                projectOrder = names
                defaults.set(names, forKey: localKey)
            }
            if pending != nil { saveProjectOrder() }
        }

        let fromHub = list.boot == "hub"
        if !fromHub && boot != list.boot {
            agentStates.restartStream()
            watermarks.reset()
        }
        for s in list.sessions { report(s, seq: list.seq) }

        if fromHub && !boot.isEmpty {
            // keep boot and seq
        } else if boot != list.boot {
            boot = list.boot
            seq = list.seq
            watermarks.recordList(seq: list.seq)
        } else {
            seq = max(seq, list.seq)
            watermarks.recordList(seq: list.seq)
        }
        #if DEBUG
        let drop = UserDefaults.standard.double(forKey: "dropAfter")
        if !loadedOnce, drop > 0 {
            Task { [weak self] in
                try? await Task.sleep(for: .seconds(drop))
                self?.deadBase = "http://127.0.0.1:9"
                self?.restart()
            }
        }
        #endif
        loadedOnce = true
        syncSharedPrefs(list.prefs ?? [:])
        if NotificationManager.shared.isAppActive {
            for id in visibleSessionIDs {
                if let s = sessions.first(where: { $0.id == id }), isUnread(s) {
                    markRead(id)
                }
            }
        }
        syncBadge(force: true)
        NotificationManager.shared.reconcileDelivered(sessions: sessions)
    }

    private func refreshStaleDetail(_ id: String) {
        Task {
            guard stale.contains(id), loading[id] == nil else { return }
            await load(id, force: true)
        }
    }

    private func markDetailGap(_ id: String) {
        stale.insert(id)
        if visibleCounts[id] != nil { refreshStaleDetail(id) }
    }

    func load(_ id: String, force: Bool = false, warm: Bool = false) async {
        if Self.isPendingNew(id) { return }
        let isStale = stale.contains(id)
        if !force, details[id] != nil {
            touchDetail(id)
            if isStale, loading[id] == nil {
                refreshStaleDetail(id)
            }
            return
        }
        if !force, let running = loading[id] {
            return await running.value
        }
        if force {
            loading[id]?.cancel()
        }
        let gen = (loadGeneration[id] ?? 0) + 1
        loadGeneration[id] = gen
        pendingSSEDuringLoad[id] = []
        pendingStateDuringLoad[id] = nil
        pendingProgressDuringLoad[id] = nil
        let cached = details[id] != nil
        // The newest 80 only: a cached transcript keeps its older part when the two overlap (see the prepend below),
        // and the whole loaded depth (up to 400) made a reconnect's fetch several times slower.
        let fetchLimit = 80
        let task = Task {
            let started = Date()
            do {
                let r = try await api.detail(id, limit: fetchLimit, before: nil)
                guard loadGeneration[id] == gen else { return }
                Perf.count(cached ? "load.cached" : "load.new")
                Telemetry.log("load", session: id, ms: Date().timeIntervalSince(started) * 1000,
                              ["cached": cached, "items": r.detail.items.count, "warm": warm])
                var incoming = r.detail
                var appliedSeq = r.seq
                var receivedItems = false
                var missingUpdate = false
                if let buffered = pendingSSEDuringLoad[id], !buffered.isEmpty {
                    for delta in buffered where delta.seq.map({ $0 > r.seq }) ?? true {
                        incoming.apply(upsert: delta.upsert, remove: delta.remove)
                        receivedItems = true
                        if let s = delta.seq, s > appliedSeq { appliedSeq = s }
                    }
                }
                if let pending = pendingProgressDuringLoad[id], pending.seq.map({ $0 > r.seq }) ?? true {
                    incoming.progress = pending.progress
                    if let s = pending.seq, s > appliedSeq { appliedSeq = s }
                }
                if let pendingState = pendingStateDuringLoad[id],
                   pendingState.seq.map({ $0 > r.seq }) ?? true {
                    var st = pendingState.state
                    if st.models == nil { st.models = incoming.state.models ?? meta?.models }
                    let updated = applyingOptimisticRead(st.summary)
                    st.readAt = updated.readAt
                    missingUpdate = incoming.missingUpdate(st, receivedItems: receivedItems, progress: incoming.progress)
                    incoming.state = st
                    if let s = pendingState.seq, s > appliedSeq { appliedSeq = s }
                }
                if let existing = details[id] {
                    if incoming.hasOlder,
                       let firstIncoming = incoming.items.first(where: { $0.local == nil }),
                       let cutIdx = existing.items.firstIndex(where: { $0.id == firstIncoming.id }),
                       cutIdx > 0 {
                        let olderPrefix = existing.items[..<cutIdx].filter { $0.local == nil }
                        if !olderPrefix.isEmpty {
                            incoming.prepend(olderPrefix, hasOlder: existing.hasOlder, oldestId: existing.oldestId)
                        }
                    }
                    let locals = existing.items.filter { $0.local != nil }
                    if !locals.isEmpty {
                        incoming.apply(upsert: locals, remove: [])
                    }
                }
                incoming.dropEchoes()
                incoming.dropStaleLiveErrors()
                let had = details[id]
                details[id] = incoming
                itemsSinceState.remove(id)
                if r.boot != "hub", (boot.isEmpty || r.boot == boot), appliedSeq > 0 {
                    watermarks.recordDetail(id, seq: appliedSeq)
                }
                report(incoming.state.summary, seq: appliedSeq)
                if let had, Self.changedItems(from: had.items, to: incoming.items) > 3 {
                    detailSnapshotVersion[id, default: 0] += 1
                }
                if artifactsBySession[id] != incoming.artifacts { artifactsBySession[id] = incoming.artifacts }
                if progressBySession[id] != incoming.progress { progressBySession[id] = incoming.progress }
                if liveSummaries.peek(id) != incoming.liveSummary { liveSummaries[id] = incoming.liveSummary }
                if let inlinePeers = r.peers {
                    applyPeers(inlinePeers, for: id)
                }
                touchDetail(id)
                evictDetails()
                if incoming.state.offline == true {
                    stale.insert(id)
                    scheduleOfflineRetry(id)
                } else {
                    cancelOfflineRetry(id)
                    if missingUpdate { markDetailGap(id) } else { stale.remove(id) }
                }
                failed[id] = nil
            } catch is CancellationError {
                return
            } catch {
                guard loadGeneration[id] == gen else { return }
                NSLog("SWARM load %@ failed: %@", id, "\(error)")
                Telemetry.log("load_error", session: id, ms: Date().timeIntervalSince(started) * 1000,
                              ["error": error.localizedDescription])
                if details[id] == nil {
                    failed[id] = error.localizedDescription
                }
                lastError = error.localizedDescription
            }
            if loadGeneration[id] == gen {
                loading[id] = nil
                pendingSSEDuringLoad[id] = nil
                pendingStateDuringLoad[id] = nil
                pendingProgressDuringLoad[id] = nil
            }
        }
        loading[id] = task
        await task.value
    }

    private static func changedItems(from old: [Item], to new: [Item]) -> Int {
        if old == new { return 0 }
        let before = Dictionary(old.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
        var same = 0
        for item in new where before[item.id] == item { same += 1 }
        return (new.count - same) + (before.count - same)
    }

    func loadOlder(_ id: String) async {
        guard let current = details[id], current.hasOlder, let before = current.oldestId, !before.isEmpty else { return }
        guard !loadingOlder.contains(id) else { return }
        let gen = loadGeneration[id] ?? 0
        loadingOlder.insert(id)
        defer { loadingOlder.remove(id) }
        do {
            let r = try await api.detail(id, limit: 80, before: before)
            guard (loadGeneration[id] ?? 0) == gen, details[id]?.oldestId == before else { return }
            details[id]?.prepend(r.detail.items, hasOlder: r.detail.hasOlder, oldestId: r.detail.oldestId)
        } catch {
            NSLog("SWARM loadOlder %@ failed: %@", id, "\(error)")
        }
    }

    // MARK: Peers (Interacted Agents)

    func peers(for sessionID: String) -> [PeerAgent] {
        peersBySession[sessionID] ?? []
    }

    func loadPeers(_ sessionID: String) async {
        guard !sessionID.isEmpty, !Self.isPendingNew(sessionID) else { return }
        guard !loadingPeers.contains(sessionID) else { return }
        loadingPeers.insert(sessionID)
        defer { loadingPeers.remove(sessionID) }
        if let list = try? await api.peers(sessionID) {
            applyPeers(list, for: sessionID)
        }
    }

    private func applyPeers(_ list: [PeerAgent], for sessionID: String) {
        if peersBySession.peek(sessionID) != list {
            peersBySession[sessionID] = list
        }
        rememberLooks(for: list, parentID: sessionID)
    }

    /// Prefetches the top 2-3 active/recent peers so opening one in the right pane is instant.
    func prefetchPeers(for sessionID: String, maxCount: Int = 3) async {
        let list = peersBySession.peek(sessionID) ?? []
        guard !list.isEmpty else { return }
        let priority: (PeerAgent) -> Int = { p in
            switch self.agentState(p) {
            case .asking: 0
            case .working, .speaking: 1
            case .idle: 2
            }
        }
        let candidates = list
            .filter { p in
                guard let conv = p.session, !conv.isEmpty, conv != sessionID else { return false }
                return details.peek(conv) == nil && loading[conv] == nil
            }
            .sorted { a, b in
                let pa = priority(a), pb = priority(b)
                if pa != pb { return pa < pb }
                return a.effectiveTs > b.effectiveTs
            }
            .prefix(maxCount)
            .compactMap(\.session)

        for id in candidates {
            guard !Task.isCancelled else { return }
            await load(id, warm: true)
        }
    }

    // MARK: SSE Events

    private func applyBatch(_ events: [ServerEvent]) {
        var needsListRefresh = false
        var badgeDirty = false
        var badgeForce = false
        for e in events {
            Perf.time("event." + (e.type ?? "")) {
                applyEvent(
                    e,
                    needsListRefresh: &needsListRefresh,
                    badgeDirty: &badgeDirty,
                    badgeForce: &badgeForce
                )
            }
        }
        if badgeDirty { syncBadge(force: badgeForce) }
        if needsListRefresh { Task { try? await refreshList() } }
    }

    @ObservationIgnored private var resetReload: Task<Void, Never>?

    private func reloadAfterReset() {
        resetReload?.cancel()
        resetReload = Task { [weak self] in
            try? await Task.sleep(for: .seconds(2 + Double.random(in: 0...2)))
            guard !Task.isCancelled, let self else { return }
            Task {
                try? await self.refreshList()
                await self.refreshActiveAfterReconnect()
                await self.warmDetails()
            }
        }
    }

    private func applyEvent(
        _ e: ServerEvent,
        needsListRefresh: inout Bool,
        badgeDirty: inout Bool,
        badgeForce: inout Bool
    ) {
        if e.type != "reset", let s = e.seq, s > seq { seq = s }
        switch e.type ?? "" {
        case "reset":
            switch watermarks.shouldHandleReset(eventBoot: e.boot, currentBoot: boot, seq: e.seq) {
            case .ignore:
                return
            case .reloadKeepingWatermarks:
                if let b = e.boot { boot = b }
                if let s = e.seq, s > seq { seq = s }
                removedItems.removeAll()
                reloadAfterReset()
            case .reloadAndResetWatermarks:
                if let b = e.boot { boot = b }
                if let s = e.seq, s > seq { seq = s }
                watermarks.reset()
                agentStates.restartStream()
                removedItems.removeAll()
                reloadAfterReset()
            }
        case "list", "pins":
            guard watermarks.shouldApplyToList(seq: e.seq) else { return }
            needsListRefresh = true
        case "items":
            guard let id = e.session else { return }
            let hasDetail = details.peek(id) != nil
            if hasDetail && !watermarks.acceptDetail(id, seq: e.seq) { return }
            if let sent = awaitingReply[id], (e.upsert ?? []).contains(where: { $0.kind != "user" }) {
                awaitingReply[id] = nil
                Telemetry.log("first_reply", session: id, ms: Date().timeIntervalSince(sent) * 1000)
            }
            if let gone = e.remove, !gone.isEmpty {
                if removedItems.count > 2000 { removedItems.removeAll() }
                for item in gone { removedItems.insert("\(id)/\(item)") }
            }
            if pendingSSEDuringLoad[id] != nil {
                pendingSSEDuringLoad[id]?.append((seq: e.seq, upsert: e.upsert ?? [], remove: e.remove ?? []))
            }
            if hasDetail {
                details[id]?.apply(upsert: e.upsert ?? [], remove: e.remove ?? [])
                itemsSinceState.insert(id)
            }
        case "state":
            guard var st = e.state else { return }
            let hasDetail = details.peek(st.id) != nil
            let freshForDetail = hasDetail && watermarks.acceptDetail(st.id, seq: e.seq)
            let freshForList = watermarks.shouldApplyToList(seq: e.seq) && (!hasDetail || freshForDetail)
            if pendingSSEDuringLoad[st.id] != nil {
                let prevSeq = pendingStateDuringLoad[st.id]?.seq
                if let s = e.seq {
                    if prevSeq == nil || s >= prevSeq! {
                        pendingStateDuringLoad[st.id] = (seq: s, state: st)
                    }
                } else {
                    pendingStateDuringLoad[st.id] = (seq: nil, state: st)
                }
            }
            guard freshForDetail || freshForList else {
                report(st.summary, seq: e.seq)
                return
            }
            if st.models == nil {
                st.models = details.peek(st.id)?.state.models ?? meta?.fallbackModels(for: st.source)
            }
            let prevSubagents = details.peek(st.id)?.state.subagents ?? 0
            if let existing = sessions.first(where: { $0.id == st.id }) {
                if st.sortAt == nil { st.sortAt = existing.sortAt }
                if st.unreadAt == nil { st.unreadAt = existing.unreadAt }
                if st.readAt == nil { st.readAt = existing.readAt }
                if st.pin == nil { st.pin = existing.pin }
                if st.pinOrder == nil { st.pinOrder = existing.pinOrder }
                if st.pinFolded == nil { st.pinFolded = existing.pinFolded }
                if st.hasSubs == nil { st.hasSubs = existing.hasSubs }
            }
            let updatedSummary = applyingOptimisticRead(st.summary)
            st.readAt = updatedSummary.readAt
            if freshForDetail, let detail = details.peek(st.id) {
                if detail.missingUpdate(st, receivedItems: itemsSinceState.remove(st.id) != nil,
                                        progress: progressBySession[st.id]) {
                    markDetailGap(st.id)
                }
                details[st.id]?.state = st
                if st.offline != true {
                    cancelOfflineRetry(st.id)
                }
            }
            report(st.summary, seq: e.seq)
            var wasUnreadBefore = false
            var inPinnedList = false
            if freshForList, let i = sessions.firstIndex(where: { $0.id == st.id }) {
                if !updatedSummary.isPinned {
                    sessions.remove(at: i)
                    badgeDirty = true
                    badgeForce = true
                } else {
                    let prev = sessions[i]
                    wasUnreadBefore = isUnread(prev)
                    inPinnedList = true
                    if prev != updatedSummary { sessions[i] = updatedSummary }
                }
            }
            let isUnreadAfter = isUnread(updatedSummary)
            let freshForRead = hasDetail ? freshForDetail : freshForList
            if freshForRead, visibleSessionIDs.contains(st.id), NotificationManager.shared.isAppActive, isUnreadAfter {
                markRead(st.id)
            } else if inPinnedList {
                badgeDirty = true
                if wasUnreadBefore != isUnreadAfter { badgeForce = true }
                if !isUnreadAfter {
                    NotificationManager.shared.clearDelivered(sessionID: st.id)
                }
            }
            // Refresh peers whenever this visible chat has active subagents (or just finished one).
            // Note: `hasSubs` means channel subscriptions, whereas `subagents` is the active subagent count.
            if freshForDetail, visibleSessionIDs.contains(st.id), ((st.subagents ?? 0) > 0 || prevSubagents > 0) {
                Task { await self.loadPeers(st.id) }
            }
        case "peers":
            guard let sid = e.session ?? e.id, let list = e.peers else { return }
            applyPeers(list, for: sid)
        case "progress":
            guard let sid = e.session ?? e.id else { return }
            if details.peek(sid) != nil && !watermarks.shouldApplyToDetail(sid, seq: e.seq) { return }
            if pendingSSEDuringLoad[sid] != nil {
                pendingProgressDuringLoad[sid] = (seq: e.seq, progress: e.progress)
            }
            if progressBySession[sid] != e.progress { progressBySession[sid] = e.progress }
        case "live_summary":
            guard let sid = e.session ?? e.id, let summary = e.liveSummary else { return }
            if details.peek(sid) != nil && !watermarks.shouldApplyToDetail(sid, seq: e.seq) { return }
            if liveSummaries.peek(sid) != summary { liveSummaries[sid] = summary }
        case "artifacts":
            guard let sid = e.session ?? e.id, let list = e.artifacts else { return }
            if details.peek(sid) != nil && !watermarks.shouldApplyToDetail(sid, seq: e.seq) { return }
            if artifactsBySession[sid] != list { artifactsBySession[sid] = list }
            details[sid]?.artifacts = list
        default:
            break
        }
    }

    func progress(for sessionID: String) -> WorkProgress? {
        guard let progress = progressBySession[sessionID], !progress.isEmpty else { return nil }
        return progress
    }

    func liveSummary(for sessionID: String) -> LiveSummary? {
        liveSummaries[sessionID]
    }

    // MARK: Artifacts

    func artifacts(for sessionID: String) -> [ArtifactSummary] {
        artifactsBySession[sessionID] ?? details[sessionID]?.artifacts ?? []
    }

    func loadArtifacts(_ sessionID: String) async {
        if let list = try? await api.artifacts(sessionID) {
            artifactsBySession[sessionID] = list
            details[sessionID]?.artifacts = list
        }
    }

    func fetchArtifact(_ sessionID: String, relPath: String) async throws -> ArtifactDetailResponse {
        let res = try await api.artifact(sessionID, relPath: relPath)
        upsertArtifactSummary(res.artifact, in: sessionID)
        return res
    }

    @discardableResult
    func sendArtifactFeedback(_ sessionID: String, relPath: String, action: String, text: String? = nil) async throws -> ArtifactFeedbackResponse {
        let res = try await api.artifactFeedback(sessionID, relPath: relPath, action: action, text: text)
        if let updated = res.artifact {
            upsertArtifactSummary(updated, in: sessionID)
        }
        if let item = res.item, !removedItems.contains("\(sessionID)/\(item.id)") {
            details[sessionID]?.apply(upsert: [item], remove: [])
        }
        return res
    }

    private func upsertArtifactSummary(_ updated: ArtifactSummary, in sessionID: String) {
        var list = artifacts(for: sessionID)
        if let idx = list.firstIndex(where: { $0.relPath == updated.relPath || $0.id == updated.id }) {
            list[idx] = updated
        } else {
            list.insert(updated, at: 0)
        }
        artifactsBySession[sessionID] = list
        details[sessionID]?.artifacts = list
    }

    // MARK: Lookups

    /// Looks up a loaded `PeerAgent` row by session id across cached peer lists.
    func peer(for id: String, in scopeID: String? = nil) -> PeerAgent? {
        if let scopeID, let hit = peersBySession.peek(scopeID)?.first(where: { $0.session == id || $0.id == id }) {
            return hit
        }
        for (_, list) in peersBySession.all {
            if let hit = list.first(where: { $0.session == id || $0.id == id }) {
                return hit
            }
        }
        return nil
    }

    /// What a conversation's agent is doing, for its mark. Single source of truth (`AgentStates`).
    func agentState(_ id: String) -> AgentState? {
        _ = agentStatesVersion
        let p = peer(for: id)
        return agentStates.state(id, peer: p.map { ($0.state, $0.pose) })
    }

    /// Board-wide @ results include unpinned agents outside the loaded peer lists.
    func agentState(_ agent: BoardAgent) -> AgentState? {
        _ = agentStatesVersion
        let fallback = agent.state.map { ($0, nil as String?) }
        return agentStates.state(agent.session ?? agent.name, peer: fallback)
    }

    /// A peer's state: the same as `agentState` of its conversation.
    func agentState(_ p: PeerAgent) -> AgentState {
        _ = agentStatesVersion
        return agentStates.state(p.id, peer: (p.state, p.pose)) ?? AgentState(peer: p.state, pose: p.pose)
    }

    /// What the app calls an agent by its board id.
    func agentLabel(_ agent: String) -> String {
        let id = agent.hasPrefix("@") ? String(agent.dropFirst()) : agent
        return agentRef(id).name
    }

    func summary(_ id: String) -> SessionSummary? {
        summaries[id]
    }

    func canonicalModelID(_ raw: String?, in models: [ModelInfo]) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        let pool = models.isEmpty ? (meta?.models ?? []) : models
        if let exact = pool.first(where: { $0.id.caseInsensitiveCompare(trimmed) == .orderedSame }) {
            return exact.id
        }
        if let byLabel = pool.first(where: {
            $0.label.caseInsensitiveCompare(trimmed) == .orderedSame
                || ($0.name?.caseInsensitiveCompare(trimmed) == .orderedSame)
        }) {
            return byLabel.id
        }
        return trimmed
    }

    func modelName(_ id: String?) -> String? {
        let pool = (meta?.models ?? [])
            + (meta?.resolvedClaudeEngines.flatMap(\.models) ?? [])
            + (meta?.resolvedCodexEngines.flatMap(\.models) ?? [])
        guard let canonical = canonicalModelID(id, in: pool) else { return nil }
        return pool.first(where: { $0.id == canonical })?.label ?? prettyModel(canonical)
    }

    // MARK: Actions

    private func attempt(_ work: () async throws -> Void) async {
        do {
            try await work()
        } catch {
            lastError = error.localizedDescription
        }
    }

    private func localMessage(_ text: String, _ attachments: [Attachment], queued: Bool = false) -> (item: Item, images: [Attachment], draftKeys: [String]) {
        localSeq += 1
        let key = "local\(localSeq)"
        var localMedia: [MediaItem] = []
        var imageAttachments: [Attachment] = []
        var draftKeys: [String] = []
        for (idx, att) in attachments.enumerated() where att.isImage {
            let draftKey = "local-\(key)-\(idx)"
            ChatMediaCache.shared.saveDraft(att, key: draftKey)
            draftKeys.append(draftKey)
            let draftURL = "swarm://draft/\(draftKey)"
            let mediaKey = ChatMediaCache.key(of: att.data)
            ChatMediaCache.shared.storeKeyed(att.data, mime: att.mime, key: mediaKey)
            let size = UIImage(data: att.data).map { ($0.size.width * $0.scale, $0.size.height * $0.scale) }
            localMedia.append(MediaItem(id: "\(key)-\(idx)", name: att.name, mime: att.mime, url: draftURL, thumbUrl: draftURL,
                                        w: size.map { Int($0.0) }, h: size.map { Int($0.1) }, key: mediaKey))
            imageAttachments.append(att)
        }
        let mine = Item(id: key, ord: 3_000_000_000 + Double(localSeq), kind: "user", text: text,
                        ts: Date().timeIntervalSince1970, live: true, queued: queued ? true : nil,
                        attachments: attachments.isEmpty ? nil : attachments.map(\.name),
                        media: localMedia.isEmpty ? nil : localMedia, local: "sending")
        return (mine, imageAttachments, draftKeys)
    }

    func send(_ id: String, text: String, attachments: [Attachment], invert: Bool = false) async {
        NotificationManager.shared.recordInteraction()
        let now = Date().timeIntervalSince1970
        if let i = sessions.firstIndex(where: { $0.id == id }) {
            sessions[i].sortAt = max(sessions[i].effectiveSortAt, now)
            sessions[i].readAt = max(sessions[i].readAt ?? 0, now)
        }
        markRead(id, force: true)
        let working = details[id]?.state.working ?? listed[id]?.working ?? false
        let hasQuestion = details[id]?.state.question != nil
        let defaultSteers = meta?.steering ?? true
        let steer = defaultSteers != invert
        let expectQueued = working && !hasQuestion && !steer
        let (mine, imageAttachments, draftKeys) = localMessage(text, attachments, queued: expectQueued)
        let key = mine.id
        details[id]?.apply(upsert: [mine], remove: [])
        let started = Date()
        if !expectQueued { awaitingReply[id] = started }
        do {
            let receipt = try await api.send(id, text: text, attachments: attachments, invert: invert)
            if let next = receipt.recycledTo, next != id {
                details[id]?.apply(upsert: [], remove: [key])
                awaitingReply[id] = nil
                ChatMediaCache.shared.removeDrafts(draftKeys)
                createdNew[id] = next
                try? await refreshList()
                return
            }
            let sent = receipt.item
            if sent?.queued == true { awaitingReply[id] = nil }
            Telemetry.log("send", session: id, ms: Date().timeIntervalSince(started) * 1000,
                          ["queued": sent?.queued ?? false, "invert": invert, "attachments": attachments.count])
            if let serverMedia = sent?.media {
                for (m, att) in zip(serverMedia, imageAttachments) {
                    ChatMediaCache.shared.storeRemote(att.data, mime: att.mime, for: m.url)
                    if let thumb = m.thumbUrl {
                        ChatMediaCache.shared.storeRemote(att.data, mime: att.mime, for: thumb)
                    }
                }
            }
            let known = details[id]?.items.contains { $0.id == sent?.id } ?? false
            let fresh = sent.flatMap { known || removedItems.contains("\(id)/\($0.id)") ? nil : $0 }
            details[id]?.apply(upsert: fresh.map { [$0] } ?? [], remove: [key])
            ChatMediaCache.shared.removeDrafts(draftKeys)
        } catch {
            var failed = mine
            failed.local = "failed"
            details[id]?.apply(upsert: [failed], remove: [])
            unsent[key] = (id, text, attachments, invert)
            lastError = error.localizedDescription
            awaitingReply[id] = nil
            Telemetry.log("send_error", session: id, ms: Date().timeIntervalSince(started) * 1000,
                          ["error": error.localizedDescription])
        }
    }

    func retry(_ key: String) async {
        if let pid = pendingNew.first(where: { $0.value.key == key })?.key {
            runCreate(pid)
            return
        }
        guard let (id, text, attachments, invert) = unsent.removeValue(forKey: key) else { return }
        ChatMediaCache.shared.removeDrafts(withPrefix: "local-\(key)-")
        details[id]?.apply(upsert: [], remove: [key])
        await send(id, text: text, attachments: attachments, invert: invert)
    }

    func discard(_ key: String) {
        if let (pid, p) = pendingNew.first(where: { $0.value.key == key }) {
            pendingNew[pid] = nil
            ChatMediaCache.shared.removeDrafts(p.draftKeys)
            details[pid] = nil
            drafts[""] = p.text
            draftRevision += 1
            return
        }
        guard let (id, _, _, _) = unsent.removeValue(forKey: key) else { return }
        ChatMediaCache.shared.removeDrafts(withPrefix: "local-\(key)-")
        details[id]?.apply(upsert: [], remove: [key])
    }

    /// Turn-level Stop: interrupts only the active turn (keeps subscriptions, scheduled wakes, pin & history).
    @discardableResult
    func cancel(_ id: String) async -> Bool {
        if Self.isPendingNew(id) {
            pendingNew[id]?.task?.cancel()
            return pendingNew[id] != nil
        }
        do {
            try await api.cancel(id)
            return true
        } catch {
            Telemetry.log("stop_failed", session: id, ["error": String(describing: error)])
            return false
        }
    }

    /// Archive is a client action, never a separate stored state. A failed or
    /// unacknowledged Kill must leave the sidebar pin in place.
    func archiveAgent(_ id: String) async -> String? {
        if Self.isPendingNew(id) {
            pendingNew[id]?.task?.cancel()
            return nil
        }
        do {
            guard try await api.kill(id).ok == true else { return "The agent did not confirm stopping." }
        } catch {
            lastError = error.localizedDescription
            Telemetry.log("kill_failed", session: id, ["error": String(describing: error)])
            return error.localizedDescription
        }
        if details.peek(id) != nil {
            details[id]?.state.working = false
            details[id]?.state.waitingOnYou = false
            details[id]?.state.question = nil
            details[id]?.state.hasSubs = false
            details[id]?.state.nextWake = nil
            details[id]?.state.nextWakeTitle = nil
            details[id]?.state.pose = nil
        }
        if let i = sessions.firstIndex(where: { $0.id == id }) {
            sessions[i].working = false
            sessions[i].waitingOnYou = false
            sessions[i].hasSubs = false
            sessions[i].nextWake = nil
            sessions[i].pose = nil
        }
        if agentStates.report(id, working: false, pose: nil, asking: false) {
            agentStatesVersion += 1
        }
        guard await setPin(id, to: "none") else {
            return "The agent stopped, but removing its pin failed."
        }
        return nil
    }

    func setModel(_ id: String, model: String) async {
        await attempt {
            try await api.setModel(id, model: model)
            details[id]?.state.model = model
            if let i = sessions.firstIndex(where: { $0.id == id }) {
                sessions[i].model = model
            }
        }
    }

    func answer(_ questionID: String, payload: String, in id: String) async {
        NotificationManager.shared.recordInteraction()
        await attempt {
            try await api.answer(questionID, payload: Data(payload.utf8))
            if details[id]?.state.question?.id == questionID { details[id]?.state.question = nil }
            markRead(id, force: true)
        }
    }

    // MARK: Pin Tree mutations (optimistic + server sync)

    /// The menu and keyboard share this action. An unpinned agent's creator may not be
    /// cached here. Show the committed placement once, never a provisional top-level row.
    func togglePin(_ id: String, pinned: Bool) async {
        if pinned {
            await setPin(id, to: "none")
            return
        }
        await persistPins {
            let placement = try await api.pinByCreator(id)
            // The pins event can arrive before the HTTP response.
            guard listed.peek(id) == nil else { return }
            if placement.pin != "toplevel" {
                // Another device may have just pinned the host. Fetch both rows together.
                guard let host = sessionID(forAgentName: placement.pin), listed.peek(host)?.isPinnedTopLevel == true else {
                    try await refreshList()
                    return
                }
            }
            applyPin(id, to: placement.pin, order: placement.pinOrder)
        }
    }

    /// Sets an agent's pin target (`"none"`, `"toplevel"`, or `"<host_agent_name>"`).
    /// Enforces 1-level nesting and promotes a demoted/unpinned host's children to the end of `toplevel`.
    @discardableResult
    func setPin(_ id: String, to target: String, order: Double? = nil) async -> Bool {
        applyPin(id, to: target, order: order)
        return await persistPins {
            var change: [String: Any] = ["pin": target]
            if let order { change["pin_order"] = order }
            try await api.organize(id, change)
        }
    }

    private func applyPin(_ id: String, to target: String, order: Double?) {
        let wasTop = isPinnedTopLevel(id)
        var next = sessions

        // Promote children if a toplevel host is unpinned or demoted under another host.
        if wasTop && target != "toplevel" {
            let kids = childrenByHostID[id] ?? []
            if !kids.isEmpty {
                var tailOrder = (next.filter(\.isPinnedTopLevel).map { $0.pinOrder ?? 0 }.max() ?? 0)
                for kid in kids {
                    if let idx = next.firstIndex(where: { $0.id == kid.id }) {
                        tailOrder += 1000
                        next[idx].pin = "toplevel"
                        next[idx].pinOrder = tailOrder
                        next[idx].pinFolded = false
                    }
                    if details.peek(kid.id) != nil {
                        details[kid.id]?.state.pin = "toplevel"
                        details[kid.id]?.state.pinOrder = tailOrder
                        details[kid.id]?.state.pinFolded = false
                    }
                }
            }
        }

        if target == "none" {
            next.removeAll { $0.id == id }
            if details.peek(id) != nil {
                details[id]?.state.pin = "none"
                details[id]?.state.pinOrder = 0
                details[id]?.state.pinFolded = false
            }
            NotificationManager.shared.clearDelivered(sessionID: id)
        } else {
            let siblingMax: Double
            if target == "toplevel" {
                siblingMax = next.filter { $0.isPinnedTopLevel && $0.id != id }.map { $0.pinOrder ?? 0 }.max() ?? 0
            } else {
                siblingMax = next.filter { $0.pinHostName == target && $0.id != id }.map { $0.pinOrder ?? 0 }.max() ?? 0
            }
            let newOrder = order ?? (siblingMax + 1000)
            if let idx = next.firstIndex(where: { $0.id == id }) {
                next[idx].pin = target
                next[idx].pinOrder = newOrder
                if target != "toplevel" { next[idx].pinFolded = false }
            } else if var row = summary(id) {
                row.pin = target
                row.pinOrder = newOrder
                row.pinFolded = false
                next.append(row)
            } else {
                let p = peer(for: id)
                let row = SessionSummary(
                    id: id,
                    title: p?.label ?? boardLabels.values.first(where: { $0.session == id })?.label ?? "Agent",
                    cwd: nil,
                    source: nil,
                    working: agentState(id)?.isBusy ?? false,
                    pose: agentState(id)?.wire.pose,
                    waitingOnYou: agentState(id) == .asking,
                    pin: target,
                    pinOrder: newOrder,
                    pinFolded: false,
                    updated: Date().timeIntervalSince1970,
                    preview: "",
                    shape: p?.shape,
                    face: p?.face,
                    color: p?.color
                )
                next.append(row)
            }
            if details.peek(id) != nil {
                details[id]?.state.pin = target
                details[id]?.state.pinOrder = newOrder
                if target != "toplevel" { details[id]?.state.pinFolded = false }
            }
        }

        sessions = next
        syncBadge(force: true)
    }

    func setFolded(_ hostID: String, folded: Bool) async {
        if let idx = sessions.firstIndex(where: { $0.id == hostID }) {
            sessions[idx].pinFolded = folded
        }
        if details.peek(hostID) != nil {
            details[hostID]?.state.pinFolded = folded
        }
        syncBadge(force: true)
        await persistPins { try await api.organize(hostID, ["pin_folded": folded]) }
    }

    func toggleFold(_ hostID: String) async {
        await setFolded(hostID, folded: !isFolded(hostID))
    }

    /// Preserve the server's cascade when demoting a host. Send the new pin and its
    /// exact position together so other devices never see a temporary append.
    func movePin(_ drop: SidebarFolds.Drop, in tree: SidebarFolds.Tree) async {
        func stillCurrent() -> Bool {
            tree.top == topLevelPins.map(\.id) && tree.children == childrenByHostID.mapValues { $0.map(\.id) }
        }
        guard stillCurrent(), let index = drop.order.firstIndex(of: drop.source) else { return }
        let host = drop.hostID.map { hostKey(for: $0) } ?? "toplevel"
        if hostSessionID(of: drop.source) == drop.hostID {
            guard await reorderPins(host: host, order: drop.order) else { return }
        } else {
            let siblings = drop.hostID.map { pinnedChildren(of: $0) } ?? topLevelPins
            let positions = siblings.map { $0.pinOrder ?? 0 }
            var position = SidebarFolds.position(in: positions, at: index)
            if position == nil {
                // Normalize tied or exhausted ranks before moving, while every ID is
                // still a sibling in the server's tree.
                guard await reorderPins(host: host, order: siblings.map(\.id)), stillCurrent() else { return }
                position = Double(index) * 1000 + 500
            }
            guard await setPin(drop.source, to: host, order: position) else { return }
        }
        if let id = drop.hostID, isFolded(id) {
            await setFolded(id, folded: false)
        }
    }

    /// Reorders siblings within one pin level (`host == "toplevel"` or `"<host_agent_name>"`).
    private func reorderPins(host: String, order: [String]) async -> Bool {
        guard !order.isEmpty else { return false }
        var next = sessions
        for (i, sid) in order.enumerated() {
            let newOrder = Double((i + 1) * 1000)
            if let idx = next.firstIndex(where: { $0.id == sid }) {
                next[idx].pinOrder = newOrder
            }
            if details.peek(sid) != nil {
                details[sid]?.state.pinOrder = newOrder
            }
        }
        sessions = next
        return await persistPins { try await api.reorderPins(host: host, order: order) }
    }

    /// Reconcile optimistic edits after a rejected write. Do not unfold a destination
    /// if its preceding move failed.
    @discardableResult
    private func persistPins(_ write: () async throws -> Void) async -> Bool {
        do {
            try await write()
            return true
        } catch {
            try? await refreshList()
            lastError = error.localizedDescription
            return false
        }
    }

    // MARK: New conversation without waiting

    struct PendingNew {
        var text: String
        var attachments: [Attachment]
        var model: String?
        var mode: String
        var machine: String?
        var cwd: String?
        var key: String
        var draftKeys: [String]
        var task: Task<Void, Never>?
    }
    @ObservationIgnored private var pendingNew: [String: PendingNew] = [:]
    /// Recently adopted board ids from `POST /v1/sessions`, kept briefly so a stale in-flight
    /// `GET /v1/sessions` cannot erase the id before the next list snapshot catches up.
    @ObservationIgnored private var recentCreatedBoardIDs: [String: (agent: String, at: Double)] = [:]
    var createdNew: [String: String] = [:]

    nonisolated static func isPendingNew(_ id: String) -> Bool { id.hasPrefix("new-") }

    func startNew(text: String, attachments: [Attachment]) -> String {
        NotificationManager.shared.recordInteraction()
        let pid = "new-\(UUID().uuidString)"
        let (mine, _, draftKeys) = localMessage(text, attachments)
        let now = Date().timeIntervalSince1970
        let mode = resolvedNewMode
        let optSource = Self.isClaudeMode(mode) ? "claude" : (Self.isCodexMode(mode) ? "codex" : "cli")
        var state = SessionState(id: pid, title: "", cwd: newCwd,
                                 source: optSource, working: true,
                                 waitingOnYou: false, pin: "toplevel", updated: now, readAt: now,
                                 preview: text, model: newModel, shape: nil, face: nil, color: nil,
                                 models: nil, question: nil, canSend: true, offline: nil)
        state.machine = newMachine
        details[pid] = SessionDetail(state: state, items: [mine])
        pendingNew[pid] = PendingNew(text: text, attachments: attachments, model: newModel,
                                     mode: mode, machine: newMachine, cwd: newCwd,
                                     key: mine.id, draftKeys: draftKeys)
        newModel = nil
        runCreate(pid)
        return pid
    }

    private func runCreate(_ pid: String) {
        guard let p = pendingNew[pid], let detail = details[pid],
              var mine = detail.items.first(where: { $0.id == p.key }) else { return }
        mine.local = "sending"
        details[pid]?.apply(upsert: [mine], remove: [])
        details[pid]?.state.working = true
        let task = Task { [weak self] in
            guard let self else { return }
            let started = Date()
            do {
                let created = try await self.api.create(text: p.text, model: p.model, mode: p.mode,
                                                        attachments: p.attachments, machine: p.machine, cwd: p.cwd)
                try Task.checkCancellation()
                var s = created.session
                Telemetry.log("create", session: s.id, ms: Date().timeIntervalSince(started) * 1000,
                              ["attachments": p.attachments.count])
                let now = Date().timeIntervalSince1970
                if s.sortAt == nil { s.sortAt = now }
                s.readAt = max(s.readAt ?? 0, s.sortAt ?? now)
                if s.pin == nil || s.pin == "none" { s.pin = "toplevel" }
                if s.pinOrder == nil || s.pinOrder == 0 {
                    s.pinOrder = (self.topLevelPins.map { $0.pinOrder ?? 0 }.max() ?? 0) + 1000
                }
                if let agent = created.agent, !agent.isEmpty {
                    self.recentCreatedBoardIDs[s.id] = (agent: agent, at: now)
                    if self.boardIDs[s.id] != agent {
                        self.boardIDs[s.id] = agent
                    }
                }
                if !self.sessions.contains(where: { $0.id == s.id }) {
                    self.sessions.append(s)
                }
                self.syncBadge()
                await self.load(s.id, force: true)
                if let pendingDraft = self.drafts.removeValue(forKey: pid), !pendingDraft.isEmpty,
                   (self.drafts[s.id] ?? "").isEmpty {
                    self.drafts[s.id] = pendingDraft
                }
                self.pendingNew[pid] = nil
                self.createdNew[pid] = s.id
                try? await Task.sleep(for: .seconds(2))
                self.details[pid] = nil
                ChatMediaCache.shared.removeDrafts(p.draftKeys)
            } catch {
                guard self.pendingNew[pid] != nil else { return }
                mine.local = "failed"
                self.details[pid]?.apply(upsert: [mine], remove: [])
                self.details[pid]?.state.working = false
                if !(error is CancellationError), (error as? URLError)?.code != .cancelled {
                    self.lastError = error.localizedDescription
                }
                Telemetry.log("create_error", ms: Date().timeIntervalSince(started) * 1000,
                              ["error": error.localizedDescription])
            }
        }
        pendingNew[pid]?.task = task
    }

    func organize(_ id: String, _ change: [String: Any]) async {
        if let pin = change["pin"] as? String {
            await setPin(id, to: pin)
            return
        }
        if let folded = change["pin_folded"] as? Bool {
            await setFolded(id, folded: folded)
            return
        }
        if let i = sessions.firstIndex(where: { $0.id == id }) {
            if let t = change["title"] as? String, !t.isEmpty { sessions[i].title = t }
            if change.keys.contains("shape") { sessions[i].shape = change["shape"] as? String }
            if change.keys.contains("face") { sessions[i].face = change["face"] as? String }
            if change.keys.contains("color") { sessions[i].color = change["color"] as? String }
        }
        if let t = change["title"] as? String, !t.isEmpty, details.peek(id) != nil {
            details[id]?.state.title = t
        }
        if change.keys.contains("shape") || change.keys.contains("face") || change.keys.contains("color") {
            if details.peek(id) != nil {
                if change.keys.contains("shape") { details[id]?.state.shape = change["shape"] as? String }
                if change.keys.contains("face") { details[id]?.state.face = change["face"] as? String }
                if change.keys.contains("color") { details[id]?.state.color = change["color"] as? String }
            }
            for (sid, list) in peersBySession.all {
                guard let idx = list.firstIndex(where: { $0.session == id }) else { continue }
                var copy = list
                if change.keys.contains("shape") { copy[idx].shape = change["shape"] as? String }
                if change.keys.contains("face") { copy[idx].face = change["face"] as? String }
                if change.keys.contains("color") { copy[idx].color = change["color"] as? String }
                peersBySession[sid] = copy
            }
        }
        await attempt { try await api.organize(id, change) }
    }
}

/// Whether the device is on cellular now (a phone away from Wi-Fi), read where a background load decides how much
/// to fetch.
enum Cellular {
    private static let monitor: NWPathMonitor = {
        let m = NWPathMonitor()
        m.start(queue: DispatchQueue(label: "cellular"))
        return m
    }()
    static var now: Bool {
        let path = monitor.currentPath
        return path.usesInterfaceType(.cellular) && !path.usesInterfaceType(.wifi)
    }
}


/// A local notification when a key window that ran out resets, so the user hears that the plan is back
/// without checking (2026-12-17). One per account and reset time; a reset already announced is not
/// re-scheduled, and a window that filled up again before its time drops its reminder.
enum UsageResetReminders {
    static let prefix = "usage-reset:"

    static func schedule(for accounts: [UsageAccount]) async {
        let center = UNUserNotificationCenter.current()
        let status = await center.notificationSettings().authorizationStatus
        guard status == .authorized || status == .provisional || status == .ephemeral else { return }
        var wanted: [String: (UsageAccount, UsageLimit)] = [:]
        let now = Date().timeIntervalSince1970
        for a in accounts where a.error == nil {
            for l in a.limits where l.key && l.disabled != true && l.remaining <= 0 {
                guard let reset = l.reset, reset > now + 60 else { continue }
                wanted["\(prefix)\(a.id):\(l.id):\(Int(reset))"] = (a, l)
            }
        }
        let pending = await center.pendingNotificationRequests().map(\.identifier).filter { $0.hasPrefix(prefix) }
        let stale = pending.filter { wanted[$0] == nil }
        if !stale.isEmpty { center.removePendingNotificationRequests(withIdentifiers: stale) }
        for (id, (a, l)) in wanted where !pending.contains(id) {
            let content = UNMutableNotificationContent()
            content.title = "\(a.name) 额度已重置"
            content.body = "\(l.title) 窗口刚刚重置，\(a.name) 又能用了。"
            content.sound = .default
            content.userInfo = ["kind": "usage_reset"]
            let fire = max(60, (l.reset ?? now) - now + 30)
            let req = UNNotificationRequest(identifier: id, content: content,
                                            trigger: UNTimeIntervalNotificationTrigger(timeInterval: fire, repeats: false))
            try? await center.add(req)
        }
    }
}
