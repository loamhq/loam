"""Render deployment configuration from the install and app records. bin/gen-deploy
installs the rendered files. bin/check-drift compares the live copies against the
same renderers. See deploy/README.md for formats and procedures.

App aliases inherit the app's exposure policy. Each cookie domain needs its own login
portal and session. An explicitly shared route still enforces its token. A content
host serves only signed content on a separate origin and strips credentials on both
sides of the proxy. Keep secrets in their provisioned files outside the checkout.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import os
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import loam_config as lc

import yaml

# The broker's network name, subnet and port have one home and it is not this
# file. Imported rather than repeated because the network check below names
# `loam-broker` as one of the two an app may join, and a second spelling of it
# here is exactly the two-homes defect the runtime is built against. The
# import is one way: nothing in loam_broker reads this module.
import loam_broker

AGENTS = lc.ROOT
AI_LABS = lc.WORKSPACES
DEPLOY = AGENTS / "deploy"
# The deployment configuration (the domain, `[moved]`, `[[forward]]`): the
# checkout's own `deploy/loam.toml` by default, or the file `deploy.config`
# in /etc/loam/loam.toml names. A box set up by hand keeps its names in a file
# of its own, outside the checkout, so an update never replaces them and the
# checkout stays the release's (docs/config.md).
CONFIG_PATH = (Path(lc.get("deploy.config")).expanduser() if lc.get("deploy.config")
               else DEPLOY / "loam.toml")

ETC = Path("/etc/loam")
PUBLIC_FILE = ETC / "public"
SHARE_DIR = ETC / "share"
CADDYFILE = Path("/etc/caddy/Caddyfile")
DAEMON_JSON = Path("/etc/docker/daemon.json")
AUTHELIA_DIR = ETC / "authelia"
AUTHELIA_CONFIG = AUTHELIA_DIR / "configuration.yml"
# Legacy container compose file and pre-migration backup (removed once the
# native service is proven healthy).
AUTHELIA_COMPOSE = AUTHELIA_DIR / "compose.yaml"
AUTHELIA_CONFIG_BACKUP = AUTHELIA_DIR / ".configuration.yml.container-backup"
AUTHELIA_SECRETS = AUTHELIA_DIR / "secrets.env"
AUTHELIA_FIRST_LOGIN = AUTHELIA_DIR / "first-login.txt"
# Native login services (Authelia + local Unix-socket Redis session store),
# running as their own unprivileged system user so Docker can sleep on a
# claimed box.
AUTHELIA_USER = "loam-authelia"
AUTHELIA_GROUP = "loam-authelia"
AUTHELIA_ROOT = Path("/opt/loam/authelia")
AUTHELIA_VERSIONS = AUTHELIA_ROOT / "versions"
AUTHELIA_BIN = AUTHELIA_ROOT / "current" / "authelia"
AUTHELIA_KEEP_VERSIONS = 2
AUTHELIA_DEFAULT_DATA_DIR = Path("/var/lib/loam-authelia")
AUTHELIA_REDIS_DIR = Path("/var/lib/loam-authelia-redis")
AUTHELIA_REDIS_RUN_DIR = Path("/run/loam-authelia-redis")
AUTHELIA_REDIS_SOCKET = AUTHELIA_REDIS_RUN_DIR / "redis.sock"
AUTHELIA_SERVICE_NAME = "loam-authelia.service"
AUTHELIA_REDIS_SERVICE_NAME = "loam-authelia-redis.service"
AUTHELIA_UNIT = Path("/etc/systemd/system") / AUTHELIA_SERVICE_NAME
AUTHELIA_REDIS_UNIT = Path("/etc/systemd/system") / AUTHELIA_REDIS_SERVICE_NAME
BROWSER_DIR = ETC / "browser"
BROWSER_COMPOSE = BROWSER_DIR / "compose.yaml"
SIGHT_FIREWALL_SCRIPT = BROWSER_DIR / "firewall.sh"
SIGHT_FIREWALL_UNIT = Path("/etc/systemd/system/loam-sight-firewall.service")
BROWSER_PROXY_SOCKET_NAME = "loam-browser-proxy.socket"
BROWSER_PROXY_SERVICE_NAME = "loam-browser-proxy.service"
DOCKER_IDLE_SERVICE_NAME = "loam-docker-idle.service"
DOCKER_IDLE_WATCH_SERVICE_NAME = "loam-docker-idle-watch.service"
DOCKER_IDLE_WATCH_TIMER_NAME = "loam-docker-idle-watch.timer"
BROWSER_PROXY_SOCKET = Path("/etc/systemd/system") / BROWSER_PROXY_SOCKET_NAME
BROWSER_PROXY_UNIT = Path("/etc/systemd/system") / BROWSER_PROXY_SERVICE_NAME
DOCKER_IDLE_UNIT = Path("/etc/systemd/system") / DOCKER_IDLE_SERVICE_NAME
DOCKER_IDLE_WATCH_UNIT = Path("/etc/systemd/system") / DOCKER_IDLE_WATCH_SERVICE_NAME
DOCKER_IDLE_WATCH_TIMER = Path("/etc/systemd/system") / DOCKER_IDLE_WATCH_TIMER_NAME
SUDOERS = Path("/etc/sudoers.d/loam-deploy")
DEPLOY_BIN = AGENTS / "bin" / "deploy"
# Render the login assets beside the portal configuration.
LOGIN_SRC = Path(__file__).resolve().parent.parent / "deploy" / "login"
LOGIN_DIR = ETC / "login"
LOGIN_ASSETS = "/_loam/login"

# Modes for the files gen-deploy writes; anything not named here is 0644.
# sudo refuses a sudoers file that is writable by anyone, so this one is
# not a default. The firewall script is run by systemd, so it is executable.
MODES = {SUDOERS: 0o440, SIGHT_FIREWALL_SCRIPT: 0o755}

# Pinned Authelia binary release, verified by SHA-256 checksum on install and
# upgrade. An upgrade is an edit here, a `gen-deploy`, and a line in the
# receipt; never a floating latest build.
AUTHELIA_VERSION = "4.39.23"
AUTHELIA_BUILDS = {
    "amd64": {
        "url": (f"https://github.com/authelia/authelia/releases/download/"
                f"v{AUTHELIA_VERSION}/authelia-v{AUTHELIA_VERSION}-linux-amd64.tar.gz"),
        "sha256": "d8a7ff7f14b4130495c05ab5c08e5f0adc4f4ae0ae8989aeb57e9338545473c7",
    },
    "arm64": {
        "url": (f"https://github.com/authelia/authelia/releases/download/"
                f"v{AUTHELIA_VERSION}/authelia-v{AUTHELIA_VERSION}-linux-arm64.tar.gz"),
        "sha256": "4779a51ccade132da2744a888ecee2c117f17e1ebb5a3f006851ad2e78005162",
    },
}
# Legacy container images, kept only for migrating/cleaning up pre-service
# installs and rolling back to an older release that still runs Authelia in
# Docker.
AUTHELIA_IMAGE = f"authelia/authelia:{AUTHELIA_VERSION}"
AUTHELIA_REDIS_IMAGE = "redis:7.4.12-alpine"
# Pinned Playwright MCP browser image (Ubuntu Noble + Node 26, unique download
# filenames, clean empty browser_file_upload cancel). Keep deploy/browser-tools.json
# aligned with its advertised tools.
BROWSER_IMAGE = "mcr.microsoft.com/playwright/mcp:v0.0.86"

# Loopback ports the runtime's own containers publish on. Apps choose their
# own in their compose file; the generator refuses a collision.
AUTHELIA_PORT = 9091
# Route server plugins through the loopback gateway.
PLUGIN_GATEWAY_PORT = 8933
# Only the gateway handles token-scoped share requests on an app-shell host.
PLUGIN_DOOR_PORT = 8936
BROWSER_PORT = 8931
# Internal loopback port the loam-browser container listens on behind the
# lazy-wake proxy (loam-browser-proxy.socket owns BROWSER_PORT).
BROWSER_BACKEND_PORT = 8937
BROWSER_URL = f"http://127.0.0.1:{BROWSER_PORT}/mcp"
BROWSER_SERVER_NAME = "browser"   # the MCP server's name in every persona
# Fallback keeps pre-re-exec updaters (<= 0.2.33) from crashing if they lazily
# import this module into a process holding an older loam_config.
BROWSER_OUTPUT = getattr(lc, "BROWSER_OUTPUT", Path("/var/lib/loam/browser"))
# Evict oldest browser-tool outputs once the shared folder exceeds 256 MiB.
BROWSER_OUTPUT_MAX_BYTES = 256 * 1024 * 1024
# The Playwright MCP image runs as `node` (1000:1000) inside its user namespace.
BROWSER_UID = 1000
BROWSER_GID = 1000

# Use a host header the browser server accepts for its loopback MCP endpoint.
BROWSER_ALLOWED_HOSTS = f"127.0.0.1:{BROWSER_BACKEND_PORT},localhost:{BROWSER_BACKEND_PORT}"

# The browser's own Docker network. Caddy lets a request from this subnet
# through a private host's gate: the browser is the personas' sight, and a
# persona cannot hold the owner's passkey. The subnet is the browser's alone
# -- no other container joins it -- so the bypass is exactly one container
# wide. Not a way in: the wall below (sight_firewall_script) is what keeps
# this subnet off everything on the box but Caddy's public 80/443, and it
# is keyed on the subnet, so the two must move together.
SIGHT_NETWORK = "loam-sight"
SIGHT_SUBNET = "172.30.0.0/24"

# The browser needs public assets while rendering pages. Enforce the internal-network
# boundary on resolved addresses, for both forwarded traffic and traffic to the host.
# Allow established replies so the MCP connection remains usable. The container's own
# loopback requires a separate browser-side policy.
SIGHT_INTERNAL_RANGES = (
    ("10.0.0.0/8", "RFC 1918"),
    ("172.16.0.0/12", "RFC 1918; every Docker bridge on this box, and the gateway"),
    ("192.168.0.0/16", "RFC 1918"),
    ("100.64.0.0/10", "shared address space (RFC 6598), never public"),
    ("169.254.0.0/16", "link-local, including the metadata service at 169.254.169.254"),
    ("127.0.0.0/8", "loopback, should it ever be routed"),
)
SIGHT_HOST_TCP_PORTS = (80, 443)   # Caddy at the public address, by name
SIGHT_HOST_UDP_PORTS = (443,)      # HTTP/3, same
SIGHT_WALL_CHAIN = "LOAM-SIGHT"
SIGHT_WALL_HOST_CHAIN = "LOAM-SIGHT-HOST"
SIGHT_WALL_SERVICE = "loam-sight-firewall.service"
_REJECT = "-j REJECT --reject-with icmp-admin-prohibited"

# Previews use an internal listener restricted to the host and broker network. Address
# previews by hostname so root-relative assets resolve normally; the renderer supplies
# the private hostname mapping.
PREVIEW_ADDR = loam_broker.BIND_ADDR
PREVIEW_PORT = 8935
# The host-run app uses a loopback preview listener so it need not connect through an
# external interface.
PREVIEW_LOCAL_ADDR = "127.0.0.1"
PREVIEW_LOCAL_NET = "127.0.0.0/8"
PREVIEW_SUFFIX = "preview.internal"
PREVIEW_LOG = "preview"           # /var/log/caddy/access/preview.log
# Caddy binds PREVIEW_ADDR, which exists only once docker has raised the
# broker's bridge, and a listener that cannot bind fails Caddy's whole
# start. Caddy and docker are not ordered at boot, so the kernel is told to
# allow a bind to an address not (yet) on an interface. Nothing becomes
# reachable by it: a packet for an address the box does not carry is never
# delivered to the socket.
PREVIEW_SYSCTL = Path("/etc/sysctl.d/60-loam-preview.conf")
PREVIEW_SYSCTL_KEY = "net.ipv4.ip_nonlocal_bind"

# The private static host for "local files": a persona writes a file under
# this directory (the commons, writable by every persona, expired after
# seven days like everything else there) and opens it in the browser as
# https://files.<domain>/<name>. The browser image blocks file:// unless
# told otherwise and has no path into this box anyway.
FILES_ROOT = AI_LABS / "commons" / "www"

# Load agent-owned sites from the site registry. Their records carry ownership, expiry
# and explicit publication state.
SITES_DIR = lc.STATE / "sites"

# Authelia needs at least one two-factor rule to offer enrollment. Put it on a
# reserved, unrouted hostname so actual apps keep their configured policy.
SECOND_FACTOR_HOST = "second-factor"

# Installable plugin apps get their own per-plugin subdomain origin
# (`app-<plugin-id>.<domain>`) behind the same Authelia login so Android Chrome
# treats each installed plugin as a distinct origin from Loam (`<domain>`).
# The prefix is reserved across deployment records and agent sites so no site
# or record can collide with a plugin app alias.
APP_ALIAS_PREFIX = "app-"
APP_ALIAS_LOG = "app-aliases"
APP_ALIAS_TLS_PATH = "/internal/app-alias-tls"
# RFC 1035 label ceiling: len("app-") + 59 == 63, no trailing hyphen.
APP_ALIAS_ID_RE = re.compile(r"^[a-z](?:[a-z0-9-]{0,57}[a-z0-9])?$")

SHARE_COOKIE = "loam_share"
SHARE_COOKIE_MAX_AGE = 30 * 24 * 3600   # the deadline matcher bounds it anyway
EXPOSURES = ("private", "shared")
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
# A bare domain (`owner-site.example`) or a hostname under one. Lowercase
# only: Caddy and Authelia both match hosts case-insensitively, but the
# Caddyfile is diffed as text, so one spelling.
DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


class DeployError(Exception):
    """A record or a live file is wrong in a way that must not be rendered."""


# Resolve the install's public edge from its configuration. Preserve support for
# existing deployment records on installs without an edge definition.
EDGE: dict = lc.get("edge") or {}
EDGE_STATE = Path("/var/lib/loam/edge.json")     # root's; loam-await-dns writes it
CLAIM_FILE = ETC / "claim"                       # root-only: the claim's token
CLAIMED_FILE = ETC / "claimed"                   # who claimed the install, and when
CLAIM_PORT = 8934                                # the claim service, loopback
CLAIM_PATH = "/claim"
CLAIM_MARKER = "# UNCLAIMED:"
RELAY_PATH = "/_loam/login-code"
# Relay the signed-in user's passkey operations through the app shell to the login
# service.
PASSKEYS_PATH = "/_loam/passkeys"
# The login's session cookie: the one cookie the passkeys relay forwards.
SESSION_COOKIE = "loam_auth"


def edge_state() -> dict:
    """What loam-await-dns last found ({"dns": "resolved", ...}), or {}."""
    try:
        data = json.loads(read_root_text(EDGE_STATE) or "{}")
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def edge_ready() -> bool:
    """Whether host blocks may be rendered: always on a box without the
    gate; on an install, once its name has been seen resolving here."""
    if not EDGE.get("dns_gate"):
        return True
    state = edge_state()
    return state.get("dns") == "resolved" and state.get("domain") == EDGE.get("domain")


def unclaimed() -> bool:
    """An install whose login has no user yet: nobody has claimed it. Only
    an install with an app at its domain is ever unclaimed."""
    return bool(EDGE.get("app")) and not CLAIMED_FILE.exists()




# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def config() -> dict:
    """The domain and the portal's label. An install's `[edge]` table in
    /etc/loam/loam.toml names its own (`edge.domain`, first release L12);
    without one, deploy/loam.toml does, as it always has."""
    if EDGE.get("domain"):
        data = {"domain": EDGE["domain"], "auth_host": EDGE.get("auth_host", "auth")}
        if "app_aliases" in EDGE:
            data["app_aliases"] = EDGE["app_aliases"]
        where = lc.CONFIG_FILE
    else:
        data = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        where = CONFIG_PATH
    domain = data.get("domain", "")
    if not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", domain):
        raise DeployError(f"{where}: domain {domain!r} is not a bare domain")
    data.setdefault("auth_host", "auth")
    return data


def domain() -> str:
    return config()["domain"]


# A moved hostname redirects the full path and query to its configured destination.
# Keep rendering redirects past the review date until the operator removes the matching
# DNS records.

def moved() -> dict | None:
    """{"from", "until", "hosts"} from deploy/loam.toml's `[moved]`, or None.
    An install's edge has no old names."""
    if EDGE.get("domain") or not CONFIG_PATH.is_file():
        return None
    raw = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("moved")
    if raw is None:
        return None
    where = f"{CONFIG_PATH}: [moved]"
    if not isinstance(raw, dict):
        raise DeployError(f"{where} is a table")
    old, until, hosts = raw.get("from"), raw.get("until"), raw.get("hosts")
    dom = domain()
    if not isinstance(old, str) or not DOMAIN_RE.match(old) or old == dom:
        raise DeployError(f"{where}: from {old!r} is not a bare domain other than {dom}")
    if isinstance(until, dt.datetime):
        until = until.date()
    if not isinstance(until, dt.date):
        raise DeployError(f"{where}: until must be a TOML date (YYYY-MM-DD)")
    if (not isinstance(hosts, list) or not hosts
            or not all(isinstance(h, str) and NAME_RE.match(h) for h in hosts)
            or len(set(hosts)) != len(hosts)):
        raise DeployError(f"{where}: hosts is a list of distinct labels")
    # A label whose old name is the new domain, or a name under it, would
    # redirect a live host to itself.
    for h in hosts:
        if dom == f"{h}.{old}" or dom.endswith(f".{h}.{old}"):
            raise DeployError(f"{where}: {h}.{old} is {dom} or under it")
    return {"from": old, "until": until, "hosts": tuple(hosts)}


def moved_targets(apps: list[App] | None = None) -> list[tuple[str, str]]:
    """(old host, new origin) for every old name, in the table's order."""
    m = moved()
    if not m:
        return []
    apps = records() if apps is None else apps
    dom = domain()
    apex_host = next((a.host for a in apps if a.apex), None)
    return [(f"{h}.{m['from']}", f"https://{dom if h == apex_host else f'{h}.{dom}'}")
            for h in m["hosts"]]


def moved_overdue(today: dt.date | None = None) -> dt.date | None:
    """The `until` date once it has passed, else None."""
    m = moved()
    today = today or dt.date.today()
    return m["until"] if m and today > m["until"] else None


def caddy_moved_block(old: str, new: str, until: dt.date) -> str:
    """One old name: its access log and the redirect, nothing else."""
    return "\n".join([
        f"# MOVED: {old} is now {new.removeprefix('https://')}. No gate: this block",
        f"# serves only the redirect. Remove after {until.isoformat()} ([moved] in deploy/loam.toml).",
        f"{old} {{",
        access_log_line(old),
        f"\tredir {new}{{uri}} 308",
        "}",
    ]) + "\n"


# Preserve registered callback URLs that cannot be updated through an API. Redirect
# only the configured hosts and paths.

def forwards() -> list[dict]:
    """[{"host", "paths", "to", "why"}] from deploy/loam.toml's
    `[[forward]]`, or [] (an install's edge has none)."""
    if EDGE.get("domain") or not CONFIG_PATH.is_file():
        return []
    raw = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("forward")
    if raw is None:
        return []
    where = f"{CONFIG_PATH}: [[forward]]"
    if not isinstance(raw, list):
        raise DeployError(f"{where} is an array of tables")
    dom, out, seen = domain(), [], set()
    for f in raw:
        host, paths = (f or {}).get("host"), (f or {}).get("paths")
        to, why = f.get("to", dom), f.get("why")
        if not isinstance(host, str) or not DOMAIN_RE.match(host) or host in seen:
            raise DeployError(f"{where}: host {host!r} is a distinct hostname")
        if host == dom or host.endswith("." + dom):
            raise DeployError(f"{where}: {host} is under {dom}, which serves itself")
        if (not isinstance(paths, list) or not paths or not all(
                isinstance(p, str) and re.fullmatch(r"/[A-Za-z0-9._~/-]*\*?", p)
                for p in paths)):
            raise DeployError(f"{where}: {host}: paths is a list like [\"/a/b/*\"]")
        if not isinstance(to, str) or not DOMAIN_RE.match(to):
            raise DeployError(f"{where}: {host}: to {to!r} is not a hostname")
        if not isinstance(why, str) or not why.strip():
            raise DeployError(f"{where}: {host}: why says what still calls it")
        seen.add(host)
        out.append({"host": host, "paths": tuple(paths), "to": to, "why": why.strip()})
    return out


def forward_hosts() -> set[str]:
    """Every `[[forward]]` host, rendered on its own or inside `[moved]`."""
    return {f["host"] for f in forwards()}


def caddy_forward_block(f: dict) -> str:
    """One old host kept for some paths: those redirect, the rest 404."""
    return "\n".join([
        f"# FORWARD: {f['host']} {' '.join(f['paths'])} to {f['to']}. No gate: this",
        f"# block serves only the redirect ([[forward]] in deploy/loam.toml). {f['why']}",
        f"{f['host']} {{",
        access_log_line(f["host"]),
        f"\t@forward path {' '.join(f['paths'])}",
        f"\tredir @forward https://{f['to']}{{uri}} 308",
        "\trespond 404",
        "}",
    ]) + "\n"


# A standalone landing host serves an explicitly configured directory. Require the
# owner's approval in its record before generating an ungated public host.
# Optional `routes` entries proxy named paths (e.g. a form endpoint) to loopback
# handlers on this box while everything else stays served from `root`.

LANDING_ROUTE_PATH_RE = re.compile(r"^/[A-Za-z0-9._~/-]*\*?$")


def _landing_reserved_ports() -> dict[int, str]:
    return {
        AUTHELIA_PORT: "authelia",
        PLUGIN_GATEWAY_PORT: "the plugin gateway",
        PLUGIN_DOOR_PORT: "the plugin share door",
        BROWSER_PORT: "browser",
        BROWSER_BACKEND_PORT: "browser-backend",
        PREVIEW_PORT: "the preview listener",
        loam_broker.PORT: "the session broker",
        CLAIM_PORT: "the claim service",
    }


