import CoreText
import Observation
import SwiftUI
import UIKit

/// Material Symbols Rounded, bundled once as a font in `Web/fonts/` and drawn by name (its ligatures)
/// in SwiftUI and in the web view alike.
enum IconFont {
    static let name = "MaterialSymbolsRounded48pt-Regular"

    static func register() {
        guard let url = Bundle.main.url(forResource: "MaterialSymbolsRounded", withExtension: "ttf",
                                        subdirectory: "Web/fonts") else { return }
        CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
    }
}

/// The icon font's names: `Web/icon-names.json`, every icon in the font. `Sym` and the page's `sym()`
/// draw unknown names as `build`. Loaded off the main thread so cold launch never blocks the first frame.
@MainActor
@Observable
final class IconIndex {
    static let shared = IconIndex()
    static let didLoadNotification = Notification.Name("SwarmIconIndexDidLoad")

    /// Core UI icons known before `icon-names.json` finishes parsing, so toolbar glyphs never flash as `build`.
    private static let builtinIcons: Set<String> = [
        "menu", "info", "hive", "chat_bubble", "chevron_right", "chevron_left", "arrow_back",
        "open_in_new", "close", "search", "check", "content_copy", "image", "lightbulb", "build",
        "reply", "settings", "add", "edit", "delete", "push_pin", "archive", "folder", "more_horiz",
        "smart_toy", "psychology", "terminal", "code", "description", "bug_report", "tune",
        "forum", "group", "person", "schedule", "warning", "error", "refresh", "send", "stop", "mic",
        "attach_file", "photo_library", "visibility", "visibility_off",
        "unfold_more", "unfold_less", "keyboard_arrow_down", "keyboard_arrow_right", "arrow_upward",
        "language", "computer", "arrow_forward", "ios_share", "tabs",
        "lock", "keyboard", "touch_app", "aspect_ratio", "link_off", "open_in_full", "palette",
        "dock_to_left", "right_panel_open", "right_panel_close",
        "article", "compare", "play_arrow", "pause", "check_circle", "splitscreen", "auto_awesome",
        "skip_previous", "skip_next", "replay", "filter_list", "mic_off", "graphic_eq",
    ]

    private(set) var known: Set<String> = builtinIcons
    /// Pre-serialized `window.SWARM_ICONS = new Set([...]);` built on the background thread.
    @ObservationIgnored private(set) var webScript: String?

    private init() {
        let url = Bundle.main.url(forResource: "icon-names", withExtension: "json", subdirectory: "Web")
        Task.detached(priority: .userInitiated) {
            let data = url.flatMap { try? Data(contentsOf: $0) } ?? Data("[]".utf8)
            let names = (try? JSONSerialization.jsonObject(with: data) as? [String]) ?? []
            let script = "window.SWARM_ICONS = new Set(\(String(decoding: data, as: UTF8.self)));"
            await MainActor.run {
                if !names.isEmpty { IconIndex.shared.known = Set(names) }
                IconIndex.shared.webScript = script
                NotificationCenter.default.post(name: IconIndex.didLoadNotification, object: nil)
            }
        }
    }
}

@MainActor
enum Looks {
    /// A conversation: its hand picks, else drawn from a seed. A board agent's seed is its id, so it
    /// keeps its mark through restarts, a new engine or another parent; any other chat is round, its
    /// face and color from its conversation id.
    static func session(_ s: SessionSummary, agent: String? = nil) -> Look {
        Look(shape: Bloub.valid(shape: s.shape) ?? agent.map(Look.firstWorkerShape) ?? Bloub.round,
             face: Bloub.valid(face: s.face) ?? Look.autoFace(agent ?? s.id),
             hex: s.color ?? Look.autoColor(agent ?? s.id))
    }

    /// Every member's look, by name. Each part is the member's hand pick, else drawn from its name
    /// (its board id) and nothing else, so an agent looks the same in every group, under any parent and
    /// across restarts (the user, 2026-12-03). An Antigravity coordinator is round.
    /// A subagent takes its parent's look, hollow (`coordinator` is the lead's own, when known).
    static func members(_ all: [Member], coordinator: Look? = nil) -> [String: Look] {
        var out: [String: Look] = [:]
        for m in all where !m.isSubagent {
            out[m.name] = Look(shape: Bloub.valid(shape: m.shape) ?? (m.role == "coordinator" ? Bloub.round : Look.firstWorkerShape(m.name)),
                               face: Bloub.valid(face: m.face) ?? Look.autoFace(m.name),
                               hex: m.color ?? Look.autoColor(m.name))
        }
        for m in all where m.isSubagent {
            let lead = coordinator ?? m.parentConversation.flatMap { sessionLook($0) }
            var look = (m.parent == "coordinator" ? lead : m.parent.flatMap { out[$0] ?? last[$0] })
                ?? Look(hex: Look.autoColor(m.parent ?? m.name))
            look.hollow = true
            out[m.name] = look
        }
        last.merge(out) { $1 }
        return out
    }

    /// One member's look, for places that see one member alone.
    static func member(_ m: Member) -> Look { members([m])[m.name]! }

    private static var last: [String: Look] = [:]

    /// A conversation's own look by id (the app model's summaries), for a lead's subagents.
    static var sessionLook: (String) -> Look? = { _ in nil }
}


