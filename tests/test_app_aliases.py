#!/usr/bin/env python3
"""Verify per-plugin app subdomain aliases (`app-<id>.<domain>`): collision
reservation, Caddyfile on-demand TLS rendering and drift checks, plugin-gateway
ask/routing behavior, and bin/deploy service_env flags."""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_deploy as dep  # noqa: E402
import loam_plugin_servers as servers  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails
    if not cond:
        fails += 1
    print(f"{'PASS' if cond else 'FAIL'}  {label}" + (f"  | {detail}" if not cond and detail else ""))


def refuses(label: str, fn, needle: str) -> None:
    try:
        fn()
    except dep.DeployError as exc:
        check(label, needle in str(exc), f"got: {exc}")
        return
    check(label, False, "did not raise DeployError")


def load_script(name: str, rel: str):
    path = ROOT / rel
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_deploy_and_collisions() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="loam-app-aliases-"))
    saved = {k: getattr(dep, k) for k in (
        "DEPLOY", "CONFIG_PATH", "PUBLIC_FILE", "SHARE_DIR", "SITES_DIR",
        "EDGE", "EDGE_STATE", "CLAIMED_FILE", "AGENTS",
    )}
    try:
        dep.DEPLOY = tmp / "deploy"
        dep.DEPLOY.mkdir()
        dep.CONFIG_PATH = dep.DEPLOY / "loam.toml"
        dep.CONFIG_PATH.write_text('domain = "example.test"\n', encoding="utf-8")
        dep.PUBLIC_FILE = tmp / "public"
        dep.SHARE_DIR = tmp / "share"
        dep.SHARE_DIR.mkdir()
        dep.SITES_DIR = tmp / "sites"
        dep.SITES_DIR.mkdir()
        dep.EDGE = {}
        dep.EDGE_STATE = tmp / "edge.json"
        dep.CLAIMED_FILE = tmp / "claimed"

        # 1. Valid/invalid plugin IDs for alias labels (RFC 1035 <= 63 chars).
        check("single-char plugin id valid for alias", dep.valid_app_alias_id("a"))
        check("normal hyphenated plugin id valid for alias", dep.valid_app_alias_id("book-import"))
        check("59-char plugin id (63 with app-) valid for alias", dep.valid_app_alias_id("a" + "b" * 58))
        check("60-char plugin id (64 with app-) refused", not dep.valid_app_alias_id("a" + "b" * 59))
        check("trailing hyphen refused", not dep.valid_app_alias_id("demo-"))
        check("uppercase refused", not dep.valid_app_alias_id("Demo"))
        check("app_alias_label formats app-<id>", dep.app_alias_label("reading") == "app-reading")

        # 2. Deployment records refuse reserved `app-` prefix on name, host, and content_host.
        (dep.DEPLOY / "app-clash").mkdir()
        (dep.DEPLOY / "app-clash" / "deploy.toml").write_text(
            f'exposure = "private"\nstatic_root = "{tmp}"\n', encoding="utf-8")
        refuses("record name starting with app- is refused", dep.records, "reserved")
        shutil.rmtree(dep.DEPLOY / "app-clash")

        (dep.DEPLOY / "badhost").mkdir()
        (dep.DEPLOY / "badhost" / "deploy.toml").write_text(
            f'exposure = "private"\nhost = "app-reading"\nstatic_root = "{tmp}"\n', encoding="utf-8")
        refuses("record host starting with app- is refused", dep.records, "reserved")
        shutil.rmtree(dep.DEPLOY / "badhost")

        (dep.DEPLOY / "badcontent").mkdir()
        (dep.DEPLOY / "badcontent" / "deploy.toml").write_text(
            'exposure = "private"\ncontent_host = "app-files"\n[service]\nport = 8101\n',
            encoding="utf-8")
        refuses("record content_host starting with app- is refused", dep.records, "reserved")
        shutil.rmtree(dep.DEPLOY / "badcontent")

        # 3. Agent sites refuse reserved `app-` prefix both in dep.sites() and bin/site up.
        (dep.SITES_DIR / "app-demo.toml").write_text(
            f'owner = "ada"\nroot = "{tmp}"\n', encoding="utf-8")
        refuses("agent site starting with app- is refused by dep.sites", dep.sites, "reserved")
        (dep.SITES_DIR / "app-demo.toml").unlink()

        site_mod = load_script("site_bin_test", "bin/site")
        site_mod.dep = dep
        buf = []
        site_mod.say = lambda obj: (buf.append(obj), 0 if obj.get("ok") else 1)[1]
        args = type("A", (), {
            "name": "app-demo", "by": "ada", "root": None, "port": None,
            "expires": None, "for_": None, "hidden": False,
        })()
        rc = site_mod.cmd_up(args)
        check("bin/site up refuses app-* before writing record",
              rc == 1 and buf and buf[0].get("ok") is False and "reserved" in buf[0].get("error", "")
              and not (dep.SITES_DIR / "app-demo.toml").exists(),
              repr(buf))

        # 4. Caddyfile without an app_shell record omits on_demand_tls and https://.
        (dep.DEPLOY / "files").mkdir()
        (dep.DEPLOY / "files" / "deploy.toml").write_text(
            f'exposure = "private"\nstatic_root = "{tmp}"\n', encoding="utf-8")
        no_shell = dep.caddyfile(dt.date(2026, 12, 16))
        check("without app_shell: no on_demand_tls and no https:// block",
              "on_demand_tls" not in no_shell and "\nhttps:// {" not in no_shell)

        # 5. Caddyfile with an app_shell record emits gated, logged on-demand https:// block.
        (dep.DEPLOY / "loam-ui").mkdir()
        (dep.DEPLOY / "loam-ui" / "deploy.toml").write_text(
            'exposure = "private"\napex = true\napp_shell = true\n[service]\nport = 8081\n',
            encoding="utf-8")
        text = dep.caddyfile(dt.date(2026, 12, 16))
        check("global on_demand_tls ask points to plugin-gateway loopback endpoint",
              "on_demand_tls {" in text
              and f"ask http://127.0.0.1:{dep.PLUGIN_GATEWAY_PORT}{dep.APP_ALIAS_TLS_PATH}" in text)
        blocks = dict(dep._live_blocks(text))  # noqa: SLF001
        check("app-aliases block parsed by _live_blocks", dep.APP_ALIAS_LOG in blocks, repr(list(blocks)))
        body = blocks.get(dep.APP_ALIAS_LOG, "")
        check("app-aliases block has on_demand tls, gate, /x/* gateway, app backend, no public bypasses",
              "on_demand" in body
              and "import gate" in body
              and f"reverse_proxy /x/* 127.0.0.1:{dep.PLUGIN_GATEWAY_PORT}" in body
              and "reverse_proxy 127.0.0.1:8081" in body
              and "/s/*" not in body
              and "/in/*" not in body
              and "/robots.txt" not in body
              and dep.PASSKEYS_PATH not in body
              and dep.RELAY_PATH not in body)
        check("live_host_blocks reports app-aliases as gated",
              dict(dep.live_host_blocks(text)).get(dep.APP_ALIAS_LOG) is True)
        check("live_hosts_unlogged reports zero unlogged blocks",
              dep.live_hosts_unlogged(text) == [], repr(dep.live_hosts_unlogged(text)))
        ungated = text.replace(
            "\t\timport gate\n\t\treverse_proxy /x/* 127.0.0.1:8933\n\t\treverse_proxy 127.0.0.1:8081\n\t}\n}\n\n# The Apps section",
            "\t\treverse_proxy /x/* 127.0.0.1:8933\n\t\treverse_proxy 127.0.0.1:8081\n\t}\n}\n\n# The Apps section",
        )
        check("live_host_blocks catches hand-removed gate on app-aliases",
              ungated != text and dict(dep.live_host_blocks(ungated)).get(dep.APP_ALIAS_LOG) is False)
        unlogged = text.replace(f"\timport access_log {dep.APP_ALIAS_LOG}\n", "")
        check("live_hosts_unlogged catches hand-removed access log on app-aliases",
              dep.live_hosts_unlogged(unlogged) == [dep.APP_ALIAS_LOG],
              repr(dep.live_hosts_unlogged(unlogged)))

        # Validate with real caddy adapt (if installed) to verify route order & TLS automation.
        caddy = shutil.which("caddy")
        if caddy:
            cf = tmp / "Caddyfile"
            cf.write_text(text, encoding="utf-8")
            res = subprocess.run([caddy, "adapt", "--config", str(cf), "--adapter", "caddyfile"],
                                 capture_output=True, text=True, check=False)
            check("caddy adapt accepts generated Caddyfile with on_demand_tls",
                  res.returncode == 0, res.stderr.strip()[:300])
            if res.returncode == 0:
                doc = json.loads(res.stdout)
                perm = doc.get("apps", {}).get("tls", {}).get("automation", {}).get("on_demand", {}).get("permission", {})
                check("caddy adapt sets on_demand http ask permission endpoint",
                      perm.get("module") == "http"
                      and perm.get("endpoint") == f"http://127.0.0.1:{dep.PLUGIN_GATEWAY_PORT}{dep.APP_ALIAS_TLS_PATH}",
                      repr(perm))
                # Verify catch-all https:// route checks @not_plugin_app_alias ahead of @sight.
                catchall_subs = []
                for srv in doc.get("apps", {}).get("http", {}).get("servers", {}).values():
                    for r in srv.get("routes", []):
                        if r.get("match") is None:
                            catchall_subs = r.get("handle", [{}])[0].get("routes", [])
                match_strs = [json.dumps(sr.get("match")) for sr in catchall_subs]
                not_idx = next((i for i, s in enumerate(match_strs) if '"not"' in s and "app-" in s), -1)
                sight_idx = next((i for i, s in enumerate(match_strs) if dep.SIGHT_SUBNET in s), -1)
                check("caddy adapt orders @not_plugin_app_alias ahead of @sight",
                      0 <= not_idx < sight_idx, repr((not_idx, sight_idx, match_strs)))

        # 6. Explicit app_aliases = false disables on-demand aliases cleanly.
        dep.CONFIG_PATH.write_text('domain = "example.test"\napp_aliases = false\n', encoding="utf-8")
        disabled = dep.caddyfile(dt.date(2026, 12, 16))
        check("app_aliases = false omits on_demand_tls and https:// block",
              "on_demand_tls" not in disabled and "\nhttps:// {" not in disabled
              and dep.wildcard_dns_ready() is False)

        # 7. bin/deploy service_env emits APP_MAIN_ORIGIN, APP_ALIAS_PREFIX, and APP_ALIASES.
        deploy_mod = load_script("deploy_bin_alias_test", "bin/deploy")
        deploy_mod.dep = dep
        shell_app = [a for a in dep.records() if a.name == "loam-ui"][0]
        env_off = deploy_mod.service_env(shell_app)
        check("service_env sets APP_ALIASES=0 when app_aliases disabled",
              env_off["APP_ALIASES"] == "0"
              and env_off["APP_ALIAS_PREFIX"] == "app-"
              and env_off["APP_MAIN_ORIGIN"] == "https://example.test",
              repr({k: env_off.get(k) for k in ("APP_ALIASES", "APP_ALIAS_PREFIX", "APP_MAIN_ORIGIN")}))

        dep.CONFIG_PATH.write_text('domain = "example.test"\napp_aliases = true\n', encoding="utf-8")
        env_on = deploy_mod.service_env(shell_app)
        check("service_env sets APP_ALIASES=1 when app_aliases enabled",
              env_on["APP_ALIASES"] == "1"
              and env_on["APP_ALIAS_PREFIX"] == "app-"
              and env_on["APP_MAIN_ORIGIN"] == "https://example.test",
              repr({k: env_on.get(k) for k in ("APP_ALIASES", "APP_ALIAS_PREFIX", "APP_MAIN_ORIGIN")}))
    finally:
        for k, v in saved.items():
            setattr(dep, k, v)
        shutil.rmtree(tmp, ignore_errors=True)


