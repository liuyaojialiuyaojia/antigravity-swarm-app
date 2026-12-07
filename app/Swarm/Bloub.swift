import SwiftUI
/// One bloub, `size` points square. A still one redraws only while it settles; a moving one runs at
/// 15 fps while watching and 24 fps while working/speaking, paused while the scene is inactive.
/// A change of motion eases over from where the head was instead of snapping.
struct BloubMark: View {
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.colorScheme) private var colorScheme
    let shape: String
    let face: String
    let color: Color
    let size: CGFloat
    var motion: Bloub.Motion = .still
    /// Whose mark this is (shape/face/color, as the page keys it): the same agent moves in step
    /// wherever it shows, and different agents don't.
    var key: String? = nil
    var hollow = false
    var tier: Bloub.Tier = .flat

    @State private var from: Bloub.Pose?
    @State private var changedAt: Double = -10
    /// A turn just ended: the happy face for a moment.
    @State private var cheering = false

    private static let settle = 0.45
    private var seed: UInt32 { Bloub.seed(key ?? "\(shape)/\(face)") }

    var body: some View {
        let _ = Perf.count("body.BloubMark")
        Group {
            if !motion.moves {
                if scenePhase != .active {
                    canvas(at: Date.timeIntervalSinceReferenceDate)
                } else {
                    TimelineView(StillSchedule(settling: changedAt...(changedAt + (cheering ? Bloub.cheer + 0.4 : Self.settle)))) { ctx in
                        canvas(at: ctx.date.timeIntervalSinceReferenceDate)
                    }
                }
            } else {
                let interval = motion == .watching ? 1.0 / 15.0 : 1.0 / 24.0
                TimelineView(.animation(minimumInterval: interval, paused: scenePhase != .active)) { ctx in
                    canvas(at: ctx.date.timeIntervalSinceReferenceDate)
                }
            }
        }
        .frame(width: size, height: size)
        .onChange(of: motion) { old, new in
            let now = Date.timeIntervalSinceReferenceDate
            from = old == .speaking ? Bloub.Pose() : displayedPose(for: old, at: now)
            changedAt = now
            cheering = (old == .working || old == .speaking) && (new == .still || new == .asking)
        }
    }

    private func displayedPose(for m: Bloub.Motion, at t: Double) -> Bloub.Pose {
        var p = Bloub.pose(m, seed: seed, at: t) { SafeGazes.look(shape: shape, face: face, size: size, $0) }
        if cheering {
            let c = t - changedAt
            p.face = Bloub.cheerFace(after: c, then: p.face)
            Bloub.applyCheerBody(after: c, to: &p)
        }
        let q = (t - changedAt) / Self.settle
        if let from, q < 1 { p = from.mixed(to: p, CGFloat(1 - pow(1 - max(0, q), 3))) }
        return p
    }

    private func canvas(at t: Double) -> some View {
        Canvas { g, box in
            let started = Perf.on ? ProcessInfo.processInfo.systemUptime : 0
            defer { if Perf.on { Perf.add("Bloub.draw", (ProcessInfo.processInfo.systemUptime - started) * 1000) } }
            let s = box.width / (Bloub.half * 2)
            g.translateBy(x: box.width / 2, y: box.height / 2)
            g.scaleBy(x: s, y: s)
            let isDark = colorScheme == .dark
            if motion == .speaking {
                Bloub.drawSpeaking(&g, color: color, at: t, tier: tier, dark: isDark)
                return
            }
            let p = displayedPose(for: motion, at: t)
            Bloub.draw(&g, shape: shape, face: face, color: color, eyeScale: Bloub.eyeScale(size), pose: p,
                       hollow: hollow, stroke: 1.5 / s, tier: tier, dark: isDark)
        }
    }
}

/// An agent's mark at rest as an image, for a mark inside a line of native `Text` (an @id in a
/// preview or a tool row, `AppModel.agentText`). Cached per look, size and screen scale.
@MainActor
enum AgentMarkImage {
    private static var cache: [String: UIImage] = [:]

    static func image(_ look: Look, size: CGFloat, dark: Bool? = nil, tier: Bloub.Tier = .flat) -> UIImage {
        let scale = UITraitCollection.current.displayScale > 0 ? UITraitCollection.current.displayScale : 2
        let isDark = dark ?? (UITraitCollection.current.userInterfaceStyle == .dark)
        let key = "\(look.shape)/\(look.face)/\(look.hex)/\(look.hollow)/\(size)/\(scale)/\(tier.rawValue)/\(isDark ? 1 : 0)"
        if let hit = cache[key] { return hit }
        let image = look.image(size: size, scale: scale, dark: isDark, tier: tier) ?? UIImage()
        cache[key] = image
        return image
    }
}

/// `Bloub.safeGaze` remembered. A mark asks for the same two gazes on every frame until its next
/// glance, and each answer is a search of up to eleven fits against the outline: worked out per frame
/// that was nearly all the time a moving mark took on the main thread.
@MainActor
private enum SafeGazes {
    private struct Key: Hashable {
        let shape: String, face: String
        let size: CGFloat, x: CGFloat, y: CGFloat
    }
    private static var known: [Key: CGPoint] = [:]

    static func look(shape: String, face: String, size: CGFloat, _ gaze: CGPoint) -> CGPoint {
        let key = Key(shape: shape, face: face, size: size, x: gaze.x, y: gaze.y)
        if let safe = known[key] { return safe }
        if known.count > 2000 { known.removeAll(keepingCapacity: true) }
        let safe = Bloub.safeGaze(shape: shape, face: face, size: size, gaze)
        known[key] = safe
        return safe
    }
}

/// Frames for a still mark: 30 fps while it settles after a change, else none.
private struct StillSchedule: TimelineSchedule {
    let settling: ClosedRange<Double>

    func entries(from start: Date, mode: TimelineScheduleMode) -> AnyIterator<Date> {
        var t = start.timeIntervalSinceReferenceDate
        var queue: [Double] = [t]
        return AnyIterator {
            if queue.isEmpty {
                if settling.contains(t) || t < settling.lowerBound {
                    let from = max(t, settling.lowerBound)
                    queue = stride(from: from, through: settling.upperBound + 1.0 / 30, by: 1.0 / 30).map { $0 }
                } else {
                    return nil
                }
            }
            let d = queue.removeFirst()
            t = d + 0.0001
            return Date(timeIntervalSinceReferenceDate: d)
        }
    }
}
