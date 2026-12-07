import Foundation

/// What folds in the chat list (the user, 2026-12-06, app-bugs#212): a top-level chat with workers
/// under it folds them away, and the archive folds (closed until he opens it). Section headers
/// (Pinned, his own sections, Recent) are plain titles that never fold. A folded chat whose workers
/// want the user shows the one that wants him most in place of its chevron (app-bugs#235).
///
/// Kept as the keys he toggled, one per line, in `@AppStorage("sidebarFolds")`. Keys of the
/// section folds from before (`pinned`, `recent`, `section:<name>`) are ignored and dropped on the
/// next write, so a list folded then opens again after the update.
struct SidebarFolds: Equatable {
    /// The `UserDefaults` key the folds are kept under.
    static let storageKey = "sidebarFolds"
    static let archived = "archived"
    static func group(_ id: String) -> String { "group:" + id }

    private(set) var keys: [String]

    init(raw: String) {
        var seen = Set<String>()
        keys = raw.split(separator: "\n").map(String.init).filter { Self.folds($0) && seen.insert($0).inserted }
    }

    var raw: String { keys.joined(separator: "\n") }

    /// Whether `key` is something that folds at all.
    static func folds(_ key: String) -> Bool {
        key == archived || (key.hasPrefix("group:") && key.count > "group:".count)
    }

    /// Whether `key` shows open. A search opens everything; the archive starts closed, a group open.
    func isExpanded(_ key: String, searching: Bool) -> Bool {
        if searching || !Self.folds(key) { return true }
        let toggled = keys.contains(key)
        return key == Self.archived ? toggled : !toggled
    }

    /// Flips `key`; keys that do not fold are left alone.
    func toggling(_ key: String) -> SidebarFolds {
        guard Self.folds(key) else { return self }
        var next = self
        if let i = next.keys.firstIndex(of: key) { next.keys.remove(at: i) } else { next.keys.append(key) }
        return next
    }

    /// The workers shown under a top-level chat: all of them while open, none while folded (a
    /// folded chat points at the worker that wants the user with `collapsedIndicator` instead).
    static func shownWorkers(_ workers: [String], expanded: Bool) -> [String] {
        expanded ? workers : []
    }

    /// What a worker wants of the user, as its icon's dot shows it: a question (orange) over an unread
    /// reply (blue).
    enum Attention: Int, Comparable {
        case unread = 1, asking = 2
        static func < (a: Attention, b: Attention) -> Bool { a.rawValue < b.rawValue }
    }

    /// The worker whose icon stands in for a folded chat's chevron: the one that wants the user most,
    /// the first in list order among equals; nil while open or when none wants him.
    static func collapsedIndicator(_ workers: [(id: String, attention: Attention?)], expanded: Bool) -> String? {
        guard !expanded else { return nil }
        var best: (id: String, attention: Attention)?
        for w in workers {
            guard let a = w.attention else { continue }
            if best == nil || a > best!.attention { best = (w.id, a) }
        }
        return best?.id
    }

    /// Whether the top-level row `parent` is lit: it is the chat in the main column, or the chat
    /// there is one of its workers whose own row is not shown (folded, or never listed).
    static func selectsParent(_ parent: String, selection: String?, ownerOfSelection: String?, shownWorkers: [String]) -> Bool {
        guard let selection else { return false }
        if selection == parent { return true }
        return ownerOfSelection == parent && !shownWorkers.contains(selection)
    }
}
