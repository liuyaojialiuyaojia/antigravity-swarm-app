# Agentix design system

Read this before changing anything Agentix shows, and check every rule in "Before you ship" before
handing the work over. These are decisions the user already made; several were lost before because a
new change rebuilt something from scratch. When a change needs to break a rule, ask him first, then
update this file in the same PR. General preferences for all of the user's apps are in
[docs/design-preferences.md](../../../docs/design-preferences.md); history and pitfalls in
[docs/notes/swarm.md](../../../docs/notes/swarm.md).

## Principles

- **Native first.** System controls, system colors, system menus, real Liquid Glass. A web control
  that stands in for a native one must look and press like it.
- **One of each.** One token per value, one implementation per component. A new feature uses the
  ones below; if none fits, extend the shared one, never add a second copy.
- **Nothing moves without a reason.** No layout jump, nothing that grows and shrinks back; content
  only ever gets added below. A large area that changes its content fades (see "Page
  transitions"); nothing else about it moves.
- **the user's words are the only blue** (and a new agent's brief, which starts its conversation). Everything else an agent says is one layer in one format.
- **No instructional copy.** No "tap to…", no summary counts nobody asked for (AGENTS.md "UI copy").

## Tokens

The web views and the native views share one set, in two files that must agree:
`Swarm/Web/tokens.css` (CSS variables) and `Swarm/Theme.swift` (`Corner`, `Motion`, `Space`).
`scripts/design-lint.js` fails on a literal radius or duration anywhere else and on any drift
between the two files.

| Role | Web | Native | Value |
| --- | --- | --- | --- |
| Card spanning a column (live area, Board, checklist, question card, Overview cards, sheets, reel) | `--r-card` | `Corner.card` | 22 |
| Blue bubble, queued message | `--r-bubble` | | 20 |
| Photo grid in a bubble | `--r-media` | | 16 |
| Floating menu / its rows | `--r-menu` / `--r-menu-item` | | 14 / 9 |
| Block in a reply (code, table, image, embed, artifact card, attachment) | `--r-block` | `Corner.block` | 12 |
| Control or thumbnail inside a card, 12 in from its edge | `--r-tile` | `Corner.tile` | 10 |
| List row, small field | `--r-row` | `Corner.row` | 8 |
| Small button in a block, file link | `--r-small` | | 6 |
| Inline mark (inline code, tiny icon) | `--r-mark` | `Corner.mark` | 4 |
| Pill, chip, capsule button | `--r-capsule` (or `999px`) | `Capsule()` | |
| Round button | `50%` | `Circle()` | |
| App-style icon square | | `Corner.icon(size)` | size × 0.25 |
| Shape that slides off a screen corner | | `Corner.screen` | device's own |
| Side margin on the phone (conversation, Overview) | `--pad-x` | `Space.side` | 16 (Mac page 32) |
| Widest a conversation's text runs (messages, queued messages, composer), centred | `--read-w` | | 640 (Mac 756) |
| Edge strip where a sideways swipe opens a drawer | `--edge-swipe` | `Space.edgeSwipe` | 56 |
| Edge of a surface sliding over another (iPhone drawers) | | `Depth.edge`, `.depthShadow` | 0.5 hairline (black 11% / white 20% in dark); shadows 6% r 1.5 and 8% r 9 cast 3 toward what lies under |
| Fades, toggles, hover, press release | `--t-quick` | `Motion.quick` | 0.15 s |
| A control changing state, a menu appearing | `--t-standard` | `Motion.standard` | 0.2 s |
| Height and layout, panes, drawers, rolling figures | `--t-slow` | `Motion.slow` | 0.3 s |
| A state mark popping | | `Motion.pop` | spring |
| Page transition, old content out (ease-in) | `--t-leave` | `Motion.leave` (`leaveTime`) | 0.15 s |
| Page transition, new content in (ease-out) | `--t-arrive` | `Motion.arrive` (`arriveTime`) | 0.2 s |
| Wait before a placeholder (spinner) shows | `--t-wait` | `Motion.wait` | 1 s |

- **Concentric corners.** A shape inset by d inside another takes the outer radius minus d
  (card 22, 12 in, tile 10; a 32 pt round button centred 22 pt from a card's edges). The iPhone
  composer resting at the bottom is concentric with the screen corners (`Corner.screen`,
  `--screen-radius`).
- **Continuous corners.** Native shapes use `.rect(cornerRadius:)` (continuous). Web rectangles get
  the UIKit curve from `Web/corners.css` + `corners.js`: when an element's radius changes, change
  its `--sq-<r>` there too. Capsules, circles, glass and shadowed menus are left out on purpose.
- **Colors** are the system's: `Color(.systemBackground)` and friends in `Theme.swift`, their light
  and dark values in `app.css`. The added colors are `IconPalette` (avatars), the syntax colors
  (`tok*`, `--tok-*`, Xcode's), and the **user bubble palette** (`--user-bg`, `--user-ink`,
  `--user-link`, `--user-quote`, `--user-code-bg`, `--user-selection` in `app.css`; `--user-span-fill`
  in `tokens.css`), which the user chose on 2026-12-06 (Option A, Soft Mist Blue, replacing default
  system blue `#007AFF`/`#0A84FF` + white text): Light `#E5EFFB` with `#111827` ink and `#1759B8`
  links; Dark iOS OLED `#182D47` and Dark Mac `#1F3654` with `#F2F6FC` ink and `#7AB8FF`/`#84BFFF`
  links (all body, link, quote, and agent-span pairs >= WCAG AA 4.5:1; guarded by `runUserBubbleTest`
  in `scripts/web-shots.js`). Global `--accent` stays system blue for small controls and links.
  The Wiki page (`pages.css`) keeps the palette of its approved design canvas; the Environment page
  uses the system's grouped colors (`--t-*`, `Color.toolsCanvas`).
- **Type** is the system font at iPhone sizes, 0.8× (rounded) on the Mac, native and web alike:
  `Font.ui(size:)`, `ui(_:)`, `--font-*` (the Mac block in `app.css` holds the same 0.8 sizes;
  the lint checks it). the user chose one Mac scale for both on 2026-11-30.
- A literal that has to stay (a duration paired with a JavaScript timer, a frame-by-frame level)
  carries `design-lint: allow (reason)` on its line.

## Components

Use these; do not draw another version. Names are where the one implementation lives.

**Chrome (native)**
- Top-bar buttons: `RoundIcon` (SF Symbol, native toolbar glass platter, all the same circle).
- **Bar glyphs** (the user, 2026-12-06, after the Claude app: "更加简洁，我觉得我们可以模仿它"): the
  two buttons that frame the top bar are drawn (`BarGlyph`, through `RoundIcon(glyph:)`), not SF
  Symbols, so they stay as light as an ellipsis. Chats (top left): two left-aligned lines with round
  ends, the lower one shorter. The right pane (top right, the iPhone toolbar and the pane's own
  toggle on iPad and Mac): four small dots in a square. One line weight, one share of the circle
  (22 in 44, `BarGlyph.barSize`, `PaneSafariBar.glyphSize`), the surrounding foreground color.
  Menus and empty states keep their SF Symbols. A new bar button that needs a glyph of its own gets
  a case in `BarGlyph`, never a second drawing.
- Chat list foot (the user, 2026-12-01, after the Claude app): Settings bottom-left, New Chat
  bottom-right, floating over the list's soft bottom edge. iPhone: the system bottom bar with the
  search field between them; iPad and Mac sidebar: `SidebarFoot` (`ThreadsView.swift`), search
  stays at the top, and the rows fade out behind the foot like the chat behind the composer, never
  the system's hard-edged blur band (the user, 2026-12-02: "非常自然的、渐变的遮罩"). No command
  center button on iPhone/iPad: it opens only from ⌘P.
- **A worker asking floats in the chat list** (app-bugs#100, agentix-lead#224 picked option 1,
  2026-12-04): an unpinned, unarchived worker waiting on a question gets a row under its
  coordinator's, after the pinned ones (`PinnedWorkerRow`, same indent and orange dot), that opens it
  in the main column and leaves once it is answered. It is not a pin: its menu still offers Pin,
  nothing is saved (`pinned_workers`, organize), the Overview's order and the `@`/command-center ranks
  do not read it, and a pinned worker that asks only lights its own pinned row. Selected, the row
  itself is lit, not the coordinator's. One source, `AppModel.askingWorkers` (`AskingWorkers` in
  `AgentStates.swift`): the coordinator's row names its asking workers (`asking_workers`; swarmd adds
  the ones on other machines from each runner's `asking`), each worker's own report adds or removes
  it live, so it shows before the group was ever opened.
- **What folds in the chat list** (the user, 2026-12-06, app-bugs#212: "Pinned / Recent 不应该支持下拉…每一个有 sub
  worker 的这些顶层 worker 都应该有着对应的下拉收起"): the section headers (Pinned, his own sections,
  Recent) are plain titles with no chevron and do not fold; Archived folds from its header and starts
  folded. A top-level chat with worker rows under it (pinned or floating) folds them from a control at
  the row's very end (`FoldControl`, the chevron is `FoldChevron`, the same glyph as Archived's), a
  separate target that never opens the chat: always shown on iPhone and iPad, on the Mac while hovered
  or folded; the hover "…" appears to its left, so it never moves. Groups start open; folds are kept
  as `group:<id>` in `sidebarFolds` (older `pinned`/`recent`/`section:` keys are ignored and dropped),
  a search opens everything, and ⌘↑/↓ follow what shows. A selected worker whose row is folded lights
  its chat's row. One source: `SidebarFolds` (tests in `scripts/sidebar-folds-tests.swift`).
