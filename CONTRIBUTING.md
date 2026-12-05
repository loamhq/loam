# Contributing to Loam

Loam is developed in this repository. There are two ways a change reaches
`main`.

## The maintainers' install pushes to `main`

Loam is built with Loam: the maintainers run it, and its platform engineer
develops it. Each job tests the proposed merge in its own clone. For a
fast-forward, the job branch tip itself is the candidate. The landing
checks both tips under the project lock before advancing `main` and pushing.
If either tip moves during testing, it builds and tests a fresh candidate.
Repeated races move testing under the lock so a busy project can still land.
Commits made in the job during a test stay on its branch for the next landing.
Maintainer job commits and landing merges use the resolved job identity.
See [Git attribution](docs/attribution.md).

Before any push to this repository, the landing's push gate checks every
commit the repository does not have yet. Its author and committer must
match the resolved identity. The gate scans added lines, paths and commit
messages against the install's deny list of private names. The landing holds a commit that fails (`push_gate` in `lib/loam_worktree.py`).
A branch that changes only the engineer's memory folder still goes through merge
and the push gate, and skips the project's test suite unless a release tag is
requested. A hold that names only the engineer's memory note or a commit's
message is not the work's: the change lands as one commit without them, and the
note is kept beside the job (`land` in the same file).

## Reports from installs

An agent on any Loam install can write up a bug, a feature request or an
idea for its owner with `loam report`. After the owner approves the exact
preview, they can file from their GitHub account, or send via the makers’
bot when a relay is available. Before it is shown to the owner, the report has their name, their agents' names,
paths, their install's address, keys, and e-mail and IP addresses taken out.
A fix that install's engineer made can come with it as a patch
(`loam report bug --patch`). The templates in `.github/ISSUE_TEMPLATE/`
ask the same questions for anyone filing by hand. When a report is fixed,
close the issue and add `fixed-in:VERSION` using the release tag. Reporting
installs can tell their owners once that tag exists.

## Everyone else opens a pull request

1. Fork the repository, or push a branch if you have write access, and open
   a pull request against `main`.
2. Run `python3 tests/run-all` before you ask for review, and say what you
   ran. A change to the app also runs `npm test` in `app/`. The suite needs
   a Linux box with systemd: `tests/test_schedule.py` starts a user manager
   of its own for its timers (`tests/private_systemd.py`) and never touches
   yours. It runs files in parallel, and each sees only a scratch install
   of its own (`tests/README.md`).
3. Keep the change to one purpose. Say what must be true afterwards and how
   you checked it, the way the engineer's receipts do.
4. Nothing personal goes in: no names, addresses, hosts, keys or captured
   sessions from a real install. Fixtures are synthetic.

A maintainer merges it on GitHub. The maintainers' install fetches `main`
before every landing and fast-forwards to it, so a merged pull request is
the base for the next job there.

## Releases

A release is a tag on `main` equal to the version in `manifest.json`, made
by a landing that asks for one (`release-tag` in the job's directory). An
install updates by moving its checkout to the newest release tag on its
`origin` (`docs/update.md`).

Before requesting the tag, write `docs/releases/<version>.md` and link it
from `CHANGELOG.md`. The Loam landing and `bin/sign-release` check the
commit being tagged for both a nonempty `## For your agent` section and a
nonempty `## In the app` section.

Write `## For your agent` for the agent who knows the person and decides whether
to tell them. For each noticeable change, say in plain words who it matters
to, what they will see or can do, and how to try it. Give the words they can
say to their agent or the place to click. Mark each change **Major** if it
is worth a message for the people it affects, or **Small** if it is worth
a line only when it affects something they use. Group fixes people will
never notice into one short **Behind the scenes** line. A release with
one real change takes a few lines. Put any contributor detail under
`## Developer details`, which the agent can skip. Use generic descriptions
of the people and agents involved.

Write `## In the app` for the owner reading **Settings › What’s new**. Keep it
brief, warm, and free of technical jargon (no "SSE", "seams", or "parity"):

- Under `### Major`, put each headline as `#### <Short title>` followed by **one
  plain sentence** saying what to expect, and optional metadata bullets:
  - `- **Where:**` how to find it in plain words.
  - `- **Image:**` a filename under `docs/releases/images/` (e.g. `1.2.3-thing.png`)
    **only when the change is visible on a screen** — a real, cropped phone-width
    still from synthetic fixture screenshots (no personal names, addresses, or
    clips, and no picture for invisible changes).
  - `- **Show me:**` a deep link when there is one (`settings:<section>`,
    `chat:new`, `files`, `apps`, or `market`).
  - `- **Ask:**` a short prefilled question that opens a new chat with the
    owner's default agent (never sent automatically).
- Under `### Small`, put one concise bullet per item (`- **Title** — One short
  line.`), with no picture or buttons.
- Leave out behind-the-scenes work. Earlier releases show their `### Major`
  items in the same short form; older releases without `## In the app` fall back
  to titles only with their **Full notes** link on GitHub.

For example:

```markdown
# Loam 1.2.3

## For your agent

- **Major · People who use Files to share folders.** Download a whole
  folder as one ZIP. In Files, open the folder's menu and choose Download.

## In the app

### Major

#### Download a whole folder at once
Grab any folder and everything inside it as a single ZIP whenever you want a copy to take with you.
- **Where:** In Files, open any folder’s ⋯ menu and choose Download as zip
- **Image:** 1.2.3-folder-zip.png
- **Show me:** files
- **Ask:** How does downloading a folder as a ZIP work?

### Small

- **Faster search in Files** — File names now match as you type.
```

Once `docs/releases/signers` holds a key, a release must be an SSH-signed
tag, and installs refuse one that does not verify against the keys they
already hold. The landing signs it when the checkout has a signing key, and
otherwise leaves it for `bin/sign-release` on the machine that holds the
key (`docs/signing.md`).

After a release tag is pushed to `loamhq/loam`, the release path
(`lib/loam_marketplace_pin.py`, called by the landing and by
`bin/sign-release`) opens a pull request in `loamhq/marketplace` updating
the Market reviewer's `review/config.json` to that named release commit,
waits for `review-tests` and `review-proof` to pass, and merges it. If
either check fails, the pull request stays open, `main` stays on the prior
pin, and the failure is reported loudly in the release output (and through
the install's attention seam on a landing). A scheduled fallback workflow
(`.github/workflows/loam-pin.yml`) catches tags pushed outside that path.
