<p align="center">
  <img src="app/public/icon.svg" alt="Loam's mark: three layers of soil" width="88">
</p>

<h1 align="center">Loam</h1>

<p align="center">
  <b>AI agents that are yours, not the model company's.</b><br>
  Their personality, skills and memory are plain files on your own server.
</p>

<p align="center">
  <a href="https://github.com/loamhq/loam/actions/workflows/checks.yml"><img src="https://github.com/loamhq/loam/actions/workflows/checks.yml/badge.svg" alt="Checks"></a>
  <a href="CHANGELOG.md"><img src="https://img.shields.io/github/v/tag/loamhq/loam?label=version&color=916844" alt="Newest version"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-916844" alt="License: AGPL-3.0"></a>
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#your-first-hour">Your first hour</a> ·
  <a href="#learn-more">Docs</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="https://myloam.space">myloam.space</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.png">
    <img src="docs/images/hero-light.png" alt="A thread with two agents in Loam's web app, on a desktop and on a phone" width="100%">
  </picture>
</p>

<p align="center"><sub>Screenshots from the app's design preview, with sample agents and threads.</sub></p>

## What Loam is

Loam runs a small team of AI agents on a server of your own. Each agent's
personality, instructions, skills and memory are plain files there, which
you can read and edit by hand or ask an agent to change. Claude, ChatGPT,
Gemini or OpenCode, signed in to your own subscription or key, does the
thinking, and you can move an agent from one to another without it
forgetting who it is.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/yours-dark.png">
    <img src="docs/images/yours-light.png" alt="On the left, yours: an agent's folder with soul.md, understanding.md, map.md and skills, and your vault of notes. On the right, rented: Claude, ChatGPT, Gemini or OpenCode, which you can switch at any time." width="700">
  </picture>
</p>

## What you get

- **A workspace you share with them.** Your notes, journals and projects live
  in one folder of Markdown files that you and every agent read and write, and
  that opens in Obsidian or any editor. Each agent keeps its own memories of
  it from its own angle, the way people who work together each remember
  things differently.
- **They change the app for you.** When you want Loam to work differently,
  you ask, and an agent changes it, Loam's own code included. They build and
  host your own sites and apps too.
- **Finished out of the box.** An opinionated design with two themes, and
  comments and suggestions on documents, share links, image making and
  backups to Git built in. More is in the Market, inside the app: more
  themes, dictation, read aloud and file sync, each from its maker.
  Everything else is open to change.
- **Open source, under the AGPL.** Nobody can lock you out of your agents,
  and that includes Loam.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugins/images/assets/shots/images-reply-dark.webp">
    <img src="plugins/images/assets/shots/images-reply.webp" alt="An agent's reply with a watercolour picture of a garden it made" width="32%">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugins/_listed/dictation/assets/shots/dictation-recording-dark.webp">
    <img src="plugins/_listed/dictation/assets/shots/dictation-recording.webp" alt="The message box recording a spoken message" width="32%">
  </picture>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="plugins/_listed/read-aloud/assets/shots/read-aloud-playing-dark.webp">
    <img src="plugins/_listed/read-aloud/assets/shots/read-aloud-playing.webp" alt="A player reading an agent's reply aloud" width="32%">
  </picture>
</p>

<p align="center"><sub>Image making, built in. Dictation and read aloud, from the Market.</sub></p>

## Your first hour

Every install starts with one agent, [Iris](docs/starter.md), and one
conversation with her. A first sitting takes about an hour, and you can
stop after any step.

1. **She gets to know you.** You tell her a bit, or bring over what ChatGPT
   or Claude already knows.
2. **She makes you something.** A page from what she learned, so you can see
   what she understood.
3. **You build one thing.** Something of yours that no other app would give
   you.

Iris is a starting point: you can rename her, change how she talks, or make
other agents of your own.

## Install

Loam needs a Linux server of your own for now, and one you use for nothing
else: your agents have full control of it, as root, which is how they can
change anything for you. The install takes a few minutes.

On a fresh server, as root:

