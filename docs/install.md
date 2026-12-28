# Installing Loam: one command, eleven steps, the claim

*First release, job L12 (2026-11-14). The design is §3 of the first-release
plan; the decisions are "one person, one server, one command" (decision 1)
and the names under the base domain. The code: `install.sh` (the bootstrap),
`bin/loam-install` (the steps), `lib/loam_install.py` (what is rendered),
`bin/loam-claim`, `bin/loam-await-dns`, `bin/loam-status`, and the `[edge]`
table in `lib/loam_deploy.py`. Tests: `tests/test_install.py`,
`tests/test_starter.py`.*

## The command

Run as root on a fresh Debian 12 or 13, or Ubuntu 24.04 or 26.04 server
with a public IPv4 address, at least 2 GB of memory (4 GB or more
recommended for parallel work) and 15 GB of free disk.

```sh
curl -fsSL https://<where the release is>/install.sh | sudo bash -s -- --domain loam.example.com
```

Add `--data-dir /mnt/loam-data` to place all of the owner's data on an
existing, mounted disk (below, "Putting your data on its own disk").
It asks for anything not given (`--domain`, `--owner "Sam"`,
`--timezone Europe/Berlin`), from the terminal even though the script came
down a pipe.
It takes a few minutes (about two on a fresh Debian 12 or
Ubuntu 24.04 server in the rehearsals of 2026-11-16), and says how long it
took when it is done. During longer steps, one line shows what is happening
and how long the step has been running. A check mark stays in the scrollback
as each part finishes. Redirected output uses plain lines. The commands and
their output go to `/var/log/loam-install.log` (root, 0600).

**What it checks** (docs/signing.md): the release it clones must be a tag
signed by one of the maintainer keys written into `install.sh`, checked
with `git` and `ssh-keygen` before anything from the clone runs. If the check
fails, the clone is removed and it stops (exit 3) with the reason. The script
itself is trusted as it was served. While `install.sh` carries no key, it
says the release is not checked.

**Run it again at any time.** Each step writes
`/var/lib/loam/install/<n>-<step>.done` when it has finished, and a run
starts at the first step without one. A step that stopped says what to do,
and that running the same command again carries on from there. When every
step has finished, a run changes nothing and prints the link or the address
again. Every step is also safe to repeat on its own.

**While the repository is private** the fetch needs an install token,
passed in the environment and written nowhere:

```sh
curl -fsSL -H "Authorization: Bearer $TOKEN" \
  -H "Accept: application/vnd.github.raw" \
  "https://api.github.com/repos/loamhq/loam/contents/install.sh?ref=<tag>" \
  | sudo LOAM_INSTALL_TOKEN="$TOKEN" bash -s -- --domain loam.example.com
```

`install.sh` hands the token to git as an `http.extraHeader` in its own
environment (`GIT_CONFIG_COUNT`), so it is in no URL, no `.git/config` and
no file. How a token is made: a fine-grained personal access token on the
Loam HQ organization, repository `loamhq/loam` only, permission
`Contents: read`, expiring in 7 days, made by the owner on github.com; or an
installation token of the Loam HQ GitHub App (`lib/loam_github_app.py`
mints those; one lives an hour, which is enough, because a re-run uses the
release already fetched). A token is for one install and is never stored on
the server. Once the repository is public, none of this is needed.

## Putting your data on its own disk (`--data-dir`)

Without `--data-dir`, an install puts everything on the server's own disk,
byte-for-byte unchanged. With `--data-dir DIR` pointing at an existing,
writable directory on a separate mounted filesystem (for example a cloud block
volume mounted at `/mnt/loam-data`), all of the person's data lives under `DIR`
while ordinary paths (`/home/loam/...`, `/etc/loam/...`) stay unchanged:

```sh
curl -fsSL https://<where the release is>/install.sh \
  | sudo bash -s -- --domain loam.example.com --data-dir /mnt/loam-data
```

### What lives on the data disk vs the server disk

Loam uses Linux bind mounts recorded in a managed `# >>> loam:data-disk` block
in `/etc/fstab` (ordered with `x-systemd.requires-mounts-for=...`) rather than
symlinks, so atomic renames (such as `~/.claude.json`), cross-folder moves and
Loam's symlink-refusing guards all behave identically to a single-disk install:

- **On the data disk (`DIR`)**:
  - `DIR/loam-data.json` — format marker (`version: 1`, creation/adoption
    timestamps, user/UID/GID, domain).
  - `DIR/etc` bind-mounted at `/etc/loam` — `loam.toml` (with
    `[storage] data_dir`), `claimed`, `public`, `share/*.token`,
    `authelia/secrets.env` (which holds the key that decrypts the login
    database), and `commands/`.
  - `DIR/home` bind-mounted at `/home/<user>` — the vault (`vault/`), agent
    workspaces and shared commons (`agents/`, including `_shared/reach.md`),
    Yours plugins and plugin settings/data (`plugins/`), project checkouts
    (`projects/`), secrets (`~/.config/loam/{secrets,wake}.env`), SSH deploy
    keys (`~/.ssh/`), Syncthing config (`~/.config/syncthing/`), provider
    sign-ins (`~/.claude/`, `~/.claude.json`, `~/.gemini/`,
    `~/.local/state/loam/broker/{codex,antigravity}`), and Loam runtime state
    (`~/.local/state/loam/`: threads, broker settings/sessions/token, plugin
    switches/keys/private state including Git backup keys, GitHub connection,
    agent sites, project registry, schedules, reviewer state, reports, jobs
    metadata, logs, attention, autocommit and update records).
  - `DIR/login/authelia-data` — used directly by `loam-authelia.service` (owned
    by `loam-authelia:loam-authelia`, mode `0700`), keeping `users_database.yml`
    and `db.sqlite3` (passwords, TOTP, passkeys) on the data disk outside Docker.