def _landing_routes(where: str, host: str, raw) -> tuple[dict, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise DeployError(f"{where}: {host}: routes must be an array of {{path, port}} tables")
    reserved = _landing_reserved_ports()
    seen: set[str] = set()
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            raise DeployError(f"{where}: {host}: each route must be a {{path, port}} table")
        if set(item) != {"path", "port"}:
            raise DeployError(f"{where}: {host}: each route has only path and port")
        path, port = item["path"], item["port"]
        if (not isinstance(path, str) or path == "/" or "//" in path
                or ".." in path.split("/") or not LANDING_ROUTE_PATH_RE.fullmatch(path)):
            raise DeployError(f"{where}: {host}: route path {path!r} must be a non-root "
                              f"path like \"/wait-list\" or \"/api/*\"")
        if path in seen:
            raise DeployError(f"{where}: {host}: duplicate route path {path!r}")
        if not isinstance(port, int) or isinstance(port, bool) or port not in SITE_PORTS:
            raise DeployError(f"{where}: {host}: route {path}: port {port!r} is not a port 1024-65535")
        if port in reserved:
            raise DeployError(f"{where}: {host}: route {path}: port {port} is {reserved[port]}'s")
        seen.add(path)
        out.append({"path": path, "port": port})
    return tuple(out)


def landings() -> list[dict]:
    """[{"host", "root", "public", "routes"}] from deploy/loam.toml's
    `[[landing]]`, or []."""
    if EDGE.get("domain") or not CONFIG_PATH.is_file():
        return []
    raw = tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("landing")
    if raw is None:
        return []
    where = f"{CONFIG_PATH}: [[landing]]"
    if not isinstance(raw, list):
        raise DeployError(f"{where} is an array of tables")
    dom = domain()
    m = moved()
    taken = {f"{h}.{m['from']}": "[moved]" for h in m["hosts"]} if m else {}
    taken |= {h: "[[forward]]" for h in forward_hosts()}
    out: list[dict] = []
    for e in raw:
        e = e if isinstance(e, dict) else {}
        host, root, public = e.get("host"), e.get("root"), e.get("public")
        if set(e) - {"host", "root", "public", "routes"}:
            raise DeployError(f"{where}: {host}: only host, root, public and routes")
        if not isinstance(host, str) or not DOMAIN_RE.match(host):
            raise DeployError(f"{where}: host {host!r} is not a hostname")
        if host == dom or host.endswith("." + dom):
            raise DeployError(f"{where}: {host} is under {dom}; a site or a record serves it")
        if host in taken:
            raise DeployError(f"{where}: {host} is already {taken[host]}'s")
        if (not isinstance(root, str) or not SITE_ROOT_RE.match(root)
                or ".." in root.split("/") or root == "/"):
            raise DeployError(f"{where}: {host}: root {root!r} must be an absolute "
                              f"path of letters, digits and ._/@+- only")
        if not isinstance(public, str) or not public.strip():
            raise DeployError(f"{where}: {host}: public is {lc.OWNER_NAME}'s yes quoted; "
                              f"without one the host is not served")
        routes = _landing_routes(where, host, e.get("routes"))
        taken[host] = "[[landing]]"
        out.append({"host": host, "root": root.rstrip("/"),
                    "public": " ".join(public.split()), "routes": routes})
    return out


def caddy_landing_block(e: dict) -> str:
    """One public static folder on its own name: no gate, no listing, with
    optional loopback proxy routes ahead of the static file server."""
    host = e["host"]
    routes = e.get("routes") or ()
    lines = [
        f"# PUBLIC: {lc.OWNER_NAME}'s yes in [[landing]] (deploy/loam.toml): {e['public']}. No gate.",
        f"{host} {{",
        access_log_line(host),
    ]
    if routes:
        for r in routes:
            lines.extend([
                f"\thandle {r['path']} {{",
                f"\t\treverse_proxy 127.0.0.1:{r['port']} {{",
                "\t\t\theader_up X-Real-IP {remote_host}",
                "\t\t}",
                "\t}",
            ])
        lines.extend([
            "\thandle {",
            f"\t\troot * {e['root']}",
            "\t\tfile_server {",
            f"\t\t\thide {' '.join(SITE_HIDE)}",
            "\t\t}",
            "\t}",
        ])
    else:
        lines.extend([
            f"\troot * {e['root']}",
            "\tfile_server {",
            f"\t\thide {' '.join(SITE_HIDE)}",
            "\t}",
        ])
    lines.append("}")
    return "\n".join(lines) + "\n"


def read_root_text(path: Path) -> str | None:
    """A file that may be root-only. Direct when possible, `sudo -n cat`
    otherwise, None when absent either way."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except PermissionError:
        pass
    run = subprocess.run(["sudo", "-n", "cat", str(path)],
                         capture_output=True, text=True, check=False)
    if run.returncode != 0:
        if "No such file" in run.stderr:
            return None
        raise DeployError(f"cannot read {path}: {run.stderr.strip()}")
    return run.stdout


def public_names() -> set[str]:
    """The operator file: one app name per line, `#` comments. Absent means
    nothing is public, which is also what an empty file means."""
    text = read_root_text(PUBLIC_FILE)
    if text is None:
        return set()
    names = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            names.add(line)
    return names


def share_token(name: str) -> str | None:
    text = read_root_text(SHARE_DIR / f"{name}.token")
    token = (text or "").strip()
    return token or None


@dataclass
class App:
    name: str
    exposure: str
    host: str
    policy: str                       # Authelia policy for the host
    port: int | None                  # loopback publish, from compose.yaml
    static_root: Path | None          # a directory instead of a container
    share_expires: dt.date | None     # from the record; the token is elsewhere
    compose: Path | None
    checkout: Path | None             # the repo bin/deploy builds from
    hide: tuple[str, ...] = ()        # static host: names file_server pretends are absent
    # {container name: the Docker networks that service joins}, from the
    # compose file, resolved to real names. Empty for a static host, which
    # has no container. Read by check-drift against the running box.
    containers: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Hostnames on a domain of the app's own: cookie domain -> hosts under
    # it, from `[domains."<domain>"] hosts = [...]`. Each renders as one
    # more host block on the same upstream, gated the same way.
    domains: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # (method, path) pairs that pass the login, from `[[bypass]]`. Each is
    # one exact request; see _bypasses.
    bypass: tuple[tuple[str, str], ...] = ()
    # The label of the app's content host, from `content_host`; see
    # caddy_content_block. None for an app without one.
    content_host: str | None = None
    record: dict = field(default_factory=dict)
    # Identify a site by the agent recorded as its owner. Site records have a separate
    # lifecycle from deployed apps.
    site_owner: str | None = None
    site_expires: dt.date | None = None
    site_public: str | None = None
    site_hidden: bool = False
    # App-shell hosts receive the shell's relay routes and origin settings.
    app_shell: bool = False
    # The edge app or a record with apex enabled serves the install domain itself.
    apex: bool = False
    context: str | None = None
    # Service records run the app under systemd from a release directory.
    service: bool = False

    @property
    def unit(self) -> str | None:
        """The systemd instance a service app runs as, else None."""
        return f"{SERVICE_UNIT_PREFIX}{self.name}.service" if self.service else None

    @property
    def fqdn(self) -> str:
        return domain() if self.apex else f"{self.host}.{domain()}"

    @property
    def content_fqdn(self) -> str | None:
        return f"{self.content_host}.{domain()}" if self.content_host else None

    @property
    def extra_hosts(self) -> list[str]:
        """Every hostname from `domains`, in record order."""
        return [h for hosts in self.domains.values() for h in hosts]

    @property
    def hostnames(self) -> list[str]:
        """The app's own host under the runtime's domain, then the extras."""
        return [self.fqdn, *self.extra_hosts]

    @property
    def backend(self) -> str:
        if self.static_root is not None:
            lines = [f"root * {self.static_root}",
                     "file_server browse" + (" {" if self.hide else "")]
            if self.hide:
                # A bare name (no slash) hides every entry of that name at
                # any depth; a name with a slash is a path under the root.
                lines += [f"\thide {' '.join(self.hide)}", "}"]
            return "\n\t\t".join(lines)
        return f"reverse_proxy 127.0.0.1:{self.port}"

    def share_active(self, today: dt.date) -> tuple[str, dt.date] | None:
        """(token, expires) when the record says shared, the date has not
        passed, and a token has been minted. Otherwise None, and the host is
        rendered private -- an expired or unminted share is not a hole."""
        if self.exposure != "shared" or self.share_expires is None:
            return None
        if self.share_expires < today:
            return None
        token = share_token(self.name)
        if not token:
            return None
        return token, self.share_expires


# Compose keys that hand a container the box. bin/deploy runs an app's
# compose file as root on a project's say-so, so the file is checked here,
# by the generator and by check-drift, before anything is started.
FORBIDDEN_SERVICE_KEYS = ("privileged", "cap_add", "devices", "sysctls",
                          "userns_mode", "cgroup", "ipc")

# Give every app service the same log driver and rotation settings so its request logs
# have bounded retention.
APP_LOGGING = {"driver": "journald", "options": {"tag": "{{.Name}}"}}

# The runtime's own container (the persona browser), plus legacy login
# container names kept for migration cleanup and drift detection.
AUTHELIA_PROJECT = "loam-authelia"
AUTHELIA_REDIS = f"{AUTHELIA_PROJECT}-redis"
BROWSER_PROJECT = "loam-browser"

# The runtime's own containers and the network each belongs on. Read with the
# app records below to answer one question of the running box: is anything on
# a network it has no record for? The login now runs as a native system service,
# leaving only the persona browser in Docker.
RUNTIME_CONTAINER_NETWORKS = {
    BROWSER_PROJECT: (SIGHT_NETWORK,),
}

# The networks the runtime owns and hands out. A container on one of these
# without a record saying so is the finding this pair exists for.
RUNTIME_NETWORKS = (SIGHT_NETWORK, loam_broker.NETWORK)


def _compose_networks(compose_path: Path, name: str, doc: dict) -> dict[str, tuple[str, ...]]:
    """Resolve each Compose network alias to its actual Docker network name before
    validating it. Permit only the project's default network and the broker network.
    Check even unused declarations because compose up can create or look them up.
    """
    project = str(doc.get("name") or name)
    own_default = f"{project}_default"
    allowed = (own_default, loam_broker.NETWORK)
    declared = doc.get("networks") or {}
    if not isinstance(declared, dict):
        raise DeployError(f"{compose_path}: top-level `networks` is a table of "
                          f"<key>: <definition> entries")

    def real(alias: str) -> str:
        spec = declared.get(alias) or {}
        if not isinstance(spec, dict):
            spec = {}
        if spec.get("name"):
            return str(spec["name"])
        if spec.get("external"):
            return str(alias)       # external and unnamed: the key is the name
        return f"{project}_{alias}"

    def refuse(where: str, alias: str, net: str) -> None:
        raise DeployError(
            f"{compose_path}: {where} joins network {net!r}"
            + (f" (`{alias}`)" if net != alias else "")
            + f". An app joins {own_default} — its own `default`, which is the "
            f"proxy's route to it — and {loam_broker.NETWORK}, and nothing "
            f"else. {SIGHT_NETWORK} is the personas' browser's, and Caddy lets "
            f"that subnet past a private host's login; a second container on "
            f"it widens the one bypass this box has.")

    containers: dict[str, tuple[str, ...]] = {}
    for svc_name, svc in (doc.get("services") or {}).items():
        aliases = svc.get("networks")
        if aliases is None:
            joins = [("default", own_default)]   # no `networks:` is the default
        elif isinstance(aliases, (list, dict)):
            joins = [(str(a), real(str(a))) for a in aliases]
        else:
            raise DeployError(f"{compose_path}: service {svc_name} has "
                              f"`networks: {aliases!r}`; it is a list of keys")
        for alias, net in joins:
            if net not in allowed:
                refuse(f"service {svc_name}", alias, net)
        container = str(svc.get("container_name") or f"{project}-{svc_name}-1")
        containers[container] = tuple(dict.fromkeys(net for _, net in joins))
    for alias in declared:
        net = real(str(alias))
        if net not in allowed:
            refuse(f"`networks.{alias}`", str(alias), net)
    return containers


def _compose_doc(compose_path: Path) -> dict:
    """The compose file, parsed once and handed to both checks below. Read in
    one place because a file parsed twice is a file that can be edited between
    the two reads."""
    doc = yaml.safe_load(compose_path.read_text(encoding="utf-8")) or {}
    if not (doc.get("services") or {}):
        raise DeployError(f"{compose_path}: no services")
    return doc


def _loopback_port(compose_path: Path, name: str, doc: dict) -> int:
    """The one loopback publish an app's compose file declares, refusing
    anything that would leave the box, mount a home directory, or give the
    container more than a container gets."""
    services = doc.get("services") or {}
    ports: list[int] = []
    for svc_name, svc in services.items():
        if svc.get("logging") != APP_LOGGING:
            raise DeployError(
                f"{compose_path}: service {svc_name} has logging "
                f"{svc.get('logging')!r}; every app service carries exactly "
                f"{APP_LOGGING!r} (lib/loam_deploy.APP_LOGGING), so its stdout "
                f"outlives a redeploy")
        for key in FORBIDDEN_SERVICE_KEYS:
            if svc.get(key):
                raise DeployError(
                    f"{compose_path}: service {svc_name} sets {key!r}. An app "
                    f"gets a container and nothing of the box")
        for key in ("network_mode", "pid"):
            if str(svc.get(key, "")).startswith(("host", "container:")):
                raise DeployError(
                    f"{compose_path}: service {svc_name} sets {key}: "
                    f"{svc[key]!r}; an app stays in its own namespaces")
        for entry in svc.get("ports") or []:
            if isinstance(entry, dict):
                host_ip, published = entry.get("host_ip"), str(entry.get("published", ""))
            else:
                parts = str(entry).split(":")
                if len(parts) != 3:
                    raise DeployError(
                        f"{compose_path}: service {svc_name} publishes {entry!r}; "
                        f"the form is 127.0.0.1:<port>:<port>, address included")
                host_ip, published = parts[0], parts[1]
            if host_ip != "127.0.0.1":
                raise DeployError(
                    f"{compose_path}: service {svc_name} publishes on "
                    f"{host_ip or '0.0.0.0'}; only 127.0.0.1 leaves the proxy "
                    f"as the box's one listener")
            ports.append(int(published.split("/")[0]))
        for vol in svc.get("volumes") or []:
            src = vol.get("source", "") if isinstance(vol, dict) else str(vol).split(":")[0]
            typ = vol.get("type", "") if isinstance(vol, dict) else ""
            if typ == "bind" or src.startswith(("/", ".", "~")):
                raise DeployError(
                    f"{compose_path}: service {svc_name} bind-mounts {src!r}. "
                    f"App data is a named volume, never a path on the box "
                    f"(and never the Docker socket)")
    if len(ports) != 1:
        raise DeployError(f"{compose_path}: {len(ports)} loopback publishes for "
                          f"{name}; the proxy needs exactly one")
    return ports[0]


# A service app runs an immutable release under a per-app systemd unit. Keep releases
# and the current link separate from the canonical checkout so an update can switch or
# roll back the running version.

SERVICE_UNIT_PREFIX = "loam-app@"
SERVICE_UNIT = Path("/etc/systemd/system/loam-app@.service")
# Put releases where the unprivileged service user can traverse their parent
# directories.
SERVICE_RELEASES = Path("/var/lib/loam-releases")
SERVICE_ENV_DIR = Path("/run/loam/app")
SERVICE_STATE = Path("/var/lib/loam-app")      # StateDirectory=loam-app/<app>
SERVICE_NODE = "/usr/bin/node"
# Root's Python bytecode, outside the checkout (bin/loam-install's too).
ROOT_PYCACHE = "/var/cache/loam/pycache"
# The listener's address. Caddy is the box's one public listener; the app
# answers it on loopback only.
SERVICE_HOST = "127.0.0.1"
SERVICE_PORTS = range(1024, 65536)


def _service_port(path: Path, raw) -> int:
    """The `[service]` table's one key: the loopback port the app listens on."""
    if not isinstance(raw, dict) or set(raw) != {"port"}:
        raise DeployError(f"{path}: [service] holds `port = <loopback port>` and "
                          f"nothing else; how it runs is lib/loam_deploy's "
                          f"service_unit, the same for every record")
    port = raw["port"]
    if not isinstance(port, int) or isinstance(port, bool) or port not in SERVICE_PORTS:
        raise DeployError(f"{path}: [service] port {port!r} is not a port of "
                          f"{SERVICE_PORTS.start}-{SERVICE_PORTS.stop - 1}")
    return port


def service_unit() -> str:
    """`loam-app@.service`: one template, an instance per `[service]` record.
    Everything that differs between instances is the record's, read by
    `bin/deploy <app> env` when the instance starts."""
    deploy = f"{lc.ROOT}/bin/deploy"
    return f"""\
# GENERATED by bin/gen-deploy (lib/loam_deploy.service_unit). Do not edit.
#
# Loam's own app, one instance per deployment record with a [service]
# table: loam-app@<app>.service. Started, restarted and rolled back by
# `sudo bin/deploy <app> up <commit>`, which unpacks that commit's app into
# {SERVICE_RELEASES}/<app>/releases/<sha>/ and points `current` at it; this unit
# runs whatever `current` names. deploy/README.md, "Loam's own app".
[Unit]
Description=Loam's app: %i
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
# The environment, the broker's token and any vendor key among it, written
# as root to {SERVICE_ENV_DIR}/%i.env (memory, root-only) before every start,
# and read by systemd for the process below. Never on disk. Optional (`-`):
# systemd reads it before ExecStartPre too, when a fresh boot has none yet,
# and reads it again for ExecStart, after ExecStartPre has written it
# (caused 2026-11-16: without the `-` the first start failed on it).
ExecStartPre=+/usr/bin/env PYTHONPYCACHEPREFIX={ROOT_PYCACHE} /usr/bin/python3 {deploy} %i env
EnvironmentFile=-{SERVICE_ENV_DIR}/%i.env
WorkingDirectory={SERVICE_RELEASES}/%i/current
ExecStart={SERVICE_NODE} src/server.js
Restart=always
RestartSec=2s
TimeoutStopSec=15s
# Its own lines in the journal under the app's name: `journalctl -t %i`,
# `bin/logs app %i`.
SyslogIdentifier=%i
# No memory ceiling (2026-11-16), and the core's OOM score, as the broker.
OOMScoreAdjust={lc.CORE_OOM_SCORE_ADJ}
# The wall. A uid of its own and nothing of the box: its state directory is
# the one place it writes (speech audio, page previews), and /home is not
# there at all.
DynamicUser=yes
StateDirectory=loam-app/%i
Environment=HOME={SERVICE_STATE}/%i
UMask=0077
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
LockPersonality=yes
CapabilityBoundingSet=
AmbientCapabilities=
NoNewPrivileges=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
SystemCallArchitectures=native

[Install]
WantedBy=multi-user.target
"""


def login_findings() -> list[tuple[str, str]]:
    """Report drift in the native login services: pinned binary, system user,
    Redis binary, active/enabled state on a claimed box, secret/data permissions,
    or leftover Docker login containers/compose files. Never wakes Docker."""
    import pwd  # noqa: PLC0415
    out: list[tuple[str, str]] = []
    if not AUTHELIA_BIN.exists():
        out.append(("authelia binary",
                    f"{AUTHELIA_BIN} is missing; `sudo {lc.ROOT}/bin/gen-deploy` installs "
                    f"Authelia {AUTHELIA_VERSION}"))
    else:
        live_ver = authelia_live_version()
        said_ver = authelia_version_of(AUTHELIA_BIN)
        if live_ver != AUTHELIA_VERSION or said_ver != AUTHELIA_VERSION:
            out.append(("authelia binary",
                        f"{AUTHELIA_BIN} points at {live_ver or 'unknown'} and says "
                        f"{said_ver or 'nothing'}; this release pins {AUTHELIA_VERSION}. "
                        f"`sudo {lc.ROOT}/bin/gen-deploy` puts the pin in place"))
    try:
        pw = pwd.getpwnam(AUTHELIA_USER)
    except KeyError:
        pw = None
        out.append(("authelia user",
                    f"system user {AUTHELIA_USER!r} is missing; `sudo {lc.ROOT}/bin/gen-deploy` creates it"))
    redis_bin = Path(redis_server_bin())
    if not redis_bin.is_file():
        out.append(("authelia redis binary",
                    f"{redis_bin} is missing (neither redis-server nor valkey-server is installed); "
                    f"`sudo {lc.ROOT}/bin/gen-deploy` installs it"))
    if AUTHELIA_SECRETS.exists():
        try:
            st = os.stat(AUTHELIA_SECRETS)
            if st.st_uid != 0 or (st.st_mode & 0o777) != 0o600:
                out.append(("authelia secrets",
                            f"{AUTHELIA_SECRETS} is uid {st.st_uid} mode {st.st_mode & 0o777:04o}; "
                            f"must be root 0600"))
        except OSError:
            pass
    data_dir = authelia_data_dir()
    if data_dir.exists() and pw is not None:
        try:
            st = os.stat(data_dir)
            if st.st_uid != pw.pw_uid or st.st_gid != pw.pw_gid or (st.st_mode & 0o077):
                out.append(("authelia data dir",
                            f"{data_dir} is {st.st_uid}:{st.st_gid} mode {st.st_mode & 0o777:04o}; "
                            f"expected {AUTHELIA_USER}:{AUTHELIA_GROUP} 0700"))
        except OSError:
            pass
    if not unclaimed() and AUTHELIA_SECRETS.exists():
        for unit in (AUTHELIA_REDIS_SERVICE_NAME, AUTHELIA_SERVICE_NAME):
            active = _sudo(["systemctl", "is-active", unit]).stdout.strip() or "unknown"
            if active != "active":
                out.append((unit, f"{unit} is {active}; `sudo {lc.ROOT}/bin/gen-deploy` starts it"))
            enabled = _sudo(["systemctl", "is-enabled", unit]).stdout.strip() or "unknown"
            if enabled != "enabled":
                out.append((unit, f"{unit} is {enabled}, not enabled; `sudo {lc.ROOT}/bin/gen-deploy` enables it"))
        if AUTHELIA_COMPOSE.exists():
            out.append(("authelia legacy compose",
                        f"{AUTHELIA_COMPOSE} still exists; the login runs as {AUTHELIA_SERVICE_NAME} now. "
                        f"`sudo {lc.ROOT}/bin/gen-deploy` finishes migration and removes it"))
        if docker_active():
            for cname in (AUTHELIA_PROJECT, AUTHELIA_REDIS):
                res = _sudo(["docker", "ps", "-q", "--filter", f"name=^{cname}$"])
                if res.returncode == 0 and res.stdout.strip():
                    out.append((cname, f"legacy container {cname} is running beside {AUTHELIA_SERVICE_NAME}; "
                                       f"`sudo {lc.ROOT}/bin/gen-deploy` moves the login out of Docker"))
    return out


def service_apps(apps: list[App] | None = None) -> list[App]:
    return [a for a in (records() if apps is None else apps) if a.service]


def service_findings(apps: list[App] | None = None) -> list[tuple[str, str]]:
    """Report service apps whose expected unit is inactive or whose old container still owns
    the app name.
    """
    out = []
    docker_up = docker_active()
    for app in service_apps(apps):
        res = _sudo(["systemctl", "is-active", app.unit])
        state = res.stdout.strip() or "unknown"
        if state != "active":
            out.append((app.name, f"{app.unit} is {state}; "
                                  f"`sudo bin/deploy {app.name} up <commit>` starts it"))
        if docker_up:
            res = _sudo(["docker", "ps", "-q", "--filter", f"name=^{app.name}$"])
            if res.returncode == 0 and res.stdout.strip():
                out.append((app.name, f"a container named {app.name} is running beside "
                                      f"{app.unit}; the app runs from its unit now"))
    return out


def records() -> list[App]:
    """Every `deploy/<app>/deploy.toml`, sorted by name. Refuses to return
    anything it could not render safely."""
    apps: list[App] = []
    seen_hosts: dict[str, str] = {}
    seen_ports: dict[int, str] = {
        AUTHELIA_PORT: "authelia",
        BROWSER_PORT: "browser",
        BROWSER_BACKEND_PORT: "browser-backend",
    }
    if not DEPLOY.is_dir():
        return apps
    served = EDGE.get("apps")
    for path in sorted(DEPLOY.glob("*/deploy.toml")):
        name = path.parent.name
        if not NAME_RE.match(name):
            raise DeployError(f"{path}: {name!r} is not a valid app name")
        if name.startswith(APP_ALIAS_PREFIX):
            raise DeployError(f"{path}: {name!r} uses the {APP_ALIAS_PREFIX!r} prefix, "
                              f"reserved for installable plugin app aliases")
        if isinstance(served, list) and name not in served:
            continue   # an install serves the records its edge names, no others
        rec = tomllib.loads(path.read_text(encoding="utf-8"))
        exposure = rec.get("exposure")
        if exposure not in EXPOSURES:
            raise DeployError(
                f"{path}: exposure is {exposure!r}; it is one of "
                f"{' | '.join(EXPOSURES)} and there is no third value")
        host = rec.get("host", name)
        if not NAME_RE.match(host):
            raise DeployError(f"{path}: host {host!r} is not a valid label")
        if host == SECOND_FACTOR_HOST:
            raise DeployError(f"{path}: host {host!r} is reserved for the "
                              f"two_factor rule that unlocks passkey enrolment")
        if host.startswith(APP_ALIAS_PREFIX):
            raise DeployError(f"{path}: host {host!r} uses the {APP_ALIAS_PREFIX!r} prefix, "
                              f"reserved for installable plugin app aliases")
        policy = rec.get("policy", "one_factor")
        if policy not in ("one_factor", "two_factor"):
            raise DeployError(f"{path}: policy {policy!r}")
        static_root = rec.get("static_root")
        if isinstance(static_root, str):
            static_root = lc.expand(static_root)
        compose = path.parent / "compose.yaml"
        port = None
        containers: dict[str, tuple[str, ...]] = {}
        hide = rec.get("hide", [])
        if "service" in rec and (static_root is not None or compose.is_file()):
            raise DeployError(f"{path}: [service] is a kind of app of its own; a "
                              f"record has a static_root, a compose.yaml or a "
                              f"[service], never two")
        if static_root is not None:
            static_root = Path(static_root)
            if not static_root.is_absolute():
                raise DeployError(f"{path}: static_root must be absolute")
            if (not isinstance(hide, list)
                    or not all(isinstance(h, str) and h and not h.isspace()
                               and not any(c in h for c in " \t\"{}") for h in hide)):
                raise DeployError(f"{path}: hide must be a list of names or "
                                  f"paths without spaces, braces or quotes")
        elif hide:
            raise DeployError(f"{path}: hide is for a static_root host only")
        elif "service" in rec:
            port = _service_port(path, rec["service"])
        elif compose.is_file():
            doc = _compose_doc(compose)
            port = _loopback_port(compose, name, doc)
            containers = _compose_networks(compose, name, doc)
        else:
            raise DeployError(f"{path}: neither compose.yaml, [service] nor static_root")
        share = rec.get("share") or {}
        expires = share.get("expires")
        if expires is not None and not isinstance(expires, dt.date):
            raise DeployError(f"{path}: share.expires must be a TOML date (YYYY-MM-DD)")
        if isinstance(expires, dt.datetime):
            expires = expires.date()
        if exposure == "shared" and expires is None:
            raise DeployError(f"{path}: shared without share.expires")
        if host in seen_hosts:
            raise DeployError(f"{path}: host {host!r} already used by {seen_hosts[host]}")
        if port is not None and port in seen_ports:
            raise DeployError(f"{path}: port {port} already used by {seen_ports[port]}")
        seen_hosts[host] = name
        if port is not None:
            seen_ports[port] = name
        domains = _extra_domains(path, rec.get("domains"), seen_hosts, name)
        bypass = _bypasses(path, rec.get("bypass"))
        app_shell = rec.get("app_shell", False)
        if not isinstance(app_shell, bool):
            raise DeployError(f"{path}: app_shell is true or false")
        if app_shell and port is None:
            raise DeployError(f"{path}: app_shell is for the app's own container, "
                              f"not a static host")
        content_host = rec.get("content_host")
        if content_host is not None:
            if not isinstance(content_host, str) or not NAME_RE.match(content_host):
                raise DeployError(f"{path}: content_host {content_host!r} is not a valid label")
            if port is None:
                raise DeployError(f"{path}: content_host is for an app with a "
                                  f"container; a static host has nothing to dispatch on it")
            if content_host == SECOND_FACTOR_HOST:
                raise DeployError(f"{path}: content_host {content_host!r} is reserved")
            if content_host.startswith(APP_ALIAS_PREFIX):
                raise DeployError(f"{path}: content_host {content_host!r} uses the "
                                  f"{APP_ALIAS_PREFIX!r} prefix, reserved for installable "
                                  f"plugin app aliases")
            if content_host in seen_hosts:
                raise DeployError(f"{path}: content_host {content_host!r} already "
                                  f"used by {seen_hosts[content_host]}")
            seen_hosts[content_host] = name
        if _lands_by_pull_request(name):
            raise DeployError(
                f"{path}: {name} lands by pull request on a repository Loam does "
                f"not own, and its owners deploy it their own way; it has no "
                f"deploy lane here")
        # Prefer the app record's build source, then the registered project checkout. Static
        # hosts do not need a checkout.
        rec_apex = rec.get("apex", False)
        if not isinstance(rec_apex, bool):
            raise DeployError(f"{path}: apex is true or false")
        apex = (EDGE["app"] == name) if EDGE.get("app") else rec_apex
        # Use the edge app_context for the edge app, otherwise the record's context.
        context = ((EDGE.get("app_context") if apex and EDGE.get("app") else None)
                   or rec.get("context"))
        checkout = (EDGE.get("app_checkout") if apex else None) or rec.get("checkout")
        if checkout is not None:
            checkout = Path(lc.expand(checkout))
            if not checkout.is_absolute():
                raise DeployError(f"{path}: checkout must be absolute")
        elif port is not None:
            checkout = _registered_checkout(name)
        if context is not None and (not isinstance(context, str)
                                    or not re.fullmatch(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*", context)
                                    or ".." in context.split("/")):
            raise DeployError(f"{path}: the app's context {context!r} (the record's "
                              f"`context`, or edge.app_context in {lc.CONFIG_FILE}) "
                              f"is not a relative folder of the checkout")
        apps.append(App(name=name, exposure=exposure, host=host, policy=policy,
                        port=port, static_root=static_root, share_expires=expires,
                        compose=compose if compose.is_file() else None,
                        checkout=checkout, hide=tuple(hide), domains=domains,
                        containers=containers, bypass=bypass,
                        content_host=content_host, record=rec,
                        app_shell=app_shell, apex=apex, context=context,
                        service="service" in rec))
    at_apex = [a.name for a in apps if a.apex]
    if len(at_apex) > 1:
        raise DeployError(f"{DEPLOY}: {' and '.join(at_apex)} both say apex = true; "
                          f"one record is served at {domain()} itself")
    return apps


def frame_ancestors(apps: list[App] | None = None) -> tuple[str, ...]:
    """Return the origins allowed to frame an agent site, including the site itself and the
    install's app shells.
    """
    apps = records() if apps is None else apps
    return tuple(sorted(f"https://{a.fqdn}" for a in apps if a.app_shell))


def frame_header(origins: tuple[str, ...]) -> str:
    """The one header line a static site's block carries: framing by the
    site itself and by the page's origins, by nobody else. Caddy is the
    whole server of a static site and sends no other CSP, so this policy is
    the only one and restricts nothing but framing. A site that proxies to a
    port is left to its own container's headers, because a second CSP from
    here would override a container's own X-Frame-Options in every modern
    browser (frame-ancestors wins over it), which widens what it asked for."""
    value = " ".join(["frame-ancestors 'self'", *origins])
    return f'\theader Content-Security-Policy "{value}"'


# A site's static root goes into the Caddyfile as one token; nothing in it
# may need quoting, and the file server hides these at any depth.
SITE_ROOT_RE = re.compile(r"^/[A-Za-z0-9._/@+-]*$")
SITE_HIDE = (".git", ".env")
SITE_PORTS = range(1024, 65536)


def sites(apps: list[App] | None = None) -> list[App]:
    """Read state/sites/<name>.toml as Apps sorted by name. A private static site can
    use a record like this::

        owner = "agent-a"
        root = "/srv/example"

    A proxied site specifies a loopback port instead of a root. An optional expires
    date is in UTC. An optional ``hidden = true`` omits the site from Loam's Apps
    list and Apps preview listener while keeping its HTTPS host block. Public access
    requires a record carrying the owner's quoted approval. Refuse the whole render
    if a site conflicts with a reserved name, another site or a deployment.
    """
    apps = records() if apps is None else apps
    out: list[App] = []
    if not SITES_DIR.is_dir():
        return out
    cfg = config()
    # A record's name too, not only its host: the operator's public file
    # names records, and a site must never answer to a name in it.
    taken = {a.name: a.name for a in apps} | {a.host: a.name for a in apps}
    taken |= {a.content_host: a.name for a in apps if a.content_host}
    taken |= {cfg["auth_host"]: "the login portal",
              SECOND_FACTOR_HOST: "the two_factor rule"}
    ports = {a.port: a.name for a in apps if a.port is not None}
    ports |= {AUTHELIA_PORT: "authelia", BROWSER_PORT: "browser",
              BROWSER_BACKEND_PORT: "browser-backend",
              loam_broker.PORT: "the session broker", CLAIM_PORT: "the claim service"}
    for path in sorted(SITES_DIR.glob("*.toml")):
        name = path.stem
        if not NAME_RE.match(name):
            raise DeployError(f"{path}: {name!r} is not a valid site name")
        if name.startswith(APP_ALIAS_PREFIX):
            raise DeployError(f"{path}: {name}.{cfg['domain']} uses the "
                              f"{APP_ALIAS_PREFIX!r} prefix, reserved for installable "
                              f"plugin app aliases")
        if name in taken:
            raise DeployError(f"{path}: {name}.{cfg['domain']} is already {taken[name]}")
        try:
            rec = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise DeployError(f"{path}: {exc}") from exc
        owner = rec.get("owner")
        if not isinstance(owner, str) or not NAME_RE.match(owner):
            raise DeployError(f"{path}: owner {owner!r} is not an agent name")
        root, port = rec.get("root"), rec.get("port")
        if (root is None) == (port is None):
            raise DeployError(f"{path}: a site has exactly one of root or port")
        if root is not None:
            if not isinstance(root, str) or not SITE_ROOT_RE.match(root) or ".." in root.split("/"):
                raise DeployError(f"{path}: root {root!r} must be an absolute path "
                                  f"of letters, digits and ._/@+- only")
            root = Path(root)
        if port is not None:
            if not isinstance(port, int) or isinstance(port, bool) or port not in SITE_PORTS:
                raise DeployError(f"{path}: port {port!r} is not a port 1024-65535")
            if port in ports:
                raise DeployError(f"{path}: port {port} is {ports[port]}'s")
            ports[port] = name
        expires = rec.get("expires")
        if isinstance(expires, dt.datetime):
            expires = expires.date()
        if expires is not None and not isinstance(expires, dt.date):
            raise DeployError(f"{path}: expires must be a TOML date (YYYY-MM-DD)")
        public = rec.get("public")
        if public is not None and (not isinstance(public, str) or not public.strip()):
            raise DeployError(f"{path}: public, when present, is {lc.OWNER_NAME}'s yes quoted; "
                              f"an empty one is not a yes")
        hidden = rec.get("hidden", False)
        if not isinstance(hidden, bool):
            raise DeployError(f"{path}: hidden is true or false")
        taken[name] = f"the site {path.name}"
        out.append(App(name=name, exposure="private", host=name, policy="one_factor",
                       port=port, static_root=root, share_expires=None,
                       compose=None, checkout=None,
                       hide=SITE_HIDE if root is not None else (),
                       record=rec, site_owner=owner, site_expires=expires,
                       site_public=public, site_hidden=hidden))
    return out


# A bypass path: slash-separated segments of letters, digits, `_` and `-`.
# No dot (so no `..`), no `%`, no query, no trailing slash, and nothing a
# Caddy expression string would need escaped.
BYPASS_PATH_RE = re.compile(r"^(/[A-Za-z0-9_-]+)+$")
BYPASS_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")


def _bypasses(path: Path, raw) -> tuple[tuple[str, str], ...]:
    """`[[bypass]]` entries as (method, path), refusing anything but one
    method and one literal path per entry."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise DeployError(f"{path}: bypass must be an array of tables ([[bypass]])")
    out: list[tuple[str, str]] = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != {"method", "path"}:
            raise DeployError(f"{path}: each [[bypass]] has exactly method and path")
        method, p = entry["method"], entry["path"]
        if method not in BYPASS_METHODS:
            raise DeployError(f"{path}: bypass method {method!r} is not one of "
                              f"{' | '.join(BYPASS_METHODS)}")
        if not isinstance(p, str) or not BYPASS_PATH_RE.match(p):
            raise DeployError(f"{path}: bypass path {p!r} must be a literal path like "
                              f"/api/x: segments of letters, digits, _ and -, no "
                              f"query, no dots, no trailing slash")
        if (method, p) in out:
            raise DeployError(f"{path}: bypass {method} {p} is listed twice")
        out.append((method, p))
    return tuple(out)


def _extra_domains(path: Path, raw, seen_hosts: dict[str, str],
                   name: str) -> dict[str, tuple[str, ...]]:
    """`[domains."<domain>"] hosts = [...]`, validated. The key is the cookie
    domain Authelia scopes a session to; every host is that domain or a name
    under it. `<auth_host>.<domain>` is the portal's and may not be listed.
    Hostnames are unique across every record, primary hosts included, and
    `seen_hosts` is keyed on the full name for the extras so the two
    namespaces cannot collide either."""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not raw:
        raise DeployError(f"{path}: domains is a table of "
                          f"[domains.\"<domain>\"] hosts = [...] entries")
    cfg = config()
    primary, auth = cfg["domain"], cfg["auth_host"]
    out: dict[str, tuple[str, ...]] = {}
    for dom, entry in raw.items():
        if not DOMAIN_RE.match(dom):
            raise DeployError(f"{path}: domains.{dom!r} is not a bare domain")
        if dom == primary or dom.endswith("." + primary):
            raise DeployError(f"{path}: domains.{dom!r} is under the runtime's "
                              f"own domain {primary}; use `host = ` for that")
        hosts = (entry or {}).get("hosts") if isinstance(entry, dict) else None
        if (not isinstance(hosts, list) or not hosts
                or not all(isinstance(h, str) for h in hosts)):
            raise DeployError(f"{path}: domains.{dom!r} needs hosts = [\"<name>\", ...]")
        portal = f"{auth}.{dom}"
        for h in hosts:
            if not DOMAIN_RE.match(h) or not (h == dom or h.endswith("." + dom)):
                raise DeployError(f"{path}: host {h!r} is not {dom} or a name under it")
            if h == portal:
                raise DeployError(f"{path}: host {h!r} is reserved for the login "
                                  f"portal on {dom}")
            if h in seen_hosts:
                raise DeployError(f"{path}: host {h!r} already used by {seen_hosts[h]}")
            seen_hosts[h] = name
        out[dom] = tuple(hosts)
    return out


def extra_domains(apps: list[App] | None = None) -> list[str]:
    """Every cookie domain any record adds, sorted. Each gets a portal block
    in the Caddyfile and a cookie entry in Authelia's session config."""
    apps = records() if apps is None else apps
    return sorted({dom for a in apps for dom in a.domains})


def box_addresses() -> set[str]:
    """This box's global-scope IPv4 addresses, from the kernel."""
    run = subprocess.run(["ip", "-j", "-4", "addr", "show", "scope", "global"],
                         capture_output=True, text=True, check=False)
    if run.returncode != 0:
        return set()
    try:
        return {a["local"] for i in json.loads(run.stdout) for a in i.get("addr_info", [])}
    except (ValueError, KeyError, TypeError):
        return set()


def _box_global_addresses() -> set[str]:
    """This box's global-scope IPv4 and IPv6 addresses, from the kernel."""
    addrs = box_addresses()
    run = subprocess.run(["ip", "-j", "-6", "addr", "show", "scope", "global"],
                         capture_output=True, text=True, check=False)
    if run.returncode == 0:
        try:
            addrs |= {a["local"] for i in json.loads(run.stdout) for a in i.get("addr_info", [])}
        except (ValueError, KeyError, TypeError):
            pass
    return addrs


def valid_app_alias_id(pid: str) -> bool:
    """Whether a plugin id can form a valid RFC 1035 subdomain label under APP_ALIAS_PREFIX."""
    return isinstance(pid, str) and bool(APP_ALIAS_ID_RE.match(pid)) and (len(APP_ALIAS_PREFIX) + len(pid)) <= 63


def app_alias_label(pid: str) -> str:
    """The subdomain label (`app-<pid>`) for an installable plugin app."""
    if not valid_app_alias_id(pid):
        raise DeployError(f"plugin id {pid!r} cannot form a valid alias label under {APP_ALIAS_PREFIX!r}")
    return f"{APP_ALIAS_PREFIX}{pid}"


def primary_app_shell(apps: list[App] | None = None) -> App | None:
    """The primary app-shell record that backs plugin app aliases: the apex app shell
    when present, otherwise the first app shell sorted by name."""
    apps = records() if apps is None else apps
    shells = [a for a in apps if a.app_shell and a.port is not None]
    if not shells:
        return None
    for a in shells:
        if a.apex:
            return a
    return sorted(shells, key=lambda a: a.name)[0]


def taken_host_labels(apps: list[App] | None = None,
                      agent_sites: list[App] | None = None) -> set[str]:
    """Every host label already claimed under `domain()` by the login portal,
    two-factor sentinel, deployment records, or agent sites."""
    apps = records() if apps is None else apps
    agent_sites = sites(apps) if agent_sites is None else agent_sites
    cfg = config()
    taken = {cfg["auth_host"], SECOND_FACTOR_HOST}
    for a in apps:
        taken.add(a.name)
        taken.add(a.host)
        if a.content_host:
            taken.add(a.content_host)
    for s in agent_sites:
        taken.add(s.name)
        taken.add(s.host)
    return taken


def app_aliases_enabled(apps: list[App] | None = None) -> bool:
    """Whether the Caddyfile should emit the on-demand plugin app alias listener.
    Deterministic from config and records alone so check-drift never depends on DNS."""
    cfg = config()
    explicit = EDGE.get("app_aliases") if "app_aliases" in EDGE else cfg.get("app_aliases")
    if explicit is False:
        return False
    if not edge_ready() or unclaimed():
        return False
    return primary_app_shell(apps) is not None


def wildcard_dns_ready(dom: str | None = None) -> bool:
    """Whether `app-<id>.<domain>` wildcard DNS resolves to this box right now.
    Used by bin/deploy to tell the web app whether separate per-plugin alias
    origins are reachable; installs without wildcard DNS fall back gracefully."""
    import socket  # noqa: PLC0415
    cfg = config()
    explicit = EDGE.get("app_aliases") if "app_aliases" in EDGE else cfg.get("app_aliases")
    if isinstance(explicit, bool):
        return explicit
    dom = dom or cfg["domain"]
    if EDGE.get("tls") == "internal":
        return edge_ready()
    state = edge_state()
    if state.get("domain") == dom and "wildcard" in state:
        wc = state.get("wildcard")
        if not wc:
            return False
        here = _box_global_addresses()
        expected = {EDGE["address"]} if EDGE.get("address") else here
        if expected:
            return bool(set(wc) & expected)
        return True
    probe = f"{APP_ALIAS_PREFIX}loam-check.{dom}"
    try:
        resolved = {ai[4][0] for ai in socket.getaddrinfo(probe, 443, type=socket.SOCK_STREAM)}
    except OSError:
        return False
    if not resolved:
        return False
    here = _box_global_addresses()
    if here:
        return bool(resolved & here)
    return True


def unresolved_hosts(apps: list[App] | None = None) -> list[tuple[str, str]]:
    """(hostname, why) for every extra host, and every extra domain's portal,
    that does not resolve to this box. Caddy asks for a certificate for
    every host block it loads and a name that does not resolve fails the
    challenge, retried with backoff and logged; the generator warns rather
    than refuses, because a DNS record landing later needs no regenerate.
    The runtime's own domain is not checked: it is wildcarded here."""
    import socket
    apps = records() if apps is None else apps
    here = box_addresses()
    auth = config()["auth_host"]
    names = []
    for app in apps:
        names += app.extra_hosts
    names += [f"{auth}.{dom}" for dom in extra_domains(apps)]
    out = []
    for name in names:
        try:
            addrs = {ai[4][0] for ai in socket.getaddrinfo(name, 443, socket.AF_INET)}
        except OSError:
            out.append((name, "does not resolve"))
            continue
        if here and not addrs & here:
            out.append((name, f"resolves to {', '.join(sorted(addrs))}, not this box"))
    return out


def _lands_by_pull_request(name: str) -> bool:
    """Return whether this project lands through pull requests and therefore has no direct
    deployment lane.
    """
    path = AGENTS / "projects" / f"{name}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("landing") == "pull_request"
    except (OSError, ValueError, AttributeError):
        return False


def _registered_checkout(name: str) -> Path | None:
    """The project engineer's checkout for an app of the same name, from
    agents/projects/<name>.json, or None when there is no such engineer."""
    path = AGENTS / "projects" / f"{name}.json"
    if not path.is_file():
        return None
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DeployError(f"{path}: {exc}")
    checkout = rec.get("checkout")
    return Path(checkout) if checkout else None


def record_path(name: str) -> Path:
    return DEPLOY / name / "deploy.toml"


# ---------------------------------------------------------------------------
# The Caddyfile
# ---------------------------------------------------------------------------

GATE_SNIPPET = """\
# The login. Every private host imports this; the request goes to Authelia
# first and reaches the app only with a session.
(gate) {
	forward_auth 127.0.0.1:%d {
		uri /api/authz/forward-auth
		copy_headers Remote-User Remote-Groups Remote-Email Remote-Name
	}
}
""" % AUTHELIA_PORT

# Rotate access logs per host. Strip the query, signed content grant, credential
# headers, Referer and response headers before writing. Keep access lines out of the
# default journal logger.
ACCESS_LOG_DIR = Path("/var/log/caddy/access")
ACCESS_LOG_ROLL_SIZE = "50MiB"
ACCESS_LOG_ROLL_KEEP = 14
ACCESS_LOG_ROLL_KEEP_FOR = "336h"   # 14 days
ACCESS_LOG_SNIPPET = f"""\
# The access log. Every host block imports this with its own name: one JSON
# file per host, rolled by Caddy, credentials filtered out. See
# lib/loam_deploy.py for what each filter is for.
(access_log) {{
	log {{
		output file {ACCESS_LOG_DIR}/{{args[0]}}.log {{
			roll_size {ACCESS_LOG_ROLL_SIZE}
			roll_keep {ACCESS_LOG_ROLL_KEEP}
			roll_keep_for {ACCESS_LOG_ROLL_KEEP_FOR}
		}}
		format filter {{
			wrap json
			fields {{
				request>uri multi_regexp {{
					regexp ^/content/[^/?]* /content/redacted
					regexp ^/in/[^/?]* /in/redacted
					regexp \\?.* ?redacted
				}}
				request>headers>Cookie delete
				request>headers>Authorization delete
				request>headers>Proxy-Authorization delete
				request>headers>Referer delete
				resp_headers delete
			}}
		}}
	}}
}}
"""


def access_log_line(fqdn: str) -> str:
    return f"\timport access_log {fqdn}\n\timport compress"


# Compress large responses when the client supports it.
COMPRESS_TYPES = (
    "application/json*", "application/javascript*", "application/xhtml+xml*",
    "application/atom+xml*", "application/rss+xml*", "application/wasm*",
    "application/xml*", "image/svg+xml*", "text/html*", "text/css*",
    "text/plain*", "text/javascript*", "text/markdown*", "text/xml*",
    "text/csv*",
)
COMPRESS_SNIPPET = "\n".join([
    "# Compression for every host, never for an event stream (lib/loam_deploy.py).",
    "(compress) {",
    "\tencode zstd gzip {",
    "\t\tmatch {",
    *(f"\t\t\theader Content-Type {t}" for t in COMPRESS_TYPES),
    "\t\t}",
    "\t}",
    "}",
    "",
])


def _deadline_unix(expires: dt.date) -> int:
    """The link works through the end of its expiry date, UTC."""
    end = dt.datetime.combine(expires + dt.timedelta(days=1), dt.time(0),
                              tzinfo=dt.timezone.utc)
    return int(end.timestamp())


# Browser previews may read gated pages. For writes or protocol upgrades, require
# same-origin browser evidence, refuse ambiguous requests and strip client-supplied
# identity headers before proxying.
SIGHT_UNSAFE = (
    "({http.request.method} != \"GET\" && {http.request.method} != \"HEAD\""
    " && {http.request.method} != \"OPTIONS\" || {http.request.header.Upgrade} != \"\")"
    " && !({http.request.header.Sec-Fetch-Site} == \"same-origin\""
    " || ({http.request.header.Sec-Fetch-Site} == \"\""
    " && {http.request.header.Origin} == \"https://\" + {http.request.host}))"
)
SIGHT_IDENTITY_HEADERS = ("Remote-User", "Remote-Groups", "Remote-Email", "Remote-Name")


def sight_lines(backend: str) -> list[str]:
    """The browser's subnet on a private host: refused if it would change
    something from another origin, else passed without the login."""
    return [
        "\t# The personas' browser, by its own network: it reads past the login, and",
        "\t# changes nothing from another page's origin. See lib/loam_deploy.SIGHT_UNSAFE.",
        "\t@sight_cross {",
        f"\t\tremote_ip {SIGHT_SUBNET}",
        f"\t\texpression `{SIGHT_UNSAFE}`",
        "\t}",
        "\thandle @sight_cross {",
        "\t\theader Vary \"Sec-Fetch-Site, Origin\"",
        "\t\trespond \"The agents' browser changes nothing here from another site's page.\" 403",
        "\t}",
        f"\t@sight remote_ip {SIGHT_SUBNET}",
        "\thandle @sight {",
        *(f"\t\trequest_header -{h}" for h in SIGHT_IDENTITY_HEADERS),
        f"\t\t{backend}",
        "\t}",
    ]


def caddy_host_block(app: App, public: bool, today: dt.date,
                     fqdn: str | None = None,
                     framed_by: tuple[str, ...] | None = None) -> str:
    """One host block. `fqdn` names which of the app's hostnames; the body
    is the same for every one of them, so an extra host on the app's own
    domain is gated, shared, or public exactly as `<host>.<domain>` is.
    `framed_by`, for an agent's static site only, is the page's origins
    (frame_ancestors); None leaves framing to whatever the backend sends."""
    fq = fqdn or app.fqdn
    backend = app.backend
    if app.app_shell:
        # Caddy orders the two by their matchers, /x/* first, wherever each
        # handle carries them; the page's own proxy stays the fallback.
        backend = (f"reverse_proxy /x/* 127.0.0.1:{PLUGIN_GATEWAY_PORT}\n\t\t"
                   + backend)
    head: list[str] = []
    if framed_by is not None and app.site_owner and app.static_root is not None:
        head += ["\t# Framed by itself and Loam's page only; see lib/loam_deploy.frame_header.",
                 frame_header(framed_by)]
    if app.site_expires is not None:
        # Dead at the deadline whether or not the prune has run yet, so a
        # throwaway site does not outlive its date by a timer's lateness.
        head += [
            f"\t# Expires at the end of {app.site_expires.isoformat()} UTC; bin/site prune removes it.",
            f"\t@expired expression `int({{time.now.unix}}) >= {_deadline_unix(app.site_expires)}`",
            "\thandle @expired {",
            "\t\trespond \"expired\" 410",
            "\t}",
        ]
    if public:
        why = (f"{lc.OWNER_NAME}'s yes in the site record: {app.site_public}"
               if app.site_public else f"named in {PUBLIC_FILE} by the operator")
        why = " ".join(why.split())   # one comment line, whatever was quoted
        return "\n".join([f"# PUBLIC: {why}. No gate.", f"{fq} {{",
                          access_log_line(fq), *head, f"\t{backend}", "}"]) + "\n"
    lines = [f"{fq} {{", access_log_line(fq), *head]
    if app.apex:
        # Ahead of the browser's subnet on purpose: that subnet passes the
        # gate on every other path, and the code is the owner's alone.
        lines += [
            "\t# The login's one-time codes, to the signed-in owner only; see deploy/README.md.",
            f"\thandle {RELAY_PATH} {{",
            "\t\timport gate",
            f"\t\treverse_proxy 127.0.0.1:{CLAIM_PORT}",
            "\t}",
        ]
    if app.app_shell:
        # Also ahead of the browser's subnet: a passkey list is a signed-in
        # person's own, never the personas' browser's.
        lines += [
            "\t# The signed-in person's own passkeys, from the login's own list; see deploy/README.md.",
            f"\thandle {PASSKEYS_PATH}* {{",
            "\t\timport gate",
            f"\t\treverse_proxy 127.0.0.1:{CLAIM_PORT}",
            "\t}",
        ]
    if app.app_shell:
        # Ahead of everything else on these hosts (a `handle /path` is ordered
        # before every `handle @named`): the open-web paths of the app's host
        # that do not meet the login — Sharing's share door (/s/*) and per-plugin
        # inbound addresses (/in/*). The gateway's door port answers only those
        # routes for enabled plugins that declared them; see deploy/README.md,
        # "The share door". robots.txt says no to every crawler on every path.
        lines += [
            "\t# The share door (/s/*) and per-plugin inbound addresses (/in/*) pass",
            "\t# the login to the plugin gateway's door port only.",
            "\thandle /s/* {",
            f"\t\treverse_proxy 127.0.0.1:{PLUGIN_DOOR_PORT} {{",
            "\t\t\theader_up X-Real-IP {remote_host}",
            "\t\t}",
            "\t}",
            "\thandle /in/* {",
            f"\t\treverse_proxy 127.0.0.1:{PLUGIN_DOOR_PORT} {{",
            "\t\t\theader_up X-Real-IP {remote_host}",
            "\t\t}",
            "\t}",
            "\thandle /robots.txt {",
            "\t\theader Content-Type \"text/plain; charset=utf-8\"",
            "\t\trespond <<ROBOTS",
            "\t\t\tUser-agent: *",
            "\t\t\tDisallow: /",
            "\t\t\tROBOTS 200",
            "\t}",
        ]
    lines += sight_lines(backend)
    share = app.share_active(today)
    if share:
        token, expires = share
        deadline = _deadline_unix(expires)
        lines += [
            f"\t# Shared until the end of {expires.isoformat()} UTC: the link carries the",
            "\t# token once, the cookie it sets carries it after. Revoked by regenerating",
            "\t# without the token; dead at the deadline whether or not anyone regenerates.",
            f"\t@share_link expression `{{http.request.uri.query.share}} == \"{token}\" && int({{time.now.unix}}) < {deadline}`",
            "\thandle @share_link {",
            f"\t\theader >Set-Cookie \"{SHARE_COOKIE}={token}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={SHARE_COOKIE_MAX_AGE}\"",
            f"\t\t{backend}",
            "\t}",
            f"\t@share_cookie expression `{{http.request.cookie.{SHARE_COOKIE}}} == \"{token}\" && int({{time.now.unix}}) < {deadline}`",
            "\thandle @share_cookie {",
            f"\t\t{backend}",
            "\t}",
        ]
    for i, (method, path) in enumerate(app.bypass):
        # The URI as the client sent it, compared whole: `/api/x?q`,
        # `/API/X` and `/api/y/../x` are not `/api/x` and meet the gate.
        lines += [
            f"\t# {method} {path} passes the login; the app checks its own credential there.",
            f"\t@bypass{i} expression `{{http.request.method}} == \"{method}\" && {{http.request.orig_uri}} == \"{path}\"`",
            f"\thandle @bypass{i} {{",
            f"\t\t{backend}",
            "\t}",
        ]
    lines += [
        "\thandle {",
        "\t\timport gate",
        f"\t\t{backend}",
        "\t}",
        "}",
    ]
    return "\n".join(lines) + "\n"


def caddy_content_block(app: App) -> str:
    """Serve signed content from a distinct origin. Authenticate the request, forward only
    the content path, strip credentials and suppress response cookies.
    """
    fq = app.content_fqdn
    proxy = "\n".join([
        f"reverse_proxy 127.0.0.1:{app.port} {{",
        "\t\t\theader_up Host {http.request.hostport}",
        "\t\t\theader_up -Cookie",
        "\t\t\theader_up -Authorization",
        "\t\t}",
    ])
    lines = [
        f"# {app.name}'s content host: /content/* only, no cookies either way.",
        f"{fq} {{",
        access_log_line(fq),
        "\theader {",
        "\t\t-Set-Cookie",
        "\t\tdefer",
        "\t}",
        "\t@not_content not path /content/*",
        "\thandle @not_content {",
        "\t\trespond \"not found\" 404",
        "\t}",
        *sight_lines(proxy),
        "\thandle {",
        "\t\timport gate",
        f"\t\t{proxy}",
        "\t}",
        "}",
    ]
    return "\n".join(lines) + "\n"


def previewable(apps: list[App] | None = None,
                agent_sites: list[App] | None = None) -> list[App]:
    """What the Apps list shows that has a host of its own: every visible
    agent site, and every record with a container that is not Loam's page
    (lib/loam_apps.listing, the same two filters). Sorted by host label, so
    the render is deterministic. A plugin's row is served on the page's own
    host and is not here."""
    apps = records() if apps is None else apps
    agent_sites = sites(apps) if agent_sites is None else agent_sites
    rows = [s for s in agent_sites if not s.site_hidden] + [
        a for a in apps if a.compose is not None and not a.app_shell and not a.apex
    ]
    return sorted(rows, key=lambda a: a.host)


def preview_url(app: App) -> str:
    """The app's address on the internal route, as the renderer loads it."""
    return f"http://{app.host}.{PREVIEW_SUFFIX}:{PREVIEW_PORT}/"


def caddy_preview_block(rows: list[App]) -> str:
    """The internal route: one plain-HTTP site on PREVIEW_ADDR:PREVIEW_PORT,
    one host matcher per previewable app, serving exactly what that app's
    public block serves past its gate (the same static root with the same
    hidden names, or the same loopback upstream), and a 404 for any other
    name. No gate, no share, no frame header (a preview is a top-level
    page), and a request from outside the broker's subnet is refused here
    as well as in the kernel. An expired site answers 410, as it does on its
    public name. Rendered even when nothing is previewable, so the listener
    does not come and go with the list."""
    out = [
        "# The Apps section's previews: internal only, on the broker bridge's",
        "# gateway and on loopback, past the login. Served to the broker's",
        f"# bridge ({loam_broker.SUBNET}) and the box itself (Loam's app runs on",
        "# the host) only; broker/firewall.sh holds the bridge port in the kernel.",
        "# See deploy/README.md, \"Previews for the Apps section\".",
        f"http://:{PREVIEW_PORT} {{",
        f"\tbind {PREVIEW_ADDR} {PREVIEW_LOCAL_ADDR}",
        access_log_line(PREVIEW_LOG),
        f"\t@outside not remote_ip {loam_broker.SUBNET} {PREVIEW_LOCAL_NET}",
        "\thandle @outside {",
        "\t\trespond \"forbidden\" 403",
        "\t}",
    ]
    for app in rows:
        # A host label is [a-z0-9-] (NAME_RE), so these two names cannot
        # collide across apps or with each other.
        fq = f"{app.host}.{PREVIEW_SUFFIX}"
        out.append(f"\t@app_{app.host} host {fq}")
        out.append(f"\thandle @app_{app.host} {{")
        if app.site_expires is not None:
            out.append(f"\t\t@gone_{app.host} expression `int({{time.now.unix}}) >= "
                       f"{_deadline_unix(app.site_expires)}`")
            out.append(f"\t\trespond @gone_{app.host} \"expired\" 410")
        out.append(f"\t\t{app.backend}")
        out.append("\t}")
    out += [
        "\thandle {",
        "\t\trespond \"no such app\" 404",
        "\t}",
        "}",
    ]
    return "\n".join(out) + "\n"


def preview_sysctl() -> str:
    return "\n".join([
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.py, PREVIEW_SYSCTL).",
        f"# Caddy binds the Apps previews' route to {PREVIEW_ADDR}, the broker",
        "# bridge's gateway, which exists only once docker is up; Caddy and docker",
        "# are not ordered at boot, and one listener that cannot bind fails Caddy's",
        "# whole start. This lets the bind happen first. It makes nothing",
        "# reachable: a packet for an address the box does not carry is never",
        "# delivered.",
        f"{PREVIEW_SYSCTL_KEY} = 1",
    ]) + "\n"


def preview_sysctl_live() -> bool:
    """Whether the kernel allows the previews' early bind right now."""
    try:
        key = PREVIEW_SYSCTL_KEY.replace(".", "/")
        return Path(f"/proc/sys/{key}").read_text().strip() == "1"
    except OSError:
        return False


def claim_edge_backup() -> Path:
    return CADDYFILE.with_name(".loam-claim.previous")


def caddy_claim_block(fq: str) -> str:
    """The app's host while the install has no login yet: `/claim` from the
    claim service, outside the login, and every other path sent there. The
    token rides in the link's fragment, which a browser never sends, so no
    log line carries it; the page posts it. Gone at the next render after
    the claim, which deletes CLAIM_FILE."""
    return "\n".join([
        f"{CLAIM_MARKER} no {CLAIMED_FILE} yet, so the login has no user. The claim",
        "# page answers outside the login until the person claims this install.",
        f"{fq} {{",
        access_log_line(fq),
        f"\thandle {CLAIM_PATH} {{",
        f"\t\treverse_proxy 127.0.0.1:{CLAIM_PORT}",
        "\t}",
        "\thandle {",
        f"\t\tredir * {CLAIM_PATH} 302",
        "\t}",
        "}",
    ]) + "\n"


# The portal can serve Loam's sign-in UI, Authelia's UI or the staged selection.
# Authelia continues to own its API and remains available for enrollment.

LOGIN_MODES = ("loam", "authelia", "staged")
# Every route of Authelia's portal a person lands on while signing in, out,
# or in its settings (web/src/constants/Routes.ts in Authelia 4.39). The
# others (a password reset, a revoked code, OpenID consent) stay Authelia's.
LOGIN_ROUTES = ("/", "/2fa", "/2fa/*", "/authenticated", "/logout",
                "/settings", "/settings/*")
LOGIN_FILES = ("index.html", "login.css", "login.js", "icon.svg")
# The app's own copies of Loam's two faces (app/public/fonts), the same files
# the claim page embeds: one copy of each in the repository.
LOGIN_FONT_DIR = LOGIN_SRC.parent.parent / "app" / "public" / "fonts"
LOGIN_FONTS = (("Caprasimo", "400", "caprasimo-400-latin.woff2"),
               ("Figtree", "300 900", "figtree-400-latin.woff2"))
LATIN = ("U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, "
         "U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, "
         "U+2212, U+2215, U+FEFF, U+FFFD")
# The page's own policy, sent by Caddy with it: its script and stylesheet
# from the portal itself, fonts embedded, requests to the portal only.
LOGIN_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; "
             "img-src 'self' data:; font-src data:; connect-src 'self'; "
             "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")


