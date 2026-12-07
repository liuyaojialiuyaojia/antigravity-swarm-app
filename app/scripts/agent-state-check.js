#!/usr/bin/env node
// Every agent mark reads one state: AppModel.agentState (rules in Swarm/AgentStates.swift). This
// fails when a view or a page payload works a state out of a member row or a session summary on
// its own again, which is how the same agent ended up working in one place and idle in another.
// It also checks that every place names an agent by its label, never its id (see NAME_RULES).
// With swiftc on PATH (the build Mac), it also runs scripts/agent-states-tests.swift and
// scripts/palette-rank-tests.swift.
//
//   node apps/swarm/ios/scripts/agent-state-check.js
"use strict";
const fs = require("fs");
const path = require("path");
const os = require("os");
const { execFileSync } = require("child_process");

const dir = path.resolve(__dirname, "../Swarm");
// Where state may be read from the raw copies: the store and its feeders, and structural uses
// (a member that is gone: archived in the menu, laid out gray in Looks).
const ALLOWED = new Set(["AgentStates.swift", "AppModel.swift", "Models.swift", "API.swift"]);
const RULES = [
  [/AgentState\((member|session):/, "build AgentState from a row: ask model.agentState"],
  [/AgentState\.live\(/, "derive a live state: ask model.agentState"],
  [/\.state\s*[!=]=\s*"(working|asking|waiting)"/, "compare a member's raw state: ask model.agentState"],
  [/"state":\s*(m|member)\.state\b/, "send a member's raw state to a page: use serializeMember(state:)"],
  [/(\bsummary|\bcoord|\bs|\$0)\??\.(working|waitingOnYou)\s*(==|\?|\|\||&&|\))/, "read a session's working flag for a mark: ask model.agentState"],
  [/state:\s*nil\b/, "draw an agent without its state"],
];
const problems = [];
for (const f of fs.readdirSync(dir).filter((f) => f.endsWith(".swift"))) {
  if (ALLOWED.has(f)) continue;
  fs.readFileSync(path.join(dir, f), "utf8").split("\n").forEach((line, i) => {
    if (/^\s*\/\//.test(line)) return;
    for (const [re, why] of RULES) if (re.test(line)) problems.push(`${f}:${i + 1}: ${why}\n    ${line.trim()}`);
  });
}
if (problems.length) {
  console.error(`agent state check: ${problems.length} place(s) work out a state on their own:\n` + problems.join("\n"));
  process.exit(1);
}
console.log("agent state lint: PASSED");

// Every agent is called by one name: Member.label (the user's rename, the board's name, its brief title,
// and only then its id), AppModel.agentLabel for an id alone, `label` on pages. the user never knows the
// ids, and banners, map labels and mentions showed them (2026-11-30). This fails when a view shows a
// member's id (`name`) or a runner-made title (which carries the id) as text again.
const NAME_RULES = [
  [/\b(Text|Button|Label)\((m|member|w|worker)\.name\b(?!\s*[!=]=)/, "show a member's id: use .label"],
  [/\\\((m|member|item|w)\.(name|agent)\)( [a-z]|"\))/, "put a member's id in copy: use .label or model.agentLabel"],
  [/Text\([^)]*\b(item|primary)\.title\b/, "show the runner's attention title (it names the agent by id): use attentionTitle"],
];
const WEB_NAME_RULES = [
  [/>\$\{(k\.|kit\(\)\.)?esc\((m|member|nd|it|who)\.name\)\}</, "show a member's id as text: use .label"],
  [/aria-label="\$\{(k\.)?esc\((m|member|nd)\.name\)\}"/, "read a member's id aloud: use .label"],
  [/(title|insert)\s*=\s*`@\$\{it\.name\}/, "complete a member by its id: show and insert its label"],
  [/labelLines\(nm\b/, "size a map label from the id: use the member's label"],
];
const nameProblems = [];
for (const f of fs.readdirSync(dir).filter((f) => f.endsWith(".swift"))) {
  if (f === "Models.swift" || f === "AppModel.swift") continue;
  fs.readFileSync(path.join(dir, f), "utf8").split("\n").forEach((line, i) => {
    if (/^\s*\/\//.test(line)) return;
    for (const [re, why] of NAME_RULES) if (re.test(line)) nameProblems.push(`${f}:${i + 1}: ${why}\n    ${line.trim()}`);
  });
}
const web = path.join(dir, "Web");
for (const f of fs.readdirSync(web).filter((f) => f.endsWith(".js"))) {
  fs.readFileSync(path.join(web, f), "utf8").split("\n").forEach((line, i) => {
    if (/^\s*\/\//.test(line)) return;
    for (const [re, why] of WEB_NAME_RULES) if (re.test(line)) nameProblems.push(`Web/${f}:${i + 1}: ${why}\n    ${line.trim()}`);
  });
}
if (nameProblems.length) {
  console.error(`agent name check: ${nameProblems.length} place(s) show an agent's id:\n` + nameProblems.join("\n"));
  process.exit(1);
}
console.log("agent name lint: PASSED");

// Keyboard shortcuts (Swarm/Shortcuts.swift): no duplicate keybindings, and the user's decided bindings stay intact.
{
  const src = fs.readFileSync(path.join(dir, "Shortcuts.swift"), "utf8");
  const bindings = new Map();
  const seenKeys = new Map();
  const keyProblems = [];
  const re = /make\("([^"]+)",[^)]*?\.(?:general|chats|swarm|message),\s*("(?:[^"\\]|\\.)*"|\.[A-Za-z]+)(?:,\s*(\[[^\]]+\]|\.[A-Za-z]+))?/g;
  for (const m of src.matchAll(re)) {
    const [, id, rawKey, rawMods] = m;
    const mods = (rawMods || ".command").replace(/[\[\]\s]/g, "").split(",").filter(Boolean).sort().join("+");
    const combo = `${mods}:${rawKey}`;
    bindings.set(id, combo);
    if (seenKeys.has(combo)) keyProblems.push(`duplicate shortcut ${combo}: ${seenKeys.get(combo)} and ${id}`);
    else seenKeys.set(combo, id);
  }
  const expected = {
    commandCenter: '.command:"p"',
    showCommands: '.command+.shift:"p"',
    goToAgent: '.command:"o"',
    searchChats: '.command:"f"',
    members: '.command:"i"',
    details: '.command+.shift:"i"',
    archive: '.command+.shift:"a"',
    rename: '.command+.shift:"r"',
    move: '.command+.shift:"s"',
    copyID: '.command+.shift:"c"',
    closeTab: '.command:"w"',
  };
  for (const [id, want] of Object.entries(expected)) {
    if (bindings.get(id) !== want) keyProblems.push(`shortcut ${id}: expected ${want}, got ${bindings.get(id) || "missing"}`);
  }
  if (keyProblems.length) {
    console.error("shortcut check FAILED:\n  " + keyProblems.join("\n  "));
    process.exit(1);
  }
  console.log(`shortcut check: PASSED (${bindings.size} bindings)`);
}

// Every Copy ID goes through AgentFacts.copyableBoardID: nothing puts a raw board id on the pasteboard.
let bad = false;
for (const f of fs.readdirSync(dir).filter((f) => f.endsWith(".swift"))) {
  fs.readFileSync(path.join(dir, f), "utf8").split("\n").forEach((line, i) => {
    if (/Pasteboard/.test(line) && /\bboardID\(|boardIDs\[/.test(line)) {
      console.error(`${f}:${i + 1}: Copy ID must copy copyableBoardID (the @ mention), not the raw board id`);
      bad = true;
    }
  });
}
if (bad) process.exit(1);

// What folds in the chat list (app-bugs#212, the user 2026-12-06): Pinned, the sections and Recent are
// plain titles, Archived folds from its header, a chat with workers folds them from its row.
{
  const tv = fs.readFileSync(path.join(dir, "ThreadsView.swift"), "utf8");
  const foldProblems = [];
  const foldable = [...tv.matchAll(/\bfoldable\(\s*"([^"]*)"/g)].map((m) => m[1]);
  if (foldable.join() !== "Archived") foldProblems.push(`only Archived's header folds, found foldable(${foldable.join(", ")})`);
  for (const t of ["Pinned", "Recent"]) if (!new RegExp(`titled\\("${t}"`).test(tv)) foldProblems.push(`${t} is not a plain titled() section`);
  if (!/fold:[^\n]*RowFold\(/.test(tv)) foldProblems.push("a chat row with workers lost its RowFold");
  if (foldProblems.length) {
    console.error("sidebar fold check FAILED:\n  " + foldProblems.join("\n  "));
    process.exit(1);
  }
  console.log("sidebar fold check: PASSED");
}

// Caret hiding during scroll & editingState must stay enabled on Mac Catalyst (app-bugs#256).
{
  const hostSrc = fs.readFileSync(path.join(dir, "ChatWebHost.swift"), "utf8");
  const caretProblems = [];
  const stack = [];
  const caretRe = /\b(caretShowTask|caretScrollPolicy|hideCaretWhileScrolling|setCaret)\b/;
  hostSrc.split("\n").forEach((line, i) => {
    const trimmed = line.trim();
    if (/^#if\b/.test(trimmed)) {
      stack.push({
        nonCatalyst: /^#if\s+!targetEnvironment\(macCatalyst\)\b/.test(trimmed),
        catalystOnly: /^#if\s+targetEnvironment\(macCatalyst\)\b/.test(trimmed),
      });
      return;
    }
    if (/^#else\b/.test(trimmed) && stack.length) {
      const top = stack[stack.length - 1];
      top.nonCatalyst = top.catalystOnly;
      top.catalystOnly = false;
      return;
    }
    if (/^#endif\b/.test(trimmed) && stack.length) {
      stack.pop();
      return;
    }
    if (/^\/\//.test(trimmed)) return;
    if (stack.some((f) => f.nonCatalyst) && caretRe.test(trimmed)) {
      caretProblems.push(`ChatWebHost.swift:${i + 1}: caret handling must not be excluded from Mac Catalyst:\n    ${trimmed}`);
    }
  });
  if (!/observe\(\\\.contentOffset,\s*options:\s*\[\.old,\s*\.new\]\)/.test(hostSrc)) {
    caretProblems.push("ChatWebHost.swift: scrollOffsetObservation must observe [.old, .new] so Mac Catalyst wheel/bounce scrolls hide the caret");
  }
  if (!/\bis\s+(?:any\s+)?UITextCursorView\b/.test(hostSrc)) {
    caretProblems.push("ChatWebHost.swift: setCaret must match UITextCursorView");
  }
  if (caretProblems.length) {
    console.error("caret scroll check FAILED:\n  " + caretProblems.join("\n  "));
    process.exit(1);
  }
  console.log("caret scroll lint: PASSED");
}

let swiftc = null;
try { swiftc = execFileSync("which", ["swiftc"], { encoding: "utf8" }).trim(); } catch (_) {}
if (!swiftc) { console.log("agent states tests: skipped (no swiftc)"); process.exit(0); }
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "agent-states-"));
fs.copyFileSync(path.join(__dirname, "agent-states-tests.swift"), path.join(tmp, "main.swift"));
const bin = path.join(tmp, "t");
execFileSync(swiftc, ["-o", bin, path.join(dir, "AgentStates.swift"), path.join(dir, "Models.swift"), path.join(tmp, "main.swift")], { stdio: "inherit" });
execFileSync(bin, { stdio: "inherit" });

// The command center's order (Swarm/PaletteRank.swift).
const rankTmp = fs.mkdtempSync(path.join(os.tmpdir(), "palette-rank-"));
fs.copyFileSync(path.join(__dirname, "palette-rank-tests.swift"), path.join(rankTmp, "main.swift"));
const rankBin = path.join(rankTmp, "t");
execFileSync(swiftc, ["-o", rankBin, path.join(dir, "PaletteRank.swift"), path.join(dir, "Fuzzy.swift"), path.join(rankTmp, "main.swift")], { stdio: "inherit" });
execFileSync(rankBin, { stdio: "inherit" });

// Your message never shows twice once its saved copy lands (SessionDetail.dropEchoes).
const echoTmp = fs.mkdtempSync(path.join(os.tmpdir(), "echo-"));
fs.copyFileSync(path.join(__dirname, "echo-tests.swift"), path.join(echoTmp, "main.swift"));
const echoBin = path.join(echoTmp, "t");
execFileSync(swiftc, ["-o", echoBin, path.join(dir, "Models.swift"), path.join(echoTmp, "main.swift")], { stdio: "inherit" });
execFileSync(echoBin, { stdio: "inherit" });

// What Copy ID copies: the board id as a mention, never "@@" (Swarm/BoardID.swift).
const boardIdTmp = fs.mkdtempSync(path.join(os.tmpdir(), "board-id-"));
fs.copyFileSync(path.join(__dirname, "board-id-tests.swift"), path.join(boardIdTmp, "main.swift"));
const boardIdBin = path.join(boardIdTmp, "t");
execFileSync(swiftc, ["-o", boardIdBin, path.join(dir, "BoardID.swift"), path.join(boardIdTmp, "main.swift")], { stdio: "inherit" });
execFileSync(boardIdBin, { stdio: "inherit" });

// Swarm ownership & main-column vs pane routing (Swarm/SwarmRouting.swift).
const routingTmp = fs.mkdtempSync(path.join(os.tmpdir(), "swarm-routing-"));
fs.copyFileSync(path.join(__dirname, "swarm-routing-tests.swift"), path.join(routingTmp, "main.swift"));
const routingBin = path.join(routingTmp, "t");
execFileSync(swiftc, ["-o", routingBin, path.join(dir, "SwarmRouting.swift"), path.join(dir, "Models.swift"), path.join(routingTmp, "main.swift")], { stdio: "inherit" });
execFileSync(routingBin, { stdio: "inherit" });

// Where a web pane loads from and what it shows back (Swarm/PageRoute.swift): a file:// page through
// swarmd's /__fs, a localhost page through the ports site.
const pageTmp = fs.mkdtempSync(path.join(os.tmpdir(), "page-route-"));
fs.copyFileSync(path.join(__dirname, "page-route-tests.swift"), path.join(pageTmp, "main.swift"));
const pageBin = path.join(pageTmp, "t");
execFileSync(swiftc, ["-o", pageBin, path.join(dir, "PageRoute.swift"), path.join(pageTmp, "main.swift")], { stdio: "inherit" });
execFileSync(pageBin, { stdio: "inherit" });

// Where a tapped link opens: viewer or system browser (Swarm/LinkRoute.swift).
const linkTmp = fs.mkdtempSync(path.join(os.tmpdir(), "link-route-"));
fs.copyFileSync(path.join(__dirname, "link-route-tests.swift"), path.join(linkTmp, "main.swift"));
const linkBin = path.join(linkTmp, "t");
execFileSync(swiftc, ["-o", linkBin, path.join(dir, "LinkRoute.swift"), path.join(linkTmp, "main.swift")], { stdio: "inherit" });
execFileSync(linkBin, { stdio: "inherit" });

// SSE sequence watermarks & batching (Swarm/StreamSync.swift).
const streamTmp = fs.mkdtempSync(path.join(os.tmpdir(), "stream-sync-"));
fs.copyFileSync(path.join(__dirname, "stream-sync-tests.swift"), path.join(streamTmp, "main.swift"));
const streamBin = path.join(streamTmp, "t");
execFileSync(swiftc, ["-o", streamBin, path.join(dir, "StreamSync.swift"), path.join(streamTmp, "main.swift")], { stdio: "inherit" });
execFileSync(streamBin, { stdio: "inherit" });

// Overview Agents list ordering & unified worker/subagent inclusion (Swarm/AgentOrder.swift).
const orderTmp = fs.mkdtempSync(path.join(os.tmpdir(), "agent-order-"));
fs.copyFileSync(path.join(__dirname, "agent-order-tests.swift"), path.join(orderTmp, "main.swift"));
const orderBin = path.join(orderTmp, "t");
execFileSync(swiftc, ["-o", orderBin, path.join(dir, "AgentOrder.swift"), path.join(dir, "RecentUse.swift"), path.join(dir, "Models.swift"), path.join(orderTmp, "main.swift")], { stdio: "inherit" });
execFileSync(orderBin, { stdio: "inherit" });

// Settings' runner data: a view going away never cancels the shared request, concurrent loads join,
// cancellations are never shown as errors (Swarm/SharedFetch.swift, app-bugs#136).
const fetchTmp = fs.mkdtempSync(path.join(os.tmpdir(), "shared-fetch-"));
fs.copyFileSync(path.join(__dirname, "shared-fetch-tests.swift"), path.join(fetchTmp, "main.swift"));
const fetchBin = path.join(fetchTmp, "t");
execFileSync(swiftc, ["-swift-version", "6", "-o", fetchBin, path.join(dir, "SharedFetch.swift"), path.join(fetchTmp, "main.swift")], { stdio: "inherit" });
execFileSync(fetchBin, { stdio: "inherit" });

// Only a deliberate back-and-forth shake opens a bug report, never a pocket, a knock or walking
// (Swarm/ShakeDetector.swift, app-bugs#179).
const shakeTmp = fs.mkdtempSync(path.join(os.tmpdir(), "shake-detector-"));
fs.copyFileSync(path.join(__dirname, "shake-detector-tests.swift"), path.join(shakeTmp, "main.swift"));
const shakeBin = path.join(shakeTmp, "t");
execFileSync(swiftc, ["-swift-version", "6", "-o", shakeBin, path.join(dir, "ShakeDetector.swift"), path.join(shakeTmp, "main.swift")], { stdio: "inherit" });
execFileSync(shakeBin, { stdio: "inherit" });

// What folds in the chat list and where the highlight goes (Swarm/SidebarFolds.swift, app-bugs#212).
const foldsTmp = fs.mkdtempSync(path.join(os.tmpdir(), "sidebar-folds-"));
fs.copyFileSync(path.join(__dirname, "sidebar-folds-tests.swift"), path.join(foldsTmp, "main.swift"));
const foldsBin = path.join(foldsTmp, "t");
execFileSync(swiftc, ["-o", foldsBin, path.join(dir, "SidebarFolds.swift"), path.join(foldsTmp, "main.swift")], { stdio: "inherit" });
execFileSync(foldsBin, { stdio: "inherit" });

// Overview Progress hides group title and done/total when there is only one non-empty group (app-bugs#248).
const progressHeaderTmp = fs.mkdtempSync(path.join(os.tmpdir(), "progress-header-"));
fs.copyFileSync(path.join(__dirname, "progress-header-tests.swift"), path.join(progressHeaderTmp, "main.swift"));
const progressHeaderBin = path.join(progressHeaderTmp, "t");
execFileSync(swiftc, ["-o", progressHeaderBin, path.join(dir, "Models.swift"), path.join(progressHeaderTmp, "main.swift")], { stdio: "inherit" });
execFileSync(progressHeaderBin, { stdio: "inherit" });

// Caret hiding during scroll & giant-caret protection must compile on Mac Catalyst too (app-bugs#256).
const caretTmp = fs.mkdtempSync(path.join(os.tmpdir(), "caret-scroll-"));
fs.copyFileSync(path.join(__dirname, "caret-scroll-tests.swift"), path.join(caretTmp, "main.swift"));
const caretBin = path.join(caretTmp, "t");
execFileSync(swiftc, ["-swift-version", "6", "-o", caretBin, path.join(dir, "CaretScrollPolicy.swift"), path.join(caretTmp, "main.swift")], { stdio: "inherit" });
execFileSync(caretBin, { stdio: "inherit" });
