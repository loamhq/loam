#!/usr/bin/env python3
"""Tests for Made for You as a shipped default-on plugin and its general seams:
`settings.entry` with `source: agents` and `{setting.<key>}` / `{setting.<key>.label}`
interpolation in `agent.prompt`.

Run: python3 tests/test_made_for_you.py
"""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-mfy-"))
YOURS = TMP / "yours"
YOURS.mkdir()
AI_LABS = TMP / "ai-labs"
AI_LABS.mkdir()
VAULT = TMP / "vault"
VAULT.mkdir()
STATE = TMP / "state"
STATE.mkdir()

os.environ["LOAM_PLUGIN_SHIPPED"] = str(AGENTS / "plugins")
os.environ["LOAM_PLUGINS_DIR"] = str(YOURS)
os.environ["LOAM_PLUGIN_STATE"] = str(STATE / "plugins")
os.environ["LOAM_AI_LABS"] = str(AI_LABS)
os.environ["LOAM_AGENTS_STATE"] = str(STATE / "agents")
os.environ["LOAM_VAULT"] = str(VAULT)
os.environ["LOAM_CONTRIBUTIONS_FOLLOW"] = "0"
os.environ["LOAM_THREADS_STATE"] = str(STATE / "threads")
os.environ["LOAM_UI_CORE_OPTIONS"] = "none"
os.environ["LOAM_UI_APPEARANCE_REGISTRY"] = "none"

sys.path.insert(0, str(AGENTS / "lib"))
import loam_agents as la  # noqa: E402
import loam_antigravity as agy  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_contributions as c  # noqa: E402
import loam_engineer as eng  # noqa: E402
import loam_opencode as oc  # noqa: E402
import loam_plugins as lp  # noqa: E402
import loam_rename as lr  # noqa: E402
import loam_settings as ls  # noqa: E402
import loam_skills as sk  # noqa: E402

# Redirect host_settings_path to scratch so attention defaults stay isolated.
eng.host_settings_path = lambda: STATE / "broker" / "settings.json"

results: list[bool] = []


def check(label: str, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:74}"
          f"{'  | ' + str(detail)[:260] if detail != '' else ''}")


def make_agent(aid: str, display: str | None = None, *, archived: bool = False,
               former_ids: list[str] | None = None) -> Path:
    ws = AI_LABS / aid
    ws.mkdir(parents=True, exist_ok=True)
    card: dict = {
        "name": aid,
        "display": display or aid.capitalize(),
        "workspace": str(ws),
        "vault": str(VAULT),
    }
    if archived:
        card["archived"] = {"at": "2026-12-15T00:00:00Z", "by": "owner"}
    if former_ids:
        card["former_ids"] = former_ids
    (ws / "agent.json").write_text(json.dumps(card, indent=2) + "\n", encoding="utf-8")
    (ws / "soul.md").write_text(f"# {card['display']}\n", encoding="utf-8")
    (ws / "understanding.md").write_text("# Understanding\n", encoding="utf-8")
    (ws / "map.md").write_text("# Map\n", encoding="utf-8")
    la.clear_cache()
    return ws


def row(pid: str) -> dict:
    return next(r for r in lp._rows() if r["id"] == pid and r["effective"])


# -- 1. Manifest & general seam validation -------------------------------------
mfy = row("made-for-you")
check("made-for-you ships built-in, on by default, clean with zero warnings",
      mfy["layer"] == "shipped" and mfy["on"] is True
      and not mfy["broken"] and mfy["warnings"] == [], mfy)