def login_mode() -> tuple[str, str | None]:
    """(mode, the staged host's label or None) from `login.*`."""
    mode = lc.get("login.page") or "loam"
    if mode not in LOGIN_MODES:
        raise DeployError(f"{lc.CONFIG_FILE}: login.page is one of "
                          f"{', '.join(LOGIN_MODES)}, not {mode!r}")
    if mode != "staged":
        return mode, None
    host = lc.get("login.staged_host") or "next"
    if not isinstance(host, str) or not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", host):
        raise DeployError(f"{lc.CONFIG_FILE}: login.staged_host {host!r} is one label")
    return mode, host


def login_files() -> dict[Path, str]:
    """The page, its stylesheet (fonts inside), its script and its icon, as
    LOGIN_DIR holds them. Rendered whatever `login.page` says, so turning it
    on or back is a Caddyfile change alone."""
    import base64  # noqa: PLC0415
    import hashlib  # noqa: PLC0415
    src = {name: (LOGIN_SRC / name).read_text(encoding="utf-8") for name in LOGIN_FILES}
    faces = []
    for family, weight, file in LOGIN_FONTS:
        data = base64.b64encode((LOGIN_FONT_DIR / file).read_bytes()).decode()
        faces.append(f"@font-face{{font-family:'{family}';font-style:normal;"
                     f"font-weight:{weight};font-display:swap;"
                     f"src:url(data:font/woff2;base64,{data}) format('woff2');"
                     f"unicode-range:{LATIN}}}")
    css = src["login.css"].replace("/*@@FONTS@@*/", "\n".join(faces))
    js = src["login.js"]
    version = hashlib.sha256((css + js).encode()).hexdigest()[:12]
    apex = next((a for a in records() if a.apex), None)
    mode, _ = login_mode()
    marks = {
        "@@VERSION@@": version,
        "@@HOME@@": f"https://{apex.fqdn}/" if apex else "",
        "@@REMEMBER@@": "on",            # session.remember_me is set below
        # An install's reset is off (no one reads the file notifier's mail).
        "@@RESET@@": "off" if EDGE else "on",
        "@@PASSKEYS@@": "on",            # webauthn.enable_passkey_login
        "@@KEEP@@": "loam" if mode == "staged" else "",
    }
    html = src["index.html"]
    for mark, value in marks.items():
        html = html.replace(mark, value)
    return {LOGIN_DIR / "index.html": html, LOGIN_DIR / "login.css": css,
            LOGIN_DIR / "login.js": js, LOGIN_DIR / "icon.svg": src["icon.svg"]}


