import SwiftUI
import UIKit

/// One agent's menu, the same wherever an agent shows: the live avatar in a conversation
/// (right-click / long-press via `NativeMenu`), a row in the chat list, the Overview's scan card
/// and agent rows. Top-level agents and workers get the same items; pinning a worker puts it under
/// its coordinator in the chat list, archiving files it away (or waits for its running turn to end
/// before archiving).
///
/// The sheets and prompts the items open live once at the window's root (`KeyboardHost`), so a
/// menu can sit anywhere, even in a row that moves or disappears while its sheet is open.
struct AgentMenu: View {
    @Environment(AppModel.self) private var model
    @Environment(Nav.self) private var nav
    let id: String

    struct Action {
        let title: String
        let icon: String
        let perform: @MainActor () -> Void
    }

    enum Item {
        case action(Action)
        case submenu(title: String, icon: String, children: [Action])
    }

    // The Mac drops a menu item's icon unless the label style asks for it.
    var body: some View {
        let entries = Self.items(id: id, model: model, nav: nav)
        ForEach(Array(entries.enumerated()), id: \.offset) { _, entry in
            switch entry {
            case .action(let act):
                actionView(act)
            case .submenu(let title, let icon, let children):
                Menu {
                    ForEach(Array(children.enumerated()), id: \.offset) { _, child in
                        actionView(child)
                    }
                } label: {
                    Label(title, systemImage: icon)
                }
            }
        }
        .labelStyle(.titleAndIcon)
    }

    @ViewBuilder
    private func actionView(_ act: Action) -> some View {
        if act.icon.isEmpty {
            Button(act.title, action: act.perform)
        } else {
            Button(action: act.perform) {
                Label(act.title, systemImage: act.icon)
            }
        }
    }

    /// Single source of truth for both SwiftUI `AgentMenu` and UIKit `NativeMenu` presentation.
    @MainActor
    static func items(id: String, model: AppModel, nav: Nav) -> [Item] {
        let agent = AgentFacts(id: id, model: model)
        if agent.isSubagent {
            // A subagent lives inside its parent's tool call: it can be looked at, not renamed,
            // pinned, filed or archived.
            var out: [Item] = [
                .action(Action(title: "Details", icon: "info.circle") { nav.keys.details = id }),
            ]
            if let parent = agent.parentConversation {
                let parentTitle = model.summary(parent)?.title ?? "Parent"
                out.append(.action(Action(title: "Open \(parentTitle)", icon: "arrow.up.left") { nav.openMember(parent) }))
            }
            if let copied = agent.copyableBoardID(model) {
                out.append(.action(Action(title: "Copy ID", icon: "doc.on.doc") { UIPasteboard.general.string = copied }))
            }
            return out
        }

        var out: [Item] = [
            .action(Action(title: "Details", icon: "info.circle") { nav.keys.details = id }),
            .action(Action(title: "Rename", icon: "pencil") { nav.keys.renaming = id }),
        ]
        if !agent.archived, !agent.archiving {
            out.append(.action(Action(
                title: agent.pinned ? "Unpin" : "Pin",
                icon: agent.pinned ? "pin.slash" : "pin"
            ) { agent.togglePin(model) }))
        }
        out.append(.action(Action(title: "Change Avatar", icon: "paintpalette") { nav.keys.picking = agent.pickerTarget }))
        if let copied = agent.copyableBoardID(model) {
            out.append(.action(Action(title: "Copy ID", icon: "doc.on.doc") { UIPasteboard.general.string = copied }))
        }
        if !agent.isWorker, !agent.archived {
            var sectionItems: [Action] = model.sections.map { section in
                Action(title: section, icon: "") { nav.move(id, to: section, model) }
            }
            sectionItems.append(Action(title: "New Section", icon: "folder.badge.plus") { nav.keys.newSectionFor = id })
            if agent.summary?.section != nil {
                sectionItems.append(Action(title: "Remove from Section", icon: "folder.badge.minus") { nav.move(id, to: nil, model) })
            }
            out.append(.submenu(title: "Move to Section", icon: "folder", children: sectionItems))
        }
        out.append(.action(Action(
            title: agent.archived ? "Unarchive" : (agent.archiving ? "Cancel Archive" : "Archive"),
            icon: (agent.archived || agent.archiving) ? "tray.and.arrow.up" : "archivebox"
        ) { agent.toggleArchive(model, nav) }))
        return out
    }

