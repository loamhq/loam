# What a new person meets on day one

A fresh install's first day was walked end to end on 2026-11-16, and its
polish list became ten changes to the page (2026-11-17). Each is a decision
about what a person reads; this file says what was decided and where it lives,
so the next change keeps it. `test/first-day-polish.test.js` holds one test
per item, and `test/first-day-polish-browser.mjs` takes the pictures (every
item at 390 and 1440, light and dark; run it from the commit before for the
"before" set).

## A new agent is a card in the thread (`agent-drafts.js`)

When an agent drafts a new agent, the review is a card in the conversation,
after the line that says the draft was made, which is where the agent says it
is ("below"). It shows the new agent's face (the theme's face for its id, as
it will have once made), its name, and the first two sentences of its soul.
"Read the whole thing" opens the soul ("Who they are") and the config ("How
they work") rendered as markdown, never raw, scrolling calmly to the card's
header. Sending a message, a new turn starting, a new reply, or a new draft
revision collapses the card back to its compact form so new messages and
replies stay in view right above it (and `follow.js`'s trailing `pinTarget`
prevents any trailing card in `.msgcol` from pushing the latest message off
short viewports). A quiet close control hides the card for that revision
without discarding the draft or blocking creation through chat; any later
revision brings the card back collapsed. **Create** is the primary action
and **Ask for changes** as the secondary action. It focuses the composer with a prompt to tell the agent what to change. The draft stays on the card.
While the person is writing, or on an older draft when there are two, Create
steps down to the secondary tier (`button-tiers.css`). A revision number is
never shown on a first draft; from the second it is a quiet "2nd draft". Once
made, the review closes and a compact **Agent created** card sits at the
creation message's place in history. It shows the agent's current display
name and face. **Start a chat** opens a new thread with that agent. If the
agent leaves the active roster, the card says "No longer here" and the
action goes away.

## Loam's lines read as words (`formatSystemLine`, `thread-experience.js`)

The broker writes its lines for the agents who read them, with ids in them:
"Iris drafted a new agent: Juniper (draft d-…, revision 1)", "Made Juniper
(juniper): their first thread is t-…", "(m12 in t-…)", "this thread is
`t-…`", and the starter line's instruction to Iris. The page draws them
without the ids: "Iris drafted a new agent: Juniper" and "Iris made a 2nd
draft of Juniper". The creation announcement becomes a card. The app's
thread record keeps the agent ID as `agent_created` and uses the message's
existing ID and timestamp for its place in history. The reader also accepts
an ID-only system message from the broker. The page reads the current
roster when a creation message arrives or is loaded from history, and on
its five-second heartbeat while the thread is open.

## A failed turn stays inside the agent’s own turn (`failedTurnInfo`, `threads.js`)

A turn that fails or exits without finishing is not drawn as a centered system
card or a finished reply. Instead it stays inside that agent’s own turn
(`.tt-author-run`: face, name, model) and ends with one calm capsule (`.tt-end`):
an amber dot (`--warning`), the server’s short `reason`, a disclosure chevron,
and one fitting action (**Try again**, **Switch model** when another model is
available, **Sign in**, or **Check key**; unreadable attachments omit the action
button). While Loam or the provider is retrying (`turn.retrying`), the existing
awaiting line reads `<Name> · Reconnecting…` with no capsule yet. Unfinished
visible words held on `mark.partial` render muted (`.say.agent.tt-cut`, no
footer) until a new reply produces visible text and replaces them cleanly.
Tapping the reason opens the capsule in place to reveal the raw error text and
**Ask `<agent>` about this**. Any new reply clears the capsule automatically
(there is no manual `×` dismiss button). Historical pre-unified records
(`model: "<synthetic>"` or `"<name>'s turn failed: …"`) still map cleanly
through `failedTurnInfo`; a real reply that only mentions an error is left alone.

## Dictation without a key (`plugins/dictation/page/engine.js`)

When the app's server answers a take with 503 "Dictation needs a Gemini API
key…" (`src/transcribe.js`), the quiet line says "Dictation needs a Gemini
API key." with **Add a key**, which opens Settings › Plugins › Dictation,
where the key goes. It is not offered as a take to retry. With no dictation
terms note (the broker's 404) the terms card says "No names and terms note
yet…" instead of "not connected on this app".

## The update log (`update.js`)

A finished update shows its outcome and the versions ("0.1.0 → 0.1.1"); its
steps, the backup's path and the memory-pin counts are behind **Details**.
While it runs, the steps show and only their paths and counts are folded.

## Sign out and passkeys (`passkey.js`, Settings › Account)

**Sign out** goes to the login portal's `/logout` (`auth.` in front of this
host, `deploy/login/README.md`), which signs this browser out and says so.
The passkeys themselves are the portal's: Authelia's
`/api/secondfactor/webauthn/credentials`, on the portal's origin, which the
page cannot read. The page reads them from **`GET /_loam/passkeys`** on its
own host when the host relays it, beside `/_loam/login-code`:
`{"passkeys": [{"id", "description", "created_at", "last_used_at"}]}`, the
fields Authelia answers. With it, the card is "Your passkeys", each with its
name, when it was added and last used, and **Remove**; without it (404), the
card offers **See or remove your passkeys**. Removing always happens on the
portal's settings page, which asks the person to confirm who they are first;
the page never removes a passkey itself.

## Settings › Agents

The person's own agents come first. The engineers (one row per project and
"Every other project") and the reviewer sit together below in a quieter
**System** group, still each a row that opens its settings.

## The claim page (`claim.html`)

"At least 10 characters" is under the password before anything is typed
(`aria-describedby`), the rule the claim service enforces (`bin/loam-claim`,
`MIN_PASSWORD`).

## Files shortcuts (`files.js`, `loadRoots`)

The host offers "Vault system", "Loam project" and "Loam infrastructure"
wherever those folders exist, and every install has them: a fresh vault's
System holds only Loam's library and the empty `skills` shelf (`bin/library
seed-vault`), and Projects/Loam only the schedule page. Each of the three is
shown only once its folder holds something beyond those; an install that
works in them keeps every one, and a shortcut the person pinned themselves
always shows. The folders are looked into before the shortcuts are drawn, so
nothing appears and then moves.

## Build an app (`apps.js`, `buildAppThread`)

"Build an app" (the Apps page with no apps) opens a thread with Iris in it,
or the first agent awake when there is no Iris, titled "Build an app with
Iris" with a line on what to say and the composer asking "What would you like
to build?". Nothing is sent until the person writes; the thread is named by
its first message, as any other.
