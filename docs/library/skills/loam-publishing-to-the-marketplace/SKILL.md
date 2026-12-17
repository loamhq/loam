---
name: loam-publishing-to-the-marketplace
description: How to share a Loam plugin, theme or skill with other people - by link (pushed to a GitHub repository of the owner's at a tag) and by asking for a listing in the marketplace (a pull request from the owner's own GitHub account). Use when the owner wants to share, publish or list something they or an agent built, or to find plugins others made.
---

# Sharing a plugin, and the marketplace

A plugin is shared by **link**: one plugin per GitHub repository, with its
files (`PLUGIN.md`, `README.md`, …) at the repository root, at a tag
(`v<version>`). Multi-plugin repositories are not supported and are refused.
Anyone installs it by pasting a link to it into **Install from a link** (in
Settings › Plugins, and at the foot of the Market); the repository's address is
enough, because Loam finds the newest release itself. The **marketplace** is a
list of such links that every Loam shows in Settings › Market; being on it is
asking, not publishing.

**Built in, or in the Market.** Loam has two kinds of plugin, as Obsidian
does. *Built-in* ones ship inside Loam (Made for You, Images, Files quick actions, Sharing,
Comments & suggestions, Git backup, the reviewer, Latte and Plain): they come
with every release, most start off,
and the owner turns them on in Settings › Plugins. *Market* ones each live
in their maker's own repository and are listed in their maker's name.
Something new, whoever makes it, goes to the Market in its maker's name;
one that proves itself can later become part of Loam, and then the Market
copy steps aside for the built-in one on the update that brings it, and its
listing is withdrawn.

What the owner needs: a GitHub account connected (with user sign-in finished) in
**Settings › Connections › GitHub** — Loam uses it to create the repository,
attribute every commit and tag to the owner's own name and GitHub no-reply
address read from `/user`, publish the GitHub Release and release asset under
the owner's own user token (never the app bot), and push for them. If that
identity or user token cannot be read, or if the commit message or tag names a
tool (`Loam`, `Claude`, `Codex`) or a job id, `loam market share` refuses
instead of falling back. If committing or tagging a plugin or theme repository
directly instead of via `loam market share`, always set the owner's own name
and verified GitHub `/user` no-reply address (`<id>+<login>@users.noreply.github.com`)
and never invent a `@users.noreply.github.com` or local address.

## Share it by link

1. **The plugin is ready.** It is in the owner's plugins folder, its
   `PLUGIN.md` is right (`loam-building-a-plugin`), it is listed as not
   broken, and its `version` is the one to share.
2. **Confirm visibility and the repository name.** Creating a new repository is
   **private by default**. Making a repository **public** puts it on the open
   web and needs the owner's direct yes — ask first, do not assume. (Private
   works for keeping a personal copy on GitHub; sharing with others or asking
   for a Market listing needs public.) Pick a repository name on the connected
   account (e.g. `<owner>/loam-<plugin id>`). Do not ask the owner to create an
   empty repository on github.com first.
3. **Create and push it:**
   ```
   loam market share <plugin id> <owner>/<repository>
   ```
   Add `--public` only after the owner has given their direct yes to making
   the repository public.
   If `<owner>/<repository>` does not exist yet on the connected GitHub
   account, `loam market share` creates it itself (private by default, or
   public with `--public`), puts the plugin's files at the repository root (so
   `PLUGIN.md` and `README.md` are top-level), tags it `v<version>`, attaches
   the release file, and answers the link:
   `https://github.com/<owner>/<repository>/tree/v1.0.0`.
   If the command refuses because GitHub is not connected, needs refreshing or
   reconnecting, or an older connection lacks permission to create
   repositories, tell the owner in plain words what to do in
   **Settings › Connections › GitHub** — not on github.com.
   A new version is a higher `version` in `PLUGIN.md` and the same command.
   Every plugin has its own repository, one-to-one, at the repository root —
   multi-plugin repositories are not supported (`share` refuses a repository
   that holds multiple plugins or another plugin id).
