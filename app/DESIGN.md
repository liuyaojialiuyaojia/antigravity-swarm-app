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
- **the user's words are the only blue** (his direct messages, plus any board message forwarding his words via `cite`, and legacy historical briefs). Everything else an agent says is one layer in one format.
- **No instructional copy.** No "tap to…", no summary counts nobody asked for (AGENTS.md "UI copy").

## Tokens

The web views and the native views share one set, in two files that must agree:
`Swarm/Web/tokens.css` (CSS variables) and `Swarm/Theme.swift` (`Corner`, `Motion`, `Space`).
`scripts/design-lint.js` fails on a literal radius or duration anywhere else and on any drift
between the two files.

| Role | Web | Native | Value |
| --- | --- | --- | --- |
| Card spanning a column (live area, checklist, question card, Overview cards, sheets) | `--r-card` | `Corner.card` | 22 |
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
  The Wiki page (`pages.css`) keeps the palette of its approved design canvas; the Runtime page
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
- **Pure 2-level manual Pin tree sidebar (`ThreadsView.swift`, `SidebarFolds.swift`, flat-agent-model RFC)**:
  the sidebar shows only the 3 fixed pages (Wiki, Runtime, Channels) and manually ordered pinned
  agents in at most 2 levels (`pin` = `"toplevel"` or `"<host_agent_name>"`; unpinned agents do not
  appear in the sidebar and are reached via Search, `⌘P`/`⌘O`, or Overview). There are no `Pinned`,
  `Recent`, `Section`, or `Archived` sections, and no automatic floating rows. Sibling order within
  each level is strictly manual. Mac drags directly. iOS and iPadOS show grips in Reorder mode
  (toolbar or agent menu). The middle 60% of a top-level row highlights the host and appends a
  child. Pause there to open a folded group temporarily. A line marks an insertion between rows.
  Move right to indent under the preceding host or left to return to the top level after its group.
  Only a committed drop can save a move or open its destination. Siblings use `/v1/pins/reorder`,
  moves between groups send `pin` and `pin_order` together. Demoting a host promotes its children
  in order to the top-level tail. Agent menus offer Pin, Move to Top Level and Unpin as applicable.
  Pin from the menu or keyboard appends under a pinned creator. If the creator is itself
  a child, insert immediately after it in the same group. Without a visible pinned creator,
  insert first at the top level. Keep folded groups folded and wait for the hub's placement
  before showing the new row. This only decides initial placement, never subsequent moves.
  Pin Under remains available from the command palette for keyboard access.
  Project headers group hosts by folder name across machines. The hub seeds their order once from
  activity and appends new projects. Drag a header or use Move Up / Move Down to change the shared
  order. This leaves conversation pins intact. A dot marks unread activity even on a folded project.
  Folding is synced on the server (`pin_folded`, SSE `pins`): a
  top-level host with pinned children folds them from `FoldControl` (`FoldChevron`) at the row's
  trailing edge. When folded, children are hidden completely (no avatar indicator, no badge, no
  floating rows); a selected hidden child highlights its host row. Search opens everything and shows
  matching server hits under `Messages`.
- **The right-pane button (four dots) carries the peers' status dot** wherever it shows: closed pane,
  iPhone toolbar, and the open pane's bar while it shows a subpage and another interacted peer waits
  on a question (orange) or is working (green on the closed toggle).
- **Title label (`ChatHeader`, the user, 2026-12-07: "换成存在感更弱的纯 label 吧，这个菜单给 agent 头像的右键和长按吧"；"我觉得不要用这种灰灰的字，就正常就好"):**
  a plain text label in normal primary ink (`.semibold` weight, `.primary`, matching standard inline
  navigation titles and `PaneTitle`, with no glass capsule, no chevron, no menu, and non-interactive
  so Mac titlebar dragging passes through). It is the toolbar's `.principal` item on iPhone/iPad
  (with `.sharedBackgroundVisibility(.hidden)`), centred over the titlebar on the Mac, and reused
  for worker titles in the right pane and iPhone drawer.
- **Mac Catalyst `.principal` toolbar items:** Mac Catalyst drops `ToolbarItem(placement: .principal)`
  inside `NavigationSplitView`'s detail column. Every `.principal` item must sit inside
  `#if !targetEnvironment(macCatalyst)` (enforced by `design-lint.js`) and pair with an explicit Mac
  header overlaid in the titlebar row (with `.macTitlebarInteractive()` and `.toolbar(removing: .title)`)
  or a `.safeAreaInset(edge: .top)` fallback.
- Pane page title: `PaneTitle` (Overview), the same in the iPad/Mac pane bar and the iPhone drawer.
- Custom glass control: `.glassControl(shape)` (`.glassEffect(.regular.interactive())`), which
  gives native press feedback (brightens and grows). Never hand-roll glass or its press. Over a
  remote desktop pass `tint: .darkGlassTint`. The lint fails on `.glassEffect`, `*Material` and
  `Color(white:)` literals outside `Theme.swift`.
- Hit area: `.hitArea(shape)` (Mac Catalyst only takes clicks on drawn pixels).
- Menus: system menus everywhere. The agent menu is `AgentMenu`, a single source of items
  (`AgentMenu.items`) shared by the agent's avatar across the app — short tap on the chat's
  `.live-avatar` (presented through `NativeMenu`), chat list rows, Overview scan card and agent
  rows (add items in `AgentMenu.items`, never a per-place variant). Web pages ask for a native menu
  through `NativeMenu`. `.modifier(QuietMenu())` for a menu that looks like its label.
- Avatars: `AgentIcon` / `BloubMark` (bloub shapes). Solid marks use the three-tier **20% Double
  Dew Translucent Gummy** material (the user, 2026-12-06: zero border cushion ring, zero drop shadow,
  zero blur filters, identical OKLCH subsurface-scattering radial volume + soft-crisp 20% upper-left
  dew highlight math in `Marks.swift` `Bloub.Material` and `Web/bloub.js` `#bloub-defs`):
  - **Inline (`tier: .flat` / `"flat"`, default)**: `@id` mention chips (`.member-ref`),
    `AgentSpan`, `AgentMarkImage`, `@` autocomplete, `CommandCenter`, compact 18 pt rows and
    Channels lane labels — **0% pure flat** so small inline marks stay razor-crisp in running text.
  - **Sidebar (`tier: .sidebar` / `"sidebar"`)**: chat list rows (`SidebarRow`, `PinnedChildRow`)
    — **65% translucent gummy** with a single soft-crisp upper-left dew highlight.
  - **Page & Notification (`tier: .page` / `"page"`)**: chat bottom `.live-avatar`, `PaneOverviewView`
    28 pt peer card, `IconPicker`, Channels graph nodes, and `NotificationExtension/`
    (`MessageSender.avatar`) — **100% Double Dew translucent gummy** (primary dew highlight + tiny
    companion micro-dewdot).
  Hollow subagent marks stay unchanged (22% tint + 1.5 pt stroke + solid eyes). Motion while
  working (including active waits on background tasks, subagents, or short remote runs) uses
  **Soft Breathing** (the user picked S1 original speed × 0.75 softness,
  2026-12-06, identical math in `Marks.swift` and `Web/bloub.js`): preserves original eye/turn
  cadence (`1.6 s` mean / `0.65 s` turn / `0.17 s` blink) while layering gentle `2.0 s`
  area-preserving breathing (`±3.6%`), single-pass plush turn squish (`5.25%`, zero rubbery
  ringing), subtle bottom-anchored tilt/shear follow-through, blink-coupled micro-squish, a soft
  double nod during `^ ^` cheer, and fluid droplet-wave speaking dots (`0.88 s` period). The old
  downward-scanning `watching` / `parked` animation and the working/speaking top-right spinner
  badge on avatars were both removed (the user, 2026-12-11): avatars only carry corner dots for
  `asking` (orange) and `unread` (blue), and working avatars rely on Soft Breathing / speaking dots.
  There is no `stopped`/archived state or green checkmark badge; killed agents simply rest in `idle`. Tool icons: `Sym`, `ToolIcon`.
