import os
import SwiftUI
import UIKit

// Self-contained mark renderer so it can be shared without reaching app-only types.

/// The marks of agents and conversations: bloubs (github.com/jeremy-prt/bloub, MIT), a filled shape
/// with two solid white eyes on it. `Web/bloub-data.js` holds one resting frame of bloub's engine per shape
/// and face, built by `scripts/bloub_tables.ts` (a `window.BLOUB_DATA = {...};` line, read here as JSON);
/// `Web/bloub.js` draws the same tables in the page.
enum Bloub {
    static let round = "cercle"
    /// Workers' shapes, in the order a name's hash walks them: pebble, squircle, capsule, hexagon,
    /// drop, cloud, triangle.
    static let workerShapes = ["galet", "squircle", "capsule", "hexagone", "goutte", "nuage", "triangle"]
    static let shapes = [round] + workerShapes
    /// Faces an agent can wear; friendly ones only.
    static let faces = ["neutre", "attentif", "heureux", "curieux", "fier", "timide", "excite", "surpris", "blase"]
    /// Everyone wears the plain upright capsules by default (the user, after Grok Bot); the eyes change
    /// shape with what the agent does (`Eye`). Other faces can still be picked by hand.
    static let autoFaces = ["attentif"]

    static func valid(shape: String?) -> String? { shape.flatMap { shapes.contains($0) ? $0 : nil } }
    static func valid(face: String?) -> String? { face.flatMap { faces.contains($0) ? $0 : nil } }

    struct Frame {
        let outline: Path
        /// Bounding box of `outline` in ball units, matching SVG `objectBoundingBox` for gradients.
        let bounds: CGRect
        /// The outline's points, x and y in turn, for keeping the eyes inside.
        let points: [Double]
        /// Each eye: its capsule's size and where it sits, looking where bloub rests its gaze.
        let eyes: [(size: CGSize, transform: CGAffineTransform)]
        /// The two eyes at each point of the gaze grid, 16 numbers a point (`Grid`).
        let turned: [Double]
        /// How far the face is pulled in at each eye scale (`shift`).
        var shifts: [CGFloat: CGPoint] = [:]
    }

    /// bloub keeps the eyes on a sphere, so a turned head moves, narrows and tilts them. The tables
    /// hold the eyes at every point of this grid (degrees, yaw outer); in between, interpolate.
    private struct Grid { var yaw: [Double] = [], pitch: [Double] = [] }
    private static var grid: Grid { tables.grid }
    /// Where bloub's eyes rest: up and to the right (yaw right, pitch up, degrees).
    static let rest = CGPoint(x: 28.49, y: 28.62)

    /// Half the drawn box in bloub's units (ball radius 100): room for the triangle's tip.
    static let half: CGFloat = 112

    /// Loaded on first use; the file is about 280 KB.
    private static var frames: [String: Frame] { tables.frames }
    private static let tables: (frames: [String: Frame], grid: Grid) = {
        var grid = Grid()
        // The app keeps the file in Web/; the notification extension carries it at its bundle's top.
        guard let url = Bundle.main.url(forResource: "bloub-data", withExtension: "js", subdirectory: "Web")
                ?? Bundle.main.url(forResource: "bloub-data", withExtension: "js"),
              let text = try? String(contentsOf: url, encoding: .utf8),
              let open = text.firstIndex(of: "{"), let close = text.lastIndex(of: "}"),
              let doc = try? JSONSerialization.jsonObject(with: Data(text[open...close].utf8)) as? [String: Any],
              let rest = doc["rest"] as? [String: [String: Any]] else { return ([:], grid) }
        if let g = doc["gaze"] as? [String: [Double]], let y = g["yaw"], let p = g["pitch"], y.count > 1, p.count > 1 {
            grid = Grid(yaw: y, pitch: p)
        }
        var out: [String: Frame] = [:]
        for (key, entry) in rest {
            guard let b = entry["b"] as? [Double], let e = entry["e"] as? [[Double]] else { continue }
            let eyes = e.filter { $0.count == 8 }.map { v in
                (CGSize(width: v[0], height: v[1]),
                 CGAffineTransform(a: v[2], b: v[3], c: v[4], d: v[5], tx: v[6], ty: v[7]))
            }
            let path = outline(b)
            var f = Frame(outline: path, bounds: path.boundingRect, points: b, eyes: eyes, turned: entry["g"] as? [Double] ?? [])
            for k: CGFloat in [1, 1.2, 1.35] { f.shifts[k] = shift(f, k: k) }
            out[key] = f
        }
        return (out, grid)
    }()

    static func frame(shape: String, face: String) -> Frame? {
        frames["\(shape)/\(face)"] ?? frames["\(round)/\(faces[0])"]
    }

    /// Closed Catmull-Rom through the outline points, tension 1/6 (bloub's `closedPath`).
    private static func outline(_ b: [Double]) -> Path {
        let n = b.count / 2
        guard n >= 3 else { return Path() }
        let p = { (i: Int) -> CGPoint in let j = ((i % n) + n) % n; return CGPoint(x: b[j * 2], y: b[j * 2 + 1]) }
        var path = Path()
        path.move(to: p(0))
        for i in 0..<n {
            let p0 = p(i - 1), p1 = p(i), p2 = p(i + 1), p3 = p(i + 2)
            path.addCurve(to: p2,
                          control1: CGPoint(x: p1.x + (p2.x - p0.x) / 6, y: p1.y + (p2.y - p0.y) / 6),
                          control2: CGPoint(x: p2.x - (p3.x - p1.x) / 6, y: p2.y - (p3.y - p1.y) / 6))
        }
        path.closeSubpath()
        return path
    }

    /// Small marks get a bigger face: at 12 to 24 points bloub's own eyes would be two specks.
    static func eyeScale(_ size: CGFloat) -> CGFloat { size <= 24 ? 1.35 : size <= 40 ? 1.2 : 1 }

    // Motion (the user, 2026-11-28, after Grok Bot's own design): at rest the eyes look up and to the
    // right and stay still, without blinking. Working, the head turns unhurriedly to look about,
    // overshoots a touch and settles, keeps drifting while it holds, leans the body toward where it looks and gives
    // a small bob, often blinking as it turns. Watching a background task, it looks down at it and
    // follows it slowly. Speaking, the bloub becomes three dots that hop like a typing indicator.
    // The eyes never stay closed; their shapes change with what the agent does (`Eye`).
    /// `asking` holds still with its wide face; `stopped` (archived) rests like `still` with a green check badge.
    enum Motion { case still, asking, stopped, speaking, working, watching
        var moves: Bool { self == .speaking || self == .working || self == .watching }
    }

