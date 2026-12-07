import Foundation

/// The order of the Overview's Agents list: newest activity first, with a light lift for agents
/// the user opened often in the last week (the user: "frecency, but mainly recency").
///
/// A row's age (now minus the time it shows) is divided by a lift of 1 + 0.1 per open, at most 1.4
/// (four opens). So an often-opened agent passes one up to 1.4 times newer (13m over 10m, 1d over
/// 18h) and never one much newer (13m stays under 8m). Ages under a minute count as a minute, so
/// rows that are all "now" keep their recency order.
enum AgentOrder {
    static let window: Double = 7 * 86_400
    static let perOpen = 0.1
    static let maxOpens = 4

    /// Ids by rank, best first. `at` is the time each row shows; ties keep the given order.
    static func rank(_ rows: [(id: String, at: Double)], opens: [String: Int], now: Double) -> [String] {
        func score(_ r: (id: String, at: Double)) -> Double {
            let age = max(now - r.at, 60)
            let lift = 1 + perOpen * Double(min(opens[r.id] ?? 0, maxOpens))
            return age / lift
        }
        return rows.enumerated()
            .sorted { a, b in
                let (sa, sb) = (score(a.element), score(b.element))
                return sa != sb ? sa < sb : a.offset < b.offset
            }
            .map(\.element.id)
    }

    /// Opens in the last week, by conversation id (`RecentUse`).
    static func recentOpens(now: Double = Date().timeIntervalSince1970) -> [String: Int] {
        RecentUse.counts(within: window, now: now)
    }

    static func rankKey(_ m: Member) -> String { m.conversation ?? m.name }

    /// What re-sorts the Agents list: a member (worker or subagent) coming or going, a post, or a state change.
    static func rankSignature(for members: [Member]) -> String {
        members
            .map { "\(rankKey($0)):\($0.lastPost?.seq ?? 0):\($0.state)" }
            .joined(separator: ",")
    }

    /// Timestamp inputs for `rank(...)` covering both regular workers and running subagents.
    static func rankRows(for members: [Member]) -> [(id: String, at: Double)] {
        members.map { m in
            let at = (m.updated ?? 0) > 0 ? (m.updated ?? 0) : (m.since ?? 0)
            return (id: rankKey(m), at: at)
        }
    }

    /// Builds the Overview's `Agents` rows for `focusName` ("coordinator" for the lead or a standalone
    /// chat, otherwise the focused worker's board id):
    /// 1. `parent` (if any)
    /// 2. Pinned live regular workers started directly by `focusName`, in pin order
    /// 3. Remaining live direct workers and direct running subagents of `focusName`, ordered by `rank`
    ///    (newly started members not yet in `rank` float to the top of this group).
    /// Second-level subagents (whose `parent` is a child worker, not `focusName`) are excluded so they
    /// hang only under their own worker row and never appear twice.
    static func overviewList(
        members: [Member],
        focusName: String,
        parent: Member?,
        pinnedIDs: [String],
        rank: [String],
        isStopped: (Member) -> Bool
    ) -> [Member] {
        let started = members.filter {
            !isStopped($0) && $0.name != focusName && ($0.parent ?? "coordinator") == focusName
        }
        var out: [Member] = []
        var seen = Set<String>()

        if let parent, seen.insert(parent.id).inserted {
            out.append(parent)
        }

        for id in pinnedIDs {
            if let m = started.first(where: { !$0.isSubagent && $0.conversation == id }),
               seen.insert(m.id).inserted {
                out.append(m)
            }
        }

        let rankIndex = Dictionary(rank.enumerated().map { ($1, $0) }, uniquingKeysWith: { a, _ in a })
        let rest = started.filter { !seen.contains($0.id) }
            .enumerated()
            .sorted { a, b in
                let (ra, rb) = (rankIndex[rankKey(a.element)] ?? -1, rankIndex[rankKey(b.element)] ?? -1)
                return ra != rb ? ra < rb : a.offset < b.offset
            }
            .map(\.element)
        for m in rest where seen.insert(m.id).inserted {
            out.append(m)
        }
        return out
    }
}
