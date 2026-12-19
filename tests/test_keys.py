#!/usr/bin/env python3
"""Validate shared provider-key declarations, storage and access for plugins.

Run: python3 tests/test_keys.py
"""

import asyncio
import http.server
import importlib.machinery
import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-keys-"))
YOURS = TMP / "yours"
SHIPPED = TMP / "shipped"
YOURS.mkdir()
SHIPPED.mkdir()
os.environ["LOAM_PLUGIN_SHIPPED"] = str(SHIPPED)
os.environ["LOAM_PLUGINS_DIR"] = str(YOURS)
os.environ["LOAM_PLUGIN_STATE"] = str(TMP / "plugin-state")
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_CONTRIBUTIONS_FOLLOW"] = "0"
os.environ["LOAM_THREADS_STATE"] = str(TMP / "threads")
os.environ["LOAM_UI_CORE_OPTIONS"] = "none"
os.environ["LOAM_UI_APPEARANCE_REGISTRY"] = "none"
os.environ["LOAM_SECRETS_FILE"] = str(TMP / "box-secrets.env")
(TMP / "vault").mkdir()
(TMP / "box-secrets.env").write_text("# the box's own\nGEMINI_API_KEY=AIzaBOX\n")

# Register a provider in an install's configuration, with an isolated validator.
checker = TMP / "check-project.py"
checker.write_text("""import json, sys
token = json.load(sys.stdin)["EXAMPLE_TOKEN"]
print(json.dumps({"ok": token == "fixture-project-token", "why": f"Checked {token}"}))
""")
meta_checker = TMP / "check-meta.py"
meta_checker.write_text("""import json, sys
token = json.load(sys.stdin)["BOT_TOKEN"]
if token == "good-bot-token-0001":
    print(json.dumps({
        "ok": True,
        "why": f"Accepted bot for {token}",
        "subject": "Sample Bot",
        "link": {"label": "Add the bot to your server", "href": "https://example.com/oauth2/authorize?client_id=123"}
    }))
elif token == "bad-link-token-0002":
    print(json.dumps({
        "ok": True,
        "why": "Accepted with unsafe link",
        "subject": f"Bot {token}",
        "link": {"label": "Unsafe", "href": "javascript:alert(1)"}
    }))
else:
    print(json.dumps({
        "ok": False,
        "why": f"Rejected {token}",
        "subject": "Should Not Keep",
        "link": {"label": "Should Not Keep", "href": "https://example.com/nope"}
    }))
""")
json_checker = TMP / "check-json.py"
json_checker.write_text("""import json, sys
raw = json.load(sys.stdin)["APP_CLIENT_JSON"]
doc = json.loads(raw)
web = doc.get("web") or {}
if not web.get("client_id") or not web.get("client_secret"):
    print(json.dumps({"ok": False, "why": "Missing client_id or client_secret"}))
else:
    print(json.dumps({
        "ok": True,
        "why": f"Valid Web JSON for {web['client_id']} (leaked {web['client_secret']})",
        "subject": web.get("project_id") or web["client_id"]
    }))
""")
config = TMP / "loam.toml"
original = os.environ.get("LOAM_CONFIG")
config.write_text((Path(original).read_text() if original else "") + f"""
[keys.providers.example-cloud]
name = "Example Cloud"
fields = [{{name = "EXAMPLE_TOKEN", label = "API token"}}]
check_command = [{json.dumps(sys.executable)}, {json.dumps(str(checker))}]
projects = true

[keys.providers.example-bot]
name = "Example Bot"
where = "https://example.com/portal"
note = "Enable both bot intents in the portal."
fields = [{{name = "BOT_TOKEN", label = "Bot token"}}]
check_command = [{json.dumps(sys.executable)}, {json.dumps(str(meta_checker))}]

[keys.providers.example-json]
name = "Example JSON App"
where = "https://example.com/clients"
note = "Upload the downloaded Web client JSON."
fields = [{{name = "APP_CLIENT_JSON", label = "OAuth client JSON", format = "json"}}]
check_command = [{json.dumps(sys.executable)}, {json.dumps(str(json_checker))}]
""")
os.environ["LOAM_CONFIG"] = str(config)



