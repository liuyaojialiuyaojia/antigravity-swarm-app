#!/usr/bin/env node
// Unit tests for apps/swarm/ios/scripts/design-lint.js.
// Verifies every guardrail catches regressions and stays quiet on valid shared components.
//
//   node apps/swarm/ios/scripts/design-lint-tests.js
"use strict";
const assert = require("assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { lint } = require("./design-lint.js");

function runFixture(files) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "design-lint-test-"));
  try {
    const swarmRoot = dir;
    const root = path.join(dir, "ios", "Swarm");
    const web = path.join(root, "Web");
    fs.mkdirSync(web, { recursive: true });
    for (const [rel, content] of Object.entries(files)) {
      const full = path.join(dir, rel);
      fs.mkdirSync(path.dirname(full), { recursive: true });
      fs.writeFileSync(full, content, "utf8");
    }
    return lint({ root, web, swarmRoot });
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

const cases = [
  {
    name: "blocks the Chats button as an SF Symbol",
    files: { "ios/Swarm/Bar.swift": "Button { nav.toggle() } label: { RoundIcon(symbol: \"bubble.left.and.bubble.right\") }\n" },
    expect: /use RoundIcon\(glyph:/,
  },
  {
    name: "allows the drawn bar glyphs",
    files: { "ios/Swarm/Bar.swift": "Button { nav.toggle() } label: { RoundIcon(glyph: .chats) }\nRoundIcon(symbol: \"chevron.left\")\n" },
    expectCount: 0,
  },
  {
    name: "blocks a drawer shadow drawn on the sliding page itself",
    files: { "ios/Swarm/Root.swift": "Detail()\n    .shadow(color: .black.opacity(0.18 * leftProgress), radius: 24)\n" },
    expect: /use \.depthShadow/,
  },
  {
    name: "blocks dimming the card that slides over the drawer",
    files: { "ios/Swarm/Root.swift": "Color.black.opacity(0.08 * leftProgress)\n    .hitArea(.rect)\n" },
    expect: /stays paper/,
  },
  {
    name: "allows the drawer depth tokens",
    files: { "ios/Swarm/Root.swift": "DrawerCard(radius: r).fill(Color.paper).depthShadow(edgeProgress, toward: .leading)\n" },
    expectCount: 0,
  },
  {
    name: "blocks restyling the agent span outside tokens.css",
    files: { "ios/Swarm/Web/app.css": ".turn-source .member-ref { background: none; padding: 0; }\n" },
    expect: /restyles the agent span/,
  },
  {
    name: "allows sizing the agent span in a place",
    files: { "ios/Swarm/Web/app.css": ".progress-named .member-ref { height: 26px; padding: 0 9px 0 4px; }\n.member-ref-icon { width: 18px; }\n" },
    expectCount: 0,
  },
  {
    name: "blocks a page drawing a mark and a name by hand",
    files: { "ios/Swarm/Web/channels.js": "const chip = (id, size) => `<span class=\"chip\">${mark(id, size)}${esc(nameOf(id))}</span>`;\n" },
    expect: /mark and name drawn by hand/,
  },
  {
    name: "blocks a native mark and name in a capsule of its own",
    files: { "ios/Swarm/Card.swift": "HStack {\n    AgentIcon(look: look, size: 20)\n    Text(name)\n}\n.background(Color(.tertiarySystemFill), in: Capsule())\n" },
    expect: /use AgentSpan/,
  },
  {
    name: "blocks agentText without its capsule renderer",
    files: { "ios/Swarm/Row.swift": "model.agentText(line, size: 13)\n    .font(.ui(size: 13))\n" },
    expect: /without \.agentSpans\(\)/,
  },
  {
    name: "allows agentText with agentSpans",
    files: { "ios/Swarm/Row.swift": "model.agentText(line, size: 13)\n    .font(.ui(size: 13))\n    .agentSpans()\n" },
    expectCount: 0,
  },
  {
    name: "blocks a second progress renderer outside progressRowHtml",
    files: {
      "ios/Swarm/PaneOverviewView.swift": "",
      "ios/Swarm/Web/app.css": "",
      "ios/Swarm/Web/pages.js": 'function stepHtml(s) { return `<span class="progress-title">${s}</span>`; }\n',
    },
    expect: /a second progress renderer/,
  },
  {
    name: "blocks duplicate CSS .spinner definition outside tokens.css",
    files: { "ios/Swarm/Web/pages.css": ".spinner { border: 2px solid #000; animation: foo 1s infinite; }\n" },
    expect: /custom \.spinner definition outside tokens\.css/,
  },
  {
    name: "allows .spinner offscreen pause override in app.css",
    files: { "ios/Swarm/Web/app.css": ".bloub-mark.bloub-offscreen .spinner { animation-play-state: paused; }\n" },
    expectCount: 0,
  },
  {
    name: "blocks CSS rotation @keyframes outside tokens.css",
    files: { "ios/Swarm/Web/pages.css": "@keyframes spin { to { transform: rotate(360deg); } }\n" },
    expect: /rotation @keyframes outside tokens\.css/,
  },
  {
    name: "blocks CSS border-ring spinner",
    files: { "ios/Swarm/Web/pages.css": ".loader { border-radius: 50%; border-top-color: var(--ink3); }\n" },
    expect: /hand-rolled CSS ring spinner/,
  },
  {
    name: "blocks inline SVG spoke spinner in JS",
    files: { "ios/Swarm/Web/app.js": 'const s = `<rect x="10" y="1" transform="rotate(45 12 12)"/>`;\n' },
    expect: /hand-drawn SVG spinner spokes/,
  },
  {
    name: "blocks UIActivityIndicatorView outside Icons.swift",
    files: { "ios/Swarm/OtherView.swift": "let x = UIActivityIndicatorView(style: .medium)\n" },
    expect: /UIActivityIndicatorView outside Icons\.swift/,
  },
  {
    name: "blocks Canvas spinner outside Bloub.swift and AgentScanCard.swift",
    files: { "ios/Swarm/PaneOverviewView.swift": "Canvas { g, size in }\n" },
    expect: /Canvas outside Bloub\.swift\/AgentScanCard\.swift/,
  },
  {
    name: "allows Canvas in Bloub.swift and AgentScanCard.swift",
    files: {
      "ios/Swarm/Bloub.swift": "Canvas { g, size in }\n",
      "ios/Swarm/AgentScanCard.swift": "Canvas { g, size in }\n",
    },
    expectCount: 0,
  },
  {
    // Swarm/Marks is compiled into the notification extension too; it is checked like the rest.
    name: "blocks mark code in a Swarm subfolder, allows it in Marks.swift",
    files: {
      "ios/Swarm/Marks/MessageSender.swift": "let c = IconPalette.auto[0]\n",
      "ios/Swarm/Marks/Marks.swift": "let c = IconPalette.auto[0]\nCanvas { g, size in }\n",
    },
    expectCount: 1,
    expect: /MessageSender\.swift.*makes an agent's mark/,
  },
  {
    // Marks follow the agent's id: a walk past teammates' colors repainted agents on a restart or a new parent.
    name: "blocks a palette walk where marks are decided",
    files: {
      "ios/Swarm/Icons.swift": "let first = IconPalette.start(m.name)\nlet hex = Look.autoColor(m.name)\n",
    },
    expectCount: 1,
    expect: /Icons\.swift.*picks a mark part here/,
  },
  {
    name: "blocks continuous Swift rotation animation",
    files: { "ios/Swarm/OtherView.swift": "Image(systemName: \"circle\").rotationEffect(.degrees(360)).animation(.linear.repeatForever(), value: a)\n" },
    expect: /continuous rotation animation/,
  },
  {
    name: "blocks avatar badge markup outside bloub.js",
    files: { "ios/Swarm/Web/app.js": 'const h = `<i class="bloub-done"></i>`;\n' },
    expect: /avatar badge markup outside bloub\.js/,
  },
  {
    name: "allows avatar badge markup inside bloub.js",
    files: { "ios/Swarm/Web/bloub.js": 'const h = `<i class="bloub-done"></i>`;\n' },
    expectCount: 0,
  },
  {
    name: "blocks centered .turn-source timestamps in app.css",
    files: { "ios/Swarm/Web/app.css": ".turn-source { display: flex; justify-content: center; }\n" },
    expect: /agent timestamps stay left-aligned/,
  },
  {
    name: "blocks clock time in centered .time-sep",
    files: { "ios/Swarm/Web/app.js": 'const s = `<div class="time-sep">${sourceClock(ts)}</div>`;\n' },
    expect: /centered \.time-sep holds day boundaries only/,
  },
  {
    name: "blocks middle dot and full-width pipe in UI strings",
    files: { "ios/Swarm/InfoView.swift": 'Text("Done · 3m")\n' },
    expect: /middle dot/,
  },
  {
    name: "blocks spaced vertical bar separator in UI Text",
    files: { "ios/Swarm/InfoView.swift": 'Text("Running | 3m")\n' },
    expect: /vertical bar separator/,
  },
  {
    name: "allows pipe inside non-UI task id",
    files: { "ios/Swarm/InfoView.swift": '.task(id: "\\(id)|\\(state)") { }\n' },
    expectCount: 0,
  },
  {
    name: "blocks instructional UI copy",
    files: { "ios/Swarm/InfoView.swift": 'Text("Tap to open details")\n' },
    expect: /instructional UI copy/,
  },
  {
    name: "blocks hardcoded machine name in Swift/TS/Python production code",
    files: {
      "ios/Swarm/API.swift": 'static let defaultNode = "work-macbook"\n',
      "runner/runner.py": 'DEFAULT_HOST = "prod-host"\n',
    },
    expectCount: 2,
    expect: /hardcoded machine name/,
  },
  {
    name: "allows machine name in comments and docstrings",
    files: {
      "ios/Swarm/API.swift": "// work-macbook historical note\n",
      "runner/runner.py": '"""Example: Run on dev-mac"""\n# prod-host note\n',
    },
    expectCount: 0,
  },
  {
    name: "blocks hardcoded agent id and non-empty board.post recipient",
    files: {
      "swarmd/src/hub.ts": 'this.board.post("agentix", "app-bugs", "bug", "body", ["lead-bot"]);\n',
    },
    expect: /hardcoded board\.post recipient/,
  },
  {
    name: "allows empty recipient list in app-bugs board.post",
    files: {
      "swarmd/src/hub.ts": 'this.board.post("agentix", "app-bugs", "bug", "body", []);\n',
    },
    expectCount: 0,
  },
  {
    name: "blocks per-conversation observed dict in AppModel.swift",
    files: {
      "ios/Swarm/AppModel.swift": "var details: [String: SessionDetail] = [:]\n",
    },
    expect: /use Keyed/,
  },
  {
    name: "allows @ObservationIgnored dict in AppModel.swift",
    files: {
      "ios/Swarm/AppModel.swift": "@ObservationIgnored var details: [String: SessionDetail] = [:]\n",
    },
    expectCount: 0,
  },
  {
    name: "blocks unguarded ToolbarItem(placement: .principal) on Mac Catalyst",
    files: {
      "ios/Swarm/PagesWeb.swift": "if !compact {\n    ToolbarItem(placement: .principal) { sections.fixedSize() }\n}\n",
    },
    expect: /ToolbarItem\(placement: \.principal\) without Mac Catalyst guard/,
  },
  {
    name: "blocks ToolbarItem(placement: .principal) inside Mac Catalyst branch",
    files: {
      "ios/Swarm/PagesWeb.swift": "#if targetEnvironment(macCatalyst)\nToolbarItem(placement: .principal) { sections }\n#endif\n",
    },
    expect: /ToolbarItem\(placement: \.principal\) without Mac Catalyst guard/,
  },
  {
    name: "allows ToolbarItem(placement: .principal) inside #if !targetEnvironment(macCatalyst)",
    files: {
      "ios/Swarm/PagesWeb.swift": "#if !targetEnvironment(macCatalyst)\nif !compact {\n    ToolbarItem(placement: .principal) { sections.fixedSize() }\n}\n#endif\n",
    },
    expectCount: 0,
  },
  {
    name: "allows ToolbarItem(placement: .principal) in #else branch of #if targetEnvironment(macCatalyst)",
    files: {
      "ios/Swarm/PagesWeb.swift": "#if targetEnvironment(macCatalyst)\nEmptyView()\n#else\nToolbarItem(placement: .principal) { sections }\n#endif\n",
    },
    expectCount: 0,
  },
  {
    name: "blocks an @id pattern that drifted from the one every reader uses",
    files: { "ios/Swarm/Web/app.js": "const AGENT_ID_RE = /(^|[^\\w@./&#-])(`?)@([A-Za-z][\\w-]*[A-Za-z0-9])\\2/g;\n" },
    expect: /@id pattern drifted/,
  },
  {
    name: "allows the shared @id pattern",
    files: { "ios/Swarm/Web/app.js": "const AGENT_ID_RE = /(^|[^A-Za-z0-9_@./&#-])(`?)@([A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)\\2/g;\nconst M = /@([A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?)/y;\n" },
    expectCount: 0,
  },
  {
    name: "blocks unconditional Overview progress group header",
    files: {
      "ios/Swarm/PaneOverviewView.swift":
        "private func progressBody(_ progress: WorkProgress) -> some View {\n    progressGroup(group)\n}\n" +
        "private func progressGroup(_ group: WorkProgress.Group) -> some View {\n    Text(group.title ?? \"\")\n    Text(\"\\(tally.done)/\\(tally.total)\")\n}\n" +
        "private func progressStepRow() -> some View { EmptyView() }\n",
    },
    expectCount: 2,
    expect: /single-group hides header/,
  },
  {
    name: "allows Overview progress group header gated by showsGroupHeaders",
    files: {
      "ios/Swarm/PaneOverviewView.swift":
        "private func progressBody(_ progress: WorkProgress) -> some View {\n    progressGroup(group, showHeader: progress.showsGroupHeaders)\n}\n" +
        "private func progressGroup(_ group: WorkProgress.Group, showHeader: Bool) -> some View {\n    if showHeader {\n        Text(group.title ?? \"\")\n        Text(\"\\(tally.done)/\\(tally.total)\")\n    }\n}\n" +
        "private func progressStepRow() -> some View { EmptyView() }\n",
    },
    expectCount: 0,
  },
];

for (const tc of cases) {
  const problems = runFixture(tc.files);
  if (tc.expectCount !== undefined) {
    assert.strictEqual(problems.length, tc.expectCount, `${tc.name}: expected ${tc.expectCount} problems, got ${problems.length}: ${problems.join(" | ")}`);
  } else {
    assert(problems.length > 0, `${tc.name}: expected lint failure, got 0 problems`);
  }
  if (tc.expect) {
    assert(problems.some((p) => tc.expect.test(p)), `${tc.name}: expected ${tc.expect}, got: ${problems.join(" | ")}`);
  }
}
console.log(`design-lint tests: ${cases.length} passed`);