    /// Presents the same system `AgentMenu` anchored at `rect` inside `view` (used by web
    /// surfaces such as `.live-avatar` through `NativeMenu`).
    @MainActor
    static func present(id: String, in view: UIView, rect: CGRect, model: AppModel, nav: Nav) {
        var handlers: [String: @MainActor () -> Void] = [:]
        var nextID = 0
        func row(for act: Action) -> NativeMenu.Row {
            let key = "a\(nextID)"
            nextID += 1
            handlers[key] = act.perform
            return NativeMenu.Row(id: key, title: act.title, subtitle: nil,
                                  icon: act.icon.isEmpty ? nil : act.icon, checked: false)
        }
        let rows: [NativeMenu.Row] = items(id: id, model: model, nav: nav).map { entry in
            switch entry {
            case .action(let act):
                return row(for: act)
            case .submenu(let title, let icon, let children):
                return NativeMenu.Row(id: nil, title: title, subtitle: nil,
                                      icon: icon.isEmpty ? nil : icon, checked: false,
                                      children: children.map(row(for:)))
            }
        }
        NativeMenu.present(in: view, rect: rect, title: nil, rows: rows) { row in
            if let key = row.id as? String { handlers[key]?() }
        }
    }
}

/// What the menu and its sheets need to know about one agent, from whatever the app has loaded:
/// its row in the chat list, or its place in a coordinator's swarm.
@MainActor
struct AgentFacts {
    let id: String
    let summary: SessionSummary?
    let swarm: SwarmDetail?
    let member: Member?

    init(id: String, model: AppModel) {
        self.id = id
        summary = model.summary(id) ?? model.archived.first { $0.id == id }
        let pair = model.member(for: id)
        // A coordinator is the first member of its own swarm: it is still a top-level agent.
        let isMember = pair != nil && pair?.swarm.id != id
        swarm = isMember ? pair?.swarm : nil
        member = isMember ? pair?.member : nil
        // A pinned worker's row shows before its coordinator's swarm has loaded.
        let pin = model.pinnedWorkers.lazy.compactMap { coord, pins in pins.first { $0.id == id }.map { (coord, $0) } }.first
        pinnedIn = pin?.0
        // An unpinned worker floated in the chat list because it asks is still unpinned: its menu offers Pin.
        pinName = pin?.1.name ?? model.askingName(of: id)
        coordinator = swarm?.id ?? pin?.0 ?? model.askingCoordinator(for: id)
        archivedTop = model.archived.contains { $0.id == id }
        pendingArchive = model.pendingArchive.contains(id)
        look = model.look(of: id)
    }

    /// Started inside another agent's tool call.
    var isSubagent: Bool { summary?.isSubagent == true || member?.isSubagent == true }
    /// The agent whose call started it.
    var parentConversation: String? { member?.parentConversation ?? summary?.swarm }

    /// The coordinator a worker belongs to.
    private let coordinator: String?
    private let pinnedIn: String?
    private let pinName: String?
    private let archivedTop: Bool
    private let pendingArchive: Bool

    var isWorker: Bool { coordinator != nil || summary?.isWorker == true }
    /// Its id on the board, what agents address it by (a worker's member name), what Copy ID
    /// copies. Nil for a conversation that is not on the board: its conversation id means nothing
    /// to the user (2026-12-01), so nothing is copied then.
    @MainActor func boardID(_ model: AppModel) -> String? {
        if !isSubagent, let name = member?.name, name != "coordinator" { return name }
        return model.boardIDs[id]
    }
    /// What Copy ID puts on the pasteboard: the board id as a mention (`@workspace`, `BoardID`).
    @MainActor func copyableBoardID(_ model: AppModel) -> String? {
        boardID(model).flatMap(BoardID.copyable)
    }
    var name: String {
        if let member { return member.label }
        if let title = summary?.title, !title.isEmpty { return plain(title) }
        return pinName ?? "Agent"
    }
    var pinned: Bool { archived ? false : (isWorker ? pinnedIn != nil : summary?.isPinned == true) }
    var archived: Bool {
        if let member { return ["stopped", "killed"].contains(member.state) }
        return archivedTop
    }
    var archiving: Bool { !archived && pendingArchive }
    /// Its mark, as everywhere else (`AppModel.look(of:)`).
    let look: Look
    var pickerTarget: IconPickerTarget {
        IconPickerTarget(id: id, name: name, look: look,
                         custom: [member?.shape ?? summary?.shape, member?.face ?? summary?.face,
                                  member?.color ?? summary?.color].contains { $0 != nil })
    }

    func togglePin(_ model: AppModel) {
        guard !archived, !archiving else { return }
        if let coordinator {
            model.togglePinnedWorker(id, name: member?.name ?? name, in: coordinator)
        } else if let summary {
            Task { await model.organize(id, ["pinned": AppModel.pinValue(!summary.isPinned)]) }
        }
    }

    func toggleArchive(_ model: AppModel, _ nav: Nav) {
        let shouldArchive = !archived && !archiving
        let change: [String: Any] = shouldArchive ? ["archived": true, "pinned": false] : ["archived": false]
        let deferring = shouldArchive && model.isInTurn(id)
        Task { await model.organize(id, change) }
        if shouldArchive, !deferring, !isWorker, nav.current == id { nav.home() }
    }
}

/// A conversation whose Details sheet is open.
struct InfoTarget: Identifiable {
    let id: String
}
