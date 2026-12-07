import SwiftUI

/// Every conversation in one list: pinned first, then the user's own sections, then the rest, then
/// the archive (folded until he opens it). A chat with workers under it folds them from the chevron
/// at its row's end; of the section headers only Archived folds (`SidebarFolds`, app-bugs#212).
struct ThreadsView: View {
    @Environment(AppModel.self) private var model
    let open: (String) -> Void
    let newChat: () -> Void
    /// A column that is always visible (iPad, Mac): the system's sidebar look and selection.
    var sidebar = false
    @State private var query = ""
    @State private var renamingSection: String?
    @State private var name = ""
    @Environment(Nav.self) private var nav
    /// The chat in the main column. Read here, not passed in: the split view's sidebar closure is
    /// not re-run when `nav.current` changes, so a passed-in value kept the launch selection and
    /// the iPad and Mac sidebars never moved their highlight.
    private var selection: String? { nav.current }
    @FocusState private var searching: Bool
    /// The sidebar list keeps its own side margin, so these insets put a row's highlight on the
    /// search field's edges. Measured: on the Mac the field spans 8–336pt and the margin is 10.5pt;
    /// on the iPad the margin already matches the field (16pt).
#if targetEnvironment(macCatalyst)
    private static let rowSide: CGFloat = -2.5
#else
    private static let rowSide: CGFloat = 0
#endif