def _raw_http(port: int, raw: bytes) -> tuple[int, dict[str, str], str]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(raw)
        chunks = []
        while True:
            b = s.recv(65536)
            if not b:
                break
            chunks.append(b)
    head, _, body = b"".join(chunks).partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    hdrs: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs, body.decode("utf-8", errors="replace")


async def _run_gateway_tests() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="loam-gw-alias-"))
    saved_env = {k: os.environ.get(k) for k in ("LOAM_PLUGIN_STATE", "LOAM_PLUGIN_UNITS")}
    try:
        state_dir = tmp / "state"
        state_dir.mkdir()
        os.environ["LOAM_PLUGIN_STATE"] = str(state_dir)
        os.environ["LOAM_PLUGIN_UNITS"] = "0"

        # Start a tiny upstream plugin server answering HTML for / and JSON for /api/ping.
        async def upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            head = await reader.readuntil(b"\r\n\r\n")
            first = head.decode("latin-1").split("\r\n", 1)[0]
            target = first.split(" ", 2)[1]
            if target.startswith("/api/"):
                body = b'{"ok":true}'
                resp = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                        + body)
            else:
                body = b"<!doctype html><html><head><title>App</title></head><body>Hi</body></html>"
                resp = (b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                        + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                        + body)
            writer.write(resp)
            await writer.drain()
            writer.close()

        up_srv = await asyncio.start_server(upstream, "127.0.0.1", 0)
        up_port = up_srv.sockets[0].getsockname()[1]

        (state_dir / "ports.json").write_text(json.dumps({
            "ports": {"demo-app": up_port, "second-app": up_port, "bg-ext": up_port},
        }), encoding="utf-8")
        servers.write_gateway_state(
            want={
                "demo-app": {"is_app": True, "always_on": True},
                "second-app": {"is_app": True, "always_on": True},
                "bg-ext": {"is_app": False, "always_on": True},
            },
            door_owner=None,
            services=[],
            app_aliases={
                "domain": "example.test",
                "prefix": "app-",
                "taken_hosts": ["auth", "files", "vault"],
            },
        )

        gw = load_script("plugin_gw_alias_test", "bin/plugin-gateway")
        # Keep gateway state reading our scratch file without spawning bin/plugin-servers.
        gw.servers.gateway_state_stale = lambda: False
        sup = gw.GatewaySupervisor(managed_fn=lambda: False)

        async def _client(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            await gw.handle(r, w, supervisor=sup)

        gw_srv = await asyncio.start_server(_client, "127.0.0.1", 0)
        gw_port = gw_srv.sockets[0].getsockname()[1]

        try:
            # 1. /internal/app-alias-tls allows enabled app plugins and rejects everything else.
            st, _, _ = await asyncio.to_thread(
                _raw_http, gw_port,
                f"GET {servers.APP_ALIAS_TLS_PATH}?domain=app-demo-app.example.test HTTP/1.1\r\nHost: 127.0.0.1:{gw_port}\r\nConnection: close\r\n\r\n".encode(),
            )
            check("tls ask allows enabled app plugin alias", st == 200, f"status={st}")

            for label, domain_q in [
                ("extension-only plugin", "app-bg-ext.example.test"),
                ("unknown plugin", "app-ghost.example.test"),
                ("wrong prefix", "demo-app.example.test"),
                ("wrong domain", "app-demo-app.other.test"),
                ("missing domain", ""),
                ("domain with port", "app-demo-app.example.test:443"),
                ("trailing hyphen", "app-demo-.example.test"),
                ("nested subdomain", "x.app-demo-app.example.test"),
            ]:
                st, _, _ = await asyncio.to_thread(
                    _raw_http, gw_port,
                    f"GET {servers.APP_ALIAS_TLS_PATH}?domain={domain_q} HTTP/1.1\r\nHost: 127.0.0.1:{gw_port}\r\nConnection: close\r\n\r\n".encode(),
                )
                check(f"tls ask refuses {label}", st == 403, f"status={st}")

            # Non-loopback Host or Origin header on /internal/app-alias-tls is refused.
            st, _, _ = await asyncio.to_thread(
                _raw_http, gw_port,
                f"GET {servers.APP_ALIAS_TLS_PATH}?domain=app-demo-app.example.test HTTP/1.1\r\nHost: app-demo-app.example.test\r\nConnection: close\r\n\r\n".encode(),
            )
            check("tls ask refuses non-loopback Host", st == 403, f"status={st}")

            st, _, _ = await asyncio.to_thread(
                _raw_http, gw_port,
                f"GET {servers.APP_ALIAS_TLS_PATH}?domain=app-demo-app.example.test HTTP/1.1\r\nHost: 127.0.0.1:{gw_port}\r\nOrigin: https://evil.test\r\nConnection: close\r\n\r\n".encode(),
            )
            check("tls ask refuses browser Origin header", st == 403, f"status={st}")

            # 2. Matching alias host serves plugin HTML and injects manifest link.
            st, _, body = await asyncio.to_thread(
                _raw_http, gw_port,
                b"GET /x/demo-app/ HTTP/1.1\r\nHost: app-demo-app.example.test\r\nSec-Fetch-Dest: document\r\nConnection: close\r\n\r\n",
            )
            check("alias host serves its own app HTML with manifest link",
                  st == 200 and 'href="/app-manifests/demo-app/manifest.webmanifest"' in body,
                  f"st={st} body={body!r}")

            # 3. Non-document API fetch to helper plugin (/x/bg-ext/api/ping) succeeds from alias host.
            st, _, body = await asyncio.to_thread(
                _raw_http, gw_port,
                b"GET /x/bg-ext/api/ping HTTP/1.1\r\nHost: app-demo-app.example.test\r\nSec-Fetch-Dest: empty\r\nConnection: close\r\n\r\n",
            )
            check("cross-plugin API fetch works from alias host",
                  st == 200 and body == '{"ok":true}', f"st={st} body={body!r}")

            # 4. Top-level document nav to another app plugin redirects to that plugin's alias.
            st, hdrs, _ = await asyncio.to_thread(
                _raw_http, gw_port,
                b"GET /x/second-app/item/5?tab=a HTTP/1.1\r\nHost: app-demo-app.example.test\r\nSec-Fetch-Dest: document\r\nConnection: close\r\n\r\n",
            )
            check("top-level nav to another app redirects to its own alias host",
                  st == 302 and hdrs.get("location") == "https://app-second-app.example.test/x/second-app/item/5?tab=a",
                  f"st={st} loc={hdrs.get('location')!r}")

            # 5. Domain-fronted Host for non-app / disabled plugin returns 404 even for /x/demo-app/.
            st, _, _ = await asyncio.to_thread(
                _raw_http, gw_port,
                b"GET /x/demo-app/ HTTP/1.1\r\nHost: app-bg-ext.example.test\r\nSec-Fetch-Dest: document\r\nConnection: close\r\n\r\n",
            )
            check("disabled/non-app alias Host cannot serve another app", st == 404, f"st={st}")
        finally:
            gw_srv.close()
            await gw_srv.wait_closed()
            up_srv.close()
            await up_srv.wait_closed()
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    test_deploy_and_collisions()
    asyncio.run(_run_gateway_tests())
    print(f"\n{'OK' if not fails else f'{fails} FAILED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
