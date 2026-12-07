import Foundation

/// What Copy ID puts on the pasteboard: the agent's board id as a mention, `@workspace`, so it can be
/// pasted straight into a message (the user, 2026-12-04). Every Copy ID entry (agent menu, ⇧⌘C, the
/// command center, the menu bar) goes through this one function.
enum BoardID {
    /// `workspace` and `@workspace` both give `@workspace`; never `@@`. Nil for an empty id.
    static func copyable(_ id: String) -> String? {
        let bare = id.trimmingCharacters(in: .whitespacesAndNewlines).drop { $0 == "@" }
        return bare.isEmpty ? nil : "@" + bare
    }
}
