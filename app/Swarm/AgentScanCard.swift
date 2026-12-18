import SwiftUI

/// The top of the Overview: the agent the pane is
/// about, as a compact 152 pt precision scan card (the user, 2026-12-06, app-bugs#237; refined
/// 2026-12-07 to replace `First Token` with the 48-hour binary working/idle strip `48h Activity`).
/// On the left, a 3D wireframe of the agent's mark over a soft radial glow of its color runs a
/// C1-continuous self-check cycle with 3D eyes synced 1:1 to `Bloub.pose`.
/// Unbounded scalars (`Age` top-left, `Cost` bottom-left) sit cleanly in the left corners without
/// fake bars; on the right, 3 precision bars (`Cache Hit`, `48h Activity`, `Context`) connect to
/// live 3D surface pins via 45° leader lines feeding into crisp 4.5 pt bars.
struct AgentScanCard: View {
    @Environment(AppModel.self) private var model
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// The conversation this card is about.
    let id: String
    let look: Look
    let state: AgentState

    @State private var info: SessionInfo?
    @State private var cycleStart: Double = Date.timeIntervalSinceReferenceDate

#if targetEnvironment(macCatalyst)
    private static let cardHeight: CGFloat = 136
#else
    private static let cardHeight: CGFloat = 152
#endif

    var body: some View {
        let animating = !reduceMotion && scenePhase != .background
        let interval = state.isBusy ? (1.0 / 30.0) : (1.0 / 18.0)
        let canvasView = TimelineView(.animation(minimumInterval: interval, paused: !animating)) { ctx in
            cardContent(at: ctx.date.timeIntervalSinceReferenceDate, nowUnix: ctx.date.timeIntervalSince1970)
        }
        .frame(maxWidth: .infinity)
        .frame(height: Self.cardHeight)

        canvasView
        .task(id: id) {
            cycleStart = Date.timeIntervalSinceReferenceDate
        }
        .onChange(of: state.isBusy) { _, busy in
            if busy { cycleStart = Date.timeIntervalSinceReferenceDate }
        }
        .task(id: "\(id)|\(state.isBusy)|\(pendingFromRunner)") {
            await load()
        }
    }

    // MARK: Telemetry

    private struct Metric {
        var label: String
        var value: String
        /// What the 4.5 pt bar shows: scalar/segmented shares from left, or normalized `[u0, u1]`
        /// binary working intervals across 48 hours when `intervals` is non-nil.
        var shares: [Double] = []
        var intervals: [(Double, Double)]? = nil
    }

    // Auto-compact is silent, so the busy flag alone cannot invalidate the last usage.
    private var pendingFromRunner: Bool { model.summary(id)?.contextPending == true }
    private var contextPending: Bool { pendingFromRunner || info?.contextPending == true }
    private static let pendingMessage = "已压缩，等待下次调用更新"

    private var contextHelp: String {
        if contextPending { return Self.pendingMessage }
        guard let c = info?.context else { return "" }
        return c.groups.filter { $0.tokens > 0 }.map { "\($0.name) \(compact($0.tokens))" }.joined(separator: "\n")
    }

    private var costHelp: String {
        guard let c = info?.cost else { return "" }
        return c.models.map { "\($0.name) \(money($0.amount, estimated: $0.estimated))" }.joined(separator: "\n")
    }

    private var metrics: [Metric] {
        let t = info?.tokens
        let hit: Double? = t.flatMap { $0.input + $0.cached > 0 ? Double($0.cached) / Double($0.input + $0.cached) : nil }
        let act = info?.activity48h
        let actIntervals: [(Double, Double)] = act.map { a in
            let span = max(1, a.end - a.start)
            return a.intervals.compactMap { pair -> (Double, Double)? in
                guard pair.count >= 2 else { return nil }
                let u0 = max(0, min(1, (pair[0] - a.start) / span))
                let u1 = max(u0, min(1, (pair[1] - a.start) / span))
                return (u0, u1)
            }
        } ?? []
        let actValue: String = act.map { $0.workingSeconds > 0 ? StepText.span($0.workingSeconds) : "0m" } ?? "–"
        let context = contextPending ? nil : info?.context
        let ctx: [Double] = context.map { c in
            guard c.max > 0 else { return [] }
            let sorted = c.groups
                .filter { $0.tokens > 0 }
                .map { Double($0.tokens) / Double(c.max) }
                .sorted(by: >)
            guard !sorted.isEmpty else { return [Double(c.used) / Double(c.max)] }
            var major: [Double] = []
            var tail = 0.0
            for share in sorted {
                if share >= 0.025 && major.count < 4 {
                    major.append(share)
                } else {
                    tail += share
                }
            }
            if tail >= 0.008 { major.append(tail) }
            return major.isEmpty ? [Double(c.used) / Double(c.max)] : major
        } ?? []
        let ctxVal = contextPending ? Self.pendingMessage : (context.map { compact($0.used) } ?? "–")
        return [
            Metric(label: "Cache Hit", value: hit.map { "\(Int(($0 * 100).rounded()))%" } ?? "–", shares: [hit ?? 0]),
            Metric(label: "48h Activity", value: actValue, intervals: actIntervals),
            Metric(label: "Context", value: ctxVal, shares: ctx),
        ]
    }