    // Eye shapes (the user, after Grok Bot: plain capsule eyes that keep changing shape, like the lenses
    // of a Spider-Man or Deadpool mask). Each eye is its capsule with two lids cut into it: `top` and
    // `bot` lower the top lid and raise the bottom one (fractions of its height), `tilt` slants the top
    // lid down toward the nose (focused) or away from it (pleading), `arc` bows the bottom lid up into
    // a happy arch, and `wx`, `hy` stretch the capsule. `Web/bloub.js` has the same table.
    struct Eye {
        var top: CGFloat = 0, tilt: CGFloat = 0, bot: CGFloat = 0, arc: CGFloat = 0, wx: CGFloat = 1, hy: CGFloat = 1
        func mixed(to b: Eye, _ q: CGFloat) -> Eye {
            let m = { (x: CGFloat, y: CGFloat) in x + (y - x) * q }
            return Eye(top: m(top, b.top), tilt: m(tilt, b.tilt), bot: m(bot, b.bot), arc: m(arc, b.arc), wx: m(wx, b.wx), hy: m(hy, b.hy))
        }
    }
    /// Both eyes' shapes: left eye, right eye.
    typealias Face = [Eye]
    private static func both(_ e: Eye) -> Face { [e, e] }
    static let plainFace = both(Eye())
    private static let focusFace = both(Eye(top: 0.28, tilt: 0.34, wx: 1.3))       // brows down at the nose
    private static let thinkFace = both(Eye(wx: 1.35, hy: 0.42))                  // a squint
    private static let curiousFace = [Eye(wx: 1.15, hy: 1.12), Eye(top: 0.4, tilt: -0.22, wx: 1.3)]
    private static let peerFace = both(Eye(bot: 0.34, wx: 1.35, hy: 0.8))          // watching: lower lids up
    private static let happyFace = both(Eye(arc: 0.55, wx: 1.6, hy: 0.7))          // just finished
    private static let askFace = both(Eye(top: 0.04, tilt: -0.24, wx: 1.2, hy: 1.12)) // waiting on you
    private static func mixed(_ a: Face, _ b: Face, _ q: CGFloat) -> Face { zip(a, b).map { $0.mixed(to: $1, q) } }
    /// Working changes face at most turns.
    private static func workingFace(_ seed: UInt32, _ i: Int) -> Face {
        let r = rnd(seed, i, 20)
        if r < 0.75 { return plainFace }
        if r < 0.79 { return focusFace }
        if r < 0.915 { return thinkFace }
        return rnd(seed, i, 21) < 0.5 ? curiousFace : curiousFace.reversed()
    }
    /// Watching (eyes down on a background task) mostly keeps plain eyes, now and then another face.
    private static func watchingFace(_ seed: UInt32, _ i: Int) -> Face {
        let r = rnd(seed, i, 22)
        if r < 0.8 { return plainFace }
        if r < 0.875 { return peerFace }
        if r < 0.935 { return thinkFace }
        if r < 0.99 { return rnd(seed, i, 21) < 0.5 ? curiousFace : curiousFace.reversed() }
        return focusFace
    }
    /// Seconds of the happy face after a turn ends, before it eases back to plain over 0.4 s.
    static let cheer = 1.6
    static func cheerFace(after c: Double, then face: Face) -> Face {
        c < cheer + 0.4 ? mixed(happyFace, face, CGFloat(max(0, (c - cheer) / 0.4))) : face
    }

    /// Soft double plush nod during the `^ ^` cheer after a turn ends (0.75 soft-breathing scale).
    static func applyCheerBody(after c: Double, to pose: inout Pose) {
        guard c >= 0, c < cheer else { return }
        let nod1 = plushPress(c, 0.62)
        let nod2 = plushPress(c - 0.52, 0.68)
        pose.bob += CGFloat(nod1 * 0.0825 + nod2 * 0.06375)
        pose.lean.y -= CGFloat(nod1 * 3.75 + nod2 * 2.625)
        let rot = sin(c * 4.6) * exp(-c * 1.4) * 4.875
        pose.rot += CGFloat(rot)
        pose.shear += CGFloat(rot * 0.4)
    }

    private static func smoothstep(_ u: Double) -> Double {
        let c = max(0, min(1, u))
        return c * c * (3 - 2 * c)
    }

    /// Single plush pillowy press: yields smoothly and recovers cleanly with zero rubbery ringing.
    private static func plushPress(_ dt: Double, _ dur: Double) -> Double {
        guard dt > 0, dt < dur else { return 0 }
        let u = dt / dur
        return sin(.pi * pow(u, 0.68)) * pow(1 - u, 0.35)
    }

    /// What a mark shows at one moment: the head's turn, how open the eyes are, the body's soft
    /// lean, squish (`bob`), tilt (`rot`), shear (`shear`), and the eyes' shapes.
    struct Pose {
        /// Yaw (right) and pitch (up) in degrees.
        var gaze = Bloub.rest
        var lid: CGFloat = 1
        var lean = CGPoint.zero
        var bob: CGFloat = 0
        var rot: CGFloat = 0
        var shear: CGFloat = 0
        var face = Bloub.plainFace

        func mixed(to b: Pose, _ q: CGFloat) -> Pose {
            let m = { (x: CGFloat, y: CGFloat) in x + (y - x) * q }
            return Pose(gaze: CGPoint(x: m(gaze.x, b.gaze.x), y: m(gaze.y, b.gaze.y)), lid: m(lid, b.lid),
                        lean: CGPoint(x: m(lean.x, b.lean.x), y: m(lean.y, b.lean.y)), bob: m(bob, b.bob),
                        rot: m(rot, b.rot), shear: m(shear, b.shear),
                        face: Bloub.mixed(face, b.face, q))
        }
    }

    /// One kind of looking about: holds of `hold + spread * random` seconds, turns of `turn` seconds
    /// that overshoot by `back` (0: none), and a drift of `drift` while holding.
    private struct Saccades { let hold: Double, spread: Double, turn: Double, back: Double, drift: Double }
    private static let working = Saccades(hold: 0.9, spread: 1.4, turn: 0.65, back: 0.6, drift: 1)
    private static let watching = Saccades(hold: 2.2, spread: 1.4, turn: 0.8, back: 0, drift: 0.5)