def caddy_portal_block(fq: str) -> str:
    """The login portal on one name: Loam's sign-in page for the portal's own
    routes (unless `login.page` says otherwise), Authelia for everything
    else, its API above all."""
    mode, staged = login_mode()
    out = [f"{fq} {{", access_log_line(fq)]
    if mode != "authelia":
        when = ""
        if staged:
            target = f"https://{staged}.{domain()}/"
            when = (f'\t\texpression `{{query.rd}}.startsWith("{target}") '
                    f'|| {{query.page}} == "loam"`\n')
        out += [
            "\t# Loam's sign-in page (deploy/login/, rendered into "
            f"{LOGIN_DIR}). login.page = {mode!r}.",
            f"\thandle_path {LOGIN_ASSETS}/* {{",
            f"\t\troot * {LOGIN_DIR}",
            "\t\theader Cache-Control \"no-cache\"",
            "\t\theader X-Content-Type-Options nosniff",
            "\t\tfile_server",
            "\t}",
            "\t@loam_page {",
            f"\t\tpath {' '.join(LOGIN_ROUTES)}",
            "\t\tnot query authelia=*",
            when.rstrip("\n"),
            "\t}",
            "\thandle @loam_page {",
            f"\t\troot * {LOGIN_DIR}",
            "\t\trewrite * /index.html",
            "\t\theader {",
            f"\t\t\tContent-Security-Policy \"{LOGIN_CSP}\"",
            "\t\t\tCache-Control \"no-store\"",
            "\t\t\tX-Content-Type-Options nosniff",
            "\t\t\tX-Frame-Options DENY",
            "\t\t\tReferrer-Policy no-referrer",
            "\t\t}",
            "\t\tfile_server",
            "\t}",
            "\thandle {",
            f"\t\treverse_proxy 127.0.0.1:{AUTHELIA_PORT}",
            "\t}",
        ]
        out = [line for line in out if line]
    else:
        out.append(f"\treverse_proxy 127.0.0.1:{AUTHELIA_PORT}")
    out.append("}")
    return "\n".join(out) + "\n"


def caddy_app_aliases_block(app: App, dom: str) -> str:
    """Serve each enabled installable plugin app on `app-<id>.<domain>` behind the
    same Authelia login with on-demand TLS gated by plugin-gateway's loopback ask
    endpoint. Strictly private: no share door, no unauthenticated bypasses."""
    backend = (f"reverse_proxy /x/* 127.0.0.1:{PLUGIN_GATEWAY_PORT}\n\t\t"
               + app.backend)
    dom_re = dom.replace(".", "\\\\.")
    host_re = f"^(?i){APP_ALIAS_PREFIX}[a-z](?:[a-z0-9-]{{0,57}}[a-z0-9])?\\\\.{dom_re}$"
    lines = [
        f"# Installable plugin app aliases ({APP_ALIAS_PREFIX}<id>.{dom}): each enabled",
        "# app plugin gets its own origin behind the same Authelia login so Android",
        "# installs it separately from Loam's scope. On-demand TLS asks plugin-gateway",
        f"# ({APP_ALIAS_TLS_PATH}) so only enabled app plugins receive certificates.",
        "https:// {",
        access_log_line(APP_ALIAS_LOG),
        "\ttls {",
        "\t\ton_demand",
        "\t}",
        f'\t@not_plugin_app_alias not expression `{{http.request.host}}.matches("{host_re}")`',
        "\thandle @not_plugin_app_alias {",
        '\t\trespond "not found" 404',
        "\t}",
        *sight_lines(backend),
        "\thandle {",
        "\t\timport gate",
        f"\t\t{backend}",
        "\t}",
        "}",
    ]
    return "\n".join(lines) + "\n"