    private var costValue: String {
        info?.cost.map { money($0.total, estimated: $0.estimated) } ?? "–"
    }

    private func ageValue(at nowUnix: Double) -> String {
        guard let created = info?.created else { return "–" }
        let s = max(0, nowUnix - created)
        if s >= 86_400 {
            let d = Int(s / 86_400)
            let h = Int(s.truncatingRemainder(dividingBy: 86_400) / 3_600)
            return h > 0 ? "\(d)d \(h)h" : "\(d)d"
        }
        if s >= 3_600 {
            let h = Int(s / 3_600)
            let m = Int(s.truncatingRemainder(dividingBy: 3_600) / 60)
            return m > 0 ? "\(h)h \(m)m" : "\(h)h"
        }
        if s >= 60 { return "\(Int(s / 60))m" }
        return "<1m"
    }

    private var markColor: Color {
        colorScheme == .dark ? look.color.mix(with: .white, by: 0.38) : look.color
    }

    private var bloubMotion: Bloub.Motion {
        switch state {
        case .working, .speaking: .working
        case .asking: .asking
        case .idle: .still
        }
    }

    private var bloubSeed: UInt32 {
        Bloub.seed("\(look.shape)/\(look.face)/\(look.hex)")
    }

    private var scanMode: ScanChoreography.Mode {
        if reduceMotion { return .stopped }
        if state.isBusy { return .active }
        return .calm
    }

    private func liveEyePose(at t: Double) -> Bloub.Pose {
        guard !reduceMotion else { return Bloub.Pose() }
        var p = Bloub.pose(bloubMotion, seed: bloubSeed, at: t) {
            ScanSafeGaze.look(shape: look.shape, face: look.face, $0)
        }
        // In idle / asking states, Bloub.pose stays still; give the Overview 3D hologram subtle
        // living eye micro-drift and natural 0.17 s blinks so it never looks frozen (app-bugs#259).
        if bloubMotion == .still || bloubMotion == .asking {
            let phase = Double(bloubSeed % 97) * 0.17
            let dYaw = CGFloat(3.6 * sin(t * 0.72 + phase) + 1.4 * sin(t * 1.65 + phase * 1.7))
            let dPitch = CGFloat(2.2 * cos(t * 0.58 + phase * 1.3))
            p.gaze = ScanSafeGaze.look(shape: look.shape, face: look.face, CGPoint(x: p.gaze.x + dYaw, y: p.gaze.y + dPitch))
            let cycle = 4.6
            let offset = Double(bloubSeed % 12) * 0.35
            let u = ((t + offset).truncatingRemainder(dividingBy: cycle) + cycle).truncatingRemainder(dividingBy: cycle)
            if u < 0.17 {
                let q = u / 0.17
                p.lid = CGFloat(q < 0.45 ? 1 - q / 0.45 : (q - 0.45) / 0.55)
            }
        }
        return p
    }

    // MARK: Card Composition