def plugin(pid, head, layer=SHIPPED):
    folder = layer / pid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "PLUGIN.md").write_text(
        f"---\nid: {pid}\nname: {pid.title()}\nversion: 1.0.0\napi: 0\n"
        f"kind: [extension]\n{head}---\n\n{pid}.\n")


plugin("pics", "keys:\n  - provider: openai\n    why: makes the pictures\n    optional: true\n"
               "  - provider: google\n    why: makes them too\n    optional: true\n")
plugin("talk", "keys:\n  - provider: google\n    why: speaks\n")
plugin("plain", "")
plugin("odd", "keys:\n  - provider: replicate\n    name: Replicate\n    why: runs models\n"
              "    fields: [{name: REPLICATE_API_TOKEN, label: API token}]\n")
plugin("jsonplug", "keys:\n  - provider: custom-json\n    name: Custom JSON\n    why: holds a client json\n"
                   "    fields: [{name: CUSTOM_CLIENT_JSON, label: Client JSON, format: json}]\n"
                   "  - provider: example-json\n    why: uses the host json provider\n")
plugin("badfmt", "keys:\n  - provider: bad-fmt\n    name: Bad Format\n    why: wrong format\n"
                 "    fields: [{name: BAD_FMT_KEY, label: Key, format: xml}]\n")
plugin("wrong", "keys:\n  - provider: replicate\n    why: no fields\n")
plugin("twice", "keys: [openai, openai]\n")
# A manifest can declare a provider key alongside the legacy secret with the same name.
plugin("both", layer=TMP / "loose", head="keys:\n  - provider: google\n    why: speaks\n"
               'contributes: {"settings.secret":[{"name":"GEMINI_API_KEY","label":"Gemini API key"},'
               '{"name":"OWN_TOKEN","label":"Its own service"}]}\n')

sys.path.insert(0, str(AGENTS / "lib"))
import loam_plugins as lp  # noqa: E402
import loam_contributions as c  # noqa: E402
import loam_keys as k  # noqa: E402

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:72}"
          f"{'  | ' + str(detail)[:300] if detail != '' else ''}")


def row(pid):
    return next(r for r in lp._rows() if r["id"] == pid)


# -- the manifest -----------------------------------------------------------------
pics = row("pics")
check("keys: a known provider takes Loam's fields",
      [x["provider"] for x in pics["keys"]] == ["openai", "google"]
      and pics["keys"][0]["fields"][0]["name"] == "OPENAI_API_KEY", pics.get("keys"))
check("keys: the declaration shows them beside touches",
      pics["declaration"]["touches"]["keys"] == [
          {"provider": "openai", "name": "OpenAI", "why": "makes the pictures", "optional": True},
          {"provider": "google", "name": "Google Gemini", "why": "makes them too", "optional": True}],
      pics["declaration"]["touches"].get("keys"))
found = lp.read_folder(TMP / "loose" / "both")
both = lp.declaration(found["manifest"], found["has"])["touches"]
check("keys: a pasted secret named as a declared provider's field is shown once, as that key",
      (both["keys"][0]["provider"], both.get("secrets")) == ("google", ["OWN_TOKEN"]), both)
odd = row("odd")
check("keys: an unknown provider brings its own name and fields",
      odd["keys"][0]["name"] == "Replicate"
      and odd["keys"][0]["fields"][0]["name"] == "REPLICATE_API_TOKEN", odd.get("keys"))
check("keys: an unknown provider without fields breaks the row, in a sentence",
      "needs a `name`" in (row("wrong")["broken"] or ""), row("wrong")["broken"])
check("keys: a provider named twice breaks the row",
      "named twice" in (row("twice")["broken"] or ""), row("twice")["broken"])
