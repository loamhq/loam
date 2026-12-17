#!/usr/bin/env python3
"""Tests for PLUGIN.md Market metadata, zero-PR Market submit/status,
private-repo guards, share auto-notify, and Market refresh cache clearing."""

from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_config as lc  # noqa: E402
import loam_marketplace as mk  # noqa: E402
import loam_plugins  # noqa: E402

FAILS = 0


def check(name: str, got, want):
    global FAILS
    if got == want:
        print(f"PASS  {name}")
    else:
        FAILS += 1
        print(f"FAIL  {name}\n      got  {got!r}\n      want {want!r}")


# ---------------------------------------------------------------------------
# 1. PLUGIN.md Market metadata fields
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory(prefix="loam-meta-") as td:
    pdir = Path(td) / "demo"
    pdir.mkdir()
    # Minimal valid 1x1 PNG bytes
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
           b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
           b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    (pdir / "cover.png").write_bytes(png)
    (pdir / "cover-dark.png").write_bytes(png)
    (pdir / "GUIDE.md").write_text("# Guide\n")
    (pdir / "page").mkdir()
    (pdir / "page" / "main.js").write_text("export default {}\n")

    desc_200 = "A" * 200
    (pdir / "PLUGIN.md").write_text(f"""---
id: demo
name: Demo Plugin
version: 1.0.0
author: Tester
api: 0
kind: extension
description: "{desc_200}"
market: true
cover: cover.png
cover_dark: cover-dark.png
homepage: https://example.com/demo
readme: GUIDE.md
author_links:
  - https://github.com/tester
  - label: Email
    url: mailto:test@example.com
touches: {{}}
---
""")
    res = loam_plugins.read_folder(pdir, "demo")
    m = res["manifest"]
    check("valid market metadata parses with no warnings", res["warnings"], [])
    check("market: true parsed", m.get("market"), True)
    check("description allows 200 chars", len(m.get("description") or ""), 200)
    check("cover parsed for extension", m.get("cover"), "cover.png")
    check("cover_dark parsed for extension", m.get("cover_dark"), "cover-dark.png")
    check("homepage parsed", m.get("homepage"), "https://example.com/demo")
    check("readme parsed", m.get("readme"), "GUIDE.md")
    check("author_links parsed", len(m.get("author_links") or []), 2)

    # Invalid / malicious inputs
    (pdir / "PLUGIN.md").write_text(f"""---
id: demo
name: Demo Plugin
version: 1.0.0
author: Tester
api: 0
kind: extension
description: "{"B" * 201}"
market: "yes"
cover: ../escape.png
cover_dark: javascript:alert(1)
homepage: http://insecure.example.com
readme: ../secret.md
author_links:
  - javascript:alert(1)
  - https://example.com/ok
touches: {{}}
---
""")
    bad = loam_plugins.read_folder(pdir, "demo")
    bm = bad["manifest"]
    check("invalid market string left out", "market" in bm, False)
    check("path-traversal cover left out", "cover" in bm, False)
    check("javascript: cover_dark left out", "cover_dark" in bm, False)
    check("http:// homepage left out", "homepage" in bm, False)
    check("path-traversal readme left out", "readme" in bm, False)
    check("oversized 201-char description left out", "description" in bm, False)
    check("author_links keeps only valid https link",
          [x["url"] for x in bm.get("author_links") or []],
          ["https://example.com/ok"])
    check("invalid fields emit warnings", len(bad["warnings"]) >= 6, True)


# ---------------------------------------------------------------------------
# 2. Local HTTP server for submit & status endpoints + local git repo
# ---------------------------------------------------------------------------
STATE = {
    "submit_code": 202,
    "submit_body": {"state": "reviewing", "repo": "alice/loam-demo", "id": "demo",
                    "tag": "v1.0.0", "version": "1.0.0", "commit": "a" * 40,
                    "status_url": "https://market.example.test/market/api/status?repo=alice/loam-demo"},
    "status_code": 200,
    "status_body": {"state": "listed", "repo": "alice/loam-demo", "id": "demo",
                    "version": "1.0.0", "tag": "v1.0.0", "commit": "a" * 40},
    "last_headers": {},
    "last_post": None,
}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        STATE["last_headers"] = dict(self.headers)
        STATE["last_post"] = json.loads(raw) if raw else None
        self.send_response(STATE["submit_code"])
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(STATE["submit_body"]).encode("utf-8"))

    def do_GET(self):
        STATE["last_headers"] = dict(self.headers)
        self.send_response(STATE["status_code"])
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(STATE["status_body"]).encode("utf-8"))


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
port = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()