- **A folded chat points at the worker that wants the user** (the user, 2026-12-06, app-bugs#235: "就把他的头像，
  就带有那个小标的头像替换掉这个 Chevron 的标志，这样我就知道…里面有一个待处理的呢"): folding hides every worker
  row, asking ones too; when one of them waits on a question (orange dot) or has an unread reply (blue
  dot), that worker's small icon with its dot takes the chevron's place (a question first, then
  unread, the first in list order among equals; `SidebarFolds.collapsedIndicator`), shown on every
  platform without hover. Tapping it opens the group, and the chevron comes back.
- **Folding animates** (app-bugs#235): rows slide in and out and the chevron turns with
  `Motion.standard`. The folds are `@State` written through to `UserDefaults`, never `@AppStorage`
  read back by the list, which landed outside the toggle's animation and made rows pop.
- **The right-pane button (four dots) carries the group's orange dot** wherever it shows: closed pane, iPhone
  toolbar, and the open pane's bar while it shows anything but the Overview (a worker, the Board, a
  page, an artifact, a file) and a worker other than the one shown waits on a question
  (`AppModel.hasAskingWorker`, app-bugs#100).
- **Title label (`ChatHeader`, the user, 2026-12-07: "换成存在感更弱的纯 label 吧，这个菜单给 agent 头像的右键和长按吧"):**
  a quiet plain text label (`medium` weight, `Color.ink2` / `secondaryLabel`, no glass capsule, no
  chevron, no menu, non-interactive so Mac titlebar dragging passes through). It is the toolbar's
  `.principal` item on iPhone/iPad (with `.sharedBackgroundVisibility(.hidden)`), centred over the
  titlebar on the Mac, and reused for worker titles in the right pane and iPhone drawer.
- **Mac Catalyst `.principal` toolbar items:** Mac Catalyst drops `ToolbarItem(placement: .principal)`
  inside `NavigationSplitView`'s detail column. Every `.principal` item must sit inside
  `#if !targetEnvironment(macCatalyst)` (enforced by `design-lint.js`) and pair with an explicit Mac
  header overlaid in the titlebar row (with `.macTitlebarInteractive()` and `.toolbar(removing: .title)`)
  or a `.safeAreaInset(edge: .top)` fallback.
- Pane page titles: `PaneTitle` (Overview) and `PaneBoardCapsule` (Board, no count), the same in
  the iPad/Mac pane bar and the iPhone drawer.
- Custom glass control: `.glassControl(shape)` (`.glassEffect(.regular.interactive())`), which
  gives native press feedback (brightens and grows). Never hand-roll glass or its press. Over a
  remote desktop pass `tint: .darkGlassTint`. The lint fails on `.glassEffect`, `*Material` and
  `Color(white:)` literals outside `Theme.swift`.
- Hit area: `.hitArea(shape)` (Mac Catalyst only takes clicks on drawn pixels).
- Menus: system menus everywhere. The agent menu is `AgentMenu`, a single source of items
  (`AgentMenu.items`) shared by the agent's avatar across the app — right-click and touch long-press
  on the chat's `.live-avatar` (presented through `NativeMenu`), chat list rows, Overview scan card
  and agent rows (add items in `AgentMenu.items`, never a per-place variant). Web pages ask for a
  native menu through `NativeMenu`. `.modifier(QuietMenu())` for a menu that looks like its label.
- Avatars: `AgentIcon` / `BloubMark` (bloub shapes). Solid marks use the three-tier **20% Double
  Dew Translucent Gummy** material (the user, 2026-12-06: zero border cushion ring, zero drop shadow,
  zero blur filters, identical OKLCH subsurface-scattering radial volume + soft-crisp 20% upper-left
  dew highlight math in `Marks.swift` `Bloub.Material` and `Web/bloub.js` `#bloub-defs`):
  - **Inline (`tier: .flat` / `"flat"`, default)**: `@id` mention chips (`.member-ref`),
    `AgentSpan`, `AgentMarkImage`, `@` autocomplete, `CommandCenter`, compact 18 pt rows and
    Channels lane labels — **0% pure flat** so small inline marks stay razor-crisp in running text.
  - **Sidebar (`tier: .sidebar` / `"sidebar"`)**: chat list rows (`SidebarRow`, `PinnedWorkerRow`)
    — **65% translucent gummy** with a single soft-crisp upper-left dew highlight.
  - **Page & Notification (`tier: .page` / `"page"`)**: chat bottom `.live-avatar`, `PaneOverviewView`
    28 pt member card, `IconPicker`, Board & Channels graph nodes, and `NotificationService/`
    (`MessageSender.avatar`) — **100% Double Dew translucent gummy** (primary dew highlight + tiny
    companion micro-dewdot).
  Hollow subagent marks stay unchanged (22% tint + 1.5 pt stroke + solid eyes). Motion while
  working/watching uses **Soft Breathing** (the user picked S1 original speed × 0.75 softness,
  2026-12-06, identical math in `Marks.swift` and `Web/bloub.js`): preserves original eye/turn
  cadence (`1.6 s` mean / `0.65 s` turn / `0.17 s` blink) while layering gentle `2.0 s`
  area-preserving breathing (`±3.6%`), single-pass plush turn squish (`5.25%`, zero rubbery
  ringing), subtle bottom-anchored tilt/shear follow-through, blink-coupled micro-squish, a soft
  double nod during `^ ^` cheer, and fluid droplet-wave speaking dots (`0.88 s` period). Archived
  (`stopped`) agents keep their full-color open-eyed idle look and carry a system-green checkmark
  corner badge (white checkmark, paper cutout ring, same size and top-right offset as the working
  spinner badge; the user picked A, 2026-12-03). Tool icons: `Sym`, `ToolIcon`.
- **A mark's state belongs to its agent, never to its look** (app-bugs#100, 2026-12-04). Automatic looks
  are only 91 (shape x color), so unrelated agents often share one. In pages, `Bloub` keys motion and
  badge by the agent's identity (`conversation`, else `id` / `name`; the page's own `look` by its session),
  and only seeds the motion from the look so one agent still moves in step with its native row. Every
  `Bloub.svg` / `setMembers` caller passes the member object (or its identity); a mark without one (a
  design page) falls back to its look. `setMembers` gets the page's whole set, and an agent that leaves
  it rests. `ONLY=collision` in `scripts/web-shots.js` (in the gate) checks two same-look agents.
- **Loading spinners: one system style everywhere** (the user, 2026-12-03). Every native loading indicator
  (working avatar badge, `StepGlyph`, `WaitSpinner`, sheets and rows) uses Apple's native radial spinner
  (`NativeSpinner` / `ProgressView`). Every web loading indicator (working avatar badge, `statusGlyph`,
  composer buttons, loading placeholders, Wiki and Environment pages) shares one `.spinner` in `tokens.css`
  matched 1:1 to macOS/iOS's 8-spoke `UIActivityIndicatorView` (`0.8s`, `steps(8)`). Never add a custom
  ring or 12-spoke spinner.
- **Agent marks: one per agent.** An agent's shape, face and color come only from
  `AppModel.look(of: conversationID)` (or `looks(of: swarm)` for a whole swarm). Each part is the
  hand pick (`update`), else drawn from the agent's board id alone (the user, 2026-12-03: "让 agent 外观使用
  id 作为种子"): never from its conversation id, its parent, its teammates or its role, so a restart, a
  new engine or another parent leaves it as it was. Hand picks move with the agent to a new conversation
  (the runner's `_carry_looks_locked`). Only a chat that is no agent draws from its conversation id. A new surface asks there, native or
  web: pages draw the shape/face/color the app sent (`members`, `agentLooks` from `Mentions.labels`,
  the `@` menu's rows) and never hash a name into a mark. `design-lint.js` fails on mark code
  elsewhere; `ONLY=agentmark web-shots.js` checks the `@` menu, @/conversation links and chips agree.
- **Notifications come from the agent** (the user, 2026-12-03). An agent's push is a communication
  notification: the sender is the agent that spoke (a worker's question is from the worker, still in
  its coordinator's thread), shown with its name as the title and its mark on a pale disc of its own
  color (15%) as the picture, the app icon small in the corner. No subtitle repeats who it is from.
  `NotificationService/` draws it from the runner's `sender` fields with `Look.sender` (Marks.swift),
  the same picks as `Looks`.
- **Only sidebar conversations notify** (the user, 2026-12-05). A finished turn (a reply or a run that
  stopped on an error) pushes for every conversation the chat list shows: top-level chats, pinned or
  not, and the workers pinned under their coordinator. An unpinned worker never pushes, only lights
  its own dot; its coordinator relays what matters. The pin is read live, so Pin/Unpin in the app or
  an agent's `spawn`/`update(pinned)` applies from the next turn. A worker's question (needs the user's
  answer) still pushes in its coordinator's thread, pinned or not. Runner: `_pushes_turns_locked`.
- **Agents named in text: mark and name, never the raw id** (the user, 2026-12-01). An `@id`, a board
  id, a conversation id or a display name resolves in one place: `AppModel.agentRef` natively,
  `agentRef` in `app.js` on pages (fed by `/v1/agent-labels`). Pages draw it as the `.member-ref`
  chip (`agentChipHtml`; plain text goes through `agentTextHtml`, Markdown through
  `SwarmMarkdown.mention`), native text through `model.agentText(text, size:)` (the mark inline,
  then the name; `agentNames` where only a string fits, a menu subtitle). A chip is one unbreakable
  token: mark and name never split across lines. A board tool's target (`read_conversation`,
  `post_message`, `send_message`, `swarm`) is always a chip; an id the app cannot find there is a
  gray mark and the id. Inline code whose whole content is a known agent's @id (`` `@lead` ``) is
  that agent's chip too, since agents put mentions in backticks (the user, 2026-12-02); other inline code
  and code blocks stay literal (`` `@types/node` ``, an unknown id). Posts drop their raw `#seq` in previews.
  `design-lint.js` fails on raw paths (`Text(… activity/post.text/preview …)`, `esc(detail)` and
  the like); `ONLY=agentid node scripts/web-shots.js` checks a group member, another group's agent,
  a deleted one, tool rows, inline code and that no chip wraps; `markdown-cases.js` (run by
  `testflight.sh`) checks the backticked @id.
- **A mention stays an @id in the text** (app-bugs#114, 2026-12-04). Nothing upstream rewrites an
  `@id` into the conversation that agent has at the time: the app resolves it when it draws, so a
  mention follows its agent through a new engine, a rename and a new mark. One pattern reads it
  everywhere (`AGENT_ID_RE` in `app.js`, `markdown.js`, `AppModel.agentIDPattern`), kept in step by
  `design-lint.js`: an id may start with a digit or be one character, and what makes an `@id`
  something else is ASCII, since ICU counts the Chinese character before a mention as a word.
  A `conversation://<id>` an older message still carries resolves through the conversations each
  agent has left behind (swarmd's `retired`, by way of `/v1/agent-labels`): the agent's own mark,
  opening the conversation it has now.
- **Agent span: one capsule everywhere** (the user picked B, 2026-12-03). Every agent named on screen
  (running text, a tool row, a turn's source line, a brief's sender, a blue bubble, the live status,
  a progress step, the board, Channels, the command center's
  target, and an agent named in a brief's bubble, as `@id` or `[name](conversation://id)`) is the same capsule: the agent's mark, then its name in medium weight and the primary ink, on
  the tertiary fill (`--span-fill` = `tertiarySystemFill`), and a matching polarity tint
  (`--user-span-fill` with `--user-ink`) inside a user bubble. Pages draw it
  with `agentChipHtml` (`.member-ref` in `tokens.css`); native standalone spans are `AgentSpan(look:,
  name:, size:, height:)` (`AgentSpan.swift`, mark and padding follow from the height), native text
  `model.agentText(...)` plus `.agentSpans()` on the view (a `TextRenderer` draws the capsule behind
  the run). A place sets only the span's size, never its shape, fill, weight or ink; there is no
  bare "mark and name" variant any more, the source line included. `design-lint.js` fails on a
  `.member-ref` restyled outside `tokens.css`, a page drawing a mark and a name without
  `agentChipHtml`, a Swift `AgentIcon` plus name in a capsule of its own, and `agentText` without
  `.agentSpans()`; `web-shots.js` (gate) checks every span in the reply, source line, live status
  and board is a filled capsule. A graph node (mark with its name under it) is not a span.
- Step state mark: `StepGlyph` (native) and `statusGlyph` (web) draw the same shapes.

**Conversation (web, `Web/app.js` + `app.css`)**
- the user's message: the soft mist-blue `.user-text` bubble (`--user-bg` / `--user-ink`, Option A,
  the user 2026-12-06; never raw `--accent`), Markdown rendered as typed
  (`SwarmMarkdown.renderSource`, markers kept and dimmed), a reply's `> ` quote too (no quote
  box). Wrapped in `.user-bubble` → `.user-card` (which holds `--sq-20` continuous corners) so an
  iOS 26 Messages-style bottom-right tail (`.user-tail`, dropping ~6.5 pt tucked strictly inside
  the right margin with 0 px right overhang) sits outside the squircle mask without clipping; shown
  on standalone messages and the final bubble of a consecutive burst, including clamped ones
  (the user, 2026-12-06). Long messages clamp `.user-text` at `32%` of the viewport height
  (`--user-clamp-h`, 44 px slack, `app-bugs#217`) and render `Show More` / `Show Less` **inside**
  `.user-card`'s bottom edge in `--user-link` (`app-bugs#230`), keeping consecutive bubbles 4 px
  apart without outside controls breaking the cluster and keeping `.user-text` height measurement,
  copying, and swipe-to-quote clean. Multi-line `> ` quote runs inside `.user-text` (4+ visual
  lines) fold independently first to 3 crisp lines via `-webkit-line-clamp` (`.user-quote-fold`,
  plain source-styled text with no quote box, compact `Show Quote` / `Hide Quote` via CSS
  pseudo-content so `textContent` stays bit-for-bit source, and trailing blank lines collapsed by
  `.user-quote-gap` so no dead space opens above the reply, `app-bugs#217`/`#232`); tapping the
  collapsed quote (or its toggle when open) expands/collapses it without clamping the parent bubble
  while open. Newly sent user messages enter with `.user-in` (rising bloom from
  bottom-right, `--t-slow`, `translateY(14px) scale(.94) → none`, never replaying on switch,
  prepend or local→server id remap; disabled under reduced motion). Only the user's own words get it,
  and one exception (the user, 2026-12-02): a new agent's brief, the post its conversation starts with,
  is the same bubble with the agent that started it and its clock time above the bubble's right edge
  (`.user-from`, sharing `.user-time`'s quiet `--font-sub` tabular-nums scale and chip style), and
  no source line.
- Everything an agent says (replies, board posts, inbox messages, coordinator posts) is a received
  row in one format, and all of it follows Settings > Display > Show Agent Messages. No exceptions
  for the coordinator.
- **Live area (`.live-area`, redesigned 2026-12-06)**: standalone top row (`.live-head`: 32 pt Bloub avatar on the left + strictly **single-line** borderless Chinese status/summary on the right at `--live-font`, 15 pt / Mac 14 pt, regular weight, locked to `height: var(--live-head-h)` / `white-space: nowrap` — never wraps to 2 lines, the user 2026-12-07 — with `live-row-shimmer` while working) and an independent three-state hairline card (`.live-card`, `--r-card` 22 px continuous corners, flush-left 16 pt icon column, `--live-row` 26 pt / Mac 22 pt matching body line-height) directly below:
  1. **No card** (`.no-card`): resting without active progress, working before the first tool call (with no progress), or whenever collapsed. `.live-card` animates `height`/`margin`/`padding`/`opacity` smoothly (`--t-slow`) rather than snapping `display: none`.
  2. **Progress card**: shown expanded while working whenever `shouldShowProgress` is true, drawing `progressRowHtml` at unified `--step-row: 26px` (Mac `22px`) and `--step-font: 15px` (Mac `14px`) matching Steps; **auto-collapses whenever the agent stops working (resting/waiting/idle)** and can be expanded or collapsed anytime by tapping the 32 pt Bloub avatar (`.live-avatar`).
  3. **Steps card**: shown expanded once a turn makes its first tool call (when no `progress` is active), holding up to **5** recent steps (newest on top), with Thinking rows carrying the `lightbulb` icon, running tool calls replacing their left 16 pt icon slot with `.spinner.sm`, and **no shimmer** on Step rows; tapping `.live-avatar` collapses/expands the Steps card without opening the Reasoning Sheet (tapping the summary text or card still opens Reasoning). Right-clicking (Mac / iPad trackpad) or long-pressing (iPhone / iPad touch) `.live-avatar` — whether working or resting — opens the native system `AgentMenu` via `NativeMenu` without toggling the card, selecting text, or opening Reasoning.
  `runner/live_summary.py` triggers for **both tool calls and pure-thinking turns** (counting each thought paragraph as one step so multi-paragraph reasoning chains keep updating smoothly), gated strictly on the agent's `.live-avatar` being visible in the viewport (`IntersectionObserver` → `liveAvatarVisibility` → `/v1/presence` `live_sessions`), enforcing a unified iPhone full-width single-line budget (`14–19` CJK chars, hard gate `<= 20.5` CJK width with semantic clause extraction and lightweight compression fallback so iPhone 390 pt renders rich, complete single-line phrases without ellipsis). Once a live summary arrives it replaces raw thought lines beside the avatar with shimmer; errors and stops (`正在停下来` / `已停下` / `等了太久没回应`) replace the head line in place.
- **Avatar side status** (the user, 2026-12-06; `avatarStatus`, `.live-status`): single-line borderless Chinese status right of the resting avatar in `.live-head` (both when bare and when resting with a Progress card below; quiet `--ink2`, weight 400, no shimmer). Priority:
  1. Active background tasks (`background_tasks`): `[hourglass] 等 <title> 完成 HH:MM` (tap opens member/step).
  2. Trailing silent turns + optional upcoming wake: `刚和 [A] 对了一下 HH:MM` / `刚看了一眼 HH:MM` (+ `，等 HH:MM <title>` when `nextWake` is set), keeping Agent capsules and `pastStampHtml`.
  3. Upcoming scheduled wake (`next_wake` + `next_wake_title` from board `post(at)`): `等 HH:MM <title>` (or `等 HH:MM 再回来继续` when untitled).
  Truly idle shows the bare 32 pt resting avatar alone.
- Progress: in-chat progress rows draw with `progressRowHtml` (16 pt state mark, `--step-font` 15 pt / Mac 14 pt matching Steps, `--step-row` 26 pt / Mac 22 pt, 20 pt output/agent capsules, no group title, non-expanding); the Overview shows each group's title and done/total header only when there are multiple non-empty groups (`WorkProgress.showsGroupHeaders`; a single group renders its step rows directly, the user 2026-12-07, app-bugs#248), with 17 pt type and taller 32 pt rows (`PaneOverviewView.stepLine`). `design-lint.js` checks `--step-row === --live-row`, `--step-font === --live-font`, the shared mark/capsule sizes, and the single-group header guard.
- Agent named in a reply: the agent span (see "Agent span").
- **Consecutive errors collapse into one** (the user, 2026-12-04, app-bugs#68): consecutive `error` items within a turn (including retries separated only by folded `thought`/`tool` process steps) merge into a single `.block-failure` (or a single red row in the live card for a failed latest turn), showing the final error message and a quiet `×N` capsule count badge when `N > 1`. Single errors stay plain with no badge, and separate turns keep their own source line and timestamp. `ONLY=failure` / `ONLY=gate` in `scripts/web-shots.js` checks transcript collapse, live-card collapse and `live`→saved DOM stability.
- **Turn source line** (the user picked A, 2026-12-02, unified with timestamps as A, 2026-12-03; `renderSourceHtml`, `.turn-source`): a turn the user did
  not start opens with one quiet line in `--font-sub` gray (`--ink-quiet`, matching `.user-time` and `.user-from`): a quarter-circle arc rising from the text's left edge to the line's middle, just short of the chip, then only what started it,
  then its `HH:MM` clock time. Another agent's post (a spawn brief
  too): that agent's span (the same capsule as in the text), no title; a tap opens that agent's conversation, like a chip in the text. A wake-up it set itself (`at` post to itself)
  or its own timer/cron: an alarm glyph. Its own background job reporting: a terminal glyph. Any post of swarmd's own (a failed turn, a reported bug, any notice): the Agentix mark (the app icon's pointer) and System, never told apart, not a link. A sender the app cannot name shows nothing, never a gray dot with a raw id: the line keeps only its time. An agent reply 5 minutes or more after the previous visible message without a new source (for example a mid-turn pause or a long tool run after the user's message) uses the same left-aligned arc plus clock time (`.turn-source.turn-time`); the first reply right after a source line does not repeat it on the same day. No words beyond names, System and the time. With Show Agent
  Messages on, the post's own card opens the turn instead (glyph sources still show their line).
- Press feedback for web controls: `Web/press.js` assigns it by selector (liquid for glass
  buttons, row, dim, field). A new web control joins one of its lists.
- **Composer (`Web/composer.js` + `ChatWebHost`, redesigned 2026-12-07 after Apple Messages iOS 26 / macOS 26)**:
  single-row Liquid Glass layout with two bottom-aligned sibling glass elements (`--composer-h` 44 pt on iOS/iPadOS, 36 pt on Mac; `--composer-gap` 10 pt / 8 pt):
  - **Left:** standalone circular `+` glass button (`.plus-btn.glass`) opening the native system menu (`Photos`, `Files`, and `Model` submenu for engine/family/effort on both Chat and Home; `⌘K` Command Center also switches models).
  - **Right:** single Liquid Glass capsule (`.composer-box.glass`, `--composer-r` = half of single-line height: 22 pt iOS / 18 pt Mac, staying 22/18 pt smoothly as text wraps up to 8 lines with no inner grey box).
  - **iPhone soft-keyboard horizontal expansion:** at rest (`--rest-inset`: `clamp(20px, var(--screen-radius) - 27px, 30px)`, ~28 pt on iPhone Pro) `+` and the capsule nest concentrically inside the screen's bottom corners; when the soft keyboard appears (`html.keyboard-open`), side padding tightens smoothly (`--t-slow`) to `--pad-x` (16 pt), widening the capsule horizontally to align with the keyboard's top edge (+10 pt gap) while keeping `.composer-dock` fixed via `--vp-h` / `--dock-height`.
  - **Right-end action state machine (the user picked A/A/B, 2026-12-07):**
    - Empty + idle: SF `waveform` button (tap for hands-free dictation; 280 ms press-and-hold anywhere on the capsule for 3-way magnetic hold voice).
    - Non-empty (text or attachments): `waveform` hides and is replaced by the horizontal `--accent` blue Send capsule (`38×28` pt iOS / `30×24` pt Mac, white bold `arrow.up`, concentric with outer `--composer-r`). Dictation remains available via 280 ms press-and-hold anywhere on the capsule (excluding `.send-btn` and yielding whenever a non-collapsed text selection exists).
    - Working + empty (Chat): `waveform` and dark circular Stop (`stop.fill`) sit side-by-side; typing or attaching replaces both with the blue `arrow.up` Steer button.
  - **Voice recording:** keeps the exact single-row capsule height (`44`/`36` pt) until transcript text arrives (expanding smoothly above the wave bar without moving sideways), and preserves build 437's 3-way magnetic hold snap (left `■` stop-to-edit, right blue `↑` send, floating Liquid Glass `✕` above).

## Dividers

The new macOS plays the header down and rarely draws lines (the user, 2026-12-03: "新版的这个 macOS 的设计，
它是比较少，就是大量使用分界线的"; "我们可以使用卡片一样的，效果比较好").

- **Areas are cards.** Set one area apart from another with a card: a rounded block (`--r-card`,
  `Corner.card`) a step off the background (`systemGroupedBackground`-like `--card-bg`), 12 in from the
  window's edges, never with a line.
- **A vertical divider, if one is unavoidable, runs the window's full height,** from the very top
  through the toolbar to the bottom. It never stops under the header: the header is part of the
  content, not a band of its own.
- `design-lint.js` fails on a hairline `border-left`/`border-right` in a style sheet; a line that does
  run the full height carries `design-lint: allow (full height)`.

## Channels page

The third page above the chats (Wiki, Environment, Channels), `ChannelsView` over `Web/channels.html`,
data from swarmd's `GET /api/agents`, `/api/channels` (with each channel's `recent` posts) and
`/api/posts` (with `to`; `before=<seq>` pages back). Redesigned in three panels with the user on a live
prototype (2026-12-03, "分成三个面板"):

- **Top: the channel list, then the sequence diagram.** The list holds All Channels and every channel
  with posts in the selected time range (`Last 24 Hours`, `Last 3 Days`, `Last 7 Days`, `Last 30 Days`),
  the busiest first, with no times ("按照它的规模来排序"); a channel quiet all that time is not listed. The diagram runs left to right like a sequence diagram: one lane
  per agent, each post a dot on its sender's lane with an arrow to each addressee's. **An agent keeps
  its lane** ("每一个程序依然占据一个甬道"), but the lanes reorder to the window in view, the agents
  posting and written to most there on top, with a short slide. About seven rows show (five on the
  iPhone) and the lanes never scroll up or down; the names and marks sit at the right edge, the newest
  moment in view.
- **Bottom left: the graph.** A live force-directed graph (drag marks, pan, pinch or ⌘-scroll to
  zoom, a tap on a mark opens its conversation) in metro lines: straight and 45° links, one rounded
  bend, the channel's in its agents' colors, the rest thin grey track. The gap around a mark follows
  the mark's own outline, not a circle (16:29). A settings card at its lower left, like Obsidian's
  graph settings: which agents show (Top Level, Cross-Team, All), agents without posts on or off,
  Show the user on or off (default off; passes `?user=1` to `/api/channels` and `/api/posts` to overlay
  the user's messages and replies when enabled), and sliders for repulsion, link length and mark size,
  kept across visits. Beside the settings
  button sits a capsule time-range switcher (`24h`, `3d`, `7d`, `30d`, default `3d`, persisted across
  visits; the user, 2026-12-04, app-bugs#81) that refetches `/api/channels?hours=<N>`, updates both the
  channel list and the force graph (excluding older loaded posts outside the window from graph nodes
  and links), and refits the graph.
- **Bottom right: the posts in full,** Markdown and all, the newest at the end where it opens.
- **One current post across the panels:** scrolling the diagram or the posts moves the other to the
  same post; the posts in view are a band on the diagram and light their senders, addressees and
  links in the graph. Scrolling either back near its start loads the posts before (as far back as
  the board goes).
- **Sub-agents fold into their parent** (the user, 16:17, one agent had 158 workers in its channel): a
  sub-agent that only talks within its family is drawn as its nearest shown ancestor in the diagram
  and the graph; one that writes to or hears from anyone outside keeps its own place. The posts
  still name the real sender.
- **Layout:** Mac and iPad, the list and the diagram on top, the graph and the posts below, every
  area a card or paper (no dividers); narrower wide windows split the lower row half and half. The
  iPhone stacks the diagram, the graph and the posts and picks the channel from the toolbar's
  `.principal` menu. The Mac's trackpad pinch, which Catalyst keeps from the page, reaches the graph
  through the app's own pinch recognizer (`PageWebHost.passPinch`, `Page.pinch`).
- **Performance:** the page stays at 60 fps with thousands of posts loaded: the diagram draws only
  the stretch around the view in a view-sized SVG, no transitions on its shapes; the posts use
  `content-visibility`; new posts are appended, never a re-render of the list.

## Page transitions

One transition for every large area whose content is replaced or takes time to load (the user,
2026-11-30: the two things he never wants to see are a page that goes black and then appears, and
a tap after which the old page stays and then snaps to the next; "还是使用淡入淡出吧"). This
replaces the one-frame swap of builds 281 to 308.

- **Out at the tap.** The old content starts to fade right after the tap (`Motion.leave`, 0.15 s,
  ease-in): in the same frame for native areas, and for a web view as soon as the page has taken
  the new content, within 0.3 s at most. It never waits for a load.
- **In when ready.** The new content fades in once it is laid out, scrolled to its place and painted
  (`Motion.arrive`, 0.2 s, ease-out). When it is ready before the old one is gone the two overlap,
  which reads as a cross-fade; it never waits for the fade-out to finish.
- **Opacity only.** Nothing slides, scales or settles. Content is laid out while invisible, so no
  layout is ever seen running (no initial layout animation).
- **Paper between, never black.** What shows between the two is the page's own background
  (`Color.paper`, the pages' `--bg`), never the window behind or a white web view.
- **Chrome stays.** What is the same before and after does not fade: the composer, the title
  label, toolbars, the pane's bar. The title changes at once.
- **Pictures too.** An image in a chat that had to load fades in when it comes (`.arrive`); one
  shown before, or smaller than 48 pt, just shows.
- **Pictures keep their place.** A picture in a message takes its final size before its bytes
  arrive, from the `w`/`h` the runner (or the composer, for your own) gives it, so the conversation
  never changes length while it loads (the user 2026-12-02). Pictures are kept on disk by the hash of
  their bytes (`MediaItem.key`, `swarm://media/<key>`), so a conversation opened again shows them at once.
- **Placeholders wait.** A spinner shows only when the wait passes 1 s (`Motion.wait`), fading in;
  the content that replaces it fades in the same way. No skeletons.
- **Slides stay slides.** Drawers, the iPhone push stack, sheets and the pane opening keep their
  own motion; what loads inside them follows the rules above.

Where it applies: a chat to another chat, Home and New Chat, Wiki and Environment, the pane's pages
(Overview, Board, a worker, a web page, an artifact, a file, the reel) and another chat's Overview,
the chat list's first load, a chat or artifact still loading. Not for small changes in place (a
row, a card's content, streaming text), which keep their own rules.

How to build it (use these, do not write another):
- A web view that swaps its whole content (`ChatWebHost`: chat, Home, Board, map, artifact): give
  the content a key in `swap(to:)` before sending it and call `armSwap()` after. On screen, a still
  picture of the old content (without the composer, which stays live) fades out over the page; off screen, the web view stays hidden until
  the page has painted and then fades in. A chat's transcript fades in by itself on `arrived`
  (`#root.arriving` in app.css).
- An area SwiftUI swaps in one frame: `.fadeSwap(key)` on a container that outlives the swap
  (the main column in `Detail`, `SwarmPane`).
- Native content that loads: `WaitSpinner` as the placeholder, `.transition(.arrive)` on the
  content under `.animation(Motion.arrive, value:)`.
- In a page: `.waits` on the placeholder, `.arrive` on what replaces it (tokens.css).

## Behavior rules

- **Liquid Glass presses** brighten and grow slightly, native or via `press.js`. No haptics on ordinary presses. Haptics are reserved for two physical threshold gestures: swipe-to-quote crossing 60 pt (`.light`) and press-and-hold voice input (`.medium` on hold activation, `.selection` switching between left/right snap, `.light` entering outside cancel).
- **Swipe to quote** (the user, 2026-12-01, like Telegram's swipe to reply but per block): a block of a
  reply (paragraph, list item, heading, table row, a whole code block, a displayed formula as its
  TeX; the user's bubble and an inbox message as a whole) dragged left follows the finger 1:1 up to
  60 pt, then rubber-bands; a round reply mark fades in at its right. Crossing 60 pt gives one light
  haptic (the only haptic in the app); letting go past it adds the block to the composer as `> `
  lines (the Reply path), once per block, in the order swiped, without raising the keyboard. Below
  60 pt nothing happens. It springs back either way. It never takes a vertical drag, the 56 pt edge
  strips (drawers), a selection, a link or chip, or a code block, table or formula that can still
  scroll left. Mac and iPad trackpad: the same from a two-finger swipe (`app.js` swipe section).
- **The conversation never gets shorter while a turn runs.** Room that content gives up (a work
  area resting, a progress list folding, the composer after a send) is held by the spacer under the
  transcript until new content fills it, so nothing above the end moves: through the whole turn and
  through the moment a card collapses. The spacer is never blank space the reader is left with
  (app-bugs#97, Mac build 414: 385 pt stood between the resting avatar and the composer). It holds
  only what the screen can see: scrolling up cuts away the rest in the same event, so nothing on
  screen moves and coming back down lands on the conversation's end, never in blank space. Room
  that was never content's to give takes no spacer at all: text reflowing at a new window or pane
  width, and a draft box getting shorter by itself, hand it straight back (a send keeps it for the
  moment the sent message takes to arrive). Once the turn is idle and still (nothing working or
  leaving, the reader not scrolling), the spacer eases to nothing, a few points a frame
  (`easeFloor` in app.js). Regression gate: `runFloorSpacerTest` and `runCollapseJumpTest`.
- **The reasoning card gives way as the reply starts:** the reply's first words appear in the same
  moment the card collapses, never a gap and never both at full size.
- **Stop answers at once:** the stop button spins and the reasoning card's newest line becomes
  Stopping (the send's times freeze), then Stopped with how long it took; the card keeps it until
  the next message. A stop the runner refused turns that line red.
- **No phase waits forever:** a send phase that runs past its limit (Sending 30 s, Starting 2 min,
  Preparing 90 s, Waiting for first token 5 min) turns red as Not sent / Couldn't start /
  No response / No reply with its time, and the chat is loaded again once; a late step still
  moves the card on (the user 2026-11-30, "这个 preparing 感觉永远不会结束了").
- **The composer never lags the page.** Fixed web boxes (composer dock, its mask) are placed at
  `top: calc(var(--vp-h) - <their own height>)` (`--dock-height`, `--composer-mask-height`, set by
  `composer.js` before paint) and take `width: var(--vp-w)` (`Web/viewport.js`), never
  `right:`/`bottom:`/`inset:` (the lint fails on them): WebKit places fixed boxes by a viewport rect
  that arrives after a size change (pane, New Chat, keyboard), seconds late on a busy Mac, so the
  composer sat at the old size while the transcript had moved on (the user 2026-11-30, "第 N 次").
  No transform to place them either: hung from `top: var(--vp-h)` and moved up by
  `translateY(-100%)` (the lint fails on it), the glass was cut off at the bottom safe area, 13 pt
  short of the box (the user 2026-12-01, the recording panel's edge ran through its buttons), and
  `top: 0` with a translate down gave the dock's buttons 774 pt tall accessibility frames.
- **Report a Bug** (2026-12-02): ⇧⌘B, Help > Report a Bug, the command center, or a shake on iPhone and iPad
  opens one native sheet (`BugReportSheet`): the screenshot taken before it opened, one field, a mic for a
  voice note, Cancel and Send. Nothing in the app advertises it.
  The shake has to be deliberate (the user 2026-12-06, app-bugs#179: "手机塞兜里直接就触发了"): the app reads the
  accelerometer itself (`ShakeMonitor`, 30 Hz, only while the app is active and no report sheet is open) instead
  of UIKit's `.motionShake`, and `ShakeDetector` fires only on three swings of 2 g or more in alternating directions
  within 0.8 s. A knock, walking, a slow sway or a gentle wobble never opens it; it listens only 1 s after the app
  becomes active or the sheet closes, and stays quiet 2 s after a shake. No proximity sensor (turning it on blanks
  the screen). `scripts/shake-detector-tests.swift` holds these cases.
- **Usage shows what can run out** (the user picked A, 2026-12-02): one section per account (Claude,
  Antigravity); only the limits that actually bind are full rows (Claude: week and Fable week;
  Antigravity: Gemini week), everything else folds under one Other Limits row. The runner marks
  them (`key`), the app never decides.
- **Scroll bars hide themselves** (overlay scrollers that appear only while scrolling, also on the
  Mac with a mouse attached).
- **Time stamps** (the user picked A, 2026-12-03; refined 2026-12-06): centered headers (`.time-sep`) mark day boundaries only (`Yesterday`, `Today`, weekday or date, never clock times) — once at the top if the conversation starts before today, and whenever the calendar day changes — in quiet `--ink-quiet` (`12px` iOS / `--font-sub` Mac). Clock times (`HH:MM`) stay beside their content at `--font-sub` `tabular-nums` in `--ink-quiet` (never outweighing day headers): left-aligned with the source arc for agent turns (`.turn-source` / `.turn-source.turn-time`, after a 5-minute pause or a new source), and right-aligned above the user's blue bubble (`.user-time`, after a 5-minute pause or a day boundary). The avatar side status dates what already happened at the end of its line (see "Avatar side status", past-event stamp).
- **Reading width** (the user, 2026-12-01: the iPad column was much wider than the Claude app's):
  on wide iPad and Mac windows a conversation's text stops at `--read-w`, about 37 CJK or 75 Latin
  characters a line (the Claude app's 639 pt measure at 17 pt), centred, and the composer and queued
  messages take the same column so their edges line up with the text. Tables and code wider than
  that scroll inside their own box; the page never scrolls sideways. Narrow layouts never reach it.
  The Mac keeps its own wider column (756, the 820 it had before; the user 2026-12-02: the iPad
  measure scaled to the Mac was "太窄了"), not the iPad's measure at Mac type.
- **Earlier messages come by themselves** (app-bugs#130, iPhone build 425: "这东西应该自动展开才对"):
  scrolling up to within a screen of a conversation's top loads the page before it, as a short
  conversation (under two screens) always did; one request at a time. While it loads, the slot at
  the top holds the shared spinner (after 1 s, "Placeholders wait"); the Earlier messages button
  shows there only when a request brought nothing for 8 s or twelve pages came without the reader
  scrolling. The slot keeps one height either way. Older items never go in while a finger or its
  momentum still moves the page: they wait off screen until it settles, then go in with the text
  being read held in place in the same frame (also when the first block on screen gives up its date
  line). Regression gate: `runOlderAutoloadTest`.
- **A page's first line sits under its bar.** Every web page in a pane or drawer page clears the
  status bar and its floating bar (the iPhone drawer's back button and title label), whatever safe
  area the web view itself reports: `ChatWebHost.minTopClearance` is the whole distance from the
  screen's top edge, and the host subtracts the web view's own `safe-area-inset-top` (iPad
  `MemberPane`, iPhone `PhoneMemberPane`).
- **Spacing & Claude-matched typography in the transcript** (the user, 2026-12-06; switched to Option C Claude-matched density after trying Option B on device, 2026-12-07): iOS uses Claude's exact unified `1.40` leading across both user bubbles and borderless AI Markdown prose (`23.8pt` at `17pt`; user bubble `padding: 8.5px 14px`, `padding-left: max(52px, 24%)`), while Mac uses `--line-user: 1.42` (`padding: 7px 12px`) and `--line-prose: 1.46` (`20.4pt` at `14pt`) to keep wider desktop lines readable. Prose blocks keep compact CJK density (`.md p` / list margin `.45em`, `6px` iOS / `5px` Mac list item spacing, `24px` iOS / `22px` Mac list indent, unified `600` Semibold `.md strong`, asymmetric heading margins anchored to the section below, and `2.5px` quiet quote rule with `8px 0 10px` iOS / `8px 0 9px` Mac margins). Never apply
  `text-wrap: pretty` or `balance` to `.user-text` or `.md p`: WebKit balances whole CJK paragraphs
  across every line, making consecutive paragraphs and bubbles fluctuate irregularly in width. Turn
  rhythm separates new turns (`28px` above `.block-user` with the `8px` slot gap) while keeping a
  prompt and its reply close (`12px` below the tail) and clustering consecutive user bubbles `4px`
  apart. No blank space is reserved under a finished turn (the spacer that held a collapsing card
  eases away once the turn is idle, see "The conversation never gets shorter while a turn runs").
  Regression gate: `runUserBubbleTest` in `scripts/web-shots.js`.
- **iPhone composer** stays the full composer (toolbar with +, model, mic, send), with or
  without the keyboard: no one-line capsule, no grabber, no swipe to grow. Resting at the bottom it
  is concentric with the screen corners; above the keyboard its corners are smaller and it reaches
  almost to the screen's edges (6 pt), in line with the full-width keyboard. Model opens a
  native menu on every platform; recording never changes the composer's size. Send is a bare paper
  plane, not a filled circle.
- **No location or folder picker in the composer** (the user, 2026-12-04: "以后不会有除了 cloud/home 以外的 agent 启动点"):
  every new conversation launches from the cloud Home (`~`), so New Chat omits the location/folder
  chip and folder menu and sends no `cwd` on `POST /v1/sessions`, and the in-chat composer toolbar
  also drops the location chip (existing chats keep opening as before and still show `Folder` in
  Details when present). `WebTab.shortMachine` remains for localhost/file tab titles in the right pane.
- **Composer copy and voice** (the user, 2026-11-30; press-and-hold three-way snap approved Design A, 2026-12-06): the placeholder is "Ask anything" everywhere. The
  model button shows the model's name only, never its thinking effort (that is in the menu). While
  recording the field keeps its background from the first moment, before any word. Tap the mic for
  hands-free recording (`[✕ | wave | ■ | ✈]`), or press and hold the composer (280 ms, 12 pt slop)
  for three-way magnetic snap using the exact same icons and sizes with no adjacent text labels:
  left half snaps to Stop (keeps transcript in the input), right half snaps to Send (sends on release),
  and dragging outside the composer above or to the sides floats a circular Liquid Glass `✕` above
  the dock (out of flow, `--dock-height` unchanged) to cancel and restore the prior draft. Hysteresis
  is ±14 pt across the 50% split and box boundary; the bottom edge never cancels; initial touchdown
  within 26 pt of center biases to Send. Empty or unfocused drafts allow holding anywhere on the
  composer except `+`, model chip, and an enabled Send button; focused non-empty text reserves the
  text area for native caret/selection/paste while keeping the bottom toolbar and mic holdable (and
  mouse/iPad trackpad never hijacks non-empty input or uses `setPointerCapture`, `app-bugs#60`).
  Direct touches are tracked at `UIWindow.sendEvent` by `VoiceHoldTouchMonitor` (completely outside
  `WKWebView` / `UIGestureRecognizer` failure graphs, `app-bugs#186`/`#197`, locking transcript scroll
  and suppressing `DrawerPanGesture` while held); Mac/trackpad uses Web Pointer Events. On touch alone the
  stop button (or left-snap hold release) ends recording without focusing the field (no keyboard), and tapping trailing space after the text places the caret at the end (`app-bugs#187`); a tap on the field during recording ends it and
  goes on to edit. With a keyboard (Mac, or a keyboard attached; the user, 2026-12-01) Enter, ⌘D and the
  stop button end recording, keep the text and put the caret at its end; a second Enter sends.
  Escape cancels voice recording from anywhere in the window (captured natively like Return, since
  blurring the composer on voice start stops WKContentView from forwarding plain Escape), restores
  the prior draft and returns the caret to the composer when a keyboard is attached (the user, 2026-12-04).
- **Keyboard shortcuts** (the user, 2026-12-04):
  - **⌘P** opens/closes the command center (replaces ⌘K; system Print is removed); **⇧⌘P** opens it
    in `>` commands mode and **⌘O** opens it in `@` agents mode, both with the caret placed after
    the prefix (unselected, never overwritten on the first keystroke).
  - **⌘F** focuses Search Chats (replaces ⌥⌘F; system Edit > Find is removed).
  - **⌘I** toggles the right pane (Members/Overview); **⇧⌘I** toggles the focused agent's Details
    sheet open and closed.
  - Chat actions use **⇧⌘** rather than ⌥⌘ where free of system conflicts: **⇧⌘A** Archive,
    **⇧⌘R** Rename, **⇧⌘S** Move to Section, **⇧⌘C** Copy ID, **⇧⌘I** Details.
  - **⌘W** closes only the open right-pane subpage and never closes the main chat window (system
    File > Close's ⌘W is removed; the Mac Settings window handles its own ⌘W and Esc).
  - **⌘⏎** submits the focused Question Card's free-form input when one has focus, otherwise queues
    the composer draft.
  - **⌘.** is enabled only while the target agent is running and routes through the active page's
    stop flow so Stopping feedback shows immediately.
  - **Active pane routing** (`SwarmRouting.isPaneActive`): live keyboard focus
    (`containsFirstResponder`) always beats the last-interacted `paneFocused` fallback, so shortcuts
    like ⌘D never fire in the right pane while the cursor is in the main column (app-bugs#70).
  - Every modal sheet, including Markdown source (`MarkdownSourceView`), closes on Esc.
- **The cursor waits in the composer** wherever typing needs no on-screen keyboard (the user,
  2026-12-01): at launch, on New Chat, on every way into a chat (list, ⌘1…9, ⇧⌘[ ], command center),
  and when the command center, a sheet or a prompt closes. Enter while no field has the cursor sends
  the draft. Letters typed then are not moved into the composer: they would skip the Chinese input
  method. On touch alone nothing takes the focus.
- **Command center order** (the user, 2026-12-01): a much better text match (the whole name, or the
  start of its words) comes first; within the same match, what is near comes first: commands on the
  agent at the left of the field, then agents pinned in the chat list, then its own group, then
  everything else; recent use lifts a row by one step at most. Rules and tests in
  `Swarm/PaletteRank.swift` only, never weights elsewhere.
- **The composer's @** (the user, 2026-12-01) lists every agent on the board, its own group first, then
  pinned, then the rest (`PaletteRank.mentionPoints`); the draft shows names, never ids. No file
  mentions. A leading `@` is a normal mention like one anywhere else in the message: it stays in
  the text (rendered as an agent chip) and sends to the current conversation, never redirecting to
  another agent (the user, 2026-12-03). ⌃N and ⌃P move through every keyboard list as ↓ and ↑.
- **Copy ID copies the agent's board id as a mention**, `@workspace`, ready to paste into a message
  (the user, 2026-12-04); an id that already starts with `@` is never doubled. Every entry (agent menu,
  ⇧⌘C, command center, menu bar) copies `AgentFacts.copyableBoardID` (`Swarm/BoardID.swift`, tested
  by `scripts/board-id-tests.swift`), never its own `"@" + id`. A conversation that is not on the
  board has no Copy ID. Nothing copies a conversation id (the user, 2026-12-01).
- **The caret hides while the transcript scrolls** under a focused composer on iOS, iPadOS, and Mac
  Catalyst (it otherwise rides with the transcript until the scroll settles; triggered on both
  drag/deceleration and wheel/rubber-band `contentOffset.y` motion via `CaretScrollPolicy`,
  app-bugs#256).
- **Edge swipes** (the user, 2026-12-01: the old 32 pt strip was "clearly too small"): a sideways
  swipe starting within 56 pt of either side (`Space.edgeSwipe`) opens Chats (left) or the right
  pane (right), and pops or closes a pane over a page that scrolls sideways. Nothing in a page takes
  a touch that starts there, swipe to quote included.
- **iPhone right drawer** is a push stack (Overview, then worker, page, file); Back and the left
  edge swipe pop it. Worker chips open in the pane or drawer, only the coordinator opens as the main chat.
- **Drawer depth** (the user, 2026-12-06, after the Claude app: "更明显的边界感和层次感"): what slides
  over something else reads as on top of it. On the iPhone the chat pushed aside by Chats is a card
  with the screen's continuous corners (0 when closed, the screen's own radius when out), a
  hairline edge (`Depth.edge`: faint dark in light mode, faint light in dark mode, where a shadow
  on black does not show) and a short shadow cast onto the list (`.depthShadow`); the right drawer's
  leading edge gets the same hairline and shadow while it slides over the chat. The card stays
  paper and is never dimmed, and the list under it keeps its own background. Edge and shadow reach
  full strength in the first third of the slide. The shadow is drawn by a plain shape behind the
  card, never by the page itself, so a drag does not render the chat off screen every frame.
- **Links open in the system browser** (the user, 2026-12-03): a tapped `http(s)` link in a message,
  post, progress output or the Overview opens in Safari (or the default browser on the Mac). Only
  `example.com` and its subdomains, localhost and private addresses, and Tailscale machines (100.64/10,
  bare machine names, `*.ts.net`) open in the built-in viewer, as do `file://`, `machine:/path`,
  conversation and artifact links. One rule, `LinkRoute.opensInApp`, asked by `Nav.openWeb`; never
  decide it per place. An outside link's menu has no second "Open in Browser".
- **Local links open on the agent's machine** (the user, 2026-12-03): `localhost`/`127.0.0.1` links and
  `file://` links (images, text, HTML/PDF pages) open on the machine the linking conversation runs on
  (swarmd names it in `X-Agentix-Machine`, `API.machine(of:)`), never by default on the main machine.
  A link can name its machine itself: `file://cloud-host/abs/path` or `cloud-host:/abs/path`. A
  localhost or file tab shows the machine's short name first ("gce / Channels", `WebTab.shortMachine`),
  so the same `localhost:8979` on two machines never looks alike.
- **Any agent opens in any chat's pane** (the user picked "A 任意打开", 2026-12-03, app-bugs#31): a
  worker of another group opened from a chip stays in the pane beside the current chat; the pane's
  Overview and Board stay the current group's. It falls back to the Overview only when the
  conversation no longer exists (`SwarmRouting.keepsMemberPane`), never because a member list refreshed.
- **Scan card** (top of the Overview, `AgentScanCard`; the user picked "A 扫描名片" on 2026-12-01 and
  refined to the compact 152 pt precision HUD on 2026-12-06, app-bugs#237): the agent the pane is
  about (the conversation in the main column), not the whole swarm, inside the standard
  `OverviewCard` (no Liquid Glass) with a soft radial ambient glow of the mark's color behind the
  left 3D wireframe. Motion is tiered by agent state (pausing only when Reduce Motion is enabled,
  the app is in `.background`, or the agent is `.stopped`, so visible unfocused Mac windows keep
  animating; app-bugs#259): while `working` or `speaking` (30 fps), the 3D pillow wireframe runs a
  C1-continuous self-check cycle (360° diagnostic spin -> additive luminous laser scan with zero
  dimming -> smooth node sync -> soft 2.0 s breathing matching `Bloub.pose`); while `watching`,
  `idle` or `asking` (18 fps), it keeps a calm gentle breathing, subtle 3D drift and live 3D eyes
  (`watching` synced peering eyes, `asking`/`idle` natural 0.17 s blinks and micro-drift) rather
  than freezing. 3D eyes are wrapped onto the front pillow surface in 1:1 sync with the agent's
  regular avatar gaze, expressions and 0.17 s blinks. On wide panes (`>= 460 pt`, Mac/iPad) it uses
  a centered 640 pt 3-zone layout (wireframe left, compact 45° bars middle, `Age`/`Cost` column
  right, 136 pt tall on Mac Catalyst); on narrow phones (`< 460 pt`, 152 pt tall) unbounded scalars
  sit cleanly in the left corners without fake bars (`Age` since `SessionInfo.created` top-left,
  metered API `Cost` bottom-left, hover for per-model breakdown). On the right/middle, 3 bounded-scale
  metrics (`Cache Hit`, average `First Token`, `Context` in tokens) connect to live 3D surface pins
  via exact 45° leader lines feeding into crisp 4.5 pt rounded bars with quarter ticks and 2.5 pt
  separated stepped-opacity segments on `Context` (sorted descending, `< 2.5%` slices folded into a
  single tail segment; hover for breakdown by kind). The cost is the
  current session's own, priced call by call so a session that changed model adds up right, and it
  is never a bill (Claude Max and Google AI Ultra are subscriptions); a model the runner has no
  price for is priced at its engine's default and the figure reads "~$1.24". Small sums keep three
  digits ("$0.042") rather than round to "$0.00", and the whole working time stays in Details. A tap
  opens Details. No name or "doing now" line, never the model, and no Parent/Started rows
  (the user, 2026-12-04, app-bugs#85: those live in the Agents list below). No swarm-wide map or rail
  strip any more.
- **Progress in the Overview** is the focused agent's own (a parent's progress shows only as the one
  step it gave this agent, on the parent's row). A single non-empty group hides the group title and
  done/total header row so the card opens directly with its steps; only multiple non-empty groups
  show per-group headers (`WorkProgress.showsGroupHeaders`, the user 2026-12-07, app-bugs#248). A step
  is always one line ("换行很讨厌"): the agents' names and the output's title beside it where the
  whole line fits (Mac, iPad), marks and an icon otherwise; the step opens to the names.
- **Agents and Archived:** under Progress, "Agents" lists the parent first (a Parent tag, and the step
  of the parent's progress that names this agent), then every regular worker and direct subagent this
  agent started, also those a step of its progress names (the user 2026-12-03 & 2026-12-04, app-bugs#85:
  one unified list of workers and subagents), pinned workers first (pin order, as in the chat list),
  the rest by the time the row shows, newest first, lightly lifted for agents the user opened often
  (`AgentOrder`). The order is taken when the Overview appears and on a post, a state change or a
  member coming or going, never while an agent streams. Each row is two lines: the name, then the
  brief title (the parent: the step that is this agent's; a direct subagent: a Subagent tag, its
  newest step and how long it has run); no line of what a regular worker is doing now. Second-level
  subagents started by a child worker hang beneath that worker's row on `SubagentStem`. Its archived workers are under "Archived", folded. Archived is one flag: the
  same worker is archived in the chat list and listed there; the user sets it from the agent menu, a
  lead with the board's `update(archive)`. There is no separate "stopped" state (the user 2026-11-30).
  An archived agent cannot be pinned (the user 2026-12-03): archiving automatically unpins it,
  unarchiving or waking it does not re-pin it, and the menu/command center hide Pin on archived
  agents. Archiving is passive (the user 2026-12-03): it never interrupts a running turn; a working
  agent finishes its current turn first and is archived and unpinned when the turn ends (a new
  post or message arriving meanwhile cancels the pending archive).
- **Environment page** (what the agents' runtime container holds; Tools grew into it, cloud-move,
  the user picked A, 2026-12-03): a native segmented control in the title bar, Plugins, Repositories,
  Settings (`.principal` on iPad, centred titlebar overlay with `.macTitlebarInteractive()` and
  `.toolbar(removing: .title)` on Mac Catalyst, `.safeAreaInset(edge: .top)` below the title on iPhone).
  Repositories and Settings edit swarmd's `environment` config file, written whole over the
  version read (a refused write is taken back and the file read again); what the container last
  applied (`/v1/configs/environment/status`) shows as the clone state of each repository and one line
  at the top ("Up to date on cloud"). A failed clone says git's own reason. Repositories is a list card
  with a detail card beside it (wide) or pushed (phone), like Plugins; Settings is one grouped column,
  no detail, its fields edited in place, Secrets with Edit/Done.
  A plugin the environment lists is switched there (`plugins[].enabled`, which the container applies);
  one it does not list stays the machine's own, switched through the runner.
- **Plugins** (the agy plugins, the user picked the tiles, C, 2026-12-03):
  tiles, two across on the phone and as many as fit wider, each with its icon, name, one status line
  (calls this week, Local, Off, or the failure in red) and its own switch; a failing tool comes first
  with a red ring, the selected one (wide) a blue ring. The detail is a card beside the tiles (no
  divider) or a pushed page on the phone: status with the day's checks, MCP Tools, calls, contents.
  It never waits on a reload: a switch flips its tile at once and patches only that tile from the
  POST's answer, a tool filter keeps the calls shown until its own arrive, a plugin opened again shows
  what it had while it refreshes. The runner reads plugin state from files, never `agy plugin list`
  (1.3 s a call). `ONLY=tools,environment node scripts/web-shots.js` (in the gate) checks all of it.
- **Subagents are their parent's hollow clones.** A subagent (agy's invoke_subagent, Claude Code's
  Agent) belongs to the tool call that started it, not to the board (the user picked this, 2026-11-30).
  Everywhere it shows it is its parent's mark hollowed out (`Look.hollow`, `Bloub.svg({hollow})`): a
  tint inside, the color as outline and eyes. In Overview's Agents list, direct subagents of the
  focused agent appear as rows alongside regular workers (with a `Subagent` tag, newest step and
  running time), while a worker's subagents hang under that worker's row on a right-angle line
  (`SubagentStem`) with their newest step and how long they have run; in the reasoning card its
  call's row carries the clone; its report is a
  received row with the clone. It is listed only while its call runs, opens read-only ("Subagent of
  …"), and never shows in the chat list, search, @ or as a plan owner. Its menu is Details,
  Open parent, Copy Session ID.

## Wiki page

Called Memory until the user renamed it, 2026-12-04 ("Memory 重命名成 Wiki 吧"): every label says Wiki (chat
list row, title, command center "Open Wiki", search), with a book symbol; the code keeps `Page.memory`,
`MemoryView`, `page: "memory"` and the runner's `/v1/memory` routes.

`MemoryView` over `Web/pages.html`, data from the runner's `/v1/memory/files`,
`/v1/memory/timeline` (the memory Worker's day timeline), `/v1/memory/status`, `/v1/memory/dream` and
`/v1/instructions`. the user, 2026-12-03: "上面时间线默认是这一天，也可以划拉一下选择一个范围。然后底下的左边是文件树，右边是具体内容"; 2026-12-05 picked Option A (syntax-highlighted Markdown source editor + tree-top Sidecar & weekly consolidation status).

- **No tabs:** one page, no Activity/Wiki/Instructions split. Under `Changes` sits `Sidecar` (live
  sidecar runner & weekly consolidation status), then the three instruction files (the user, 2026-12-04):
  Instructions for Agentix (`~/AGENTS.md`, every Claude and Gemini agent), Instructions for Gemini
  (`~/.gemini/AGENTS.md`), Instructions for Claude (`~/.claude/CLAUDE.md`), each with its own mark
  (Agentix blue, Gemini's gradient, Claude's orange).
- **Syntax-highlighted Markdown editor (shared by every Wiki file and the three Instructions files):**
  opening any file puts you straight into the live syntax-highlighted raw Markdown source (dimmed YAML
  frontmatter, dimmed headings/list markers, tinted `[stated]`/`[observed]`/`[inferred]`, inline code,
  and blue `[[wikilink]]` tokens), with no custom entry-list mode. Lines added or edited in the
  selected day-strip range get a green or orange left gutter bar. Outgoing `[[slug]]` chips sit above
  the footer for one-tap navigation, and incoming backlinks open from the footer's backlinks button.
  Edits auto-save 0.7 s after the last keystroke (`/v1/memory/write` for Wiki files,
  `/v1/instructions?target=<agentix|gemini|claude>` for Instructions); an emptied editor never saves,
  and a failed save keeps the typed text with a red error and Revert.
- **Sidecar & weekly consolidation view:** the `Sidecar` tree row shows a live green/red status dot
  and compact age or backlog count (`2m ago`, `Offline`, `N stuck`). Opening it shows the 24-hour
  48-bar heartbeat strip, pending turn count, 24-hour pass totals, weekly consolidation (Dream) state
  with a `Run Dream` button (`POST /v1/memory/dream`), and recent passes, reusing `.tcard`, `.strip`
  and `.kv` from `pages.css`.
- **Day strip** (a calendar row, the user asked for a prettier timeline than a chart): weekday, date, the
  day's new (green) and changed (orange) bars. Opens on today; tap a day, drag across days for a range,
  shown as one blue capsule with solid ends. Its head: the range, "N new, M changed, ±K tokens", and on
  the right the library's size and file count, so bloat shows.
- **Tree:** Changes, Sidecar, the three instructions (Agentix, Gemini, Claude), Profile, Preferences, then the folders. A row shows
  `+n ~m` for the picked days, else its size in tokens.
- **Changes view:** groups the range's additions and edits by file (an edit shows the removed words
  struck, the added ones marked).
- **Layout:** wide windows, three cards on the paper (strip across the top, tree left, content right),
  no line between them. iPhone: strip and tree in one grouped column; a file or Sidecar pushes in.
- Regression gate: `runMemoryPageTest` in `scripts/web-shots.js`.

## File viewer

Unified out-of-the-box preview for every `file://` link and `~/artifacts/` item (the user approved 2026-12-05, `app-bugs#163`):

- **One shared document engine (`SwarmFileView` in `Web/fileview.js` over `ArtifactWebHost`):** Markdown, code, CSV/TSV, JSON, JSONL, Diff/Patch, directory listings, and read-only archive browsers all render inside the shared `index.html?mode=artifact` web host reusing `SwarmMarkdown` (GFM, KaTeX, Mermaid, Alerts, Carousel, tables, lightbox) and `tokens.css` (never a second Markdown renderer). Markdown opens rendered by default with relative image and file links resolved against its directory; links carrying `#L10-L20` land directly in line-numbered source with the target range highlighted.
- **Full-document highlighting & multi-line selection:** `SwarmMarkdown.highlightLines` tokenizes the full document once (preserving multi-line comments, triple-quoted strings, HTML/XML, CSS, SQL, YAML/TOML, JSON) and renders into an unselectable line-number gutter beside selectable code cells, with wrap/horizontal-scroll toggle, click-line-number copy, in-file search (`⌘F`), and chunked paging (`offset`/`tail`) for files over 2 MB.
- **Native specialist views:** images keep `ZoomableImageView` (with Copy Image and Share), standalone HTML/SVG/PDF keep `WebTab` (plus `View Source` into `FileViewerView` for HTML/SVG), audio/video stream natively via `AVPlayerViewController` over `/v1/fs` HTTP `Range` (206), and Office/iWork/RTF/EPUB preview via native `QuickLook` (embedded `QLPreviewController` on iOS/iPadOS; card + Quick Look sheet on Mac Catalyst).
- **Restrained top bar (`FileCapsule` + single `FileQuickActionButton`):** dual-view files (Markdown, CSV, JSON, JSONL, Diff) place one Preview/Source toggle circle button on the right, code/folder views place a Search circle button, and media/QuickLook place Share; Find, Outline, Wrap Lines, Copy Path, Copy Content/Image, Share, and Reload live in the `FileCapsule` system menu.
- **Offline R2 fallback:** `swarmd` `/v1/file` and `/v1/fs` fall back directly to the `STATE` R2 bucket for `~/artifacts/` files and directories whenever runners are offline or return 404/503/5xx.
- Regression gate: `runFileViewerTest` in `scripts/web-shots.js`, plus `markdown-cases.js`, `swarmd/test/artifacts.test.ts`, and `runner/test_runner.py`.

## Before you ship

Go through every line; say in the PR which ones you checked on screen.

1. Pre-ship automated gate passes (`testflight.sh` / `iosdev ship swarm` runs all of these before building and refuses to upload on failure):
   `node scripts/design-lint.js` (tokens, single-source spinners/marks/badges, one agent span, left-aligned agent timestamps, UI copy, no hardcoded machine/agent names, `Keyed` isolation),
   `node scripts/design-lint-tests.js`, `node scripts/agent-state-check.js` (single state/name source + Swift tests), `node scripts/markdown-cases.js`, and `ONLY=gate node scripts/web-shots.js`.
2. Any new radius, color, duration or margin comes from the tokens; any new control is one of the
   components above or an extension of one.
3. Simulator screenshots of what changed (`iosdev sim swarm`), zoomed into every corner: concentric,
   continuous, 16 pt side margin on the phone. Light and dark.
4. Press every new or changed control: glass brightens and grows; rows grey; nothing else moves.
5. Send a message in a chat: no blue bubble that is not the user's, the conversation never gets
   shorter while the turn runs, the card gives way to the reply without a jump or a fade, and once
   it is over no blank space is left between the resting avatar and the composer.
   A new or changed large area follows "Page transitions": record a switch into and out of it
   (`-cycle`, see docs/notes/swarm.md) and read the frames. No frame is empty paper between two
   pages that were both ready, the old content never holds still and then snaps, nothing moves.
6. With Show Agent Messages off, no agent's message shows.
7. Dictate into the composer and end it (send, and stop), and open a new and an existing chat with
   the keyboard up and down: the composer's bottom edge and width are the same before and after (the stop button raises no keyboard),
   and neither it nor the page drops in from above (record it, read the frames). On the Mac, switch
   between a chat with the right pane open and one without, and to New Chat, with
   `-motionProbe YES -motionStall 800`: the composer is centred under the page in every frame. On New Chat the
   title rises with the composer when the keyboard comes up and never moves down first.
8. No visible instructional text, no `·` or `|` between values (AGENTS.md "UI copy").
   No line between two areas: a card instead, or a vertical line that runs the window's full height
   ("Dividers").
9. iPad and Mac still lay out (the same code runs on all three).
10. A new decision from the user goes into this file in the same PR.
11. Do not ship it yourself: merge, then hand it to @release (AGENTS.md), who alone bumps the build
    number and uploads to TestFlight. The release goes to the **main app** (`com.agentix.app`, the
    only app that gets notifications; the user rolls back in TestFlight if a build is bad), and to
    Agentix Beta only when asked.
