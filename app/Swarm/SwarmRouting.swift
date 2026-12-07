import Foundation

/// Pure rules for which swarm owns a conversation and whether tapping an agent reference
/// (chat chip, Overview row, Board link, shortcut) opens it in the main column or the right pane.
///
/// A worker belongs to its coordinator's swarm even when the worker itself has running subagents
/// (never treated as a standalone coordinator). Only top-level conversations (coordinators and
/// standalone chats) open in the main column from member references; workers, pinned or not, open
/// in the right pane or drawer (a pin only gives a worker a row in the chat list).
enum SwarmRouting {
    /// Whether `id` is a worker or subagent rather than a top-level conversation.
    static func isWorker(
        _ id: String,
        summary: SessionSummary?,
        memberCoordinator: @autoclosure () -> String?,
        pinnedCoordinator: @autoclosure () -> String?
    ) -> Bool {
        if summary?.isWorker == true || summary?.isSubagent == true { return true }
        if let coord = summary?.swarm, !coord.isEmpty, coord != id { return true }
        if let coord = memberCoordinator(), !coord.isEmpty, coord != id { return true }
        if let coord = pinnedCoordinator(), !coord.isEmpty, coord != id { return true }
        return false
    }

    /// The coordinator id that owns `id`'s swarm, if any.
    /// Owning-swarm links (summary.swarm, member index, pinned-worker parent) always beat a
    /// self-keyed `hasOwnSwarm` entry so a worker with subagents never shadows its real swarm.
    static func owningSwarmID(
        for id: String,
        summary: SessionSummary?,
        memberCoordinator: @autoclosure () -> String?,
        pinnedCoordinator: @autoclosure () -> String?,
        hasOwnSwarm: @autoclosure () -> Bool
    ) -> String? {
        if let coord = summary?.swarm, !coord.isEmpty, coord != id { return coord }
        if let coord = memberCoordinator(), !coord.isEmpty, coord != id { return coord }
        if let coord = pinnedCoordinator(), !coord.isEmpty, coord != id { return coord }
        if summary?.isWorker == true || summary?.isSubagent == true { return nil }
        if hasOwnSwarm() { return id }
        if let s = summary, (s.members ?? 0) > 0 || (s.subagents ?? 0) > 0 { return id }
        return nil
    }

    /// Whether tapping `id` as an agent reference (`Nav.openMember`, Overview, Board, shortcuts)
    /// switches the main column instead of opening in the right pane / drawer.
    static func opensInMain(
        _ id: String,
        summary: SessionSummary?,
        memberCoordinator: @autoclosure () -> String?,
        pinnedCoordinator: @autoclosure () -> String?,
        owningSwarmID: @autoclosure () -> String?,
        isTopLevelListed: @autoclosure () -> Bool
    ) -> Bool {
        if isWorker(
            id,
            summary: summary,
            memberCoordinator: memberCoordinator(),
            pinnedCoordinator: pinnedCoordinator()
        ) {
            return false
        }
        if owningSwarmID() == id { return true }
        return isTopLevelListed()
    }

    /// Whether the pane keeps showing agent `id` (`Pane.member`) when the chat's layout is
    /// re-validated (swarm or member list refreshed, layout restored). Any agent can be opened in
    /// any chat's pane, including a worker of another group (app-bugs#31), so membership in the
    /// current swarm is not required: the page only falls back to the Overview once the chat list
    /// has loaded and the conversation is known nowhere (deleted).
    static func keepsMemberPane(
        _ id: String,
        swarm: SwarmDetail?,
        listLoaded: Bool,
        isKnown: @autoclosure () -> Bool
    ) -> Bool {
        if let swarm, id == swarm.id || swarm.members.contains(where: { $0.conversation == id }) {
            return true
        }
        return !listLoaded || isKnown()
    }

    /// Whether a session summary belongs in the sidebar's top-level list (Pinned / Sections / Recent).
    /// Workers and subagents belong under their coordinator, never as top-level Recent rows.
    static func isTopLevelRow(
        _ summary: SessionSummary,
        memberCoordinator: @autoclosure () -> String?,
        pinnedCoordinator: @autoclosure () -> String?
    ) -> Bool {
        !isWorker(
            summary.id,
            summary: summary,
            memberCoordinator: memberCoordinator(),
            pinnedCoordinator: pinnedCoordinator()
        )
    }

    /// Whether keyboard shortcuts target the right-hand member pane rather than the main column.
    /// Live keyboard focus (`firstResponder`) always wins over the last-interacted `paneFocused`
    /// fallback, so returning to the main column never keeps routing shortcuts (e.g. ⌘D) to the
    /// right pane (app-bugs#70).
    static func isPaneActive(
        hasPaneMember: Bool,
        split: Bool,
        drawerIsSwarm: Bool,
        showPane: Bool,
        rootFirstResponder: Bool,
        paneFirstResponder: Bool,
        paneFocused: Bool
    ) -> Bool {
        guard hasPaneMember else { return false }
        if !split { return drawerIsSwarm }
        guard showPane else { return false }
        if rootFirstResponder { return false }
        if paneFirstResponder { return true }
        return paneFocused
    }

    /// Maps a Mac Catalyst keyDown event (`NSEvent` modifierFlags, charactersIgnoringModifiers,
    /// keyCode) to a Command Center list step (+1 for ⌃N, -1 for ⌃P, nil otherwise).
    /// Pure helper so unit tests cover Control-only filtering, ASCII/control-char/IME keyCode
    /// matching, and rejecting Shift/Option/Command combinations (app-bugs#78).
    static func paletteControlMove(modifierFlags: UInt64, charactersIgnoringModifiers: String?, keyCode: UInt16) -> Int? {
        // Shift (1<<17) | Control (1<<18) | Option (1<<19) | Command (1<<20) = 0x1E0000.
        guard (modifierFlags & 0x1E0000) == 0x040000 else { return nil }
        let ch = (charactersIgnoringModifiers ?? "").lowercased()
        if ch == "n" || ch == "\u{0E}" { return 1 }
        if ch == "p" || ch == "\u{10}" { return -1 }
        // Non-Latin IME layouts may deliver empty or non-ASCII charactersIgnoringModifiers:
        // fall back to ANSI keyCodes (45 = N, 35 = P).
        if ch.isEmpty || !ch.allSatisfy(\.isASCII) {
            if keyCode == 45 { return 1 }
            if keyCode == 35 { return -1 }
        }
        return nil
    }
}