    /// A stable small seed for a mark, so marks side by side don't move in step.
    static func seed(_ key: String) -> UInt32 {
        key.unicodeScalars.reduce(UInt32(2166136261)) { ($0 ^ $1.value) &* 16777619 }
    }

    private static func rnd(_ seed: UInt32, _ i: Int, _ j: Int) -> Double {
        var x = seed ^ (UInt32(truncatingIfNeeded: i + 1013) &* 0x9e3779b1) ^ (UInt32(truncatingIfNeeded: j + 7) &* 0x85ebca77)
        x ^= x >> 16; x = x &* 0x7feb352d; x ^= x >> 15; x = x &* 0x846ca68b; x ^= x >> 16
        return Double(x) / 4294967296
    }

    /// Fixed-length slots, each starting a little late at random: any time maps to its slot directly.
    private static func slot(_ s: Saccades, seed: UInt32, at t: Double) -> (i: Int, f: Double, start: Double) {
        let mean = s.hold + s.spread / 2
        let start = { (j: Int) -> Double in Double(j) * mean + rnd(seed, j, 2) * (mean - s.turn) * 0.8 }
        var i = Int(floor(t / mean))
        if t < start(i) { i -= 1 }
        return (i, t - start(i), start(i))
    }

    // Blinks: 0.17 s, closing faster than opening. Each agent blinks only in its own lane of a 3 s
    // cycle (12 lanes of 0.25 s), so two agents never blink together unless they share a lane.
    private static let blinkTime = 0.17, laneTime = 0.25, lanes: UInt32 = 12
    /// The start of this mark's first lane at or after `t`.
    private static func inLane(_ seed: UInt32, _ t: Double) -> Double {
        let lane = Double(seed % lanes) * laneTime, cycle = laneTime * Double(lanes)
        return ceil((t - lane) / cycle) * cycle + lane
    }
    private static func lid(_ q: Double) -> CGFloat {
        q < 0 || q > 1 ? 1 : CGFloat(q < 0.45 ? 1 - q / 0.45 : (q - 0.45) / 0.55)
    }
    private static let watchingBlinkSlot = 4.6

    private static func blink(_ motion: Motion, seed: UInt32, at t: Double) -> CGFloat {
        if motion == .working {
            // most turns blink, in the first lane after the turn starts (which can fall in the next hold)
            let (i, _, s0) = slot(working, seed: seed, at: t)
            var out: CGFloat = rnd(seed, i, 11) < 0.6 ? lid((t - inLane(seed, s0)) / blinkTime) : 1
            let p0 = slot(working, seed: seed, at: s0 - 0.01).start
            if rnd(seed, i - 1, 11) < 0.6 { out = min(out, lid((t - inLane(seed, p0)) / blinkTime)) }
            return out
        }
        // watching: one blink in most slots
        let len = watchingBlinkSlot
        let i = Int(floor(t / len))
        guard rnd(seed, i, 12) <= 0.85 else { return 1 }
        return lid((t - inLane(seed, Double(i) * len + 0.2 + rnd(seed, i, 13) * (len - 3.8))) / blinkTime)
    }

    /// The mark at time `t`. `safe` pulls a gaze back until the eyes fit inside the face.
    static func pose(_ motion: Motion, seed: UInt32, at t: Double, safe: (CGPoint) -> CGPoint) -> Pose {
        let s: Saccades
        switch motion {
        case .working: s = working
        case .watching: s = watching
        case .asking: return Pose(face: askFace)
        case .stopped: return Pose()
        default: return Pose()
        }
        let target = { (i: Int) -> CGPoint in
            if motion == .watching { return i % 2 != 0 ? CGPoint(x: -14, y: -28) : CGPoint(x: 14, y: -26) }
            // anywhere on the face, but no further from straight ahead than the resting look (40 degrees)
            var p = CGPoint(x: -38 + rnd(seed, i, 6) * 76, y: -30 + rnd(seed, i, 7) * 68)
            let r = hypot(p.x, p.y)
            if r > 40 { p.x *= 40 / r; p.y *= 40 / r }
            return p
        }
        let (i, f, _) = slot(s, seed: seed, at: t)
        let a = safe(target(i - 1)), b = safe(target(i))
        let p = min(1, max(0, f / s.turn)) - 1
        let k = CGFloat(1 + p * p * ((s.back + 1) * p + s.back))  // ease out, overshooting by `back`
        let ph = rnd(seed, 0, 9) * 6.28
        let dYaw = CGFloat((3.5 * sin(t * 1.64 + ph) + 1.5 * sin(t * 3.9 + ph * 2)) * s.drift)
        let dPitch = CGFloat((2.5 * sin(t * 1.3 + ph * 3) + 1.2 * sin(t * 3.2 + ph)) * s.drift)
        let gaze = CGPoint(x: a.x + (b.x - a.x) * k + dYaw, y: a.y + (b.y - a.y) * k + dPitch)
        let pick = motion == .watching ? watchingFace : workingFace
        let face = mixed(pick(seed, i - 1), pick(seed, i), CGFloat(1 - pow(1 - min(1, f / (motion == .watching ? 0.5 : 0.3)), 3)))
        let open = blink(motion, seed: seed, at: t)

        // Soft Breathing motion (the user picked S1 original speed × 0.75 softness, 2026-12-06):
        // Keeps the original responsive eye cadence while adding calm 2.0 s area-preserving
        // breathing, single-pass plush turn squish (zero rubbery ringing), subtle soft follow-through
        // tilt/shear, and blink-coupled micro-squish. Identical math to `Web/bloub.js`.
        let isWatch = motion == .watching
        let watchScale = isWatch ? 0.55 : 1.0
        let qBody = CGFloat(smoothstep((f - 0.06) / 0.72))
        let bodyYaw = a.x + (b.x - a.x) * qBody
        let bodyPitch = a.y + (b.y - a.y) * qBody
        let turnDir = max(-1.0, min(1.0, Double(b.x - a.x) / 36.0))
        let turnMag = min(1.0, hypot(Double(b.x - a.x), Double(b.y - a.y)) / 34.0)

        let breath = 0.036 * (isWatch ? 0.7 : 1.0) * sin(t * .pi + ph)
        let tSquish = 0.0525 * (0.5 + 0.5 * turnMag) * watchScale * plushPress(f - 0.024, 0.72)
        let bSquish = Double(1 - open) * 0.027
        let sq = breath + tSquish + bSquish

        let fluidSway = 0.675 * (isWatch ? 0.55 : 1.0) * cos(t * .pi + ph)
        let dyaw = Double(bodyYaw - rest.x)
        let dpitch = Double(bodyPitch - rest.y)
        let shear = dyaw * 0.04875 * watchScale
            + turnDir * 1.5 * watchScale * plushPress(f - 0.015, 0.72)
            + fluidSway
        let rot = max(-3.75, min(3.75, dyaw * 0.0825 * watchScale)) + fluidSway * 0.3

        return Pose(gaze: gaze, lid: open,
                    lean: CGPoint(x: CGFloat(dyaw * 0.146), y: CGFloat(-dpitch * 0.100375)),
                    bob: CGFloat(sq), rot: CGFloat(rot), shear: CGFloat(shear), face: face)
    }

