#!/usr/bin/env python3
"""Render approved static landing hosts and reject invalid records or conflicting
hostnames.

Run: python3 tests/test_deploy_landing.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import loam_deploy as dep  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:62}{'  | ' + detail if detail else ''}")


def refuses(label: str, fn, needle: str) -> None:
    try:
        fn()
    except dep.DeployError as exc:
        check(label, needle in str(exc), str(exc)[:90])
        return
    check(label, False, "accepted instead of refusing")


BASE = 'domain = "sam.example.test"\nauth_host = "auth"\n'
MOVED = ('[moved]\nfrom = "example.test"\nuntil = 2026-12-15\n'
         'hosts = ["auth", "app"]\n')
FORWARD = ('[[forward]]\nhost = "app.example.test"\n'
           'paths = ["/integrations/github/*"]\n'
           'why = "an app registered on GitHub calls back here."\n')
LANDING = ('[[landing]]\nhost = "example.test"\n'
           'root = "/srv/landing/"\n'
           'public = "Sam, 2026-11-16, in chat:\\n \\"put it up\\""\n')

TMP = Path(tempfile.mkdtemp(prefix="loam-landing-test-"))
saved = {k: getattr(dep, k) for k in ("CONFIG_PATH", "EDGE")}
try:
    dep.EDGE = {}
    dep.CONFIG_PATH = TMP / "loam.toml"

    dep.CONFIG_PATH.write_text(BASE + MOVED)
    check("no [[landing]], nothing", dep.landings() == [])

    dep.CONFIG_PATH.write_text(BASE + MOVED + FORWARD + LANDING)
    got = dep.landings()
    check("an entry is read beside [moved] and [[forward]], root unslashed",
          [(e["host"], e["root"]) for e in got] == [("example.test", "/srv/landing")], str(got))
    check("the quoted yes is one line", "\n" not in got[0]["public"] and "put it up" in got[0]["public"])
    block = dep.caddy_landing_block(got[0])
    check("the block serves the folder in place",
          "\troot * /srv/landing\n" in block and "file_server {" in block, block)
    check("no listing, and .git and .env hidden",
          "browse" not in block and "hide .git .env" in block)
    check("ungated, the yes in its PUBLIC comment",
          "import gate" not in block and block.startswith("# PUBLIC: ") and "put it up" in block)
    check("the live-file parser reads it as one ungated host",
          dep.live_host_blocks(block) == [("example.test", False)])
    check("it writes its own access log", dep.live_hosts_unlogged(
        "(access_log) {\n}\n" + block) == [])

    caddy = shutil.which("caddy")
    if caddy:
        path = TMP / "Caddyfile"
        path.write_text("(access_log) {\n}\n(compress) {\n}\n" + block)
        res = subprocess.run([caddy, "adapt", "--config", str(path), "--adapter", "caddyfile"],
                             capture_output=True, text=True, check=False)
        check("Caddy adapts the block", res.returncode == 0, res.stderr[-200:])
        routes = json.dumps(json.loads(res.stdout)) if res.returncode == 0 else ""
        check("Caddy's routes: a file server on the folder, hiding .git",
              '"file_server"' in routes and '"/srv/landing"' in routes and '".git"' in routes
              and '"browse"' not in routes)

    dep.CONFIG_PATH.write_text(BASE + LANDING.replace(
        'public = "Sam, 2026-11-16, in chat:\\n \\"put it up\\""\n', ""))
    refuses("an entry without the owner's yes is refused", dep.landings, "yes quoted")
    dep.CONFIG_PATH.write_text(BASE + LANDING.replace('public = "Sam', 'public = "  "\n#'))
    refuses("an empty yes is refused", dep.landings, "yes quoted")
    dep.CONFIG_PATH.write_text(BASE + LANDING.replace('host = "example.test"',
                                                      'host = "www.sam.example.test"'))
    refuses("a host under the domain is refused", dep.landings, "under sam.example.test")
    dep.CONFIG_PATH.write_text(BASE + MOVED + LANDING.replace('host = "example.test"',
                                                              'host = "auth.example.test"'))
    refuses("a host [moved] answers is refused", dep.landings, "[moved]")
    dep.CONFIG_PATH.write_text(BASE + FORWARD + LANDING.replace('host = "example.test"',
                                                                'host = "app.example.test"'))
    refuses("a host [[forward]] answers is refused", dep.landings, "[[forward]]")
    dep.CONFIG_PATH.write_text(BASE + LANDING + LANDING)
    refuses("the same host twice is refused", dep.landings, "[[landing]]'s")
    dep.CONFIG_PATH.write_text(BASE + LANDING.replace('"/srv/landing/"', '"srv/landing"'))
    refuses("a relative root is refused", dep.landings, "absolute")
    dep.CONFIG_PATH.write_text(BASE + LANDING.replace('"/srv/landing/"', '"/srv/../etc"'))
    refuses("a root with .. is refused", dep.landings, "absolute")
    dep.CONFIG_PATH.write_text(BASE + LANDING + 'browse = true\n')
    refuses("a stray key is refused", dep.landings, "only host, root, public and routes")

    # Optional loopback proxy routes on a landing host (2026-11-30)
    ROUTES_LANDING = LANDING + 'routes = [{ path = "/wait-list", port = 9581 }]\n'
    dep.CONFIG_PATH.write_text(BASE + ROUTES_LANDING)
    got_r = dep.landings()
    check("a landing route is parsed",
          got_r[0]["routes"] == ({"path": "/wait-list", "port": 9581},), str(got_r))
    block_r = dep.caddy_landing_block(got_r[0])
    check("routed landing proxies path to loopback with X-Real-IP",
          "\thandle /wait-list {\n" in block_r
          and "\t\treverse_proxy 127.0.0.1:9581 {\n" in block_r
          and "\t\t\theader_up X-Real-IP {remote_host}\n" in block_r
          and "\thandle {\n\t\troot * /srv/landing\n" in block_r,
          block_r)
    check("routed landing still parses as one ungated host",
          dep.live_host_blocks(block_r) == [("example.test", False)])
    check("routed landing still logs", dep.live_hosts_unlogged(
        "(access_log) {\n}\n" + block_r) == [])

    if caddy:
        path = TMP / "Caddyfile.routed"
        path.write_text("(access_log) {\n}\n(compress) {\n}\n" + block_r)
        res = subprocess.run([caddy, "adapt", "--config", str(path), "--adapter", "caddyfile"],
                             capture_output=True, text=True, check=False)
        check("Caddy adapts a routed landing block", res.returncode == 0, res.stderr[-200:])
        routes_json = json.dumps(json.loads(res.stdout)) if res.returncode == 0 else ""
        check("Caddy's routed landing has reverse_proxy and static file_server",
              '"reverse_proxy"' in routes_json and '"127.0.0.1:9581"' in routes_json
              and '"/wait-list"' in routes_json and '"file_server"' in routes_json)

    dep.CONFIG_PATH.write_text(BASE + LANDING + 'routes = [{ path = "/", port = 9581 }]\n')
    refuses("route path / is refused", dep.landings, "non-root")
    dep.CONFIG_PATH.write_text(BASE + LANDING + 'routes = [{ path = "/a/../b", port = 9581 }]\n')
    refuses("route path with .. is refused", dep.landings, "non-root")
    dep.CONFIG_PATH.write_text(BASE + LANDING + 'routes = [{ path = "/a", port = 9581 }, { path = "/a", port = 9582 }]\n')
    refuses("duplicate route path is refused", dep.landings, "duplicate route path")
    dep.CONFIG_PATH.write_text(BASE + LANDING + 'routes = [{ path = "/a", port = 80 }]\n')
    refuses("privileged route port is refused", dep.landings, "1024-65535")
    dep.CONFIG_PATH.write_text(BASE + LANDING + f'routes = [{{ path = "/a", port = {dep.AUTHELIA_PORT} }}]\n')
    refuses("reserved Authelia port is refused", dep.landings, "authelia")
    dep.CONFIG_PATH.write_text(BASE + LANDING + f'routes = [{{ path = "/a", port = {dep.PLUGIN_GATEWAY_PORT} }}]\n')
    refuses("reserved plugin gateway port is refused", dep.landings, "plugin gateway")
    dep.CONFIG_PATH.write_text(BASE + LANDING + 'routes = [{ path = "/a", port = 9581, extra = 1 }]\n')
    refuses("stray route key is refused", dep.landings, "only path and port")

    dep.EDGE = {"domain": "sam.example.test"}
    check("an install's edge has no landings", dep.landings() == [])
finally:
    for k, v in saved.items():
        setattr(dep, k, v)
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