- **A mark's state belongs to its agent, never to its look** (app-bugs#100, 2026-12-04). Automatic looks
  are only 91 (shape x color), so unrelated agents often share one. In pages, `Bloub` keys motion and
  badge by the agent's identity (`conversation`, else `id` / `name`; the page's own `look` by its session),
  and only seeds the motion from the look so one agent still moves in step with its native row. Every
  `Bloub.svg` / `setMembers` caller passes the member object (or its identity); a mark without one (a
  design page) falls back to its look. `setMembers` gets the page's whole set, and an agent that leaves
  it rests. `ONLY=collision` in `scripts/web-shots.js` (in the gate) checks two same-look agents.
- **Loading spinners: one system style everywhere** (the user, 2026-12-03). Every native loading indicator
  (`StepGlyph`, `WaitSpinner`, sheets and rows) uses Apple's native radial spinner
  (`NativeSpinner` / `ProgressView`). Every web loading indicator (`statusGlyph`,
  composer buttons, loading placeholders, Wiki and Runtime pages) shares one `.spinner` in `tokens.css`
  matched 1:1 to macOS/iOS's 8-spoke `UIActivityIndicatorView` (`0.8s`, `steps(8)`). Never add a custom
  ring or 12-spoke spinner. (Working/speaking avatars no longer wear a top-right spinner badge, 2026-12-11.)
