import SwiftUI

// An agent named on screen is one component everywhere (DESIGN.md "Agent span", the user picked B,
// 2026-12-03): its mark and name in a capsule of the tertiary fill, the name medium in the primary
// ink. The page draws the same capsule (`.member-ref` in Web/tokens.css). Only the size changes
// with the place; `design-lint.js` fails on a mark and name drawn in any other container.

/// A standalone agent span: a progress step's agents, the command center's target.
/// `size`: the name's font size (`Font.ui`); `height`: the capsule's. The mark and the padding
/// follow from the height so every span has the same proportions.
struct AgentSpan: View {
    let look: Look
    let name: String
    var size: CGFloat = 14
    var height: CGFloat = 30
    var state: AgentState? = nil
    var spinner = false

    var body: some View {
        let mark = (height * 0.68).rounded()
        HStack(spacing: (height * 0.2).rounded()) {
            AgentIcon(look: look, size: mark, state: state, spinner: spinner)
            Text(name)
                .font(.ui(size: size, weight: .medium))
                .foregroundStyle(Color.primary)
                .lineLimit(1)
        }
        .padding(.leading, ((height - mark) / 2).rounded())
        .padding(.trailing, (height * 0.36).rounded())
        .frame(height: height)
        .background(AgentSpan.fill, in: Capsule())
        .hitArea(Capsule())
    }

    static let fill = Color(.tertiarySystemFill)
}

/// Marks the runs of an inline agent span inside a `Text` (`AppModel.agentText`).
struct AgentSpanRun: TextAttribute {}

/// Draws the capsule behind every inline agent span of a `Text`: apply `.agentSpans()` to any
/// view that shows `model.agentText(...)`.
struct AgentSpanRenderer: TextRenderer {
    func draw(layout: Text.Layout, in ctx: inout GraphicsContext) {
        for line in layout {
            var span: CGRect?
            func flush() {
                guard let r = span else { return }
                let box = r.insetBy(dx: 0, dy: -1)
                ctx.fill(Capsule().path(in: box), with: .color(AgentSpan.fill))
                span = nil
            }
            for run in line {
                if run[AgentSpanRun.self] != nil {
                    let r = run.typographicBounds.rect
                    span = span.map { $0.union(r) } ?? r
                } else {
                    flush()
                }
            }
            flush()
            ctx.draw(line)
        }
    }
}

extension View {
    /// The capsules behind the agent spans of `model.agentText(...)` in this view.
    func agentSpans() -> some View { textRenderer(AgentSpanRenderer()) }
}

extension AppModel {
    /// `text` with every agent's @id as an inline agent span: its mark and name, one run that never
    /// breaks, in the capsule `.agentSpans()` draws. `size`: the text's font size as given to
    /// `Font.ui(size:)` (the mark takes the same scale).
    func agentText(_ text: String, size: CGFloat, all: Bool = false) -> Text {
        var out = Text(verbatim: "")
        let side = ui(size)
        for run in agentRuns(text, all: all) {
            if let a = run.agent {
                let mark = Text(Image(uiImage: AgentMarkImage.image(a.look, size: side))).baselineOffset(-side * 0.16)
                let name = Text(verbatim: AgentRef.unbroken(a.name))
                    .fontWeight(.medium)
                    .foregroundStyle(a.known ? Color.primary : Color.ink2)
                // A hair space before the mark and a narrow one after the name are the capsule's padding.
                let span = Text("\u{200A}\u{2060}\(mark)\u{2060}\u{00A0}\u{2060}\(name)\u{2060}\u{202F}\u{2060}\u{200A}")
                    .customAttribute(AgentSpanRun())
                out = Text("\(out)\(span)")
            } else {
                out = Text("\(out)\(Text(verbatim: run.text))")
            }
        }
        return out
    }
}
