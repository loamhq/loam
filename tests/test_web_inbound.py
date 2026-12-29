#!/usr/bin/env python3
"""Verify per-plugin open-web inbound addresses (contributes.web.inbound, /in/<token>)
alongside Sharing's /s/<token> door, plus security invariants through real Caddy and
bin/plugin-gateway.

Run: python3 tests/test_web_inbound.py
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import datetime as dt
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-web-inbound-"))
os.environ["LOAM_PLUGIN_STATE"] = str(TMP / "state")
os.environ["LOAM_PLUGINS_DIR"] = str(TMP / "yours")
os.environ["LOAM_PLUGIN_SHIPPED"] = str(TMP / "shipped")
os.environ["LOAM_CONTRIBUTIONS_FOLLOW"] = "0"
os.environ["LOAM_PLUGIN_UNITS"] = "0"
sys.path.insert(0, str(ROOT / "lib"))

import loam_contributions as contrib  # noqa: E402
import loam_deploy as dep  # noqa: E402
import loam_plugin_servers as servers  # noqa: E402
import loam_plugins as plugins  # noqa: E402

fails = 0


def check(label: str, got, want=True) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:72} {got!r}"[:260]
          + ("" if ok else f"   want {want!r}"))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port(port: int) -> None:
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return
        except OSError:
            time.sleep(0.05)


SEEN: list[dict] = []


class Backend(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def any(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if self.path.endswith("/slow"):
            time.sleep(0.25)
        rec = {
            "who": self.server.who,
            "method": self.command,
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": raw.decode("utf-8", errors="replace"),
        }
        SEEN.append(rec)
        body = json.dumps({"who": self.server.who, "path": self.path, "body": rec["body"]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = any  # noqa: N815


def start_backend(who: str) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    srv.who = who
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def ask(port: int, method: str, path: str, host: str,
        headers: dict | None = None, body: bytes | None = None) -> tuple[int, dict, str, dict | None]:
    before = len(SEEN)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    c.request(method, path, body=body, headers={"Host": host, **(headers or {})})
    r = c.getresponse()
    text = r.read().decode(errors="replace")
    rh = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    time.sleep(0.02)
    rec = SEEN[-1] if len(SEEN) > before else None
    return r.status, rh, text, rec


def raw_request(port: int, payload: bytes) -> tuple[int, str]:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall(payload)
        chunks = []
        while True:
            try:
                data = s.recv(4096)
            except socket.timeout:
                break
            if not data:
                break
            chunks.append(data)
    text = b"".join(chunks).decode("latin-1", errors="replace")
    first = text.splitlines()[0] if text else ""
    try:
        code = int(first.split()[1])
    except (IndexError, ValueError):
        code = 0
    return code, text


def write_fixture_plugin(root: Path, pid: str, *, extra_contrib: str = "") -> Path:
    folder = root / pid
    (folder / "server").mkdir(parents=True, exist_ok=True)
    (folder / "server" / "main.py").write_text("print('stub')\n", encoding="utf-8")
    (folder / "PLUGIN.md").write_text(
        f"---\n"
        f"id: {pid}\n"
        f"name: {pid}\n"
        f"version: 1.0.0\n"
        f"api: 0\n"
        f"kind: [extension]\n"
        f"touches:\n"
        f"  server: true\n"
        f"{extra_contrib}"
        f"---\n"
        f"Fixture plugin {pid}.\n",
        encoding="utf-8",
    )
    return folder


def main() -> int:
    backends: list[ThreadingHTTPServer] = []
    try:
        # -- 1. Manifest & declaration validation -----------------------------
        check("web.inbound is a host contribution place", "web.inbound" in contrib.PLACES)
        if "web.inbound" in contrib.PLACES:
            got_list = contrib.contributes_of(
                {"web.inbound": [{"why": "Receives forwarded notes from your phone."}]},
                None, [],
            )
            check("web.inbound list form parsed",
                  got_list.get("web.inbound"), [{"why": "Receives forwarded notes from your phone."}])
            got_dict = contrib.contributes_of(
                {"web.inbound": {"why": "Receives webhook pushes."}},
                None, [],
            )
            check("web.inbound single-mapping form parsed",
                  got_dict.get("web.inbound"), [{"why": "Receives webhook pushes."}])

            for bad, label in (
                ({"web.inbound": [{}]}, "missing why"),
                ({"web.inbound": [{"why": "   "}]}, "blank why"),
                ({"web.inbound": [{"why": "line one\nline two"}]}, "multi-line why"),
                ({"web.inbound": [{"why": "x" * 241}]}, "overlong why"),
                ({"web.inbound": [{"why": "a"}, {"why": "b"}]}, "two inbound entries"),
            ):
                try:
                    contrib.contributes_of(bad, None, [])
                    check(f"web.inbound rejects {label}", False, True)
                except contrib.ContributionError:
                    check(f"web.inbound rejects {label}", True, True)

            man_a, _ = plugins.manifest_of({
                "id": "alpha-hook", "name": "Alpha", "version": "1.0.0", "api": 0,
                "kind": ["extension"],
                "contributes": {"web.inbound": [{"why": "Receives device pushes."}]},
            }, "alpha-hook")
            decl_a = plugins.declaration(man_a, {"server": True})
            check("declaration exposes web_inbound reason",
                  decl_a["touches"].get("web_inbound"), "Receives device pushes.")
            man_plain, _ = plugins.manifest_of({
                "id": "alpha-hook", "name": "Alpha", "version": "1.0.0", "api": 0,
                "kind": ["extension"],
            }, "alpha-hook")
            decl_plain = plugins.declaration(man_plain, {"server": True})
            check("adding web.inbound in an update triggers added()['web_inbound']",
                  plugins.added(decl_plain, decl_a).get("web_inbound"), "Receives device pushes.")

        # -- 2. Fixture plugins + Sharing on disk -----------------------------
        shipped = TMP / "shipped"
        yours = TMP / "yours"
        shipped.mkdir(parents=True, exist_ok=True)
        yours.mkdir(parents=True, exist_ok=True)

        write_fixture_plugin(
            shipped, "sharing",
            extra_contrib=(
                "default_on: true\n"
                "contributes:\n"
                "  web.door:\n"
                "    - why: Serves password-protected share links.\n"
            ),
        )
        write_fixture_plugin(
            yours, "alpha-hook",
            extra_contrib=(
                "contributes:\n"
                "  web.inbound:\n"
                "    - why: Receives forwarded notes pushed from your phone.\n"
            ),
        )
        write_fixture_plugin(
            yours, "beta-push",
            extra_contrib=(
                "contributes:\n"
                "  web.inbound:\n"
                "    - why: Receives webhook notifications from a home sensor.\n"
            ),
        )
        write_fixture_plugin(yours, "plain-srv")

        plugins.set_on("alpha-hook", True)
        plugins.set_on("beta-push", True)
        plugins.set_on("plain-srv", True)

        # Backends
        b_alpha = start_backend("alpha-hook")
        b_beta = start_backend("beta-push")
        b_plain = start_backend("plain-srv")
        b_sharing = start_backend("sharing")
        b_app = start_backend("app")
        backends.extend([b_alpha, b_beta, b_plain, b_sharing, b_app])

        (TMP / "state").mkdir(parents=True, exist_ok=True)
        (TMP / "state" / "ports.json").write_text(json.dumps({"ports": {
            "alpha-hook": b_alpha.server_port,
            "beta-push": b_beta.server_port,
            "plain-srv": b_plain.server_port,
            "sharing": b_sharing.server_port,
        }}))

        # Refresh gateway state and verify tokens & env vars
        gw_doc = servers.refresh_gateway_state()
        inbound_map = gw_doc.get("inbound") if isinstance(gw_doc, dict) else None
        check("gateway.json has inbound map", isinstance(inbound_map, dict))
        inv = {pid: tok for tok, pid in (inbound_map or {}).items()}
        tok_a = inv.get("alpha-hook", "")
        tok_b = inv.get("beta-push", "")
        check("alpha-hook and beta-push each get distinct unguessable tokens",
              bool(re.fullmatch(r"[A-Za-z0-9_-]{32,64}", tok_a))
              and bool(re.fullmatch(r"[A-Za-z0-9_-]{32,64}", tok_b))
              and tok_a != tok_b)
        check("plain-srv (no web.inbound) gets no inbound token", "plain-srv" not in inv)
        check("sharing keeps door_owner", gw_doc.get("door_owner"), "sharing")

        # File permissions on inbound.json and gateway.json
        if hasattr(servers, "inbound_path") and servers.inbound_path().exists():
            mode_in = stat.S_IMODE(servers.inbound_path().stat().st_mode)
            mode_gw = stat.S_IMODE(servers.gateway_state_path().stat().st_mode)
            check("inbound.json and gateway.json are 0600", (mode_in, mode_gw), (0o600, 0o600))
        else:
            check("inbound.json exists and is 0600", False, True)

        # Environment variables passed only to declaring plugins
        want = plugins.wanted_servers()
        env_a = servers.environment("alpha-hook", want["alpha-hook"], b_alpha.server_port)
        env_p = servers.environment("plain-srv", want["plain-srv"], b_plain.server_port)
        check("alpha-hook env gets LOAM_PLUGIN_INBOUND_PATH",
              env_a.get("LOAM_PLUGIN_INBOUND_PATH"), f"/in/{tok_a}")
        check("plain-srv env gets no LOAM_PLUGIN_INBOUND_PATH",
              "LOAM_PLUGIN_INBOUND_PATH" not in env_p and "LOAM_PLUGIN_INBOUND_URL" not in env_p)

        # Load real bin/plugin-gateway
        loader = importlib.machinery.SourceFileLoader("plugin_gateway", str(ROOT / "bin" / "plugin-gateway"))
        spec = importlib.util.spec_from_loader("plugin_gateway", loader)
        gw = importlib.util.module_from_spec(spec)
        loader.exec_module(gw)

        gport, dport = free_port(), free_port()
        loop_holder: list[asyncio.AbstractEventLoop] = []
        stop_holder: list[asyncio.Event] = []

        def serve_gw():
            async def run_srv():
                loop_holder.append(asyncio.get_running_loop())
                stop_ev = asyncio.Event()
                stop_holder.append(stop_ev)
                a = await asyncio.start_server(gw.handle, "127.0.0.1", gport, limit=gw.HEAD_MAX)
                b = await asyncio.start_server(gw.door, "127.0.0.1", dport, limit=gw.HEAD_MAX)
                async with a, b:
                    await stop_ev.wait()
            asyncio.run(run_srv())

        gw_thread = threading.Thread(target=serve_gw, daemon=True)
        gw_thread.start()
        wait_port(gport)
        wait_port(dport)

        try:
            # -- 3. Direct gateway door routing: two plugins + Sharing --------
            H = f"127.0.0.1:{dport}"
            share_tok = "S" * 40
            s, rh, text, rec = ask(
                dport, "POST", f"/in/{tok_a}/push?from=phone", H,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer dev-secret-1",
                    "X-Signature-256": "sha256=deadbeef",
                    "Cookie": "authelia_session=SECRET_OWNER_COOKIE",
                    "Remote-User": "owner",
                    "Remote-Groups": "admins",
                    "X-Forwarded-User": "owner",
                    "X-Loam-Door": "1",
                    "X-Loam-Inbound": "0",
                    "X-Loam-Plugin-Scope": "other",
                },
                body=b'{"note":"hello"}',
            )
            check("alpha-hook /in/<tok_a>/push reaches alpha-hook /inbound/push",
                  (s, rec and rec["who"], rec and rec["path"], rec and rec["body"]),
                  (200, "alpha-hook", "/inbound/push?from=phone", '{"note":"hello"}'))
            if rec:
                hdrs = rec["headers"]
                check("gateway sets X-Loam-Inbound: 1 and X-Forwarded-Prefix",
                      (hdrs.get("x-loam-inbound"), hdrs.get("x-forwarded-prefix")),
                      ("1", f"/in/{tok_a}"))
                check("gateway strips Cookie, Remote-User, Remote-Groups, X-Forwarded-User, X-Loam-Door, X-Loam-Plugin-Scope",
                      all(k not in hdrs for k in (
                          "cookie", "remote-user", "remote-groups",
                          "x-forwarded-user", "x-loam-door", "x-loam-plugin-scope",
                      )))
                check("gateway allows Authorization and X-Signature-256",
                      (hdrs.get("authorization"), hdrs.get("x-signature-256")),
                      ("Bearer dev-secret-1", "sha256=deadbeef"))

            s, _, _, rec = ask(dport, "POST", f"/in/{tok_a}", H,
                               headers={"Content-Type": "text/plain"}, body=b"root")
            check("alpha-hook /in/<tok_a> without trailing slash reaches /inbound/",
                  (s, rec and rec["who"], rec and rec["path"]),
                  (200, "alpha-hook", "/inbound/"))

            s, _, _, rec = ask(dport, "GET", f"/in/{tok_b}/ping", H)
            check("beta-push /in/<tok_b>/ping reaches ONLY beta-push",
                  (s, rec and rec["who"], rec and rec["path"]),
                  (200, "beta-push", "/inbound/ping"))

            s, _, _, rec = ask(dport, "GET", f"/s/{share_tok}/", H)
            check("existing Sharing link /s/<tok>/ still reaches ONLY sharing",
                  (s, rec and rec["who"], rec and rec["path"], rec and rec["headers"].get("x-loam-door")),
                  (200, "sharing", f"/door/{share_tok}/", "1"))

            # Unknown / guessed address
            wrong_tok = "Z" * 43
            s_wrong, rh_wrong, text_wrong, rec_wrong = ask(dport, "GET", f"/in/{wrong_tok}/ping", H)
            check("unknown /in/<wrong> returns plain 404 with noindex and touches no backend",
                  (s_wrong, text_wrong.strip(), rh_wrong.get("x-robots-tag"), rec_wrong),
                  (404, "not found", "noindex", None))

            # Turning alpha-hook OFF closes its address AT ONCE (identical to unknown)
            plugins.set_on("alpha-hook", False)
            s_off, rh_off, text_off, rec_off = ask(dport, "GET", f"/in/{tok_a}/ping", H)
            check("off plugin closes at once with exact same 404 as never-existed",
                  (s_off, text_off, rh_off.get("x-robots-tag"), rec_off),
                  (s_wrong, text_wrong, rh_wrong.get("x-robots-tag"), None))

            # beta-push and Sharing still work while alpha-hook is off
            s_b2, _, _, rec_b2 = ask(dport, "GET", f"/in/{tok_b}/ping", H)
            s_sh2, _, _, rec_sh2 = ask(dport, "GET", f"/s/{share_tok}/", H)
            check("beta-push and Sharing still work while alpha-hook is off",
                  (s_b2, rec_b2 and rec_b2["who"], s_sh2, rec_sh2 and rec_sh2["who"]),
                  (200, "beta-push", 200, "sharing"))

            # Turning alpha-hook back ON restores the EXACT same address
            plugins.set_on("alpha-hook", True)
            gw_doc2 = servers.read_gateway_state() or {}
            inv2 = {pid: tok for tok, pid in (gw_doc2.get("inbound") or {}).items()}
            check("re-enabling alpha-hook gives the exact same token back",
                  inv2.get("alpha-hook"), tok_a)
            s_on, _, _, rec_on = ask(dport, "GET", f"/in/{tok_a}/ping", H)
            check("...and the restored address answers 200 immediately",
                  (s_on, rec_on and rec_on["who"]), (200, "alpha-hook"))

            # Authenticated /x/<id>/ port strips X-Loam-Inbound
            s_x, _, _, rec_x = ask(gport, "GET", "/x/alpha-hook/inbound/ping", f"127.0.0.1:{gport}",
                                   headers={"X-Loam-Inbound": "1"})
            check("/x/<id>/ strips forged X-Loam-Inbound header",
                  (s_x, rec_x and rec_x["who"], rec_x and rec_x["headers"].get("x-loam-inbound")),
                  (200, "alpha-hook", None))

            # -- 4. Path tricks, smuggling, size limit ------------------------
            for trick in (
                f"/in/{tok_a}/../secret",
                f"/in/{tok_a}/../../api/threads",
                f"/in/{tok_a}/%2e%2e/secret",
                f"/in/{tok_a}/%2E%2E/secret",
                f"/in/{tok_a}/%252e%252e/secret",
                f"/in/{tok_a}/%252f..%252fsecret",
                f"/in/{tok_a}/%2f..%2fsecret",
                f"/in/{tok_a}/\\..\\secret",
                f"/in/{tok_a}/%5c..%5csecret",
                f"/in/{tok_a}//secret",
                f"/in/{tok_a}/./secret",
                f"/in/{tok_a}/foo%00bar",
                "/in/../api/threads",
                "/api/threads",
                "/v1/threads",
                "/x/alpha-hook/",
            ):
                st_t, _, _, rec_t = ask(dport, "GET", trick, H)
                check(f"door rejects path trick {trick}", (st_t, rec_t), (404, None))

            # Body > 2 MiB rejected with 413
            big_code, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/push HTTP/1.1\r\nHost: {H}\r\nContent-Length: {2 * 1024 * 1024 + 1}\r\n\r\n".encode(),
            )
            check("oversized Content-Length (>2 MiB) returns 413", big_code, 413)

            # Bounded chunked POST succeeds and sends clean Content-Length upstream
            before_c = len(SEEN)
            ch_code, _ = raw_request(
                dport,
                (
                    f"POST /in/{tok_a}/chunked HTTP/1.1\r\n"
                    f"Host: {H}\r\n"
                    f"Transfer-Encoding: chunked\r\n"
                    f"Content-Type: text/plain\r\n\r\n"
                    f"5\r\nhello\r\n0\r\n\r\n"
                ).encode(),
            )
            rec_c = SEEN[-1] if len(SEEN) > before_c else None
            check("small chunked POST succeeds with clean Content-Length and no Transfer-Encoding",
                  (ch_code, rec_c and rec_c["body"],
                   rec_c and rec_c["headers"].get("content-length"),
                   rec_c and rec_c["headers"].get("transfer-encoding")),
                  (200, "hello", "5", None))

            # Smuggling: CL+TE, dup CL, Upgrade, bare LF header injection, non-ASCII digit CL, header whitespace
            smug1, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nContent-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n".encode(),
            )
            smug2, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\na".encode(),
            )
            smug3, _ = raw_request(
                dport,
                f"GET /in/{tok_a}/ws HTTP/1.1\r\nHost: {H}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n".encode(),
            )
            smug4, _ = raw_request(
                dport,
                f"GET /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nUser-Agent: x\nRemote-User: owner\r\n\r\n".encode(),
            )
            smug5, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nContent-Length: \xb2\r\n\r\n".encode("latin-1"),
            )
            smug6, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nContent-Length : 1\r\n\r\na".encode(),
            )
            check("smuggling & parser edge cases (CL+TE, dup CL, Upgrade, bare LF, non-ASCII CL, header whitespace) rejected",
                  (smug1, smug2, smug3, smug4, smug5, smug6),
                  (400, 400, 400, 400, 400, 400))

            # Pre-backend token existence oracle: invalid/oversized request gets same status on valid vs unknown token
            oracle_valid, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nContent-Length: {2 * 1024 * 1024 + 1}\r\n\r\n".encode(),
            )
            oracle_wrong, _ = raw_request(
                dport,
                f"POST /in/{wrong_tok}/x HTTP/1.1\r\nHost: {H}\r\nContent-Length: {2 * 1024 * 1024 + 1}\r\n\r\n".encode(),
            )
            check("oversized request returns identical 413 on valid and unknown tokens (no oracle)",
                  (oracle_valid, oracle_wrong), (413, 413))

            # Non-RFC chunk size syntax rejected
            bad_chunk, _ = raw_request(
                dport,
                f"POST /in/{tok_a}/x HTTP/1.1\r\nHost: {H}\r\nTransfer-Encoding: chunked\r\n\r\n0x1\r\na\r\n0\r\n\r\n".encode(),
            )
            check("non-RFC hex chunk size (0x1) returns 400", bad_chunk, 400)

            # Caddy access log snippet redacts /in/<token>
            check("ACCESS_LOG_SNIPPET redacts /in/<token> paths",
                  "regexp ^/in/[^/?]* /in/redacted" in dep.ACCESS_LOG_SNIPPET)

            # -- 5. Through real Caddy (generated caddy_host_block) -----------
            caddy = shutil.which("caddy")
            if caddy:
                dep.PLUGIN_GATEWAY_PORT, dep.PLUGIN_DOOR_PORT = gport, dport
                dep.SHARE_DIR, dep.SITES_DIR = TMP / "share", TMP / "sites"
                shell = next(a for a in dep.records() if a.app_shell and a.apex)
                shell = dataclasses.replace(shell, port=b_app.server_port, content_host=None)
                cport = free_port()
                host = "app.test"
                block = dep.caddy_host_block(shell, False, dt.date(2026, 12, 28), fqdn=host)
                check("Caddy host block routes /in/* to PLUGIN_DOOR_PORT ahead of @sight_cross",
                      0 < block.find("handle /in/*") < block.find("@sight_cross"))
                block = (block.replace(dep.SIGHT_SUBNET, "198.51.100.0/24")
                         .replace(f"{host} {{", f"http://{host}:{cport} {{", 1)
                         .replace("import access_log", "# import access_log")
                         .replace("import compress", "# import compress"))
                conf = TMP / "Caddyfile"
                conf.write_text("{\n\tadmin off\n\tauto_https off\n\tpersist_config off\n}\n"
                                + dep.GATE_SNIPPET + "\n" + block)
                env = {**os.environ, "HOME": str(TMP), "XDG_DATA_HOME": str(TMP / "data"),
                       "XDG_CONFIG_HOME": str(TMP / "config")}
                proc = subprocess.Popen([caddy, "run", "--config", str(conf), "--adapter", "caddyfile"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
                try:
                    wait_port(cport)
                    HH = f"{host}:{cport}"
                    s1, _, _, r1 = ask(cport, "POST", f"/in/{tok_a}/from-caddy", HH,
                                       headers={"Content-Type": "application/json", "Remote-User": "spoof"},
                                       body=b'{"ok":1}')
                    check("Caddy -> /in/<tok_a> reaches alpha-hook without login and strips Remote-User",
                          (s1, r1 and r1["who"], r1 and r1["headers"].get("remote-user")),
                          (200, "alpha-hook", None))

                    s2, _, _, r2 = ask(cport, "GET", f"/s/{share_tok}/", HH)
                    check("Caddy -> /s/<share_tok>/ still reaches sharing",
                          (s2, r2 and r2["who"]), (200, "sharing"))

                    # Path traversal through Caddy cannot reach the app without login
                    s3, _, _, r3 = ask(cport, "GET", f"/in/{tok_a}/../../api/threads", HH,
                                       headers={"Remote-User": "spoof"})
                    check("Caddy -> /in/<tok>/../../api/threads never reaches app without login",
                          (s3 != 200, r3 is None), (True, True))

                    s4, _, _, r4 = ask(cport, "GET", "/in/../api/threads", HH,
                                       headers={"Remote-User": "spoof"})
                    check("Caddy -> /in/../api/threads never reaches app without login",
                          (s4 != 200, r4 is None), (True, True))

                    # Spoofing rotating X-Forwarded-For headers through real Caddy cannot bypass per-IP rate limit
                    spoof_codes = []
                    for i in range(70):
                        sc_s, _, _, _ = ask(
                            cport, "GET", f"/in/{wrong_tok}/xff", HH,
                            headers={"X-Forwarded-For": f"198.51.100.{(i % 200) + 1}"},
                        )
                        spoof_codes.append(sc_s)
                    check("Caddy X-Real-IP blocks rotating X-Forwarded-For flood with 429",
                          429 in spoof_codes, True)
                finally:
                    proc.terminate()
                    try:
                        proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.communicate()

            # -- 6. Sharing has no per-IP concurrency or rate cap; /in/* does -
            def hit_many_concurrent(path: str, ip: str, count: int = 16) -> list[int]:
                with ThreadPoolExecutor(max_workers=count) as pool:
                    futs = [
                        pool.submit(ask, dport, "GET", path, H, {"X-Real-IP": ip})
                        for _ in range(count)
                    ]
                    return [f.result()[0] for f in futs]

            share_conc = hit_many_concurrent(f"/s/{share_tok}/slow", "203.0.113.77", 16)
            check("Sharing: 16 simultaneous requests from one shared IP all return 200",
                  (share_conc.count(200), share_conc.count(429)), (16, 0))

            share_burst = [
                ask(dport, "GET", f"/s/{share_tok}/", H, {"X-Real-IP": "203.0.113.78"})[0]
                for _ in range(75)
            ]
            check("Sharing: 75 rapid requests from one shared IP all return 200",
                  (share_burst.count(200), share_burst.count(429)), (75, 0))

            in_conc = hit_many_concurrent(f"/in/{tok_a}/slow", "203.0.113.79", 16)
            check("Inbound /in/*: 16 simultaneous requests from one IP hit per-IP concurrency 429",
                  200 in in_conc and 429 in in_conc, True)

            in_burst = [
                ask(dport, "GET", f"/in/{tok_a}/ping", H, {"X-Real-IP": "203.0.113.80"})[0]
                for _ in range(75)
            ]
            check("Inbound /in/*: 75 rapid requests from one IP hit per-IP rate limit 429",
                  in_burst[0] == 200 and 429 in in_burst, True)

            # Send burst past default per-IP burst (60) from a single client IP to a guessed token.
            codes = []
            for _ in range(75):
                sc, _, _, _ = ask(dport, "GET", f"/in/{wrong_tok}/flood", H,
                                  headers={"X-Forwarded-For": "203.0.113.55"})
                codes.append(sc)
            check("flooding a guessed/inbound address triggers 429 Too Many Requests",
                  429 in codes and codes[0] == 404, True)

            # Removing alpha-hook forgets its token and closes immediately
            plugins.remove("alpha-hook")
            s_rm, _, _, rec_rm = ask(dport, "GET", f"/in/{tok_a}/after-remove", H,
                                     headers={"X-Forwarded-For": "203.0.113.99"})
            check("removing alpha-hook closes address immediately",
                  (s_rm, rec_rm), (404, None))
        finally:
            if loop_holder and stop_holder:
                loop_holder[0].call_soon_threadsafe(stop_holder[0].set)
            gw_thread.join(timeout=5)
    finally:
        for srv in backends:
            srv.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)

    print(f"\n{'FAIL' if fails else 'OK'}: {fails} failed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
