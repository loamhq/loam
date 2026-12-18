# Settings › Market

*Built 2026-11-18. The owner named it and set its shape that day: the
marketplace is a place of its own, reached from Settings; Plugins and
Appearance show only what is installed.* The list it reads, and its format,
are in `docs/plugins.md` at the repository's root, "The marketplace".

## Where it is

- **On desktop**, **Market** sits in the left navigation rail (`rail.action`,
  `id: 'market'`) right below the three places (**Chats**, **Files**, **Apps**)
  and a hairline rule (`.rail-sep`), styled a quiet step down (the Market's
  four-pointed spark icon at `18 px`, medium label weight, secondary ink
  `--paper-ink-2`) so it does not read as a fourth primary workspace place.
  Themes that override `core.rail` and render `rail.action` inherit it
  automatically. Clicking it opens the Market directly (`back: null`, so there
  is no `< Settings` back button on the front page), and Escape or Close
  returns directly to the underlying workspace with focus restored.
- **On a phone**, nothing is added to the bottom pill: the Market stays inside
  Settings.
- **Settings** keeps its **Market** row on both desktop and phone, set a little
  apart at the end: below a rule in the desktop's navigation, in its own group
  on a phone.
- Opening it fills the window (the Settings dialog steps aside when opened from
  Settings, giving a way back to Settings at the top left, and a close at the
  top right). On a phone it is the whole screen. Escape goes back one page, and
  closes it from the front page.
- **Plugins** and **Appearance** end with a **Find more** row, which opens the
  Market at Extensions and at Themes.
- On a desktop the Market has an address, like Settings:
  `?modal=market`, with `&tab=installed`, `&listing=<id>`, `&kind=<kind>` or
  `&q=<words>` (and clean path equivalents `/market`, `/market?tab=installed`,
  `/market/<id>`).
