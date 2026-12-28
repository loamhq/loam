# The starter: Iris and the hello thread

*Since 2026-11-14 (first release, L11; the owner's decision 4). The code is
`lib/loam_starter.py`; the command is `bin/library seed-starter`; the tests
are `tests/test_starter.py`; the words are in `docs/starter/`
(`docs/starter/README.md` says which file holds which). The words are the
owner's approved starter of 2026-11-16, which replaced L11's placeholders.
The greeting was revised on 2026-11-20 and the first-weeks guidance on
2026-11-21.*

## What a blank install gets

One agent, Iris, and one thread with her, the hello thread. The installer
runs, in order, `bin/library seed-vault` (docs/skills.md) and
`bin/library seed-starter`. It then runs `bin/preinstall-plugins` to install
and enable the reviewed Garden release. A retry preserves the existing
plugin and its switch.

**About me.** `seed-vault` also writes `About me.md` at the top of the
vault as an optional personal note for the owner (theirs to read and edit).
Nothing in Loam relies on it; Iris may write into it with the owner during
Hello, while each agent keeps its own reading of the owner in its own
`understanding.md`.

**Starter onboarding pages.** On a fresh vault only, `seed-vault` copies four
self-contained HTML pages from `docs/starter/` into `Projects/Loam/`:
`Start here.html`, `Loam becomes yours.html`, `Inside a Loam — slides.html`,
and `How a Loam works.html`. Existing vaults and pre-existing files are left
untouched.

`seed-starter` makes Iris from `docs/starter/iris/` through
`loam_agents.make`, the same step L10's create route ends in: her workspace,
her soul, an empty `understanding.md`, her map, `agent.json`, and provisioning
on every provider. Fresh installs create no `config.md` and no shared owner
page. From then on she is an ordinary agent: the person can change her, rename
her or archive her.

Then it writes the hello thread: a thread with Iris as its default and only
member, pinned, with `hello: true` in its frontmatter, and one message, the
body of `docs/starter/hello.md` with `{owner}` filled from the install's
owner name. Loam posts it as Iris and marks it preset.

Her daily reflection runs even while she is the only agent. Its identity
check compares a phrase from her soul with one from the preset greeting.
Once there are other agents it draws the second phrase from a sibling.
She does any overnight work she agreed to and leaves it in Files with a
short message linking to it from the chat. After that she answers when
spoken to and does work the owner leaves with her.

When the Garden plugin is on, Iris can point it out when the owner first
makes something or when she delivers their first morning's work. If
they're looking for a place to try changing Loam, she can offer to change
the Garden with them. Their own idea takes the lead.

A first-weeks starter marker identifies this Hello as the place for release
news, even if renamed. Older starters keep their original routing.

Each update identifies the original Hello by its seed marker. It compares the installed greeting and workspace files with historical starter templates expanded for this install. Until the owner replies, a stock preset refreshes to the current opening when the story page it links to (`Loam becomes yours.html`) is present in this install's vault; otherwise the existing message is kept (while any legacy pre-inheritance engine override is still cleared). Each workspace file refreshes independently if its bytes still match a shipped version. The first-weeks clock starts at claim.

**Once per install.** A marker, `<state>/agents/starter.json` (the agent,
the thread, the message, when), makes every later run a no-op once an agent
exists, so a person who archived Iris or deleted the thread is not handed
another. And it does nothing at all where a workspace of the starter's id
exists with an `agent.json`: an agent of that name is somebody's, and its soul
is never written here. That is why running it on a box that already has an
Iris, as the first install does, changes nothing (`tests/test_starter.py`).

**Recovering an install with no agents.** If an install ends up with zero
agents on disk (neither awake nor archived — for instance, after an
interrupted first setup), `seed-starter` ignores a stale `starter.json`
marker, sets aside any partial `iris/` directory without `agent.json`, makes
Iris, arms her daily reflection schedule, and creates or reuses her Hello
thread. Tapping **Settings › Agents › + New agent** (`POST /v1/agents/new`)
on an install with no agents at all runs this same recovery (coalesced across
double taps and multiple devices so only one agent and Hello thread are
created) and opens her Hello conversation. If all existing agents are
archived instead, `+ New agent` does not seed over them and tells the owner
to restore one from **Archived**.

## A preset message

The first message is the runtime's words in Iris's name, not a model's
turn: no session, no engine, no model, no cost. Its record says so:

```
### Iris · 2026-11-15 04:27
<!-- loam {"id": "m1", "author": "iris", "at": "…", "kind": "message", "preset": true} -->
```

When the person replies, Iris's first turn starts a fresh session as every
first turn does, and the recent exchange it is handed shows her opening
with `(preset: Loam posted this opening in your name before your first
turn; carry on from it as yours)` after her name (`loam_threads.transcript`).
From that reply on, the conversation is the model's. What she does in it is
in her `how-i-am-here.md`, "The hello conversation", which her map tells her
to read before her first reply. The guidance leaves the choices and wording
to Iris. The preset opens with an inline `visual` block outlining the three
steps of a first sitting, links directly to `Loam becomes yours.html` in Files
(resolved for the install's vault layout via `{story_url}`), and invites the
person to start whenever they're ready. When someone shares what they want remembered,
Iris can show them their About me in Files. Once they have opened it she
explains that the files are theirs. They might then leave something with her
for morning, change the app, build something, or simply keep talking. Once
they have talked and the first visit is winding down, she mentions once — as
a light pointer rather than a tour — that beside `Loam becomes yours.html` and
`Start here.html` in Files › Projects › Loam, two other short pieces
(`Inside a Loam — slides.html` and `How a Loam works.html`) are there if they'd
like a closer look.

When the person asks to make an agent, Iris's map points her to
`loam-making-an-agent` in any thread, including Hello and Settings › Agents
› New agent. The skill guides her through agreeing on their character, values
and name in conversation before drafting what was agreed, separating soul from
first understanding, showing and revising the draft, and making the version
the person approves.

## The page's contract (for U4)

- **The hello thread** is the row of `GET /v1/threads` with `"hello": true`
  (every other row says `false`). It is pinned. After provider sign-in a phone
  shows the list with Hello unread. Desktop opens the greeting. The setup
  probe reads with `seen=0` so only opening the chat consumes its unread mark. It is an ordinary thread
  in every other way; once the person has written in it, nothing marks it.
- **A preset message** is a message of `GET /v1/threads/<id>` with
  `"preset": true`; every other message has no `preset` key. It has no
  `engine`, no `model` and no "What I did" steps. Draw it as the agent's
  message; if the page shows anything to tell it apart, it is that it was
  written for the agent, never a model's name or a cost.
- No route makes a preset message. Only `seed-starter` writes one.

## Proved

On a scratch install root (2026-11-14): a blank config, `seed-vault`, then
`seed-starter` with the real `bin/provision`. The scratch processes had no
connection to the user's systemd manager, so nothing on the box could be
started or stopped. Then a broker of the scratch install on a loopback port:
`GET /v1/threads` listed `Hello` with `hello: true`, its `m1` by Iris with
`preset: true`. The person's first reply started Iris's first model turn
on Claude Code (`claude-fable-5-2`). This check used the original starter
wording.

The revised agent-making guidance was exercised through Hello and
Settings › Agents › New agent in an isolated browser with real provider
turns. [Agent-making transcripts](starter/agent-making-proof.md)

## Not covered here

- Landing the person in the thread, and anything the page draws: U4.
- The installer that runs these two commands is L12's (docs/install.md).
  It writes the blank install's `<workspaces>/_shared/reach.md`, which every
  persona's `CLAUDE.md` imports (bin/provision `REACH`), and re-runs
  `seed-starter` until it has finished: since L12 a failed make is set aside
  and made again by the next run, with no hand clearing (docs/install.md,
  "A failed starter").

A seeded hello thread inherits its agent's provider on the first turn.
The agent can use an account connected after installation. With no usable
sign-in and automatic selection, the app shows Connections and the runtime
leaves the provider unset.