def caddyfile(today: dt.date | None = None) -> str:
    """The whole live Caddyfile. Deterministic for a given day and set of
    inputs, which is what lets check-drift diff it."""
    today = today or dt.date.today()
    cfg = config()
    dom, auth = cfg["domain"], cfg["auth_host"]
    apps = records()
    public = public_names()
    unknown = public - {a.name for a in apps}
    ready = edge_ready()
    claim = unclaimed()
    aliases_shell = primary_app_shell(apps) if (ready and not claim and app_aliases_enabled(apps)) else None
    out = [
        "# GENERATED by agents/bin/gen-deploy from agents/deploy/ and",
        f"# {PUBLIC_FILE}. Do not edit: a hand edit is drift and bin/check-drift",
        "# says so. One host block per app; every block is gated unless the",
        "# operator file names the app. Apps publish on loopback; this is the",
        "# box's only listener on the internet.",
        "",
    ]
    global_opts: list[str] = []
    if EDGE.get("tls") == "internal":
        out += ["# A rehearsal install: certificates from Caddy's own authority, never",
                "# Let's Encrypt (edge.tls = \"internal\" in /etc/loam/loam.toml)."]
        global_opts.append("\tlocal_certs")
    if aliases_shell is not None:
        global_opts += [
            "\ton_demand_tls {",
            f"\t\task http://127.0.0.1:{PLUGIN_GATEWAY_PORT}{APP_ALIAS_TLS_PATH}",
            "\t}",
        ]
    if global_opts:
        out += ["{", *global_opts, "}", ""]
    out += [
        GATE_SNIPPET,
        ACCESS_LOG_SNIPPET,
        COMPRESS_SNIPPET,
    ]
    if not ready:
        out += [f"# No host yet: {dom} does not resolve to this box. loam-await-dns",
                "# renders the hosts once it does; a block for a name that does not",
                "# resolve here would fail Let's Encrypt on every load.", ""]
        return "\n".join(out)
    out += ["# The login portal.", caddy_portal_block(f"{auth}.{dom}")]
    # One portal per extra domain: Authelia's session cookie is scoped to a
    # domain, so a gated host on another domain redirects to a portal on
    # that domain, and the cookie it sets is sent back to the host.
    for extra in extra_domains(apps):
        out += [f"# The login portal on {extra}, for the hosts below that carry it.",
                caddy_portal_block(f"{auth}.{extra}")]
    for app in apps:
        for fq in app.hostnames:
            if claim and app.apex and fq == app.fqdn:
                out.append(caddy_claim_block(fq))
                continue
            out.append(caddy_host_block(app, app.name in public, today, fq))
        if app.content_host:
            out.append(caddy_content_block(app))
    agent_sites = sites(apps)
    if agent_sites:
        out.append(f"# The agents' own sites, from {SITES_DIR}/ (bin/site). "
                   f"Gated unless the\n# site's record carries {lc.OWNER_NAME}'s yes.\n")
    framed_by = frame_ancestors(apps)
    for site in agent_sites:
        out.append(caddy_host_block(site, bool(site.site_public), today,
                                    framed_by=framed_by))
    m = moved()
    moved_hosts = set()
    for old_host, new in moved_targets(apps):
        moved_hosts.add(old_host)
        out.append(caddy_moved_block(old_host, new, m["until"]))
    for f in forwards():
        if f["host"] not in moved_hosts:
            out.append(caddy_forward_block(f))
    for e in landings():
        out.append(caddy_landing_block(e))
    if aliases_shell is not None:
        out.append(caddy_app_aliases_block(aliases_shell, dom))
    out.append(caddy_preview_block(previewable(apps, agent_sites)))
    if unknown:
        out.append(f"# {PUBLIC_FILE} names {', '.join(sorted(unknown))}, which "
                   f"no deployment record defines. Nothing emitted for them.\n")
    return "\n".join(out)


def live_host_blocks(text: str) -> list[tuple[str, bool]]:
    """(host, gated) for every site block of a Caddyfile, read the way a
    reviewer would: a block is gated if its body imports the gate or is the
    portal itself. Used by check-drift on the LIVE file, so it parses text
    rather than trusting the generator."""
    return [(host, "import gate" in body
             or f"reverse_proxy 127.0.0.1:{AUTHELIA_PORT}" in body)
            for host, body in _live_blocks(text)]


def live_hosts_unlogged(text: str) -> list[str]:
    """Every site block of a live Caddyfile that does not write its own
    access log: no `import access_log <its own host>` line, or no
    `(access_log)` snippet for it to import. Read from the text, like
    live_host_blocks, so a hand edit that drops a host's log is a finding."""
    has_snippet = re.search(r"^\(access_log\)\s*\{", text, re.M) is not None
    return [host for host, body in _live_blocks(text)
            if not has_snippet or f"import access_log {host}" not in body.splitlines()]


def _live_blocks(text: str) -> list[tuple[str, str]]:
    """(host, body) for every site block, the body stripped line by line."""
    blocks: list[tuple[str, str]] = []
    current: str | None = None
    depth = 0
    body: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if current is None:
            m = re.match(r"^([a-z0-9.-]+\.[a-z]{2,})\s*\{$", stripped)
            if m:
                current, depth, body = m.group(1), 1, []
            elif re.match(r"^https://\s*\{$", stripped):
                current, depth, body = APP_ALIAS_LOG, 1, []
            continue
        depth += stripped.count("{") - stripped.count("}")
        body.append(stripped)
        if depth <= 0:
            blocks.append((current, "\n".join(body)))
            current = None
    return blocks


# ---------------------------------------------------------------------------
# Docker's daemon.json
# ---------------------------------------------------------------------------

def daemon_json() -> str:
    """Configure Docker's default port publishing on loopback. See deploy/README.md for the
    daemon settings.
    """
    return json.dumps({
        "ip": "127.0.0.1",
        "userns-remap": "default",
        "no-new-privileges": True,
        "live-restore": True,
        "log-driver": "json-file",
        "log-opts": {"max-size": "10m", "max-file": "3"},
    }, indent=2) + "\n"


# ---------------------------------------------------------------------------
# Authelia (native system services: loam-authelia + loam-authelia-redis)
# ---------------------------------------------------------------------------

def authelia_data_dir() -> Path:
    """Host directory holding users_database.yml, db.sqlite3 and notification.txt:
    <data_dir>/login/authelia-data on a --data-dir install, /var/lib/loam-authelia
    on an ordinary install."""
    return login_data_dir() or AUTHELIA_DEFAULT_DATA_DIR


def authelia_arch() -> str:
    """Map the host architecture to Authelia's release tarball suffix."""
    import platform  # noqa: PLC0415
    m = platform.machine().lower()
    mapped = {"x86_64": "amd64", "amd64": "amd64",
              "aarch64": "arm64", "arm64": "arm64"}.get(m)
    if not mapped:
        raise DeployError(f"unsupported architecture {m!r} for pinned Authelia {AUTHELIA_VERSION}")
    return mapped


def authelia_version_of(binary: Path) -> str | None:
    """Ask an Authelia binary its version string (e.g. '4.39.23'), or None."""
    try:
        done = subprocess.run([str(binary), "--version"], capture_output=True,
                              text=True, timeout=30, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"v?(\d+\.\d+\.\d+)", done.stdout or "")
    return m.group(1) if done.returncode == 0 and m else None


def authelia_live_version() -> str | None:
    """The pinned version directory that AUTHELIA_ROOT/current points at, or None."""
    link = AUTHELIA_ROOT / "current"
    try:
        target = Path(os.readlink(link))
    except OSError:
        return None
    if not target.is_absolute():
        target = link.parent / target
    try:
        rel = target.resolve().relative_to(AUTHELIA_VERSIONS.resolve())
    except ValueError:
        return None
    return rel.parts[0] if rel.parts else None


def redis_server_bin() -> str:
    """The native Redis-compatible server binary for the session store.
    Prefers redis-server (Debian 12/13, Ubuntu 24.04/26.04) and falls back to
    valkey-server where Valkey is installed instead."""
    import shutil  # noqa: PLC0415
    for cand in ("/usr/bin/redis-server", "/usr/bin/valkey-server"):
        if Path(cand).is_file():
            return cand
    for name in ("redis-server", "valkey-server"):
        found = shutil.which(name)
        if found:
            return found
    return "/usr/bin/redis-server"


def read_env_file(path: Path) -> dict[str, str]:
    """Parse KEY=VALUE lines from an environment file (such as secrets.env)."""
    env: dict[str, str] = {}
    text = read_root_text(path)
    if not text:
        return env
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def hash_password(password: str, binary: Path | None = None, timeout: float = 60.0) -> str:
    """Hash `password` to argon2id using the native Authelia binary over a PTY
    so the password never appears in process argv, environment, or on disk."""
    import fcntl  # noqa: PLC0415
    import pty  # noqa: PLC0415
    import select  # noqa: PLC0415
    import struct  # noqa: PLC0415
    import termios  # noqa: PLC0415
    import time  # noqa: PLC0415

    if "\n" in password or "\r" in password:
        raise ValueError("password must not contain newline characters")
    exe = Path(binary) if binary is not None else AUTHELIA_BIN
    if not exe.is_file():
        raise RuntimeError(f"Authelia binary not found at {exe}")
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        attrs = termios.tcgetattr(slave)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        proc = subprocess.Popen(
            [str(exe), "crypto", "hash", "generate", "argon2", "--no-confirm"],
            stdin=slave, stdout=slave, stderr=subprocess.PIPE,
            close_fds=True,
        )
    except Exception:
        os.close(master)
        os.close(slave)
        raise
    os.close(slave)
    chunks: list[bytes] = []
    sent = False
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            remaining = max(0.05, min(0.2, deadline - time.monotonic()))
            r, _, _ = select.select([master], [], [], remaining)
            if r:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    break
                if not data:
                    break
                chunks.append(data)
                if not sent and b"Password:" in b"".join(chunks):
                    os.write(master, password.encode("utf-8") + b"\n")
                    sent = True
            if proc.poll() is not None:
                while True:
                    r2, _, _ = select.select([master], [], [], 0.05)
                    if not r2:
                        break
                    try:
                        more = os.read(master, 4096)
                        if not more:
                            break
                        chunks.append(more)
                    except OSError:
                        break
                break
        # On Linux a master PTY raises EIO as soon as the child closes its slave
        # FDs during exit, which can precede process reaping by a few ms. Wait
        # for the child up to the remaining deadline instead of polling once.
        try:
            _, err_bytes = proc.communicate(timeout=max(0.05, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate(timeout=5)
            raise RuntimeError("hashing timed out") from None
    finally:
        os.close(master)
    out = b"".join(chunks).decode("utf-8", "replace")
    err = (err_bytes or b"").decode("utf-8", "replace")
    m = re.search(r"Digest:\s*(\S+)", out)
    if proc.returncode != 0 or not m:
        raise RuntimeError(f"hashing failed: {(err or out).strip()[:300]}")
    return m.group(1)


def redis_ping(socket_path: Path = AUTHELIA_REDIS_SOCKET, timeout: float = 3.0) -> bool:
    """True when the native Redis session store answers +PONG on its Unix socket."""
    import socket  # noqa: PLC0415
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(socket_path))
            sock.sendall(b"*1\r\n$4\r\nPING\r\n")
            return sock.recv(64).startswith(b"+PONG")
    except OSError:
        return False


def login_health_ok(timeout: float = 3.0) -> tuple[bool, str]:
    """Prove Authelia is answering both /api/health and /api/state (the latter
    exercises the configuration and Redis session store)."""
    import urllib.request  # noqa: PLC0415
    base = f"http://127.0.0.1:{AUTHELIA_PORT}"
    try:
        with urllib.request.urlopen(f"{base}/api/health", timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            if resp.status != 200 or "OK" not in body:
                return False, f"/api/health answered {resp.status}"
    except OSError as exc:
        return False, f"/api/health unreachable: {exc}"
    try:
        cfg = config()
        portal = f"{cfg['auth_host']}.{cfg['domain']}"
    except Exception:  # noqa: BLE001
        portal = "auth.localhost"
    req = urllib.request.Request(
        f"{base}/api/state",
        headers={"X-Forwarded-Host": portal, "X-Forwarded-Proto": "https",
                 "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            if resp.status != 200 or '"status":"OK"' not in body.replace(" ", ""):
                return False, f"/api/state answered {resp.status}"
    except OSError as exc:
        return False, f"/api/state failed (session store or config): {exc}"
    return True, "healthy"


def authelia_config() -> str:
    cfg = config()
    dom, auth = cfg["domain"], cfg["auth_host"]
    data_dir = authelia_data_dir()
    # First the sentinel that turns second-factor enrolment on (see
    # SECOND_FACTOR_HOST), then any record that asks for two_factor, then
    # every other host at one factor. A passkey login satisfies one_factor.
    rules = [{"domain": f"{SECOND_FACTOR_HOST}.{dom}", "policy": "two_factor"}]
    apps = records()
    for app in apps:
        if app.policy != "one_factor":
            rules.append({"domain": app.fqdn, "policy": app.policy})
    if any(a.apex for a in apps):
        # An install's app is its domain itself, which `*.<domain>` does not
        # cover: one rule names both.
        rules.append({"domain": [dom, f"*.{dom}"], "policy": "one_factor"})
    else:
        rules.append({"domain": f"*.{dom}", "policy": "one_factor"})
    # Hosts on an app's own domain: no wildcard covers them, so each record
    # names its hosts in one rule at its policy. Default policy is deny, so
    # a name on an extra domain that no record lists is refused by Authelia
    # as well as unserved by Caddy.
    for app in apps:
        if app.extra_hosts:
            rules.append({"domain": list(app.extra_hosts), "policy": app.policy})
    cookies = [{"domain": dom, "authelia_url": f"https://{auth}.{dom}"}]
    for extra in extra_domains(apps):
        cookies.append({"domain": extra, "authelia_url": f"https://{auth}.{extra}"})
    doc = {
        "theme": "auto",
        # Loopback only: Caddy is the box's one public listener, matching the
        # container's 127.0.0.1:9091 publish.
        "server": {"address": f"tcp://127.0.0.1:{AUTHELIA_PORT}"},
        "log": {"level": "info"},
        "totp": {"issuer": dom},
        "webauthn": {
            "disable": False,
            "enable_passkey_login": True,
            "display_name": "Loam",
            "attestation_conveyance_preference": "indirect",
            "timeout": "60s",
            "selection_criteria": {
                "discoverability": "preferred",
                "user_verification": "preferred",
            },
        },
        "identity_validation": {
            "reset_password": {"jwt_lifespan": "5m", "jwt_algorithm": "HS256"},
            # Managing passkeys needs an elevated session. Default is a
            # one-time code by email, which this box cannot deliver (the
            # notifier writes to a file). A session that did password +
            # TOTP counts instead, which is what the pre-generated TOTP
            # device in `gen-deploy --init-login` is for.
            "elevated_session": {"skip_second_factor": True},
        },
        "authentication_backend": {
            # An install without mail delivery cannot offer working password-reset emails.
            "password_reset": {"disable": bool(EDGE)},
            "password_change": {"disable": False},
            "file": {"path": str(data_dir / "users_database.yml"), "watch": True,
                     "search": {"case_insensitive": True}},
        },
        "access_control": {"default_policy": "deny", "rules": rules},
        "session": {
            # Use a distinct login cookie name so a cookie scoped to a former parent domain cannot
            # shadow the new session.
            "name": SESSION_COOKIE,
            "same_site": "lax",
            # Persist browser logins for the configured inactivity and remember-me intervals.
            "inactivity": "1d",
            "expiration": "7d",
            "remember_me": "1M",
            # One entry per domain. Authelia keeps a session per cookie
            # domain: the same user, the same users file, one login per
            # domain per device (per month, with remember_me), and a passkey
            # is bound to the domain it was enrolled on.
            "cookies": cookies,
            # Persist Authelia sessions across service restarts and reboots in
            # the private Unix-socket Redis service (loam-authelia-redis.service).
            "redis": {"host": str(AUTHELIA_REDIS_SOCKET), "port": 0},
        },
        "regulation": {"max_retries": 5, "find_time": "2m", "ban_time": "10m"},
        "storage": {"local": {"path": str(data_dir / "db.sqlite3")}},
        # The file notifier is Authelia's test-only notifier and it is the
        # right one here: no mail leaves this box. A password reset or a
        # one-time code lands in this file, readable by loam-claim (and the
        # platform engineer on a brief).
        "notifier": {"disable_startup_check": False,
                     "filesystem": {"filename": str(data_dir / "notification.txt")}},
    }
    header = (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.authelia_config).\n"
        "# Do not edit. No secret is in this file: the three Authelia needs are\n"
        f"# environment variables from {AUTHELIA_SECRETS} (root-only), and the\n"
        f"# users file with its argon2id hash lives in {data_dir}.\n"
    )
    return header + yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)


def authelia_redis_unit() -> str:
    """`loam-authelia-redis.service`: private Unix-socket Redis (or Valkey)
    session store for Authelia, keeping remembered sessions alive across
    Authelia restarts and box reboots with no TCP listener and no Docker."""
    server = redis_server_bin()
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.authelia_redis_unit).\n"
        "# Do not edit. Private Unix-socket session store for loam-authelia.service:\n"
        "# mode 0600 owned by loam-authelia, no network socket, flushes dump.rdb on\n"
        "# clean shutdown so sign-ins survive restarts and reboots.\n"
        "[Unit]\n"
        "Description=Loam: sign-in session store (Redis)\n"
        "After=local-fs.target\n"
        "\n"
        "[Service]\n"
        "Type=notify\n"
        f"User={AUTHELIA_USER}\n"
        f"Group={AUTHELIA_GROUP}\n"
        "UMask=0077\n"
        "RuntimeDirectory=loam-authelia-redis\n"
        "RuntimeDirectoryMode=0750\n"
        "RuntimeDirectoryPreserve=yes\n"
        "StateDirectory=loam-authelia-redis\n"
        "StateDirectoryMode=0700\n"
        f"ExecStart={server} --supervised systemd --port 0 "
        f"--unixsocket {AUTHELIA_REDIS_SOCKET} --unixsocketperm 600 "
        f"--dir {AUTHELIA_REDIS_DIR} --save 60 1 --appendonly no "
        "--maxmemory 48mb --maxmemory-policy volatile-lru\n"
        "Restart=always\n"
        "RestartSec=2s\n"
        "TimeoutStopSec=15s\n"
        "SyslogIdentifier=loam-authelia-redis\n"
        "OOMScoreAdjust=0\n"
        "ProtectSystem=strict\n"
        "ProtectHome=yes\n"
        "PrivateTmp=yes\n"
        "PrivateDevices=yes\n"
        "ProtectKernelTunables=yes\n"
        "ProtectKernelModules=yes\n"
        "ProtectKernelLogs=yes\n"
        "ProtectControlGroups=yes\n"
        "ProtectClock=yes\n"
        "ProtectHostname=yes\n"
        "RestrictNamespaces=yes\n"
        "RestrictSUIDSGID=yes\n"
        "RestrictRealtime=yes\n"
        "LockPersonality=yes\n"
        "CapabilityBoundingSet=\n"
        "AmbientCapabilities=\n"
        "NoNewPrivileges=yes\n"
        "RestrictAddressFamilies=AF_UNIX\n"
        "SystemCallArchitectures=native\n"
        "SystemCallFilter=@system-service\n"
        "SystemCallErrorNumber=EPERM\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def authelia_unit() -> str:
    """`loam-authelia.service`: pinned native Authelia binary running as its
    own unprivileged user on loopback 127.0.0.1:9091, behind Caddy's gate."""
    data_dir = authelia_data_dir()
    mounts = f"RequiresMountsFor={lc.DATA_DIR}\n" if lc.DATA_DIR is not None else ""
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.authelia_unit).\n"
        "# Do not edit. The login service: loopback 127.0.0.1:9091 only, behind\n"
        "# Caddy's forward_auth and the auth.<domain> portal block. Secrets stay\n"
        f"# root-only in {AUTHELIA_SECRETS} (loaded by systemd before dropping to\n"
        f"# {AUTHELIA_USER}).\n"
        "[Unit]\n"
        "Description=Loam: sign-in server (Authelia)\n"
        f"After=network-online.target {AUTHELIA_REDIS_SERVICE_NAME}\n"
        "Wants=network-online.target\n"
        f"Requires={AUTHELIA_REDIS_SERVICE_NAME}\n"
        f"{mounts}"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={AUTHELIA_USER}\n"
        f"Group={AUTHELIA_GROUP}\n"
        "UMask=0077\n"
        "Environment=AUTHELIA_SERVER_DISABLE_HEALTHCHECK=true\n"
        f"EnvironmentFile={AUTHELIA_SECRETS}\n"
        f"ExecStart={AUTHELIA_BIN} --config {AUTHELIA_CONFIG}\n"
        "Restart=always\n"
        "RestartSec=2s\n"
        "TimeoutStopSec=15s\n"
        "SyslogIdentifier=loam-authelia\n"
        "OOMScoreAdjust=0\n"
        "ProtectSystem=strict\n"
        f"ReadWritePaths={data_dir} {AUTHELIA_REDIS_RUN_DIR}\n"
        "ProtectHome=yes\n"
        "PrivateTmp=yes\n"
        "PrivateDevices=yes\n"
        "ProtectKernelTunables=yes\n"
        "ProtectKernelModules=yes\n"
        "ProtectKernelLogs=yes\n"
        "ProtectControlGroups=yes\n"
        "ProtectClock=yes\n"
        "ProtectHostname=yes\n"
        "RestrictNamespaces=yes\n"
        "RestrictSUIDSGID=yes\n"
        "RestrictRealtime=yes\n"
        "LockPersonality=yes\n"
        "CapabilityBoundingSet=\n"
        "AmbientCapabilities=\n"
        "NoNewPrivileges=yes\n"
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK\n"
        "SystemCallArchitectures=native\n"
        "SystemCallFilter=@system-service\n"
        "SystemCallErrorNumber=EPERM\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


# ---------------------------------------------------------------------------
# The browser
# ---------------------------------------------------------------------------

def browser_blocked_origins() -> str:
    """The origin flag: belt, where the wall is the braces.

    Playwright MCP matches `--blocked-origins` against the URL of every
    request the page makes (navigation, fetch, script, image; not a service
    worker's, not a WebSocket's) and aborts a match with
    ERR_BLOCKED_BY_CLIENT before it leaves Chromium. An entry is a host glob
    (`*` is any run of characters but `/`, `{a,b}` alternates, `[` is
    literal), an exact origin, or `scheme://host:*` for every port of one
    host -- though that last form's regex refuses a bracketed IPv6 host, so
    the plain `host:*` glob is used for every port of every loopback
    spelling and `host` alone for the default port. It sees names,
    not the addresses they resolve to, which is why the kernel wall exists;
    but it is the only layer that reaches the container's OWN loopback,
    where the MCP server listens, so the loopback spellings are here on
    every port. (Behind them stands the server's own `--allowed-hosts`
    check, which 403s any Host header but the two it was bound for.) The
    box's public address by number is not listed: Caddy answers a bare-IP
    Host with a 308 to an https URL it holds no certificate for, and every
    other port there is the wall's.
    """
    entries = []
    for host in ("localhost", "127.0.0.1", "[::1]", "0.0.0.0"):
        entries += [host, f"{host}:*"]   # the default port, and every other
    entries += [
        "127.*",
        "10.*",
        "172.{" + ",".join(str(n) for n in range(16, 32)) + "}.*",
        "192.168.*",
        "100.{" + ",".join(str(n) for n in range(64, 128)) + "}.*",
        "169.254.*",
    ]
    return ";".join(entries)


def sight_wall_rules() -> dict[str, list[str]]:
    """The wall as data: chain -> rule specs, in order, without `-A chain`.
    The script appends them; check-drift asks `iptables -C` about each."""
    reject_ranges = [f"-d {cidr} {_REJECT}" for cidr, _ in SIGHT_INTERNAL_RANGES]
    tcp = ",".join(str(p) for p in SIGHT_HOST_TCP_PORTS)
    return {
        SIGHT_WALL_CHAIN: reject_ranges,
        SIGHT_WALL_HOST_CHAIN: [
            "-m conntrack --ctstate ESTABLISHED,RELATED -j RETURN",
            *reject_ranges,
            f"-p tcp -m multiport --dports {tcp} -j RETURN",
            *[f"-p udp --dport {p} -j RETURN" for p in SIGHT_HOST_UDP_PORTS],
            _REJECT,
        ],
    }


def sight_wall_jumps() -> list[tuple[str, str]]:
    """(parent chain, rule spec): the one rule in each built-in path that
    hands the browser subnet's traffic to the wall."""
    return [
        ("DOCKER-USER", f"-s {SIGHT_SUBNET} -j {SIGHT_WALL_CHAIN}"),
        ("INPUT", f"-s {SIGHT_SUBNET} -j {SIGHT_WALL_HOST_CHAIN}"),
    ]


