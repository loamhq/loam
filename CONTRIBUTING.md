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
- **Signed-off commits:** every commit in a pull request carries a
  `Signed-off-by:` line (see Terms below).

## How to send a change

- **Pull request (recommended):** fork `loamhq/loam`, commit your changes with
  `git commit -s`, and open a pull request against `main`.
- **From a running Loam install:** when the owner has connected GitHub
  (**Settings › Connections › GitHub**), the install's engineer prepares the
  one change on a clean branch from the running release, checks messages,
  paths and added lines for personal details (stopping without rewriting code
  if anything private appears), runs the tests, and saves an unsigned preview
  with `loam report pr`. The owner reviews every word — description, full diff,
  removal list, fork notice and the `Signed-off-by:` line — on Loam's ready
  card (`` ```card report=<ID> ``). Only on their tap or direct yes does Loam
  author and sign off each commit under their GitHub identity, fork
  `loamhq/loam` into their account if needed, and push the branch (opening the
  pull request via API when permitted, or handing a one-click prefilled GitHub
  compare button after which Loam discovers and follows the pull request
  automatically). Without GitHub connected, the card offers to connect GitHub,
  and `loam report bug --patch` sends a scrubbed fix inside a bug report
  through the relay (see `docs/library/skills/loam-filing-a-bug-or-feature/SKILL.md`).

## What happens next

1. Automated checks run on your pull request (the runtime suite, the app suite,
   and commit sign-off).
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
only (AGPL-3.0-only, see [LICENSE](LICENSE)); contributions come in under the
same licence they go out under. There is no contributor licence agreement.
Instead, every commit in a pull request must include a `Signed-off-by:` line
(`git commit -s`) certifying the [Developer Certificate of Origin 1.1](DCO) —
that you have the right to submit the work under Loam's licence. Participation
in this repository follows our [Code of Conduct](CODE_OF_CONDUCT.md).

---

For how the maintainers' install lands changes and cuts signed releases, see
[docs/maintainers.md](docs/maintainers.md). To report a security vulnerability
privately, see [SECURITY.md](SECURITY.md).