- **On the server's local disk**:
  - Seven overlays under `/var/lib/loam/local/` bind-mounted back on top inside
    `/home/<user>` so heavy I/O, build scratch and reproducible files stay on
    local NVMe: `loam` (`paths.root`), `.local/bin`, `.local/share` (pinned
    provider CLIs and `mcp-venv`), `.cache` (Python bytecode and package
    caches), `.config/systemd/user` and `.config/environment.d` (regenerated
    per server), and `.local/state/loam/worktrees` (engineer job checkouts and
    builds).
  - System paths on `/`: `/var/lib/loam/{install,edge.json,browser,host-history,swapfile}`,
    `/var/lib/loam-releases/`, `/var/lib/loam-app/`, `/var/lib/loam-authelia-redis/`
    (ephemeral login sessions), `/opt/loam/authelia/` (pinned Authelia binary),
    `/var/lib/docker/` (images and containers for the agents' browser and any
    containerized apps), `/var/lib/caddy/` (TLS certificates, re-issued
    automatically), `/var/cache/loam/`, `/opt/loam/chromium/`, `/tmp/loam-job-*`.

## Memory floor and automatic swap

Preflight (`bin/loam-install`, `lib/loam_limits.py`) accepts servers from
**2 GB** of RAM (`MemTotal >= 1,700 MB`, allowing for kernel-reserved memory on
2 GiB and decimal 2 GB VMs) and notes when a box is under the **4 GB**
(`3,600 MB`) recommendation for parallel work.

Admission scales with usable RAM (`lib/loam_limits.py`):

| Server size | Usable RAM (`MemTotal`) | Reserve (`MEMORY_RESERVE_MB`) | Start allowance |
|---|---:|---:|---:|
| 2 GB | ~1,930 MB | `256 + 12%` (~487 MB) | 350 MB |
| 4 GB | ~3,850 MB | `256 + 12%` (~718 MB) | 350 MB |
| 8 GB | ~7,750 MB | `256 + 12%` (~1,186 MB) | 350 MB |
| 16 GB | ~15,600 MB | `max(2048, 12%)` (2,048 MB) | 450 MB |
| 32 GB | ~31,335 MB | `max(2048, 12%)` (3,760 MB) | 450 MB |

On every fresh install (steps 3 and 9) and every `loam update` (`swap` step),
`bin/loam-swap` (`lib/loam_swap.py`) ensures tiered swap is active and persists
across reboots via `loam-swap.service`:

- **Existing operator swap is never touched.** If `/proc/swaps` or `/etc/fstab`
  already carries any non-Loam swap (a swap partition, a cloud-init `/swapfile`,
  or another swap tool), `loam-swap` leaves it and the host's `vm.swappiness`
  completely alone.
- **Tier 1 — compressed RAM (`zram`, priority 100):** when the kernel provides
  the `zram` module, Loam activates `/dev/zram0` with `zstd` (falling back to
  `lz4` then `lzo-rle`) ahead of disk swap so cold heap pages compress in RAM
  without spending cloud disk IOPS or slowing down metered storage.
- **Tier 2 — local disk swapfile (`/var/lib/loam/swapfile`, priority 10):**
  backs overflow beyond zram, or takes the full swap budget on kernels without
  `zram`. The swapfile always stays on the server's local root disk — never on
  `--data-dir` — and new allocations leave at least 5 GiB free on `/`; an
  existing `/var/lib/loam/swapfile` is reactivated in place at boot without
  reallocating, even if free disk has since dropped below that reserve. If
  neither tier can be enabled on a Loam-managed host, `loam-swap ensure` exits
  non-zero so `loam-swap.service` reports failure at boot (without blocking
  `docker.service` or `loam-user-manager.service`, which are only ordered after
  it).
- **Sizing:** `<= 3,072 MB` usable RAM gets `1 GB zram + 1 GB swapfile` (or
  `2 GB` swapfile alone); larger boxes get `2 GB zram + 2 GB swapfile` (or
  `4 GB` swapfile alone).
- **Tuning and OOM order:** when Loam manages swap, it writes
  `/etc/sysctl.d/90-loam-swap.conf` (`vm.swappiness = 20`, `vm.page-cluster = 0`)
  so the kernel prefers keeping active pages in RAM and reads zram/swap without
  wasteful multi-page readahead. OOM kill order (`AGENT_OOM_SCORE_ADJ = 800`,
  `CORE_OOM_SCORE_ADJ = 100`, system services `0`) and the pressure alarm
  (`85%` RAM or `< 15%` swap free for 3 minutes) stay intact.