def sight_firewall_script() -> str:
    lines = [
        "#!/bin/sh",
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.sight_firewall_script).",
        "# Do not edit. The wall around the persona browser's network: the",
        f"# {SIGHT_SUBNET} subnet reaches the open web and this box's 80/443 at",
        "# its public address, and nothing else on the box or its bridges.",
        "# Idempotent: each chain is created or flushed and rebuilt, each jump",
        "# is inserted at the top of its built-in chain unless already there.",
        f"# Run by {SIGHT_WALL_SERVICE} after docker.service, which owns",
        "# DOCKER-USER; with no docker there is no chain and this exits 1.",
        "# `ufw reload` flushes every chain here, Docker's included: restart",
        "# docker afterwards and the unit, PartOf it, raises the wall again.",
        "#",
        "# Ranges rejected (from inside the container, before this wall, sshd",
        "# answered on every gateway and 169.254.169.254 connected):",
        *[f"#   {cidr:16} {why}" for cidr, why in SIGHT_INTERNAL_RANGES],
        "set -eu",
        "IPT=iptables",
        "chain() { $IPT -N \"$1\" 2>/dev/null || $IPT -F \"$1\"; }",
        "jump() { $IPT -C \"$@\" 2>/dev/null || $IPT -I \"$@\"; }",
        "",
    ]
    for chain, rules in sight_wall_rules().items():
        lines.append(f"chain {chain}")
        lines += [f"$IPT -A {chain} {rule}" for rule in rules]
        lines.append("")
    lines += [f"jump {parent} {rule}" for parent, rule in sight_wall_jumps()]
    return "\n".join(lines) + "\n"


def sight_firewall_unit() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.sight_firewall_unit).\n"
        "# Do not edit. Raises the wall around the persona browser's network once\n"
        "# docker has created DOCKER-USER; restarts with docker (PartOf) so a\n"
        "# daemon restart, or the docker restart that follows a `ufw reload`,\n"
        "# raises it again. check-drift asks the kernel for every rule.\n"
        "[Unit]\n"
        "Description=Loam: the wall around the persona browser's network\n"
        f"Documentation=file://{lc.ROOT}/deploy/README.md\n"
        "After=docker.service\n"
        "Requires=docker.service\n"
        "PartOf=docker.service\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        f"ExecStart={SIGHT_FIREWALL_SCRIPT}\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target docker.service\n"
    )


def sight_wall_missing() -> list[str]:
    """Every rule of the wall the kernel does not have, as `iptables -C`
    would be asked, plus the unit if it is not enabled. Empty is the wall
    standing. Raises if iptables itself cannot be asked."""
    missing = []
    checks = [(parent, rule) for parent, rule in sight_wall_jumps()]
    for chain, rules in sight_wall_rules().items():
        checks += [(chain, rule) for rule in rules]
    for chain, rule in checks:
        run = _sudo(["iptables", "-w", "5", "-C", chain, *rule.split()])
        if run.returncode != 0:
            err = run.stderr.strip()
            if "Permission denied" in err or "sudo" in err:
                raise DeployError(f"iptables -C: {err}")
            missing.append(f"iptables -A {chain} {rule}")
    run = _sudo(["systemctl", "is-enabled", SIGHT_WALL_SERVICE])
    if run.stdout.strip() != "enabled":
        missing.append(f"{SIGHT_WALL_SERVICE} is {run.stdout.strip() or run.stderr.strip() or 'absent'}, not enabled")
    return missing


# Apply the inbound policy after the broker and browser rules. Preserve established
# connections, SSH listeners, web traffic, required network control traffic and
# configured exceptions. Yield to an existing host firewall per address family.
# Container forwarding follows a separate policy.

INBOUND_DIR = ETC / "inbound"
INBOUND_FIREWALL_SCRIPT = INBOUND_DIR / "firewall.sh"
INBOUND_FIREWALL_UNIT = Path("/etc/systemd/system/loam-inbound-firewall.service")
INBOUND_WALL_SERVICE = "loam-inbound-firewall.service"
INBOUND_REFRESH_SERVICE = "loam-inbound-firewall-refresh.service"
INBOUND_REFRESH_TIMER_NAME = "loam-inbound-firewall-refresh.timer"
INBOUND_REFRESH_UNIT = Path("/etc/systemd/system") / INBOUND_REFRESH_SERVICE
INBOUND_REFRESH_TIMER = Path("/etc/systemd/system") / INBOUND_REFRESH_TIMER_NAME
INBOUND_CHAIN = "LOAM-INBOUND"
INBOUND_TCP = (80, 443)
INBOUND_UDP = (443,)
MODES[INBOUND_FIREWALL_SCRIPT] = 0o755
MODES[loam_broker.FIREWALL_SCRIPT] = 0o755


def inbound_open() -> list[tuple[int, str]]:
    """The owner's extra ports (`firewall.open`, "22000/tcp" or 22000 for
    TCP), checked; a bad entry is a DeployError naming it."""
    raw = lc.get("firewall.open") or []
    if isinstance(raw, (str, int)):
        raw = [raw]
    out = []
    for item in raw:
        m = re.fullmatch(r"\s*(\d{1,5})(?:/(tcp|udp))?\s*", str(item))
        if not m or not 0 < int(m.group(1)) < 65536:
            raise DeployError(f"firewall.open: {item!r} is not a port like 22000 or 22000/udp")
        out.append((int(m.group(1)), m.group(2) or "tcp"))
    return sorted(set(out))


def inbound_managed() -> bool:
    return lc.get("firewall.manage", True) is not False