    private var filtered: [SessionSummary] {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return model.sessions }
        return model.sessions.filter {
            Fuzzy.score(q, plain($0.title)) != nil || $0.preview.localizedCaseInsensitiveContains(q)
                || ($0.cwd ?? "").localizedCaseInsensitiveContains(q)
        }
    }

    var body: some View {
        let _ = Perf.count("body.ThreadsView")
        let all = filtered
        let pinned = all.filter(\.isPinned)
        let rest = all.filter { !$0.isPinned }
        chatList(all: all, pinned: pinned, rest: rest)
            .onAppear {
                if sidebar { nav.keys.sidebarVisible = true }
            }
            .onDisappear {
                if sidebar { nav.keys.sidebarVisible = false }
            }
        .searchable(text: $query)
        .searchFocused($searching)
        .onChange(of: nav.keys.searchFocus) { _, _ in searching = true }
        .navigationTitle("Chats")
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { try? await model.refreshList() }
        // Settings and New Chat float at the sidebar's foot, over the list's soft bottom edge. No
        // command center button: it opens from ⌘P, and without a keyboard it is not called up from
        // the interface (the user, 2026-12-01).
        .modifier(FootChrome(sidebar: sidebar, newChat: newChat))
        .textPrompt("Rename Section", isPresented: Binding(get: { renamingSection != nil }, set: { if !$0 { renamingSection = nil } }),
                    text: $name, placeholder: "Name") {
            if let old = renamingSection { Task { await model.renameSection(old, to: name) } }
        }
    }

    /// The groups he folded (and Archived when he opened it, since it starts folded), kept across
    /// launches. Local state, written through to `UserDefaults`: a write to `@AppStorage` comes back
    /// to the list outside the toggle's animation, and rows popped in and out (app-bugs#235).
    @State private var folds = SidebarFolds(raw: UserDefaults.standard.string(forKey: SidebarFolds.storageKey) ?? "")

    private var searchingNow: Bool { !query.trimmingCharacters(in: .whitespaces).isEmpty }

    private func isExpanded(_ key: String) -> Bool {
        folds.isExpanded(key, searching: searchingNow)
    }

    private func toggle(_ key: String) {
        guard !nav.isIgnoringDrawerTap else { return }
        let next = folds.toggling(key)
        UserDefaults.standard.set(next.raw, forKey: SidebarFolds.storageKey)
        withAnimation(Motion.standard) { folds = next }
    }

    private var archivedFiltered: [SessionSummary] {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return model.archived }
        return model.archived.filter {
            Fuzzy.score(q, plain($0.title)) != nil || ($0.cwd ?? "").localizedCaseInsensitiveContains(q)
        }
    }

    @ViewBuilder
    private func chatList(all: [SessionSummary], pinned: [SessionSummary], rest: [SessionSummary]) -> some View {
        let archived = archivedFiltered
        List {
            Section {
                ForEach(Page.allCases, id: \.self) { page in
                    PageRow(page: page, selected: nav.page == page) {
                        guard !nav.isIgnoringDrawerTap else { return }
                        nav.openPage(page)
                    }
                    .modifier(RowChrome(sidebar: sidebar, side: Self.rowSide))
                }
            }
            if !pinned.isEmpty {
                titled("Pinned") { rows(pinned) }
            }
            ForEach(model.sections, id: \.self) { section in
                let mine = rest.filter { $0.section == section }
                if !mine.isEmpty {
                    titled(section, menu: {
                        Button {
                            name = section
                            renamingSection = section
                        } label: {
                            Label("Rename", systemImage: "pencil")
                        }
                        Button(role: .destructive) { Task { await model.deleteSection(section) } } label: {
                            Label("Delete Section", systemImage: "trash")
                        }
                    }) { rows(mine) }
                }
            }
            let loose = rest.filter { $0.section == nil || !model.sections.contains($0.section ?? "") }
            if !loose.isEmpty {
                titled("Recent") { rows(loose) }
            }
            if !archived.isEmpty {
                foldable("Archived", key: SidebarFolds.archived) {
                    ForEach(archived) { s in
                        SidebarRow(session: s, selected: s.id == selection, sidebar: sidebar, open: {
                            guard !nav.isIgnoringDrawerTap else { return }
                            open(s.id)
                        }) { AgentMenu(id: s.id) }
                            .modifier(RowChrome(sidebar: sidebar, side: Self.rowSide))
                            .contextMenu { AgentMenu(id: s.id) }
                    }
                }
            }
        }
        .modifier(ListLook(sidebar: sidebar))
        .animation(Motion.standard, value: folds)
        .environment(\.defaultMinListRowHeight, 0)
        .environment(\.defaultMinListHeaderHeight, 0)
        .overlay {
            if !model.loadedOnce, model.lastError == nil {
                WaitSpinner()
            } else if model.loadedOnce, model.sessions.isEmpty, model.archived.isEmpty {
                ContentUnavailableView("No chats yet", systemImage: "bubble.left")
            } else if let e = model.lastError, !model.connected, model.sessions.isEmpty {
                ContentUnavailableView("Not connected", systemImage: "network.slash", description: Text(e))
            } else if searchingNow, all.isEmpty, archived.isEmpty {
                ContentUnavailableView.search(text: query)
            }
        }
    }

    /// A section under a plain title that does not fold (Pinned, his own sections, Recent).
    private func titled<Content: View, MenuItems: View>(
        _ title: String,
        @ViewBuilder menu: () -> MenuItems = { EmptyView() },
        @ViewBuilder content: () -> Content
    ) -> some View {
        Section {
            content()
        } header: {
            SectionHeader(title: title, expanded: nil, sidebar: sidebar)
                .contextMenu { menu() }
        }
    }

    /// A section whose header folds it, like the sections of a Finder or Mail sidebar: only Archived.
    private func foldable<Content: View>(_ title: String, key: String, @ViewBuilder content: () -> Content) -> some View {
        let expanded = isExpanded(key)
        return Section {
            if expanded { content() }
        } header: {
            SectionHeader(title: title, expanded: expanded, sidebar: sidebar) { toggle(key) }
        }
    }

    @ViewBuilder
    private func rows(_ sessions: [SessionSummary]) -> some View {
        ForEach(sessions) { s in
            let pins = model.pinnedWorkers[s.id] ?? []
            // Unpinned workers asking a question float under their coordinator until answered (app-bugs#100).
            let floating = model.floatingWorkers(of: s.id)
            let groupKey = SidebarFolds.group(s.id)
            let expanded = isExpanded(groupKey)
            let shown = SidebarFolds.shownWorkers((pins + floating).map(\.id), expanded: expanded)
            // A worker in the main column lights its own row when it shows one, else its coordinator's.
            let ownerOfSelection = selection.flatMap { model.swarm(for: $0)?.id }
            let selectsCoordinator = SidebarFolds.selectsParent(s.id, selection: selection,
                                                                ownerOfSelection: ownerOfSelection, shownWorkers: shown)
            SidebarRow(session: s, selected: selectsCoordinator, sidebar: sidebar, open: {
                guard !nav.isIgnoringDrawerTap else { return }
                open(s.id)
            }, fold: pins.isEmpty && floating.isEmpty ? nil : RowFold(
                expanded: expanded, workers: pins + floating, asking: model.askingWorkerIDs(of: s.id)
            ) { toggle(groupKey) }) { AgentMenu(id: s.id) }
                .modifier(RowChrome(sidebar: sidebar, side: Self.rowSide))
                .contextMenu { AgentMenu(id: s.id) }
            ForEach(pins.filter { shown.contains($0.id) }, id: \.id) { pin in
                PinnedWorkerRow(
                    pin: pin,
                    swarmID: s.id,
                    selected: selection == pin.id
                ) {
                    guard !nav.isIgnoringDrawerTap else { return }
                    nav.openInMain(pin.id)
                }
                .modifier(RowChrome(sidebar: sidebar, side: Self.rowSide))
                .contextMenu { AgentMenu(id: pin.id) }
            }
            ForEach(floating.filter { shown.contains($0.id) }, id: \.id) { worker in
                PinnedWorkerRow(
                    pin: worker,
                    swarmID: s.id,
                    selected: selection == worker.id
                ) {
                    guard !nav.isIgnoringDrawerTap else { return }
                    nav.openInMain(worker.id)
                }
                .modifier(RowChrome(sidebar: sidebar, side: Self.rowSide))
                .contextMenu { AgentMenu(id: worker.id) }
            }
        }
    }
}