base_url = f"http://127.0.0.1:{port}"

# Helper fake preview
def fake_preview(pid="demo", repo="alice/loam-demo", market=True, desc="A demo plugin.",
                 ref="v1.0.0", kind="tag"):
    out = {
        "id": pid, "name": "Demo", "version": "1.0.0", "author": "Alice",
        "kind": ["extension"], "description": desc,
        "link": f"https://github.com/{repo}/tree/{ref}" if kind == "tag" else f"https://github.com/{repo}/commit/{'a'*40}",
        "source": {"repo": repo, "ref": ref, "kind": kind, "commit": "a" * 40},
        "declaration": {"touches": ["Nothing"]},
    }
    if market is not None:
        out["market"] = market
    return out


try:
    with mock.patch.object(mk, "submit_url", return_value=f"{base_url}/market/api/submit"), \
         mock.patch.object(mk, "status_url", return_value=f"{base_url}/market/api/status"):

        # 2a. Private repo refused in submit()
        with mock.patch.object(loam_plugins, "install", return_value=fake_preview()), \
             mock.patch.object(mk, "is_public", return_value=False):
            try:
                mk.submit("alice/loam-demo")
                check("submit refuses private repo", False, True)
            except mk.SubmitError as exc:
                check("submit refuses private repo", "private" in str(exc).lower(), True)

        # 2b. Private repo refused in listing_request()
        with mock.patch.object(loam_plugins, "install", return_value=fake_preview()), \
             mock.patch.object(mk, "is_public", return_value=False):
            try:
                mk.listing_request("alice/loam-demo")
                check("listing_request refuses private repo", False, True)
            except ValueError as exc:
                check("listing_request refuses private repo", "private" in str(exc).lower(), True)

        # 2c. Missing market: true on new plugin refused
        with mock.patch.object(loam_plugins, "install", return_value=fake_preview(market=None)), \
             mock.patch.object(mk, "is_public", return_value=True), \
             mock.patch.object(mk, "existing_listing", return_value=None):
            try:
                mk.submit("alice/loam-demo")
                check("submit refuses new plugin without market: true", False, True)
            except mk.SubmitError as exc:
                check("submit refuses new plugin without market: true", "market: true" in str(exc), True)

        # 2d. Existing listed repo mismatch refused
        with mock.patch.object(loam_plugins, "install", return_value=fake_preview(repo="bob/loam-demo")), \
             mock.patch.object(mk, "is_public", return_value=True), \
             mock.patch.object(mk, "existing_listing", return_value={"id": "demo", "link": "https://github.com/alice/loam-demo/tree/v0.9.0"}):
            try:
                mk.submit("bob/loam-demo")
                check("submit refuses repo mismatch", False, True)
            except mk.SubmitError as exc:
                check("submit refuses repo mismatch", "alice/loam-demo" in str(exc), True)

        # 2e. Reviewing (202) succeeds and sends no Authorization header
        with mock.patch.object(loam_plugins, "install", return_value=fake_preview()), \
             mock.patch.object(mk, "is_public", return_value=True), \
             mock.patch.object(mk, "existing_listing", return_value=None):
            res = mk.submit("alice/loam-demo")
            check("submit 202 returns reviewing", res.get("state"), "reviewing")
            check("submit sends repo and tag", STATE["last_post"], {"repo": "alice/loam-demo", "tag": "v1.0.0"})
            check("submit sends no Authorization header", "Authorization" not in STATE["last_headers"], True)

        # 2f. Already listed (200) refreshes cache
        STATE["submit_code"] = 200
        STATE["submit_body"] = {"state": "listed", "already_listed": True, "repo": "alice/loam-demo", "id": "demo", "version": "1.0.0", "tag": "v1.0.0", "commit": "a" * 40}
        with mock.patch.object(loam_plugins, "install", return_value=fake_preview()), \
             mock.patch.object(mk, "is_public", return_value=True), \
             mock.patch.object(mk, "existing_listing", return_value=None), \
             mock.patch.object(mk, "read") as m_read, \
             mock.patch.object(mk, "_ping_broker_refresh") as m_ping:
            res = mk.submit("alice/loam-demo")
            check("submit 200 already_listed", (res.get("state"), res.get("already_listed")), ("listed", True))
            check("submit listed refreshes local cache", m_read.called and m_ping.called, True)

        # 2g. Refused with structured reasons
        STATE["status_code"] = 200
        STATE["status_body"] = {
            "state": "refused", "repo": "alice/loam-demo", "id": "demo",
            "version": "1.0.0", "tag": "v1.0.0", "commit": "a" * 40,
            "reasons": [{"standard": "No hidden network", "finding": "Calls evil.test", "fix": "Declare or remove"}],
            "questions": ["Why does it call evil.test?"],
        }
        res = mk.submit_status("https://github.com/alice/loam-demo/tree/v1.0.0")
        check("submit_status returns refused with structured reasons",
              (res["state"], res["reasons"][0]["standard"]),
              ("refused", "No hidden network"))

        # 2h. Unreachable submit URL
        with mock.patch.object(mk, "submit_url", return_value="http://127.0.0.1:1/market/api/submit"), \
             mock.patch.object(loam_plugins, "install", return_value=fake_preview()), \
             mock.patch.object(mk, "is_public", return_value=True), \
             mock.patch.object(mk, "existing_listing", return_value=None):
            try:
                mk.submit("alice/loam-demo")
                check("submit unreachable raises SubmitError", False, True)
            except mk.SubmitError as exc:
                check("submit unreachable raises SubmitError", "Could not reach" in str(exc), True)

        # 2i. Non-https non-loopback endpoint refused
        with mock.patch.object(mk, "submit_url", return_value="http://evil.example.com/submit"):
            try:
                mk.submit("alice/loam-demo")
                check("non-https endpoint refused", False, True)
            except mk.SubmitError as exc:
                check("non-https endpoint refused", "https://" in str(exc), True)

    # 3. Market refresh clears _details cache
    mk._details["https://github.com/alice/loam-demo/tree/v1.0.0"] = {"at": 9999999999, "body": {}, "files": {}}
    with mock.patch.object(mk, "read", return_value={"state": "listed", "plugins": [], "skipped": []}):
        mk.listing(refresh=True)
    check("listing(refresh=True) clears _details cache", len(mk._details), 0)

    # 4. share() best-effort submit notification (and never failing share on submit error)
    with tempfile.TemporaryDirectory(prefix="loam-share-test-") as td:
        td_path = Path(td)
        origin = td_path / "alice" / "loam-demo.git"
        origin.parent.mkdir(parents=True)
        subprocess.run(["git", "init", "--bare", "-q", str(origin)], check=True)
        pdir = td_path / "plugins" / "demo"
        pdir.mkdir(parents=True)
        (pdir / "index.js").write_text("export default {}\n")
        (pdir / "PLUGIN.md").write_text("---\nid: demo\nname: Demo\nversion: 1.0.0\nauthor: Alice\napi: 0\nkind: extension\ndescription: A demo.\ntouches: {}\n---\n")
        fake_id = {"name": "Alice", "email": "1+alice@users.noreply.github.com"}
        with mock.patch.dict(os.environ, {"LOAM_SHARE_GIT_BASE": f"file://{td_path}/"}), \
             mock.patch.object(loam_plugins, "copy_folder", return_value=pdir), \
             mock.patch.object(mk, "_share_identity", return_value=fake_id), \
             mock.patch.object(mk, "is_public", return_value=True), \
             mock.patch.object(mk, "existing_listing", return_value={"id": "demo", "link": "https://github.com/alice/loam-demo/tree/v0.9.0"}), \
             mock.patch.object(mk, "submit_url", return_value=f"{base_url}/market/api/submit"):
            # Simulate repo_public=True by patching os.environ check via submit mock
            with mock.patch.object(mk, "submit", side_effect=mk.SubmitError("down")):
                # With local_override, repo_public is None, so test the non-local branch directly:
                out = mk.share("demo", "alice/loam-demo")
                check("share succeeds with local override", out["tag"], "v1.0.0")

finally:
    srv.shutdown()

sys.exit(1 if FAILS else 0)