- **Agent marks: one per agent.** An agent's shape, face and color come only from
  `AppModel.look(of: conversationID)` (or `looks(of: swarm)` for a whole swarm). Each part is the
  hand pick (`update`), else drawn from the agent's board id alone (the user, 2026-12-03: "让 agent 外观使用
  id 作为种子"): never from its conversation id, its parent, its teammates or its role, so a restart, a
  new engine or another parent leaves it as it was. Hand picks move with the agent to a new conversation
  (the runner's `_carry_looks_locked`). Only a chat that is no agent draws from its conversation id. While
  a newly created chat waits for `POST /v1/sessions` (`AppModel.isPendingNew`), `.live-avatar` shows the
  shared neutral `.spinner` placeholder (`ChatWebHost.pendingLook`) instead of hashing the temporary
  `new-*` id into a random Bloub; `swarmd` returns the adopted `agent` id in `POST /v1/sessions` so
  `AppModel.runCreate` records `boardIDs[session.id]` before promoting `new-*` in place (`promotedFrom`),
  rendering the final Bloub once without shape/color jumps (`app-bugs#342`). A new surface asks there, native or
  web: pages draw the shape/face/color the app sent (`members`, `agentLooks` from `Mentions.labels`,
  the `@` menu's rows) and never hash a name into a mark. `design-lint.js` fails on mark code
  elsewhere; `ONLY=agentmark web-shots.js` checks the `@` menu, @/conversation links and chips agree.
- **Notifications come from the agent** (the user, 2026-12-03). An agent's push is a communication
  notification: the sender is the agent that spoke (a worker's question is from the worker, still in
  its coordinator's thread), shown with its name as the title and its mark on a pale disc of its own
  color (15%) as the picture, the app icon small in the corner. No subtitle repeats who it is from.
  `NotificationExtension/` draws it from the runner's `sender` fields with `Look.sender` (Marks.swift),
  the same picks as `Looks`.
- **Only visible pinned agents notify and count toward badge.** Top-level pinned agents always
  notify; children pinned under a host notify only while their host is expanded (`!pin_folded`).
  Unpinned agents and children hidden under a folded host never push and do not increment the app
  icon badge (`AppModel.isNotifiable`). Every notification routes directly to `session_id` in the
  main column.
- **Agents named in text: mark and name, never the raw id** (the user, 2026-12-01). An `@id`, a board
  id, a conversation id or a display name resolves in one place: `AppModel.agentRef` natively,
  `agentRef` in `app.js` on pages (fed by `/v1/agent-labels`). Pages draw it as the `.member-ref`
  chip (`agentChipHtml`; plain text goes through `agentTextHtml`, Markdown through
  `SwarmMarkdown.mention`), native text through `model.agentText(text, size:)` (the mark inline,
  then the name; `agentNames` where only a string fits, a menu subtitle). A chip is one unbreakable
  token: mark and name never split across lines. Tool rows (including board tools `read_conversation`,
  `post_message`, `send_message`, `swarm`) only turn genuinely known agent ids into chips; unknown
  `@words`, failed calls, and coincidental display-name prefixes (e.g. `@Codex 异源审计` when another
  agent's label happens to be `Codex`, app-bugs#381) stay plain text instead of fabricating ghost
  chips. Inline code whose whole content is a known agent's @id (`` `@lead` ``) is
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
  prepend or local→server id remap; disabled under reduced motion). Only the user's own words get it:
  direct messages and any board message (initial `spawn` or follow-up `post`) carrying a `cite` of
  the user's words (plus historical `brief` items from before `cite`, the user 2026-12-12). A cited bubble
  names the forwarding agent and clock time above the bubble's right edge (`.user-from`: the sender's
  chip at `--font-ui` like the turn source line's, its clock time at `.user-time`'s quiet `--font-sub`
  tabular-nums), with no source line; inside `.user-card`, the user's cited words sit on top in primary
  `--user-ink` (`.user-cited`), and any supplementary context from the forwarding agent sits below a
  subtle hairline in `--user-quote` at `--font-sub` (`.user-relay-note`, with `@id` rendered as the
  shared `--user-span-fill` capsule). Un-cited agent posts (including un-cited background spawns)
  stay on the unified received-row / `.turn-source` path.
- Everything an agent says (replies, board posts, inbox messages, coordinator posts) is a received
  row in one format, and all of it follows Settings > Display > Show Agent Messages. No exceptions
  for the coordinator.
- **Live area (`.live-area`, redesigned 2026-12-06; footer interactions refined 2026-12-13)**: standalone top row (`.live-head`: 32 pt Bloub avatar `.live-avatar` on the left + full-width status region `.live-head-right` (`flex: 1`, height `var(--live-head-h)` >= 32 pt) holding either the strictly **single-line** borderless Chinese status/summary `.live-head-pane` at `--live-font` 15 pt / Mac 14 pt with `live-row-shimmer` while working, the quiet resting `.live-status`, or blank space when idle) and a floating hairline card (`.live-card`, `--r-card` 22 px continuous corners, flush-left 16 pt icon column, `--live-row` 26 pt / Mac 22 pt matching body line-height) above the composer.
  - **Avatar (`.live-avatar`) interactions:** a tap, click, Enter/Space or right-click opens the native `AgentMenu` (`openLiveAvatarMenu` → `AgentMenu.present`). There is no Details action anywhere (the user, 2026-12-14: "是的不要了"). The neutral `pending` new-chat placeholder ignores taps and right-clicks.
  - **Read-only avatar status** (the user, 2026-12-14): the entire `.live-head-right` region, including summaries, member marks, text and blank space, has no press, hover, keyboard or navigation action. Keep its text accessible. Clicking here leaves the card open or closed as it was. Use the composer button for both Steps and Progress.
  1. **Manual progress overlay** (the user, 2026-12-13). Start closed. The composer’s `.progress-btn` toggles one Liquid Glass card 8 pt above the dock. Match the composer width on phones and align to its right edge on larger screens. Move the card and rows together on open and close. The button shows the number of completed top-level steps over the total excluding cancelled steps when Progress is available. Only the avatar and status occupy transcript space. Opening, closing and updates preserve message positions, scroll offset and the composer’s frame. Keep the user's choice through progress updates, Steer, replies and the end of a turn. An outside tap, Escape or starting dictation dismisses the overlay. An empty list shows 暂无步骤.
  2. **Progress card** (the user, 2026-12-14). The session checklist is the engine's own latest list (agy `update_steps`, Claude Code `TodoWrite`, Codex `update_plan`), read by the runner from the transcript. Use it as soon as it exists, including across turns and after completion. Show every step in order, one flat list. Keep scrolling inside the card. End the card after the last progress row. Recent Steps are shown only when the session has no checklist.
  3. **Steps card**: shown when the session has no Progress, including thought-only turns, holding up to **5** recent steps (`LIVE_ROWS`, newest on top), with Thinking rows carrying the `lightbulb` icon, running tool calls replacing their left 16 pt icon slot with `.spinner.sm`, and **no shimmer** on Step rows. The same button retrieves the most recent finished steps after the turn ends, including a silent turn. Tapping a Step row opens that turn’s Reasoning sheet (`openReasoning`) without collapsing the card.
  The head row beside the working avatar shows the raw current step (a tool row or the current thinking paragraph); errors and stops (`正在停下来` / `已停下` / `等了太久没回应`) replace it in place. No model summarizes it (the user 2026-12-14).
- **Avatar side status** (the user 2026-12-14: 「整个小模型总结中间过程的，我觉得都可以不要了，我从来没从中受益过」; `avatarStatus` in app.js, `.live-status`): no model writes this line, it shows only facts the runner reports. While the agent works, the head row is its current step. Once it rests, `.live-head-right` shows at most one line:
  1. **A running background task or subagent** (`backgroundTasks`): `等 <title> 跑完` (`等 N 项` for more), primary ink with `live-row-shimmer` and the working pose (`.live-status.active-wait`).
  2. **After a silent turn (NO_REPLY) whose own unfinished Progress** drives the avatar: `进度 3/5`, plus `，下次唤醒 HH:MM` while a wake is scheduled, in calm `--ink2` without shimmer. A wake does not imply the task will resume. Keep the wake title private, leave the card closed and add no message or notification. A turn with a visible reply needs no line.
  3. **Nothing else**: the line stays hidden (a quiet bare 32 pt resting avatar); tapping the avatar opens `AgentMenu`.
  - The working head row can carry a notice the engine itself reported (Codex's retry backoff, sent as the `live_summary` event).
- Progress in Composer and Overview uses the same layout: a 16 pt status mark and the step's title. No owners, counts, ETAs, groups or sub-steps (the user, 2026-12-14: "通通放弃"). An `@id` in a title is an agent chip that opens that agent. Exclude cancelled steps from the count. Use 36 pt rows with 16 pt type, 30/14 on Mac. Completed rows show a green check and cancelled rows are struck through. The design lint compares the Composer metrics to Overview.
- Agent named in a reply: the agent span (see "Agent span").
- **Consecutive errors collapse into one** (the user, 2026-12-04, app-bugs#68): consecutive `error` items within a turn (including retries separated only by folded `thought`/`tool` process steps) merge into a single `.block-failure` (or a single red row in the live card for a failed latest turn), showing the final error message and a quiet `×N` capsule count badge when `N > 1`. Single errors stay plain with no badge, and separate turns keep their own source line and timestamp. `ONLY=failure` / `ONLY=gate` in `scripts/web-shots.js` checks transcript collapse, live-card collapse and `live`→saved DOM stability.
- **Not connected is not an error** (the user, 2026-12-14, app-bugs#446: "这种情况本质上是没连接上，而不是报错吧？这些 UI 我们需要统一和简化一下"): an `error` whose model call never got through (EOF, TLS handshake timeout, connection reset/refused, ECONNRESET, token refresh EOF; `isConnectionError` in app.js) and agy's canned `⚠ There was a network issue connecting to the server` reply both count as one connection failure. It renders as `.block-failure.conn` (or the live card's `.live-quiet` row): a `cloud_off` glyph and `连不上模型服务` in `--ink2` with the same `×N` count, never the raw Go HTTP chain and never red. Quotas, refusals and other 4xx/5xx answers stay red with their own text. A failed latest turn still offers `继续`. `ONLY=connection` (in the gate) checks it.
- **Missing transcript events (app-bugs#493)**. When the latest state implies a missing reply
  or checklist, keep the conversation on screen while fetching a fresh page. An offscreen
  conversation refreshes when opened. A matching reply followed by idle or unread needs no fetch.
- **Working source (2026-12-15, app-bugs#468)**. Before a wake has anything visible to introduce, show its
  sender chip or glyph and time beside the avatar, before the read-only current step. Keep the
  sender tappable. A silent wake never takes a transcript row. A visible reply gets the normal
  source line with its day boundary. Only the line above a reply has an arc. Omit it beside the avatar.
- **Turn source line** (the user picked A, 2026-12-02, unified with timestamps as A, 2026-12-03; `renderSourceHtml`, `.turn-source`): a turn the user did
  not start opens with one quiet gray line (`--ink-quiet`) whose chip keeps `--font-ui` (15 pt / Mac 12 pt, the same as `.user-from`; the user, 2026-12-07: at `--font-sub` the chip read too small) while its clock time stays at `--font-sub`: a quarter-circle arc rising from the text's left edge to the line's middle, just short of the chip, then only what started it,
  then its `HH:MM` clock time. Another agent's post (a spawn brief
  too): that agent's span (the same capsule as in the text), no title; a tap opens that agent's conversation, like a chip in the text. A wake-up it set itself (`at` post to itself)
  or its own timer/cron: an alarm glyph. Its own background job reporting: a terminal glyph. Any post of swarmd's own (a failed turn, a reported bug, any notice): the Agentix mark (the app icon's pointer) and System, never told apart, not a link. A sender the app cannot name shows nothing, never a gray dot with a raw id: the line keeps only its time. An agent reply 5 minutes or more after the previous visible message without a new source (for example a mid-turn pause or a long tool run after the user's message) uses the same left-aligned arc plus clock time (`.turn-source.turn-time`); the first reply right after a source line does not repeat it on the same day. No words beyond names, System and the time. With Show Agent
  Messages on, the post's own card opens the turn instead (glyph sources still show their line).
- Press feedback for web controls: `Web/press.js` assigns it by selector (liquid for glass
  buttons, row, dim). A new web control joins one of its lists.
- **Composer (the user chose C, 2026-12-13)**. Home and Chat share one two-row Liquid Glass panel.
  - **Native (the user, 2026-12-14: "彻底把 Composer 做成原生 UIKit/SwiftUI 组件，直接跟系统键盘联动，整套截图盖板和状态机全部删掉")**: the panel is a UIKit view (`Composer.swift`, `ComposerView`) laid over the page by `HostContainerView` and moved above the keyboard in the keyboard's own animation (its notifications: `keyboardLayoutGuide` reports no keyboard in this app's windows). WebKit is kept out of that keyboard (`SwarmWebView._shouldUpdateKeyboardWithInfo:`), so the page's visual viewport never shrinks or scrolls for it. The page never resizes for the keyboard and never draws the composer: it hears how much of its foot the composer covers (`dock`: `--dock-height` pads the transcript at once, `--dock-float` carries the queued messages, the jump button and the progress card in the keyboard's time) and keeps clear of it. A pinned chat's end rides up and down with the keyboard in the keyboard's own animation (`ChatWebHost.keyboardMoved`); a reader in the history stays put. A drag on the transcript pulls the keyboard down under the finger, and the composer follows it touch by touch (`ChatWebHost.trackKeyboard`, the keyboard's placeholder view), not only once the finger lifts. The page tells the composer what it shows of the chat (`composerState`: Continue, Stopping, the progress button, the prompt history) and hands it quotes (`composerQuote`), keys while the page has the focus (`composerKey`) and files dropped on the transcript (`composerFiles`).
  - The empty panel is 112 pt on iOS and iPadOS, with a full-width 48 pt field, 4 pt gap, 44 pt toolbar and 8 pt padding. On Mac the panel is 88 pt, with two 36 pt rows, a 4 pt gap and 6 pt padding. The field grows to eight lines. On iPhone Home, keep at least the first active chat tappable with the keyboard up. Scroll the draft and active list independently when space runs out.
  - **The panel presses like Liquid Glass** (the user, 2026-12-15, agentix-lead#1228: "我们的 Composer 没有按住时候的那一个膨胀的效果了，它本身需要像一个液态玻璃组件一样行动"): its `UIGlassEffect` is interactive, so a finger on it lights it up and swells it, as the web composer's box did (`press.js` "field") before the native rewrite (#1967) dropped it. Only while the text has no focus (a change of geometry under the caret drops the edit menu), and touch only (no bounce on a Mac click). It does not delay or capture the touch: taps, the 305 ms voice hold and draft scrolling work as before.
  - **The field keeps its own fill** (`ComposerFill.field`, rounded concentric with the panel) on the glass on every device, at rest and while recording (the user, 2026-12-15, agentix-lead#1211/#1213: "本来文本输入区域的颜色和外面是不一样的" ... "我比较需要这种分开的感觉"). #1997 and #2001 took it away as a stray gray box; do not remove it again. On Mac the toolbar starts with a single `+` for Photos, Files and Model, without a pull-down bezel or chevron. Command Center (`⌘K`) can also switch models.
  - **Neutral light grays** (the user, 2026-12-16, conn-ui-opus#23/#34, option B of three rendered: "我觉得使用中性淡灰吧"; `tertiarySystemFill` made the white composer look dirty). `ComposerFill` holds the composer's only grays, with no system blue cast: the field 3.5% black (dark 7% white), and one step darker for the round controls, the waveform button, the recording's Stop and Cancel and the progress capsule, 5% black (dark 10% white). Do not use system fills on the composer.
  - Keep the native editor scrollable as its height caps. Scrolling a draft leaves the transcript and keyboard in place. Typing reveals the caret again. Only a change in text height needs to resize the panel.
  - On Mac, Return sends or accepts a highlighted completion, Shift-Return inserts a line break and ⌘Return queues. An input method composing text keeps Return for choosing candidates.
  - **Model chip and picker (the user picked design A, 2026-12-12: "我们有好多个引擎，它是个三级菜单 … 我不知道不同引擎的区别是什么 … 哪个还有用量"):** the chip (`.model-chip`, `--font-ui`) sits beside `+` on Chat and Home. It shows the monochrome engine logo, the short model family with generation, its effort in `--ink2`, and a `--warn` dot when the plan it runs on ran out. Fit the effort to the available space, abbreviating then hiding it before sacrificing the brand or shrinking the model name. Keep the generation visible. The app computes what it shows (`ModelChip`, sent as `chip`); a read-only chat has none. A tap (or `+ > Model`) posts `modelPicker` with the composer’s rect and native presents `ModelPickerPanel` (`ModelPicker.swift`) as a popover there on every device, the iPhone included (never a sheet). Set the size before presentation. Keep it stable across usage updates, model changes and handoff. Accounts temporarily occupy the five-row model list, and single-effort models retain the effort row. One surface, no drill-in: the engine as a system segmented control (Claude / Antigravity / Codex), the account row (its email's name, plan, and what is left as a battery and a figure, or the time it comes back when out; Antigravity counts Gemini and Claude/GPT as two pools and the row shows the selected model's), the model families with a check, and the effort as a segmented control (more than five scroll sideways). Every pick applies at once and the popover stays open. New chats default to Auto: the account with the most left this week that is not out now (`PickerCatalog.best`, resolved again at send). A plan that ran out shows an orange account row with a one-tap switch to the account that has the most. In a chat, another account of the same engine switches in place and keeps the conversation (`POST /v1/sessions/<id>/engine`, through the board for an agent); another engine becomes a `接力到 <engine>` button that moves the agent to a new conversation carrying its record, and the app follows it there; while a turn runs the other engines are disabled. `ONLY=modelchip web-shots.js` (in the gate) checks the chip and its two entry points.
  - In chats with a live status row the progress button precedes the single trailing action. Keep both inside the panel. Home omits progress. Progress and recent Steps share one fixed gray capsule, 68×38 pt on iOS and 56×28 pt on Mac (the user chose B, 2026-12-14). Keep the 18 pt checklist and the existing UI font size. Keep it the same size when expanded and when the tally changes. Use the count alone for double-digit totals. The checklist and the tally are centred side by side with a 4 pt gap (`ProgressCapsule`, laid out by hand: a `UIButton.Configuration` in the fixed frame drew the "1" over the checklist, app-bugs#464). A list with no countable rows still opens Progress.
  - On iPhone the resting inset follows the screen radius minus the panel radius (32 pt), clamped between `--pad-x` and 26 pt (`ComposerMetrics.restInset`). When the keyboard opens, leave 10 pt at each side and above the keyboard; the panel's width and padding change inside the keyboard's animation. `KeyboardMotionUITests` checks that the composer never jumps while the keyboard moves and that the transcript's end (or the reading position) holds.
  - **Toolbar actions**
    - The bottom right holds one action. Show Send or Steer for a sendable draft, Stop while working without one, and the gray waveform when no other action is available. Sending and stopping keep their spinner in the same slot.
    - The waveform, Send and Stop share one frame and a 38 pt circular fill inside a 54×44 hit area (Mac 28 pt inside 42×32). Keep the separate in-recording controls at their original sizes. Switching actions keeps progress and the model chip in place.
    - Tap the waveform for hands-free dictation or hold the panel for 280 ms. When the waveform is replaced, hands-free dictation remains available in the + menu and via ⌘D.
    - Failed latest turn + empty + idle (Chat, the user 2026-12-07): right-end action swaps in place to the blue `play.fill` + `继续` capsule sending `"继续"` on one tap; typing immediately switches back to `arrow.up` Send.
  - **Multi-turn history recall (`Composer.swift`, the user 2026-12-07):** `↑` in an empty composer steps backward through previous non-empty user prompts (deduplicating consecutive repeats) and `↓` steps forward back to an empty field; editing text exits recall mode immediately.
  - **Voice recording** uses the same panel. The transcript preview occupies the field from the first moment, and recording controls replace the toolbar. Keep the three-way magnetic hold described below. The preview draws with the field's own text style (`bodyAttributes`: font, weight, line height, color), words still being recognized included, and a Text Size change restyles both together, so dictating never changes how the draft looks (the user, 2026-12-16, agentix-lead#1239: "语音输入的时候，这个输入框里的文本字体大小都会有变化……视觉上有一点不一致性").
- **Back-to-bottom floating agent avatar (`Web/index.html`, `app.js`, `app.css`, the user 2026-12-07):**
  - **Back-to-bottom button (`.back-bottom-btn.glass`):** anchored above `#composer-dock` (like `.conn-pill`, never shifting `--dock-height`), appears whenever the reader scrolls more than 140 pt away from the bottom of a multi-screen chat. Shows the current chat's live `Bloub.svg(look, 28/24, { tier: "page" })` avatar (preserving live motion and top-right asking orange dot); when new replies arrive below while detached, adds a blue unread corner dot (`.back-bottom-unread`, top-right when idle or working, bottom-right only when Bloub carries an active top-right asking badge so they never overlap).
  - **No turn rail (the user 2026-12-15, 「删除这个东西吧」):** the wide-screen column of per-turn tick marks beside the chat was removed. Do not bring back a turn scrubber or tick rail.
- **Markdown, File Viewer path, spinners & pending-discard polish (the user 2026-12-07):**
  - **Markdown (`Web/markdown.js`, `app.js`):** partial or full selections inside `.katex` copy back to `$...$` / `$$...$$` TeX source; bare URLs stop before Chinese typographic quotes/dashes (`“”‘’—…`) in addition to CJK full-width punctuation; `diff`/`patch` code blocks (and `diff-<lang>` fences) infer source language from `diff --git` / `+++` / `---` headers and overlay syntax highlighting while preserving add/delete tint lines and copy newlines; clickable prose links carry a 13 px monochrome `currentColor` leading glyph via CSS `::before` mask (`data-link-ico`, zero copy-text pollution; site icons for GitHub, arXiv, Wikipedia, YouTube, X plus code/doc/image/folder/web glyphs; omitted on `#anchor` and image-only links).
  - **File Viewer path (`Web/fileview.js`):** narrow `.fv-path-text` subdues directory segments (`--ink3`), emphasizes filename (`--ink`, weight 500), and fades/clips at the left edge when overflowing so the filename and extension always remain readable.
  - **Phase-locked spinners (`Web/tokens.css`, `app.js`):** newly mounted `.spinner` elements receive a shared negative `--spin-delay` against an 800 ms clock so simultaneous spinners rotate in lockstep.
  - **Two-press pending discard (`.pending-discard.armed`):** discarding a failed queued message arms inline to a red `Delete` pill for 3 s before posting `discard` on the second tap (the main composer Stop button remains immediate).
- **Sidebar full-text hybrid search (`swarmd` `GET /v1/search`, `ThreadsView.swift`, the user 2026-12-07):**
  - Typing in the sidebar search field filters local titles/previews/folders immediately and, for queries `>= 2` chars, runs a 250 ms debounced `GET /v1/search` against `swarmd`'s SQLite `Mirror` (`items` + `sessions`, non-worker chats across all machines including offline ones). Non-duplicate hits appear in a `Messages` section below local matches with `AgentIcon`, title, timestamp, and query-highlighted 2-line snippets.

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

The third page above the chats (Wiki, Runtime, Channels), `ChannelsView` over `Web/channels.html`,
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
  the mark's own outline, not a circle (16:29). **The graph's marks keep their eyes** (restored after
  trying build 450, 2026-12-07), matching every other Bloub surface. **Only a bounded set of names
  shows at any zoom** (the user, 2026-12-07, app-bugs#272 "不能总是显示所有名字", tuned up after
  build 450): after every view change (`pickNames`, one per frame), the names are picked among the
  channel's agents whose mark is in view, the hovered or dragged agent first, then the lit ones, then
  by posts and links; a name that would touch one already picked is left out, and so is one that would
  cover another mark unless its agent is lit (a lit node draws above its neighbours). At most one name
  per 10000 px² of graph, 12 to 28 (12 on an iPhone, 28 on a Mac). Zooming in brings out the names of
  the agents in view; a hidden name fades (`.nm-hide`), never moves the layout. A settings card at its
  lower left, like Obsidian's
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
- **Pin-host folding in Channels:** in the flat model, agents have no `parent`; the Channels graph
  reads `pin` from `/api/agents` and optionally folds children pinned under a host into that host
  (`Pinned Hosts` / `Cross-Group` / `All`, default `All`). The posts still name the real sender.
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

- **One split page (2026-12-15)**. When restoring a conversation with an open right pane,
  lay both columns out together under paper. Reveal them in one fade on the main transcript's
  session-specific first frame and, for a restored peer chat, its first frame too. A spinner
  is not a transcript. Empty and failed chats are ready as soon as laid out. The sidebar stays
  usable throughout a switch.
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

Where it applies: a chat to another chat, Home and New Chat, Wiki and Runtime, the pane's pages
(Overview, a peer chat, a web page, an artifact, a file) and another chat's Overview,
the chat list's first load, a chat or artifact still loading. Not for small changes in place (a
row, a card's content, streaming text), which keep their own rules.

How to build it (use these, do not write another):
- A web view that swaps its whole content (`ChatWebHost`: chat, Home, artifact): give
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

- **Intermediate output (2026-12-13)**. Across all engines, stream user-facing
  assistant text into the conversation. Keep it visible through tools, Steer
  and the final answer as it arrives. If Steer interrupts an unsaved stream,
  keep the displayed fragment above that message in this view. A saved
  continuation replaces it. Only when the whole turn ends, fold the
  temporary text into the inspector. Collapse its height and spacing together
  over `--t-slow`, including the space between newly adjacent user messages.
  Keep the final answer anchored at the bottom or the reader's history in place.
  Skip the animation on reopen and with Reduce Motion. Keep every block of the final reply in
  the conversation and its copy action. A silent finish adds no reply. If a
  Codex turn ends without a final message or error, keep the last saved text
  after each direct or forwarded user input, including on reopen. An internal
  wake alone never gets this fallback. Keep reasoning out
  of assistant bubbles. Preserve progress, questions, approvals, artifacts,
  terminal errors and display preferences for board messages.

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
  area resting, the composer after a send) is held by the spacer under the
  transcript until new content fills it, so nothing above the end moves throughout the turn.
  The spacer is never blank space the reader is left with
  (app-bugs#97, Mac build 414: 385 pt stood between the resting avatar and the composer). It holds
  only what the screen can see: scrolling up cuts away the rest in the same event, so nothing on
  screen moves and coming back down lands on the conversation's end, never in blank space. Room
  that was never content's to give takes no spacer at all: text reflowing at a new window or pane
  width, and a draft box getting shorter by itself, hand it straight back (a send keeps it for the
  moment the sent message takes to arrive). Once the turn is idle and still (nothing working or
  leaving, the reader not scrolling), the spacer eases to nothing, a few points a frame
  (`easeFloor` in app.js). Regression gate: `runFloorSpacerTest` and `runCollapseJumpTest`.
- **Live motion (2026-12-15)**. A patch never cuts short a running message fade. At the bottom,
  reveal new lines over the text fade and follow the actual height each frame. Leave detached
  readers in place. Slide a newly opened agent pane in from the right. Reordering visible Overview
  rows keeps their identity and animates their positions. Respect Reduce Motion.
- **Replies stream above the status row.** Progress visibility follows the user’s last toggle.
- **Stop answers at once:** the stop button spins and the reasoning card's newest line becomes
  Stopping (the send's times freeze), then Stopped with how long it took; the card keeps it until
  the next message. A stop the runner refused turns that line red.
- **No phase waits forever:** a send phase that runs past its limit (Sending 30 s, Starting 2 min,
  Preparing 90 s, behind the previous step 10 min, Waiting for first token 5 min) stops counting and
  states it (消息没发出去 / 一直没启动起来 / 收到了，但一直没开始处理 / 收到了，还排在上一步后面 /
  等了太久没回应), and the chat is loaded again once; a late
  step still moves the card on (the user 2026-11-30, "这个 preparing 感觉永远不会结束了"). It is red
  only once nothing runs: while the turn still runs (Stop shows) it stays in quiet ink with an
  hourglass, so it never contradicts the Stop button. Sending stays red. While this device's own
  link is down (the Reconnecting pill) no phase times out, since the page cannot see the turn move
  (app-bugs#446). Past Sending the runner has the message, so a timed-out phase says 收到了 and never
  reads like a lost link. A message Claude Code or Codex took in mid-turn (`held`) waits behind the
  model call in flight like an agy steer (`behind`): 还在处理上一步, not Preparing's 90 s (app-bugs#495,
  the user: 「有时候不知道是真没接上还是只是没连接到前端」).
- **Keyboard motion.** The composer and the end of a pinned conversation travel together
  with the docked keyboard, in the keyboard's own animation (the native composer and the scroll
  view's offset both animate with its curve). Keep history in place while the reader
  is away from the end. A tap in the composer must preserve which of these two states the reader was
  in. A tap on the transcript, or a swipe down across it, puts the software keyboard down.
- **What hangs above the composer never lags the page.** Fixed web boxes (the dock with the queued
  messages, the mask under the panel) are placed at `top: calc(var(--vp-h) - <their own height>)`
  (`--dock-float`, `--composer-mask-height`, set by app.js from the app's `dock` message) and take
  their width from `--vp-w` (`Web/viewport.js`) or the panel's column (`--panel-x/-w`), never
  `right:`/`bottom:`/`inset:` (the lint fails on them): WebKit places fixed boxes by a viewport rect
  that arrives after a size change (pane, New Chat, keyboard), seconds late on a busy Mac, so the
  composer sat at the old size while the transcript had moved on (the user 2026-11-30, "第 N 次").
  No transform to place them either: hung from `top: var(--vp-h)` and moved up by
  `translateY(-100%)` (the lint fails on it), the glass was cut off at the bottom safe area, 13 pt
  short of the box (the user 2026-12-01, the recording panel's edge ran through its buttons), and
  `top: 0` with a translate down gave the dock's buttons 774 pt tall accessibility frames.
- **Report a Bug** (2026-12-02, top-level presenter 2026-12-09, app-bugs#322): ⇧⌘B, Help > Report a Bug, the
  command center, or a shake on iPhone and iPad opens one native sheet (`BugReportSheet`) immediately over
  **any** screen, `.sheet`, `.fullScreenCover`, alert, or Settings window — never blocked by an active modal
  on `RootView`: `BugReportPresenter` hosts it in a dedicated transparent overlay `UIWindow` (`normal + 1`,
  below keyboard/IME/edit menus, torn down cleanly on dismiss) on iPhone and iPad, and presents it on the
  key window's outermost presentable controller on Mac Catalyst (with `Help > Report a Bug` / ⇧⌘B enabled
  even in `MacSettingsWindow`). The screenshot is captured before presentation (never pasting occluded
  background web views over an active modal); one field, a mic for a voice note, Cancel and Send. Nothing in
  the app advertises it. `scripts/bug-report-presentation-tests.swift` tests the presenter state machine and
  chain resolution.
  The shake has to be deliberate (the user 2026-12-06, app-bugs#179: "手机塞兜里直接就触发了"): the app reads the
  accelerometer itself (`ShakeMonitor`, 30 Hz, only while the app is active and no report sheet is open) instead
  of UIKit's `.motionShake`, and `ShakeDetector` fires only on three swings of 2 g or more in alternating directions
  within 0.8 s. A knock, walking, a slow sway or a gentle wobble never opens it; it listens only 1 s after the app
  becomes active or the sheet closes, and stays quiet 2 s after a shake. No proximity sensor (turning it on blanks
  the screen). `scripts/shake-detector-tests.swift` holds these cases.
- **Usage shows what can run out** (the user picked A, 2026-12-02): only the limits that actually bind lead
  (Claude: week and Fable week; Antigravity: Gemini week). The runner marks them (`key`), the app never
  decides. Shown on Runtime > Usage since 2026-12-15.
- **Scroll bars hide themselves** (overlay scrollers that appear only while scrolling, also on the
  Mac with a mouse attached). Web views pin LTR semantics (`semanticContentAttribute = .forceLeftToRight`,
  `<html dir="ltr">`), disable automatic scroll-indicator inset adjustments
  (`automaticallyAdjustsScrollIndicatorInsets = false`), skip zero-width adoption frames
  (`ScrollIndicatorPolicy.canAdoptFrame`), and suppress vertical scroll indicators across page swaps
  and the post-swap drawer-slide settle window (`ScrollIndicatorPolicy`, `app-bugs#290`) so
  programmatic `scrollTo`/layout shrinks never flash a misplaced indicator on the left edge.
- **Time stamps** (the user picked A, 2026-12-03; refined 2026-12-06): centered headers (`.time-sep`) mark day boundaries only (`Yesterday`, `Today`, weekday or date, never clock times) — once at the top if the conversation starts before today, and whenever the calendar day changes — in quiet `--ink-quiet` (`12px` iOS / `--font-sub` Mac). Clock times (`HH:MM`) stay beside their content at `--font-sub` `tabular-nums` in `--ink-quiet` (never outweighing day headers): left-aligned with the source arc for agent turns (`.turn-source-time` inside `.turn-source` / `.turn-source.turn-time`, after a 5-minute pause or a new source), and right-aligned above the user's blue bubble (`.user-time`, after a 5-minute pause or a day boundary). The avatar side status dates what already happened at the end of its line (see "Avatar side status", past-event stamp).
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
  `MemberPane`, iPhone `PhoneMemberPane`, `PhoneArtifactPage`, and document `PhoneFilePage`).
- **Spacing & Claude-matched typography in the transcript** (the user, 2026-12-06; switched to Option C Claude-matched density after trying Option B on device, 2026-12-07): iOS uses Claude's exact unified `1.40` leading across both user bubbles and borderless AI Markdown prose (`23.8pt` at `17pt`; user bubble `padding: 8.5px 14px`, `padding-left: max(52px, 24%)`), while Mac uses `--line-user: 1.42` (`padding: 7px 12px`) and `--line-prose: 1.46` (`20.4pt` at `14pt`) to keep wider desktop lines readable. Prose blocks keep compact CJK density (`.md p` / list margin `.45em`, `6px` iOS / `5px` Mac list item spacing, `24px` iOS / `22px` Mac list indent, unified `600` Semibold `.md strong`, asymmetric heading margins anchored to the section below, and `2.5px` quiet quote rule with `8px 0 10px` iOS / `8px 0 9px` Mac margins). Never apply
  `text-wrap: pretty` or `balance` to `.user-text` or `.md p`: WebKit balances whole CJK paragraphs
  across every line, making consecutive paragraphs and bubbles fluctuate irregularly in width. Turn
  rhythm separates new turns (`28px` above `.block-user` with the `8px` slot gap) while keeping a
  prompt and its reply close (`12px` below the tail) and clustering consecutive user bubbles `4px`
  apart. No blank space is reserved under a finished turn (the spacer that held a collapsing card
  eases away once the turn is idle, see "The conversation never gets shorter while a turn runs").
  Regression gate: `runUserBubbleTest` in `scripts/web-shots.js`.
- **iPhone composer** keeps the field and toolbar visible with the keyboard up or down. It needs no grabber or swipe to grow.
- **No location or folder picker in the composer** (the user, 2026-12-04: "以后不会有除了 cloud/home 以外的 agent 启动点"):
  every new conversation launches from the cloud Home (`~`), so New Chat omits the location/folder
  chip and folder menu and sends no `cwd` on `POST /v1/sessions`, and the in-chat composer toolbar
  also drops the location chip (existing chats keep opening as before). `WebTab.shortMachine` remains for localhost/file tab titles in the right pane.
- **Composer copy and voice**. The placeholder is "Ask anything" everywhere. While
  recording the field keeps its background from the first moment, before any word. Tap the mic for
  hands-free recording with Cancel, waveform, Stop and Send, or hold the composer (280 ms, 12 pt slop)
  for three-way magnetic snap using the exact same icons and sizes with no adjacent text labels:
  left half snaps to Stop (keeps transcript in the input), right half snaps to Send (sends on release),
  and dragging outside the composer above or to the sides floats a circular Liquid Glass `✕` above
  the panel (out of its layout, the covered height unchanged) to cancel and restore the prior draft. Hysteresis
  is ±14 pt across the 50% split and box boundary; the bottom edge never cancels; initial touchdown
  within 26 pt of center biases to Send. Empty or unfocused drafts allow holding anywhere on the
  composer including toolbar buttons, except attachments. A hold consumes the button tap. Focused non-empty text reserves the
  text area for native caret/selection/paste while keeping the bottom toolbar and mic holdable (and
  mouse/iPad trackpad never hijacks non-empty input or uses `setPointerCapture`, `app-bugs#60`).
  The hold starts on the native panel's deadline even without a move or lift. A swipe before
  activation scrolls the draft (`ComposerHoldGesture`, zones in `VoiceZone.swift`, tested by
  `scripts/voice-zone-tests.swift`), which locks transcript scroll and suppresses `DrawerPanGesture`
  while held. On touch alone the
  stop button (or left-snap hold release) ends recording without focusing the field (no keyboard), and tapping trailing space after the text places the caret at the end (`app-bugs#187`); a tap on the field during recording ends it and
  goes on to edit. With a keyboard (Mac, or a keyboard attached; the user, 2026-12-01) Enter, ⌘D and the
  stop button end recording, keep the text and put the caret at its end; a second Enter sends.
  If the software keyboard was visible when recording started, tapping Stop keeps it down
  even when the system also reports a hardware keyboard.
  Escape cancels voice recording from anywhere in the window (the composer's own key commands while
  recording, and the page forwards it when it has the focus), restores
  the prior draft and returns the caret to the composer when a keyboard is attached (the user, 2026-12-04).
- **Keyboard shortcuts** (the user, 2026-12-04):
  - **⌘P** opens/closes the command center (replaces ⌘K; system Print is removed); **⇧⌘P** opens it
    in `>` commands mode and **⌘O** opens it in `@` agents mode, both with the caret placed after
    the prefix (unselected, never overwritten on the first keystroke).
  - **⌘F** focuses Search Chats (replaces ⌥⌘F; system Edit > Find is removed).
  - **⌘I** toggles the right pane (Members/Overview).
  - Chat actions use **⇧⌘** rather than ⌥⌘ where free of system conflicts:
    **⇧⌘R** Rename, **⇧⌘C** Copy ID; **⌥⌘P** Pin/Unpin; **⇧⌘A** Archive.
    Archive runs immediately from the menu bar, agent menu, Command Center, keyboard or a right
    swipe on a pinned row. Show only Archive in menus. A tooltip may explain the action.
    Stop the targeted agent, clear subscriptions, scheduled wakes and queued inputs, then unpin
    only after Kill succeeds. Keep history. On success return the archived chat to Home, or
    its member pane to Overview. Leave any other selected chat alone. Show failures in an alert.
    No archive state or section. Reorder mode reserves horizontal drags for changing depth.
    The composer `Stop` button (`⌘.`) continues to interrupt only the current turn.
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
- **Agent order** (the user, 2026-12-13): the composer's @, command center @ (⌘O) and Overview use
  `AgentOrder.Priority`. Show the focused agent's own working/asking workers, then its workers with
  output in the last 10 minutes, then other working/asking agents and other recent workers. Within
  these groups prefer newer work. Idle workers outside the window lose their creator boost. Overview
  keeps its interacted peers and direct subagents, @ keeps its board-wide search. Exact ids and names
  win over partial matches. Pins stay in manual order.
- **The composer's @** lists board agents. The draft shows names, never ids. No file
  mentions. A leading `@` is a normal mention like one anywhere else in the message: it stays in
  the text (rendered as an agent chip) and sends to the current conversation, never redirecting to
  another agent (the user, 2026-12-03). ⌃N and ⌃P move through every keyboard list as ↓ and ↑.
- **Copy ID copies the agent's board id as a mention**, `@workspace`, ready to paste into a message
  (the user, 2026-12-04); an id that already starts with `@` is never doubled. Every entry (agent menu,
  ⇧⌘C, command center, menu bar) copies `AgentFacts.copyableBoardID` (`Swarm/BoardID.swift`, tested
  by `scripts/board-id-tests.swift`), never its own `"@" + id`. A conversation that is not on the
  board has no Copy ID. Nothing copies a conversation id (the user, 2026-12-01).
- **Edge swipes** (the user, 2026-12-01: the old 32 pt strip was "clearly too small"): a sideways
  swipe starting within 56 pt of either side (`Space.edgeSwipe`) opens Chats (left) or the right
  pane (right), and pops or closes a pane over a page that scrolls sideways. Nothing in a page takes
  a touch that starts there, swipe to quote included.
- **iPhone right drawer** is a push stack (Overview, then peer, page, artifact, file); Back and the left
  edge swipe pop it. Opening a main conversation dismisses the drawer.
  Every floating-bar drawer page (`MembersView.topBar` for Overview and `PhoneMemberPane`,
  plus `PhoneArtifactPage` and `PhoneFilePage`; never `PhoneWebPage`, whose solid bar
  sits above `PageView`) renders one `TopEdgeBlur(depth: MembersView.topBarBlurDepth)` directly behind
  its bar controls, and `MembersView`'s push stack clips horizontally only (`HorizontalBoundsClip`,
  never all-edges `.clipped()`) so `phonePop` slides do not leak sideways while scrolled content and
  `TopEdgeBlur` extend seamlessly into the status bar and home-indicator safe areas (app-bugs#298,
  guarded by `scripts/agent-state-check.js`).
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
- **Agent navigation (2026-12-15)**. Only main conversation links and Overview peer or subagent
  rows open beside the current chat. A link inside the auxiliary chat opens in the main column,
  even when it names the auxiliary chat itself. Command Center, member shortcuts, sidebar, search,
  Channels and notifications all select the main chat. Keep each chat's own saved layout on wide
  screens. Never restore a pane over the selected chat in a narrow window.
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
  dimming -> smooth node sync -> soft 2.0 s breathing matching `Bloub.pose`); while `idle` or
  `asking` (18 fps), it keeps a calm gentle breathing, subtle 3D drift and live 3D eyes
  (natural 0.17 s blinks and micro-drift) rather
  than freezing. 3D eyes are wrapped onto the front pillow surface in 1:1 sync with the agent's
  regular avatar gaze, expressions and 0.17 s blinks. On wide panes (`>= 460 pt`, Mac/iPad) it uses
  a centered 640 pt 3-zone layout (wireframe left, compact 45° bars middle, `Age`/`Cost` column
  right, 136 pt tall on Mac Catalyst); on narrow phones (`< 460 pt`, 152 pt tall) unbounded scalars
  sit cleanly in the left corners without fake bars (`Age` since `SessionInfo.created` top-left,
  metered API `Cost` bottom-left, hover for per-model breakdown). On the right/middle, 3 bounded-scale
  metrics (`Cache Hit`, `48h Activity` discrete binary working/idle strip labeled with 48h total working duration, `Context` in tokens — the user replaced `First Token` with `48h Activity` on 2026-12-07, agent-details) connect to live 3D surface pins
  via exact 45° leader lines feeding into crisp 4.5 pt rounded bars with quarter ticks and 2.5 pt
  separated stepped-opacity segments on `Context` (sorted descending, `< 2.5%` slices folded into a
  single tail segment; hover for breakdown by kind). The cost is the
  current session's own, priced call by call so a session that changed model adds up right, and it
  is never a bill (Claude Max and Google AI Ultra are subscriptions); a model the runner has no
  price for is priced at its engine's default and the figure reads "~$1.24". Small sums keep three
  digits ("$0.042") rather than round to "$0.00". The card has no tap action. No name or "doing now" line, never the model, and no Parent/Started rows
  (the user, 2026-12-04, app-bugs#85: those live in the Agents list below). No swarm-wide map or rail
  strip any more.
- **No Agent Details, no Agents page** (the user, 2026-12-14, removing the Details action: "是的不要了";
  sidebar is Wiki, Runtime and Channels). A turn's steps reopen from the live card rows, the
  transcript's "N steps" and the selection pill as the `Reasoning` sheet (`ReasoningView`: Steps and
  Stats tabs, rows push `StepDetail`); on Mac it is the window-wide `StepSheet`.
- **Five-block Overview (`PaneOverviewView.swift`)**: every conversation shares the same 5 blocks
  (each hidden when empty; no Attention bar, no Board pane, no Progress Reel, no Archived section):
  1. `AgentScanCard` (the conversation's own scan card)
  2. `Progress` (the conversation's own `WorkProgress`, its engine's latest checklist)
  3. `Agents` (interacted peers from `GET /v1/sessions/<id>/peers` + direct subagents, ordered by
     work priority above then interaction recency + open-frequency lift; defaults to top 6 rows with
     a `Show all (N)` toggle for 200+ peers)
  4. `Webpages` (and active `Remote Desktop` sessions in scope)
  5. `Artifacts` (session deliverables from `GET /v1/sessions/<id>/artifacts`; items with `path` open
     directly in `FileViewerView`, others open in `ArtifactPaneView`)
- **Runtime page** (was Environment; the user picked it from rendered mockups and an HTML demo, 2026-12-15,
  runtime-page): four sections in a native segmented control, Usage (opens first), Plugins, Processes,
  Settings (`.principal` on iPad, centred titlebar overlay with `.macTitlebarInteractive()` and
  `.toolbar(removing: .title)` on Mac Catalyst, `.safeAreaInset(edge: .top)` below the title on iPhone).
  No Status tab ("基本上每一页都是关于某个东西的状态啊"). Each section shows signals and numbers as they are;
  nothing is picked out, ranked as a problem or colored for crossing a threshold ("不要替我呈现找问题…
  need attention 这种的，并不好"). The old stored tab `repos` opens Settings.
  - **Usage**: one tile per account, its lowest key limit large with a bar and reset time, the other key
    limits in a line. Then each agent's share of the metered cost (what the same tokens cost on the API,
    so cache reads do not swamp the rest; runner `agentuse.py`) for Today or 7 Days: one stacked bar by
    engine, then the agents with an engine dot, a share bar, their top plugins and plugin calls ("我也需要
    能看到我们不同的 agent 的用量占比"). The first twelve show; the rest fold into one row that opens in
    place. Settings has no Usage pane any more.
  - **Plugins**: one table in call order (enabled servers by calls, then local, then off) with each
    plugin's calls per day this week as a sparkline, the failed share as a bar and the last day's checks
    as a strip. No switches here ("我基本上不会 toggle"). A row opens its status, MCP tools (7-day counts
    per tool) and contents under it on wide windows and pushes them on the phone. No list of single calls
    (the user approved dropping them, 2026-12-14, simplification study C5). The runner reads plugin state
    from files, never `agy plugin list` (1.3 s a call).
  - **Processes** ("还有我们的后台运行的呢，后端内存用量"): per machine (a chip each when there are
    several) tiles for memory, swap, load on N cores and disk; memory by kind as a stacked bar and a table
    (runner, each engine's hosts, plugin servers, agent commands, services, Drive, other) with memory,
    CPU and count; a kind opens to its processes (name, folder, memory, CPU, age). Runner `processes.py`.
  - **Settings** stays inside Runtime, not App Settings ("setting 是不怎么经常打开的"): swarmd's
    `environment` config file, written whole over the version read (a refused write is taken back and
    the file read again), one line at the top for what the container applied ("Up to date on cloud").
    Groups: General, Accounts, Repositories (clone state, git's own reason for a failed clone, Edit to
    remove, Add Repository in place), Plugins (the switches, two across wide), Git, Runtime, Network,
    Secrets. A plugin the environment lists is switched in the file (`plugins[].enabled`); one it does
    not list stays the machine's own, switched through the runner.
  `ONLY=tools,environment,runtime node scripts/web-shots.js` (in the gate) checks all of it.
- **Subagents are their parent's hollow clones.** A subagent (agy's invoke_subagent, Claude Code's
  Agent) belongs to the tool call that started it, not to the board (the user picked this, 2026-11-30).
  Everywhere it shows it is its parent's mark hollowed out (`Look.hollow`, `Bloub.svg({hollow})`): a
  tint inside, the color as outline and eyes. In Overview's Agents list, direct subagents of the
  focused agent appear as rows alongside regular workers (with a `Subagent` tag, newest step and
  running time), while a worker's subagents hang under that worker's row on a right-angle line
  (`SubagentStem`) with their newest step and how long they have run; in the reasoning card its
  call's row carries the clone; its report is a
  received row with the clone. It is listed only while its call runs, opens read-only ("Subagent of
  …"), and never shows in the chat list, search, @ or as a plan owner. Its menu is Open parent,
  Copy Session ID.

## Wiki page

Called Memory until the user renamed it, 2026-12-04 ("Memory 重命名成 Wiki 吧"): every label says Wiki (chat
list row, title, command center "Open Wiki", search), with a book symbol; the code keeps `Page.memory`,
`MemoryView`, `page: "memory"` and the runner's `/v1/memory` routes.

`MemoryView` over `Web/pages.html`, data from the runner's `/v1/memory/files`,
`/v1/memory/timeline` (the memory Worker's day timeline), `/v1/memory/status`, `/v1/memory/dream` and
`/v1/instructions`. the user, 2026-12-03: "上面时间线默认是这一天，也可以划拉一下选择一个范围。然后底下的左边是文件树，右边是具体内容"; 2026-12-05 picked Option A (syntax-highlighted Markdown source editor + tree-top Sidecar & weekly consolidation status).

- **No tabs:** one page, no Activity/Wiki/Instructions split. Under `Changes` and `Sidecar` sits a
  dynamic `Rules` section (the user, 2026-12-12: ground-truth view of every global instruction and rule
  file actually loaded by Claude Code and Antigravity, deduplicated by `realpath`—including
  `AGENTS.md`, `PRINCIPLES.md`, `.gemini/AGENTS.md`, `CLAUDE.md`, `~/.gemini/config/rules/*.md`,
  enabled plugin rules, and `~/.claude/rules/*.md`), followed by `Memory` (`Profile`, `Preferences`, and
  folders). Each rule row uses its real filename (adding a concise disambiguating path prefix such as
  `.gemini/AGENTS.md` when filenames collide), engine mark (Agentix blue for dual-engine, Gemini
  gradient, Claude orange), and token count; its detail header stays uncluttered with just the filename
  and active engine pills (no mount-path list in the header; the single path stays in the footer),
  byte budget against Antigravity's 24 KB per-file cap when applicable, and inline creation (`+` beside
  `Rules`) and deletion of custom rules.
- **Syntax-highlighted Markdown editor (shared by every Wiki file and Rules file):**
  opening any file puts you straight into the live syntax-highlighted raw Markdown source (dimmed YAML
  frontmatter, dimmed headings/list markers, tinted `[stated]`/`[observed]`/`[inferred]`, inline code,
  and blue `[[wikilink]]` tokens), with no custom entry-list mode. Runs on a single-layer local
  CodeMirror 6 bundle (`Web/vendor/codemirror-wiki.min.js`) with native caret/selection/IME—never a
  transparent `<textarea>` stacked over a highlight backdrop (`app-bugs#268`). Lines added or edited in the
  selected day-strip range get a green or orange left gutter bar. Outgoing `[[slug]]` chips sit above
  the footer for one-tap navigation, and incoming backlinks open from the footer's backlinks button.
  Edits auto-save 0.7 s after the last keystroke (`/v1/memory/write` for Wiki files,
  `/v1/instructions?target=<key>` for editable Rules; read-only plugin-bundled rules open read-only);
  an emptied editor never saves, and a failed save keeps the typed text with a red error and Revert.
- **Sidecar & weekly consolidation view:** the `Sidecar` tree row shows a live green/red status dot
  and compact age or backlog count (`2m ago`, `Offline`, `N stuck`). Opening it shows the 24-hour
  48-bar heartbeat strip, pending turn count, 24-hour pass totals, weekly consolidation (Dream) state
  with a `Run Dream` button (`POST /v1/memory/dream`), and recent passes, reusing `.tcard`, `.strip`
  and `.kv` from `pages.css`.
- **Day strip** (a calendar row, the user asked for a prettier timeline than a chart): weekday, date, the
  day's new (green) and changed (orange) bars. Opens on today; tap a day, drag across days for a range,
  shown as one blue capsule with solid ends. Its head: the range, "N new, M changed, ±K tokens", and on
  the right the library's size and file count, so bloat shows.
- **Tree:** Changes, Sidecar, Rules (dynamic ground-truth dual-engine rules), then Memory (Profile, Preferences, folders). A row shows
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
   shorter while the turn runs, and only one status row sits below replies. Toggle Progress
   and check that the messages and the composer stay in place, including through Steer and completion.
   A new or changed large area follows "Page transitions": record a switch into and out of it
   (`-cycle`, see docs/notes/swarm.md) and read the frames. No frame is empty paper between two
   pages that were both ready, the old content never holds still and then snaps, nothing moves.
6. With Show Agent Messages off, no agent's message shows.
7. Dictate into the composer and end it (send, and stop), and open a new and an existing chat with
   the keyboard up and down: the composer's bottom edge and width are the same before and after (the stop button raises no keyboard),
   and neither it nor the page drops in from above (record it, read the frames). On the Mac, switch
   between a chat with the right pane open and one without, and to New Chat, with
   `-motionProbe YES -motionStall 800`: the composer is centred under the page in every frame. On New Chat the
   title rises with the composer when the keyboard comes up and never moves down first. With active
   chats listed, it stops below the drawer button so the first letter stays visible.
8. No visible instructional text, no `·` or `|` between values (AGENTS.md "UI copy").
   No line between two areas: a card instead, or a vertical line that runs the window's full height
   ("Dividers").
9. iPad and Mac still lay out (the same code runs on all three).
10. A new decision from the user goes into this file in the same PR.
11. Do not ship it yourself: merge, then hand it to @release (AGENTS.md), who alone bumps the build
    number and uploads to TestFlight. The release goes to the **main app** (`com.example.agentix`, the
    only app that gets notifications; the user rolls back in TestFlight if a build is bad), and to
    Agentix Beta only when asked.