/// Where the foot goes. The iPhone drawer uses the system's bottom bar, with the search field
/// between the buttons (where the system already put it), as in Mail and Notes. The iPad and Mac
/// sidebar keep the search field at the top, which a system bottom bar takes away on the iPad, so
/// they float `SidebarFoot` over the list fading out behind it.
private struct FootChrome: ViewModifier {
    @Environment(AppModel.self) private var model
    @Environment(Nav.self) private var nav
    @Environment(\.openWindow) private var openWindow
    let sidebar: Bool
    let newChat: () -> Void

    func body(content: Content) -> some View {
#if targetEnvironment(macCatalyst)
        fadingFoot(content)
#else
        if sidebar {
            // The iPad root ignores the keyboard outside the split view, but the sidebar column is a
            // UIKit container of its own: an external keyboard's shortcut bar still lifted the foot
            // while the composer had focus (app-bugs#5).
            fadingFoot(content)
                .ignoresSafeArea(.keyboard, edges: .bottom)
        } else {
            content.toolbar {
                ToolbarItem(placement: .bottomBar) {
                    Button {
                        guard !nav.isIgnoringDrawerTap else { return }
                        model.openSettings(openWindow)
                    } label: { RoundIcon(symbol: "gearshape") }
                        .buttonBorderShape(.circle)
                        .accessibilityLabel("Settings")
                }
                ToolbarSpacer(.flexible, placement: .bottomBar)
                DefaultToolbarItem(kind: .search, placement: .bottomBar)
                ToolbarSpacer(.flexible, placement: .bottomBar)
                ToolbarItem(placement: .bottomBar) {
                    Button(action: newChat) { RoundIcon(symbol: "square.and.pencil") }
                        .buttonBorderShape(.circle)
                        .accessibilityLabel("New chat")
                }
            }
        }
#endif
    }

    /// Top of the foot, in global coordinates, once laid out.
    @State private var footTop: CGFloat?

    /// The sidebar's foot over the list, which fades out behind it like the chat behind the
    /// composer (`.composer-mask`). The system's scroll edge effect drew a hard-edged blur band in
    /// a sidebar (app-bugs#7, "非常突兀"), and the column's background (glass, vibrancy) has no
    /// color a gradient could end in, so the rows themselves fade to transparent instead.
    private func fadingFoot(_ content: Content) -> some View {
        content
            .scrollEdgeEffectHidden(true, for: .bottom)
            .mask {
                GeometryReader { g in
                    let top = (footTop ?? .greatestFiniteMagnitude) - g.frame(in: .global).minY
                    Self.fade(height: g.size.height, top: top)
                }
                .ignoresSafeArea()
            }
            .safeAreaBar(edge: .bottom) {
                SidebarFoot(newChat: newChat)
                    .onGeometryChange(for: CGFloat.self) { $0.frame(in: .global).minY } action: { footTop = $0 }
            }
    }

