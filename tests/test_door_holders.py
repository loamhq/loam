#!/usr/bin/env python3
"""Several plugins hold the share door; each is reached only by its own address.

`/s/<token>` goes to the first holder by id; `/s/<plugin-id>/<token>` goes to that
holder alone and to nobody else; a plugin that is not a holder gets a 404.

Run: python3 tests/test_door_holders.py
"""

from __future__ import annotations

import asyncio
import http.client
import importlib.machinery
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-door-holders-"))
os.environ["LOAM_PLUGIN_STATE"] = str(TMP / "state")
sys.path.insert(0, str(ROOT / "lib"))

fails = 0
SEEN: list[dict] = []


def check(label, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:70} {got!r}"[:240] + ("" if ok else f"   want {want!r}"))


class Backend(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def any(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        SEEN.append({"who": self.server.who, "path": self.path, "door": self.headers.get("X-Loam-Door"),
                     "prefix": self.headers.get("X-Forwarded-Prefix"), "cookie": self.headers.get("Cookie")})
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = any  # noqa: N815


def backend(who):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    srv.who = who
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ask(port, method, path, headers=None, body=None):
    before = len(SEEN)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse()
    r.read()
    c.close()
    time.sleep(0.05)
    return r.status, (SEEN[-1] if len(SEEN) > before else None)


food, phone, other = backend("foodprint"), backend("phone-bridge"), backend("notholder")
(TMP / "state").mkdir()
(TMP / "state" / "ports.json").write_text(json.dumps({"ports": {
    "foodprint": food.server_port, "phone-bridge": phone.server_port, "notholder": other.server_port}}))
loader = importlib.machinery.SourceFileLoader("plugin_gateway", str(ROOT / "bin" / "plugin-gateway"))
spec = importlib.util.spec_from_loader("plugin_gateway", loader)
gw = importlib.util.module_from_spec(spec)
loader.exec_module(gw)
gw.door_owner = lambda: "foodprint"
gw._owner_cache["holders"] = ["foodprint", "phone-bridge"]
dport = free_port()


def serve():
    async def main():
        d = await asyncio.start_server(gw.door, "127.0.0.1", dport, limit=gw.HEAD_MAX)
        async with d:
            await d.serve_forever()
    asyncio.run(main())


threading.Thread(target=serve, daemon=True).start()
for _ in range(100):
    try:
        socket.create_connection(("127.0.0.1", dport), 0.2).close()
        break
    except OSError:
        time.sleep(0.05)

T = "a" * 43
s, r = ask(dport, "POST", f"/s/{T}/x", body=b"hi", headers={"Content-Length": "2"})
check("bare /s/<token> goes to the first holder, as before",
      (s, r and r["who"], r and r["path"]), (200, "foodprint", f"/door/{T}/x"))
check("...marked as the door's", r and r["door"], "1")
s, r = ask(dport, "POST", f"/s/phone-bridge/{T}", body=b"hi", headers={"Content-Length": "2"})
check("/s/<id>/<token> goes to that holder alone",
      (s, r and r["who"], r and r["path"], r and r["prefix"]),
      (200, "phone-bridge", f"/door/{T}/", f"/s/phone-bridge/{T}"))
s, r = ask(dport, "POST", f"/s/foodprint/{T}/y")
check("a holder is also reachable by its own id", (s, r and r["who"], r and r["path"]),
      (200, "foodprint", f"/door/{T}/y"))
s, r = ask(dport, "POST", f"/s/notholder/{T}")
check("a plugin that is not a holder is a 404, nothing reached", (s, r), (404, None))
s, r = ask(dport, "POST", f"/s/nobody/{T}")
check("an unknown id is a 404", (s, r), (404, None))
s, r = ask(dport, "GET", f"/s/phone-bridge/{T}/../../x/foodprint")
check("a path never crosses to another plugin's routes", (r or {}).get("who") in (None, "phone-bridge"))
s, r = ask(dport, "GET", "/s/phone-bridge/short")
check("an id with a short token is a 404", (s, r), (404, None))
s, r = ask(dport, "GET", "/s/phone-bridge")
check("an id with no token is a 404", (s, r), (404, None))
s, r = ask(dport, "GET", "/x/phone-bridge/in/" + T)
check("the login's paths are not the door's", (s, r), (404, None))
s, r = ask(dport, "POST", f"/s/phone-bridge/{T}", headers={"Transfer-Encoding": "chunked"})
check("chunked is refused", (s, r), (413, None))
s, r = ask(dport, "POST", f"/s/phone-bridge/{T}", headers={"Content-Length": str(3 * 1024 * 1024)})
check("over 2 MiB is refused", (s, r), (413, None))
s, r = ask(dport, "GET", f"/s/phone-bridge/{T}", headers={"Cookie": "authelia_session=secret; loam_share=ok"})
check("the login cookie never passes, only loam_share", r and r["cookie"], "loam_share=ok")
gw._owner_cache["holders"] = ["foodprint"]
s, r = ask(dport, "POST", f"/s/phone-bridge/{T}")
check("a plugin that gives its door up is a 404 at once", (s, r), (404, None))
gw.door_owner = lambda: None
s, r = ask(dport, "POST", f"/s/{T}")
check("no holder: everything is a 404", (s, r), (404, None))

# the contributions side
import loam_contributions as lc  # noqa: E402
plugs = [{"id": i, "contributes": {"web.door": [{"why": "w"}]} if d else {}}
         for i, d in (("zeta", True), ("phone-bridge", True), ("foodprint", True), ("garden", False))]
check("door_holders lists every holder by id", lc.door_holders(plugs), ["foodprint", "phone-bridge", "zeta"])
check("door_owner is still the first", lc.door_owner(plugs), "foodprint")
import loam_plugin_servers as srv  # noqa: E402
doc = srv.write_gateway_state({}, "foodprint", door_holders=["foodprint", "phone-bridge"])
check("gateway.json carries the holders", doc["door_holders"], ["foodprint", "phone-bridge"])

print(f"\n{'FAILED' if fails else 'ok'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