def inbound_firewall_script() -> str:
    tcp = sorted(set(INBOUND_TCP) | {p for p, proto in inbound_open() if proto == "tcp"})
    udp = sorted(set(INBOUND_UDP) | {p for p, proto in inbound_open() if proto == "udp"})
    sock_units = " ".join(SSH_SOCKET_UNITS)
    sock_cond = " && ".join(f'id != "{u}"' for u in SSH_SOCKET_UNITS)
    svc_cond = " && ".join(f't[i] != "{u}"' for u in sorted(SSH_SERVICE_UNITS))
    lines = [
        "#!/bin/sh",
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.inbound_firewall_script).",
        "# Do not edit; `firewall.open` and `firewall.manage` in loam.toml are the",
        "# knobs. Default-deny inbound: SSH, 80 and 443, ping, replies, and the",
        "# owner's own ports in; everything else dropped. Stands aside, per family,",
        "# for a firewall this server already has (ufw, firewalld, an INPUT policy",
        "# of DROP), and takes its own chain out when it does.",
        "#   firewall.sh          apply (what the boot unit runs; in-place when up)",
        "#   firewall.sh refresh  sync SSH/open ports in place when Loam guards inbound",
        "#   firewall.sh status   one line: guarded by Loam / by <other> / open",
        "set -u",
        "MODE=\"${1:-apply}\"",
        "case \"$MODE\" in",
        "  apply|refresh|status) ;;",
        "  *) echo \"usage: $0 [refresh|status]\" >&2; exit 2 ;;",
        "esac",
        "LOCK_FILE=\"${LOAM_INBOUND_LOCK:-/run/loam-inbound-firewall.lock}\"",
        "PROC_DIR=\"${LOAM_PROC_DIR:-/proc}\"",
        "LOCK_DIR=\"${LOCK_FILE%/*}\"",
        "if [ \"$MODE\" != status ] && [ -z \"${_LOAM_FW_LOCKED:-}\" ] \\",
        "    && command -v flock >/dev/null 2>&1 && [ -d \"$LOCK_DIR\" ] && [ -w \"$LOCK_DIR\" ]; then",
        "  export _LOAM_FW_LOCKED=1",
        "  exec flock -w 10 \"$LOCK_FILE\" \"$0\" \"$@\"",
        "fi",
        f"CHAIN={INBOUND_CHAIN}",
        f"MANAGE={'yes' if inbound_managed() else 'no'}",
        f"TCP=\"{' '.join(map(str, tcp))}\"",
        f"UDP=\"{' '.join(map(str, udp))}\"",
        "SD_TIMEOUT=3",
        "HOST_FW=\"\"",
        "HOST_FW_DONE=0",
        "SSH_PORTS=\"\"",
        "SSH_COMPLETE=0",
        "",
        "run_timed() {",
        "  if command -v timeout >/dev/null 2>&1; then",
        "    { timeout -k 1 \"$SD_TIMEOUT\" \"$@\"; } 2>/dev/null",
        "  else",
        "    \"$@\" 2>/dev/null",
        "  fi",
        "}",
        "",
        "run_systemctl() {",
        "  command -v systemctl >/dev/null 2>&1 || return 127",
        "  run_timed systemctl \"$@\"",
        "}",
        "",
        "parse_ssh_socket_ports() {",
        "  awk '",
        "    function reset() {",
        "      id = \"\"; load = \"\"; active = \"\"; uf = \"\"; triggers = \"\"",
        "      wanted = \"\"; reqby = \"\"; upheld = \"\"; binddev = \"\"; n = 0",
        "    }",
        "    function is_loopback_v6(h) {",
        "      if (h ~ /^(0*:)+0*1$/) return 1",
        "      if (h ~ /^(0*:)+0*ffff:127\\./) return 1",
        "      if (h ~ /^(0*:)+0*ffff:7f[0-9a-f][0-9a-f]:[0-9a-f]+$/) return 1",
        "      if (h ~ /^(0*:)+127\\./) return 1",
        "      return 0",
        "    }",
        "    function flush(   i, ok, nt, t, val, addr, rb, inner, rest, pct, iface, host, port, np, p, no, o, j, v4ok) {",
        f"      if ({sock_cond}) return",
        "      if (load != \"loaded\") return",
        "      nt = split(triggers, t)",
        "      if (nt == 0) return",
        "      for (i = 1; i <= nt; i++) {",
        f"        if ({svc_cond}) return",
        "      }",
        "      ok = 0",
        "      if (active == \"active\" || active == \"activating\" || active == \"reloading\") ok = 1",
        "      else if (uf == \"enabled\" || uf == \"enabled-runtime\") ok = 1",
        "      else if ((uf == \"static\" || uf == \"generated\") && (wanted != \"\" || reqby != \"\" || upheld != \"\")) ok = 1",
        "      if (!ok || binddev == \"lo\") return",
        "      for (i = 1; i <= n; i++) {",
        "        val = listens[i]",
        "        if (length(val) <= 9 || substr(val, length(val) - 8) != \" (Stream)\") continue",
        "        addr = substr(val, 1, length(val) - 9)",
        "        gsub(/^[ \\t]+|[ \\t]+$/, \"\", addr)",
        "        iface = \"\"",
        "        if (substr(addr, 1, 1) == \"[\") {",
        "          rb = index(addr, \"]\")",
        "          if (rb <= 2) continue",
        "          inner = substr(addr, 2, rb - 2)",
        "          rest = substr(addr, rb + 1)",
        "          if (substr(rest, 1, 1) == \"%\") {",
        "            j = index(rest, \":\")",
        "            if (j <= 2) continue",
        "            iface = substr(rest, 2, j - 2)",
        "            rest = substr(rest, j)",
        "          }",
        "          if (substr(rest, 1, 1) != \":\") continue",
        "          port = substr(rest, 2)",
        "          pct = index(inner, \"%\")",
        "          if (pct > 0) {",
        "            if (iface != \"\") continue",
        "            iface = substr(inner, pct + 1)",
        "            inner = substr(inner, 1, pct - 1)",
        "          }",
        "          if (iface == \"lo\") continue",
        "          host = tolower(inner)",
        "          if (host !~ /:/ || host !~ /^[0-9a-f:.]+$/ || host ~ /::.*::/) continue",
        "          if (is_loopback_v6(host)) continue",
        "        } else {",
        "          np = split(addr, p, \":\")",
        "          if (np != 2) continue",
        "          host = p[1]",
        "          port = p[2]",
        "          pct = index(host, \"%\")",
        "          if (pct > 0) {",
        "            iface = substr(host, pct + 1)",
        "            host = substr(host, 1, pct - 1)",
        "          }",
        "          if (iface == \"lo\") continue",
        "          no = split(host, o, \".\")",
        "          if (no != 4) continue",
        "          v4ok = 1",
        "          for (j = 1; j <= 4; j++) {",
        "            if (o[j] !~ /^[0-9]+$/ || o[j] + 0 > 255) v4ok = 0",
        "          }",
        "          if (!v4ok || o[1] + 0 == 127) continue",
        "        }",
        "        if (port ~ /^[0-9]+$/ && port + 0 >= 1 && port + 0 <= 65535) print port + 0",
        "      }",
        "    }",
        "    BEGIN { reset() }",
        "    {",
        "      sub(/\\r$/, \"\")",
        "      if ($0 ~ /^[ \\t]*$/) { flush(); reset(); next }",
        "      eq = index($0, \"=\")",
        "      if (eq <= 1) next",
        "      k = substr($0, 1, eq - 1)",
        "      v = substr($0, eq + 1)",
        "      if (k == \"Id\") id = v",
        "      else if (k == \"LoadState\") load = v",
        "      else if (k == \"ActiveState\") active = v",
        "      else if (k == \"UnitFileState\") uf = v",
        "      else if (k == \"Triggers\") triggers = v",
        "      else if (k == \"WantedBy\") wanted = v",
        "      else if (k == \"RequiredBy\") reqby = v",
        "      else if (k == \"UpheldBy\") upheld = v",
        "      else if (k == \"BindToDevice\") binddev = v",
        "      else if (k == \"Listen\" && v != \"\") listens[++n] = v",
        "    }",
        "    END { flush() }",
        "  '",
        "}",
        "",
        "parse_ss_sshd_listeners() {",
        "  awk '",
        "    function is_loopback_v6(h) {",
        "      if (h ~ /^(0*:)+0*1$/) return 1",
        "      if (h ~ /^(0*:)+0*ffff:127\\./) return 1",
        "      if (h ~ /^(0*:)+0*ffff:7f[0-9a-f][0-9a-f]:[0-9a-f]+$/) return 1",
        "      if (h ~ /^(0*:)+127\\./) return 1",
        "      return 0",
        "    }",
        "    function last_colon(s,   i) {",
        "      for (i = length(s); i >= 1; i--) {",
        "        if (substr(s, i, 1) == \":\") return i",
        "      }",
        "      return 0",
        "    }",
        "    {",
        "      sub(/\\r$/, \"\")",
        "      if (NF < 4) next",
        "      rest_u = $0",
        "      found_sshd = 0",
        "      pids = \"\"",
        "      missing_pid = 0",
        "      while (match(rest_u, /\\(\"sshd\",[^)]*\\)/)) {",
        "        found_sshd = 1",
        "        entry = substr(rest_u, RSTART, RLENGTH)",
        "        rest_u = substr(rest_u, RSTART + RLENGTH)",
        "        if (match(entry, /pid=[0-9]+/)) {",
        "          pid = substr(entry, RSTART + 4, RLENGTH - 4)",
        "          pids = (pids == \"\" ? pid : pids \" \" pid)",
        "        } else {",
        "          missing_pid = 1",
        "        }",
        "      }",
        "      if (!found_sshd) next",
        "      addr = $4",
        "      iface = \"\"",
        "      if (substr(addr, 1, 1) == \"[\") {",
        "        rb = index(addr, \"]\")",
        "        if (rb <= 2) next",
        "        inner = substr(addr, 2, rb - 2)",
        "        rest = substr(addr, rb + 1)",
        "        if (substr(rest, 1, 1) == \"%\") {",
        "          j = index(rest, \":\")",
        "          if (j <= 2) next",
        "          iface = substr(rest, 2, j - 2)",
        "          rest = substr(rest, j)",
        "        }",
        "        if (substr(rest, 1, 1) != \":\") next",
        "        port = substr(rest, 2)",
        "        pct = index(inner, \"%\")",
        "        if (pct > 0) {",
        "          if (iface != \"\") next",
        "          iface = substr(inner, pct + 1)",
        "          inner = substr(inner, 1, pct - 1)",
        "        }",
        "        if (iface == \"lo\") next",
        "        host = tolower(inner)",
        "        if (host !~ /:/ || host !~ /^[0-9a-f:.]+$/ || host ~ /::.*::/) next",
        "        if (is_loopback_v6(host)) next",
        "      } else {",
        "        lc = last_colon(addr)",
        "        if (lc <= 1) next",
        "        host = substr(addr, 1, lc - 1)",
        "        port = substr(addr, lc + 1)",
        "        pct = index(host, \"%\")",
        "        if (pct > 0) {",
        "          iface = substr(host, pct + 1)",
        "          host = substr(host, 1, pct - 1)",
        "        }",
        "        if (iface == \"lo\") next",
        "        if (host == \"*\") {",
        "          # dual-stack wildcard listener",
        "        } else if (index(host, \":\") > 0) {",
        "          host = tolower(host)",
        "          if (host !~ /^[0-9a-f:.]+$/ || host ~ /::.*::/) next",
        "          if (is_loopback_v6(host)) next",
        "        } else {",
        "          no = split(host, o, \".\")",
        "          if (no != 4) next",
        "          v4ok = 1",
        "          for (j = 1; j <= 4; j++) {",
        "            if (o[j] !~ /^[0-9]+$/ || o[j] + 0 > 255) v4ok = 0",
        "          }",
        "          if (!v4ok || o[1] + 0 == 127) next",
        "        }",
        "      }",
        "      if (port ~ /^[0-9]+$/ && port + 0 >= 1 && port + 0 <= 65535) {",
        "        if (missing_pid) pids = (pids == \"\" ? \"?\" : pids \" ?\")",
        "        print (port + 0) \" \" pids",
        "      }",
        "    }",
        "  '",
        "}",
        "",
        "classify_sshd_pid() {  # $1 = numeric pid -> daemon | session | unknown",
        "  pid=\"$1\"",
        "  st_file=\"$PROC_DIR/$pid/status\"",
        "  cmd_file=\"$PROC_DIR/$pid/cmdline\"",
        "  if [ ! -r \"$st_file\" ] || [ ! -r \"$cmd_file\" ]; then",
        "    echo unknown; return 0",
        "  fi",
        "  {",
        "    IFS= read -r euid",
        "    IFS= read -r ppid",
        "  } <<EOF",
        "$(awk '/^Uid:[ \\t]/{euid=$3} /^PPid:[ \\t]/{ppid=$2} END{print euid; print ppid}' \"$st_file\" 2>/dev/null)",
        "EOF",
        "  case \"$euid\" in",
        "    \"\"|*[!0-9]*) echo unknown; return 0 ;;",
        "  esac",
        "  if [ \"$euid\" -ne 0 ]; then",
        "    echo session; return 0",
        "  fi",
        "  ppid_comm=\"\"",
        "  case \"$ppid\" in",
        "    \"\"|*[!0-9]*) ;;",
        "    *)",
        "      if [ \"$ppid\" -gt 1 ] && [ -r \"$PROC_DIR/$ppid/comm\" ]; then",
        "        IFS= read -r ppid_comm < \"$PROC_DIR/$ppid/comm\" 2>/dev/null || ppid_comm=\"\"",
        "      fi",
        "      ;;",
        "  esac",
        "  if command -v tr >/dev/null 2>&1; then",
        "    cmd_lines=$(tr '\\0' '\\n' < \"$cmd_file\" 2>/dev/null) || { echo unknown; return 0; }",
        "  else",
        "    cmd_lines=$(awk 'BEGIN{RS=\"\\0\"} {print}' \"$cmd_file\" 2>/dev/null) || { echo unknown; return 0; }",
        "  fi",
        "  printf '%s\\n' \"$cmd_lines\" | awk -v ppid_comm=\"$ppid_comm\" '",
        "    BEGIN { n = 0 }",
        "    {",
        "      sub(/\\r$/, \"\")",
        "      if ($0 != \"\") arg[++n] = $0",
        "    }",
        "    END {",
        "      if (n == 0) { print \"unknown\"; exit }",
        "      a1 = arg[1]",
        "      sub(/[ \\t]+$/, \"\", a1)",
        "      if (index(a1, \"sshd: \") == 1) {",
        "        if (a1 ~ / \\[listener\\] [0-9]+ of [0-9]+-[0-9]+ startups$/ || index(a1, \"sshd: /\") == 1) {",
        "          print \"daemon\"",
        "        } else {",
        "          print \"session\"",
        "        }",
        "        exit",
        "      }",
        "      if (a1 == \"sshd\" || a1 ~ /\\/sshd$/) {",
        "        take_arg = 0",
        "        for (i = 2; i <= n; i++) {",
        "          tok = arg[i]",
        "          if (take_arg) { take_arg = 0; continue }",
        "          if (tok == \"--\") break",
        "          if (substr(tok, 1, 1) != \"-\" || tok == \"-\") continue",
        "          for (k = 2; k <= length(tok); k++) {",
        "            ch = substr(tok, k, 1)",
        "            if (ch == \"R\" || ch == \"i\") { print \"session\"; exit }",
        "            if (index(\"bcCEfghopu\", ch) > 0) {",
        "              if (k == length(tok)) take_arg = 1",
        "              break",
        "            }",
        "          }",
        "        }",
        "        if (ppid_comm == \"sshd\") { print \"session\"; exit }",
        "        print \"daemon\"",
        "        exit",
        "      }",
        "      print \"unknown\"",
        "    }",
        "  '",
        "}",
        "",
        "read_ssh_ports() {",
        "  [ -n \"$SSH_PORTS\" ] && return 0",
        "  SSH_COMPLETE=1",
        "  sshd_ok=0",
        "  sshd_ports=\"\"",
        "  if command -v sshd >/dev/null 2>&1; then",
        "    if sshd_out=$(run_timed sshd -T); then",
        "      sshd_ports=$(printf '%s\\n' \"$sshd_out\" | awk '$1==\"port\" && $2 ~ /^[0-9]+$/ && $2+0>=1 && $2+0<=65535 {print $2+0}')",
        "      [ -n \"$sshd_ports\" ] && sshd_ok=1",
        "    fi",
        "  fi",
        "  [ \"$sshd_ok\" -eq 1 ] || SSH_COMPLETE=0",
        "",
        "  ss_ok=0",
        "  ss_ports=\"\"",
        "  if command -v ss >/dev/null 2>&1; then",
        "    if ss_out=$(run_timed ss -Hltnp); then",
        "      ss_ok=1",
        "      ss_candidates=$(printf '%s\\n' \"$ss_out\" | parse_ss_sshd_listeners)",
        "      if [ -n \"$ss_candidates\" ]; then",
        "        while IFS= read -r line; do",
        "          [ -n \"$line\" ] || continue",
        "          set -- $line",
        "          p=\"$1\"; shift",
        "          line_daemon=0",
        "          line_unknown=0",
        "          for pid in \"$@\"; do",
        "            if [ \"$pid\" = \"?\" ]; then",
        "              line_unknown=1",
        "              continue",
        "            fi",
        "            cls=$(classify_sshd_pid \"$pid\")",
        "            if [ \"$cls\" = daemon ]; then",
        "              line_daemon=1",
        "              break",
        "            elif [ \"$cls\" != session ]; then",
        "              line_unknown=1",
        "            fi",
        "          done",
        "          if [ \"$line_daemon\" -eq 1 ]; then",
        "            ss_ports=\"${ss_ports:+$ss_ports",
        "}$p\"",
        "          elif [ \"$line_unknown\" -eq 1 ]; then",
        "            ss_ok=0",
        "          fi",
        "        done <<EOF",
        "$ss_candidates",
        "EOF",
        "      fi",
        "    fi",
        "  fi",
        "  [ \"$ss_ok\" -eq 1 ] || SSH_COMPLETE=0",
        "",
        "  sock_ok=0",
        "  sock_ports=\"\"",
        f"  if sock_out=$(run_systemctl show {sock_units} \\",
        "      -p Id -p LoadState -p ActiveState -p UnitFileState \\",
        "      -p Triggers -p WantedBy -p RequiredBy -p UpheldBy \\",
        "      -p BindToDevice -p Listen); then",
        "    if printf '%s\\n' \"$sock_out\" | grep -q '^Id='; then",
        "      sock_ok=1",
        "      sock_ports=$(printf '%s\\n' \"$sock_out\" | parse_ssh_socket_ports)",
        "    fi",
        "  fi",
        "  [ \"$sock_ok\" -eq 1 ] || SSH_COMPLETE=0",
        "",
        "  SSH_PORTS=$({",
        "    echo 22",
        "    [ -n \"$sshd_ports\" ] && printf '%s\\n' \"$sshd_ports\"",
        "    [ -n \"$ss_ports\" ] && printf '%s\\n' \"$ss_ports\"",
        "    [ -n \"$sock_ports\" ] && printf '%s\\n' \"$sock_ports\"",
        "  } | grep -E '^[0-9]+$' | sort -un | awk '{printf \"%s%s\", (NR>1?\" \":\"\"), $0}')",
        "}",
        "",
        "host_fw() {",
        "  [ \"$HOST_FW_DONE\" -eq 1 ] && return 0",
        "  HOST_FW_DONE=1",
        "  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active'; then",
        "    HOST_FW=ufw; return 0; fi",
        "  if run_systemctl is-active --quiet firewalld; then",
        "    HOST_FW=firewalld; return 0; fi",
        "}",
        "",
        "other() {  # who else guards this family's inbound, if anyone",
        "  if [ -n \"$HOST_FW\" ]; then echo \"$HOST_FW\"; return; fi",
        "  if $1 -w 5 -S INPUT 2>/dev/null | grep -q '^-P INPUT DROP'; then",
        "    echo own-rules; return; fi",
        "}",
        "",
        "remove() {",
        "  while $1 -w 5 -C INPUT -j $CHAIN 2>/dev/null; do $1 -w 5 -D INPUT -j $CHAIN; done",
        "  $1 -w 5 -F $CHAIN 2>/dev/null; $1 -w 5 -X $CHAIN 2>/dev/null",
        "  return 0",
        "}",
        "",
        "inspect_input() {",
        "  awk -v chain=\"$1\" '",
        "    BEGIN { cnt = 0; last = 0 }",
        "    {",
        "      sub(/\\r$/, \"\")",
        "      if ($0 == \"\" || index($0, \"-P \") == 1) next",
        "      if ($0 == \"-A INPUT -j \" chain) { cnt++; last = 1 }",
        "      else { last = 0 }",
        "    }",
        "    END { print cnt; print last }",
        "  '",
        "}",
        "",
        "inspect_chain() {",
        "  awk -v chain=\"$1\" -v icmp=\"$2\" '",
        "    BEGIN {",
        "      n = 0; drop_at = 0; drop_cnt = 0",
        "      has_lo = 0; has_est = 0; has_inv = 0; has_icmp = 0; has_dhcp = 0",
        "      seen_port = 0; base_after_port = 0; bad = 0",
        "      tcp_n = 0; udp_n = 0",
        "    }",
        "    {",
        "      sub(/\\r$/, \"\")",
        "      if ($0 == \"\" || $0 == \"-N \" chain) next",
        "      if (index($0, \"-A \" chain \" \") != 1) { bad = 1; next }",
        "      n++",
        "      rest = substr($0, length(\"-A \" chain \" \") + 1)",
        "      if (rest == \"-j DROP\") {",
        "        drop_at = n; drop_cnt++",
        "        next",
        "      }",
        "      if (rest == \"-i lo -j ACCEPT\") {",
        "        has_lo++; if (seen_port) base_after_port = 1; next",
        "      }",
        "      if (rest == \"-m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT\" ||",
        "          rest == \"-m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT\") {",
        "        has_est++; if (seen_port) base_after_port = 1; next",
        "      }",
        "      if (rest == \"-m conntrack --ctstate INVALID -j DROP\") {",
        "        has_inv++; if (seen_port) base_after_port = 1; next",
        "      }",
        "      if ((icmp == \"icmp\" && (rest == \"-p icmp -j ACCEPT\" || rest == \"-p icmp -m icmp -j ACCEPT\")) ||",
        "          (icmp != \"icmp\" && (rest == \"-p ipv6-icmp -j ACCEPT\" || rest == \"-p icmpv6 -j ACCEPT\" || rest == \"-p ipv6-icmp -m ipv6-icmp -j ACCEPT\" || rest == \"-p icmpv6 -m icmpv6 -j ACCEPT\"))) {",
        "        has_icmp++; if (seen_port) base_after_port = 1; next",
        "      }",
        "      if (icmp == \"icmp\" &&",
        "          (rest == \"-p udp -m udp --sport 67 --dport 68 -j ACCEPT\" ||",
        "           rest == \"-p udp --sport 67 --dport 68 -j ACCEPT\")) {",
        "        has_dhcp++; if (seen_port) base_after_port = 1; next",
        "      }",
        "      if (icmp != \"icmp\" &&",
        "          (rest == \"-p udp -m udp --sport 547 --dport 546 -j ACCEPT\" ||",
        "           rest == \"-p udp --sport 547 --dport 546 -j ACCEPT\")) {",
        "        has_dhcp++; if (seen_port) base_after_port = 1; next",
        "      }",
        "      if (rest ~ /^-p tcp (-m tcp )?--dport [0-9]+ -j ACCEPT$/) {",
        "        seen_port = 1",
        "        nf = split(rest, f, \" \")",
        "        p = f[nf - 2] + 0",
        "        if (p >= 1 && p <= 65535) {",
        "          if (!tcp_cnt[p]) tcp_list[++tcp_n] = p",
        "          tcp_cnt[p]++",
        "        } else { bad = 1 }",
        "        next",
        "      }",
        "      if (rest ~ /^-p udp (-m udp )?--dport [0-9]+ -j ACCEPT$/) {",
        "        seen_port = 1",
        "        nf = split(rest, f, \" \")",
        "        p = f[nf - 2] + 0",
        "        if (p >= 1 && p <= 65535) {",
        "          if (!udp_cnt[p]) udp_list[++udp_n] = p",
        "          udp_cnt[p]++",
        "        } else { bad = 1 }",
        "        next",
        "      }",
        "      bad = 1",
        "    }",
        "    END {",
        "      intact = (!bad && n >= 6 && drop_cnt == 1 && drop_at == n &&",
        "                !base_after_port &&",
        "                has_lo == 1 && has_est == 1 && has_inv == 1 &&",
        "                has_icmp == 1 && has_dhcp == 1) ? 1 : 0",
        "      cur_tcp = \"\"; dup_tcp = \"\"",
        "      for (i = 1; i <= tcp_n; i++) {",
        "        p = tcp_list[i]",
        "        cur_tcp = (cur_tcp == \"\" ? p : cur_tcp \" \" p)",
        "        for (k = 2; k <= tcp_cnt[p]; k++) dup_tcp = (dup_tcp == \"\" ? p : dup_tcp \" \" p)",
        "      }",
        "      cur_udp = \"\"; dup_udp = \"\"",
        "      for (i = 1; i <= udp_n; i++) {",
        "        p = udp_list[i]",
        "        cur_udp = (cur_udp == \"\" ? p : cur_udp \" \" p)",
        "        for (k = 2; k <= udp_cnt[p]; k++) dup_udp = (dup_udp == \"\" ? p : dup_udp \" \" p)",
        "      }",
        "      print intact",
        "      print drop_at",
        "      print cur_tcp",
        "      print dup_tcp",
        "      print cur_udp",
        "      print dup_udp",
        "    }",
        "  '",
        "}",
        "",
        "populate_chain() {  # $1=\"iptables -w 5\", $2=target chain, $3=icmp proto",
        "  T=\"$1\"; C=\"$2\"; ICMP=\"$3\"",
        "  $T -A \"$C\" -i lo -j ACCEPT || return 1",
        "  $T -A \"$C\" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT || return 1",
        "  $T -A \"$C\" -m conntrack --ctstate INVALID -j DROP || return 1",
        "  $T -A \"$C\" -p \"$ICMP\" -j ACCEPT || return 1",
        "  if [ \"$ICMP\" = icmp ]; then",
        "    $T -A \"$C\" -p udp --sport 67 --dport 68 -j ACCEPT || return 1",
        "  else",
        "    $T -A \"$C\" -p udp --sport 547 --dport 546 -j ACCEPT || return 1",
        "  fi",
        "  for P in $WANT_TCP; do $T -A \"$C\" -p tcp --dport \"$P\" -j ACCEPT || return 1; done",
        "  for P in $WANT_UDP; do $T -A \"$C\" -p udp --dport \"$P\" -j ACCEPT || return 1; done",
        "  $T -A \"$C\" -j DROP || return 1",
        "}",
        "",
        "sync_or_build() {  # $1 iptables or ip6tables, $2 the ICMP protocol name",
        "  T=\"$1 -w 5\"",
        "  read_ssh_ports",
        "  WANT_TCP=$(printf '%s\\n' $SSH_PORTS $TCP | grep -E '^[0-9]+$' | sort -un | awk '{printf \"%s%s\", (NR>1?\" \":\"\"), $0}')",
        "  WANT_UDP=$(printf '%s\\n' $UDP | grep -E '^[0-9]+$' | sort -un | awk '{printf \"%s%s\", (NR>1?\" \":\"\"), $0}')",
        "  IN_RULES=$($T -S INPUT 2>/dev/null) || return 1",
        "  {",
        "    IFS= read -r IN_JUMPS",
        "    IFS= read -r IN_LAST",
        "  } <<EOF",
        "$(printf '%s\\n' \"$IN_RULES\" | inspect_input \"$CHAIN\")",
        "EOF",
        "  CUR=$($T -S $CHAIN 2>/dev/null || true)",
        "  {",
        "    IFS= read -r INTACT",
        "    IFS= read -r DROP_POS",
        "    IFS= read -r CUR_TCP",
        "    IFS= read -r DUP_TCP",
        "    IFS= read -r CUR_UDP",
        "    IFS= read -r DUP_UDP",
        "  } <<EOF",
        "$(printf '%s\\n' \"$CUR\" | inspect_chain \"$CHAIN\" \"$2\")",
        "EOF",
        "  if [ \"$INTACT\" -eq 1 ]; then",
        "    ADD_TCP=\"\"",
        "    for P in $WANT_TCP; do",
        "      case \" $CUR_TCP \" in *\" $P \"*) ;; *) ADD_TCP=\"${ADD_TCP:+$ADD_TCP }$P\" ;; esac",
        "    done",
        "    DEL_TCP=\"\"",
        "    if [ \"$SSH_COMPLETE\" -eq 1 ]; then",
        "      for P in $CUR_TCP; do",
        "        case \" $WANT_TCP \" in *\" $P \"*) ;; *) DEL_TCP=\"${DEL_TCP:+$DEL_TCP }$P\" ;; esac",
        "      done",
        "    fi",
        "    ADD_UDP=\"\"",
        "    for P in $WANT_UDP; do",
        "      case \" $CUR_UDP \" in *\" $P \"*) ;; *) ADD_UDP=\"${ADD_UDP:+$ADD_UDP }$P\" ;; esac",
        "    done",
        "    DEL_UDP=\"\"",
        "    for P in $CUR_UDP; do",
        "      case \" $WANT_UDP \" in *\" $P \"*) ;; *) DEL_UDP=\"${DEL_UDP:+$DEL_UDP }$P\" ;; esac",
        "    done",
        "    FIX_JUMP=0",
        "    if [ \"$IN_JUMPS\" -ne 1 ] || [ \"$IN_LAST\" -ne 1 ]; then FIX_JUMP=1; fi",
        "    if [ -z \"$ADD_TCP\" ] && [ -z \"$DEL_TCP\" ] && [ -z \"$DUP_TCP\" ] \\",
        "        && [ -z \"$ADD_UDP\" ] && [ -z \"$DEL_UDP\" ] && [ -z \"$DUP_UDP\" ] \\",
        "        && [ \"$FIX_JUMP\" -eq 0 ]; then",
        "      return 0",
        "    fi",
        "    # Add new ports before DROP first so no live or new SSH port is ever closed.",
        "    for P in $ADD_TCP; do",
        "      $T -I $CHAIN \"$DROP_POS\" -p tcp --dport \"$P\" -j ACCEPT || return 1",
        "      DROP_POS=$((DROP_POS + 1))",
        "    done",
        "    for P in $ADD_UDP; do",
        "      $T -I $CHAIN \"$DROP_POS\" -p udp --dport \"$P\" -j ACCEPT || return 1",
        "      DROP_POS=$((DROP_POS + 1))",
        "    done",
        "    for P in $DEL_TCP; do",
        "      while $T -C $CHAIN -p tcp --dport \"$P\" -j ACCEPT 2>/dev/null; do",
        "        $T -D $CHAIN -p tcp --dport \"$P\" -j ACCEPT || return 1",
        "      done",
        "    done",
        "    for P in $DUP_TCP; do",
        "      case \" $DEL_TCP \" in *\" $P \"*) continue ;; esac",
        "      $T -D $CHAIN -p tcp --dport \"$P\" -j ACCEPT || return 1",
        "    done",
        "    for P in $DEL_UDP; do",
        "      while $T -C $CHAIN -p udp --dport \"$P\" -j ACCEPT 2>/dev/null; do",
        "        $T -D $CHAIN -p udp --dport \"$P\" -j ACCEPT || return 1",
        "      done",
        "    done",
        "    for P in $DUP_UDP; do",
        "      case \" $DEL_UDP \" in *\" $P \"*) continue ;; esac",
        "      $T -D $CHAIN -p udp --dport \"$P\" -j ACCEPT || return 1",
        "    done",
        "    if [ \"$FIX_JUMP\" -eq 1 ]; then",
        "      # Append before deleting old jumps so INPUT always carries a jump to CHAIN.",
        "      $T -A INPUT -j $CHAIN || return 1",
        "      i=0",
        "      while [ \"$i\" -lt \"$IN_JUMPS\" ]; do",
        "        $T -D INPUT -j $CHAIN || return 1",
        "        i=$((i + 1))",
        "      done",
        "    fi",
        "    note=\"\"",
        "    for P in $ADD_TCP; do note=\"${note:+$note,}+tcp:$P\"; done",
        "    for P in $ADD_UDP; do note=\"${note:+$note,}+udp:$P\"; done",
        "    for P in $DEL_TCP; do note=\"${note:+$note,}-tcp:$P\"; done",
        "    for P in $DEL_UDP; do note=\"${note:+$note,}-udp:$P\"; done",
        "    if [ -n \"$DUP_TCP$DUP_UDP\" ]; then note=\"${note:+$note,}dedup\"; fi",
        "    if [ \"$FIX_JUMP\" -eq 1 ]; then note=\"${note:+$note,}jump\"; fi",
        "    CHANGE_NOTE=\"$note\"",
        "    return 0",
        "  fi",
        "  if [ \"$IN_JUMPS\" -eq 0 ]; then",
        "    # Fresh chain (not yet jumped to from INPUT): populate fully before linking.",
        "    $T -N $CHAIN 2>/dev/null || $T -F $CHAIN",
        "    populate_chain \"$T\" \"$CHAIN\" \"$2\" || return 1",
        "    $T -A INPUT -j $CHAIN || return 1",
        "    CHANGE_NOTE=\"built\"",
        "    return 0",
        "  fi",
        "  # Existing live chain is malformed: stage a complete replacement before swapping.",
        "  if [ \"$SSH_COMPLETE\" -eq 0 ] && [ -n \"$CUR_TCP\" ]; then",
        "    WANT_TCP=$(printf '%s\\n' $WANT_TCP $CUR_TCP | grep -E '^[0-9]+$' | sort -un | awk '{printf \"%s%s\", (NR>1?\" \":\"\"), $0}')",
        "  fi",
        "  TMP_CHAIN=\"${CHAIN}-NEW\"",
        "  while $T -C INPUT -j \"$TMP_CHAIN\" 2>/dev/null; do $T -D INPUT -j \"$TMP_CHAIN\"; done",
        "  $T -N \"$TMP_CHAIN\" 2>/dev/null || $T -F \"$TMP_CHAIN\"",
        "  populate_chain \"$T\" \"$TMP_CHAIN\" \"$2\" || return 1",
        "  $T -A INPUT -j \"$TMP_CHAIN\" || return 1",
        "  while $T -C INPUT -j $CHAIN 2>/dev/null; do $T -D INPUT -j $CHAIN || return 1; done",
        "  $T -F $CHAIN 2>/dev/null; $T -X $CHAIN 2>/dev/null",
        "  $T -E \"$TMP_CHAIN\" $CHAIN || return 1",
        "  CHANGE_NOTE=\"rebuilt\"",
        "}",
        "",
        "said=\"\"",
        "changed=\"\"",
        "for FAM in iptables ip6tables; do",
        "  command -v $FAM >/dev/null 2>&1 || continue",
        "  [ $FAM = iptables ] && ICMP=icmp || ICMP=ipv6-icmp",
        "  [ $FAM = iptables ] && V=IPv4 || V=IPv6",
        "  if [ \"$MODE\" = status ]; then",
        "    if $FAM -w 5 -C INPUT -j $CHAIN 2>/dev/null; then said=\"$said $V:loam\"",
        "    else host_fw; o=$(other $FAM); said=\"$said $V:${o:-open}\"; fi",
        "    continue",
        "  fi",
        "  if [ \"$MODE\" = refresh ]; then",
        "    [ \"$MANAGE\" = no ] && continue",
        "    $FAM -w 5 -C INPUT -j $CHAIN 2>/dev/null || continue",
        "    host_fw",
        "    o=$(other $FAM)",
        "    if [ -n \"$o\" ]; then",
        "      remove $FAM",
        "      changed=\"$changed $V:stood-aside($o)\"",
        "    else",
        "      CHANGE_NOTE=\"\"",
        "      sync_or_build $FAM $ICMP || exit 1",
        "      [ -n \"$CHANGE_NOTE\" ] && changed=\"$changed $V:$CHANGE_NOTE\"",
        "    fi",
        "    continue",
        "  fi",
        "  if [ \"$MANAGE\" = no ]; then remove $FAM; said=\"$said $V:off\"; continue; fi",
        "  host_fw",
        "  o=$(other $FAM)",
        "  if [ -n \"$o\" ]; then remove $FAM; said=\"$said $V:$o\"",
        "  else",
        "    CHANGE_NOTE=\"\"",
        "    sync_or_build $FAM $ICMP || exit 1",
        "    said=\"$said $V:loam\"",
        "  fi",
        "done",
        "if [ \"$MODE\" = refresh ]; then",
        "  if [ -n \"$changed\" ]; then echo \"inbound refresh:$changed\"; fi",
        "else",
        "  echo \"inbound:$said\"",
        "fi",
        "exit 0",
    ]
    return "\n".join(lines) + "\n"


def inbound_firewall_unit() -> str:
    if lc.DATA_DIR is not None:
        # On a `--data-dir` install, `/etc/loam/inbound/firewall.sh` lives on
        # the data disk. Ordering after `loam-data-disk.service` (without
        # `Before=network-pre.target`) prevents a detached volume from stalling
        # networking/SSH during boot while still raising the wall before
        # Docker, Caddy, the app, claim helper or user manager bind any port.
        return (
            "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.inbound_firewall_unit).\n"
            "# Do not edit. Raises the default-deny wall on this server's own ports\n"
            "# at boot once the data disk is mounted, before Loam's listeners start,\n"
            "# and stands aside for a firewall the server already has.\n"
            "[Unit]\n"
            "Description=Loam: default-deny inbound, SSH, 80 and 443 open\n"
            f"Documentation=file://{lc.ROOT}/deploy/README.md\n"
            "DefaultDependencies=no\n"
            "After=local-fs.target loam-data-disk.service ufw.service firewalld.service\n"
            "Requires=loam-data-disk.service\n"
            "Before=docker.service caddy.service loam-app@.service loam-authelia.service loam-claim.service loam-user-manager.service shutdown.target\n"
            "Conflicts=shutdown.target\n"
            "\n"
            "[Service]\n"
            "Type=oneshot\n"
            "RemainAfterExit=yes\n"
            f"ExecStart={INBOUND_FIREWALL_SCRIPT}\n"
            "\n"
            "[Install]\n"
            "WantedBy=multi-user.target\n"
        )
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.inbound_firewall_unit).\n"
        "# Do not edit. Raises the default-deny wall on this server's own ports\n"
        "# at boot, before the network is up, and stands aside for a firewall the\n"
        "# server already has (lib/loam_deploy.py, \"The inbound wall\").\n"
        "[Unit]\n"
        "Description=Loam: default-deny inbound, SSH, 80 and 443 open\n"
        f"Documentation=file://{lc.ROOT}/deploy/README.md\n"
        "DefaultDependencies=no\n"
        "After=local-fs.target ufw.service firewalld.service\n"
        "Before=network-pre.target docker.service shutdown.target\n"
        "Wants=network-pre.target\n"
        "Conflicts=shutdown.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        f"ExecStart={INBOUND_FIREWALL_SCRIPT}\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def inbound_firewall_refresh_unit() -> str:
    after = (f"loam-data-disk.service {INBOUND_WALL_SERVICE}"
             if lc.DATA_DIR is not None else INBOUND_WALL_SERVICE)
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.inbound_firewall_refresh_unit).\n"
        "# Do not edit. Triggered every minute by loam-inbound-firewall-refresh.timer\n"
        "# to keep LOAM-INBOUND aligned with SSH port changes (sshd_config,\n"
        "# sshd_config.d, ssh.socket/sshd.socket) in place with no gap. Silent\n"
        "# (LogLevelMax=notice) when nothing changed or when Loam is standing aside.\n"
        "[Unit]\n"
        "Description=Loam: refresh inbound firewall SSH ports\n"
        f"Documentation=file://{lc.ROOT}/deploy/README.md\n"
        f"After={after}\n"
        f"ConditionPathExists={INBOUND_FIREWALL_SCRIPT}\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={INBOUND_FIREWALL_SCRIPT} refresh\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n"
        "SyslogLevel=notice\n"
        "LogLevelMax=notice\n"
    )


def inbound_firewall_refresh_timer() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.inbound_firewall_refresh_timer).\n"
        "# Do not edit. Checks every minute whether SSH's configured or listened\n"
        "# ports changed and updates LOAM-INBOUND in place (no-op and quiet when\n"
        "# unchanged or when another firewall guards inbound).\n"
        "[Unit]\n"
        "Description=Loam: watch SSH ports for the inbound firewall\n"
        f"Documentation=file://{lc.ROOT}/deploy/README.md\n"
        "\n"
        "[Timer]\n"
        "OnActiveSec=1min\n"
        "OnUnitInactiveSec=1min\n"
        "AccuracySec=5s\n"
        "\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def inbound_wall_status() -> str:
    """One line: who guards inbound, per family, as the live script says
    (``inbound: IPv4:loam IPv6:loam``). Empty when the script is absent."""
    if not INBOUND_FIREWALL_SCRIPT.exists():
        return ""
    run = _sudo([str(INBOUND_FIREWALL_SCRIPT), "status"])
    return run.stdout.strip()