YEARLY_SENTENCE = (
    "Once a year the maker also makes the owner their year, and every agent "
    "brings its part: the skill `their-year`."
)
YEARLY_PAGE_LINE = "Once a year, as it ends, it also makes you something about your year."
mfy_prompts = (mfy.get("contributes") or {}).get("agent.prompt") or []
check("made-for-you agent.prompt stays within PROMPT_MAX and ends first paragraph with their-year sentence",
      len(mfy_prompts) == 2
      and all(len(p.get("text", "")) <= c.PROMPT_MAX for p in mfy_prompts)
      and sum(len(p.get("text", "")) for p in mfy_prompts) <= c.PROMPT_MAX
      and mfy_prompts[0]["text"].endswith(YEARLY_SENTENCE)
      and mfy_prompts[1]["text"] == "The Made for You maker on this Loam is **{setting.maker.label}**.",
      mfy_prompts)
mfy_guide = (AGENTS / "plugins" / "made-for-you" / "PLUGIN.md").read_text(encoding="utf-8")
check("made-for-you owner page includes the yearly line in its list",
      f"- {YEARLY_PAGE_LINE}" in mfy_guide)
check("description stays within DESCRIPTION_MAX and mentions pace + usage",
      isinstance(mfy.get("description"), str)
      and len(mfy["description"]) <= lp.DESCRIPTION_MAX
      and "month" in mfy["description"].lower()
      and "usage" in mfy["description"].lower(),
      mfy.get("description"))

for bad in (
    {"source": "unknown"},
    {"source": "agents", "choices": ["iris"]},
    {"source": "agents", "labels": {"iris": "Iris"}},
    {"source": "agents", "default": "iris"},
    {"source": "agents", "control": "switch"},
):
    try:
        c.contributes_of({"settings.entry": [{"key": "maker", "label": "Maker", **bad}]}, None, [])
        check(f"contributes_of refuses invalid settings.entry {bad}", False)
    except c.ContributionError:
        check(f"contributes_of refuses invalid settings.entry {sorted(bad)}", True)

# -- 2. Zero awake agents: maker line omitted cleanly --------------------------
no_agent_prompt = c.lane_prompt("persona", "iris")
check("with no awake agents, paragraph stays and blank maker line is omitted",
      "keep `app-ideas.md` in your workspace" in no_agent_prompt
      and "The Made for You maker on this Loam is" not in no_agent_prompt,
      no_agent_prompt)

# -- 3. Fresh install: starter agent (Iris) is default maker -------------------
iris_ws = make_agent("iris", "Iris")
ada_ws = make_agent("ada", "Ada")
(STATE / "agents").mkdir(parents=True, exist_ok=True)
(STATE / "agents" / "starter.json").write_text(
    json.dumps({"agent": "iris", "at": "2026-12-16T00:00:00Z"}), encoding="utf-8")

entries = c.entries_of("made-for-you")
check("fresh install resolves live agent choices, labels and default=iris",
      len(entries) == 1
      and entries[0]["choices"] == ["ada", "iris"]
      and entries[0]["labels"] == {"ada": "Ada", "iris": "Iris"}
      and entries[0]["default"] == "iris",
      entries)
check("fresh install get_setting returns iris",
      c.get_setting("made-for-you", "maker") == "iris")
prompt_fresh = c.lane_prompt("persona", "iris")
check("fresh install persona prompt has paragraph once and Iris as maker once",
      prompt_fresh.count("keep `app-ideas.md` in your workspace") == 1
      and prompt_fresh.count("The Made for You maker on this Loam is **Iris**.") == 1,
      prompt_fresh)
check("engineer and reviewer lanes do not get made-for-you prompt",
      "made-for-you" not in c.lane_prompt("engineer")
      and "made-for-you" not in c.lane_prompt("reviewer"))

# -- 4. Fallback when starter is absent/archived -------------------------------
make_agent("iris", "Iris", archived=True)
make_agent("bea", "Bea")
(STATE / "broker").mkdir(parents=True, exist_ok=True)
(STATE / "broker" / "settings.json").write_text(
    json.dumps({"system": {"persona": "bea"}}), encoding="utf-8")
check("when starter is archived, default falls back to system.persona (bea)",
      c.get_setting("made-for-you", "maker") == "bea"
      and "The Made for You maker on this Loam is **Bea**." in c.lane_prompt("persona", "ada"))