    private func cardContent(at t: Double, nowUnix: Double) -> some View {
        let ch = ScanChoreography.evaluate(at: t, cycleStart: cycleStart, mode: scanMode, seed: bloubSeed)
        let ms = metrics
        let age = ageValue(at: nowUnix)
        let cost = costValue
        let dark = colorScheme == .dark
        let tint = markColor
        let eyePose = liveEyePose(at: t)

        return GeometryReader { geo in
            let w = geo.size.width
            let h = geo.size.height
            let layout = ScanLayout(width: w, height: h)

            ZStack(alignment: .topLeading) {
                // Unified precision canvas: radial glow + 3D wireframe + synced 3D eyes +
                // additive laser scan + 45° leader lines + crisp 4.5 pt segmented bars.
                Canvas { g, size in
                    drawScanCanvas(
                        &g, size: size, layout: layout,
                        look: look, rawColor: look.color, tint: tint, dark: dark,
                        ch: ch, eyePose: eyePose, metrics: ms
                    )
                }
                .accessibilityHidden(true)

                if layout.isWide {
                    // Wide Mac/iPad 3-zone layout: Age & Cost stacked cleanly in the right column
                    VStack(alignment: .leading, spacing: 14) {
                        wideScalar(label: "Age", value: age, tint: tint)
                        wideScalar(label: "Cost", value: cost, tint: tint)
                            .help(costHelp)
                    }
                    .frame(width: layout.scalarWidth, height: h, alignment: .leading)
                    .offset(x: layout.scalarX, y: 0)
                } else {
                    // Compact iPhone 2-zone layout: Age top-left, Cost bottom-left
                    VStack(alignment: .leading) {
                        cornerStat(label: "Age", value: age, tint: tint)
                        Spacer(minLength: 0)
                        cornerStat(label: "Cost", value: cost, tint: tint)
                            .help(costHelp)
                    }
                    .padding(.leading, 14)
                    .padding(.vertical, 11)
                }

                // 3 bounded-bar HUD labels positioned directly above each bar
                ForEach(0..<3, id: \.self) { i in
                    let glow = ch.nodeGlow[i]
                    let sy = layout.shelfYs[i]
                    let pending = i == 2 && contextPending
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if !pending {
                            Text(ms[i].label)
                                .font(.ui(size: 11, weight: .medium))
                                .foregroundStyle(tint.opacity(0.62 + glow * 0.30))
                                .lineLimit(1)
                            Spacer(minLength: 4)
                        }
                        Text(ms[i].value)
                            .font(.ui(size: pending ? 11 : 15.5, weight: .semibold))
                            .monospacedDigit()
                            .foregroundStyle(tint.opacity(0.90 + glow * 0.10))
                            .lineLimit(1)
                            .minimumScaleFactor(0.75)
                            .scaleEffect(1 + glow * 0.045, anchor: .trailing)
                    }
                    .frame(width: layout.barWidth, height: 20, alignment: .bottom)
                    .offset(x: layout.shelfLeft, y: sy - 24)
                    .help(i == 2 ? contextHelp : "")
                    .animation(Motion.slow, value: ms[i].value)
                }
            }
        }
    }

    private func cornerStat(label: String, value: String, tint: Color) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 5) {
            Text(label)
                .font(.ui(size: 10, weight: .medium))
                .foregroundStyle(tint.opacity(0.55))
            Text(value)
                .font(.ui(size: 12.5, weight: .semibold))
                .monospacedDigit()
                .foregroundStyle(tint.opacity(0.90))
        }
        .lineLimit(1)
    }

    private func wideScalar(label: String, value: String, tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .font(.ui(size: 11, weight: .medium))
                .foregroundStyle(tint.opacity(0.58))
            Text(value)
                .font(.ui(size: 16, weight: .semibold))
                .monospacedDigit()
                .foregroundStyle(tint.opacity(0.92))
        }
        .lineLimit(1)
    }

    // MARK: Drawing

    private func drawScanCanvas(
        _ g: inout GraphicsContext,
        size: CGSize,
        layout: ScanLayout,
        look: Look,
        rawColor: Color,
        tint: Color,
        dark: Bool,
        ch: ScanChoreography,
        eyePose: Bloub.Pose,
        metrics: [Metric]
    ) {
        guard let mesh = WireMesh.of(shape: look.shape, face: look.face) else { return }
        let ox = layout.ox, oy = layout.oy, k = layout.scale

        // 1. Tight localized radial ambient glow right behind the 3D wireframe (never tints the whole card)
        let glowRadius = min(104, k * 235)
        let glowCenter = CGPoint(x: ox, y: oy + 2)
        let glowGrad = Gradient(stops: [
            .init(color: rawColor.opacity(dark ? 0.16 : 0.08), location: 0),
            .init(color: rawColor.opacity(dark ? 0.05 : 0.02), location: 0.55),
            .init(color: rawColor.opacity(0), location: 1),
        ])
        g.fill(
            Path(ellipseIn: CGRect(x: glowCenter.x - glowRadius, y: glowCenter.y - glowRadius,
                                   width: glowRadius * 2, height: glowRadius * 2)),
            with: .radialGradient(glowGrad, center: glowCenter, startRadius: 0, endRadius: glowRadius)
        )

        if layout.isWide {
            var sep = Path()
            sep.move(to: CGPoint(x: layout.dividerX, y: 20))
            sep.addLine(to: CGPoint(x: layout.dividerX, y: size.height - 20))
            g.stroke(sep, with: .color(tint.opacity(dark ? 0.14 : 0.12)), lineWidth: 0.5)
        }

        let yaw = ch.yawDeg * .pi / 180
        let pitch = ch.pitchDeg * .pi / 180
        let roll = ch.rollDeg * .pi / 180
        let cy = cos(yaw), sy = sin(yaw)
        let cp = cos(pitch), sp = sin(pitch)
        let cr = cos(roll), sr = sin(roll)

        func project(_ v: SIMD3<Double>, useCy: Double = cy, useSy: Double = sy) -> (CGPoint, Double) {
            let x0 = v.x * ch.sx
            let y0 = (v.y - 85) * ch.sy + 85
            let z0 = v.z * ch.sz
            let xr = x0 * cr - y0 * sr
            let yr = x0 * sr + y0 * cr
            let x1 = xr * useCy + z0 * useSy
            let z1 = -xr * useSy + z0 * useCy
            let y2 = yr * cp - z1 * sp
            let z2 = yr * sp + z1 * cp
            let p = 520 / (520 - z2)
            return (CGPoint(x: ox + x1 * k * p, y: oy + y2 * k * p), z2)
        }

        // 2. Subtle concentric scanner plate under the wireframe
        var plate = g
        plate.translateBy(x: ox, y: oy + 112 * k)
        plate.scaleBy(x: 1, y: 0.22)
        for r in 1...3 {
            let d = 36 * k * CGFloat(r)
            plate.stroke(
                Path(ellipseIn: CGRect(x: -d, y: -d, width: d * 2, height: d * 2)),
                with: .color(tint.opacity(0.22 / Double(r))),
                lineWidth: 1.2 / 0.6
            )
        }

        // 3. 3D Wireframe (always normal full luminance — live laser scan ADDS highlight without dimming)
        let scanY = ch.scan.map { oy + (-112 + 224 * $0) * k }
        var layers = Array(repeating: Path(), count: 4)
        var lit = Path(), rimPath = Path()

        func add(_ a: (CGPoint, Double), _ b: (CGPoint, Double), isRim: Bool) {
            let midZ = (a.1 + b.1) / 2
            let depth = max(0, min(1, (midZ + 90) / 180))
            if let scanY, ch.scanPower > 0.02 {
                let ym = (a.0.y + b.0.y) / 2
                if abs(ym - scanY) < 7 {
                    lit.move(to: a.0); lit.addLine(to: b.0)
                }
            }
            if isRim {
                rimPath.move(to: a.0); rimPath.addLine(to: b.0)
                return
            }
            let idx = min(3, Int(depth * 4))
            layers[idx].move(to: a.0); layers[idx].addLine(to: b.0)
        }

        for line in mesh.lines {
            var prev: (CGPoint, Double)?
            for v in line {
                let p = project(v)
                if let prev { add(prev, p, isRim: false) }
                prev = p
            }
        }
        let ring = mesh.rim.map { project($0) }
        for i in ring.indices { add(ring[i], ring[(i + 1) % ring.count], isRim: true) }

        let alphas = [0.18, 0.40, 0.66, 0.92]
        let widths: [CGFloat] = [0.55, 0.78, 1.0, 1.18]
        for i in 0..<4 {
            g.stroke(layers[i], with: .color(tint.opacity(alphas[i])), lineWidth: widths[i])
        }
        g.stroke(rimPath, with: .color(tint.opacity(0.95)), lineWidth: 1.25)

        // 4. 1:1 Synced 3D Eyes (live Bloub.pose gaze + lids/expressions + 0.17 s blink wrapped onto
        // the curved 3D pillow surface, fading smoothly when rotated past 90° during 360° spin)
        if cy > -0.12 {
            let eyeVis = max(0, min(1, (cy + 0.12) / 0.38))
            let polygons = Bloub.eyePolygons(shape: look.shape, face: look.face, pose: eyePose)
            for poly in polygons where poly.count >= 3 {
                var path = Path()
                for (pi, pt) in poly.enumerated() {
                    let lx = (Double(pt.x) - mesh.center.x) * 0.92
                    let ly = (Double(pt.y) - mesh.center.y) * 0.92
                    let lz = (mesh.z(lx, ly) ?? 18) * 0.94 + 6
                    let (p2, _) = project(SIMD3(lx, ly, lz))
                    if pi == 0 { path.move(to: p2) } else { path.addLine(to: p2) }
                }
                path.closeSubpath()
                g.fill(path, with: .color(tint.opacity(eyeVis)))
            }
        }

        // 5. Additive luminous laser scan plane (C1-smooth fade in/out, zero darkening)
        if let scanY, ch.scanPower > 0.01 {
            let spow = ch.scanPower
            let hiColor = dark ? tint.mix(with: .white, by: 0.35) : tint
            g.stroke(lit, with: .color(hiColor.opacity(0.96 * spow)), lineWidth: 2.0)

            let xL = max(10, ox - 56), xR = min(layout.shelfLeft - 12, ox + 56)
            var scanLine = Path()
            scanLine.move(to: CGPoint(x: xL, y: scanY))
            scanLine.addLine(to: CGPoint(x: xR, y: scanY))
            g.stroke(
                scanLine,
                with: .linearGradient(
                    Gradient(stops: [
                        .init(color: tint.opacity(0), location: 0),
                        .init(color: tint.opacity(0.92 * spow), location: 0.2),
                        .init(color: tint.opacity(0.92 * spow), location: 0.8),
                        .init(color: tint.opacity(0), location: 1),
                    ]),
                    startPoint: CGPoint(x: xL, y: scanY),
                    endPoint: CGPoint(x: xR, y: scanY)
                ),
                lineWidth: 1.3
            )
            g.fill(
                Path(CGRect(x: xL, y: scanY - 18, width: max(0, xR - xL), height: 18)),
                with: .linearGradient(
                    Gradient(colors: [tint.opacity(0), tint.opacity(0.16 * spow)]),
                    startPoint: CGPoint(x: xL, y: scanY - 18),
                    endPoint: CGPoint(x: xL, y: scanY)
                )
            )
        }

        // 6. 3 Bounded-Bar 45° HUD Callout Leaders + 4.5 pt High-Contrast Segmented Bars
        let softYaw = sin(yaw) * 0.42
        let acy = cos(softYaw), asy = sin(softYaw)
        let barH: CGFloat = 4.5
        let barR = barH / 2
        let segR: CGFloat = 1.4
        let segAlphas = [0.96, 0.62, 0.36, 0.24]
        let pinFill = Color.bubble

        for i in 0..<min(3, metrics.count) {
            let m = metrics[i]
            let (anchorPt, _) = project(mesh.anchors[i], useCy: acy, useSy: asy)
            let syLine = layout.shelfYs[i]
            let glow = ch.nodeGlow[i]

            // Exact 45° bevel leader line from 3D anchor pin -> left end of the 4.5 pt bar track
            let dy = syLine - anchorPt.y
            let absDy = abs(dy)
            let maxDiag = max(10, layout.shelfLeft - anchorPt.x - 14)
            let diag = min(absDy, maxDiag)
            let eX = anchorPt.x + diag
            let eY = anchorPt.y + (dy >= 0 ? diag : -diag)

            var leader = Path()
            leader.move(to: anchorPt)
            leader.addLine(to: CGPoint(x: eX, y: eY))
            if abs(eY - syLine) > 1 {
                leader.addLine(to: CGPoint(x: eX, y: syLine))
            }
            leader.addLine(to: CGPoint(x: layout.shelfLeft - 3, y: syLine))
            g.stroke(leader, with: .color(tint.opacity(0.28 + glow * 0.56)), lineWidth: 0.95 + glow * 0.55)

            // 4.5 pt rounded capsule bar track + subtle 25% / 50% / 75% scale ticks
            let barY = syLine - barH / 2
            let trackRect = CGRect(x: layout.shelfLeft, y: barY, width: layout.barWidth, height: barH)
            g.fill(Path(roundedRect: trackRect, cornerRadius: barR), with: .color(tint.opacity(dark ? 0.16 : 0.13)))

            var ticks = Path()
            for q in [0.25, 0.5, 0.75] {
                let tx = layout.shelfLeft + layout.barWidth * q
                ticks.move(to: CGPoint(x: tx, y: barY))
                ticks.addLine(to: CGPoint(x: tx, y: barY + barH))
            }
            g.stroke(ticks, with: .color(tint.opacity(0.20)), lineWidth: 0.7)

            // Crisp filled bar segments (48h binary working/idle strip OR scalar/segmented shares)
            if let intervals = m.intervals {
                var clipped = g
                clipped.clip(to: Path(roundedRect: trackRect, cornerRadius: barR))
                let fillA = min(1, 0.92 + glow * 0.08)
                for (u0, u1) in intervals {
                    let sx = layout.shelfLeft + layout.barWidth * u0
                    let sw = max(1.4, layout.barWidth * (u1 - u0))
                    clipped.fill(Path(CGRect(x: sx, y: barY, width: sw, height: barH)), with: .color(tint.opacity(fillA)))
                }
            } else {
                let parts = m.shares.map { min(1, max(0, $0)) }.filter { $0 > 0 }
                let total = parts.reduce(0, +)
                let scaleFix = total > 1 ? 1 / total : 1
                let gap: CGFloat = parts.count > 1 ? 2.5 : 0
                var cursorX = layout.shelfLeft
                for (si, rawShare) in parts.enumerated() {
                    let share = rawShare * scaleFix
                    let segW = max(2, layout.barWidth * share - (si < parts.count - 1 ? gap : 0))
                    let aBase = parts.count == 1 ? 0.92 : (si < segAlphas.count ? segAlphas[si] : 0.24)
                    let fillA = min(1, aBase + glow * 0.10)
                    let r = parts.count == 1 ? barR : segR
                    let segRect = CGRect(x: cursorX, y: barY, width: segW, height: barH)
                    g.fill(Path(roundedRect: segRect, cornerRadius: r), with: .color(tint.opacity(fillA)))
                    cursorX += segW + gap
                }
            }

            // Precision hollow anchor pin on the 3D Bloub surface
            let dotA = 0.78 + glow * 0.22
            let pinR = 3.1 + glow * 1.3
            let pinRect = CGRect(x: anchorPt.x - pinR, y: anchorPt.y - pinR, width: pinR * 2, height: pinR * 2)
            g.fill(Path(ellipseIn: pinRect), with: .color(pinFill))
            g.stroke(Path(ellipseIn: pinRect), with: .color(tint.opacity(dotA)), lineWidth: 1.15)
            let coreRect = CGRect(x: anchorPt.x - 1.2, y: anchorPt.y - 1.2, width: 2.4, height: 2.4)
            g.fill(Path(ellipseIn: coreRect), with: .color(tint.opacity(dotA)))
        }
    }

    // MARK: Loading

    /// The figures come from the runner; while the agent works they are read again every minute.
    private func load() async {
        if info?.id != id { info = nil }
        if pendingFromRunner {
            info?.context = nil
            info?.contextPending = true
        }
        var retries = 0
        while !Task.isCancelled {
            if let fresh = try? await model.api.info(id) {
                guard !Task.isCancelled else { return }
                withAnimation(Motion.slow) { info = fresh }
            }
            // The new reply can reach SQLite just before agy publishes its usage.
            if info?.contextPending == true && !pendingFromRunner && retries < 3 {
                retries += 1
                try? await Task.sleep(for: .seconds(2))
                continue
            }
            guard state.isBusy else { return }
            try? await Task.sleep(for: .seconds(60))
        }
    }
}