    // The three dots of bloub's `thinking` state: a smooth fluid droplet wave (0.88 s period).
    private static let dotX: [CGFloat] = [-55.7, -1.3, 53.2]
    private static let dotR: CGFloat = 16.5
    /// The dots span about two thirds of the ball; drawn larger so a small mark stays readable.
    private static let dotZoom: CGFloat = 1.35

    /// Material intensity tier by context (the user, 2026-12-06):
    /// - `.flat`: inline `@id` mentions, compact 18pt rows — 0% pure flat for crisp text legibility.
    /// - `.sidebar`: chat list rows — 65% translucent gummy with single dew highlight.
    /// - `.page`: chat live avatar, Overview 28pt, IconPicker, graphs, iOS notifications — 100% Double Dew gummy.
    enum Tier: UInt64, Sendable {
        case flat = 0
        case sidebar = 1
        case page = 2
    }

    // Double Dew Translucent Gummy (the user picked 20% crispness Double Dew, 2026-12-06):
    // Zero border cushion ring, zero drop shadow. Juicy OKLCH subsurface-scattering radial volume
    // + warm lower translucent glow + soft-crisp (20%) upper-left gummy highlight (plus a tiny
    // companion dewdot on `.page`). `Web/bloub.js` implements the exact same math.
    enum Material {
        struct Shade: Sendable {
            let crown: (Double, Double, Double)
            let mid: (Double, Double, Double)
            let juicy: (Double, Double, Double)
            let glowOut: (Double, Double, Double)
            let sssCore: (Double, Double, Double)
            let lightness: Double

            var bodyGradient: Gradient {
                Gradient(stops: [
                    .init(color: Color(red: crown.0, green: crown.1, blue: crown.2), location: 0),
                    .init(color: Color(red: mid.0, green: mid.1, blue: mid.2), location: 0.40),
                    .init(color: Color(red: juicy.0, green: juicy.1, blue: juicy.2), location: 0.80),
                    .init(color: Color(red: glowOut.0, green: glowOut.1, blue: glowOut.2), location: 1),
                ])
            }

            func sssGradient(alpha: Double) -> Gradient {
                Gradient(stops: [
                    .init(color: Color(red: sssCore.0, green: sssCore.1, blue: sssCore.2).opacity(alpha), location: 0),
                    .init(color: Color(red: glowOut.0, green: glowOut.1, blue: glowOut.2).opacity(alpha * 0.34), location: 0.56),
                    .init(color: Color(red: mid.0, green: mid.1, blue: mid.2).opacity(0), location: 1),
                ])
            }
        }

        struct Anchor: Sendable {
            let x: CGFloat, y: CGFloat, rot: CGFloat, sx: CGFloat, sy: CGFloat
        }

        private static let anchors: [String: Anchor] = [
            "cercle":   Anchor(x: -42, y: -48, rot: -34, sx: 1.00, sy: 1.00),
            "galet":    Anchor(x: -44, y: -40, rot: -26, sx: 0.96, sy: 0.94),
            "squircle": Anchor(x: -46, y: -50, rot: -34, sx: 0.94, sy: 0.94),
            "capsule":  Anchor(x: -50, y: -32, rot: -20, sx: 0.92, sy: 0.84),
            "hexagone": Anchor(x: -40, y: -46, rot: -34, sx: 0.92, sy: 0.92),
            "goutte":   Anchor(x: -24, y: -22, rot: -42, sx: 0.80, sy: 0.82),
            "nuage":    Anchor(x: -40, y: -38, rot: -28, sx: 0.90, sy: 0.88),
            "triangle": Anchor(x: -24, y: -12, rot: -52, sx: 0.84, sy: 0.80),
        ]

        static func anchor(for shape: String) -> Anchor {
            anchors[shape] ?? anchors["cercle"]!
        }

        /// Crispness 20% (`0.20`), sidebar strength 65% (`0.65`), page/notification 100% (`1.0`).
        static let crispness = 0.20
        static let sidebarPower = 0.65
        static let pagePower = 1.00

        private static let cache = OSAllocatedUnfairLock<[UInt64: Shade]>(initialState: [:])
        private static let srgbSpace = CGColorSpace(name: CGColorSpace.sRGB)!

        private static func s2l(_ c: Double) -> Double {
            c <= 0.04045 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
        }
        private static func l2s(_ c: Double) -> Double {
            let v = max(0, c)
            return v <= 0.0031308 ? 12.92 * v : 1.055 * pow(v, 1 / 2.4) - 0.055
        }