(STATE / "broker" / "settings.json").write_text(json.dumps({}), encoding="utf-8")
check("with no starter and no chosen system.persona, default falls back to first awake agent",
      c.get_setting("made-for-you", "maker") == "ada"
      and "The Made for You maker on this Loam is **Ada**." in c.lane_prompt("persona", "bea"))

# Restore iris; choose bea explicitly; archive bea -> falls back to iris.
make_agent("iris", "Iris", archived=False)
c.set_setting("made-for-you", "maker", "bea")
check("choosing bea persists and updates lane_prompt",
      c.get_setting("made-for-you", "maker") == "bea"
      and "The Made for You maker on this Loam is **Bea**." in c.lane_prompt("persona", "iris"))
make_agent("bea", "Bea", archived=True)
check("archiving chosen maker falls back cleanly to starter so one agent is always maker",
      c.get_setting("made-for-you", "maker") == "iris"
      and "The Made for You maker on this Loam is **Iris**." in c.lane_prompt("persona", "iris"))
try:
    c.set_setting("made-for-you", "maker", "bea")
    check("setting an archived agent as maker is refused", False)
except c.ContributionError:
    check("setting an archived agent as maker is refused", True)

# -- 5. Agent rename migration + former_ids resolution -------------------------
c.set_setting("made-for-you", "maker", "ada")
make_agent("mira", "Mira", former_ids=["ada"])
# Rename migration updates _settings/made-for-you/values.json.
mig = lr._migrate_plugins("ada", "mira", YOURS)
check("_migrate_plugins rewrites source: agents values.json on rename",
      "made-for-you" in mig.get("agent_values", [])
      and json.loads((YOURS / "_settings" / "made-for-you" / "values.json").read_text())["maker"] == "mira",
      mig)
# Also verify former_id fallback even before values.json migration.
(YOURS / "_settings" / "made-for-you" / "values.json").write_text(json.dumps({"maker": "ada"}))
make_agent("ada", "Ada", archived=True)  # old workspace gone/archived
(AI_LABS / "ada" / "agent.json").unlink()
la.clear_cache()
check("resolved_value follows former_ids to renamed agent",
      c.get_setting("made-for-you", "maker") == "mira"
      and "The Made for You maker on this Loam is **Mira**." in c.lane_prompt("persona", "iris"))

# -- 6. General {setting.<key>} and {setting.<key>.label} interpolation --------
fake_plugin = [{
    "id": "demo",
    "folder": TMP,
    "contributes": c.contributes_of({
        "settings.entry": [
            {"key": "mode", "label": "Mode", "choices": ["fast", "deep"],
             "labels": {"fast": "Quick Pass", "deep": "Deep Dive"}, "default": "fast"},
            {"key": "note", "label": "Note", "default": ""},
        ],
        "agent.prompt": [
            {"lanes": ["persona"],
             "text": "Mode is {setting.mode} ({setting.mode.label}); literal {id, values} and {setting.nope} stay."},
            {"lanes": ["persona"], "text": "Extra: {setting.note}"},
        ],
    }, None, []),
}]
demo_prompt = c.lane_prompt("persona", "iris", plugins=fake_plugin)
check("general {setting.<key>} and {setting.<key>.label} interpolate, empty omitted, literals kept",
      "Mode is fast (Quick Pass); literal {id, values} and {setting.nope} stay." in demo_prompt
      and "Extra:" not in demo_prompt,
      demo_prompt)

# -- 7. All four providers receive paragraph & maker once, and lose both off ---
prov_loader = importlib.machinery.SourceFileLoader("loam_provision_test", str(AGENTS / "bin" / "provision"))
prov_spec = importlib.util.spec_from_loader(prov_loader.name, prov_loader)
prov = importlib.util.module_from_spec(prov_spec)
prov_loader.exec_module(prov)

