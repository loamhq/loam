# Contributing to Loam

This guide is written for people and for the coding agents working with them.
Before changing code, read [ARCHITECTURE.md](ARCHITECTURE.md) for the map of
the repository and its contracts, and check
[engineer/memory/MEMORY.md](engineer/memory/MEMORY.md) or
[app/memory/MEMORY.md](app/memory/MEMORY.md) for deeper context.

## What belongs here

Contributions to this repository have three homes:

- **The core.** Strict by design. A change belongs in the core when, without it,
  the rest cannot exist or be trusted, or when it is how Loam changes itself:
  bug fixes, polish, performance, and **seams** where plugins attach.
- **A first-party plugin** (`plugins/`). Shipped with every install and built on
  the same public plugin surface any third-party plugin uses.
- **The library** (`docs/library/skills/`). Plain Markdown describing how agents
  use Loam well — no code needed.

Everything else belongs in a **Market plugin** ([docs/plugins.md](docs/plugins.md)),
which needs nobody's permission to build or share. If a plugin idea is blocked
because a seam is missing, adding that seam is a welcome core contribution.

## Getting it running and running the tests

- **Web app preview (`app/`).** Needs Node 22 or newer and has zero npm
  dependencies. Run `npm start` in `app/` and open
  `http://localhost:8080/?threads=fixture` for a self-contained design preview
  using synthetic sample data. Run the app's tests with `npm test` in `app/`.