    /// Opaque down to a row's height above the foot, then eased to clear at the buttons' bottom
    /// edge, so the rows still show faintly behind the buttons.
    private static func fade(height: CGFloat, top: CGFloat) -> LinearGradient {
        let h = max(height, 1)
        let start = min(max((top - PaneSafariBar.circleSize) / h, 0), 1)
        let end = min(max((top + PaneSafariBar.circleSize) / h, start), 1)
        let at = { (f: CGFloat) in start + (end - start) * f }
        return LinearGradient(stops: [
            .init(color: .black, location: start),
            .init(color: .black.opacity(0.84), location: at(0.25)),
            .init(color: .black.opacity(0.5), location: at(0.55)),
            .init(color: .black.opacity(0.16), location: at(0.82)),
            .init(color: .clear, location: end),
        ], startPoint: .top, endPoint: .bottom)
    }
}

/// The iPad and Mac sidebar's foot: Settings at the left, New Chat at the right, round glass buttons
/// over the list fading out behind them (`FootChrome.fadingFoot`).
private struct SidebarFoot: View {
    @Environment(AppModel.self) private var model
    @Environment(Nav.self) private var nav
    @Environment(\.openWindow) private var openWindow
    let newChat: () -> Void

    var body: some View {
        HStack {
            button("gearshape", label: "Settings") { model.openSettings(openWindow) }
            Spacer(minLength: 0)
            button("square.and.pencil", label: "New chat", action: newChat)
        }
        .padding(.horizontal, PaneSafariBar.horizontalPad)
        .padding(.bottom, PaneSafariBar.bottomPad)
    }

    private func button(_ symbol: String, label: String, action: @escaping () -> Void) -> some View {
        Button {
            guard !nav.isIgnoringDrawerTap else { return }
            action()
        } label: {
            Image(systemName: symbol)
                .font(.system(size: PaneSafariBar.iconSize, weight: .medium))
                .foregroundStyle(.primary)
                .frame(width: PaneSafariBar.circleSize, height: PaneSafariBar.circleSize)
                .glassControl(.circle)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }
}

/// A pinned worker, indented under its coordinator's row: picking it opens it in the main column. An
/// unpinned worker asking a question floats in the same row until it is answered (`floatingWorkers`).
private struct PinnedWorkerRow: View {
    @Environment(AppModel.self) private var model
    let pin: AppModel.PinnedWorker
    let swarmID: String
    let selected: Bool
    let open: () -> Void
    @State private var hovering = false

    var body: some View {
        let _ = Perf.count("body.PinnedWorkerRow")
        let members = model.swarms[swarmID]?.members ?? []
        let member = members.first { $0.conversation == pin.id }
        let look = model.look(of: pin.id)
        let name = member?.label ?? pin.name
        let unread = !selected && model.isUnread(pin)
        let state = model.agentState(pin.id)
        Button(action: open) {
            HStack(spacing: RowMetrics.gap) {
                AgentIcon(look: look, size: RowMetrics.workerIcon,
                          state: state,
                          unread: unread, spinner: true, tier: .sidebar)
                Text(name)
                    .font(.ui(size: 17, weight: unread ? .semibold : .regular))
                    .foregroundStyle(Color.primary)
                    .lineLimit(1)
                Spacer(minLength: 4)
            }
            // The worker's icon sits under its coordinator's title.
            .padding(.leading, RowMetrics.titleInset)
            .padding(.trailing, RowMetrics.trailing)
            .frame(minHeight: RowMetrics.workerHeight)
            .hitArea(.rect)
        }
#if targetEnvironment(macCatalyst)
        .buttonStyle(.plain)
#else
        .buttonStyle(.borderless)
#endif
        .background(RowMetrics.fill(selected: selected, hovering: hovering), in: .rect(cornerRadius: RowMetrics.radius))
        .onHover { hovering = $0 }
        .onChange(of: selected ? pin.unreadAt : nil, initial: true) { _, _ in
            if selected, NotificationManager.shared.isAppActive {
                model.markRead(pin.id)
            }
        }
        .accessibilityLabel(state == .asking ? "\(name), waiting on you" : unread ? "\(name), unread" : name)
    }
}

/// The drawer on iPhone paints its own background; a sidebar column keeps the system material.
private struct ListLook: ViewModifier {
    let sidebar: Bool