### Moving the disk to a fresh server

Detach the volume from the old server (after stopping Loam so SQLite and git
writes are quiescent), attach and mount it on a fresh server (at the same path
or a new path), and run:

```sh
curl -fsSL https://<where the release is>/install.sh \
  | sudo bash -s -- --data-dir /mnt/loam-data
```

No `--domain`, `--owner` or `--timezone` (or `--name` on a hosted install) is needed:

1. Step 1 validates that `DIR` is a separate mounted filesystem, recognizes
   `loam-data.json`, refuses to touch any unrecognized non-empty directory,
   mounts `DIR/etc` onto `/etc/loam`, and updates only `edge.address` (the new
   server's IPv4), `storage.data_dir` (the new mount path) and any explicit
   rehearsal overrides in `loam.toml`, preserving all other keys and comments.
2. Step 2 does not treat DNS still pointing at the old server as "someone
   else's name"; it prints the A records to move to the new server and carries
   on.
3. Step 4 creates the Unix user matching the disk's UID/GID when free (or
   re-owns `DIR/home` if those IDs collide), mounts `DIR/home` and the seven
   local overlays, and writes `/etc/fstab`.
4. Steps 5–9 install Loam, `uv`, `mcp-venv` and pinned provider CLIs onto the
   new server's local disk. If the disk already holds agents (awake or
   archived), step 6 refreshes `System/Loam/` without recreating deleted
   starter files and step 8 skips `seed-starter` and `preinstall-plugins`,
   re-provisioning existing live agents (and keeping archived agents untouched
   for the owner to restore). If the adopted disk has never had an agent (zero
   awake or archived agents, such as an earlier `--data-dir` install that
   stopped before step 8), step 6 runs `seed-vault --starter` to create any
   missing vault folders and starter files without overwriting anything already
   in the vault, and step 8 runs the full first-time setup (`seed-starter`,
   `preinstall-plugins`, managed settings, reviewer and engineer). Step 9 then
   reconciles all schedules and enabled plugin servers and timers, and takes a
   fresh server host-history snapshot.
5. Steps 10–11 align `DIR/login/authelia-data` ownership to `loam-authelia`,
   install the pinned Authelia binary, start `loam-authelia-redis.service` and
   `loam-authelia.service` immediately against the preserved login (skipping
   `/claim` when already claimed, without waking Docker), deploy the app to
   local `/var/lib/loam-releases/`, and issue fresh TLS certificates once DNS
   points to the new server.

`loam update`, `bin/check-drift`, `loam status`, autocommit and Git backup all
work without writing person data to the server's root disk. `bin/check-drift`
and `loam status` also check that the data disk is mounted separately, has a
persistent mount entry in `/etc/fstab` (or a systemd `.mount` unit), all nine
bind mounts and the `/etc/fstab` block match, `loam-data-disk.service` and its
ordering drop-ins match, and Authelia's configuration points at
`DIR/login/authelia-data`.

### Boot mount ordering and missing volumes

Cloud block volumes (Hetzner, DigitalOcean, etc.) and Loam's nine bind mounts
carry `nofail` in `/etc/fstab` so a detached volume never drops the server into
an unreachable emergency shell without SSH. Because `nofail` removes
`Before=local-fs.target`, services started at boot would otherwise race ahead
of the volume and bind mounts — or start against empty rootfs directories when
the volume is detached.

To prevent both without any cloud-specific code, a `--data-dir` install installs
`/etc/systemd/system/loam-data-disk.service` (running
`/var/lib/loam/local/loam/bin/loam-data-disk ready` from the local root disk
with `RequiresMountsFor=` covering `DIR` and all nine bind targets) plus
`10-loam-data-disk.conf` drop-ins (`Requires=loam-data-disk.service` and
`After=loam-data-disk.service`) on `docker.service`, `caddy.service`,
`loam-app@.service`, `loam-authelia.service`, `loam-claim.service`,
`loam-user-manager.service`, `user@<uid>.service`, `loam-swap.service`,
`loam-browser-proxy.service`, `loam-docker-idle.service`,
`loam-await-dns.service` and `loam-host-history.service`.
`loam-inbound-firewall.service` is likewise ordered after
`loam-data-disk.service` and before Loam's listeners (omitting
`Before=network-pre.target` so a detached volume never delays networking or
SSH).

- **Volume attached at boot:** `loam-data-disk.service` waits for the volume
  and all nine bind mounts, verifies `DIR` is a separate filesystem with a
  valid `loam-data.json`, and releases Loam's services in order.
- **Volume detached at boot:** SSH comes up immediately; `loam-data-disk.service`
  fails cleanly and holds every Loam service (including Authelia, Docker and
  `user@<uid>.service`) back so nothing writes beneath empty `/etc/loam` or
  `/home/<user>` on the root disk. Once the volume is attached later, run
  `sudo /var/lib/loam/local/loam/bin/loam-data-disk up` to mount and bring Loam
  up.

### Limits to keep in mind

- **Never run two servers against the same data disk at once**, and do not run
  old and new servers concurrently with copied OAuth refresh tokens (providers
  rotate refresh tokens on use).