        private static func rgbToOklch(_ r: Double, _ g: Double, _ b: Double) -> (Double, Double, Double) {
            let lr = s2l(r), lg = s2l(g), lb = s2l(b)
            let l = cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb)
            let m = cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb)
            let s = cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb)
            let L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
            let A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
            let B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
            let H = (atan2(B, A) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360)
            return (L, hypot(A, B), H)
        }

        private static func oklchToLinear(_ L: Double, _ C: Double, _ H: Double) -> (Double, Double, Double) {
            let hr = H * .pi / 180
            let A = C * cos(hr), B = C * sin(hr)
            let l_ = L + 0.3963377774 * A + 0.2158037573 * B
            let m_ = L - 0.1055613458 * A - 0.0638541728 * B
            let s_ = L - 0.0894841775 * A - 1.2914855480 * B
            let l = l_ * l_ * l_, m = m_ * m_ * m_, s = s_ * s_ * s_
            return (
                4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
                -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
                -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
            )
        }

        private static func oklchToRgbSafe(_ L: Double, _ C: Double, _ H: Double) -> (Double, Double, Double) {
            func inGamut(_ c: (Double, Double, Double)) -> Bool {
                c.0 >= 0 && c.0 <= 1 && c.1 >= 0 && c.1 <= 1 && c.2 >= 0 && c.2 <= 1
            }
            let first = oklchToLinear(L, C, H)
            if inGamut(first) { return (l2s(first.0), l2s(first.1), l2s(first.2)) }
            var lo = 0.0, hi = C
            for _ in 0..<10 {
                let mid = (lo + hi) / 2
                if inGamut(oklchToLinear(L, mid, H)) { lo = mid } else { hi = mid }
            }
            let fit = oklchToLinear(L, lo, H)
            return (l2s(fit.0), l2s(fit.1), l2s(fit.2))
        }

        private static func shift(_ L: Double, _ C: Double, _ H: Double, _ dL: Double, _ cMul: Double, _ dH: Double,
                                  _ minL: Double, _ maxL: Double) -> (Double, Double, Double) {
            let cm = min(1, max(0, (C - 0.015) / 0.04))
            let nL = max(minL, min(maxL, L + dL))
            let nC = max(0, C * (1 + (cMul - 1) * cm))
            let nH = (H + dH * cm + 360).truncatingRemainder(dividingBy: 360)
            return oklchToRgbSafe(nL, nC, nH)
        }

        private static func srgbComponents(_ color: Color) -> (Double, Double, Double) {
            let ui = UIColor(color)
            if let cg = ui.cgColor.converted(to: srgbSpace, intent: .defaultIntent, options: nil),
               let comps = cg.components, comps.count >= 3 {
                return (max(0, min(1, Double(comps[0]))), max(0, min(1, Double(comps[1]))), max(0, min(1, Double(comps[2]))))
            }
            var r: CGFloat = 0.557, g: CGFloat = 0.557, b: CGFloat = 0.576, a: CGFloat = 1
            ui.getRed(&r, green: &g, blue: &b, alpha: &a)
            return (max(0, min(1, Double(r))), max(0, min(1, Double(g))), max(0, min(1, Double(b))))
        }

        static func shade(for color: Color, tier: Tier, dark: Bool) -> Shade {
            let (r, g, b) = srgbComponents(color)
            let r8 = UInt64((r * 255).rounded())
            let g8 = UInt64((g * 255).rounded())
            let b8 = UInt64((b * 255).rounded())
            let key = (r8 << 19) | (g8 << 11) | (b8 << 3) | (tier.rawValue << 1) | (dark ? 1 : 0)
            if let hit = cache.withLock({ $0[key] }) { return hit }

            let p = tier == .page ? pagePower : sidebarPower
            let nr = Double(r8) / 255, ng = Double(g8) / 255, nb = Double(b8) / 255
            let (L, C, H) = rgbToOklch(nr, ng, nb)
            let hiScale = pow(max(0.18, 1 - L), 0.66) * 1.56
            let loScale = pow(max(0.30, L), 0.84) * (dark ? 0.84 : 1.02)
            let hHi: Double, hLo: Double
            if H >= 38 && H <= 108 { hHi = 3; hLo = -11 }
            else if H > 108 && H <= 255 { hHi = -5; hLo = 7 }
            else { hHi = 3; hLo = -5 }

            let crown = shift(L, C, H, 0.145 * p * hiScale, 0.95, hHi, 0.30, 0.97)
            let juicy = shift(L, C, H, -0.105 * p * loScale, 1.18, hLo, dark ? 0.28 : 0.25, 0.93)
            let glowOut = shift(L, C, H, 0.105 * p * hiScale, 1.22, hHi * 0.7, 0.34, 0.96)
            let sssCore = shift(L, C, H, 0.165 * p * hiScale, 1.16, hHi * 0.9, 0.36, 0.97)
            let out = Shade(crown: crown, mid: (nr, ng, nb), juicy: juicy, glowOut: glowOut, sssCore: sssCore, lightness: L)
            cache.withLock { dict in
                if dict.count > 256 { dict.removeAll(keepingCapacity: true) }
                dict[key] = out
            }
            return out
        }

        static func highlightGradient(lightness: Double, tier: Tier, alphaScale: Double = 1) -> Gradient {
            let p = tier == .page ? pagePower : sidebarPower
            let yDamp: Double = lightness > 0.74 ? 0.78 : 1.0
            let cr = crispness
            let peakA = min(0.78, (tier == .page ? (0.48 + cr * 0.22) : (0.36 + cr * 0.16)) * p * yDamp) * alphaScale
            let coreStop = (12 + cr * 72).rounded() / 100
            let midStop = (coreStop * 100 + (96 - coreStop * 100) * 0.55).rounded() / 100
            let edgeStop = (98 - (1 - cr) * 2).rounded() / 100
            let coreA = peakA * (0.68 + cr * 0.24)
            let midA = peakA * (0.28 + cr * 0.50)
            return Gradient(stops: [
                .init(color: Color.white.opacity(peakA), location: 0),
                .init(color: Color.white.opacity(coreA), location: coreStop),
                .init(color: Color.white.opacity(midA), location: midStop),
                .init(color: Color.white.opacity(0), location: edgeStop),
            ])
        }
    }

    static func drawSpeaking(_ g: inout GraphicsContext, color: Color, at t: Double,
                             tier: Tier = .flat, dark: Bool = false) {
        let shade = tier == .flat ? nil : Material.shade(for: color, tier: tier, dark: dark)
        for i in 0..<3 {
            let phase = (t / 0.88) * 2 * .pi - Double(i) * 1.05
            let wave = 0.5 + 0.5 * sin(phase)
            let smoothW = wave * wave * (3 - 2 * wave)
            let cy = CGFloat(12 - 25.9 * smoothW)
            let sy = 1 + 0.105 * 0.72 * cos(phase)
            let sx = pow(1 / sy, 0.85)
            let baseR = Double(dotR * dotZoom) * (1 + 0.07 * smoothW)
            let rx = CGFloat(baseR * sx), ry = CGFloat(baseR * sy)
            let cx = dotX[i] * dotZoom
            let rect = CGRect(x: cx - rx, y: cy - ry, width: rx * 2, height: ry * 2)
            if let shade {
                let center = CGPoint(x: rect.minX + rect.width * 0.34, y: rect.minY + rect.height * 0.28)
                g.fill(Path(ellipseIn: rect), with: .radialGradient(shade.bodyGradient, center: center, startRadius: 0, endRadius: max(rx, ry) * 1.48))
            } else {
                g.fill(Path(ellipseIn: rect), with: .color(color))
            }
        }
    }

    private static func inside(_ b: [Double], _ x: CGFloat, _ y: CGFloat) -> Bool {
        let n = b.count / 2
        var c = false
        var j = n - 1
        for i in 0..<n {
            let xi = b[i * 2], yi = b[i * 2 + 1], xj = b[j * 2], yj = b[j * 2 + 1]
            if (yi > Double(y)) != (yj > Double(y)) && Double(x) < (xj - xi) * (Double(y) - yi) / (yj - yi) + xi { c.toggle() }
            j = i
        }
        return c
    }

    private static func cell(_ axis: [Double], _ v: Double) -> (Int, Double) {
        let v = min(axis[axis.count - 1], max(axis[0], v))
        let i = min(axis.count - 2, Int(floor((v - axis[0]) / (axis[1] - axis[0]))))
        return (i, (v - axis[i]) / (axis[i + 1] - axis[i]))
    }

    /// The two eyes with the head turned to `gaze`, from the four grid points around it.
    private static func eyes(_ f: Frame, looking gaze: CGPoint) -> [(size: CGSize, transform: CGAffineTransform)] {
        let np = grid.pitch.count
        guard f.eyes.count == 2, np > 1, f.turned.count == grid.yaw.count * np * 16 else { return f.eyes }
        let (yi, yt) = cell(grid.yaw, Double(gaze.x)), (pi, pt) = cell(grid.pitch, Double(gaze.y))
        let node = { (a: Int, b: Int) in (a * np + b) * 16 }
        let n00 = node(yi, pi), n01 = node(yi, pi + 1), n10 = node(yi + 1, pi), n11 = node(yi + 1, pi + 1)
        let g = f.turned
        let v = { (o: Int) -> CGFloat in
            CGFloat((g[n00 + o] * (1 - pt) + g[n01 + o] * pt) * (1 - yt) + (g[n10 + o] * (1 - pt) + g[n11 + o] * pt) * yt)
        }
        return (0..<2).map { e in
            let o = e * 8
            return (CGSize(width: v(o), height: v(o + 1)),
                    CGAffineTransform(a: v(o + 2), b: v(o + 3), c: v(o + 4), d: v(o + 5), tx: v(o + 6), ty: v(o + 7)))
        }
    }

    /// Where each eye goes: `rawEyes`, with the face pulled in by `shift`.
    private static func placeEyes(_ f: Frame, k: CGFloat, gaze: CGPoint, open: CGFloat) -> [(size: CGSize, transform: CGAffineTransform)] {
        let d = f.shifts[k] ?? .zero
        return rawEyes(f, k: k, gaze: gaze, open: open).map { e in
            var t = e.transform
            t.tx += d.x; t.ty += d.y
            return (e.size, t)
        }
    }

    /// Some shapes (the cloud, the drop) can't hold a grown face where it rests: pull the face toward
    /// the body's middle, in tenths, until the resting eyes fit. Worked out once per frame and scale.
    private static func shift(_ f: Frame, k: CGFloat) -> CGPoint {
        let eyes = rawEyes(f, k: k, gaze: rest, open: 1)
        let n = CGFloat(max(1, f.eyes.count)), m = Double(max(1, f.points.count / 2))
        let mid = CGPoint(x: f.eyes.map(\.transform.tx).reduce(0, +) / n / k, y: f.eyes.map(\.transform.ty).reduce(0, +) / n / k)
        let center = CGPoint(x: stride(from: 0, to: f.points.count, by: 2).map { f.points[$0] }.reduce(0, +) / m,
                             y: stride(from: 1, to: f.points.count, by: 2).map { f.points[$0] }.reduce(0, +) / m)
        var d = CGPoint.zero
        for q in 0...10 {
            d = CGPoint(x: (center.x - mid.x) * CGFloat(q) / 10, y: (center.y - mid.y) * CGFloat(q) / 10)
            if fits(f, eyes, shift: d) { break }
        }
        return d
    }

    /// Each eye before the face is pulled in. The whole face grows by `k`, spacing included, around
    /// where the eyes rest, and that spot moves in toward the middle by as much: grown in place the eyes
    /// would run together, grown where they sit they would leave the body. `open` below 1 narrows them.
    private static func rawEyes(_ f: Frame, k: CGFloat, gaze: CGPoint, open: CGFloat) -> [(size: CGSize, transform: CGAffineTransform)] {
        let n = CGFloat(max(1, f.eyes.count))
        let mid = CGPoint(x: f.eyes.map(\.transform.tx).reduce(0, +) / n, y: f.eyes.map(\.transform.ty).reduce(0, +) / n)
        return (gaze == rest ? f.eyes : eyes(f, looking: gaze)).map { eye in
            var t = eye.transform
            t.a *= k; t.b *= k * open; t.c *= k; t.d *= k * open
            t.tx = mid.x / k + (t.tx - mid.x) * k
            t.ty = mid.y / k + (t.ty - mid.y) * k
            return (CGSize(width: eye.size.width * eyeGrowth, height: eye.size.height * eyeGrowth), t)
        }
    }
    /// bloub's capsules, a size up: big enough for the lids' shapes to read in a sidebar row.
    private static let eyeGrowth: CGFloat = 1.1

    /// Both eyes inside the outline with a little body around them.
    private static func fits(_ f: Frame, _ eyes: [(size: CGSize, transform: CGAffineTransform)], shift d: CGPoint = .zero) -> Bool {
        let margin: CGFloat = 7
        return eyes.allSatisfy { e in
            let w = e.size.width / 2 + margin, h = e.size.height / 2 + margin
            return [CGPoint(x: w, y: 0), CGPoint(x: -w, y: 0), CGPoint(x: 0, y: h), CGPoint(x: 0, y: -h)].allSatisfy {
                let p = $0.applying(e.transform)
                return inside(f.points, p.x + d.x, p.y + d.y)
            }
        }
    }

    /// A gaze the eyes can reach without leaving the face: pulled back toward rest as little as needed.
    static func safeGaze(shape: String, face: String, size: CGFloat, _ gaze: CGPoint) -> CGPoint {
        guard let f = frame(shape: shape, face: face) else { return gaze }
        let k = eyeScale(size)
        if fits(f, placeEyes(f, k: k, gaze: gaze, open: 1)) { return gaze }
        let at = { (q: CGFloat) in CGPoint(x: rest.x + q * (gaze.x - rest.x), y: rest.y + q * (gaze.y - rest.y)) }
        var lo: CGFloat = 0, hi: CGFloat = 1
        for _ in 0..<10 {
            let q = (lo + hi) / 2
            if fits(f, placeEyes(f, k: k, gaze: at(q), open: 1)) { lo = q } else { hi = q }
        }
        return at(lo)
    }

    /// Points tracing one eye's capsule outline, stretched by `x.wx` and `x.hy`, with the lids of `x`
    /// cut in (eye-local y runs along its height), then placed by its transform.
    private static func eyePoints(_ e: (size: CGSize, transform: CGAffineTransform),
                                  other: (size: CGSize, transform: CGAffineTransform),
                                  _ x: Eye, steps: Int = 8) -> [CGPoint] {
        let w = e.size.width * x.wx, h = e.size.height * x.hy, r = min(w, h) / 2
        let nose: CGFloat = (e.transform.a < 0 ? -1 : 1) * (other.transform.tx > e.transform.tx ? 1 : -1)
        let corners: [(CGFloat, CGFloat, CGFloat)] = [(w / 2 - r, h / 2 - r, 0), (-(w / 2 - r), h / 2 - r, 90),
                                                      (-(w / 2 - r), -(h / 2 - r), 180), (w / 2 - r, -(h / 2 - r), 270)]
        let minGap = h * 0.07
        var out: [CGPoint] = []
        out.reserveCapacity(4 * (steps + 1))
        for (cx, cy, a0) in corners {
            for j in 0...steps {
                let t = (a0 + CGFloat(j) * 90 / CGFloat(steps)) * .pi / 180
                let px = cx + r * cos(t), py = cy + r * sin(t)
                let u = max(-1, min(1, px / (w / 2)))
                var top = -h / 2 + h * (x.top + x.tilt * nose * u)
                var bot = h / 2 - h * (x.bot + x.arc * (1 - u * u))
                if bot - top < minGap { let m = (top + bot) / 2; top = m - minGap / 2; bot = m + minGap / 2 }
                out.append(CGPoint(x: px, y: max(top, min(bot, py))).applying(e.transform))
            }
        }
        return out
    }

    /// One eye's outline as a closed `Path`.
    private static func eyePath(_ e: (size: CGSize, transform: CGAffineTransform), other: (size: CGSize, transform: CGAffineTransform), _ x: Eye) -> Path {
        var path = Path()
        for p in eyePoints(e, other: other, x) {
            if path.isEmpty { path.move(to: p) } else { path.addLine(to: p) }
        }
        path.closeSubpath()
        return path
    }

    /// 2D polygon vertices (in ball-radius-100 coordinates) of each live animated eye for `pose`,
    /// used by `AgentScanCard` to wrap the exact live gaze, expressions and blink onto its 3D pillow
    /// wireframe in 1:1 sync with the agent's regular avatar.
    static func eyePolygons(shape: String, face: String, pose: Pose) -> [[CGPoint]] {
        guard let f = frame(shape: shape, face: face) else { return [] }
        let eyes = placeEyes(f, k: 1, gaze: pose.gaze, open: 0.06 + 0.94 * pose.lid)
        return eyes.enumerated().map { i, eye in
            let other = eyes.count == 2 ? eyes[1 - i] : eye
            let shape = i < pose.face.count ? pose.face[i] : Eye()
            return eyePoints(eye, other: other, shape, steps: 6)
        }
    }

    /// `hollow` (a subagent, `stroke` wide in ball units): a tint of the color inside, the color as
    /// outline and eyes, the same as the page's `hollow` look. Solid marks follow `tier` (`.flat`
    /// inline, `.sidebar` 65% single-dew gummy, `.page` 100% Double Dew gummy), identical to `Web/bloub.js`.
    static func draw(_ g: inout GraphicsContext, shape: String, face: String, color: Color, eyeScale k: CGFloat,
                     pose: Pose = Pose(), hollow: Bool = false, stroke: CGFloat = 0,
                     tier: Tier = .flat, dark: Bool = false) {
        guard let f = frame(shape: shape, face: face) else {
            let rect = CGRect(x: -100, y: -100, width: 200, height: 200)
            if tier == .flat {
                g.fill(Path(ellipseIn: rect), with: .color(color))
            } else {
                let shade = Material.shade(for: color, tier: tier, dark: dark)
                g.fill(Path(ellipseIn: rect), with: .radialGradient(shade.bodyGradient, center: CGPoint(x: -28, y: -38), startRadius: 0, endRadius: 154))
            }
            return
        }
        g.drawLayer { layer in
            layer.translateBy(x: pose.lean.x, y: pose.lean.y)
            if pose.bob != 0 || pose.rot != 0 || pose.shear != 0 {
                // Anchor soft squash-stretch, tilt, and shear at the bottom base (0, 100).
                layer.translateBy(x: 0, y: 100)
                if pose.rot != 0 {
                    layer.rotate(by: .degrees(Double(pose.rot)))
                }
                if pose.shear != 0 {
                    let skew = CGFloat(tan(Double(pose.shear) * .pi / 180))
                    layer.concatenate(CGAffineTransform(a: 1, b: 0, c: skew, d: 1, tx: 0, ty: 0))
                }
                if pose.bob != 0 {
                    let sy = max(0.78, min(1.16, 1 - Double(pose.bob)))
                    let sx = pow(1 / sy, 0.9)
                    layer.scaleBy(x: CGFloat(sx), y: CGFloat(sy))
                }
                layer.translateBy(x: 0, y: -100)
            }
            if hollow {
                layer.fill(f.outline, with: .color(color.opacity(0.22)))
                layer.stroke(f.outline, with: .color(color), lineWidth: stroke)
            } else if tier == .flat {
                layer.fill(f.outline, with: .color(color))
            } else {
                let shade = Material.shade(for: color, tier: tier, dark: dark)
                layer.fill(f.outline, with: .radialGradient(shade.bodyGradient, center: CGPoint(x: -28, y: -38), startRadius: 0, endRadius: 154))

                var clipped = layer
                clipped.clip(to: f.outline)

                // Subsurface bottom glow (clear translucent gummy core, zero border cushion ring)
                let p = tier == .page ? Material.pagePower : Material.sidebarPower
                let sssA = min(0.58, (tier == .page ? 0.48 : 0.30) * p)
                clipped.fill(f.outline, with: .radialGradient(
                    shade.sssGradient(alpha: sssA),
                    center: CGPoint(x: 18, y: 68),
                    startRadius: 0,
                    endRadius: 78
                ))

                // Primary soft-crisp (20%) upper-left gummy highlight
                let anc = Material.anchor(for: shape)
                let rx = 24 * anc.sx, ry = 12.2 * anc.sy
                let unitCircle = Path(ellipseIn: CGRect(x: -1, y: -1, width: 2, height: 2))
                let hlGrad = Material.highlightGradient(lightness: shade.lightness, tier: tier)
                var dew1 = clipped
                dew1.translateBy(x: anc.x, y: anc.y)
                dew1.rotate(by: .degrees(anc.rot))
                dew1.scaleBy(x: rx, y: ry)
                dew1.fill(unitCircle, with: .radialGradient(hlGrad, center: CGPoint(x: -0.08, y: -0.12), startRadius: 0, endRadius: 1.08))

                // Companion micro-dewdot on large `.page` & notification marks
                if tier == .page {
                    let d2x = anc.x - 21 * anc.sx, d2y = anc.y + 24 * anc.sy, r2 = 7.8 * anc.sx
                    let hlGrad2 = Material.highlightGradient(lightness: shade.lightness, tier: tier, alphaScale: 0.88)
                    var dew2 = clipped
                    dew2.translateBy(x: d2x, y: d2y)
                    dew2.scaleBy(x: r2, y: r2)
                    dew2.fill(unitCircle, with: .radialGradient(hlGrad2, center: CGPoint(x: -0.08, y: -0.12), startRadius: 0, endRadius: 1.08))
                }
            }
            // solid white eyes, not holes: a hole showed whatever was behind the mark
            let eyes = placeEyes(f, k: k, gaze: pose.gaze, open: 0.06 + 0.94 * pose.lid)
            for (i, eye) in eyes.enumerated() {
                let other = eyes.count == 2 ? eyes[1 - i] : eye
                let shape = i < pose.face.count ? pose.face[i] : Eye()
                layer.fill(eyePath(eye, other: other, shape), with: .color(hollow ? color : .white))
            }
        }
    }
}