(AI_LABS / "_shared").mkdir(exist_ok=True)
(AI_LABS / "_shared" / "reach.md").write_text("# Reach\n", encoding="utf-8")
prov.REACH = AI_LABS / "_shared" / "reach.md"

(iris_ws / "CLAUDE.md").write_text(prov.claude_md("Iris", iris_ws), encoding="utf-8")
claude_text = (iris_ws / "CLAUDE.md").read_text(encoding="utf-8")
codex_text = codex.instructions(iris_ws)
agy_text = "\n".join(text for _rel, text in agy.render_rule_files(iris_ws))
opencode_text = oc.instructions(iris_ws)

for pname, txt in (("Claude Code", claude_text), ("Codex", codex_text),
                   ("Antigravity", agy_text), ("OpenCode", opencode_text)):
    check(f"{pname} assembled instructions carry paragraph (with their-year) & maker once (on)",
          txt.count("keep `app-ideas.md` in your workspace") == 1
          and txt.count(YEARLY_SENTENCE) == 1
          and txt.count("The Made for You maker on this Loam is **Mira**.") == 1,
          (txt.count("keep `app-ideas.md` in your workspace"),
           txt.count(YEARLY_SENTENCE),
           txt.count("The Made for You maker on this Loam is **Mira**.")))

lp.set_on("made-for-you", False)
(iris_ws / "CLAUDE.md").write_text(prov.claude_md("Iris", iris_ws), encoding="utf-8")
claude_off = (iris_ws / "CLAUDE.md").read_text(encoding="utf-8")
codex_off = codex.instructions(iris_ws)
agy_off = "\n".join(text for _rel, text in agy.render_rule_files(iris_ws))
opencode_off = oc.instructions(iris_ws)
for pname, txt in (("Claude Code", claude_off), ("Codex", codex_off),
                   ("Antigravity", agy_off), ("OpenCode", opencode_off)):
    check(f"{pname} assembled instructions drop paragraph, their-year sentence & maker when off",
          "app-ideas.md" not in txt and "Made for You maker" not in txt and "their-year" not in txt)

lp.set_on("made-for-you", True)

# -- 8. Existing install with personal plugin -> retire personal, keep maker ---
personal = YOURS / "made-for-you"
personal.mkdir()
(personal / "PLUGIN.md").write_text(
    "---\nid: made-for-you\nname: Made for You\nversion: 0.1.1\napi: 0\n"
    "kind: [extension]\ncontributes:\n  settings.entry:\n    - key: maker\n"
    "      label: Who makes them\n      choices: [iris, mira]\n      default: mira\n"
    "  agent.prompt:\n    - lanes: [persona]\n      text: Personal paragraph.\n---\nPersonal.\n",
    encoding="utf-8")
(YOURS / "_settings" / "made-for-you").mkdir(parents=True, exist_ok=True)
(YOURS / "_settings" / "made-for-you" / "values.json").write_text(
    json.dumps({"maker": "mira"}) + "\n", encoding="utf-8")
lp.set_on("made-for-you", True)

shadow_prompt = c.lane_prompt("persona", "iris")
check("while personal plugin exists in Yours, it shadows Shipped with no doubling",
      row("made-for-you")["layer"] == "yours"
      and shadow_prompt.count("Personal paragraph.") == 1
      and "keep `app-ideas.md` in your workspace" not in shadow_prompt)

lp.remove("made-for-you")
after_row = row("made-for-you")
after_prompt = c.lane_prompt("persona", "iris")
check("after retiring personal copy, Shipped takes over, stays on, keeps maker=mira, no doubling",
      after_row["layer"] == "shipped" and after_row["on"] is True
      and c.get_setting("made-for-you", "maker") == "mira"
      and after_prompt.count("keep `app-ideas.md` in your workspace") == 1
      and after_prompt.count("The Made for You maker on this Loam is **Mira**.") == 1,
      (after_row["layer"], after_row["on"], c.get_setting("made-for-you", "maker")))

