#!/usr/bin/env node
// Agentix design-token lint (DESIGN.md). Fails when a view or style sheet writes its own radius or
// animation instead of a token, or when the two token files drift apart.
//
//   node apps/swarm/ios/scripts/design-lint.js
//
// - Style sheets (Web/*.css except tokens.css): a border-radius is a var(), a calc() of one, 0,
//   50%, 999px, inherit or a hairline mark under 4px. A transition names a --t-* token.
// - Style sheets: a one-shot animation (not `infinite`) also takes a --t-* token.
// - Style sheets: a `position: fixed` box hangs from --vp-w / --vp-h (Web/viewport.js), never from
//   `right:`, `bottom:` or `inset:` (WebKit places fixed boxes by a viewport rect that lags a resize;
//   see the .composer-dock comment in app.css).
// - Loading spinners: one system style everywhere (DESIGN.md). Native uses `NativeSpinner` (Icons.swift)
//   or `ProgressView`; web uses `.spinner` from Web/tokens.css (no duplicate `.spinner` definitions,
//   no CSS ring spinners, no rotation `@keyframes` outside tokens.css, no SVG spoke spinners, no
//   `UIActivityIndicatorView` outside Icons.swift, no `Canvas` outside Bloub/AgentScanCard).
// - Avatar badges: rendered only by `AgentIcon` (Icons.swift) and `Bloub.svg` (Web/bloub.js).
// - Agent timestamps: stay left-aligned in `.turn-source`; centered `.time-sep` holds day headers only.
// - Dividers (DESIGN.md "Dividers"): no hairline vertical border between areas in a style sheet
//   (`border-left/right: <1px or a --hairline> solid`); areas are cards. A divider that does run the
//   window's full height carries `design-lint: allow (full height)`.
// - UI copy (AGENTS.md "UI copy"): no `·`, `｜`, `" … | … "` separators or instructional text ("Tap to…").
// - No hardcoded machine names, agent ids, or hardcoded `board.post` recipients in production code
//   across `ios/Swarm`, `swarmd/src` and `runner/*.py`.
// - Per-conversation state in `AppModel.swift` uses `Keyed` (Swarm/Keyed.swift), not observed dicts.
// - Swift (Swarm/*.swift except Theme.swift): no cornerRadius literal of 4 or more, no animation
//   curve with its own duration (use `Corner.*`, `Motion.*`), no Color(white:/red:) literal, no
//   hand-rolled glass or material (use `.glassControl`), no haptics.
// - Drawer depth (DESIGN.md): no shadow or black dim driven by a slide's progress outside Theme.swift
//   (`.depthShadow` behind the surface, `Depth.edge` on it).
// - Bar glyphs (DESIGN.md): the Chats and right-pane buttons are `RoundIcon(glyph:)`, never an SF Symbol.
// - Mac Catalyst toolbar `.principal` guard (DESIGN.md): `ToolbarItem(placement: .principal)` is
//   dropped by Mac Catalyst inside `NavigationSplitView`'s detail column; every `.principal` item
//   must sit inside `#if !targetEnvironment(macCatalyst)` (or the `#else` of `#if targetEnvironment(macCatalyst)`)
//   with an explicit Mac titlebar overlay or safeAreaInset fallback.
// - One mark per agent (DESIGN.md "Agent marks"): outside Icons.swift, AppModel.swift, IconPicker.swift and Marks.swift
//   no Swift file makes a mark itself (`Looks.session(`, `Looks.members(`, `Look(shape:/hex:`,
//   `IconPalette.auto/hash/start`); it asks `AppModel.look(of:)` or `looks(of:)`. No page script
//   carries the palette or hashes a name into a color: the app sends every mark.
// - Agents named in text (DESIGN.md "Agent marks"): text that can hold an agent's @id (a post, its
//   title, an activity line, a preview, a tool row's words) never reaches the screen raw. Native views
//   pass it through `model.agentText(...)` (or `agentNames` for a string-only place); pages through
//   `agentTextHtml` / Markdown, never `esc(...)` alone. Inline code stays literal (no chip inside).
// - One agent span (DESIGN.md "Agent span"): no style sheet restyles `.member-ref` outside tokens.css
//   (size only), no page draws a mark and a name without agentChipHtml, no Swift view puts an
//   AgentIcon and a name in a capsule of its own (use AgentSpan), and every `model.agentText` view
//   has `.agentSpans()`.
// - tokens.css and Theme.swift agree on every radius, duration and the side margin.
// A line that must keep a literal says why with `design-lint: allow (reason)`.
const fs = require("fs"), path = require("path");