// MARK: - Responsive Geometry & C1-Continuous Choreography

private struct ScanLayout {
    let isWide: Bool
    let ox: CGFloat
    let oy: CGFloat
    let scale: CGFloat
    let shelfLeft: CGFloat
    let shelfRight: CGFloat
    let barWidth: CGFloat
    let shelfYs: [CGFloat]
    let dividerX: CGFloat
    let scalarX: CGFloat
    let scalarWidth: CGFloat

    init(width: CGFloat, height: CGFloat) {
        isWide = width >= 460
        let pad: CGFloat = height <= 140 ? 16 : 18
        let topY = (pad + 20).rounded()
        let botY = (height - pad - 2).rounded()
        shelfYs = [topY, ((topY + botY) / 2).rounded(), botY]
        oy = (height * 0.49).rounded()

        if isWide {
            // Balanced 3-zone wide layout (Mac / iPad): bounded 640 pt max span so leader lines stay
            // crisp (~45 pt) and bars stay well-proportioned instead of stretching across the window.
            let contentW = min(width, 640)
            let padX = ((width - contentW) / 2).rounded()
            scale = min(0.42, max(0.36, height * 0.00285))
            ox = (padX + 74).rounded()
            shelfLeft = (ox + 84).rounded()
            scalarWidth = 96
            scalarX = (padX + contentW - scalarWidth - 16).rounded()
            dividerX = (scalarX - 18).rounded()
            shelfRight = max(shelfLeft + 120, dividerX - 18)
            barWidth = shelfRight - shelfLeft
        } else {
            // Compact 2-zone phone layout: Age top-left, Cost bottom-left, 3 bounded bars right.
            scale = min(0.42, max(0.36, width * 0.00106))
            ox = min(92, max(68, width * 0.215)).rounded()
            shelfLeft = max(ox + 80, width * 0.485).rounded()
            shelfRight = max(shelfLeft + 60, width - 15)
            barWidth = shelfRight - shelfLeft
            dividerX = 0
            scalarX = 0
            scalarWidth = 0
        }
    }
}