def inbound_wall_words(status: str) -> str:
    """The install's and update's one line about the wall, from a status
    or apply line."""
    fams = dict(x.split(":", 1) for x in status.removeprefix("inbound:").split() if ":" in x)
    if not fams:
        return "Inbound firewall: not checked (no iptables here)."
    vals = set(fams.values())
    if vals == {"loam"}:
        return ("Inbound firewall on: only SSH, 80 and 443 reach this server from "
                "outside, so nothing an agent starts is on the open web by accident.")
    if vals == {"off"}:
        return ("Inbound firewall: left off (firewall.manage = false in loam.toml); "
                "this server's ports are as its provider leaves them.")
    if "open" in vals:
        return (f"Inbound firewall: NOT on ({status}); check "
                f"`sudo {INBOUND_FIREWALL_SCRIPT} status`.")
    names = {"own-rules": "its own rules, INPUT policy DROP"}
    others = sorted(names.get(v, v) for v in vals if v not in ("loam", "off"))
    return (f"Inbound firewall: this server's own ({', '.join(others)}) already guards it; "
            "Loam left it as it is.")


def _subid_base(path: Path, name: str = "dockremap") -> int:
    """Base host id for Docker's default user namespace, or 0 if unremapped."""
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split(":")
            if len(parts) >= 3 and parts[0] == name and parts[1].isdigit():
                return int(parts[1])
    except OSError:
        pass
    return 0


def docker_root_owner(subuid: Path = Path("/etc/subuid"),
                      subgid: Path = Path("/etc/subgid")) -> tuple[int, int]:
    """Host (uid, gid) that maps to root (0:0) inside userns-remapped containers."""
    return (_subid_base(subuid), _subid_base(subgid))


def login_data_dir() -> Path | None:
    """Host directory backing `authelia-data` when `storage.data_dir` is set,
    or None on an ordinary install (which lets Docker manage the volume)."""
    if lc.DATA_DIR is None:
        return None
    import loam_data_disk as dd  # noqa: PLC0415
    return dd.login_data_dir(lc.DATA_DIR)


def browser_output_owner(subuid: Path = Path("/etc/subuid"),
                         subgid: Path = Path("/etc/subgid")) -> tuple[int, int]:
    """Host (uid, gid) that maps to `node` (1000:1000) inside loam-browser."""
    return (_subid_base(subuid) + BROWSER_UID,
            _subid_base(subgid) + BROWSER_GID)


def browser_compose() -> str:
    output = str(BROWSER_OUTPUT)
    doc = {
        "name": BROWSER_PROJECT,
        "services": {
            "browser": {
                "image": BROWSER_IMAGE,
                "container_name": BROWSER_PROJECT,
                "restart": "no",
                "working_dir": output,
                "entrypoint": ["node", "/app/cli.js"],
                "command": [
                    "--headless", "--browser", "chromium", "--no-sandbox",
                    "--isolated",
                    # Keep page-advertised WebMCP tools out of the persona's browser tool set.
                    "--no-webmcp",
                    # Write all screenshots and snapshots into the shared host-mounted output
                    # directory and always report their absolute host path on every provider lane.
                    "--ignore-roots",
                    "--output-dir", output,
                    "--file-paths", "absolute",
                    "--output-max-size", str(BROWSER_OUTPUT_MAX_BYTES),
                    "--host", "0.0.0.0", "--port", str(BROWSER_BACKEND_PORT),
                    "--allowed-hosts", BROWSER_ALLOWED_HOSTS,
                    # Use the browser's origin restrictions alongside the kernel network boundary. The
                    # browser policy also covers its own loopback.
                    "--blocked-origins", browser_blocked_origins(),
                ],
                "ports": [f"127.0.0.1:{BROWSER_BACKEND_PORT}:{BROWSER_BACKEND_PORT}"],
                "volumes": [f"{output}:{output}"],
                "networks": ["sight"],
                "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"],
                "ulimits": {"core": 0},
                "shm_size": "256m",
                "mem_limit": "1g",
                "pids_limit": 512,
                "init": True,
            }
        },
        "networks": {
            "sight": {
                "name": SIGHT_NETWORK,
                "ipam": {"config": [{"subnet": SIGHT_SUBNET}]},
            }
        },
    }
    header = ("# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.browser_compose).\n"
              "# Do not edit. One headless Chromium for every persona, on its own\n"
              "# network (`networks`), open to the web and walled off from this box\n"
              "# by firewall.sh beside this file; --blocked-origins is the second layer.\n"
              "# Starts on first browser tool call via loam-browser-proxy.socket and\n"
              "# sleeps after a quiet period with no open browser sessions.\n")
    return header + yaml.safe_dump(doc, sort_keys=False, default_flow_style=False)


def browser_proxy_socket() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.browser_proxy_socket).\n"
        "# Do not edit. Holds 127.0.0.1:8931 at zero standing RAM when no agent\n"
        "# session is connected, waking loam-browser-proxy.service on connect.\n"
        "[Unit]\n"
        "Description=Loam: agents' browser socket (127.0.0.1:8931, wakes on first use)\n"
        "\n"
        "[Socket]\n"
        f"ListenStream=127.0.0.1:{BROWSER_PORT}\n"
        "Backlog=128\n"
        "ReusePort=false\n"
        "\n"
        "[Install]\n"
        "WantedBy=sockets.target\n"
    )


def browser_proxy_unit() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.browser_proxy_unit).\n"
        "# Do not edit. MCP-aware lazy-wake proxy for loam-browser: answers\n"
        "# initialize/tools/list/SSE locally without waking Docker or Chromium,\n"
        "# starts loam-browser on the first tools/call, and puts it (and Docker\n"
        "# when no other container needs it) back to sleep after a quiet period.\n"
        "[Unit]\n"
        "Description=Loam: agents' browser wake proxy\n"
        "After=network.target\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        "Environment=PYTHONPYCACHEPREFIX=/var/cache/loam/pycache\n"
        f"ExecStart=/usr/bin/python3 {lc.ROOT}/bin/browser-proxy\n"
        "Restart=on-failure\n"
        "RestartSec=1s\n"
        "TimeoutStopSec=30\n"
        "MemoryMax=128M\n"
        f"OOMScoreAdjust={lc.CORE_OOM_SCORE_ADJ}\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n"
    )


def docker_idle_unit() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.docker_idle_unit).\n"
        "# Do not edit. At boot, after Docker has created the broker bridge and\n"
        "# raised the firewalls, stops Docker and containerd if no container\n"
        "# needs them (loam-browser starts on demand via loam-browser-proxy.socket).\n"
        "[Unit]\n"
        "Description=Loam: sleep Docker at boot when no container needs it\n"
        f"After=docker.service {SIGHT_WALL_SERVICE} {loam_broker.WALL_SERVICE}\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "Environment=PYTHONPYCACHEPREFIX=/var/cache/loam/pycache\n"
        f"ExecStart=/usr/bin/python3 {lc.ROOT}/bin/browser-proxy --sleep-if-idle\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n"
        "\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def docker_idle_watch_unit() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.docker_idle_watch_unit).\n"
        "# Do not edit. Triggered periodically by loam-docker-idle-watch.timer while\n"
        "# docker.service is active; stops Docker and containerd once no container\n"
        "# needs them and the quiet period has elapsed.\n"
        "[Unit]\n"
        "Description=Loam: sleep idle Docker after quiet period\n"
        f"After=docker.service {SIGHT_WALL_SERVICE} {loam_broker.WALL_SERVICE}\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "Environment=PYTHONPYCACHEPREFIX=/var/cache/loam/pycache\n"
        f"ExecStart=/usr/bin/python3 {lc.ROOT}/bin/browser-proxy --sleep-if-idle --after-idle\n"
        "StandardOutput=journal\n"
        "StandardError=journal\n"
    )


def docker_idle_watch_timer() -> str:
    return (
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.docker_idle_watch_timer).\n"
        "# Do not edit. Active only while docker.service is active: checks every minute\n"
        "# and puts Docker and containerd back to sleep once no container needs them\n"
        "# and the quiet period has elapsed (zero wakeups while Docker is asleep).\n"
        "[Unit]\n"
        "Description=Loam: watch active Docker and sleep it once idle\n"
        "BindsTo=docker.service\n"
        "After=docker.service\n"
        "\n"
        "[Timer]\n"
        "OnActiveSec=1min\n"
        "OnUnitInactiveSec=1min\n"
        "AccuracySec=15s\n"
        "\n"
        "[Install]\n"
        "WantedBy=docker.service\n"
    )


# ---------------------------------------------------------------------------
# The deploy command's sudoers file
# ---------------------------------------------------------------------------

# The unix user a project engineer's job runs as. Today that is the box's user,
# the same user as everything else on the box, and that user already holds
# `NOPASSWD: ALL` from /etc/sudoers.d/loam-engineer -- so the lines rendered
# below grant nothing that user does not have, and a project engineer's job
# cannot use them anyway: its unit carries NoNewPrivileges. The file is
# rendered now so the SHAPE is generated, drift-checked and read by the next
# decision (a unix user per project, or one for all projects), which is the
# only thing that makes "this command, this app, nothing else" bind.
PROJECT_USER = lc.USER


def sudoers() -> str:
    lines = [
        "# GENERATED by agents/bin/gen-deploy (lib/loam_deploy.sudoers). Do not",
        "# edit. One alias per deployment record: bin/deploy, that app's name,",
        "# and whatever verb follows. The command validates its own arguments;",
        "# the alias is what stops one project from deploying another.",
        "#",
        f"# Inert while every job runs as {PROJECT_USER}, which holds NOPASSWD: ALL",
        "# in loam-engineer and whose project jobs run under NoNewPrivileges. See",
        "# deploy/README.md, 'The deploy loop'.",
        "",
    ]
    for app in records():
        if app.checkout is None:
            continue
        alias = "LOAM_DEPLOY_" + re.sub(r"[^A-Z0-9]", "_", app.name.upper())
        lines.append(f"Cmnd_Alias {alias} = {DEPLOY_BIN} {app.name} *")
        lines.append(f"{PROJECT_USER} ALL=(root) NOPASSWD: {alias}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Everything at once, for the generator and the drift check
# ---------------------------------------------------------------------------

def generated(today: dt.date | None = None) -> dict[Path, str]:
    return {
        loam_broker.FIREWALL_SCRIPT: (Path(__file__).resolve().parents[1] / "broker/firewall.sh").read_text(),
        CADDYFILE: caddyfile(today),
        DAEMON_JSON: daemon_json(),
        AUTHELIA_CONFIG: authelia_config(),
        AUTHELIA_UNIT: authelia_unit(),
        AUTHELIA_REDIS_UNIT: authelia_redis_unit(),
        BROWSER_COMPOSE: browser_compose(),
        BROWSER_PROXY_SOCKET: browser_proxy_socket(),
        BROWSER_PROXY_UNIT: browser_proxy_unit(),
        DOCKER_IDLE_UNIT: docker_idle_unit(),
        DOCKER_IDLE_WATCH_UNIT: docker_idle_watch_unit(),
        DOCKER_IDLE_WATCH_TIMER: docker_idle_watch_timer(),
        SIGHT_FIREWALL_SCRIPT: sight_firewall_script(),
        SIGHT_FIREWALL_UNIT: sight_firewall_unit(),
        INBOUND_FIREWALL_SCRIPT: inbound_firewall_script(),
        INBOUND_FIREWALL_UNIT: inbound_firewall_unit(),
        INBOUND_REFRESH_UNIT: inbound_firewall_refresh_unit(),
        INBOUND_REFRESH_TIMER: inbound_firewall_refresh_timer(),
        SUDOERS: sudoers(),
        PREVIEW_SYSCTL: preview_sysctl(),
        SERVICE_UNIT: service_unit(),
        **login_files(),
    }


def static_roots() -> list[Path]:
    """Directories the proxy serves. gen-deploy makes sure they exist."""
    return [a.static_root for a in records() if a.static_root is not None]


# ---------------------------------------------------------------------------
# What is live, for check-drift. Each returns data; the check decides.
# ---------------------------------------------------------------------------

def _sudo(argv: list[str]) -> subprocess.CompletedProcess:
    if os.geteuid() != 0:
        argv = ["sudo", "-n", *argv]
    return subprocess.run(argv, capture_output=True, text=True, check=False)


def docker_active() -> bool:
    """Whether docker.service is currently active (never wakes docker.socket)."""
    res = subprocess.run(
        ["systemctl", "is-active", "--quiet", "docker.service"],
        capture_output=True, text=True, check=False,
    )
    return res.returncode == 0


def live_publishes() -> list[tuple[str, str]]:
    """(container, publish) for every port every running container publishes,
    as Docker reports it, e.g. ('probe-clock', '127.0.0.1:8000->8000/tcp')."""
    if not docker_active():
        return []
    run = _sudo(["docker", "ps", "--format", "{{.Names}}\t{{.Ports}}"])
    if run.returncode != 0:
        raise DeployError(f"docker ps: {run.stderr.strip()}")
    rows = []
    for line in run.stdout.splitlines():
        name, _, ports = line.partition("\t")
        for pub in [p.strip() for p in ports.split(",") if "->" in p]:
            rows.append((name, pub))
    return rows


def live_container_networks() -> dict[str, tuple[str, ...]]:
    """{container: the networks it is on} for every running container, as
    Docker reports it: `loam-ui` -> ('loam-broker', 'loam-ui_default')."""
    if not docker_active():
        return {}
    run = _sudo(["docker", "ps", "--format", "{{.Names}}\t{{.Networks}}"])
    if run.returncode != 0:
        raise DeployError(f"docker ps: {run.stderr.strip()}")
    out: dict[str, tuple[str, ...]] = {}
    for line in run.stdout.splitlines():
        name, _, nets = line.partition("\t")
        if name.strip():
            out[name.strip()] = tuple(
                n.strip() for n in nets.split(",") if n.strip())
    return out


def log_findings(apps: list[App] | None = None) -> list[tuple[str, str]]:
    """(container, why) for every running app container whose log config is
    not APP_LOGGING. The compose file is checked by records(); this asks the
    container, because a log config is fixed when the container is created
    and a compose edit reaches it only on the next `bin/deploy <app> up`."""
    if not docker_active():
        return []
    apps = records() if apps is None else apps
    out: list[tuple[str, str]] = []
    for app in apps:
        for container in app.containers:
            run = _sudo(["docker", "inspect", "-f", "{{json .HostConfig.LogConfig}}", container])
            if run.returncode != 0:
                continue   # not running; the record is checked, the box has nothing to ask
            try:
                cfg = json.loads(run.stdout)
            except json.JSONDecodeError:
                out.append((container, f"has an unreadable log config: {run.stdout.strip()!r}"))
                continue
            live = {"driver": cfg.get("Type"), "options": cfg.get("Config") or {}}
            if live != APP_LOGGING:
                out.append((container, f"logs with {live!r}, not {APP_LOGGING!r}. "
                                       f"`sudo bin/deploy {app.name} up <its commit>` "
                                       f"recreates it on the compose file's config"))
    return out


def network_findings(apps: list[App] | None = None,
                     live: dict[str, tuple[str, ...]] | None = None
                     ) -> list[tuple[str, str]]:
    """(container, why) for every running container on a network no record
    puts it on. The kernel half of the compose check above.

    The generator refuses a compose file that joins a third network, and that
    is the file; this is the box. They fail apart in both directions -- a
    container started before the check existed, one started by hand, one
    attached with `docker network connect` (which no file records at all) --
    and the one that matters is a stranger on `loam-sight`, because Caddy lets
    that subnet past a private host's login.

    Two questions in one pass. A container a record owns must be on exactly
    the networks its compose file joins, and nothing more. A container no
    record owns is not this check's business UNLESS it is on a network the
    runtime owns and hands out, which is the bypass arriving from outside the
    deployment layer entirely.
    """
    apps = records() if apps is None else apps
    live = live_container_networks() if live is None else live
    owned: dict[str, tuple[str, ...]] = dict(RUNTIME_CONTAINER_NETWORKS)
    for app in apps:
        owned.update(app.containers)
    out: list[tuple[str, str]] = []
    for container, nets in sorted(live.items()):
        expected = owned.get(container)
        for net in nets:
            if expected is not None:
                if net not in expected:
                    out.append((container, (
                        f"is on {net}, which its compose file does not join "
                        f"({', '.join(expected) or 'none'}). A container's "
                        f"networks are its compose file's to decide, and this "
                        f"one is on a network no file put it on.")))
            elif net in RUNTIME_NETWORKS:
                out.append((container, (
                    f"is on {net}, a network the runtime owns, and no "
                    f"deployment record names this container. "
                    f"{SIGHT_NETWORK} is the personas' browser's and Caddy "
                    f"lets its subnet past a private host's login; "
                    f"{loam_broker.NETWORK} reaches the session broker.")))
    return out


def live_listeners() -> list[tuple[str, str]]:
    """(address:port, process) for every TCP listener on the box."""
    run = _sudo(["ss", "-Htlnp"])
    if run.returncode != 0:
        raise DeployError(f"ss: {run.stderr.strip()}")
    rows = []
    for line in run.stdout.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        addr = parts[3]
        m = re.search(r'users:\(\("([^"]+)"', line)
        rows.append((addr, m.group(1) if m else "?"))
    return rows


# Debian/Ubuntu ship `ssh.socket` -> `ssh.service`; other systemd distributions
# use `sshd.socket` -> `sshd.service`. Both are checked, and only an active,
# loaded socket unit that triggers an SSH service can vouch for a `systemd`
# listener on its exact listed endpoint(s).
SSH_SOCKET_UNITS = ("ssh.socket", "sshd.socket")
SSH_SERVICE_UNITS = frozenset({"ssh.service", "sshd.service"})


def _parse_tcp_endpoint(addr: str, *, allow_star: bool = False) -> tuple[str, str, int] | None:
    """Parse a TCP `host:port` (optional `[...]` and `%iface`) into `(host, iface, port)`."""
    host_part, sep, port_str = addr.rpartition(":")
    if not sep or not port_str.isdigit():
        return None
    port = int(port_str)
    if not 1 <= port <= 65535:
        return None
    iface = ""
    if host_part.startswith("["):
        if "]%" in host_part:
            inner, _, iface = host_part[1:].partition("]%")
        elif host_part.endswith("]"):
            inner = host_part[1:-1]
        else:
            return None
        if "%" in inner:
            if iface:
                return None
            inner, _, iface = inner.partition("%")
        host = inner
    else:
        host, _, iface = host_part.partition("%")
    if host == "*":
        if not allow_star:
            return None
        return ("*", iface, port)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    return (str(ip), iface, port)


def parse_ssh_socket_endpoints(show_stdout: str) -> frozenset[tuple[str, str, int]]:
    """Verified TCP endpoints held by an active SSH socket unit.

    Reads the output of `systemctl show <units> -p Id -p LoadState
    -p ActiveState -p Triggers -p Listen -p BindIPv6Only -p BindToDevice`.
    Only units in `SSH_SOCKET_UNITS` that are loaded, active, and trigger
    only a service in `SSH_SERVICE_UNITS` contribute endpoints. Each
    `Listen=<addr> (Stream)` TCP entry expands to the exact `ss` address
    form(s) systemd creates for it: `[::]:port` with `BindIPv6Only=default`
    or `both` opens a dual-stack socket that `ss` prints as `*:port` (or
    `[::]:port` when `net.ipv6.bindv6only=1`), whereas `BindIPv6Only=ipv6-only`
    binds only `[::]:port`. Non-Stream, non-TCP, or unverified entries yield
    nothing.
    """
    blocks: list[list[str]] = []
    cur: list[str] = []
    for line in show_stdout.splitlines():
        if not line.strip():
            if cur:
                blocks.append(cur)
                cur = []
        else:
            cur.append(line)
    if cur:
        blocks.append(cur)

    endpoints: set[tuple[str, str, int]] = set()
    for block in blocks:
        props: dict[str, str] = {}
        listens: list[str] = []
        for line in block:
            key, sep, value = line.partition("=")
            if not sep:
                continue
            if key == "Listen":
                listens.append(value)
            else:
                props[key] = value
        if props.get("Id") not in SSH_SOCKET_UNITS:
            continue
        if props.get("LoadState") != "loaded" or props.get("ActiveState") != "active":
            continue
        triggers = props.get("Triggers", "").split()
        if not triggers or any(t not in SSH_SERVICE_UNITS for t in triggers):
            continue
        bind_v6_only = props.get("BindIPv6Only", "default")
        bind_dev = props.get("BindToDevice", "")
        for entry in listens:
            if not entry.endswith(" (Stream)"):
                continue
            raw_addr = entry[:-len(" (Stream)")].strip()
            parsed = _parse_tcp_endpoint(raw_addr, allow_star=False)
            if parsed is None:
                continue
            host, iface, port = parsed
            eff_iface = iface or bind_dev
            endpoints.add((host, eff_iface, port))
            if host == "::" and bind_v6_only in ("default", "both", ""):
                endpoints.add(("*", eff_iface, port))
    return frozenset(endpoints)


def ssh_socket_endpoints() -> frozenset[tuple[str, str, int]]:
    """Verified TCP endpoints currently held by an active SSH socket unit.

    Returns empty if no SSH socket unit is active and verified, or if
    `systemctl` cannot be run or fails: unverified is never silently allowed.
    """
    cmd = [
        "systemctl", "show", *SSH_SOCKET_UNITS,
        "-p", "Id", "-p", "LoadState", "-p", "ActiveState",
        "-p", "Triggers", "-p", "Listen", "-p", "BindIPv6Only",
        "-p", "BindToDevice",
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except OSError:
        return frozenset()
    if res.returncode != 0:
        return frozenset()
    return parse_ssh_socket_endpoints(res.stdout)


def is_ssh_socket_endpoint(
    addr: str,
    endpoints: frozenset[tuple[str, str, int]],
) -> bool:
    """Whether an `ss` address string matches a verified SSH socket endpoint."""
    parsed = _parse_tcp_endpoint(addr, allow_star=True)
    return parsed is not None and parsed in endpoints


def is_loopback(addr: str) -> bool:
    host = addr.rsplit(":", 1)[0]
    return host in ("127.0.0.1", "[::1]", "::1") or host.startswith("127.")


def docker_group_members() -> list[str]:
    import grp
    try:
        return list(grp.getgrnam("docker").gr_mem)
    except KeyError:
        return []


# Non-loopback listeners the box is allowed: ssh and the proxy. Anything else
# answering off-loopback is a finding, unless a plugin that is on declares it
# (`box.listener`, lib/loam_contributions.py; the owner's file sync is one).
# Socket-activated SSH (`systemd` holding the socket while `ssh.service` is
# idle) is NOT granted by process name here; `check-drift` verifies each
# `systemd` endpoint individually via `ssh_socket_endpoints()`.
ALLOWED_PUBLIC_LISTENERS = frozenset({"sshd", "caddy"})

CADDY_ADMIN = "http://localhost:2019/config/"


def caddy_adapted(path: Path = CADDYFILE) -> dict | None:
    """The live Caddyfile as Caddy itself would load it. None if caddy is
    not on the box or the file does not adapt. Adapted from its real path,
    not from a copy: `file_server` hides the Caddyfile's own path in the
    adapted config, so a copy adapts to something the process never loaded."""
    run = subprocess.run(["caddy", "adapt", "--adapter", "caddyfile", "--config", str(path)],
                         capture_output=True, text=True, check=False)
    if run.returncode != 0:
        return None
    try:
        return json.loads(run.stdout)
    except json.JSONDecodeError:
        return None


def caddy_running() -> dict | None:
    """What the caddy process is actually serving, from its admin API on
    loopback. None when nothing answers, which is its own finding."""
    import urllib.request
    try:
        with urllib.request.urlopen(CADDY_ADMIN, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
