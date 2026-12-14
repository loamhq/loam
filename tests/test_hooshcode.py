#!/usr/bin/env python3
"""Offline tests for Houshcode, the unofficial third-party model source.

Houshcode models reach OpenCode as custom providers. They must read as
Houshcode and unofficial everywhere, never become the automatic choice or the
default model, and never put a token into the OpenCode config.
"""

from __future__ import annotations

import http.server
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-hooshcode-test-"))
HOME = TMP / "home"
STATE = HOME / ".local" / "state" / "loam"
BIN = HOME / ".local" / "bin"
for d in (HOME / "vault", HOME / "ai-labs", HOME / "plugins", STATE / "broker", BIN):
    d.mkdir(parents=True, exist_ok=True)
FAKE = BIN / "opencode"
FAKE.write_text("#!/bin/sh\necho 1.19.6\n")
FAKE.chmod(0o755)
(TMP / "loam.toml").write_text(
    f'[install]\nhome = "{HOME}"\n[paths]\nhome = "{HOME}"\nvault = "{HOME}/vault"\n'
    f'workspaces = "{HOME}/ai-labs"\nplugins = "{HOME}/plugins"\nstate = "{STATE}"\n'
    f'[bin]\nopencode = "{FAKE}"\n')
os.environ["LOAM_CONFIG"] = str(TMP / "loam.toml")
os.environ["LOAM_USAGE_READS"] = "off"
for k in ("FIREWORKS_API_KEY", "OPENCODE_API_KEY", "LOAM_OPENCODE_ALLOW_FREE"):
    os.environ.pop(k, None)
sys.path.insert(0, str(ROOT / "lib"))

import loam_keys as keys  # noqa: E402
import loam_opencode as oc  # noqa: E402
import loam_opencode_job as job  # noqa: E402
import loam_provider_defaults as pdef  # noqa: E402

FAILS: list[str] = []


def check(label, got, want=True):
    if got == want:
        print(f"PASS  {label}")
    else:
        print(f"FAIL  {label}\n      got:  {got!r}\n      want: {want!r}")
        FAILS.append(label)


OPEN, CODEX = "hs_open_secret_1111", "hs_codex_secret_2222"
CATALOG = [
    {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2-Sol", "visibility": "list",
     "context_window": 500000, "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}]},
    {"slug": "gpt-6.1-sol", "display_name": "GPT-6.1-Sol", "visibility": "hide"},
    {"slug": "gpt-image-2", "display_name": "GPT Image 2", "visibility": "list"},
]
SEEN: list[tuple[str, dict]] = []


class Mock(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        SEEN.append((self.path, dict(self.headers)))
        if self.path == "/v1/models" and self.headers.get("x-api-key") == OPEN:
            body = {"data": [{"id": "glm-5.4"}, {"id": "glm-5.3-flash"}]}
        elif (self.path.startswith("/backend-api/codex/models?client_version=")
              and self.headers.get("Authorization") == f"Bearer {CODEX}"
              and self.headers.get("x-openai-actor-authorization") == "enabled"):
            body = {"models": CATALOG}
        else:
            self.send_response(401)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["LOAM_HOOSHCODE_URL"] = f"http://127.0.0.1:{srv.server_port}"

# Save the two tokens as custom API keys the way Settings does.
for pid, name, field, val in (("hooshcode-open", "Houshcode open models (not official)", "HOOSHCODE_OPEN_TOKEN", OPEN),
                              ("hooshcode-codex", "Houshcode Codex/GPT (not official)", "HOOSHCODE_CODEX_TOKEN", CODEX)):
    keys.set_custom(pid, {"values": {field: val}}, label=name, field=field)

oc.invalidate_cache()
st = oc.login_state(fresh=True)
check("both Houshcode backends connect from their saved tokens",
      {b["id"]: b["connected"] for b in st["backends"] if b.get("unofficial")},
      {"hooshcode": True, "hooshcode-gpt": True})
ids = sorted(m["id"] for m in st["models"])
check("GLM models come from the live /v1/models list",
      [i for i in ids if i.startswith("hooshcode/")], ["hooshcode/glm-5.3-flash", "hooshcode/glm-5.4"])
check("GPT models: listed chat models only (no hidden, no image)",
      [i for i in ids if i.startswith("hooshcode-gpt/")], ["hooshcode-gpt/gpt-6.2-sol"])
check("every model is named Houshcode and grouped as unofficial",
      all(m["name"].startswith("Houshcode · ") and m["source"] == oc.HOOSHCODE_SOURCE and m["unofficial"]
          for m in st["models"]), True)
check("GPT model carries its efforts and context window",
      next((m["efforts"], m["context_window"]) for m in st["models"] if m["raw_id"] == "gpt-6.2-sol"),
      (["low", "high"], 500000))

check("connected for picking, but not for automatic routing", (st["connected"], st["auto_connected"]), (True, False))
check("Houshcode is never the default model", (st["default_model"], oc.default_model()), (None, None))
check("automatic provider choice ignores a Houshcode-only OpenCode", pdef.available("opencode")[0], False)
check("a Houshcode model id is accepted when picked", oc.model_ok("hooshcode/glm-5.4"), True)
check("no Houshcode model beats an official one as default",
      oc.choose_default_model(st["models"]), None)

overlay = oc._runtime_config_overlay()
check("overlay enables both custom providers",
      sorted(r["resource"] for r in overlay["policies"]
             if r["action"] == "provider.use" and r["effect"] == "allow"),
      ["hooshcode", "hooshcode-gpt"])
prov = overlay["providers"]
check("GLM uses the Anthropic wire at /v1",
      (prov["hooshcode"]["package"], prov["hooshcode"]["settings"]["baseURL"].endswith("/v1")),
      ("@opencode/ai/providers/anthropic-compatible", True))
check("GPT uses the Responses wire with the actor header",
      (prov["hooshcode-gpt"]["package"], prov["hooshcode-gpt"]["settings"]["baseURL"].endswith("/backend-api/codex"),
       prov["hooshcode-gpt"]["headers"]),
      ("@opencode/ai/providers/openai-compatible/responses", True,
       {"x-openai-actor-authorization": "enabled"}))
gpt = prov["hooshcode-gpt"]["models"]["gpt-6.2-sol"]
check("GPT chat models keep images and reasoning levels on the Responses wire",
      (gpt["capabilities"]["input"], gpt["capabilities"]["reasoning"]["effort"]),
      (["text", "image"], ["low", "high"]))
check("the overlay never holds a token", OPEN in json.dumps(overlay) or CODEX in json.dumps(overlay), False)
e = oc.env(base={})
check("tokens reach the child only as environment",
      (e.get("HOOSHCODE_OPEN_TOKEN"), e.get("HOOSHCODE_CODEX_TOKEN")), (OPEN, CODEX))
check("state shown to the app never contains a token", OPEN in json.dumps(st) or CODEX in json.dumps(st), False)

check("errors on a Houshcode model point at Houshcode, not Fireworks/Go",
      "Houshcode" in job._backend_guidance("hooshcode/glm-5.4") and "Fireworks" not in job._backend_guidance("hooshcode/glm-5.4"), True)

# A refused token reads as not connected.
keys.forget_shared("hooshcode-open")
oc.invalidate_cache()
st2 = oc.login_state(fresh=True)
check("forgetting the open-models token drops only its backend",
      {b["id"]: b["connected"] for b in st2["backends"] if b.get("unofficial")},
      {"hooshcode": False, "hooshcode-gpt": True})

if FAILS:
    print(f"\nFAILED ({len(FAILS)}): " + "; ".join(FAILS))
    sys.exit(1)
print("\nOK")