- From code (a thread's listing card does this): `host.openMarket({ id })`
  (a listing's page; with `from: { label }` its way back is to there),
  `host.openMarket({ view: 'installed' })`,
  `host.openMarket({ kind, q })`,
  `host.openMarketInstall(id)` (the install sheet alone, over anything), and
  the commands `market.open` and `market.install`.

## The pages

*Dense directory front page (2026-12-17). Refined from the earlier magazine
layout so an entire catalogue of extensions, apps, and themes fits on the first
desktop screen without scrolling while listing pages keep their spacious,
editorial layout.*

- **The front page (Browse):** a compact masthead pairing the serif `"Market"`
  title with a `Browse` / `Installed` segmented switch (showing a subtle
  `--signal-crema` dot on `Installed` only when updates are available); a
  single search pill directly underneath; a compact split featured banner;
  sections ordered **Extensions**, **Apps**, (**Agents** / **Skills** when
  listed), and **Themes** last; the compact `"Nothing quite right?"` band; and
  `"Have a link? Install from a link"` at the foot. Kind tabs
  (`Everything / Themes / Extensions / Apps`) are not shown on the front page.
  Maker names, download counts, and reach lines stay off the front page and
  remain on each listing's own page (and chat cards).
- **The featured banner** (`leadOf` in `public/market.js`) is the listing
  marked `featured`, else the highest-version Loam-authored listing (`loamhq`
  org or author starting `"Loam"`). On desktop it is a compact horizontal
  split: photograph (or live theme preview / icon plate) on the left and copy on
  the right over solid `--paper-card` (stacked image-top / copy-bottom on a
  phone) so `"Featured <kind>"`, title, description, and actions stay readable
  in both light and dark even on bright photography. The featured listing also
  appears in its directory section below.
- **Extensions, apps, agents, and skills** on Browse, Installed, Search
  results, and kind pages are dense scannable rows (`rowItem` in
  `page/market.js`): 44px rounded icon (or deterministic persona-hue letter
  tile fallback when a listing has no icon or fails to load), semibold name
  (whose stretched hit area makes the whole row open the listing's own page),
  single-line ellipsized description, and one right-side action (`Install`,
  `Update`, `Open`, `Use`, `See it`, or a quiet `✓` check for installed
  extensions). Rows sit in 2 columns on desktop and 1 column on a phone.
- **Themes** on Browse and Installed sit last in one compact strip
  (`.market-theme-strip`): 5 small 3:2 cover pictures across on desktop (or a
  miniature live `theme-preview` when coverless) with only the theme name
  underneath; on a phone the strip scrolls horizontally (`overscroll-behavior-x:
  contain`, `scroll-padding-inline: var(--space-lg)`). Tapping any theme opens
  its listing page. Opening the Themes kind page (from Settings › Appearance
  **Find more**, or **See all** when more than 5 themes exist) keeps the larger
  gallery cards with **Try it**.
- **The Installed view** (`?modal=market&tab=installed`) shows an **Updates
  available** section at the top whenever installed plugins have updates ready
  (reading `pluginSettingsUI.updateFor` and opening `pluginSettingsUI.reviewUpdate`
  on **Update**), followed by installed Market listings grouped in the same
  section order (Extensions, Apps, Agents, Skills, Themes), plus any non-Market
  `layer: 'yours'` installs (tapping a non-Market install opens Settings ›
  Plugins). The footer links to Settings › Plugins (`Manage settings in
  Plugins`) and `Install from a link`.
- **A listing's picture** (`picture` in `page/market.js`): its
  cover (the listing's `cover`, else the plugin's own `image`; the dark one,
  `cover_dark` or `image_dark`, while Loam is dark), at the plugin's
  `image_position`. Without one, a theme shows itself: Appearance's own
  preview (`public/theme-preview.js`, the same component the theme picker
  draws) inside `.theme-preview[data-look=<id>]`, which the theme's CSS
  scopes (`/api/marketplace/<id>/theme.css`), larger in the big frames. Any
  other kind shows its icon (else its letter tile) on a quiet `--paper-card`
  field. Nothing is drawn as clip-art.
- **A kind's page** lists every listing of that kind (dense rows for
  extensions/apps/agents/skills, larger `tileRows` gallery with **Try it** for
  themes) and ends with `"Nothing quite right?"`.
- **A listing's page:** a wide cover at the top, about 21:8 (the dark one
  while Loam is dark; a theme without one wears itself at the same size; any
  other kind without one has no frame, and its mark sits beside its name).
  Then the header: a kicker (kind · version), the name very large, its
  line, and on the right Get or Install, **Try it first** for a theme, and
  one fine line from its declaration (`fineLine`: "Free · changes only how
  Loam looks", "Free · talks to one service"). Then the maker's row: their
  mark, their name, "Made N things in the Market" (`madeBy`), and the links
  they chose to show as pills, each with its own mark
  (`public/creator-links.js`; the kind comes from the host, `link_kind`);
  with no links, only the name. Then, when the plugin declares `screenshots`
  in `PLUGIN.md`, a single fixed-height horizontal filmstrip
  (`public/plugin-gallery.js`: `260 px` tall on desktop, `200 px` on a phone;
  scaled to `210 px` / `190 px` in Settings › Plugins), where wide and phone
  shots sit side by side at their natural aspect ratios with captions underneath,
  snap aligned to the text column via `scroll-padding-inline`, quiet mouse-only
  previous/next arrows that appear only when more lies that way, and tap/click
  opening `openImageView` (a single screenshot renders larger without scroll or
  arrows). Then the body: the plugin's README at the
  tag as an article about 640px wide ("From the maker's README"; its
  `PLUGIN.md` guide, "In its maker's words", when it has none), drawn by the
  app's Markdown renderer with its folder's pictures, headings in the
  display face, and a first heading that only repeats the name left out.
  Beside it, a sticky column: what it touches in plain words
  (`plainTouches`), Details (version, kind, light and dark for a theme,
  source), and a theme's Options. Without Loam's note there is no review
  claim anywhere.
- **Loam's note** (2026-11-19). The owner: when a plugin comes onto the
  Market "we review the code, we review its description … we also have a
  section … where we talk about where it touches, what are the different
  things that it might change, what are some of the things that are in the
  code that might be interesting to the user", and an update is reviewed
  and the note rewritten. A listing whose list entry carries `review`
  (docs/plugins.md, "The list") puts a single review button under Get or
  Install. It shares the price line with a short excerpt. The first change
  takes precedence when the reviewer describes an update. Otherwise the
  line names declared network or server access, gives the reach of a
  declarative theme, or uses the note’s summary. On desktop, access and
  update details wrap at their normal reading size. An installed extension
  shows a check and Installed in the same space as Install. An active
  theme shows In use there, and an installed theme that can be selected
  keeps its Use action. The sheet holds the full review. Where Loam's review
  noted differences from the plugin's own description (`note.differences`,
  2026-11-27), the note button previews the first difference (when there is
  no update change), the review sheet shows a **Differences from its
  description** section, and the install and update sheets show
  **Differences Loam noted** directly above "Before you say yes" (never
  collapsed). A listing with no differences looks unchanged.
  The creator row leads straight into the maker’s showcase, screenshots
  or README. Tapping **Loam’s note** opens a centered dialog on desktop or
  a bottom sheet on a phone. The title and Close stay in place while the
  reader scrolls the review, date, version and any **New since** section.
  Closing returns to the same place on the listing. The facts column labels
  the plugin’s permissions **What it declares**. Without a note the listing
  keeps its ordinary price and reach line. Get and Install continue to
  request the reviewed commit when the listing supplies a `pinned_link`.
- **On a phone** every page is one column. The featured banner stacks its
  picture above the copy, rows sit in a single column, the front-page Themes
  strip scrolls horizontally, and a listing's buttons sit under its words, then
  stay docked at the foot of the screen once they have scrolled away (`dock`,
  `watchDock`).
- **Search is ask-first.** As a person types, the best five drop down under
  the field: arrows move, Enter opens the one chosen, Escape closes; the last
  row is "See all results". Enter with nothing chosen is the results page:
  a compact match count, the matching listings in dense rows (2 columns on
  desktop, 1 on a phone), and "Nothing quite right?" last. Clearing the query
  returns to the previous view (Browse or Installed) while keeping focus in the
  field. Matching (`public/market.js`) reads name, description, author and kind,
  meets a word in any of its forms ("write" finds "writing"), drops small
  words, and knows a few near words ("phone" meets "mobile"). The words a
  person typed are marked wherever they meet.

## Nothing quite right? Ask one of your agents to build it

It ends the front page, every results page and kind page as a band (the
sprout, the words and the button in a row on a quiet plate; centred, with
the lens, when a search found nothing), and is the
whole of an empty Market. It is the friendliest moment in the Market, not an error. It is the
app's one empty state (`docs/empty-states.md`): a sprout in Loam's blob,
whose stem draws in once (a lens with the sprout's leaf in it when a search
found nothing), a line, and **Ask an agent to build it**, which shows the
agents' faces to choose from (one agent: its name is on the button). The
choice opens a new thread with that agent, the search words already in the
composer as a request to build it as the person's own plugin
(`buildRequest`). Nothing is sent until the person sends it.

## Installing: one sheet

Every Get and Install goes through one sheet, the front of the
install-from-link path (`POST /api/plugins`, twice): the name, the maker and
what it touches, in plain words, from the declaration the first call answers;
"You say yes once, here"; Install or Not now; progress; then where it went
(Appearance, Apps, Plugins) and a next step (Wear it now, Open Apps, See it in
Plugins). The listing's button then reads In use, Use, Open or Installed.
Agents and skills are listed and read but not installed yet (the host's
`LISTED_ONLY`): their button is See it, and their page says so.

**From a link, nobody reviewed it** (2026-11-19, the owner's yes that day).
A plugin installed from a link was read by nobody at Loam, and the sheet
says so in one sentence before the yes, on a quiet plate above "Before you
say yes": "Nobody at Loam has looked at this. Once installed, it can do
anything you can on this machine." For a theme with no page or server code
the second sentence is "A theme changes only how Loam looks." The Market's
own sheet does not carry it.

A persona sets the same things through the same routes: `plugin.install`
and `appearance.<kind>.theme` (`bin/settings`).

## A listing card in a thread

*Built 2026-11-18. The owner: "Agents should be able to go navigate the
Marketplace and create that card in chat to let the user install something
if they wanted to … It should just be a capability that the agents have
access to, and the UI supports it too."*

An agent finds a listing with its Market tool (`loam market search`, which
ranks with this page's own `search`) and puts the result's `card` line in
its reply, on a line of its own:

    [Pocket Sync](https://<the app>/?modal=market&listing=pocket-sync)

- **Where it is drawn:** `public/threads.js` cuts an agent's words at such
  lines (`splitCards`, `public/market-card.js`) and draws each run of them
  with `marketCards` (`page/market.js`) in its place, between the words
  before and after. The words stay in the cached prose; the cards are drawn
  on every redraw, so a card reads Installed the moment it is.
- **The card:** the listing's tile (its cover, else its icon, a theme's own
  colours, else its letter), a quiet "Market · Kind" kicker with the spark, the name in
  the display face, one line (two at most), the maker, how far it reaches
  (`reachOf`, from the declaration the broker reads at the listing's link:
  only colours and type, stays on your Loam, stays on your server, talks to
  a service), and the Market's button for it (`actionOf`): Install, or Get
  for a theme, opens **the Market's install sheet** over the thread, so the
  yes is the same yes; then Installed, Use or In use, or Open for an app.
  Agents and skills say See it. Two or three stack, each a step behind the
  last as they appear.
- **The name** (and the whole card, the name's hit area stretched over it)
  opens the listing's page; its way back names the thread and returns there,
  as Escape does.
- **Hard to make by accident:** the link alone on its line, outside fenced
  code, to the app's root with exactly `modal=market` and a listing id. A
  line in a sentence, a list item or code is the Markdown it is. At most
  three cards in a message; a fourth line stays a link.
- **A listing the Market does not have** (an id it never listed, one that
  left, or a Market that is off or out of reach) is drawn as the link's
  words, plain: no card, no link, no error. While the list is first read,
  a quiet card holds the place with the name.
- **The thread record** (`15_CONVERSATIONS/`) keeps the line as written:
  the name, linked to the listing's page in the app.

## Try it

**Try it** wears a theme without choosing it (`theme.try(id)`, public/theme.js):
the whole app takes its look until Stop, Get and Wear, or leaving the Market.
Nothing is saved. A listed theme's fonts are not loaded until it is
installed, so its display face falls back to the serif.

## How it looks in every theme

Every colour, face, radius and motion in `public/market.css` is a token, so
the Market is at home in every theme, light and dark, and under Sun; a
cover is the maker's photograph, and a theme without one is drawn in its own
tokens. The drawn covers (a puzzle piece under twinkles, `market-art.js`)
went on 2026-11-18. A preview's loading breath and the sprout's growing stop
under reduced motion.

## What checks it

- `test/market.test.js`: matching ("write" → writing, "sync with my phone" →
  the sync listing, no match → nothing, so the build-it panel), the lead
  story, sections, the tile rows, the fine line, a maker's count, the empty list, the button by install state, plain words,
  and a listed theme's CSS held to the installed themes' rules.
- `test/journey-market-browser.mjs`: core Chromium journey at 390 dark and
  1440 light against `test/market-fixture.mjs` (an invented list: nothing in it
  is in the public marketplace), verifying desktop rail and phone Settings
  entry, dense front-page order and theme strip, `Browse` / `Installed` switch,
  dense search results, listing page, install confirmation sheet, and chat
  reply cards with no horizontal overflow or page errors.
  [Front-page before/after screenshots](evidence/market-front-page/README.md).
- `tools/capture-market.mjs`: the pictures, in Latte and Autumn, with
  whole-page captures of the front page and of a theme's and an
  extension's listing, a lead story with a photograph, and a phone's docked
  buttons.
- `tools/capture-market-note.mjs` photographs the listing, maker content,
  review sheet and install preview at 390 and 1440 in both modes. It checks
  the note against its source, keyboard scrolling, dismissal and focus,
  update text, the pinned install request and a listing without a note.
  [Review screenshots](evidence/market-note/README.md) and [desktop install states](evidence/market-note-desktop/README.md)
- `test/market-rail.test.js` and `test/market-rail-browser.mjs`: desktop
  navigation rail entry (default Latte, Foundry, Plain, and a `core.rail`
  top-bar override), collapsed/open sidebar, direct opening without Settings
  back link, focus return, Settings › Market preserved, and unchanged phone
  layout. [Before/after screenshots](evidence/market-rail/README.md).
- `test/market-card.test.js`: the card's form (what is one and what is
  not, in order, three at most, never in code), an unknown id drawn as its
  words, and the agent's search ranking every query as this page does.
- `test/market-card-browser.mjs`: a reply with one card and with two, the
  install sheet from a card, Installed after, the listing and its way back,
  at 390 and 1440, light and dark; `tools/capture-market-cards.mjs` runs it
  with pictures, in Latte and Autumn.
