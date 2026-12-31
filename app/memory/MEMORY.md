# What this project knows (the app)

Started fresh for the first release, 2026-11-15; the app's earlier history
is not here. Add to this file as you learn by building, for a reader you
have never met.

- **No dependencies, no build.** The app is Node's standard library
  (`package.json` has no dependencies), served from `src/server.js`, with
  the page in `public/`. `npm test` runs `test/` and `tools/*.test.js`.
- **Composer limit notices follow the next model** (`public/thread-experience.js`).
  OpenCode's timed windows belong to `opencode-go/` models; Fireworks spend
  is not a reset window, and Free does not use the Go meter. A failed
  OpenCode turn uses its recorded model instead.
- **Outside taps** dismiss on the completed click. The shared menu controller
  pairs each popover with a hit target in the browser’s top layer so embedded
  documents and parent menus are covered too. See the [gesture checks and
  screenshots](../docs/menu-surfaces.md#outside-taps).
- **Thread quotes** sit outside `.user-message-body` so the shared collapse
  measurement reads only the author's text. Quote controls hand off focus to
  the source message. Direct message URLs land with the same temporary wash
  and leave focus alone. See the [browser captures](../docs/evidence/thread-quote-polish/README.md).
- **Agent creation cards** use the broker's creation message for their place
  in thread history and the active roster for the display name and face.
  The app projects older announcements onto the agent ID at the thread
  reader. See the [browser captures](../docs/evidence/agent-creation/README.md).
- **Panel and list navigation** is specified in the [workspace navigation guide](../docs/wide-panels.md#back-and-forward).
  The phone tab bar belongs to the visible list root, even when a panel stays mounted behind it.
  Keep navigation changes in the surface history. Reconstructing a whole workspace from a tab or the address bar can tear down another pane's live editor.
- **App viewers** put Refresh first in App actions above the card’s browser and
  copy actions in the same menu shell; same-origin embeds reload in place to
  keep in-app routes, while cross-origin or blank/errored frames remount by key
  and loading/unavailable states retry the catalog. Back walks the owning
  panel’s history. The side viewer’s menu can close the full panel from any
  step in that history. See the [browser captures](../docs/evidence/app-viewer/README.md).
- **Vault file deletion** requires the broker capability and endpoint in
  [the Files deletion contract](../docs/files-deletion.md). After confirmation
  from the broker, remove the file from both panels’ visit trails so Back and
  Forward can still restore the surviving visits. Undo refreshes the file's
  containing folder while keeping the restored panel on its current visit.

- **The + sheet has three choosers** (`page/composer.js`), all kept in the
  page because Safari won't open a detached input. The file and library
  choosers have no `capture`, so a phone offers its gallery. The camera
  chooser (`accept="image/*"`, `capture="environment"`) is drawn only when
  `data-device-kind` is `phone` (coarse pointer, set by `theme-boot.js`),
  because recent Android Chrome sends image+video `multiple` to a photo picker
  with no camera. A desktop would just open a second file picker. See the
  [captures](../docs/evidence/take-a-photo/README.md).

- **The app holds no authority.** It reaches agents only through the
  session broker's narrow, authenticated interface (`broker/README.md` at
  the repository's root); it never sees a path of the server or a
  credential.
- **Market reviews** arrive in the list. A plugin’s declaration arrives
  separately with its details. The review button can open before that second
  request finishes. A reviewer can use `note.changed` for a documentation
  edit, so its presence alone does not establish wider permissions.
  When checking desktop wrapping, measure the rendered text range. The
  enclosing review button can fit even while a child clips the warning.
- **The domain is the install's.** Nothing in the app names a domain; the
  deploy layer hands the app its origins (`bin/deploy`, `service_env`).
- **It runs on the host, not in a container** (since 2026-11-16): a systemd
  unit with its own uid, a read-only system and a state directory
  (`SPEECH_DIR`, `APP_MEDIA_DIR`). It listens on `APP_HOST`, loopback by
  default. Nothing in the app may assume `/storage`, a container or a
  writable `/tmp` beyond its own.
- **Page previews** start the host's Chromium headless shell through `choom`
  at `APP_PREVIEW_OOM_SCORE_ADJ`, with WebGL drawn by SwiftShader
  (`--use-angle=swiftshader --enable-unsafe-swiftshader`): without those two,
  a WebGL page stalls the screenshot until the capture times out.
- **Themes and page plugins** live in `public/themes/` and
  `public/plugins/` and form the Shipped layer with the runtime's own
  `plugins/` (`docs/plugins.md` at the root).
- **`public/claim.html`** is the claim page: one self-contained file under a
  strict CSP, served by the runtime's claim service before the server has
  an owner (`docs/install.md`).
- **Sun mode shift** lives in `public/sun-shift.js` and is driven by
  `public/theme.js` only on live visible Sun boundaries when
  `prefers-reduced-motion` is not `reduce`: it supports `instant` (0 s immediate
  switch), `3s`, and `10s` (default), normalizing legacy persisted
  `fast`/`normal`/`long` to `3s`/`10s`/`10s`. For non-zero durations it
  snapshots both modes' resolved `:root` colour tokens via `getComputedStyle`,
  drifts surfaces in OKLCH across the chosen duration, flips inks (including
  paired inverted `-ink` tokens) near the midpoint, switches `data-theme` and
  `theme-color` at `p = 0.5`, and removes all inline overrides on completion or
  manual interruption. `public/themes/*` and non-`public/tokens.css` files in
  `public/` are tested against literal colour patterns by `test/themes.test.js`.
- **Agent faces have no emoji** (retired 2026-11-16): an agent's face is
  always the theme's drawn face (`blob()` / `agentFace()`) or its uploaded
  image (`face`). `sessions.js`, `agent-profile.js` and `agent-drafts.js`
  ignore any `emoji` field on agent/draft records, and the profile face
  control is a `menuSurface` popover (`st.faceMenu` / `.profile-face-menu`)
  anchored to `.profile-face` (exempt from `button-tiers.css` popover
  suppression so **New thread** keeps its primary pill) offering a large face
  preview, `Upload a picture`, and (when a picture is set) `Use the theme’s
  face`. Thread icons (`thread.icon` in `thread-identity.js`) remain a
  separate concept.
- **Files row selection and action hovers** live on `.fs-entry` (`.on` for main,
  `.in-side` for side, with `:has(> .setrow.on)` / `:has(> .row-side-mark)`
  fallbacks so `files.root` plugins reusing `.fs-entry` inherit them): the row
  wrapper paints the surface fill and `.fs-words::after` rule while
  `.fs-entry > .setrow` stays transparent, and `button-tiers.css` excludes
  `.fs-entry *` from its general opaque `--paper-hover` rule (which has
  specificity `(0,6,0)` from `.approve .allow`) so `.fs-rowmenu` and
  `.row-side-action > .iconbtn` share a rounded translucent tint.
  `files.revealOpen(root)` scrolls an off-screen `.fs-entry.on` into view once
  per `(folder, file)` visit.
- **A test that opens a thread must close it.** `createThreads().open()` (and
  `create()`) attaches the live-updates stream through the global `fetch`; when
  that fails it reconnects every 2.5 s (`threads.js`, `connect`'s retry) for as
  long as the thread is open. A test whose assertion throws before
  `threads.close()` leaves that timer behind and its file never exits, even
  with `--test-timeout` (the test is over; the process is not). Close in
  `t.after`, and stub `fetch` with a stream that ends on abort
  (`test/first-day-polish.test.js`, `test/thread-opening.test.js`). Find a
  hang's timer with an `async_hooks` hook on `Timeout` that records the stack.
- **Day-one decisions** (`docs/first-day.md`): the new agent's review is a card
  in the thread's flow; Loam's lines are drawn without ids
  (`formatSystemLine`); a failed turn stays inside the agent's own turn with
  one in-turn failure capsule (`.tt-end`, `failedTurnInfo`), muted held
  half-replies (`.tt-cut`) replaced cleanly on retry, and `Reconnecting…` during
  retries;
  Files hides the three developer shortcuts until their folders hold more
  than the install put there; Sign-in reads passkeys only from a host relay
  at `/_loam/passkeys` and removes them only on the portal. Any change to the
  broker's words for drafts and first threads must keep `formatSystemLine`'s
  patterns (copied from `bin/session-broker`) in step.
- **Before/after pictures** come from running the same capture script in a
  `git archive` of the commit before (`test/first-day-polish-browser.mjs`):
  the fixture and the scene steps must not depend on the change, so the script
  finds controls by role and text that exist on both sides, or skips a step
  that is not there.
- **Settings › Market** (2026-11-18, `docs/market.md`): a sheet of kind
  `market`, drawn by `page/market.js` and placed by `page/sheets.js`; its
  install sheet is an `app.overlay` so a thread can open it by id. Three
  things a full-window surface has to undo: the rail's foot rises above any
  centred popover (`menu-surface.css`) and showed through the Market until
  `market.css` lowered it there; the shared 44px hit area inflates a picture
  of a button (a swatch's Send pill) unless that pill opts out; and a test
  reading a class straight after a keypress reads the last frame (the page
  redraws on the next one): wait for the class.
- **Browser tests already failing on `main` at 0.2.4** (same first error with
  and without the Market): app-modal, menu-surfaces, plugin-preferences,
  settings-review (cover captions' contrast), sheet-layers, five-themes,
  plugins-polish, plugin-host, theme-options. Compare against a `git archive`
  of `main` before blaming a change.
- **A listing card in an agent's reply** (2026-11-18, `docs/market.md`, "A
  listing card in a thread"): `threads.js` cuts an agent's text at card
  lines (`splitCards`, `public/market-card.js`) and draws them with
  `host.marketCards` between cached prose pieces. The cards must stay out
  of the prose cache (`progressiveProse` keeps a node per text), or a card
  would never turn to Installed. The prose slot for a message with no card
  is unchanged (`index`), so nothing else re-renders.
- **One empty state** (2026-11-18, `docs/empty-states.md`): `emptyState()` in
  `public/empty-state.js` draws every place with nothing to show: the blob,
  one object, a title, one line, at most one action. A size class and an
  object class live on different nodes but share the `empty-state-` prefix,
  so no size may share an object's name (a size called `page` once painted
  the board's page object as a padded box). The sprout plays its motion once
  per appearance only because `morph()` keeps the SVG node; a key or a
  wrapper that changes between redraws would replay it. On a wide screen,
  where the list column and the pane would both be empty (no threads, no
  apps), the pane says it and the list stays quiet.
- **Whose engineer the app has.** Since 2026-11-19 work on the app is the
  Loam engineer's `scope: app` (a brief to `Loam` with `scope: app`): it
  runs in `app/`, a landing refuses any path outside it, `npm test` in
  `app/` is the test, and `deploy` restarts the app's unit and never the
  session broker. Work that needs the broker or the deploy layer too is a
  Loam brief without a scope.

## 2026-11-18 — the Market as a store

- **`button-tiers.css` ties a plain `.market .pillbtn.x:not(.primary):not(.secondary)`
  and wins by coming later.** Its `:is(...)` list takes the specificity of
  its strongest member (`.approve .allow`, two classes), so the tier rule is
  (0,6,0). A Market button with its own paint (glass over a photograph, the
  hairline "Try it first") needs one more class than that, e.g.
  `:root .market .pillbtn.market-glass.market-try:not(.primary):not(.secondary)`.
  Read the computed style in a browser; a screenshot of dark text on a
  photo was the only sign.
- **Literal colours live only in `tokens.css`** (`test/themes.test.js`
  greps every other file for `#hex` and `rgba(`). Paint over a photograph
  from the core caption pair `--theme-cover-ink` / `--theme-cover-shade`,
  with `color-mix(in srgb, var(--theme-cover-ink) 16%, transparent)` for
  glass and gradients.
- **`control-style-guard.mjs` wants every audited control at least 40px
  tall and painted in tokens**; small Market pills are 40px, and the glass
  buttons (the photo exception) are left out of its selector by name.
- **The colour-family check walks up to the first opaque background.** A
  photo frame painted `--theme-cover-shade` is outside the families it
  judges, so white words over it are not read as low contrast against the
  page, and they stay legible while the picture loads.
- **A sticky element cannot outlive its parent.** The phone listing's
  buttons dock at the foot as a second copy (`dock`) in the Market's frame,
  shown once the copy under the title has scrolled above the scroller
  (`watchDock`, on the body's scroll), not as `position: sticky` inside the
  header.
- **In a dock that is always drawn but hidden, selectors find two.**
  `.market-listing-acts` matches the dock's copy on a phone too; tests and
  captures use `.market-listing-head .market-listing-acts`.
- **Files home empty Shortcuts** (2026-11-18): `homeShortcuts()` in
  `public/files.js` renders `.fs-noshort` as a plain muted paragraph aligned
  with `.fs-kicker` (no `.card` surface or icon tile), still gated behind
  `st.roots.loaded && !st.roots.error`.
- **Streaming Zip64 folder archives** (2026-11-18, `src/archive.js`,
  `GET /api/files/archive`): relays `/v1/files/archive` when the broker offers
  it and otherwise streams Zip64 over `/v1/files/list` + `/v1/files/download`,
  excluding `.git`, `.stversions`, secrets, symlinks and `spaces` churn.
  Requires `Remote-User` (`signedIn(req.headers).username`), returning `403`
  (not `401`, which would trigger `auth.js`'s `/up` session-renewal retry
  loop on a browser preflight `&check=1`). In `streamZipArchive()`, abort only
  on `res.on('close')` when `!res.writableFinished` — never `req.on('close')`,
  which fires immediately on a bodyless `GET` in Node HTTP. Playwright's
  `extraHTTPHeaders` is not attached to Chrome DownloadManager requests, so
  `test/files-archive-browser.mjs` puts a local `authProxy` in front of `app`
  to model Caddy's `forward_auth`.
- **First setup and backup** (2026-11-20): The welcome screen opens the hello
  thread after provider sign-in and skips welcome when a provider is already
  connected. This path runs independently of the plugin catalog. Settings ›
  Plugins (`public/plugin-settings.js`) shows “Off-box backup is off” on the
  list and detail rows when Git backup is off. Turning it on there opens
  access to the plugin's repository setup.
- **Back from profile files** (2026-11-20). Keep the profile tab on its source
  history entry. A profile folder also gets its own entry on desktop. Restore
  the destination modal after document routing during `popstate`; a microtask
  queued in a capture listener can run before the document router. A confirmed
  missing main thread replaces its current URL with Chats and keeps any app
  modal that was open there. See `docs/agent-profiles.md` and `docs/wide-panels.md`.
- **Markdown parse cache keys** (`public/markdown.js`): `parse()` memoises by
  both the input text and the link-recognition state (`linking`, whether
  `linking.from` enables relative paths, and `vaultUrls` versioned in
  `setVaultUrls`), so linkless callers (`imageRefs()` for reply attachments,
  `strip()` for previews) never poison later `markdown(..., { onLink })`
  renders. The other module flags (`imaging`, `softening`, `vaulting`,
  `anchoring`) are read only during rendering. See `test/markdown.test.js` and
  `docs/evidence/chat-wikilink-cache/README.md`.
- **Inline reply images and portrait sizing** (`public/chat-ui.js`,
  `public/style.css`): never use raw `< 1` ratios as `flex-grow` on
  `.reply-figure` — when `flex-grow` sums below `1`, CSS Flexbox §9.7 distributes
  only `sum × free space` and shrinks portrait images a second time. Scale
  `flex-grow` by `100` (`calc(var(--frame-ratio) * 100)`), clamp `--frame-ratio`
  to at least `0.45` (9:20, top-aligned) for ultra-tall captures, give
  portrait-only rows (`.portrait-row`) a `min(520px, 58vh)` desktop height cap,
  pack multi-image rows so no item drops below `190 px` in the `760 px` desktop
  column, and size single/stacked `.reply-image` frames directly so
  `.reply-caption` keeps a `62ch` reading measure. See `test/reply-images.test.js`,
  `test/portrait-images-browser.mjs`, and `docs/evidence/portrait-images/README.md`.
- **Open-thread live stream recovery** (`public/threads.js`, `public/link.js`,
  `public/thread-record.js`, `public/app.js`): an open thread's event stream
  (`/api/threads/:id/events?after=…`) runs through `createLink` with
  `stopOn404: false` (so transient 404s confirm removal rather than stopping)
  and `watchdog: true` (detecting both missed `: ping` keepalives after
  `pingMs + STALE_MARGIN_MS` and hung `connecting` fetches after
  `CONNECT_TIMEOUT_MS`). Returning from `hidden` (`visibilitychange`), `resume`,
  `online`, `pageshow` (`persisted !== false`), or a network-type switch calls
  `tick(..., { resync: true, backoff: true })`, which reopens the stream cleanly
  without flashing a disconnect notice unless the fresh attempt fails; the 5 s
  `pageHeartbeat` passes `backoff: false` so it checks staleness without cutting
  short retry backoff or flickering the notice. Out-of-band HTTP send responses
  (`PUT`/`POST /messages`) pass `advanceCursor: false` to `applyThreadEvent` so
  they never advance `open.after` over unseen messages, and `watchSendEcho`
  resyncs after 3.5 s if the SSE stream fails to echo the accepted message. See
  `test/thread-live-recovery.test.js`, `test/thread-live-recovery-browser.mjs`,
  and `docs/evidence/thread-live-recovery/README.md`.
- **Hosted non-Markdown file panels and Files 404** (`public/file-panel.js`,
  `public/files.js`, `public/page/side-panel.js`, `public/store.js`,
  `public/auth.js`, `public/style.css`): core hosts `files.viewer`
  `slot: 'panel'` across all non-Markdown viewers (including HTML live preview
  and the side panel beside a chat) by passing `wide: true, hosted: true` so
  existing panel plugins hand back their kept DOM node for both desktop and
  phone. Core owns the toolbar toggle button (`.fs-comments-btn.dc-pbtn`) with
  live unresolved count badge, per-device persistence (`store.filePanel` /
  `loam-ui.file-panel`), automatic desktop default (closed when empty,
  auto-opened on unresolved comments until closed; phones always show the file
  first and open `.fs-panel-sheet.dc-panel-dlg` on tap), close (`×`),
  `Escape`-inside-panel (yielding to `.dc-edit-fld`), and composer focus only
  when empty. At `@container (max-width: 780px)` (narrow desktop split panes),
  the panel slides in as a right-edge overlay drawer over a scrim instead of
  stacking under or crushing an HTML iframe. Files 404s render a calm
  `emptyState` (`.fs-notfound`) with **Back to Your files**, and
  `failureSentence(text, status)` avoids mapping 404 `/v1/` strings to the
  busy-box message. See `test/file-panel.test.js`,
  `test/file-comments-panel-browser.mjs`, and
  `docs/evidence/file-comments-panel/README.md`.
- **Shared file links and file headers** (`public/markdown.js`, `public/files.js`,
  `public/page/files.js`, `public/page/side-panel.js`): every inline file link in
  `markdown()` renders as a plain `<a class="filelink">` with no `.filelink-side`
  button, and every link click goes through `openFileRef()` + `linkTarget()`
  (plain click opens in the side panel when wide, Cmd/Ctrl-click opens in main,
  phone opens full-screen with Back; `openFileRef` inspects both `event.currentTarget`
  and `event.target` for `[data-panel="side"]` so delegated plugin listeners route
  correctly, and opens non-vault web URLs synchronously to keep user activation).
  Main and side file headers share `fileHeaderParts()` and `openFileMenu()` so
  every viewer (including HTML in side and main) exposes primary actions (Share,
  `files.viewer` `slot: 'panel'` toggles such as Comments, read-aloud) in the
  header and keeps secondary actions (Reload, Open in new tab, Copy link, Download,
  View source / Preview) inside `⋯`. When a custom `files.viewer` plugin owns a
  file in the side panel, `.side-head` omits duplicate `files.action` / `readAloud`
  controls. See `test/files-links-headers-browser.mjs` and
  `docs/evidence/files-links-headers/README.md`.
- **Agent draft card and trailing scroll clamping** (`public/agent-drafts.js`,
  `public/threads.js`, `public/follow.js`, `public/style.css`,
  `public/button-tiers.css`): `.agent-drafts` renders inside `.msgcol` after
  the message rows with `data-thread-trailing="true"`. `follower({ pinTarget })`
  clamps `pin()` against the last message before any `[data-thread-trailing]`
  block so a tall trailing card or short keyboard viewport can never push the
  newest message above the top of `.tt-stream`, while leaving ordinary threads
  untouched. `following()` and `scrolled()` test `atTarget()` (the capped
  target when `pinTarget` caps, or the raw bottom when uncapped) rather than
  always counting the raw bottom as following, so scrolling to the bottom of a
  tall trailing card (or expanding via `o.focusDraftCard` to the raw bottom)
  never snaps back up on redraws or resizes; `threads.js` tracks `o.atBottom`
  separately for `markRead` and saved visit places, and `rememberReading()`
  skips `o.focusDraftCard` and avoids falling back to a stale
  `o.readingPosition` when a live pane has scrolled past all messages into a
  trailing card. `syncScroll()` + `o.scrollPane` + `o.replyAnchorTop` also
  detect an un-delivered scroll on the live pane before `rememberReading()`,
  `afterRender()`, or `o.readingObserver` runs so a redraw or resize that
  arrives before the async `scroll` event never restores a stale anchor over
  the reader's scroll (and still marks read when reaching the bottom).
  Expanding a draft card scrolls calmly to the card header (`o.focusDraftCard`)
  and releases follow if it overflows; sending a message, a new turn starting,
  a new non-system reply, or a new draft revision collapses expanded cards back
  to their compact form without interrupting mid-turn streaming (`message.delta`)
  or redundant `load()` calls for the same revision. A quiet close button
  (`.agent-draft-close`) hides the current `(draft, rev)` locally
  (`loam-ui.dismissed-drafts`) without deleting the draft on the host; any new
  revision clears the dismissal and returns the card collapsed. See
  `test/agent-drafts.test.js`, `test/follow.test.js`,
  `test/trailing-card-scroll-browser.mjs`, and
  `docs/evidence/agent-draft-card/README.md`.
- **Anchored open question and approval cards** (`public/thread-record.js`,
  `public/thread-experience.js`, `public/threads.js`): thread-engine
  `broker.permission_request` events arrive without a `message_id`, so
  `applyThreadEvent()` records `after_message` (the last non-streaming message
  ID, or `null` when empty) on first arrival and preserves it across reconnect
  `thread.snapshot` replays. `placePermissions()` anchors unmatched cards right
  after `after_message` inside `messageRuns()` — sitting below the persona's
  own streaming draft only while no newer message has landed after the anchor,
  and falling back cleanly across grouped join notices, hidden empty replies,
  or older pagination windows (with `data-thread-trailing="true"` as a safety
  net for any unanchored card lacking `after_message`). `showReply()` also
  suppresses an empty streaming draft while its persona has an open unmatched
  permission (matching `threadWaiting()` returning `null`), avoiding a ghost
  speaker pill between a sent follow-up message and another agent's reply. See
  `test/threads.test.js`, `test/thread-waiting-redraw.test.js`,
  `test/permission-card-scroll-browser.mjs`, and
  `docs/evidence/permission-card-scroll/README.md`.
- **Document-style Markdown tables** (`public/markdown.js`, `public/style.css`,
  `public/files.js`, `public/thread-replies.js`): `.md table` uses `width: 100%`
  inside a `fit-content` frame (`min-width: min(100%, 44ch); max-width: 100%`)
  rather than `width: max-content`, with `15 px / 1.45` tabular-numeral body
  rows, `12.5 px` weight-`600` muted headers over a single `--paper-rule-strong`
  rule, lighter `--paper-rule` row hairlines, and `color-mix()` rules in
  `.say.user.md`. `tableAt()` / `renderTable()` emit `data-col`
  (`compact` / `medium` / `prose`), `data-nowrap` for short cells (`<= 14`
  chars) in mixed columns, and `data-wrap` for long headers (`> 18` chars) so
  short values stay unbroken while prose columns wrap with sensible minimum
  widths and links/code wrap cleanly (`overflow-wrap: anywhere` on `a`/`code`,
  `break-word` on `table`). `fitPreviewTables(root)` observes every
  `.md .tablewrap` for `data-edges` fade masks across chat and Files preview,
  `replyGesture` excludes `.tablewrap` so touch swipes never fight horizontal
  scroll, and `@media (hover: none)` drops the permanent table Copy pill and
  `52 px` top band while desktop keeps the hover Copy pill. See
  `test/markdown.test.js`, `test/style.test.js`, `test/chat-tables-browser.mjs`,
  and `docs/evidence/chat-tables/README.md`.
- **App size (0.9-base default, 60%–200% range, full-width `#app`)**
  (`public/scale.js`, `public/size-local.js`, `public/theme-boot.js`,
  `public/theme.js`, `public/page/settings.js`, `public/style.css`,
  `src/appearance.js`, `tools/appearance-registry.js`): `#app` uses `width: 100%`
  with no `460px` ceiling so zoomed-out phone surfaces stay edge-to-edge. UI
  size `60%`–`200%` (slider step 5, `−`/`+` and keyboard steps 5% up to `150%`
  and 10% above `150%`) maps to `--ui-scale = Math.round(size * 9) / 1000`
  (`0.54`–`1.80`, with `100%` = `0.9`), and `uiScale()` accepts `0.5`–`2` so
  `layoutPixels()` stays accurate for popovers, anchors, and sheets across the
  full range. On narrow high-zoom phone canvases (`<= 240px` layout width),
  `.nav` compacts inside `@container`, `.appearance-card[aria-labelledby="appearance-size"]`
  stacks the slider full-width above `−`/`+`, and `.composer-actions` wraps
  with `.composer-end { margin-left: auto; flex: none; }` (pairing `extra`,
  `microphone`, and `send` on the right edge wherever a break occurs) and
  `.composer-box .modelbtn { max-width: calc(100% - 48px) }` (keeping
  `.composer-actions` free of `@media`/`@container` rules per `test/style.test.js`).
  `.tt-list` (`container: list / inline-size`) compacts `:root .tt-list :is(.home-head,.list-head)`
  (outranking `running.css`'s `.tt-list .list-head`) so title and 4–5 actions
  stay on one row, `.tt-list .tt-row` stacks `.srow-meta` under `.srow-who` with
  a `36px` avatar, `overflow-wrap: break-word` two-line title clamp, and bottom-row
  hover `.tt-row-pin` inside `@container list (max-width: 280px)` (`public/threads.css`,
  with `public/thread-selection.js` placing the desktop selection underline below
  stacked `.srow-meta` while leaving `60%`/`100%` `80px` rows untouched), `.strip`
  uses `repeat(auto-fit, minmax(72px, 1fr))` (`58px` with `48px` blobs at
  `<= 265px`) to fill/centre rows at `60%–200%`, and `.desk`
  (`container: desk / inline-size`, `<= 960px`) trims `.rail` (`64px`) and
  `.listcol:not(.away)` (`260px`) so high-zoom desktop keeps two panes with a
  generous thread pane. Extended sizes (`60`–`70` and `155`–`200`) cache locally under
  `loam.appearance.size` when an older host rejects them and migrate once the
  host accepts `60`–`200`. See `test/appearance.test.js`,
  `test/appearance-browser.mjs`, `test/app-size-browser.mjs`, and
  `docs/evidence/app-size/README.md`.
- **Desktop Show sidebar lives in the left rail** (`public/page/layout.js`,
  `public/threads.js`, `public/style.css`, `public/panels.css`,
  `public/tokens.css`): when the desktop list column is hidden (manually or by
  below-1700 side-panel auto-tuck), `builtinRail()` renders the keyed
  **Show sidebar** control (`button.iconbtn.railround.showbar`,
  `key: 'show-sidebar'`, `icon.panelLeft(20)`) directly in `.rail` above
  `.rail-foot` (pushed down with `.rail > .showbar { margin-top: auto }` and
  `.rail > .showbar + .rail-foot { margin-top: 0 }` so `.rail-foot` still holds
  only Activity and Settings, labeled `.railtab`s stay grouped at the top, and
  no rail sibling shifts when toggled). **Hide sidebar for a focused view**
  remains in the list column header (`rail.section.list({ collapse })`). Main
  pane headers no longer carry `.showbar`, `--pane-lead` padding for Show
  sidebar, or `.panel-history-back` translate offsets, and toggling the sidebar
  never remounts main/side panes or reloads embedded app iframes. See
  `test/panels.test.js`, `test/sidebar-rail-browser.mjs`, and
  `docs/evidence/sidebar-rail/README.md`.
- **Market in the desktop navigation rail** (`public/page/registrations.js`,
  `public/page/market.js`, `public/style.css`): registered as a core
  `rail.action` (`id: 'market'`, `title: 'Market'`, `icon: 'spark'`,
  `order: -10`) rather than a `rail.section`, so it appears only on desktop
  below `.rail-tabs` (**Chats**, **Files**, **Apps**) and `.rail-sep`, never
  enters the phone `.navpill`, and is inherited automatically by any
  `core.rail` override theme that renders `rail.action`. Idle `.railaction`
  buttons step down visually (`--paper-ink-2`, label `font-weight: 500`, `18 px`
  icon) so workspace actions stay quieter than the three primary places.
  Clicking Market in the rail opens the Market surface directly with
  `back: null` (no `< Settings` back button; closing or pressing Escape returns
  straight to the mounted workspace and restores focus to the opener), while
  **Settings › Market** stays in place on both desktop and phone with its back
  link to Settings intact. See `test/market-rail.test.js`,
  `test/market-rail-browser.mjs`, and `docs/evidence/market-rail/README.md`.
- **Chat links to plugin apps (`/x/<id>/…`) and in-app routes**
  (`public/markdown.js`, `public/apps.js`, `public/panel-items.js`,
  `public/panels.js`, `public/app-modal-history.js`, `public/app.js`,
  `public/page/side-panel.js`, `public/page/files.js`, `src/server.js`,
  `src/config.js`): `safeHref()` accepts `/x/<plugin-id>` (with optional
  sub-path, query, and hash, rejecting `.`/`..`), `/settings/…`, `/activity`,
  `/market/…`, and `/?modal=…` / `/?screen=…` / `/?chats=…` so in-app links
  never fall through to `fileRef()` → `/api/files/resolve`. `appURL()`
  normalizes bare `/x/<id>` to `/x/<id>/` and preserves sub-paths/queries/hashes;
  `findAppByURL()` matches catalog rows by `pluginAppRoot()`, keeps the exact
  sub-route in `itemDescriptor()` and the iframe `src`, sends `POST /api/apps/open`
  with the catalog's canonical `app.url` on link/side opens, and renders
  `This app isn’t installed on this Loam.` for missing plugin IDs. Clicking an
  app link inside chat or a preview follows `linkTarget()` (side panel beside
  the chat on wide desktop, full-screen `/apps?url=…` on phone, which
  `prepareLanding()` preserves on reload for `/x/` URLs). Modal links open
  their Settings, Market, or Activity overlay in-app without reloading.
  `GET /api/apps/media` resolves `/x/*` captures through `PLUGIN_GATEWAY_URL`
  (default `http://127.0.0.1:8933`) instead of the web app's own loopback port.
  **Settings › Account › Email the makers** pairs the `mailto:` link with a
  44 px `.account-copy-btn` Copy button (`icon.copy` → `icon.check` + `Copied`).
  See `test/chat-app-links-browser.mjs`, `test/account-browser.mjs`, and
  `docs/evidence/chat-app-links/README.md`.
- **Interactive thread cards render as one continuous surface**
  (`public/style.css`, `public/card-doc.js`, `public/reply-cards.js`,
  `src/card-frame.js`): under CSS Color Adjustment Level 1, a browser paints an
  opaque `Canvas` rectangle behind any `<iframe>` whose used `color-scheme`
  differs from its embedded document's root `color-scheme` — even with
  `background: transparent`. Because cards use a two-layer sandbox
  (`iframe.thread-card-frame` → `/card-host.html` → child `<iframe>` →
  `/card-frame.html`), every layer keeps `color-scheme` locked to the app's
  active `data-theme` (`light` or `dark`, never OS `prefers-color-scheme`): CSS
  sets `color-scheme` on `.thread-card-frame`, `reply-cards.js` passes `&m=` in
  the hash at mount, `/card-host.html` sets `colorScheme` on its `<html>` and
  child `<iframe>` on boot and on every relayed `theme`/`render` message, and
  `/card-frame.html` mirrors it on boot and in `applyTheme()`. `.thread-card`
  owns the single rounded surface (`--paper-raised`, `--reading-ground:
  var(--paper-raised)`, `padding: 0`, `overflow: hidden`) while `#stage` inside
  the iframe carries the single body padding (`14px 14px 12px`, `padding-top:
  4px` when `data-flush-top="1"` below `.thread-card-head` or
  `.thread-card-kicker`), and `.thread-card-aside` (folded `You closed this ·
  open again`) shares the same `--paper-raised` surface, border, and `16px`
  radius. See `test/reply-cards.test.js`, `test/reply-cards-browser.mjs`,
  `test/card-surface-browser.mjs`, and `docs/evidence/card-surface/README.md`.
- **Thread reading typography and progressive-prose measure** (`public/style.css`):
  agent replies (`.say.agent`) render at `17px / 1.62` (`15.3px / 24.79px`
  effective at the `0.9` default `--ui-scale`) with vertical rhythm controlled
  by `--md-*` custom properties scoped to `.say.agent` (`0.95em` paragraph and
  list bottom, `0.5em` list top so lists collapse cleanly with preceding
  paragraphs while staying snug beneath headings, `6.5px` list items, `1.45em` /
  `0.45em` headings with `h4`–`h6` scaled at `1.06em`/`1em`/`0.94em`, `1em`
  blockquotes with first/last child margin reset, `1.35em` `hr`, `0.85em` inline
  code, and `0.95em`/`1em` outer margins on code/table blocks while keeping
  `12.5px` code blocks and `15px` tables unchanged). Keeping the overrides in
  `--md-*` variables preserves `(0,1,1)` specificity on `.md` elements so
  `.md > :first-child`/`:last-child` and `.tt-prose-content > :first-child`/`:last-child`
  always win, and leaves `.say.user.md`, `.fs-preview.md` (`16px / 1.6`), draft
  cards, and plugin guides untouched (while `.tool-children .say.agent` resets
  to compact `13.5px / 1.45`). Owner bubbles (`.say`) use `16px / 1.45` with
  `.say.user.clamped::after { height: 4.35em }` (`3 × 1.45`) to match three
  lines of leading. `.msgcol` (`max-width: 760px` on desktop, full width on
  phone) sets the reading column width directly — agent reply prose
  (`.say.agent`, `.tt-prose-content`, `.tt-interim`, and expanded
  `.tt-step-said`) fills the full column width with no inner `ch` cap so
  paragraphs, lists, quotes, headings, and rules align cleanly with tables,
  code blocks, the reply action footer, and the composer (while `.line.right`
  keeps its `56px` left inset for owner bubbles and `.reply-caption` keeps its
  `62ch` caption cap). See `test/style.test.js`,
  `test/thread-reading-type-browser.mjs`,
  `test/full-width-agent-replies-browser.mjs`, and
  `docs/evidence/full-width-agent-replies/README.md`.
- **Offer-to-Loam card changes box and sign-off wrapping**
  (`public/report-diff.js`, `public/report-card.js`, `public/style.css`):
  `parseUnifiedDiff()` parses unified git diffs into structured file sections
  without altering `report.diff` (so **Copy** still copies the exact raw patch
  byte-for-byte). Collapsed, **What changes** lists up to 5 files in plain
  words (`file · N lines added`, `N added, M removed`, new/deleted/renamed/
  binary/mode-change descriptions, then `and N more files`); expanded (and
  inside **Show what was sent** / pushed **Details**), each file has a small
  heading followed by regular-weight added/removed/quiet-context lines with a
  dashed gap between separate hunks and zero raw `diff --git` / `index ` /
  `---` / `+++` / `@@` headers. A single commit subject matching the card title
  is omitted as noise. `splitSignoffLine()` inserts `<wbr>` before `@` (and on
  long domains before intermediate dots, keeping `.tld>` intact) so long
  `Signed-off-by:` lines wrap cleanly on 390px phones without stranding `>`.
  Bug/idea `--patch` reports keep their separate verbatim `report.body` path.
  See `test/report-diff.test.js` and `test/pr-card-browser.mjs`.
- **Offer-to-Loam card inline contributor agreement** (`public/report-card.js`,
  `public/style.css`): The ready card shows one plain sentence covering name
  attribution, ownership retained, open-licence shipping, and granting Loam's
  owner the right to ship under other terms later, followed by **Read the
  agreement** (inline disclosure rendering `agreement_text` — `CLA.md` — via
  DOM-only `markdown(..., { onLink: false, soft: true })` with version/date
  header and `safeGithubUrl()`-validated `/blob/<branch>/CLA.md` link) beside
  **Details** (which renders both `Signed-off-by:` and
  `Contributor-agreement:` via `renderSignoffNode` / `splitSignoffLine` with
  per-line **Copy**, `CLA 1.0 · DCO 1.1 · AGPL-3.0-only`, and a GitHub link).
  Stale pre-CLA previews set `agreement_changed: true` and block **Send**
  until the owner gets a fresh card.
- **Plugin app-page contract (`/loam-app.css`, `/loam-app.js`, `window.loam`)**
  (`src/app-page.js`, `src/server.js`, `public/app-bridge.js`, `public/app.js`,
  `public/apps.css`): `/x/<id>/` app pages opt in via `<link rel="stylesheet" href="/loam-app.css">`
  and `<script src="/loam-app.js">` for flash-free core fonts, tokens,
  installed/Market "Try it" themes, matched `color-scheme`, `--reading-ground`,
  `--loam-safe-top/right/bottom/left`, live theme sync (framed and standalone),
  and structured host verbs (`loam.open` for `file`/`thread`/`app`/`settings`,
  `loam.href`, `loam.draft`, `loam.framed`, `loam.theme`, `loam.onTheme`).
  `createAppHostBridge()` accepts messages only from mounted same-origin `/x/`
  `iframe.apps-embed` frames and tracks greeted frames in a `WeakSet` so
  existing apps that omit the script receive zero unexpected `postMessage`s.
  Because Loam's shell uses `body { zoom: var(--ui-scale) }` (0.9 default),
  `/loam-app.css` never re-applies `--ui-scale`, and Playwright clicks inside
  `iframe.apps-embed` should compute visual coordinates (`fRect + elRect * zoom`)
  rather than relying on unscaled `frame.locator().click()`. See
  `test/app-page.test.js`, `test/app-page-browser.mjs`, and
  `docs/evidence/app-page-contract/README.md`.
- **Workspace and pane stacking-context containment** (`public/style.css`,
  `public/panels.css`, `public/threads.css`, `plugins/comments/assets/comments.css`):
  `.desk`, `.phone-workspace`, `.fs-custom-view`, `.fs-split`, `.tt-thread`, and
  `.dc` set `isolation: isolate` so pane-local overlays (such as the Markdown
  editor's `.dc-toc`, `.dc-selbar`, `.dc-menu`, `.dc-drawer`, `.dc-scrim`,
  `.dc-sheet`, `.dc-toast`, and `.dc-panel-toast`) stay below sibling
  `app.overlay` modals (Market `z: 8/9`, Chat board `z: 11/12`, core
  scrims/dialogs `z: 8/9`, toasts `z: 130`). `.pane` itself stays unisolated so
  thread-owned viewport scrims (`.tt-tasks-scrim`, `.tt-configuration-scrim`,
  `z: 20`) still cover both panes in split view, while `.fs-custom-view .dc {
  isolation: auto }` lets `.fs-custom-view` own the file viewer's stacking
  context so `.dc-scrim` (`z: 44`) and `.dc-sheet` (`z: 45`) still layer above
  sibling `.panel-history-back` (`z: 4`). Top-layer `menuSurface` popovers,
  `<dialog>.showModal()` modals, and body-portaled plugin dialogs
  (`.dc-dlg-scrim`, `.sh-dlg-scrim`, `.image-view`, `.visual-view`) remain
  unaffected. See `test/style.test.js` and
  `plugins/comments/test/editor-overlays-browser.mjs`.
- **Non-blocking launch and local launch record** (`public/launch-trace.js`,
  `public/theme-boot.js`, `public/app.js`, `public/page/settings.js`,
  `src/server.js`): startup begins `loadProviders()` alongside `threads.load()`,
  awaits `threads.load()` alone, and awaits `loadProviders()` only inside
  `if (untouchedHello(record))` where providers decide welcome vs Chats.
  Returning owners get the chat list as soon as `/api/threads` answers and never
  see a welcome flash; Settings › Connections shows `Checking AI providers…`
  while `state.providersLoaded === false`. Every non-fixture app open records a
  compact timeline (navigation timing, resource/API timings & cache status, UI
  marks from `script_start` through `list_tappable`, device class, connection
  info, and in-flight APIs; no message content or query values) and beacons it
  once via `POST /api/launches` (which silently answers `204` even on older or
  mock brokers) when the list becomes tappable or at 60 s / `pagehide`. See
  `test/launch-trace.test.js` and `loam launches`.
- **Static revalidation and launch-burst `/v1/plugins` coalescing**
  (`src/static.js`, `src/server.js`, `public/launch-trace.js`): `createStatic()`
  computes a strong SHA-256 content-hash `ETag` once per `(ino, size, mtimeNs)`
  stamp (coalescing concurrent cold hashes), keeps `Cache-Control: no-cache`,
  and answers `304 Not Modified` via RFC 9110 §13.1.2 weak `If-None-Match`
  comparison (matching both strong `"..."` tags and `W/"..."` tags added by
  compressing proxies like Caddy `encode zstd gzip`). `/themes.css`,
  `/manifest.webmanifest`, `/shipped-plugins.json`, and `/theme-fonts/<id>.css`
  likewise revalidate with strong content-hash ETags. Concurrent `<head>` calls
  to `/appearance-state.js`, `/themes.css`, and `/manifest.webmanifest` coalesce
  one in-flight `GET /v1/plugins` (and `installedThemes()`) call without caching
  past settlement. `cacheStatusOf()` in `public/launch-trace.js` classifies
  Chromium's `deliveryType === 'cache'` + `transferSize > 0` (`~300 B` header
  overhead, `responseStatus === 200`) as `revalidated` (`304`) rather than a
  local cache `hit`. See `test/static.test.js` and `test/launch-trace.test.js`.
- **Zero-flash cold/warm app shortcuts and `launchQueue` double-fire guard
  (`public/app.js`, `public/shortcuts.js`, `public/page/files.js`):** Cold
  shortcut launches (`/?shortcut=<source>.<id>`) keep `onboarding.checking` on
  until the destination opens (`revealSurface()` inside `openNewThread`,
  `openQuickNote`, `panels.openMain`, or after a plugin's `app.shortcut`
  promise resolves) so Home never flashes before the shortcut screen, then
  strip `?shortcut=` via `history.replaceState` so reloads never repeat. Because
  Chromium with `launch_handler: focus-existing` can echo the cold-launch
  `targetURL` into `window.launchQueue.setConsumer`, `app.js` suppresses one
  matching `consumedColdShortcutURL` delivery within 500 ms while still routing
  every subsequent warm shortcut delivery directly in the open document.
  Settings › Shortcuts (`public/shortcuts.js`) manages Loam's icon list and
  mounts plugin cards registered under `settings.section` `group: 'shortcuts'`
  (such as Dictation's Talk target picker). See `test/web-shortcuts.test.js`,
  `test/dictation-talk-shortcut.test.js`, and `test/shortcuts-browser.mjs`.
- **Plain-textarea composer auto-grow (`public/page/composer.js`,
  `public/app.js`, `public/page/side-panel.js`):** Row one (`#draft` and
  `#side-draft`) is a plain `<textarea rows="1">` clamped to `DRAFT_MAX_PX`
  (`132px`, matched by `test/style.test.js`). Rather than relying on every
  caller to invoke `growDraft()` on the right frame, `render()` calls
  `syncDraftHeight()` for both panels after every pass and `watchDraftLayout()`
  attaches a `ResizeObserver` plus `document.fonts` invalidation. Measurements
  memoize `(value, clientWidth, look, scale, style.height)` while the field is
  connected and laid out (`clientWidth > 0`) so unrelated redraws (such as
  streaming reply ticks) are a no-op and never touch `style.height` or reset
  `scrollTop`; hiding or detaching the field (e.g. `.draft-row.taking` during
  dictation or a hidden `.phone-panel`) clears the cache so the first visible
  render measures and grows immediately. Measuring collapses with transient
  `overflowY = 'hidden'` so classic non-overlay scrollbars do not narrow short
  drafts. See `test/compose.test.js` and `test/compose-browser.mjs`.
- **Dense Market front page and Installed tab (`public/market.js`,
  `public/page/market.js`, `public/market.css`, `public/plugin-settings.js`,
  `public/app-modal-history.js`):** The Market front page orders sections
  Extensions, Apps, Agents, Skills, Themes last (`KINDS` in `public/market.js`,
  keeping `KIND_PRIMARY` for classifying multi-kind themes/apps) with a
  `Browse` / `Installed` segmented switch in the masthead (`?modal=market&tab=installed`,
  `/market?tab=installed`), compact split featured banner over `--paper-card`,
  2-column dense rows (1-column on phone, deterministic persona-hue letter tile
  when a listing lacks an icon), and a 5-across compact theme strip (horizontal
  scroller with `scroll-padding-inline: var(--space-lg)` on phone). Maker
  names, download counts, and reach lines stay off the front page and remain on
  listing pages, chat cards, and the install sheet. `plugin-settings.js`
  exports `updateFor(id)` so Market Browse rows, the Installed view's
  `Updates available` section, and listing pages surface pending updates and
  open the shared `reviewUpdate` sheet. `.market-switch.segmented button.on`,
  `.market-lead-quiet`, and `.market-row-btn` carry specificity above
  `button-tiers.css`'s `(0,6,1)` `:root :is(...).on` rule. See `docs/market.md`
  and [front-page captures](../docs/evidence/market-front-page/README.md).
- **Plugin screenshots filmstrip (`public/plugin-gallery.js`,
  `public/market.css`, `public/style.css`, `public/app.js`,
  `public/page/market.js`):** Both Market listing pages and Settings › Plugins
  render `screenshots` as one fixed-height horizontal filmstrip (`--shot-h`:
  `260px` desktop Market, `200px` phone Market, `210px` desktop Settings,
  `190px` phone Settings) with `.plugin-shot-img { height: var(--shot-h); width: auto }`
  so wide desktop and tall phone captures sit side by side at their exact
  natural aspect ratios with zero cropping or letterboxing. `.plugin-shot` uses
  `width: min-content; min-width: var(--shot-min-w)` to keep captions within
  each picture's width (2-line clamp) while `.plugin-gallery-one .plugin-shot`
  switches to `width: fit-content; max-width: min(100%, var(--shot-one-max-w))`
  so a single screenshot expands deliberately rather than collapsing against
  `min-content`. `.plugin-gallery-row` bleeds across `--gallery-pad` with
  `scroll-padding-inline: var(--gallery-pad)` and `overscroll-behavior-x: contain`.
  `fitPluginGalleries(root)` (called in `app.js` alongside `fitPreviewTables`)
  observes rows and shots via `ResizeObserver` and keeps per-key `edgeState` so
  `morph()` preserves mouse-only `.plugin-gallery-step` prev/next button
  visibility (omitting `.iconbtn` so `button-tiers.css` leaves their frosted
  paper pill paint intact) and moves focus cleanly if a focused step button
  hides at an end. `tile()` and `blobMark()` in `page/market.js` also share
  `st.failed` `onerror` fallback to letter tiles alongside `rowIcon()`. See
  `test/plugin-gallery.test.js`, `test/plugin-gallery-browser.mjs`, and
  [filmstrip captures](../docs/evidence/plugin-gallery-filmstrip/README.md).
- **Undelivered image marks on owner thumbnails (`public/chat-ui.js`,
  `public/thread-record.js`, `public/threads.js`, `public/ui.js`,
  `public/style.css`):** When an image attachment carries `undelivered:
  [{persona, reason, at}]` (from `GET /v1/threads/:id`, `thread.snapshot`, or
  live `attachment.undelivered` SSE), `messageFiles()` renders
  `.message-image.tt-unsent` (`cursor: default`, no `href`, excluded from
  `openImageView`) with greyscale `opacity: .3` image, `.tt-unsent-mark`
  (`icon.imageOff(20)` + `Didn’t reach <agent>`), and the reason caption
  (`Damaged file` / `This model reads text only`). If the browser cannot decode
  the damaged file (`onerror`), `.tt-unsent` transitions to `.no-preview` (using
  the rounded `--paper-rule` / `--paper-hover-alpha` frame without rendering
  `.reply-image-missing`). Exclude `:not(.tt-unsent)` from the single-image
  `width: auto` rule and center `object-position` on `.say .message-image.tt-unsent
  img` so a single narrow unsent image aligns beneath its centered mark. See
  `test/undelivered-image.test.js`, `test/undelivered-image-browser.mjs`, and
  [captures](../docs/evidence/undelivered-image/README.md).
- **Cached inline visual & card iframe reconnect lifecycle (`public/reply-visuals.js`,
  `public/reply-cards.js`):** Cached inline visual containers (`visualViews`,
  LRU-evicted at `VISUALS_MAX = 200`) and card widgets (`cardViews`) stay alive
  inside `threads.js`'s `visits` `proseCache` across thread/tab switches, so
  re-attaching a cached container reloads its `<iframe>` from scratch (which
  posts `{ type: 'ready' }` on a fresh `contentWindow`). Cached visual frames
  carry `keepDetached: true` so `pruneDisconnected()` only prunes truly uncached
  (`key === null`) or orphaned frames; `visualViews` eviction calls `destroy()`
  to remove the evicted frame from `liveFrames`; `broadcastVisualTheme()` and
  `sendThemeTo()` skip disconnected iframes; and both `replyVisuals()` (for
  `progressiveProse`-cached revisits that bypass `drawClosed()`) and `drawClosed()`
  prepare disconnected cached records for reconnect (`ready = false`, `loading`
  class restored, `liveFrames` registration ensured, timeout re-armed, and
  remount on prior failure). `replyCards()` likewise invokes `prepareReconnect()`
  for disconnected widgets in its `progressiveProse` prefix-sync loop. See
  `test/reply-visuals.test.js`, `test/reply-visuals-browser.mjs`, and
  [revisit captures](../docs/evidence/inline-visual-revisit/README.md).
- **Inline per-agent Stop on the live Thinking line (`public/threads.js`,
  `public/running.js`, `public/chat-ui.js`, `public/thread-experience.js`,
  `public/ui.js`, `public/threads.css`):** While an agent is actively generating
  in a thread, its live line renders a quiet soft-chip **Stop** pill
  (`.tt-stop-btn` with 44 px CSS hit target and `.tt-stop-pill` using
  `icon.stop(10)` + `Stop`) as a sibling of `.awaiting[role="status"]` inside
  `.tt-awaiting-line` (keeping `role="status"` free of interactive controls and
  preserving `.awaiting` text checks), or beside a pre-prose live `stepFold` in
  `.tt-live-step-line` when `showWaiting` is false so `.fold > .fold-head` and
  the zero-duplicate-`.awaiting-words` invariant hold. Tapping Stop calls
  `running.stopMember(threadId, persona)`, which reuses `running.end(row, true,
  { quiet: true })` (`DELETE /api/sessions/:id`) with no confirmation, enters a
  disabled `Stopping…` pending state (`o.stopping` + `running.st.pending`) to
  prevent double-taps, and targets only that `(thread, agent)` session.
  `stoppedTurnInfo()` recognizes the broker's durable `<Owner> ended <Agent>'s
  turn` system line (plus a session-local fallback cleared on `ended_line` or
  next `turn.started`) so partial text stays in the agent's author run directly
  followed by a muted `■ Stopped` mark (`.tt-stopped`) that survives reload.
  See `test/thread-stop.test.js`, `test/thread-stop-browser.mjs`, and
  [captures](../docs/evidence/thread-stop/README.md).
- **Agent profile Skills list (`public/agent-profile.js`, `public/page/layout.js`,
  `public/page/side-panel.js`, `public/page/settings.js`, `public/page/files.js`,
  `public/app.js`, `public/style.css`):** `GET /v1/agents/<id>` now includes
  `files.skills.items` (`name`, `description`, `scope`: `personal` / `shared` /
  `loam`, and `file` ref) with shadowing resolved (`personal > shared > loam`)
  and `count` matching the usable list even when `skills/` does not exist.
  Tapping the **Skills** row in the Files tab opens an in-profile Skills view
  (`.profile-skills-view`) grouping `<Name>’s skills`, `Shared with every agent`,
  and `Loam’s own` (omitting empty groups, single-line ellipsized descriptions,
  plain labels with no paths). Each skill opens in Files and carries
  `profileReturn.skills = true` (main pane), `item.profileSkills = true` (side
  panel), or `returnModal.profileSkills = true` (Settings) so Back lands on the
  Skills list and Back again returns to the profile's Files tab. Falls back to
  opening the skills folder when talking to an older broker without `items`.
  See `test/agent-profile.test.js` and `test/agent-skills-browser.mjs`.