- **Runtime test suite (`tests/`).** Run `python3 tests/run-all` from the
  repository root. The suite is sealed and offline: each test file gets its own
  temporary scratch install ([tests/README.md](tests/README.md)). It needs
  Python 3.11+ with `pyyaml`, `cryptography` and `uv` (plus Node 22+ for
  `test_app.py`), and `mcp/.venv` built from `mcp/requirements.txt` for the MCP
  server tests (`test_files_server.py`, `test_move_symlink.py`,
  `test_delete_symlink.py`):
  ```sh
  python3 -m pip install pyyaml cryptography uv
  uv venv mcp/.venv
  uv pip install --python mcp/.venv/bin/python -r mcp/requirements.txt
  ```
  `tests/test_schedule.py` starts a private systemd user manager
  (`tests/private_systemd.py`) on Linux systems with systemd and never touches
  your running units; where a host cannot run a private user manager (such as
  GitHub's hosted runner), it skips visibly.
- **Developing the full runtime.** Today the full runtime needs a Linux server;
  the simplest place to develop Loam end-to-end is a running Loam install, by
  asking its engineer.

## The bar

A working pull request is a fine proposal. Opening an issue first is welcome for
something large, never required. Every pull request should meet the same craft
Loam's own engineer works to:

- **One purpose** per pull request.
- **Evidence in the description:** state what must be true after the change and
  how you checked it (exact commands and their results).
- **Tests:** add or update tests for what changed, and keep `python3 tests/run-all`
  and `npm test` in `app/` green.
- **Screenshots for changed screens:** include real screenshots of every changed
  screen on **phone and desktop**, in **light and dark**, captured from the
  sample-data preview (`?threads=fixture`).
- **Providers:** work across Claude Code, Codex, Antigravity and OpenCode, or
  state plainly which providers you could not test.
- **Docs and map:** update the relevant library page in `docs/library/skills/`
  when user- or agent-visible behavior changes, and keep
  [ARCHITECTURE.md](ARCHITECTURE.md) current if you add or remove a module or
  shipped plugin.
- **Contracts:** if you change a plugin seam, `app/public/loam.d.ts`, a broker
  `/v1` route, a vault/workspace file format, or the update path, call it out
  explicitly and say what happens to installs on the previous version.
- **Nothing personal:** no real names, email addresses, hosts, keys or captured
  sessions from a real install. All fixtures must be synthetic.
- **Sign-off and contributor agreement:** every commit in a pull request carries
  a `Signed-off-by:` line (DCO 1.1) and a `Contributor-agreement: CLA-1.0` line
  from its author (see [Terms](#terms) below). Only the human contributor may
  add these — an AI agent never agrees for a person.

## How to send a change

- **Pull request (recommended):** fork `loamhq/loam`, read [CLA.md](CLA.md)
  (version 1.0), commit your changes with both your DCO sign-off and
  contributor agreement, and open a pull request against `main`:
  ```sh
  git commit -s --trailer "Contributor-agreement: CLA-1.0 $(git config user.name) <$(git config user.email)>"
  ```
  To add both trailers to existing commits on your branch:
  ```sh
  git rebase --signoff --exec 'git commit --amend --no-edit --trailer "Contributor-agreement: CLA-1.0 $(git config user.name) <$(git config user.email)>"' origin/main
  ```
- **From a running Loam install:** when the owner has connected GitHub
  (**Settings › Connections › GitHub**), the install's engineer prepares the
  one change on a clean branch from the running release, checks messages,
  paths and added lines for personal details (stopping without rewriting code
  if anything private appears), runs the tests, and saves an unsigned preview
  with `loam report pr`. The owner reviews every word — description, full diff,
  removal list, fork notice, the plain-language agreement sentence with
  **Read the agreement** ([CLA.md](CLA.md)) one tap away, and the exact
  `Signed-off-by:` and `Contributor-agreement: CLA-1.0` lines in **Details** —
  on Loam's ready card (`` ```card report=<ID> ``). Only on their tap or direct
  yes does Loam author each commit under their GitHub identity and add both
  trailers, fork `loamhq/loam` into their account if needed, push the branch
  under their personal connection, and open the pull request in their own
  GitHub account's name (never a bot's). When the upstream contribution app's
  public client ID is configured (`feedback.pr_app_client_id`, or once shipped
  as the default), the first **Send** walks the owner through a one-time GitHub
  Device Flow code right inside the card (**Allow once on GitHub** — granting
  only opening pull requests and pull-request replies to Loam in their name,
  with no client secret on the install), then opens the pull request
  automatically; every later **Send** (and review reply on `--update N`) opens
  or posts straight away, re-asking only if the permission expires or is
  revoked. Whenever direct opening is unavailable (unconfigured, cancelled,
  offline, or refused by GitHub with HTTP 403/404), the signed-off branch stays
  pushed on the owner's fork and the card hands a one-click prefilled GitHub
  compare button (**Finish on GitHub**), after which Loam discovers and follows
  the pull request automatically. Without GitHub connected, the card
  offers to connect GitHub, and `loam report bug --patch` sends a scrubbed fix
  inside a bug report through the relay (see
  `docs/library/skills/loam-filing-a-bug-or-feature/SKILL.md`).

## What happens next

1. Automated checks run on your pull request (the runtime suite, the app suite,
   and the commit sign-off and contributor agreement check).
2. A maintainer reads the change — security first, because merged code runs
   with full host access on every install — and walks any UI change on phone
   and desktop.
3. The project owner decides whether to accept, ask for changes, or decline.
4. **If accepted:** the maintainers rebase, resolve conflicts, test, and land
   the change with **you kept as author**, so you do not have to chase `main`.
5. **If declined:** we tell you why, and point you to the plugin route when that
   fits better.

## Terms

Loam is free software under the GNU Affero General Public License, version 3
only (AGPL-3.0-only, see [LICENSE](LICENSE)).

Contributions require agreeing to the
[Loam Individual Contributor License Agreement, version 1.0](CLA.md). In plain
words: you keep ownership of your work. It ships in Loam under the AGPL. You
also give the project's owner the right to license it under other terms in the
future, without asking you again. Every version already published under the
AGPL stays available under the AGPL.

Every commit in a pull request to `loamhq/loam` must carry two trailer lines in
its final trailer block, placed there by the human contributor (never by an AI
agent on a person's behalf):

- `Signed-off-by: Your Name <you@example.com>` (`git commit -s`), certifying
  the [Developer Certificate of Origin 1.1](DCO) — that you have the right to
  submit the work.
- `Contributor-agreement: CLA-1.0 Your Name <you@example.com>` (email matching
  the commit's author), recording your agreement to version 1.0 of
  [CLA.md](CLA.md) (including its copyright and patent licence grants).

The automated check verifies both lines on pull requests (commits authored by
the project owner, the maintainers' install engineer, or the repository bot on
maintainer pull requests are exempt; commits landing on a Loam install's own
local `main` branch need neither trailer). If you sent a pull request from
Loam 0.2.54 before the contributor agreement was added, update Loam and offer
the change again, or add the `Contributor-agreement:` trailer by hand with the
command above.

Participation in this repository follows our [Code of Conduct](CODE_OF_CONDUCT.md).

---

For how the maintainers' install lands changes and cuts signed releases, see
[docs/maintainers.md](docs/maintainers.md). To report a security vulnerability
privately, see [SECURITY.md](SECURITY.md).