/// Native Apple radial activity indicator (`UIActivityIndicatorView`, rendered as macOS radial spokes
/// on Catalyst) with adaptive `.secondaryLabel` color so it stays legible in both light and dark
/// appearances without inheriting white selection tints or shrinking into an unreadable mini dot.
@MainActor
final class SpinnerContainerView: UIView {
    let indicator = UIActivityIndicatorView(style: .medium)

    override init(frame: CGRect) {
        super.init(frame: frame)
        isUserInteractionEnabled = false
        backgroundColor = .clear
        indicator.color = .secondaryLabel
        indicator.hidesWhenStopped = false
        indicator.startAnimating()
        addSubview(indicator)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError() }

    override func layoutSubviews() {
        super.layoutSubviews()
        indicator.center = CGPoint(x: bounds.midX, y: bounds.midY)
    }
}

struct NativeSpinner: UIViewRepresentable {
    @Environment(\.colorScheme) private var colorScheme
    var size: CGFloat = 15

    /// Resolved by UIKit against the view's own traits, so the spokes follow light and dark even
    /// when SwiftUI does not update the view (rows that are reused or redrawn without a diff).
    private static let tint = UIColor { traits in
        traits.userInterfaceStyle == .dark ? UIColor(white: 1, alpha: 0.72) : UIColor(white: 0, alpha: 0.56)
    }

    func makeUIView(context: Context) -> SpinnerContainerView {
        let view = SpinnerContainerView()
        view.indicator.color = Self.tint
        updateUIView(view, context: context)
        return view
    }

    func updateUIView(_ uiView: SpinnerContainerView, context: Context) {
        // A `.colorScheme` set on the SwiftUI side (a dark pane, say) reaches the UIKit view too.
        uiView.overrideUserInterfaceStyle = colorScheme == .dark ? .dark : .light
        let scale = size / 20
        uiView.indicator.transform = CGAffineTransform(scaleX: scale, y: scale)
        if !uiView.indicator.isAnimating { uiView.indicator.startAnimating() }
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView: SpinnerContainerView, context: Context) -> CGSize? {
        CGSize(width: size, height: size)
    }
}

/// Every agent's and conversation's mark: its bloub in its color (the user picked "shape by role",
/// 2026-11-28). Its eyes rest open, up and to the right; working, they look about; watching a
/// background task, they look down at it; speaking (reply text streaming in), the bloub turns into
/// three hopping dots. Waiting on the user it carries an orange dot; archived (stopped), it keeps its
/// normal idle look with a system-green checkmark badge at the top-right corner (the user, 2026-12-03).
struct AgentIcon: View {
    let look: Look
    var size: CGFloat = 24
    var state: AgentState? = nil
    /// Unread: a blue dot at the same spot; a question waiting on you (orange) wins.
    var unread = false
    /// A small spinner at the same spot while it works or speaks (after both dots). The badge is part
    /// of the mark everywhere it shows (the user, 2026-11-28); the page draws the same (`Bloub.svg`).
    var spinner = true
    var tier: Bloub.Tier = .flat

    var body: some View {
        let _ = Perf.count("body.AgentIcon")
        BloubMark(shape: look.shape, face: look.face,
                  color: look.color,
                  size: size, motion: motion,
                  key: "\(look.shape)/\(look.face)/\(look.hex)", hollow: look.hollow, tier: tier)
            .overlay(alignment: .topTrailing) {
                if state == .asking || unread {
                    Circle().fill(state == .asking ? Color.orange : Color.accentColor)
                        .frame(width: max(8, size * 0.32), height: max(8, size * 0.32))
                        .overlay(Circle().stroke(Color.paper, lineWidth: 2))
                        .offset(x: size * 0.06, y: -size * 0.06)
                } else if spinner, state == .working || state == .speaking {
                    let d = max(11, size * 0.5)
                    NativeSpinner(size: d - 2)
                        .frame(width: d, height: d)
                        .background(Color.paper, in: .circle)
                        .offset(x: size * 0.14, y: -size * 0.14)
                } else if state == .stopped {
                    let d = max(11, size * 0.5)
                    let g = d - 2
                    let ic = g * 0.72
                    Circle().fill(Color.green)
                        .frame(width: g, height: g)
                        .overlay {
                            Path { p in
                                p.move(to: CGPoint(x: ic * 2.6 / 12, y: ic * 6.2 / 12))
                                p.addLine(to: CGPoint(x: ic * 5.0 / 12, y: ic * 8.6 / 12))
                                p.addLine(to: CGPoint(x: ic * 9.5 / 12, y: ic * 3.6 / 12))
                            }
                            .stroke(Color.white, style: StrokeStyle(lineWidth: max(1.3, ic * 2.1 / 12), lineCap: .round, lineJoin: .round))
                            .frame(width: ic, height: ic)
                        }
                        .frame(width: d, height: d)
                        .background(Color.paper, in: .circle)
                        .offset(x: size * 0.14, y: -size * 0.14)
                }
            }
            .accessibilityHidden(true)
    }

    private var motion: Bloub.Motion {
        switch state {
        case .speaking: .speaking
        case .working: .working
        case .watching: .watching
        case .asking: .asking
        case .stopped: .stopped
        default: .still
        }
    }
}