4. **Give the owner the link.** It works for others once the repository is
   public. Nobody has to build a link by hand: `https://github.com/<owner>/<repository>`
   installs the newest plain release tag (`v<version>`), and a repository
   holding several plugins is refused. Whoever installs it is shown what it
   declares under `touches` before anything is installed, and any later version
   that asks for more access waits for their yes (automatic nightly updates can
   be toggled on the plugin's About page).

A **skill** is shared the same way, as a plugin of `kind: skill` (a folder
with its `SKILL.md` and a `PLUGIN.md`). Loam lists such a package but does
not install one from a link yet; whoever gets it copies its folder onto
their shared shelf (`skills/` in the vault's system folder).

## Ask for a listing in the marketplace

The list lives in the public repository `loamhq/marketplace`. Every new listing
and every version update enters the Market through a **pull request** — never
pushed directly to `main` — because Loam's automated reviewer only runs on pull
requests and unreviewed listings are not added to the Market. Loam's reviewer
reads the pull request by itself within a few minutes against the marketplace's
standards page (`review/STANDARDS.md` there): the plugin's code at the exact
commit, its listing and README. It never runs the code. A pass merges by itself
and writes **Loam's note** (what it touches, what it may change, what is worth
knowing, and any plain differences where the code does something the plugin's
own description leaves out or puts loosely), shown on its Market page — with
any differences surfaced directly on the install and update screens before the
owner says yes; every Loam installs exactly the commit that was reviewed. A
refusal says on the pull request what to change; the maker fixes it and pushes
again, as often as they like. To ask for a new listing or update an existing one:

```
loam market request <a link to it> --description "One sentence on what it does."
```

Any link to it works (the repository's address, or the one `share` answered).
It reads the plugin from the link (nothing is installed) and answers the
listing as it would be filed, pinned at the release it found, and a link. Show
the owner the listing. On their yes, give them the link:

- **New listing:** the link opens GitHub's new-file page with `listings/<id>.json`
  filled in. Signed in, they press **Propose new file**, then **Create pull
  request**; GitHub makes the fork on their account.
- **Updating an already-listed plugin:** `loam market request` preserves the
  listing's existing cover, creator links, README path and description (so
  `--description` can be omitted unless changing it) and returns GitHub's edit
  link for `listings/<id>.json`. Give the owner the link and the updated JSON
  to replace the file contents with; signed in, they press **Commit changes…**,
  propose the change as a pull request, and press **Create pull request**.

The repository must be public, and the plugin released at a tag (`share`
does that): a listing is pinned, so a branch's link is filed at the commit
it is on now and never follows it.

Read the standards page with the owner before asking: honest imprecision
passes and Loam's note sets it straight, while anything concealing or
misleading is refused — a host the plugin contacts and names nowhere, words
that leave an owner believing something false about what leaves the box or
what is written, reading a key or login it was not given, and code it
downloads and runs.

A listing can carry more, and is worth it (the marketplace's README has the
fields): a `cover`, a wide picture (at least 1500 pixels across, 3:2) in the
plugin's folder or at an https link, shown on its page and its cards; a
README.md in the folder, which its page shows (pictures in the folder show
too; HTML does not); and an `author` with the maker's own links
(`{"name": …, "links": [{"label": …, "url": …}]}`: their site, GitHub,
Patreon, email…), each shown with its own small mark. Ask the owner which
links they want shown; never add one they did not give.

## Find what others made

`loam market list` (or Settings › Market) shows the list,
marked where something is installed already. To find something for the
owner, search it as they would (`mcp__engineer__market`, or `loam market
search <words>`), and show what fits as a card in your reply: each result's
`card` line, on a line of its own. They install it from the card, through
the same sheet as the Market's, and say yes there; you never install it for
them. When someone hands you a link to a plugin that is not listed, read it
with `mcp__engineer__market` and `link` (or `loam market link <link>`): any
shape works, nothing is installed, and the answer's `card` line offers it the
same way. Nothing listed yet is the normal state for a new marketplace, not an
error: offer to build it instead.

### Download counts

Sharing attaches the plugin folder to the GitHub release. After review, a
confirmed Market install or update downloads that file and verifies it
against the reviewed commit. GitHub counts the download. The Market collects
the totals nightly. They include direct downloads and updates. Git fallbacks,
older installs and update checks add nothing. A failed share after tagging can
be retried at the same version with the same files.