/// The colors a mark can take: the transit line colors, six more, and gray.
enum IconPalette {
    static let colors: [(name: String, hex: String)] = [
        ("Red", "#E63329"), ("Orange", "#ED7D0F"), ("Yellow", "#FAB800"), ("Green", "#2BA159"),
        ("Teal", "#00A89E"), ("Blue", "#0099D4"), ("Indigo", "#5E6AD2"), ("Purple", "#8F5EA3"),
        ("Pink", "#ED70A6"), ("Brown", "#A2845E"), ("Lime", "#84B819"), ("Navy", "#2F4B9C"),
        ("Magenta", "#B8309A"), ("Gray", "#8E8E93"),
    ]
    /// Automatic colors leave out gray, which is reserved for unknown ids.
    static let auto = colors.dropLast().map(\.hex)

    static func start(_ key: String) -> Int { hash(key) % auto.count }

    /// A stable small hash of a name or id, the same on every device.
    static func hash(_ key: String) -> Int {
        Int(key.unicodeScalars.reduce(UInt32(7)) { ($0 &* 31) &+ $1.value })
    }
}

/// An agent's or a conversation's mark: a bloub (`Bloub` above) of some shape and face, in a color.
/// Each part is picked by hand (stored by the runner) or automatically.
struct Look: Equatable, Sendable {
    var shape: String = Bloub.round
    var face: String = Bloub.autoFaces[0]
    var hex: String
    /// A subagent: its parent's mark hollowed out (a tint inside, the color as outline and eyes).
    var hollow = false
    var color: Color { Color(hex: hex) }
}