- **Custom stateful Docker app volumes** created outside Loam's core stay under
  `/var/lib/docker/` unless backed by a bind path under `DIR`. Source
  repositories in `~/projects/` and agent static sites in `state/sites/` move
  with the disk.
- **Local commits directly inside `paths.root` (`/home/loam/loam`)** live on
  the server disk (reinstalled from the release on a new server). Keep
  customisations as plugins under `~/plugins/`, which live on the data disk.
- **Provider sign-ins**: Claude Code, Codex and Antigravity store their
  headless Linux sign-in tokens as files on the data disk, so they travel with
  the disk. An upstream provider may still ask for re-authentication after a
  long period offline or if a refresh token expires or is invalidated remotely.

## Where your Loam lives

*A self-hosted install brings its own domain (`--domain`). Names under
`BASE_DOMAIN` are for Loams hosted by Loam only (since 2026-11-30). Before
Loam 0.2.8 (2026-11-18), an own domain was a hidden `--base` flag that made
`<name>.<base>`; that flag is still there, for rehearsals only.*

Given no `--domain`, step 1 asks for your domain directly:

```
Your Loam will live on a domain you own, for example loam.example.com (or
example.com itself). You add two DNS records where you manage the domain;
the installer says which, and checks them.

Your domain (for example loam.example.com):
```

**A domain of the owner's own** (`--domain loam.example.com`;
`lib/loam_install.valid_domain`): any domain name, a host under one or the
apex itself, except names under `BASE_DOMAIN`, which are reserved for Loams
hosted by Loam.
The `[edge]` table gets `own_domain = true`, `domain` as given (lowercase,
no trailing dot) and `name` its first label. The person makes two records
at their DNS provider, both type A, not proxied:

```
loam.example.com     A  <the server's IPv4>
*.loam.example.com   A  <the server's IPv4>
```

`lib/loam_install.domain_check` asks for both (the wildcard as
`loam-check.<domain>`), their A and their AAAA records, and returns `here`
or `waiting` with one sentence per thing still wrong, saying what to do:

- a record that is missing ("has no A record yet: make one pointing to …");
- a record pointing elsewhere ("points to 192.0.2.9, not to this server:
  change its A record to …"). There is no "taken" on an own domain: the
  name is the person's, so another address is an old server or a parking
  page for them to change, and the install never stops for it;
- an AAAA (IPv6) record that is not one of the box's own addresses: Let's
  Encrypt asks over IPv6 first when a name has one, and its challenge would
  reach the other server;
- answers inside Cloudflare's published ranges: the records are proxied (the
  orange cloud); they must be "DNS only".

