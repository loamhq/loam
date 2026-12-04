#!/usr/bin/env python3
"""Test thread list plugin places and per-owner plugin JSON state (/v1/plugins/<id>/data)."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
YOURS = TMP / "plugins"
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_PLUGIN_SHIPPED"] = str(TMP / "shipped")
os.environ["LOAM_PLUGINS_DIR"] = str(YOURS)
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "ai-labs").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_plugins as P  # noqa: E402

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:68}"
          f"{'  | ' + str(detail)[:240] if detail != '' else ''}")


def expect_error(fn, status, needle):
    try:
        fn()
    except P.PluginError as exc:
        return exc.status == status and needle in exc.message, (exc.status, exc.message, exc.detail)
    return False, "did not raise"


folder = YOURS / "sample-folders"
(folder / "page").mkdir(parents=True)
(folder / "page" / "main.js").write_text("export function activate() {}\n", encoding="utf-8")
(folder / "PLUGIN.md").write_text(
    "---\n"
    "id: sample-folders\n"
    "name: Sample folders\n"
    "version: 0.1.0\n"
    "api: 0\n"
    "kind: [extension]\n"
    "places: [thread.list.group, thread.menu.item, app.overlay]\n"
    "touches:\n"
    "  network: []\n"
    "  record: write\n"
    "  memory: none\n"
    "---\n"
    "Group threads inline.\n",
    encoding="utf-8",
)

parsed = P.read_folder(folder, "sample-folders")
check("thread.list.group and thread.menu.item produce no manifest warnings",
      parsed["warnings"] == [] and "broken" not in parsed, parsed)

# Initial read returns empty dict with revision None and creates no file on disk.
initial = P.plugin_state("sample-folders")
check("absent state returns empty value and null revision without writing",
      initial == {"plugin": "sample-folders", "value": {}, "revision": None}
      and not P.state_path("sample-folders").exists(), initial)

# First write with base_revision=None succeeds and writes under _data/<id>/state.json.
payload = {"version": 1, "folders": {"f1": {"name": "Plugins", "pinned": False}}, "membership": {"t-1": "f1"}}
saved = P.set_plugin_state("sample-folders", payload, base_revision=None, has_base=True)
check("first PUT creates state.json outside the plugin folder with revision",
      saved["value"] == payload and isinstance(saved["revision"], str) and len(saved["revision"]) == 16
      and P.state_path("sample-folders") == YOURS / "_data" / "sample-folders" / "state.json"
      and P.state_path("sample-folders").is_file(), saved)

reread = P.plugin_state("sample-folders")
check("GET returns stored value and matching revision",
      reread == saved, reread)

# Stale base_revision raises 409 carrying the current value and revision.
try:
    P.set_plugin_state("sample-folders", {"version": 1, "folders": {}},
                       base_revision="wrong-rev", has_base=True)
    check("stale base_revision raises 409 with current value/revision", False, "did not raise")
except P.PluginError as exc:
    check("stale base_revision raises 409 with current value/revision",
          exc.status == 409 and exc.detail.get("revision") == saved["revision"]
          and exc.detail.get("value") == payload, (exc.status, exc.detail))

# Matching base_revision updates cleanly.
payload2 = {"version": 1, "folders": {"f1": {"name": "Tools", "pinned": True}}, "membership": {"t-1": "f1"}}
saved2 = P.set_plugin_state("sample-folders", payload2, base_revision=saved["revision"], has_base=True)
check("matching base_revision updates and advances revision",
      saved2["value"] == payload2 and saved2["revision"] != saved["revision"], saved2)

# Unconditional PUT (no base_revision) also works.
saved3 = P.set_plugin_state("sample-folders", {"empty": True})
check("PUT without base_revision succeeds", saved3["value"] == {"empty": True}, saved3)

# Validation errors: non-dict, NaN, oversized (> 64 KiB), unknown plugin.
ok, d = expect_error(lambda: P.set_plugin_state("sample-folders", ["not", "object"]), 400, "JSON object")
check("non-object value rejected with 400", ok, d)

ok, d = expect_error(lambda: P.set_plugin_state("sample-folders", {"bad": float("nan")}), 400, "valid JSON")
check("NaN value rejected with 400", ok, d)

ok, d = expect_error(lambda: P.set_plugin_state("sample-folders", {"big": "x" * 70000}), 413, "64 KiB")
check("oversized value rejected with 413", ok, d)

ok, d = expect_error(lambda: P.plugin_state("no-such-plugin"), 404, "no plugin")
check("unknown plugin rejected with 404", ok, d)

# No leftover .tmp file on disk.
leftovers = list(P.state_path("sample-folders").parent.glob("*.tmp"))
check("atomic write leaves no .tmp file", leftovers == [], leftovers)

# End-to-end broker HTTP route: GET / PUT / 409 / 400 / 405.
import asyncio  # noqa: E402
import importlib.machinery  # noqa: E402
import importlib.util  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)


class FakeBroker:
    sessions: dict = {}
    token = "test-token"


async def broker_http(port, method, path, body=None):
    def go():
        hdrs = {"Authorization": "Bearer test-token", "Content-Type": "application/json"}
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            raw_body = exc.read()
            return exc.code, json.loads(raw_body) if raw_body else {}
    return await asyncio.to_thread(go)


async def test_broker_routes():
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = FakeBroker()
    tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    try:
        st, body = await broker_http(port, "GET", "/v1/plugins/sample-folders/data")
        check("HTTP GET /v1/plugins/<id>/data returns stored value and revision",
              st == 200 and body["value"] == {"empty": True} and body["revision"] == saved3["revision"], (st, body))
        st, body = await broker_http(port, "PUT", "/v1/plugins/sample-folders/data",
                                     {"value": {"folders": {"f2": {"name": "Work"}}},
                                      "base_revision": saved3["revision"]})
        check("HTTP PUT /v1/plugins/<id>/data updates value",
              st == 200 and body["value"] == {"folders": {"f2": {"name": "Work"}}}, (st, body))
        new_rev = body["revision"]
        st, body = await broker_http(port, "PUT", "/v1/plugins/sample-folders/data",
                                     {"value": {}, "base_revision": "stale"})
        check("HTTP PUT with stale base_revision returns 409",
              st == 409 and body["revision"] == new_rev, (st, body))
        st, body = await broker_http(port, "PUT", "/v1/plugins/sample-folders/data", {"wrong": 1})
        check("HTTP PUT missing value returns 400", st == 400, (st, body))
        st, body = await broker_http(port, "POST", "/v1/plugins/sample-folders/data", {"value": {}})
        check("HTTP POST /v1/plugins/<id>/data returns 405", st == 405, (st, body))
    finally:
        tcp.close()
        await tcp.wait_closed()


asyncio.run(test_broker_routes())

shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if results and all(results) else 1)