extension Color {
    init(hex: String) {
        let v = UInt32(hex.dropFirst(hex.hasPrefix("#") ? 1 : 0), radix: 16) ?? 0x8E8E93
        self.init(red: Double((v >> 16) & 0xFF) / 255, green: Double((v >> 8) & 0xFF) / 255, blue: Double(v & 0xFF) / 255)
    }
}

extension Look {
    /// A mark at rest as an image `size` points square: an @id inside a line of text, and the
    /// sender's picture on a notification.
    @MainActor
    func image(size: CGFloat, scale: CGFloat, dark: Bool = false, tier: Bloub.Tier = .flat) -> UIImage? {
        let look = self
        let view = Canvas { g, box in
            let s = box.width / (Bloub.half * 2)
            g.translateBy(x: box.width / 2, y: box.height / 2)
            g.scaleBy(x: s, y: s)
            Bloub.draw(&g, shape: look.shape, face: look.face, color: look.color, eyeScale: Bloub.eyeScale(size),
                       hollow: look.hollow, stroke: 1.5 / s, tier: tier, dark: dark)
        }
        .frame(width: size, height: size)
        let renderer = ImageRenderer(content: view)
        renderer.scale = scale
        return renderer.uiImage
    }
}

extension Look {
    /// The parts nobody picked, from an agent's id or a plain conversation's id (`Looks` in Icons.swift
    /// for the app, `sender` for a pushed message).
    static func autoFace(_ key: String) -> String { Bloub.autoFaces[IconPalette.hash(key + "/face") % Bloub.autoFaces.count] }
    static func autoColor(_ key: String) -> String { IconPalette.auto[IconPalette.start(key)] }
    /// An agent's shape, from its id.
    static func firstWorkerShape(_ key: String) -> String { Bloub.workerShapes[IconPalette.hash(key) % Bloub.workerShapes.count] }

    /// The mark of a message sender: the same picks as the app's `Looks`.
    static func sender(key: String, member: Bool, role: String?, shape: String?, face: String?, color: String?) -> Look {
        Look(shape: Bloub.valid(shape: shape) ?? (member && role != "coordinator" ? firstWorkerShape(key) : Bloub.round),
             face: Bloub.valid(face: face) ?? autoFace(key),
             hex: color ?? autoColor(key))
    }
}