private struct ScanChoreography {
    enum Mode {
        /// Archived or Reduce Motion: static resting pose, 0 fps.
        case stopped
        /// Idle or asking: 18 fps gentle breathing + subtle 3D drift + natural blinks.
        case calm
        /// Working or speaking: 30 fps full C1-continuous self-check cycle.
        case active
    }

    let yawDeg: Double
    let pitchDeg: Double
    let rollDeg: Double
    let scan: Double?
    let scanPower: Double
    let nodeGlow: [Double]
    let sx: Double
    let sy: Double
    let sz: Double

    private static let cycle = 9.2

    private static func clamp01(_ v: Double) -> Double { max(0, min(1, v)) }
    private static func easeInOutSine(_ u: Double) -> Double { -(cos(.pi * clamp01(u)) - 1) / 2 }
    private static func easeInOutCubic(_ u: Double) -> Double {
        let c = clamp01(u)
        return c < 0.5 ? 4 * c * c * c : 1 - pow(-2 * c + 2, 3) / 2
    }
    private static func smooth(_ u: Double) -> Double {
        let c = clamp01(u)
        return c * c * (3 - 2 * c)
    }
    private static func bell(_ u: Double) -> Double { sin(.pi * clamp01(u)) }
    private static func bell2(_ u: Double) -> Double { let s = bell(u); return s * s }