    func body(content: Content) -> some View {
        if sidebar {
            content.listStyle(.sidebar).listSectionSpacing(RowMetrics.sectionGap)
        } else {
            content.listStyle(.plain).scrollContentBackground(.hidden).background(Color.paper)
        }
    }
}

/// Every chat row's list chrome: no system background or separator, our own tight insets.
private struct RowChrome: ViewModifier {
    let sidebar: Bool
    let side: CGFloat

    func body(content: Content) -> some View {
        content
            .listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets(top: 1, leading: sidebar ? side : 8, bottom: 1, trailing: sidebar ? side : 8))
            .listRowSeparator(.hidden)
    }
}

/// Wiki, Environment or Channels at the top of the chat list: a symbol where a chat has its avatar, and the name.
private struct PageRow: View {
    let page: Page
    let selected: Bool
    let open: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: open) {
            HStack(spacing: 0) {
                Image(systemName: page.symbol)
                    .font(.system(size: RowMetrics.icon * 0.62, weight: .regular))
                    .foregroundStyle(Color.accentColor)
                    .frame(width: RowMetrics.icon, height: RowMetrics.icon)
                    .padding(.leading, RowMetrics.lead)
                Text(page.title)
                    .font(.ui(size: 17))
                    .foregroundStyle(Color.primary)
                    .lineLimit(1)
                    .padding(.leading, RowMetrics.gap)
                Spacer(minLength: 6)
            }
            .padding(.trailing, RowMetrics.trailing)
            .frame(minHeight: RowMetrics.height)
            .hitArea(.rect)
        }
#if targetEnvironment(macCatalyst)
        .buttonStyle(.plain)
#else
        .buttonStyle(.borderless)
#endif
        .background(RowMetrics.fill(selected: selected, hovering: hovering), in: .rect(cornerRadius: RowMetrics.radius))
        .onHover { hovering = $0 }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

/// The sizes of the chat list, one place for both row kinds so their columns line up.
enum RowMetrics {
#if targetEnvironment(macCatalyst)
    // TestFlight's Mac sidebar (the user, 2026-11-27): 36 pt rows, 22 pt icons, 14 pt text.
    static let icon: CGFloat = 22
    static let workerIcon: CGFloat = 18
    static let height: CGFloat = 36
    static let workerHeight: CGFloat = 32
    static let radius: CGFloat = Corner.row
    static let spinner: CGFloat = 14
    static let sectionGap: CGFloat = 12
#else
    static let icon: CGFloat = 30
    static let workerIcon: CGFloat = 24
    static let height: CGFloat = 44
    static let workerHeight: CGFloat = 40
    static let radius: CGFloat = Corner.tile
    static let spinner: CGFloat = 17
    static let sectionGap: CGFloat = 12
#endif
    /// Room ahead of the icon (the unread and question dots sit on the avatar).
    static let lead: CGFloat = 6
    static let gap: CGFloat = 10
    static let trailing: CGFloat = 10
    /// The fold chevron's tap target at a chat row's end.
    static var foldWidth: CGFloat { height - 12 }
    /// A folded chat's worker icon standing in for its chevron: smaller than a worker row's, so the
    /// dot stays clear of the title.
    static var foldIcon: CGFloat { workerIcon - 4 }
    /// Where a top-level row's title starts: the worker rows indent their icon to it.
    static var titleInset: CGFloat { lead + icon + gap }

    /// Selected is the plain grey of a Mac sidebar, so the row keeps its own colors; hovering is lighter.
    static func fill(selected: Bool, hovering: Bool) -> Color {
        if selected { return Color(.systemFill) }
        return hovering ? Color(.quaternarySystemFill) : .clear
    }
}

/// The one fold chevron of the chat list (Archived's header, a chat's workers): pointing right
/// while folded, down while open.
private struct FoldChevron: View {
    let expanded: Bool
    var size: CGFloat = ui(14)

    var body: some View {
        Image(systemName: "chevron.right")
            .font(.system(size: size, weight: .semibold))
            .foregroundStyle(Color.ink2)
            .rotationEffect(.degrees(expanded ? 90 : 0))
            .animation(Motion.standard, value: expanded)
    }