# -- 9. loam_settings & broker HTTP route --------------------------------------
se = ls.entry("plugin.made-for-you.maker")
check("loam_settings exposes plugin.made-for-you.maker with live agent choices",
      se is not None and "iris" in se.values and "mira" in se.values,
      se.values if se else None)

broker_loader = importlib.machinery.SourceFileLoader("session_broker_mfy", str(AGENTS / "bin" / "session-broker"))
broker_spec = importlib.util.spec_from_loader(broker_loader.name, broker_loader)
broker_mod = importlib.util.module_from_spec(broker_spec)
broker_loader.exec_module(broker_mod)
broker_mod.TOKEN = "test-tok"


class FakeBroker:
    sessions = {}
    token = "test-tok"
    stopping = False


async def test_broker_http():
    srv = broker_mod.Server.__new__(broker_mod.Server)
    srv.broker = FakeBroker()
    srv.threads = broker_mod.loam_thread_engine.ThreadEngine(srv.broker)
    server = await asyncio.start_server(srv.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def req(method: str, path: str, body=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        raw = json.dumps(body).encode() if body is not None else b""
        hdrs = (f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                f"Authorization: Bearer test-tok\r\nContent-Length: {len(raw)}\r\n"
                f"Connection: close\r\n\r\n").encode()
        writer.write(hdrs + raw)
        await writer.drain()
        data = await reader.read()
        writer.close()
        head, _, payload = data.partition(b"\r\n\r\n")
        status = int(head.split(b" ", 2)[1])
        return status, json.loads(payload.decode())

    try:
        st, body = await req("GET", "/v1/plugins/made-for-you/settings")
        check("GET /v1/plugins/made-for-you/settings returns live choices, labels and value",
              st == 200 and body["values"]["maker"] == "mira"
              and body["entries"][0]["choices"] == ["iris", "mira"]
              and body["entries"][0]["labels"] == {"iris": "Iris", "mira": "Mira"},
              (st, body))
        st, body = await req("PATCH", "/v1/plugins/made-for-you/settings",
                             {"values": {"maker": "iris"}})
        check("PATCH /v1/plugins/made-for-you/settings updates maker to iris",
              st == 200 and body["values"]["maker"] == "iris", (st, body))
        st, body = await req("PATCH", "/v1/plugins/made-for-you/settings",
                             {"values": {"maker": "nobody"}})
        check("PATCH /v1/plugins/made-for-you/settings rejects unknown agent with 400",
              st == 400, (st, body))
    finally:
        server.close()
        await server.wait_closed()


asyncio.run(test_broker_http())

# -- 10. Shipped library skill installs without touching owner's shared shelf --
own_skill = sk.system_dir(VAULT) / "skills" / "made-for-you" / "SKILL.md"
own_skill.parent.mkdir(parents=True, exist_ok=True)
own_skill.write_text("---\nname: made-for-you\n---\nOwner copy.\n", encoding="utf-8")
sk.install_library(vault=VAULT)
loam_skill = sk.loam_dir(VAULT) / "skills" / "made-for-you" / "SKILL.md"
their_year_skill = sk.loam_dir(VAULT) / "skills" / "their-year" / "SKILL.md"
their_year_script = sk.loam_dir(VAULT) / "skills" / "their-year" / "record.py"
check("library install places made-for-you and their-year on Loam's shelf and leaves owner's shared skill intact",
      loam_skill.is_file()
      and sk.skill_name(loam_skill.parent) == "made-for-you"
      and "At most one new app a month" in loam_skill.read_text(encoding="utf-8")
      and their_year_skill.is_file()
      and their_year_script.is_file()
      and sk.skill_name(their_year_skill.parent) == "their-year"
      and own_skill.read_text(encoding="utf-8") == "---\nname: made-for-you\n---\nOwner copy.\n")

passed = sum(results)
print(f"\n{passed}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