function lint(opts = {}) {
const root = opts.root || path.resolve(__dirname, "../Swarm");
const web = opts.web || path.join(root, "Web");
const swarmRoot = opts.swarmRoot !== undefined ? opts.swarmRoot : path.resolve(root, "../..");
const problems = [];
const report = (file, n, line, why) => {
  const rel = swarmRoot && file.startsWith(swarmRoot) ? path.relative(swarmRoot, file) : path.relative(root, file);
  problems.push(`${rel}:${n}: ${why}\n    ${line.trim()}`);
};

const readLines = (file) => fs.readFileSync(file, "utf8").split("\n");
const isCommentLine = (line, lang) => {
  const t = line.trim();
  if (!t) return true;
  if (lang === "py") return t.startsWith("#");
  return t.startsWith("//") || t.startsWith("/*") || t.startsWith("*");
};

// Strip comments for line-level code checks while preserving string contents.
const stripInlineComment = (line, lang) => {
  if (lang === "py") return line.replace(/(^|\s)#.*$/, "");
  return line.replace(/(^|[^:\\])\/\/.*$/, "$1");
};

const checkNoHardcoded = (file, lang) => {
  const HARDCODED_MACHINES = /\b(?:work-macbook|prod-host|dev-mac|lab-workstation)\b/;
  const HARDCODED_AGENTS = /\b(?:lead-bot|example-agent|announcements)\b/;
  let inPyDoc = false;
  let pyDocDelim = "";
  let inBlockComment = false;
  readLines(file).forEach((line, i) => {
    const trimmed = line.trim();
    if (lang === "py") {
      if (inPyDoc) {
        if (trimmed.includes(pyDocDelim)) inPyDoc = false;
        return;
      }
      const docStart = /^(?:[rRuUbBfF]{0,2})("""|''')/.exec(trimmed);
      if (docStart) {
        const delim = docStart[1];
        const rest = trimmed.slice(docStart[0].length);
        if (!rest.includes(delim)) { inPyDoc = true; pyDocDelim = delim; }
        return;
      }
    } else {
      if (inBlockComment) {
        if (trimmed.includes("*/")) inBlockComment = false;
        return;
      }
      if (trimmed.startsWith("/*") && !trimmed.includes("*/")) {
        inBlockComment = true;
        return;
      }
    }
    if (line.includes("design-lint: allow") || isCommentLine(line, lang)) return;
    const code = stripInlineComment(line, lang);
    const mm = HARDCODED_MACHINES.exec(code);
    if (mm) report(file, i + 1, line, `hardcoded machine name \`${mm[0]}\`: read machine identity dynamically (/v1/meta or ~/.config/agentix/machine)`);
    const am = HARDCODED_AGENTS.exec(code);
    if (am) report(file, i + 1, line, `hardcoded agent id \`${am[0]}\`: never couple app or backend code to a specific agent`);
    if (lang === "ts") {
      const bp = /board\.post\([^)]*\[\s*["'`][^"'`]+["'`]/.exec(code);
      if (bp) report(file, i + 1, line, "hardcoded board.post recipient: pass [] for channel watchers or resolve dynamically");
    }
  });
};

const checkUiCopy = (file, lang) => {
  const INSTR = /(?:\b(?:Hover\s+to|Click\s+to|Tap\s+to)\b|Hover\s*查看|点击查看|悬停查看|长按查看)/i;
  let inBlockComment = false;
  readLines(file).forEach((line, i) => {
    const trimmed = line.trim();
    if (inBlockComment) {
      if (trimmed.includes("*/")) inBlockComment = false;
      return;
    }
    if (trimmed.startsWith("/*") && !trimmed.includes("*/")) {
      inBlockComment = true;
      return;
    }
    if (line.includes("design-lint: allow") || isCommentLine(line, lang)) return;
    const code = stripInlineComment(line, lang);
    const strings = [...code.matchAll(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`/g)].map((m) => m[0]);
    for (const s of strings) {
      if (/[·｜]/.test(s)) {
        report(file, i + 1, line, "middle dot (·) or full-width pipe (｜) in UI copy: use \"/\" for alternatives, separate lines/labels, or plain prose (AGENTS.md \"UI copy\")");
        break;
      }
      if (INSTR.test(s)) {
        report(file, i + 1, line, "instructional UI copy: interactions should be self-evident without \"Hover/Tap/Click to…\" hints (AGENTS.md \"UI copy\")");
        break;
      }
    }
    if (lang === "swift") {
      if (/\b(?:Text|Label|Button)\(\s*"[^"]* \| [^"]*"/.test(code)) {
        report(file, i + 1, line, "vertical bar separator ( | ) in UI copy: use separate lines/labels or plain prose (AGENTS.md \"UI copy\")");
      }
    } else if (lang === "js") {
      if (/>[^<`"'{}]* \| [^<`"'{}]*</.test(code)) {
        report(file, i + 1, line, "vertical bar separator ( | ) in HTML UI copy: use separate lines/labels or plain prose (AGENTS.md \"UI copy\")");
      }
    }
  });
};

const cssFiles = fs.existsSync(web) ? fs.readdirSync(web).filter((f) => f.endsWith(".css")) : [];
const jsFiles = fs.existsSync(web) ? fs.readdirSync(web).filter((f) => f.endsWith(".js")) : [];
// Swarm/ and its folders (Marks/ is compiled into the notification extension too), as paths under root.
const swiftFiles = fs.existsSync(root)
  ? fs.readdirSync(root, { recursive: true }).filter((f) => f.endsWith(".swift") && !f.startsWith("Web"))
  : [];

for (const name of cssFiles.filter((f) => f !== "tokens.css")) {
  const file = path.join(web, name);
  const text = fs.readFileSync(file, "utf8");
  text.split("\n").forEach((line, i) => {
    if (line.includes("design-lint: allow")) return;
    for (const m of line.matchAll(/border(?:-(?:top|bottom)-(?:left|right))?-radius:\s*([^;}]+)/g)) {
      if (/var\(--/.test(m[1])) continue;
      const bad = m[1].trim().split(/\s+/).filter((v) => {
        if (/^(0|50%|999px|inherit|initial)$/.test(v)) return false;
        const px = /^([\d.]+)px$/.exec(v);
        return !(px && +px[1] < 4);
      });
      if (bad.length) report(file, i + 1, line, `radius ${bad.join(" ")}: use a --r-* token from tokens.css`);
    }
    if (/border-(?:left|right|inline-start|inline-end)\s*:\s*(?:var\(--hairline[^)]*\)|0?\.5px|1px)\s+solid/.test(line))
      report(file, i + 1, line, "a vertical divider between areas: make the area a card (DESIGN.md \"Dividers\"), or run the line the window's full height and mark it `design-lint: allow (full height)`");
    const t = /(transition|animation)[a-z-]*:\s*([^;}]+)/.exec(line);
    if (t && !/infinite/.test(t[2]) && /(^|[\s,(])[\d.]*[1-9][\d.]*m?s\b/.test(t[2].replace(/var\([^)]*\)/g, "")))
      report(file, i + 1, line, `${t[1]} duration: use --t-quick, --t-standard or --t-slow`);
  });

  // System spinner only: no rotation @keyframes, CSS border-ring spinners, or redefined .spinner outside tokens.css.
  for (const m of text.matchAll(/@keyframes\s+([\w-]+)\s*\{([\s\S]*?\})\s*\}/g)) {
    if (m[0].includes("design-lint: allow")) continue;
    if (/rotate\s*\(/i.test(m[2])) {
      const n = text.slice(0, m.index).split("\n").length;
      report(file, n, `@keyframes ${m[1]}`, "rotation @keyframes outside tokens.css: use the shared .spinner from Web/tokens.css");
    }
  }
  for (const m of text.matchAll(/([^{}@]+)\{([^{}]*)\}/g)) {
    const sel = m[1].trim(), body = m[2];
    if (body.includes("design-lint: allow")) continue;
    const n = text.slice(0, m.index).split("\n").length;
    if (/\.spinner\b/.test(sel) && /(?:^|[;\s])(?:-webkit-mask|mask|border-top-color|border|animation)\s*:/.test(body)) {
      report(file, n, `${sel.split("\n").pop()} { … }`, "custom .spinner definition outside tokens.css: share .spinner from Web/tokens.css (override only size/--spin-color/animation-play-state)");
    }
    if (/border-radius:\s*50%/.test(body) && /border-(?:top|right|bottom|left)-color\s*:/.test(body)) {
      report(file, n, `${sel.split("\n").pop()} { … }`, "hand-rolled CSS ring spinner: use <span class=\"spinner\"> from Web/tokens.css");
    }
    if (name === "app.css" && /(?:^|,)\s*\.turn-source(?:\.turn-time)?\s*$/.test(sel) && /(?:justify-content|text-align)\s*:\s*center\b/.test(body)) {
      report(file, n, `${sel.split("\n").pop()} { … }`, "agent timestamps stay left-aligned in .turn-source (only day headers use centered .time-sep)");
    }
  }
}

// Fixed boxes: no `right:` / `bottom:` / `inset:` (see the .composer-dock comment in app.css).
for (const name of cssFiles) {
  const file = path.join(web, name);
  const text = fs.readFileSync(file, "utf8");
  for (const m of text.matchAll(/([^{}]*)\{([^{}]*)\}/g)) {
    const body = m[2];
    if (!/position:\s*fixed/.test(body) || body.includes("design-lint: allow")) continue;
    const bad = /(?:^|[;\s{])(right|bottom|inset):/.exec(body);
    if (bad) {
      const n = text.slice(0, m.index + m[0].indexOf(bad[0])).split("\n").length;
      report(file, n, `${m[1].trim().split("\n").pop()} { ${bad[1]}: … }`, `fixed box with \`${bad[1]}:\`: place it with top: calc(var(--vp-h) - <its height>), width: var(--vp-w) (WebKit's fixed viewport lags a resize)`);
    }
    const below = /top:\s*var\(--vp-h/.exec(body);
    if (below) {
      const n = text.slice(0, m.index + m[0].indexOf(below[0])).split("\n").length;
      report(file, n, `${m[1].trim().split("\n").pop()} { top: var(--vp-h) }`, "fixed box laid out below the screen and moved up: WebKit cuts its Liquid Glass off at the bottom safe area; use top: calc(var(--vp-h) - <its height>)");
    }
  }
}

const CANVAS_OWNERS = new Set(["Bloub.swift", "Marks.swift", "AgentScanCard.swift"]);
for (const name of swiftFiles) {
  const file = path.join(root, name);
  const text = fs.readFileSync(file, "utf8");
  const lines = text.split("\n");
  if (path.basename(name) !== "Theme.swift") {
    lines.forEach((line, i) => {
      if (line.includes("design-lint: allow") || /^\s*\/\//.test(line)) return;
      for (const m of line.matchAll(/cornerRadius:\s*([\d.]+)\b/g))
        if (+m[1] >= 4) report(file, i + 1, line, `cornerRadius ${m[1]}: use Corner.*`);
      if (/\.(easeOut|easeIn|easeInOut|snappy|smooth|bouncy|spring|interactiveSpring)\((duration|response):\s*[\d.]*[1-9]/.test(line))
        report(file, i + 1, line, "animation with its own timing: use Motion.*");
      if (/\bColor\((white|red|hue):\s*[\d.]/.test(line))
        report(file, i + 1, line, "color literal: use a system color or a named Color in Theme.swift");
      if (/\.glassEffect\(|\.(ultraThin|thin|regular|thick|ultraThick)Material\b/.test(line))
        report(file, i + 1, line, "hand-rolled glass or material: use .glassControl(shape) (or RoundIcon)");
      if (/FeedbackGenerator|\.sensoryFeedback\(/.test(line))
        report(file, i + 1, line, "haptics: Agentix presses have none (DESIGN.md)");
      if (/\.shadow\([^)]*[pP]rogress/.test(line))
        report(file, i + 1, line, "shadow that follows a slide: use .depthShadow on a plain shape behind the surface (DESIGN.md \"Drawer depth\")");
      if (/RoundIcon\(symbol:\s*"(bubble\.left\.and\.bubble\.right|square\.grid\.2x2|sidebar\.(left|right)|line\.(2|3)\.horizontal)"/.test(line))
        report(file, i + 1, line, "Chats or right-pane button as an SF Symbol: use RoundIcon(glyph: .chats / .pane) (DESIGN.md \"Bar glyphs\")");
      if (/Color\.black\.opacity\([^)]*[pP]rogress/.test(line))
        report(file, i + 1, line, "dimming a surface as it slides: the card on top stays paper, its edge is Depth.edge (DESIGN.md \"Drawer depth\")");
    });
  }
  if (path.basename(name) !== "Icons.swift") {
    lines.forEach((line, i) => {
      if (line.includes("design-lint: allow") || /^\s*\/\//.test(line)) return;
      if (/\bUIActivityIndicatorView\b/.test(line))
        report(file, i + 1, line, "UIActivityIndicatorView outside Icons.swift: use NativeSpinner(size:) or ProgressView()");
      if (!CANVAS_OWNERS.has(path.basename(name)) && /\bCanvas\s*(?:\(|\{)/.test(line))
        report(file, i + 1, line, "Canvas outside Bloub.swift/AgentScanCard.swift: never hand-draw spinners or avatar badges; use NativeSpinner, ProgressView or AgentIcon");
    });
  }
  if (/\.rotationEffect\(/.test(text) && /\.repeatForever\(/.test(text) && !text.includes("design-lint: allow")) {
    const idx = lines.findIndex((l) => /\.repeatForever\(/.test(l));
    report(file, idx + 1, lines[idx] || "", "continuous rotation animation: use NativeSpinner(size:) or ProgressView() for loading indicators");
  }
  if (path.basename(name) === "AppModel.swift") {
    lines.forEach((line, i) => {
      if (line.includes("design-lint: allow") || /^\s*\/\//.test(line) || line.includes("@ObservationIgnored")) return;
      if (/\bvar\s+\w+\s*:\s*\[\s*String\s*:\s*(?:SessionDetail|SwarmDetail|AgentState)\b/.test(line))
        report(file, i + 1, line, "per-conversation observed dictionary wakes every row on every event: use Keyed (Swarm/Keyed.swift)");
    });
  }
  // Mac Catalyst drops ToolbarItem(placement: .principal) inside NavigationSplitView's detail column.
  // Require every `.principal` item to be explicitly excluded on Mac Catalyst so Mac provides its own
  // titlebar overlay (`.macTitlebarInteractive()`) or safeAreaInset control.
  {
    const stack = [];
    lines.forEach((line, i) => {
      const t = line.trim();
      const ifm = /^#if\s+(.+)$/.exec(t);
      if (ifm) {
        const cond = ifm[1];
        const excludesMac = /!\s*targetEnvironment\(\s*macCatalyst\s*\)/.test(cond);
        const isMacOnly = /^\s*targetEnvironment\(\s*macCatalyst\s*\)\s*$/.test(cond);
        stack.push({ excludesMac, macHandled: isMacOnly });
        return;
      }
      const elifm = /^#elseif\s+(.+)$/.exec(t);
      if (elifm && stack.length) {
        const prev = stack[stack.length - 1];
        const cond = elifm[1];
        const excludesMac = prev.macHandled || /!\s*targetEnvironment\(\s*macCatalyst\s*\)/.test(cond);
        const isMacOnly = /^\s*targetEnvironment\(\s*macCatalyst\s*\)\s*$/.test(cond);
        stack[stack.length - 1] = { excludesMac, macHandled: prev.macHandled || isMacOnly };
        return;
      }
      if (/^#else\b/.test(t) && stack.length) {
        const prev = stack[stack.length - 1];
        stack[stack.length - 1] = { excludesMac: prev.macHandled, macHandled: prev.macHandled };
        return;
      }
      if (/^#endif\b/.test(t)) {
        stack.pop();
        return;
      }
      if (line.includes("design-lint: allow") || isCommentLine(line, "swift")) return;
      const code = stripInlineComment(line, "swift");
      const hasPrincipal =
        /\bToolbarItem(?:Group)?\s*\([^)]*placement:\s*\.principal\b/.test(code) ||
        (/\bplacement:\s*\.principal\b/.test(code) &&
          /\bToolbarItem(?:Group)?\s*\(/.test(lines.slice(Math.max(0, i - 2), i + 1).join(" ")));
      if (hasPrincipal && !stack.some((f) => f.excludesMac)) {
        report(
          file,
          i + 1,
          line,
          "ToolbarItem(placement: .principal) without Mac Catalyst guard: Mac Catalyst drops .principal items inside NavigationSplitView; wrap in #if !targetEnvironment(macCatalyst) and provide a Mac titlebar overlay or safeAreaInset fallback (DESIGN.md)"
        );
      }
    });
  }
  checkUiCopy(file, "swift");
  checkNoHardcoded(file, "swift");
}

// One mark per agent: only AppModel.look(of:) / looks(of:) decide an agent's mark.
// Marks.swift holds the palette and the automatic picks both of them use (and a pushed message's mark).
const MARK_OWNERS = new Set(["Icons.swift", "AppModel.swift", "IconPicker.swift", "Marks.swift"]);
for (const name of swiftFiles.filter((f) => !MARK_OWNERS.has(path.basename(f)))) {
  const file = path.join(root, name);
  readLines(file).forEach((line, i) => {
    if (line.includes("design-lint: allow") || /^\s*\/\//.test(line)) return;
    const m = /Looks\.(?:session|members)\(|\bLook\((?:shape|hex|face):|IconPalette\.(?:auto|hash|start)\b/.exec(line);
    if (m) report(file, i + 1, line, `\`${m[0]}\` makes an agent's mark here: use model.look(of: conversationID) or model.looks(of: swarm)`);
  });
}
// An agent's automatic mark is drawn from its id alone (the user, 2026-12-03), through Look.autoColor /
// autoFace / firstWorkerShape in Marks.swift. Where marks are decided, nothing hashes on its own or
// walks the palette past teammates: that made a mark change with a restart or a new parent.
for (const name of swiftFiles.filter((f) => ["Icons.swift", "AppModel.swift"].includes(path.basename(f)))) {
  const file = path.join(root, name);
  readLines(file).forEach((line, i) => {
    if (line.includes("design-lint: allow") || /^\s*\/\//.test(line)) return;
    const m = /IconPalette\.(?:auto|hash|start)\b|Bloub\.workerShapes\b|\bm\.autoColor\b/.exec(line);
    if (m) report(file, i + 1, line, `\`${m[0]}\` picks a mark part here: an automatic part comes from Look.autoColor/autoFace/firstWorkerShape of the agent's id`);
  });
}
for (const name of jsFiles) {
  const file = path.join(web, name);
  readLines(file).forEach((line, i) => {
    if (line.includes("design-lint: allow") || /^\s*\/\//.test(line)) return;
    if (name !== "bloub-data.js") {
      const m = /metroColor|IconPalette|#E63329|#ED70A6|#0099D4/i.exec(line);
      if (m) report(file, i + 1, line, `\`${m[0]}\`: the page never makes an agent's mark; draw the shape/face/color the app sent (members, agentLooks)`);
    }
    if (/<(?:rect|line)\b[^>]*transform="rotate\(/.test(line)) {
      report(file, i + 1, line, "hand-drawn SVG spinner spokes: use <span class=\"spinner\"> from Web/tokens.css");
    }
    if (name !== "bloub.js" && /class="[^"]*\bbloub-(?:spin|ask|done|done-dot|badge)\b/.test(line)) {
      report(file, i + 1, line, "avatar badge markup outside bloub.js: render via Bloub.svg(...) in Web/bloub.js");
    }
    if (name === "app.js" && /class="time-sep"/.test(line) && /\b(?:sourceClock|formatClock|formatTime)\b/.test(line)) {
      report(file, i + 1, line, "centered .time-sep holds day boundaries only; agent clock times belong in left-aligned .turn-source");
    }
  });
  checkUiCopy(file, "js");
  checkNoHardcoded(file, "js");
}

// Agents named in text: no raw @id path. A Text of a post, an activity, a preview or a tool row's
// words goes through model.agentText; a page escapes such text with agentTextHtml, not esc.
{
  const swiftRaw = /\bText\(\s*(?:verbatim:\s*)?(?:plain\()?\s*(?:\w+\.)?(activity|doing|lastPost[\w.]*|post\.(?:text|title)|preview|statusLine\([^)]*\))\b/;
  for (const name of swiftFiles) {
    const file = path.join(root, name);
    readLines(file).forEach((line, i) => {
      if (line.includes("design-lint: allow")) return;
      const m = swiftRaw.exec(line);
      if (m) report(file, i + 1, line, `\`${m[0]}\` shows text that can hold an agent's @id raw: use model.agentText(text, size:) (mark and name)`);
    });
  }
  const webRaw = /\besc\(\s*(act|detail|line|title|s\.preview|post\.(?:text|title)|p\.(?:text|title)|t\.detail|text)\s*\)/;
  for (const name of ["app.js", "board.js"].filter((n) => jsFiles.includes(n))) {
    const file = path.join(web, name);
    readLines(file).forEach((line, i) => {
      if (line.includes("design-lint: allow")) return;
      const m = webRaw.exec(line);
      if (m) report(file, i + 1, line, `\`${m[0]}\` escapes text that can hold an agent's @id: use agentTextHtml(...) so the agent shows as its chip`);
    });
  }
  const appPath = path.join(web, "app.js");
  if (fs.existsSync(appPath)) {
    const app = fs.readFileSync(appPath, "utf8");
    if (/SwarmMarkdown\.inlineCode\s*=/.test(app))
      problems.push("Web/app.js: SwarmMarkdown.inlineCode is set: inline code stays literal, never a chip (an agent quotes an id there on purpose)");
  }

  // One @id pattern everywhere it is read. An agent's id is what swarmd makes of its name (letters, digits
  // and hyphens), so it may start with a digit or be one character; the characters that make an @id
  // something else are spelled out in ASCII, because ICU counts the Chinese character before a mention as a
  // word character and `\w` left 回帖@parser unresolved in Swift (app-bugs#114).
  const ID = "[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?";
  const NOT_BEFORE = "A-Za-z0-9_@./&#-";
  for (const [name, dir, reads, wanted] of [
    ["Web/app.js", web, "AGENT_ID_RE", [`/(^|[^${NOT_BEFORE}])(\`?)@(${ID})\\2/g`, `/@(${ID})/y`]],
    ["Web/markdown.js", web, "api.mention", [`/(^|[^${NOT_BEFORE}])@(${ID})/g`, `/^@(${ID})$/`]],
    ["AppModel.swift", root, "agentIDPattern", [`(?<![${NOT_BEFORE}])(\`?)@(${ID})\\1`]],
  ]) {
    const file = path.join(dir, name.replace("Web/", ""));
    if (!fs.existsSync(file)) continue;
    const body = fs.readFileSync(file, "utf8");
    if (!body.includes(reads)) continue;  // not the file that reads @ids (a lint fixture)
    for (const want of wanted)
      if (!body.includes(want)) problems.push(`${name}: the @id pattern drifted; every reader uses ${want}`);
  }
}

// Channels page (DESIGN.md "Channels page"): what the user settled on the prototype stays. The diagram's
// shapes carry no transition (hundreds of fading SVG shapes made the page stutter), the posts use
// content-visibility, the channel list ranks by recent posts and shows no times, and lanes never
// scroll up or down.
{
  const js = path.join(web, "channels.js"), css = path.join(web, "channels.css");
  if (fs.existsSync(js) && fs.existsSync(css)) {
    const j = fs.readFileSync(js, "utf8"), c = fs.readFileSync(css, "utf8");
    if (/#seqsvg[^{]*\{[^}]*transition/.test(c)) problems.push("Web/channels.css: a transition on the sequence diagram's shapes: they repaint the whole diagram (DESIGN.md \"Channels page\", Performance)");
    if (!/\.post\s*\{[^}]*content-visibility:\s*auto/.test(c)) problems.push("Web/channels.css: .post lost content-visibility: auto (thousands of posts stall the page)");
    if (!/#seqscroll\s*\{[^}]*overflow-y:\s*hidden/.test(c)) problems.push("Web/channels.css: the diagram's lanes scroll up and down again; the user wanted them fixed (16:20)");
    if (!/const bySize = [^\n]*recentOf/.test(j)) problems.push("Web/channels.js: the channel list no longer ranks by recent posts (the user, 16:16 and 16:34)");
  }
}

// One agent span (DESIGN.md "Agent span"): every agent named on screen is the capsule of
// tokens.css `.member-ref` (pages, through agentChipHtml) or `AgentSpan` / `.agentSpans()` (native).
// A place may size it, never restyle it, and nothing draws an agent's mark and name on its own.
{
  const LOOK = /^\s*(?:background(?:-color)?|border(?:-radius)?|box-shadow|color|font-weight)\s*:/;
  for (const name of cssFiles.filter((f) => f !== "tokens.css")) {
    const file = path.join(web, name);
    const text = fs.readFileSync(file, "utf8");
    for (const m of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!/\.member-ref(?![\w-])/.test(m[1])) continue;
      const at = text.slice(0, m.index + m[1].length).split("\n").length;
      for (const decl of m[2].split(";")) {
        if (LOOK.test(decl) && !decl.includes("design-lint: allow"))
          report(file, at, `${m[1].trim()} { ${decl.trim()} }`, "restyles the agent span: a place may change its size, never its shape, fill, weight or ink (tokens.css .member-ref)");
      }
    }
  }
  // A page building an agent's mark and its name side by side outside agentChipHtml.
  const markCall = /(?:Bloub\.svg\(|memberMarkHtml\(|cloneHtml\(|\bmark\(\w+, \w+\))/;
  for (const name of jsFiles) {
    const file = path.join(web, name);
    let owner = "";
    readLines(file).forEach((line, i) => {
      const fn = /^\s*function (\w+)\(/.exec(line);
      if (fn) owner = fn[1];
      if (line.includes("design-lint: allow") || owner === "agentChipHtml") return;
      if (markCall.test(line) && /\$\{esc\([^)]*(?:label|name|nameOf)/i.test(line) && !/member-ref/.test(line))
        report(file, i + 1, line, "an agent's mark and name drawn by hand: use agentChipHtml (the agent span, DESIGN.md \"Agent span\")");
    });
  }
  for (const name of swiftFiles.filter((f) => !f.endsWith("AgentSpan.swift"))) {
    const file = path.join(root, name);
    const lines = readLines(file);
    lines.forEach((line, i) => {
      if (line.includes("design-lint: allow")) return;
      // A mark with a name beside it in a capsule or a rounded box of its own.
      if (/\bAgentIcon\(/.test(line)) {
        const near = lines.slice(i, i + 9).join("\n");
        if (/\bText\(/.test(near) && /in: (?:Capsule\(\)|RoundedRectangle|\.capsule)/.test(near))
          report(file, i + 1, line, "an agent's mark and name in a container of its own: use AgentSpan (DESIGN.md \"Agent span\")");
      }
      // Inline spans need the renderer that draws their capsule.
      if (/model\.agentText\(/.test(line) && !/agentSpans\(\)/.test(lines.slice(i, i + 8).join("\n")))
        report(file, i + 1, line, "model.agentText without .agentSpans(): the agents in it show without their capsule");
    });
  }
}

// Hardcoded machine / agent / recipient coupling in swarmd and runner production code.
if (swarmRoot) {
  const swarmdSrc = path.join(swarmRoot, "swarmd", "src");
  if (fs.existsSync(swarmdSrc)) {
    for (const name of fs.readdirSync(swarmdSrc).filter((f) => f.endsWith(".ts"))) {
      checkNoHardcoded(path.join(swarmdSrc, name), "ts");
    }
  }
  const runnerDir = path.join(swarmRoot, "runner");
  if (fs.existsSync(runnerDir)) {
    for (const name of fs.readdirSync(runnerDir).filter((f) => f.endsWith(".py") && !f.startsWith("test_"))) {
      checkNoHardcoded(path.join(runnerDir, name), "py");
    }
  }
}

// Token parity between tokens.css and Theme.swift.
const tokensPath = path.join(web, "tokens.css");
const themePath = path.join(root, "Theme.swift");
if (fs.existsSync(tokensPath) && fs.existsSync(themePath)) {
  const css = fs.readFileSync(tokensPath, "utf8");
  const swift = fs.readFileSync(themePath, "utf8");
  const cssVar = (n) => { const m = new RegExp(`--${n}:\\s*([\\d.]+)(px|s)`).exec(css); return m && +m[1]; };
  const swiftLet = (re) => { const m = re.exec(swift); return m && +m[1]; };
  for (const k of ["card", "block", "tile", "row", "mark"]) {
    const a = cssVar(`r-${k}`), b = swiftLet(new RegExp(`static let ${k}: CGFloat = ([\\d.]+)`));
    if (a !== b) problems.push(`tokens: --r-${k} is ${a}, Corner.${k} is ${b}`);
  }
  for (const [k, n] of [["quick", "quick"], ["standard", "standard"], ["slow", "slow"], ["leave", "leave"], ["arrive", "arrive"]]) {
    const a = cssVar(`t-${k}`), b = swiftLet(new RegExp(`static let ${n} = Animation\\.\\w+\\(duration: ([\\d.]+)`));
    if (a !== b) problems.push(`tokens: --t-${k} is ${a}s, Motion.${n} is ${b}s`);
  }
  for (const k of ["leave", "arrive", "wait"]) {
    const a = cssVar(`t-${k}`), b = swiftLet(new RegExp(`static let ${k}${k === "wait" ? "" : "Time"}: TimeInterval = ([\\d.]+)`));
    if (a !== b) problems.push(`tokens: --t-${k} is ${a}s, Motion.${k}${k === "wait" ? "" : "Time"} is ${b}s`);
  }
  {
    const a = cssVar("pad-x"), b = swiftLet(/static let side: CGFloat = ([\d.]+)/);
    if (a !== b) problems.push(`tokens: --pad-x is ${a}, Space.side is ${b}`);
  }
  {
    const a = cssVar("edge-swipe"), b = swiftLet(/static let edgeSwipe: CGFloat = ([\d.]+)/);
    if (a !== b) problems.push(`tokens: --edge-swipe is ${a}, Space.edgeSwipe is ${b}`);
  }
}

// One progress step (DESIGN.md "Progress"): the conversation's progress rows (app.js
// progressRowHtml, the --step-* sizes in app.css) draw a step as the Overview does
// (PaneOverviewView.swift stepLine): the same mark, type and capsules (type at 0.8 on the Mac, like
// Font.ui), and only progressRowHtml draws a step. Line heights differ on purpose: the conversation's
// is a tool line's (--live-row), the Overview's its own StepRow.
{
  const appCss = path.join(web, "app.css"), overview = path.join(root, "PaneOverviewView.swift");
  if (fs.existsSync(appCss) && fs.existsSync(overview)) {
    const app = fs.readFileSync(appCss, "utf8");
    const swift = fs.readFileSync(overview, "utf8");
    const between = (src, a, b) => { const i = src.indexOf(a); const j = i < 0 ? -1 : src.indexOf(b, i); return i < 0 || j < 0 ? "" : src.slice(i, j); };
    const line = between(swift, "private func stepLine(", "private func progressFact(");
    const num = (src, re) => { const m = re.exec(src); return m ? +m[1] : null; };
    const native = {
      "step-glyph": num(line, /StepGlyph\(step: step, size: ([\d.]+)\)/),
      "step-chip-h": num(line, /AgentSpan\([^)]*height: ([\d.]+)/),
      "step-chip-font": num(line, /AgentSpan\([^)]*size: ([\d.]+)/),
      "step-mark": num(line, /AgentIcon\(look: look, size: ([\d.]+), state: model\.agentState\(m\)\)\s*\n/),
    };
    const block = (re) => { const m = re.exec(app); return m ? m[1] : ""; };
    const vars = (b) => Object.fromEntries([...b.matchAll(/--(step-[a-z-]+):\s*([\d.]+)px/g)].map((m) => [m[1], +m[2]]));
    const phone = vars(block(/:root\s*\{([^}]*--step-row[^}]*)\}/));
    const mac = Object.assign({}, phone, vars(block(/html\[data-platform="mac"\]\s*\{([^}]*--step-font[^}]*)\}/)));
    for (const [k, v] of Object.entries(native)) {
      if (v === null) { problems.push(`progress: could not read ${k} from PaneOverviewView.swift; update design-lint.js with the Overview's row`); continue; }
      const macWant = /font/.test(k) ? Math.round(v * 0.8) : v;
      if (phone[k] !== v) problems.push(`progress: --${k} in app.css is ${phone[k]}px, the Overview's step draws ${v}`);
      if (mac[k] !== macWant) problems.push(`progress: Mac --${k} in app.css is ${mac[k]}px, the Overview's step draws ${macWant} on the Mac`);
    }
    // In-chat progress rows match the chat's Step card height (--live-row) and font (--live-font) on both platforms (the user 2026-12-06).
    const live = (re) => { const m = re.exec(app); return m ? +m[1] : null; };
    const livePhone = live(/:root\s*\{\s*--live-row:\s*([\d.]+)px/), liveMac = live(/html\[data-platform="mac"\]\s*\{\s*--live-row:\s*([\d.]+)px/);
    const liveFontPhone = live(/:root\s*\{[^}]*--live-font:\s*([\d.]+)px/), liveFontMac = live(/html\[data-platform="mac"\]\s*\{[^}]*--live-font:\s*([\d.]+)px/);
    if (livePhone !== null && phone["step-row"] !== livePhone) problems.push(`progress: --step-row is ${phone["step-row"]}px, a tool line (--live-row) is ${livePhone}px`);
    if (liveMac !== null && mac["step-row"] !== liveMac) problems.push(`progress: Mac --step-row is ${mac["step-row"]}px, a tool line (--live-row) is ${liveMac}px`);
    if (liveFontPhone !== null && phone["step-font"] !== liveFontPhone) problems.push(`progress: --step-font is ${phone["step-font"]}px, a tool line (--live-font) is ${liveFontPhone}px`);
    if (liveFontMac !== null && mac["step-font"] !== liveFontMac) problems.push(`progress: Mac --step-font is ${mac["step-font"]}px, a tool line (--live-font) is ${liveFontMac}px`);
    for (const f of fs.readdirSync(web).filter((n) => n.endsWith(".js"))) {
      const lines = readLines(path.join(web, f));
      let owner = "";
      lines.forEach((l, i) => {
        const fn = /^\s*function (\w+)\(/.exec(l);
        if (fn) owner = fn[1];
        if (/class=\\?"progress-(?:title|chip)/.test(l) && !(f === "app.js" && owner === "progressRowHtml"))
          report(path.join(web, f), i + 1, l, "a second progress renderer: draw steps with progressRowHtml (the Overview's card), not your own");
      });
    }
  }
  // Overview Progress hides the group title and done/total header when there is only one non-empty group (app-bugs#248).
  if (fs.existsSync(overview)) {
    const swift = fs.readFileSync(overview, "utf8");
    const between = (src, a, b) => { const i = src.indexOf(a); const j = i < 0 ? -1 : src.indexOf(b, i); return i < 0 || j < 0 ? "" : src.slice(i, j); };
    const body = between(swift, "private func progressBody(", "private func progressGroup(");
    const group = between(swift, "private func progressGroup(", "private func progressStepRow(");
    if (body && !/\bshowsGroupHeaders\b/.test(body)) {
      problems.push("progress: PaneOverviewView.progressBody must drive showHeader from progress.showsGroupHeaders (single-group hides header, app-bugs#248)");
    }
    if (group && /Text\(group\.title/.test(group) && !/if\s+showHeader\s*\{[\s\S]*Text\(group\.title[\s\S]*tally\.done/.test(group)) {
      problems.push("progress: PaneOverviewView.progressGroup must gate group.title and done/total behind `if showHeader` (single-group hides header, app-bugs#248)");
    }
  }
}

// Mac type: every --font-* in app.css's Mac block is the iPhone size times 0.8, rounded, like Font.ui.
const appCssPath = path.join(web, "app.css");
if (fs.existsSync(appCssPath)) {
  const app = fs.readFileSync(appCssPath, "utf8");
  const block = (re) => { const m = re.exec(app); return m ? m[1] : ""; };
  const sizes = (b) => Object.fromEntries([...b.matchAll(/--(font-[a-z]+):\s*(?:calc\()?([\d.]+)px/g)].map((m) => [m[1], +m[2]]));
  const phone = sizes(block(/:root\s*\{([\s\S]*?)\n\}/)), mac = sizes(block(/html\[data-platform="mac"\]\s*\{([\s\S]*?)\n\}/));
  for (const [k, v] of Object.entries(phone))
    if (k in mac && mac[k] !== Math.round(v * 0.8)) problems.push(`tokens: Mac --${k} is ${mac[k]}px, Font.ui gives ${Math.round(v * 0.8)}px (iPhone ${v} x 0.8)`);
}

return problems;
}

if (require.main === module) {
  const problems = lint();
  if (problems.length) {
    console.error(problems.join("\n"));
    console.error(`\n${problems.length} design-lint problem(s). Tokens: Swarm/Web/tokens.css and Swarm/Theme.swift; rules: apps/swarm/ios/DESIGN.md.`);
    process.exit(1);
  }
  console.log("design-lint: ok");
}

module.exports = { lint };