    /// On the Mac a chevron shows while the pointer is over its row or header, or when folded, as in
    /// Finder's sidebar; touch screens always show it.
    static func shows(expanded: Bool, hovering: Bool) -> Bool {
#if targetEnvironment(macCatalyst)
        hovering || !expanded
#else
        true
#endif
    }
}

/// A row's fold: whether its workers show, the workers (to point at one while folded), and the action.
struct RowFold {
    let expanded: Bool
    let workers: [AppModel.PinnedWorker]
    /// Those of `workers` waiting on a question.
    let asking: Set<String>
    let toggle: () -> Void
}

/// The end of a chat row with workers: the fold chevron, or while folded and a worker wants the user
/// (a question, an unread reply), that worker's icon with its dot, so he knows to open the group
/// (the user, 2026-12-06, app-bugs#235). Its own view, so only it wakes for the workers' dots.
private struct FoldControl: View {
    @Environment(AppModel.self) private var model
    let fold: RowFold
    let hovering: Bool
    /// Room after it (`SidebarRow.foldTrail`).
    let trail: CGFloat

    var body: some View {
        let lead = SidebarFolds.collapsedIndicator(fold.workers.map { w in
            let attention: SidebarFolds.Attention? = fold.asking.contains(w.id) ? .asking : model.isUnread(w) ? .unread : nil
            return (id: w.id, attention: attention)
        }, expanded: fold.expanded)
        let worker = lead.flatMap { id in fold.workers.first { $0.id == id } }
        Button(action: fold.toggle) {
            mark(worker)
                .frame(width: RowMetrics.foldWidth, height: RowMetrics.height)
                .padding(.trailing, trail)
                .hitArea(.rect)
        }
#if targetEnvironment(macCatalyst)
        .buttonStyle(.plain)
#else
        .buttonStyle(.borderless)
        .hoverEffect(.highlight)
#endif
        .accessibilityLabel(fold.expanded ? "Fold workers" : "Show workers")
        .accessibilityValue(worker.map { fold.asking.contains($0.id) ? "Waiting on you" : "Unread" } ?? "")
    }

    private func mark(_ worker: AppModel.PinnedWorker?) -> some View {
        ZStack {
            if let worker {
                AgentIcon(look: model.look(of: worker.id), size: RowMetrics.foldIcon,
                          state: model.agentState(worker.id),
                          unread: model.isUnread(worker), spinner: false, tier: .sidebar)
                    .transition(.opacity.combined(with: .scale(scale: 0.6)))
            } else {
                FoldChevron(expanded: fold.expanded, size: ui(12))
                    .opacity(FoldChevron.shows(expanded: fold.expanded, hovering: hovering) ? 1 : 0)
                    .transition(.opacity)
            }
        }
        .animation(Motion.standard, value: worker?.id)
    }
}

/// A section's title in the chat list. With `expanded` it folds the section (only Archived);
/// without, it is a plain title.
private struct SectionHeader: View {
    let title: String
    let expanded: Bool?
    let sidebar: Bool
    var toggle: () -> Void = {}
    @State private var hovering = false

    var body: some View {
        if let expanded {
            Button(action: toggle) {
                label(expanded: expanded)
            }
            .buttonStyle(.plain)
            .onHover { hovering = $0 }
            .accessibilityLabel(title)
            .accessibilityValue(expanded ? "Expanded" : "Collapsed")
            .accessibilityAddTraits(.isHeader)
        } else {
            label(expanded: nil)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isHeader)
        }
    }

    private func label(expanded: Bool?) -> some View {
        HStack(spacing: 6) {
            Text(title)
                .font(.ui(size: 17, weight: .bold))
                .foregroundStyle(Color.ink2)
                .lineLimit(1)
            Spacer(minLength: 4)
            if let expanded {
                FoldChevron(expanded: expanded)
                    .opacity(FoldChevron.shows(expanded: expanded, hovering: hovering) ? 1 : 0)
            }
        }
        .textCase(nil)
        // iPhone drawer: the plain list's own 16.5 pt header margin already reaches the avatars.
        .padding(.leading, sidebar ? Self.sideLeading : -1)
        .padding(.trailing, sidebar ? Self.sideTrailing : 14)
        .padding(.top, 6)
        .padding(.bottom, 2)
        .hitArea(.rect)
    }

    // The sidebar's header already sits inside its own margin; these put the title's left edge on
    // the rows' avatars (build 208 measured it 8 pt to their right on the iPad).