    static func evaluate(at t: Double, cycleStart: Double, mode: Mode, seed: UInt32) -> ScanChoreography {
        let ph = Double(seed % 113) * 0.11
        switch mode {
        case .stopped:
            return ScanChoreography(
                yawDeg: -22, pitchDeg: 14, rollDeg: 0,
                scan: nil, scanPower: 0, nodeGlow: [0, 0, 0],
                sx: 1, sy: 1, sz: 1
            )
        case .calm:
            let yawAmp = 6.0
            let pitchAmp = 2.5
            let rollAmp = 1.2
            let breathAmp = 0.022
            let breathPeriod = 2.6
            let breathSq = breathAmp * sin(t * (2 * .pi / breathPeriod) + ph)
            let sy = 1 - breathSq
            let sx = pow(1 / sy, 0.9)
            return ScanChoreography(
                yawDeg: -22 + sin(t * 0.45 + ph) * yawAmp,
                pitchDeg: 14 + cos(t * 0.36 + ph * 1.3) * pitchAmp,
                rollDeg: sin(t * 0.32 + ph * 0.7) * rollAmp,
                scan: nil, scanPower: 0, nodeGlow: [0, 0, 0],
                sx: sx, sy: sy, sz: sx
            )
        case .active:
            break
        }
        let elapsed = max(0, t - cycleStart)
        let completedCycles = floor(elapsed / cycle)
        let dt = elapsed.truncatingRemainder(dividingBy: cycle)

        let baseYaw = -22 + sin(t * 0.85) * 15
        let basePitch = 14 + cos(t * 0.65) * 6
        let baseRoll = sin(t * 0.60) * 3.0

        var addYaw = completedCycles * 360
        var addPitch = 0.0
        var addRoll = 0.0
        var scan: Double? = nil
        var scanPower = 0.0
        var nodeGlow = [0.0, 0.0, 0.0]

        if dt < 2.3 {
            let u = dt / 2.3
            addYaw += easeInOutCubic(u) * 360
            addPitch += sin(u * .pi * 2) * 11 * bell(u)
            addRoll += sin(u * .pi) * -5.5 * bell(u)
        } else {
            addYaw += 360
            if dt < 3.8 {
                let u = (dt - 2.3) / 1.5
                scan = easeInOutSine(u)
                scanPower = bell(u)
                addPitch += -6 * bell2(u)
            } else if dt < 6.0 {
                let u = (dt - 3.8) / 2.2
                addPitch += (-6.5 + 13.0 * smooth(u)) * bell(u)
                addRoll += sin(u * .pi) * 2.2 * bell(u)
                let pos = u * 3
                for k in 0..<3 {
                    let dist = abs(pos - (Double(k) + 0.5))
                    if dist < 0.68 {
                        nodeGlow[k] = pow(cos((dist / 0.68) * .pi * 0.5), 1.6)
                    }
                }
            }
        }

        // Soft breathing (2.0 s period, ±3.6% matching the user's approved S1 × 0.75 softness)
        let breathSq = 0.036 * sin(t * .pi)
        let sy = 1 - breathSq
        let sx = pow(1 / sy, 0.9)

        return ScanChoreography(
            yawDeg: baseYaw + addYaw,
            pitchDeg: basePitch + addPitch,
            rollDeg: baseRoll + addRoll,
            scan: scan,
            scanPower: scanPower,
            nodeGlow: nodeGlow,
            sx: sx, sy: sy, sz: sx
        )
    }
}

