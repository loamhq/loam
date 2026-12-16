#!/usr/bin/env python3
"""Verify plugin-gateway manifest link injection for top-level app plugins vs framed requests."""

import asyncio
import http.client
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-app-manifest-gw-"))
YOURS = TMP / "plugins"
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_PLUGIN_SHIPPED"] = ""
os.environ["LOAM_PLUGINS_DIR"] = str(YOURS)
os.environ["LOAM_PLUGIN_STATE"] = str(TMP / "state")
os.environ["LOAM_UI_CORE_OPTIONS"] = "none"
os.environ.pop("LOAM_PLUGIN_UNITS", None)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_plugins as P  # noqa: E402
import loam_plugin_servers as S  # noqa: E402

spec = importlib.util.spec_from_loader(
    "plugin_gateway",
    importlib.machinery.SourceFileLoader("plugin_gateway", str(AGENTS / "bin" / "plugin-gateway")),
)
GW = importlib.util.module_from_spec(spec)
spec.loader.exec_module(GW)

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:72}"
          f"{'  | ' + str(detail)[:300] if detail != '' else ''}")


def make_plugin(pid, kind):
    d = YOURS / pid
    d.mkdir(parents=True, exist_ok=True)
    (d / "PLUGIN.md").write_text(
        f"---\nid: {pid}\nname: {pid.title()}\nauthor: Maker\nversion: 1.0.0\napi: 0\n"
        f"kind: [{kind}]\ndescription: Test plugin {pid}\n"
        f"server:\n  run: python3 server/main.py\n"
        f"touches:\n  network: []\n  record: none\n  memory: none\n  server: true\n---\n\n# {pid}\n",
        encoding="utf-8",
    )
    (d / "server").mkdir(exist_ok=True)
    (d / "server" / "main.py").write_text("print('ok')\n", encoding="utf-8")


class StubHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/":
            body = b"<!doctype html><html><head><title>Plain App</title></head><body>Hi</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("ETag", '"v1"')
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/legacy":
            body = (
                b'<!doctype html><html><head>'
                b'<link rel="manifest" href="manifest.webmanifest" crossorigin="use-credentials" />'
                b'</head><body>Legacy</body></html>'
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/sub/page":
            body = (
                b'<!doctype html><html><head>'
                b'<link rel="manifest" href="custom/app.webmanifest">'
                b'</head><body>Nested</body></html>'
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/escape":
            body = (
                b'<!doctype html><html><head>'
                b'<link rel="manifest" href="../other-app/manifest.webmanifest">'
                b'</head><body>Escape</body></html>'
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/strict":
            body = b"<!doctype html><html><head><title>Strict</title></head><body>Strict</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api":
            body = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


def run_tests():
    # 1. wanted_servers() marks app plugins with is_app=True and non-app plugins with is_app=False.
    make_plugin("demo-app", "app")
    make_plugin("bg-ext", "extension")
    P.set_on("demo-app", True)
    P.set_on("bg-ext", True)
    want = P.wanted_servers()
    check("wanted_servers sets is_app=True for app plugin",
          want.get("demo-app", {}).get("is_app") is True, want.get("demo-app"))
    check("wanted_servers sets is_app=False for extension-only plugin",
          want.get("bg-ext", {}).get("is_app") is False, want.get("bg-ext"))

    # 2. Spin up stub upstream server and plugin-gateway on ephemeral loopback ports.
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
    up_port = upstream.server_address[1]
    t_up = threading.Thread(target=upstream.serve_forever, daemon=True)
    t_up.start()

    S.state_dir().mkdir(parents=True, exist_ok=True)
    (S.state_dir() / "ports.json").write_text(
        json.dumps({"ports": {"demo-app": up_port, "bg-ext": up_port}}),
        encoding="utf-8",
    )
    S.write_gateway_state(want, None, services=[])

    # Run gateway asyncio server in a background thread.
    ready = threading.Event()
    gw_port_box = []
    loop_box = []

    def gw_thread():
        async def _serve():
            sup = GW.GatewaySupervisor(managed_fn=lambda: False)
            srv = await asyncio.start_server(
                lambda r, w: GW.handle(r, w, supervisor=sup),
                "127.0.0.1",
                0,
            )
            gw_port_box.append(srv.sockets[0].getsockname()[1])
            loop_box.append(asyncio.get_running_loop())
            ready.set()
            async with srv:
                await srv.serve_forever()

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_serve())
        except asyncio.CancelledError:
            pass

    t_gw = threading.Thread(target=gw_thread, daemon=True)
    t_gw.start()
    ready.wait(timeout=5)
    gw_port = gw_port_box[0]

    def get(path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", gw_port, timeout=5)
        try:
            conn.request("GET", path, headers={"Host": "loam.example.test", **(headers or {})})
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, hdrs, body
        finally:
            conn.close()

    expected_tag = (
        '<link rel="manifest" href="/app-manifests/demo-app/manifest.webmanifest" '
        'crossorigin="use-credentials" data-loam-manifest>'
    )

    expected_script = '<script defer src="/loam-install.js" data-loam-install></script>'

    # Top-level document request injects manifest link, install card script, and Vary: Sec-Fetch-Dest.
    st, hdrs, body = get("/x/demo-app/", {"Sec-Fetch-Dest": "document"})
    check("top-level app HTML gets manifest link with use-credentials",
          st == 200 and expected_tag in body and "Sec-Fetch-Dest" in hdrs.get("vary", ""),
          f"st={st} vary={hdrs.get('vary')} body={body}")
    check("top-level app HTML gets deferred /loam-install.js script",
          st == 200 and expected_script in body,
          body)
    check("top-level app HTML strips stale upstream ETag",
          "etag" not in hdrs, hdrs.get("etag", ""))

    # Existing plugin manifest link is routed through Loam with ?src= so its fields are preserved.
    expected_legacy_tag = (
        '<link rel="manifest" href="/app-manifests/demo-app/manifest.webmanifest?src=manifest.webmanifest" '
        'crossorigin="use-credentials" data-loam-manifest>'
    )
    st, hdrs, body = get("/x/demo-app/legacy", {"Sec-Fetch-Dest": "document"})
    check("existing plugin manifest link preserves plugin manifest path via ?src= and adds install script",
          st == 200 and expected_legacy_tag in body and expected_script in body and 'href="manifest.webmanifest"' not in body,
          body)

    # Nested page relative manifest href resolves cleanly under /x/<id>/.
    expected_nested_tag = (
        '<link rel="manifest" href="/app-manifests/demo-app/manifest.webmanifest?src=sub/custom/app.webmanifest" '
        'crossorigin="use-credentials" data-loam-manifest>'
    )
    st, hdrs, body = get("/x/demo-app/sub/page", {"Sec-Fetch-Dest": "document"})
    check("nested page relative manifest href resolves under /x/<id>/",
          st == 200 and expected_nested_tag in body,
          body)

    # Cross-plugin / path-traversal manifest href is stripped to bare Loam manifest link.
    st, hdrs, body = get("/x/demo-app/escape", {"Sec-Fetch-Dest": "document"})
    check("cross-plugin manifest href drops ?src= safely",
          st == 200 and expected_tag in body and "?src=" not in body,
          body)

    # Restrictive default-src 'none' CSP gets manifest-src and install-card directives for top-level app.
    st, hdrs, body = get("/x/demo-app/strict", {"Sec-Fetch-Dest": "document"})
    csp = hdrs.get("content-security-policy", "")
    check("default-src none CSP gets manifest-src self for top-level app",
          st == 200 and "manifest-src 'self'" in csp and "style-src 'self'" in csp and "img-src 'self'" in csp and "connect-src 'self'" in csp,
          csp)

    # Framed request inside Apps leaves HTML completely untouched.
    st, hdrs, body = get("/x/demo-app/", {"Sec-Fetch-Dest": "iframe"})
    check("framed app HTML (Sec-Fetch-Dest: iframe) gets NO injected manifest link or install script",
          st == 200 and "data-loam-manifest" not in body and "data-loam-install" not in body and "/app-manifests/" not in body,
          body)

    # Non-app server plugin HTML is never rewritten even top-level.
    st, hdrs, body = get("/x/bg-ext/", {"Sec-Fetch-Dest": "document"})
    check("non-app plugin HTML is not rewritten",
          st == 200 and "data-loam-manifest" not in body and "data-loam-install" not in body and "/app-manifests/" not in body,
          body)

    # JSON response on an app plugin passes through untouched.
    st, hdrs, body = get("/x/demo-app/api", {"Accept": "text/html"})
    check("non-HTML response on app plugin is untouched",
          st == 200 and json.loads(body) == {"ok": True},
          body)

    upstream.shutdown()


try:
    run_tests()
finally:
    shutil.rmtree(TMP, ignore_errors=True)

if not all(results):
    sys.exit(1)
print(f"\nAll {len(results)} checks passed.")