```sh
curl -fsSL https://raw.githubusercontent.com/loamhq/loam/main/install.sh | sudo bash
```

It asks for your domain, your first name and your time zone. It can be run
again at any time, and ends with a one-time link that makes you the owner.
It installs the newest release, and a firewall that lets in only SSH and
the web (a firewall the server already has is left as it is).

**What you need:**

- **A server** running Debian 12 or 13, or Ubuntu 24.04 or 26.04, with a
  public IPv4 address, at least 4 GB of memory and 15 GB of free disk.
- **A domain of your own** whose DNS you can change, for example
  `loam.example.com`, or `example.com` itself.
- **An account with an AI provider**: Claude (via Claude Code), ChatGPT (via
  Codex), Gemini (via Antigravity), or OpenCode. You sign in from the app;
  Loam signs in to nothing on your behalf.

Rather not run a server? Hosted Loams are by invitation for now. You can
leave your email at [myloam.space](https://myloam.space).

<details>
<summary><b>Where your Loam lives:</b> the domain and its two DNS records</summary>
<br>

Give your domain when asked, or pass it in the command:

```sh
curl -fsSL https://raw.githubusercontent.com/loamhq/loam/main/install.sh | sudo bash -s -- --domain loam.example.com
```

You make two DNS records where you manage the domain (usually the company
you bought it from), both type A, pointing at your server:
`loam.example.com` and `*.loam.example.com`. The installer prints them with
your server's address, checks them, says plainly which one is still missing
or wrong, and can wait while you make them. Certificates are made by Let's
Encrypt for each address by themselves; nothing else to set up.

</details>

<details>
<summary><b>What it checks:</b> signed releases, and the script itself</summary>
<br>

Before anything from the release runs, the installer checks that the
release is signed by a Loam maintainer key it carries, and every later
update is checked against the keys the install already holds. The script
itself cannot be checked that way: it is trusted as GitHub serves it from
this repository. Until the first signed release, releases carry no key, and
the installer and `loam update` say they are not checked.
[docs/signing.md](docs/signing.md) says exactly what is checked, and how to
check the script too.

</details>

The eleven steps, and what each one leaves on the server, are in
[docs/install.md](docs/install.md). Updating is `loam update`
([docs/update.md](docs/update.md)).

## Learn more

- [What changed in each release](CHANGELOG.md)
- [Configuration](docs/config.md): one file, `/etc/loam/loam.toml`, says
  where everything of an install is
- [Plugins](docs/plugins.md): how to add something without changing Loam
- [The web app](app/README.md) and [the edge](deploy/README.md) (sign-in,
  TLS, the agents' browser)
- [Iris](docs/starter.md), the agent every install starts with

## Working on it

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for the
guide and [ARCHITECTURE.md](ARCHITECTURE.md) for a map of the codebase. The
runtime's tests are `python3 tests/run-all`; the app's are `npm test` in
`app/`. Report vulnerabilities privately via [SECURITY.md](SECURITY.md).

| Folder | What |
|---|---|
| `install.sh`, `bin/loam-install` | the one command and its steps |
| `bin/`, `lib/` | the runtime: wakes, the session broker, the engineer, the generators, `loam status` and `loam update` |
| `app/` | the web app: Node's standard library, no dependencies |
| `mcp/`, `hooks/` | the agents' MCP servers and Claude Code hooks |
| `deploy/`, `systemd/` | the edge (Caddy, Authelia, the sign-in page) and the unit templates |
| `plugins/` | the built-in plugins: the reviewer, comments & suggestions, sharing, Images, Git backup |
| `docs/` | how each part works and why; `docs/library/` becomes every install's `System/Loam/` |
| `engineer/memory/` | what building Loam has taught |

Loam is in version 0.x: the shape of the files and the interfaces may still
change between releases, and each release's notes say what moved.

## License

Loam is free software under the GNU Affero General Public License, version 3
only (AGPL-3.0-only). If you run a modified Loam for other people over a
network, you offer them its source. The full text is in [LICENSE](LICENSE).