Step 2 prints what DNS says now and the two records, and carries on (the
records can be made during the install's few minutes). Step 10, with a
person at the terminal (not `--yes`), **waits** for them: it checks every
15 seconds for up to 15 minutes, says what is still missing whenever that
changes, and puts Loam on the web the moment both are right. Enter stops
the wait. Either way `loam-await-dns.timer` keeps checking every 30 seconds
as on the other path, writes the sentences into `/var/lib/loam/edge.json`
(`problems`), and `loam status` shows them under *Name*.

**Certificates**: Caddy's own default, one Let's Encrypt certificate per
host by the HTTP-01 / TLS-ALPN-01 challenge on ports 80 and 443, which the
installer already requires. The app, `auth.`, `vault.`, `files.`,
`loam-ui-content.` and every agent's site are each their own block in the
Caddyfile, and the wildcard A record makes each of them resolve, so a new
agent site gets its certificate the first time it is rendered. A wildcard
certificate would need DNS-01, which needs an API key for the person's DNS
provider and a Caddy built with that provider's module: a second thing to
set up and keep secret, for nothing the per-host route does not give. The
cost is one certificate per host against Let's Encrypt's limit of 50 new
certificates per registered domain per week, which one person's Loam does
not come near. A CAA record on the domain that names another authority
would refuse Let's Encrypt; the domain's DNS page is where to check.

**Hosted installs (`--name sam`)**: left out of `--help` and the README, and
used for Loams hosted by Loam (and rehearsals with `--base`). A hosted
install lives at `sam.<BASE_DOMAIN>` with no `own_domain` key; "Hosted names,
and DNS later" below is its account. Existing installs on a name keep
re-running, adopting and updating unchanged.

What else knows the domain does not care which way it came: the deploy
layer, the app (`APPS_DOMAIN`), `reach.md`, and `loam update` (which never
reads it).

## The eleven steps

| # | Step | What it does |
|---|---|---|
| — | bootstrap (`install.sh`) | root; git, curl, Python and certificates if missing; finds the newest release tag (`git ls-remote`), clones it to `/var/lib/loam/install/release`; runs that release's `bin/loam-install` |
| 1 | preflight | Debian 12 or 13, or Ubuntu 24.04 or 26.04; memory, disk; ports 80 and 443 free (Caddy itself excepted, for a re-run); the box's public IPv4 from its route; where it lives (`--domain`, asked if omitted, or `--name` for hosted installs) and the owner's name and the zone; writes `/etc/loam/loam.toml` (never rewritten after: it is the person's) |
| 2 | the name | own domain: `lib/loam_install.domain_check`; never stops; prints what is missing and the two records. Hosted `--name`: `lib/loam_install.name_check` (below); taken stops, here goes on, unset prints the two records and goes on |
| 3 | packages | git, python3 and python3-yaml, sqlite3, ripgrep, ffmpeg, nftables, iptables, sudo, bind9-dnsutils and the rest, `redis-server` (or `valkey-server`, with its default TCP service left disabled so only Loam's private Unix-socket unit runs), `fonts-noto-core` and a Chromium headless shell for the app's page previews (Debian's `chromium-headless-shell` package; on Ubuntu, which has none, Playwright's at a pinned version, linked as `/usr/local/bin/chromium-headless-shell`); Caddy, Docker CE (for the agents' browser and any containerized apps; neither the app nor the login runs in it) and Node 24 from their own apt repositories |
| 4 | the user | `loam`, with lingering, `sudo` (NOPASSWD: the agents get the whole machine); the zone; `PYTHONPYCACHEPREFIX` for its services, shells and sudo, so Python never writes into the checkout; Docker's `daemon.json` before anything uses Docker |
| 5 | Loam | the release cloned to `paths.root` (`/home/loam/loam`), `origin` set to the source; the vault, workspaces, projects and plugins folders (plugins a git repo); uv; the MCP servers' Python; `/usr/local/bin/loam` |
| 6 | the vault | `bin/library seed-vault`; the vault and workspaces made git repos; **`<workspaces>/_shared/reach.md` written** (below) |
| 7 | providers | Claude Code, Codex and Antigravity at the builds this release pins (`lib/loam_pins.py`, `bin/provider-pin apply`): each installed beside under `~/.local/share/<cli>/versions/`, checked by its own `--version`, and linked from `~/.local/bin/`; Antigravity by the address and SHA-512 the pin recorded, since its release server serves only its latest. Then `provider-memory pin` and `check` |
| 8 | Iris | `bin/library seed-starter`: Iris and the hello thread (docs/starter.md); then the managed settings, the reviewer and `bin/provision --engineer`, the engineer that changes Loam itself (docs/update.md, "A change to Loam's own parts") |
| 9 | units | the broker's bridge (`loam-broker`) and its wall; the system units, `loam-user-manager.service` enabled (it starts Loam's user manager at boot where lingering alone does not); the user units from the templates; the broker and the plugin gateway started; every timer armed without firing (`loam_units.arm_timer`); waits for the broker to answer; the host history's timer installed and its first state taken (`loam host`, docs/host-history.md) |
| 10 | the edge | `gen-deploy --init-secrets` (the login's secrets, no user), `gen-deploy` (with it the inbound wall: default-deny, SSH, 80 and 443 open, or standing aside for a firewall the server already has; one line says which), the app (`bin/deploy loam-ui up <commit>`: the commit's `app/` unpacked to `/var/lib/loam-releases/loam-ui/` and run as `loam-app@loam-ui.service`, no container), `loam-claim.service`; then one `loam-await-dns` run: if the name resolves here the hosts go up now, otherwise the timer is left polling and the records are printed; on an own domain with someone at the terminal it first waits up to 15 minutes for them. Exits 0 either way |
| 11 | the claim | mints the one-time token (`/etc/loam/claim`, root 0600) and prints the link. On an already claimed install, the closing instructions point to sign-in |

## What an install's configuration says: `[edge]`

`render_config` writes the keys docs/config.md lists, spelled out, and one
table that makes the box one person's name. Without the table (the first
install) the deploy layer renders exactly what it rendered before it existed.

```toml
[edge]
name = "sam"
domain = "sam.example.com"           # every host is under this
address = "203.0.113.7"               # the box's public IPv4: what DNS must say
app = "loam-ui"                       # this record is served at the domain itself
app_checkout = "@ROOT@"               # built from the release's own checkout
app_context = "app"                   #   its app/ folder is the build context
apps = ["loam-ui", "files", "vault"]  # the records this install serves, no others
resolver = "public"                   # DNS over HTTPS to 1.1.1.1 / 8.8.8.8 ("system": /etc/hosts too)
tls = "acme"                          # "internal": Caddy's own authority (rehearsals)
dns_gate = true                       # no host block until the name resolves here
own_domain = true                     # only on an own domain (--domain); absent for a hosted --name
```

The hosts: the app at `sam.example.com`, the portal at `auth.`, the
vault at `vault.`, the commons' web folder at `files.`, the app's content
host at `loam-ui-content.`, and every agent's site at `<site>.` — all
covered by the two records below. Authelia's one-factor rule names the
domain and `*.<domain>` together, because the wildcard does not cover the
name itself. The app's compose file is handed the install's own origins by
`bin/deploy` (`origins_env`: `LOAM_VAULT_ORIGIN`, `LOAM_FILES_ORIGIN`,
`LOAM_CONTENT_ORIGIN_<APP>`), which on the first install are the literals
they replaced.

## Hosted names, and DNS later

Two A records, not proxied, per person: `<name>.<base>` and
`*.<name>.<base>`, both to the box. The check asks for `<name>` and
for `loam-check.<name>` (which the wildcard answers), and for a made-up
name under the base (`loam-nobody-<random>`):

- both answer with this box's address: **here**;
- `<name>` answers with another address, and not the one the made-up name
  gets: **taken**, and the install stops;
- nothing answers, or `<name>` answers just as the made-up name does:
  **unset**. Today `*.<base>` answers every name with the first install
  (Pushback 2), so every unclaimed name reads as unset, never as taken. The
  "taken" refusal means something only once that wildcard is replaced by
  explicit records; until then two people could each be told their name is
  free. Nothing here changes DNS.

Steps 1 to 9 need no DNS. At step 10, when the name does not resolve here,
the Caddyfile carries **no host block at all** (`edge_ready()` is false), so
Caddy asks Let's Encrypt for nothing: a block for a name that does not
resolve fails its challenge on every load, and failed validations are
limited per host per hour, against a registered domain every install
shares. `loam-await-dns.timer` (root, every 30 seconds) runs
`bin/loam-await-dns`, which writes what it found to `/var/lib/loam/edge.json`
for `loam status`. When both names resolve here it records `"dns":
"resolved"` (kept from then on, so a DNS blip never takes the hosts away),
runs `gen-deploy`, waits up to three minutes for the certificate (a TLS
handshake on loopback with the name as SNI, verified), records it, and
turns its own timer off. `loam status` then shows the claim link as ready.

## The claim

Until the owner has made a sign-in and Authelia is ready, Caddy serves
the apex through `bin/loam-claim` (`loam-claim.service`, root, loopback):

```
<domain> {
	handle /claim { reverse_proxy 127.0.0.1:8934 }
	handle { redir * /claim 302 }
}
```

The other hosts keep their usual gate. On an unclaimed install,
`gen-deploy` leaves Authelia stopped until a user exists.

- The link is `https://<domain>/claim#<token>`. The page takes the fragment
  out of the address bar and sends the token only in the body of the
  same-origin submission.
- `POST /claim` takes JSON with `token`, `username` and `password`. A wrong
  token is a 403 after a second's pause. Twenty wrong attempts in ten
  minutes are refused for the rest of the window. Usernames have 2 to 32
  letters, digits, hyphens or underscores and start with a letter. They
  are saved in lowercase and matched without regard to case by Authelia.
  Passwords have at least 10 characters.
- **202** accepts the submission. A worker runs the native Authelia binary's
  Argon2id hash over a private PTY (never in argv, environment or on disk),
  writes the admin to `/var/lib/loam-authelia/users_database.yml` (or
  `<data_dir>/login/authelia-data/users_database.yml` with `--data-dir`),
  records `/etc/loam/claimed` and removes the token. Simultaneous submissions
  receive **409** while the worker is saving and **410** once the account exists.
- `GET /claim?status` gives the stage of setup without account details.
  If saving fails, the welcome link can be used again. Once sign-in is
  saved, the browser can be closed. A restart of the service resumes
  activation when the claim route is still on disk.
- `gen-deploy` starts `loam-authelia-redis.service` and `loam-authelia.service`
  (outside Docker) and waits for Authelia's health endpoint before replacing
  the claim route with the gated app. The browser sees the new gate redirect
  and goes to the apex, which takes the owner to sign-in. A failed reload keeps
  the claim route on disk so activation can be retried. `loam status` gives the
  operator recovery steps if those retries run out.

`bin/loam-claim` serves `app/public/claim.html` from its release. The
page is self-contained, with inline CSS and JavaScript and two embedded
fonts. It shows the saved lowercase username, the current setup stage,
and what to do if setup takes unusually long or fails. It begins polling
once the person submits and shows sign-in as ready once the gate answers.

### The relay: a passkey without a shell (option a)

Adding a passkey in Authelia needs an elevated session, and on an install
with password-only sign-in that means a one-time code Authelia "emails".
There is no mail: its file notifier writes the message to
`/data/notification.txt` in its volume, which only root can read. So the
code is relayed to the signed-in owner through the app's own host:

```
<domain> {
	handle /_loam/login-code { import gate; reverse_proxy 127.0.0.1:8934 }
	@sight remote_ip 172.30.0.0/24          # the agents' browser passes the gate…
	…
}
```

The relay's handle is **ahead of the browser's subnet**, and Caddy matches
it first (`tests/test_install.py` asks `caddy adapt`): the agents' browser
passes the login on every other path, so without that order a persona
could read the owner's codes. Through the gate, the request carries
`Remote-User` from Authelia (Caddy's `copy_headers` replaces any the client
sent); the claim service answers only when that user is the users file's
admin, which on an install is the one person who claimed it.

### The page contract for the relay (U4)

- `GET /_loam/login-code`, same origin, with the session cookie (any
  `fetch` from the app's page has it).
- **200** `{"code": "K7QP2MXA", "subject": "...", "at": "<ISO time>",
  "age_seconds": 12}` when the newest message the login wrote holds a code
  and is under 15 minutes old; **200** `{"code": null}` otherwise.
- **403** `{"error"}` for anyone but the owner. Without a session the gate
  answers first (a 302 to the portal).
- The flow to draw: Settings › Account › *Add a passkey* opens Authelia's
  own settings at `https://auth.<domain>/settings` (Two-Factor
  Authentication › WebAuthn Credentials › Add, which asks for the one-time
  code; the API underneath is `POST /api/user/session/elevation`, which
  sends it, and `PUT` with `{"otc"}`, which takes it);
  beside it, the app polls this route every few seconds while the person
  is there and shows the code large, with "Loam's sign-in sent you this
  code" and its age. A code is shown to the person only, never logged by
  the app and never sent to an agent.

### The page contract for the passkeys (2026-11-17)

- `GET /_loam/passkeys`, same origin, with the session cookie, on the app's
  host or its staging copy's.
- **200** `{"passkeys": [{"id": 3, "description": "Phone", "created_at":
  "<ISO>", "last_used_at": "<ISO or null>"}]}`: the signed-in person's own,
  as the login lists them, and nothing of the key itself; `[]` for none.
- **401** `{"error"}` when the request carries no signed-in session the gate
  passed; **403** when the login refuses the session; **502** when the login
  does not answer. Without a session the gate answers first (a 302).
- `DELETE /_loam/passkeys/<id>`: **200** `{"ok": true}`, or the login's own
  refusal passed on (a **403** when it wants an elevated session first).
- The app (`app/public/passkey.js`) lists them under Settings › Account and
  falls back to a link to the portal's own list on any answer but a 200.

## `loam status`

`loam status` (root; it re-runs itself under sudo) says, part by part, in
plain words with what to do when a part is not right: the install's steps;
the name (with the two records while it does not point here, or "someone
else's" when taken); the certificate; the agents' engine (the broker, its
unit and its `/up`); the plugins (the gateway); the app (its unit,
`loam-app@<app>.service`, and its `/up`); the sign-in (Authelia; "starts when you claim" before then); the
agents' browser; the sign-in helper (`loam-claim`); the timers this release
ships. While the install is unclaimed it ends with the claim link, saying
whether it works yet. `loam status --json` is the same as one object
(`parts[]` of `{key, label, state: ok|problem|waiting, say, fix?}`,
`claim_link`, `claim_ready`, `ok`). Exit 0 when everything is ok.

## reach.md on a blank install

Every agent's `CLAUDE.md` imports `<workspaces>/_shared/reach.md`; a blank
install had none, so the import was dropped silently (L11's surprise). Step
6 writes a short one when it is absent: the pointer to the library page
`loam-what-you-can-reach` (in `<vault>/System/Loam/skills/`) and this
install's own names (the domain and its hosts, the workspaces, the vault,
the thread records, `bin/site`, `bin/thread`, `bin/settings`,
`loam status`), rendered from `loam.toml` by `loam_install.reach_text`. It is
the person's and the agents' file from then on: step 6 never rewrites one
that exists, and an update never touches it.

## A failed starter, finished by the next run

`seed-starter` (step 8) writes its marker as `"state": "making"` before it
makes Iris. If her provisioning fails, the workspace is left with
`agent.json.failed` (L10's rule: a half-made agent leaves the roster); the
next run sets that workspace aside, whole, under
`<state>/agents/failed-starts/iris-<time>/` and makes her again. If she was
made and the hello thread was not, the next run writes the thread (finding,
not duplicating, one it had begun). A workspace of the starter's id with
neither marker nor failure is somebody's and is left alone, as before.

## What an install leaves to others

- **Provider sign-in** (Claude, ChatGPT or Google) is the person's, in the
  app: U4. The installer signs in to nothing.
- **The app's own domain welds** are U1's: `public/installation.js` still
  says `appsDomain: '<base>'`, and the app's CSP names hosts of its
  own; the compose file now hands it the install's origins.
- **Updates** are L13's `loam update` (`loam update` once it lands: `bin/loam`
  runs `bin/loam-<verb>`). An install leaves `git status --porcelain
  --ignored` in the checkout empty, which L13's clean-tree rule needs.
- **Hosted names' DNS**: two A records per hosted Loam, created by the
  hosted provisioner.

## Supported server releases (rehearsed 2026-11-20)

One fresh amd64 Modal VM each for Debian 12, Debian 13, Ubuntu 24.04 and
Ubuntu 26.04.1 ran all eleven steps, printed its claim link and served the
claim page over HTTPS. The app's `/up` endpoint and the signed-in app over
HTTPS returned 200 on each VM.
The rehearsal passed a local Git bundle to the bootstrap with `--source`
and used `/etc/hosts` and `--resolver system --local-certs` for a private
`.test` name.

Debian 13 (trixie) and Ubuntu 26.04 (resolute) dropped the transitional
`dnsutils` package. Step 3 requests `bind9-dnsutils` on all four releases.
The new codenames install Docker CE from Docker's own repositories, and
both use Caddy's `any-version` and NodeSource's `nodistro` repositories.
Debian 13 uses Python 3.13 and Debian's Chromium headless-shell package.
Ubuntu 26.04 uses Python 3.14 and the existing Playwright pin. Both
browsers rendered a test page and both VMs installed Loam's IPv4 and IPv6
inbound rules through iptables' nftables backend.

## How it was first proved (2026-11-14)

On throwaway machines from the owner's sandbox plugin (Modal), a fresh
`debian:12` and a fresh `ubuntu:24.04`, each with only what a cloud image
already has (systemd, dbus, python3, curl, certificates; no git, no sudo),
with the name `sam.loam-proof.test`, `--resolver system` (the names live in
`/etc/hosts`), `--local-certs` (Caddy's own authority) and `--address` (the
machine sits behind NAT). The release was this repository at the job's head
with loam-ui's `main` as `app/` and a `manifest.json`, laid out as the cut
will be, in a git bundle tagged `0.1.0`: `install.sh --source <bundle>`.

- **A Modal sandbox as a server**: `modal.Sandbox.create("sleep", "infinity",
  image=..., runtime="vm")` is a KVM guest; boot systemd in a PID namespace
  (`env container=other setsid unshare --pid --fork --mount-proc
  /lib/systemd/systemd --system &`) and run everything through `nsenter -t
  <its pid> -p -m`. Remove the image's `/usr/sbin/policy-rc.d`.
- **Debian 12, one run of three**: npm pointed at 127.0.0.1 stopped step 7
  ("Codex 0.169.0 could not be installed"); with npm back and a junk
  `~/.claude.json`, the next run passed 7 and stopped at 8 with Iris's
  `agent.json.failed`; with the file gone, the third run set the failed start
  aside, made Iris, and finished on the DNS-later path (no host block, the
  timer polling, the link printed). The two names were then added to
  `/etc/hosts`: the timer saw them 13 seconds later, rendered five hosts and
  had a verified certificate the same second, and turned itself off.
- **The claim**: `/` 302 to `/claim`; a wrong token 403, a short password
  400; the claim 200; then the users file (one admin), `/etc/loam/claimed`,
  the token gone, the app's host behind the gate with the relay ahead of
  the browser's subnet, Authelia healthy, `/claim` 302 to the portal, sign-in
  with the claimed password OK and a wrong one refused, the app 200 with
  Iris in its agents.
- **The relay**: Authelia asked for an elevated session wrote its code to the
  notifier; the owner read the same code through `/_loam/login-code`; no
  session and a forged `Remote-User` got the portal; from the agents'
  browser's subnet the app answered 200 (its bypass) and the relay 302; the
  relayed code elevated the session and passkey registration opened.
- **The rest**: a re-run did nothing and exited 0; Claude Code 2.1.325,
  Codex 0.169.0, Antigravity 1.5.9, memory pinned and every store empty;
  the hello thread with Iris's preset `m1`; `git status --porcelain
  --ignored` in the checkout 0 lines; L13's `loam update check` read the
  install as stock 0.1.0, the newest; `loam status` all ok.
- **Ubuntu 24.04**: the same install in one run, and the same proof.

## How an own domain was proved (2026-11-18, 0.2.8)

On a throwaway Debian 12 VM (Modal `runtime="vm"`, systemd in a PID
namespace, as above), with nothing reachable from the internet: the domain
was `loam.example.test`, public DNS was stood in for by **dnsmasq** on the
VM's loopback (`/etc/resolv.conf` pointed at it, so `--resolver system`
asks it), and the certificates were Caddy's own authority
(`--local-certs`). The release was this branch tagged `0.2.8` in a bare
repository served by `git daemon` on 127.0.0.1.

- **The question**: in 0.2.8, run with neither `--domain` nor `--name` on a
  pty, step 1 asked "Type 1 or 2", then the domain, and wrote `own_domain = true`.
  (Since 2026-11-30, names under `BASE_DOMAIN` are hosted-only, so step 1 asks
  for the domain directly.)
- **No records yet**: step 2 said both were missing and printed the two
  records; steps 3 to 9 went on.
- **Making them while it waits**: at step 10 the installer waited. A script
  standing in for the owner added the apex record 25 seconds in (the wait
  then said only `*.loam.example.test` was missing) and the wildcard 40
  seconds later (dnsmasq `address=/loam.example.test/…`, a true wildcard);
  within 15 seconds it said both were right, rendered the hosts, had the
  certificate and printed the claim link. About 3 minutes in all.
- **The claim, sign-in and passkeys**: `/` 302 to `/claim`; the claim 200;
  Loam's sign-in page with the claimed password; the app (its welcome
  screen); `vault.` and `files.` listings; an agent's site made with
  `bin/site up walk --by iris` answered at `walk.loam.example.test` behind
  the login. A passkey was added in the sign-in settings with a CDP virtual
  authenticator, the one-time code read through `/_loam/login-code`, and a
  fresh session signed in with the passkey alone.
- **`loam status`** with a stray AAAA on the apex and the wildcard pointing
  elsewhere showed both sentences under *Name*; restored, all ok.
- **`loam update`**: a walk-only `0.2.9` tag in the VM's repository was
  seen, applied, and the hosts answered after.
- **The hosted `--name` path**, on a second VM: `--name sam --base loam-proof.test`
  with the owner and the time zone asked at the terminal; installed as before,
  no `own_domain` key.

What this does not prove: Let's Encrypt itself on a real domain. The
certificate route is the one every install on a name already uses (one
certificate per host, HTTP-01 / TLS-ALPN-01), and nothing in it depends on
which domain it is.

On an older installation, Loam can omit retired factory capability instructions when assembling a provider’s context. Its runtime-owned copy still reads the current shared reach file on startup. Agents and owners keep editing the original file.
