# The starter: Iris and the hello thread

A blank Loam install ships one agent, Iris, and one thread: the hello
thread. After sign-in a phone shows Hello unread in Chats, and a wide screen opens it. Everything here is copied
into the install once, by `bin/library seed-starter` (lib/loam_starter.py),
and belongs to the person. Updates refresh a stock Hello greeting until the owner replies, when the starter story page is present to link to, and refresh untouched stock workspace files until they have been personalized. They can change, rename or archive
Iris. Her soul, Loam's text, her understanding page (`understanding.md`) and her map load on every run.

The words are the owner's approved starter (2026-11-16), which replaced the
placeholders of 2026-11-14. The source is the design note "Starter Iris: soul
and hello". The greeting was revised on 2026-11-20 and the first-week
guidance on 2026-11-21.

| File | What it becomes |
|---|---|
| `iris/agent.json` | Iris's id and name (her face is the theme's until the person uploads one) |
| `iris/soul.md` | her `soul.md`: who she is (character, values and identity, nothing about how she works) |
| `iris/map.md` | her `map.md`, the pointer file that loads on every run: it points at the two below (her `understanding.md` starts empty) |
| `iris/how-i-am-here.md` | her conversation guidance, including the first visit and when to offer the Garden; her map tells her to read it before her first reply |
| `iris/nights.md` | her nightly wake, including the first morning and the one-week occasion; her map tells her to read it when she wakes |
| `hello.md` | the hello thread's title (frontmatter) and Iris's first message (the body), which greets the owner by name |
| `Start here.html`, `Loam becomes yours.html`, `Inside a Loam — slides.html`, `How a Loam works.html` | self-contained starter pages copied into `Projects/Loam/` on a fresh vault only by `bin/library seed-vault` (`lib/loam_skills.py`) |

In the text, `{owner}` is the owner's name, `{story_url}` is the app's
`/files/vault/…` link to `Loam becomes yours.html` for this install's vault
layout, and `@VAULT@`, `@WORKSPACES@` and `@SYSTEM@` are this install's vault,
workspaces folder and the vault's system folder, filled in when the starter is
seeded.

The first message is posted as Iris but is not a model's turn: its record
says `"preset": true` (docs/starter.md). The person's reply is the first
thing Iris's model sees, with her preset opening marked as Loam's.