@MainActor
private enum ScanSafeGaze {
    private struct Key: Hashable { let shape: String, face: String, x: CGFloat, y: CGFloat }
    private static var cache: [Key: CGPoint] = [:]

    static func look(shape: String, face: String, _ gaze: CGPoint) -> CGPoint {
        let key = Key(shape: shape, face: face, x: gaze.x, y: gaze.y)
        if let hit = cache[key] { return hit }
        if cache.count > 512 { cache.removeAll(keepingCapacity: true) }
        let safe = Bloub.safeGaze(shape: shape, face: face, size: 64, gaze)
        cache[key] = safe
        return safe
    }
}

// MARK: - The 3D WireMesh

/// The pillow of one mark, in bloub's units (ball radius 100), made once per shape and face.
@MainActor
private struct WireMesh {
    let lines: [[SIMD3<Double>]]
    let rim: [SIMD3<Double>]
    let anchors: [SIMD3<Double>]
    let center: (x: Double, y: Double)
    private let polar: [(Double, Double)]

    private static let depth = 62.0
    private static let anchorAngles: [Double] = [-44, 0, 44]
    private static var cache: [String: WireMesh] = [:]

    static func of(shape: String, face: String) -> WireMesh? {
        let key = "\(shape)/\(face)"
        if let hit = cache[key] { return hit }
        guard let f = Bloub.frame(shape: shape, face: face), f.points.count >= 6 else { return nil }
        let mesh = make(f)
        cache[key] = mesh
        return mesh
    }