before = row("talk")["declaration"]
after = {**before, "touches": {**before["touches"],
                               "keys": before["touches"]["keys"] + [
                                   {"provider": "openai", "name": "OpenAI", "why": "x"}]}}
check("a later version that adds a provider asks again",
      "keys" in lp.added(before, after), lp.added(before, after))


# -- a fake OpenAI ------------------------------------------------------------------
class Fake(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        good = auth == "Bearer sk-good-0000000000001234"
        code = 200 if good else 401
        data = json.dumps({"data": []} if code == 200 else {"error": {"message": "bad"}}).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["LOAM_OPENAI_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"

GOOD = "sk-good-0000000000001234"
try:
    k.set_shared("openai", {"value": "sk-wrong"})
    refused = False
except k.KeyError_ as exc:
    refused = "not a valid API key" in str(exc)
check("a key the provider refuses is not kept, and says why", refused
      and not (k.keys_dir() / "openai.env").exists())
answer = k.set_shared("openai", {"value": f"  {GOOD} "}, by="iris")
path = k.keys_dir() / "openai.env"
check("a good key is kept trimmed, 0600 in a 0700 folder",
      path.read_text() == f"OPENAI_API_KEY={GOOD}\n"
      and stat.S_IMODE(path.stat().st_mode) == 0o600
      and stat.S_IMODE(path.parent.stat().st_mode) == 0o700, path.read_text())
listing = json.dumps(k.listing())
check("the listing never carries the value; it shows the last four",
      GOOD not in listing and answer["shown"] == {"OPENAI_API_KEY": "…1234"}
      and answer["source"] == "saved" and answer["checked"]["ok"], answer)
ids = [p["id"] for p in k.listing()["providers"]]
check("API keys lists Loam's stock providers first, then the ones plugins declare",
      ids == ["openai", "google", "fireworks", "custom-json", "example-json", "replicate"], ids)

# -- resolution ---------------------------------------------------------------------
check("a declaring plugin gets the shared key", c.secret_for("pics", "OPENAI_API_KEY") == GOOD)
check("a plugin that did not declare the provider gets nothing",
      c.secret_for("talk", "OPENAI_API_KEY") is None
      and c.secret_for("plain", "OPENAI_API_KEY") is None)
check("no shared Google key: the box's own secrets file still serves",
      c.secret_for("talk", "GEMINI_API_KEY") == "AIzaBOX"
      and k.one("google")["source"] == "box")
os.environ["LOAM_GEMINI_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"   # any answer
k.CHECKS["gemini"] = lambda v: (v.startswith("AIza"), "Google accepted the key." if
                               v.startswith("AIza") else "Google says no.")
k.set_own("google", "talk", {"value": "AIzaOWN"})
check("a plugin's own key wins for it alone",
      c.secret_for("talk", "GEMINI_API_KEY") == "AIzaOWN"
      and c.secret_for("pics", "GEMINI_API_KEY") == "AIzaBOX")
g = k.one("google")
check("...and API keys says which plugin uses its own",
      {u["id"]: u["uses"] for u in g["plugins"]} == {"pics": "shared", "talk": "own"}, g["plugins"])
try:
    k.set_own("openai", "talk", {"value": GOOD})
    held = False
except k.KeyError_ as exc:
    held = exc.status == 409 and "never given one" in str(exc)
check("a plugin cannot be given a key of a provider it did not declare", held)
k.use_shared("google", "talk")
check("use the shared key again: its own is forgotten",
      c.secret_for("talk", "GEMINI_API_KEY") == "AIzaBOX")

# -- keys.env -----------------------------------------------------------------------
changed = k.sync()
kf = k.keys_file("pics")
text = kf.read_text()
check("keys.env: the declared providers' keys, resolved, 0600",
      f"OPENAI_API_KEY={GOOD}" in text and "GEMINI_API_KEY=AIzaBOX" in text
      and stat.S_IMODE(kf.stat().st_mode) == 0o600, text)
check("keys.env: a plugin that declares nothing has none",
      not k.keys_file("plain").exists())
check("keys.env: unchanged is not rewritten", "pics" not in k.sync())
k.forget_shared("openai")
k.sync()
check("keys.env: a forgotten key leaves it", "OPENAI_API_KEY" not in kf.read_text())
plugin("pics", "")
k.sync()
check("keys.env: gone when the plugin stops declaring", not kf.exists())
plugin("pics", "keys:\n  - provider: openai\n    why: makes the pictures\n")
k.sync()
saved_before_break = kf.read_text()
(SHIPPED / "pics" / "PLUGIN.md").write_text("---\nname: [broken\n---\n")
k.sync()
check("keys.env: broken manifest keeps existing keys.env untouched on sync()",
      kf.exists() and kf.read_text() == saved_before_break)
k.sync(k._rows())
check("keys.env: broken manifest keeps existing keys.env untouched on sync(rows)",
      kf.exists() and kf.read_text() == saved_before_break)
plugin("pics", "keys:\n  - provider: openai\n    why: makes the pictures\n")
env = c._env({"id": "pics", "folder": SHIPPED / "pics", "settings": TMP, "data": TMP, "keys": True})
check("a plugin's process is told where its keys.env is, a path only",
      env.get("LOAM_PLUGIN_KEYS") == str(kf))

# -- adopt --------------------------------------------------------------------------
priv = TMP / "plugin-state" / "private" / "odd"
priv.mkdir(parents=True, exist_ok=True)
(priv / "secrets.env").write_text("REPLICATE_API_TOKEN=r8_old\nOTHER=kept\n")
did = k.adopt()
check("adopt: a plugin's own key from before becomes the shared one",
      (k.keys_dir() / "replicate.env").read_text() == "REPLICATE_API_TOKEN=r8_old\n"
      and (priv / "secrets.env").read_text() == "OTHER=kept\n" and did, did)
check("adopt: idempotent", k.adopt() == [])


# -- the routes ---------------------------------------------------------------------
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = lambda: ["iris"]
loader = importlib.machinery.SourceFileLoader("session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)


class FakeBroker:
    sessions = {}
    token = "t"
    stopping = False


async def call(port, method, path, body=None):
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    def go():
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer t", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    return await asyncio.to_thread(go)


async def routes():
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = FakeBroker()
    server.threads = broker_mod.loam_thread_engine.ThreadEngine(server.broker)
    tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    try:
        st, body = await call(port, "GET", "/v1/keys")
        check("GET /v1/keys", st == 200 and body["providers"][0]["id"] == "openai", st)
        st, body = await call(port, "PUT", "/v1/keys/openai", {"value": "sk-nope"})
        check("PUT a refused key: 422 with the provider's sentence",
              st == 422 and "not a valid API key" in body["error"], body)
        st, body = await call(port, "PUT", "/v1/keys/openai", {"value": GOOD, "by": "iris"})
        check("PUT by an agent: saved, attributed, no value in the answer",
              st == 200 and body["set"] and body["checked"]["by"] == "iris"
              and GOOD not in json.dumps(body), body)
        st, body = await call(port, "PUT", "/v1/keys/openai", {"value": GOOD, "by": "nobody"})
        check("PUT by a name not on the box: 400", st == 400, body)
        st, body = await call(port, "GET", "/v1/plugins/pics/secrets/OPENAI_API_KEY/value")
        check("the app server's /value route resolves a declared field",
              st == 200 and body["value"] == GOOD, st)
        st, body = await call(port, "GET", "/v1/plugins/talk/secrets/OPENAI_API_KEY/value")
        check("...and refuses a field the plugin did not declare", st == 404, body)
        st, body = await call(port, "DELETE", "/v1/keys/openai")
        check("DELETE forgets it", st == 200 and not body["set"], body)
        st, body = await call(port, "DELETE", "/v1/keys/google")
        check("DELETE of a key set on the box itself: 404, saying so",
              st == 404 and "own secrets file" in body["error"], body)
        st, body = await call(port, "GET", "/v1/keys/nothing")
        check("an unknown provider: 404", st == 404, body)
        path = "/v1/keys/example-cloud/projects/Example"
        st, body = await call(port, "PUT", path, {"value": "fixture-project-token", "by": "iris"})
        check("a persona saves a named project through the Settings route",
              st == 200 and body["projects"][0]["id"] == "example"
              and body["projects"][0]["checked"]["by"] == "iris"
              and body["projects"][0]["checked"]["why"] == "Checked [redacted]"
              and "fixture-project-token" not in json.dumps(body), st)
        st, body = await call(port, "PUT", path, {"value": "fixture-refused"})
        check("a refused project replacement keeps the previous token",
              st == 422 and k.project_token("example-cloud", "example") == "fixture-project-token", st)
        st, body = await call(port, "PUT", "/v1/keys/openai/projects/Example", {"value": GOOD})
        check("built-in providers without project support refuse named keys", st == 404, st)
        st, body = await call(port, "GET", path)
        check("a named project token has no read route", st == 405, st)
        st, body = await call(port, "DELETE", path)
        check("the app can forget a named project's token", st == 200 and not body["projects"], st)
        token_file = TMP / "broker.token"
        token_file.write_text("t")
        cli = await asyncio.create_subprocess_exec(
            str(AGENTS / "bin" / "settings"), "--by", "iris", "--target", "example-cloud/Example",
            "--value-stdin", "--", "do", "keys.project.set",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "LOAM_BROKER_URL": f"http://127.0.0.1:{port}",
                 "LOAM_BROKER_TOKEN_FILE": str(token_file)})
        stdout, stderr = await cli.communicate(b"fixture-project-token")
        check("Settings CLI saves a persona's token from stdin without echoing it",
              cli.returncode == 0 and b"fixture-project-token" not in stdout + stderr
              and k.project_token("example-cloud", "example") == "fixture-project-token", cli.returncode)
    finally:
        tcp.close()
        await tcp.wait_closed()


asyncio.run(routes())

check("stock providers are OpenAI, Google Gemini, and Fireworks AI",
      {pid for pid, prov in k.PROVIDERS.items() if prov.get("check")} == {"openai", "google", "fireworks"},
      sorted(k.PROVIDERS))

# -- local provider note + check_command subject & https link -----------------------
bot_before = k.one("example-bot")
check("local provider note appears on the provider listing",
      bot_before.get("note") == "Enable both bot intents in the portal.", bot_before)
try:
    k.set_shared("example-bot", {"value": "rejected-token"})
    check("failed check_command refuses without saving subject or link", False)
except k.KeyError_ as exc:
    refused = k.one("example-bot").get("refused") or {}
    check("failed check_command refuses without saving subject or link",
          exc.status == 422 and "subject" not in refused and "link" not in refused
          and "[redacted]" in str(exc), refused)

bot_saved = k.set_shared("example-bot", {"value": "good-bot-token-0001"})
check("accepted check_command keeps redacted subject and validated https link",
      bot_saved["set"]
      and bot_saved["checked"]["subject"] == "Sample Bot"
      and bot_saved["checked"]["link"] == {
          "label": "Add the bot to your server",
          "href": "https://example.com/oauth2/authorize?client_id=123",
      }
      and "good-bot-token-0001" not in json.dumps(bot_saved), bot_saved.get("checked"))

bot_unsafe = k.set_shared("example-bot", {"value": "bad-link-token-0002"})
check("unsafe link scheme is dropped and secret in subject is redacted",
      bot_unsafe["checked"].get("link") is None
      and bot_unsafe["checked"]["subject"] == "Bot [redacted]", bot_unsafe.get("checked"))

bot_forgot = k.forget_shared("example-bot")
check("forgetting clears checked subject and link",
      not bot_forgot["set"] and bot_forgot["checked"] is None, bot_forgot)

# -- format = "json" key fields (host provider + manifest) --------------------------
check("manifest format: json is accepted and unknown format breaks the row",
      row("jsonplug")["keys"][0]["fields"][0].get("format") == "json"
      and "format" in (row("badfmt")["broken"] or ""),
      (row("jsonplug")["keys"][0]["fields"], row("badfmt")["broken"]))

json_meta = k.one("example-json")
check("listing exposes format=json on the field",
      json_meta["fields"] == [{"name": "APP_CLIENT_JSON", "label": "OAuth client JSON",
                               "secret": True, "format": "json"}],
      json_meta["fields"])

pretty_json = json.dumps({
    "web": {
        "client_id": "1234567890-abc.apps.googleusercontent.com",
        "project_id": "loam-hosted-test",
        "client_secret": "GOCSPX-synthetic-secret-value",
        "redirect_uris": ["https://example.com/google/callback"],
    }
}, indent=2) + "\n"
compact_expected = json.dumps(json.loads(pretty_json), separators=(",", ":"), ensure_ascii=True)

json_saved = k.set_shared("example-json", {"value": pretty_json})
json_env_path = k.keys_dir() / "example-json.env"
check("multi-line JSON normalizes to compact single-line in .env and round-trips",
      json_saved["set"]
      and json_env_path.read_text() == f"APP_CLIENT_JSON={compact_expected}\n"
      and c.secret_for("jsonplug", "APP_CLIENT_JSON") == compact_expected
      and json.loads(c.secret_for("jsonplug", "APP_CLIENT_JSON"))["web"]["project_id"] == "loam-hosted-test",
      json_env_path.read_text())
check("JSON secret is never echoed, shown is 'set', and nested client_secret is redacted",
      "GOCSPX-synthetic-secret-value" not in json.dumps(json_saved)
      and compact_expected not in json.dumps(json_saved)
      and json_saved["shown"] == {"APP_CLIENT_JSON": "set"}
      and json_saved["checked"]["subject"] == "loam-hosted-test"
      and "[redacted]" in json_saved["checked"]["why"],
      json_saved)

k.sync()
j_kf = k.keys_file("jsonplug").read_text()
check("keys.env carries the compact single-line JSON cleanly",
      f"APP_CLIENT_JSON={compact_expected}" in j_kf
      and k._read_env(k.keys_file("jsonplug"))["APP_CLIENT_JSON"] == compact_expected, j_kf)

for label, bad_val in (
    ("invalid JSON refused with 400", "{not json"),
    ("non-object JSON array refused with 400", '["a", "b"]'),
    ("oversized JSON (> 8192 bytes) refused with 400", json.dumps({"pad": "x" * 9000})),
):
    try:
        k.set_shared("example-json", {"value": bad_val})
        check(label, False)
    except k.KeyError_ as exc:
        check(label, exc.status == 400, str(exc))

# Manifest-declared JSON field also round-trips without check_command.
k.set_shared("custom-json", {"value": "{\n  \"k\": \"v\"\n}"})
check("manifest-declared format: json field normalizes and round-trips",
      c.secret_for("jsonplug", "CUSTOM_CLIENT_JSON") == '{"k":"v"}',
      c.secret_for("jsonplug", "CUSTOM_CLIENT_JSON"))
k.forget_shared("example-json")
k.forget_shared("custom-json")

# -- the shipped plugins --------------------------------------------------------------
for name in ("read-aloud", "dictation"):
    data, _ = lp.parse_frontmatter((AGENTS / "plugins" / "_listed" / name / "PLUGIN.md").read_text())
    man, _ = lp.manifest_of(data, name)
    check(f"{name} declares optional Google and OpenAI keys in preference order",
          [(x["provider"], x["optional"]) for x in man["keys"]] == [("google", True), ("openai", True)],
          man["keys"])
    # 1.1.0 dropped the settings.secret of the same name (kept through
    # 0.2.3): the listing said "Asks for a key of its own" beside the key.
    check(f"{name}: no pasted secret beside the provider's key",
          (man.get("contributes") or {}).get("settings.secret") is None)

srv.shutdown()
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