#if targetEnvironment(macCatalyst)
    private static let sideLeading: CGFloat = -5
    private static let sideTrailing: CGFloat = -9
#else
    private static let sideLeading: CGFloat = -8
    private static let sideTrailing: CGFloat = 0
#endif
}

/// A chat in the sidebar (Mac, iPad) and drawer (iPhone), one line: the bloub (blue dot on its
/// top-right when unread, orange when it waits on you), the title and the time. Hover swaps the
/// right end for the "…" menu. A chat with workers under it has a fold chevron at its very end.
struct SidebarRow<Items: View>: View {
    @Environment(AppModel.self) private var model
    let session: SessionSummary
    let selected: Bool
    var sidebar = true
    let open: () -> Void
    var fold: RowFold? = nil
    @ViewBuilder let items: () -> Items
    @State private var hovering = false

    private var unread: Bool { !selected && model.isUnread(session) }

    /// Room after the fold chevron, so it sits under Archived's header chevron (measured on the
    /// iPhone drawer and the iPad sidebar, whose headers keep a wider trailing margin than the rows).
    private var foldTrail: CGFloat {
#if targetEnvironment(macCatalyst)
        0
#else
        sidebar ? 12 : 10
#endif
    }

    var body: some View {
        let _ = Perf.count("body.SidebarRow")
        ZStack(alignment: .trailing) {
            Button(action: open) {
                HStack(spacing: 0) {
                    AgentIcon(look: model.look(of: session.id), size: RowMetrics.icon,
                              state: model.agentState(session.id),
                              unread: unread, spinner: true, tier: .sidebar)
                        .padding(.leading, RowMetrics.lead)
                    Text(plain(session.title))
                        .font(.ui(size: 17, weight: unread ? .semibold : .regular))
                        .foregroundStyle(Color.primary)
                        .lineLimit(1)
                        .padding(.leading, RowMetrics.gap)
                    Spacer(minLength: 6)
                }
                // The title ends before the fold chevron, never under it.
                .padding(.trailing, RowMetrics.trailing + (fold == nil ? 0 : RowMetrics.foldWidth + foldTrail))
                .frame(minHeight: RowMetrics.height)
                .hitArea(.rect)
            }
            .accessibilityValue(session.waitingOnYou ? "Waiting on you" : unread ? "Unread" : "")
#if targetEnvironment(macCatalyst)
            .buttonStyle(.plain)
#else
            .buttonStyle(.borderless)
#endif

            HStack(spacing: 0) {
                // Sibling of the row Button (never nested inside it) so iPadOS List & Button taps never
                // intercept the menu trigger; kept mounted while hidden so opening the popover does not
                // tear down the Menu if pointer hover leaves the row.
                Menu { items() } label: {
                    Image(systemName: "ellipsis")
                        .font(.system(size: ui(14), weight: .semibold))
                        .foregroundStyle(Color.ink2)
                        .frame(width: RowMetrics.height - 6, height: RowMetrics.height - 6)
                        .hitArea(.rect)
                }
#if targetEnvironment(macCatalyst)
                .modifier(QuietMenu())
#else
                .menuStyle(.button)
                .buttonStyle(.borderless)
                .menuIndicator(.hidden)
                .hoverEffect(.highlight)
#endif
                .opacity(hovering ? 1 : 0)
                .allowsHitTesting(hovering)
                .accessibilityLabel("More")
                .padding(.trailing, fold == nil ? 2 : 0)

                // The fold stays the row's last thing, so hovering (the "…" appearing) never moves it.
                if let fold {
                    FoldControl(fold: fold, hovering: hovering, trail: foldTrail)
                }
            }
        }
        .background(RowMetrics.fill(selected: selected, hovering: hovering), in: .rect(cornerRadius: RowMetrics.radius))
        .onHover { hovering = $0 }
        .onChange(of: selected ? (session.unreadAt ?? session.effectiveSortAt) : nil, initial: true) { _, _ in
            if selected, NotificationManager.shared.isAppActive {
                model.markRead(session.id)
            }
        }
    }
}