    func z(_ x: Double, _ y: Double) -> Double? {
        Self.zAt(x, y, polar: polar)
    }

    private static func radius(_ a: Double, polar: [(Double, Double)]) -> Double {
        guard let hi = polar.firstIndex(where: { $0.0 >= a }) else {
            return lerp(polar[polar.count - 1], polar[0], a)
        }
        return lerp(polar[(hi - 1 + polar.count) % polar.count], polar[hi], a)
    }

    private static func lerp(_ lo: (Double, Double), _ hi: (Double, Double), _ a: Double) -> Double {
        let span = (hi.0 - lo.0 + 2 * .pi).truncatingRemainder(dividingBy: 2 * .pi)
        let u = span > 1e-6 ? min(1, (a - lo.0 + 2 * .pi).truncatingRemainder(dividingBy: 2 * .pi) / span) : 0
        return lo.1 + (hi.1 - lo.1) * u
    }

    private static func zAt(_ x: Double, _ y: Double, polar: [(Double, Double)]) -> Double? {
        let r = hypot(x, y) / radius(atan2(y, x), polar: polar)
        return r >= 1 ? nil : depth * pow(1 - r * r, 1 / 2.4)
    }

    private static func make(_ f: Bloub.Frame) -> WireMesh {
        let b = f.points, n = b.count / 2
        var cx = 0.0, cy = 0.0
        for i in 0..<n { cx += b[2 * i]; cy += b[2 * i + 1] }
        cx /= Double(n); cy /= Double(n)
        let polar = (0..<n).map { i -> (Double, Double) in
            let x = b[2 * i] - cx, y = b[2 * i + 1] - cy
            return (atan2(y, x), hypot(x, y))
        }.sorted { $0.0 < $1.0 }

        var lines: [[SIMD3<Double>]] = []
        let reach = 124.0
        for side in [-1.0, 1.0] {
            for q in stride(from: -reach + 6, through: reach, by: 20) {
                for down in [false, true] {
                    var run: [SIMD3<Double>] = []
                    for u in stride(from: -reach, through: reach, by: 3) {
                        let x = down ? q : u, y = down ? u : q
                        if let h = zAt(x, y, polar: polar) {
                            run.append(SIMD3(x, y, side * h))
                        } else if !run.isEmpty {
                            lines.append(run); run = []
                        }
                    }
                    if run.count > 1 { lines.append(run) }
                }
            }
        }
        let rim = (0..<n).map { SIMD3(b[2 * $0] - cx, b[2 * $0 + 1] - cy, 0) }
        let anchors = anchorAngles.map { deg -> SIMD3<Double> in
            let rad = deg * .pi / 180
            let rr = radius(rad, polar: polar) * 0.88
            let ax = cos(rad) * rr
            let ay = sin(rad) * rr
            let az = (zAt(ax, ay, polar: polar) ?? 0) * 0.92
            return SIMD3(ax, ay, az)
        }
        return WireMesh(lines: lines, rim: rim, anchors: anchors, center: (cx, cy), polar: polar)
    }
}
