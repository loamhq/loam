#!/usr/bin/env python3
"""Check the broker profile and settings routes for agents, engineers, the reviewer and per-agent plugins."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-profile-test-"))
LABS = TMP / "ai-labs"
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(LABS)
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "schedules")
# Use scratch plugin state while including first-party plugin definitions.
os.environ["LOAM_PLUGIN_SHIPPED"] = f"{TMP / 'shipped'}:{AGENTS / 'plugins'}"
os.environ["LOAM_PLUGINS_DIR"] = str(TMP / "yours")
os.environ["LOAM_UI_CORE_OPTIONS"] = "none"
os.environ["LOAM_UI_APPEARANCE_REGISTRY"] = "none"
os.environ.pop("LOAM_WAKE", None)

for who, emoji in (("ada", "🧱"), ("iris", "🪻"), ("cleo", "🪐")):
    ws = LABS / who
    (ws / "crons").mkdir(parents=True)
    if who != "cleo":
        (ws / "skills" / "a-skill").mkdir(parents=True)
        (ws / "skills" / "a-skill" / "SKILL.md").write_text(
            "---\nname: a-skill\ndescription: A personal folder skill.\n---\nBody.\n")
        (ws / "skills" / "notes.md").write_text(
            "---\nname: notes\ndescription: A single-file skill.\n---\nBody.\n")
        (ws / "skills" / "_private.md").write_text("not a skill\n")
        (ws / "skills" / "empty-dir").mkdir(parents=True)
    for f in ("soul.md", "config.md", "map.md"):
        (ws / f).write_text(f"{who} {f}\n")
    (ws / "agent.json").write_text(json.dumps({
        "name": who, "display": who.capitalize(), "emoji": emoji,
        "workspace": str(ws), "vault": str(TMP / "vault"),
        "wake_schedule": "03:20", "wake_timezone": "America/Los_Angeles"},
        indent=2, ensure_ascii=False) + "\n")
    # Seed the conversation model the same way as provisioning.
    (ws / ".claude").mkdir()
    (ws / ".claude" / "settings.json").write_text(json.dumps(
        {"model": "fable", "permissions": {"defaultMode": "acceptEdits"}},
        indent=2) + "\n")
    (ws / "crons" / "reflection.md").write_text(
        "---\nlane: reflection\nschedule: daily at 03:20 PT\nenabled: true\n"
        "reason: the test's fixture\n---\n"
        "The nightly reflection wake.\n")
(LABS / "ada" / "crons" / "infra-watch.md").write_text(
    "---\nschedule: Wednesdays at 05:00 PT\nenabled: true\n"
    "reason: the test's fixture\n---\n# Cron\nWatch.\n")
(TMP / "vault" / "20_ATLAS").mkdir(parents=True)
(TMP / "vault" / "20_ATLAS" / "Ada.md").write_text("---\nemoji: 🧱\n---\n")
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

# Two plugins in Yours: one that declares a voice for each agent and fills
# the profile, one that declares nothing.
VOICES = TMP / "yours" / "voices"
VOICES.mkdir(parents=True)
(VOICES / "PLUGIN.md").write_text(
    "---\nid: voices\nname: Voices\nversion: 1.0.0\napi: 0\nkind: [extension]\n"
    "places: [agent.profile]\nagent_settings:\n  - id: voice\n    label: Voice\n"
    "    choices: [{id: Kore, label: Kore}, {id: Puck, label: Puck}]\n"
    "    default: Kore\n  - id: style\n    label: Style\n---\n\nVoices.\n")
LOOSE = TMP / "yours" / "loose"
LOOSE.mkdir(parents=True)
(LOOSE / "PLUGIN.md").write_text(
    "---\nid: loose\nname: Loose\nversion: 1.0.0\napi: 0\nkind: [extension]\n"
    "places: [agent.profile]\n---\n\nKeeps anything.\n")
for plugin in (VOICES, LOOSE):
    (plugin / "page").mkdir()
    (plugin / "page" / "main.js").write_text("export function activate() {}\n")
(TMP / "shipped").mkdir()

# Two projects: one with an app, one that lands by pull request.
PROJECTS = TMP / "projects"
PROJECTS.mkdir()
for name, extra in (("webapp", {}), ("prproj", {"landing": "pull_request"})):
    (PROJECTS / f"{name}.json").write_text(json.dumps({
        "name": name, "repo": f"someone/{name}", "checkout": str(TMP / name),
        "runtime": "codex", **extra}))

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
cfg.AI_LABS = LABS
cfg.VAULT = TMP / "vault"
import loam_config as _lc_boot  # noqa: E402
_sys_folder = _lc_boot.vault_folder("system")
_own_shelf = TMP / "vault" / _sys_folder / "skills"
_loam_shelf = TMP / "vault" / _sys_folder / "Loam" / "skills"
for folder, name, desc in (
    (_own_shelf / "team-handbook", "team-handbook", "How every agent writes notes."),
    (_own_shelf / "a-skill", "a-skill", "Shared copy shadowed by ada's own."),
    (_own_shelf / "loam-override", "loam-override", "Owner's version of a Loam skill."),
    (_loam_shelf / "loam-override", "loam-override", "Built-in version hidden by shared."),
    (_loam_shelf / "loam-skills", "loam-skills", "How skills work in Loam."),
):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\nBody.\n")
(_own_shelf / "README.md").write_text("Not a skill.\n")
import loam_threads as threads  # noqa: E402
cfg.roster = threads.roster
import loam_cron  # noqa: E402
import loam_schedule as ls  # noqa: E402
import loam_activity as activity  # noqa: E402
import loam_engineer as eng  # noqa: E402
import loam_autodeploy  # noqa: E402
import loam_profile as profile  # noqa: E402
import loam_plugins  # noqa: E402

UNITS = TMP / "units"
UNITS.mkdir()
loam_cron.AI_LABS = LABS
loam_cron.UNIT_DIR = UNITS
ls.STATE = TMP / "schedules"
ls.WAKE_STATE = TMP / "wake"
ls.BROKER_SESSIONS = TMP / "sessions"
ls.WRITE_PAGE = False
activity.WAKE_LOGS = TMP / "logs"
eng.PROJECTS_DIR = PROJECTS
eng.PROJECT_STATE = TMP / "project-state"
loam_autodeploy.app_for = lambda p: (("webapp", None) if p.name == "webapp"
                                     else (None, f"{p.name} has no app"))


class FakeSystemd(ls.Systemd):
    def __init__(self):
        super().__init__(unit_dir=UNITS, runtime=True)
        self.calls = []

    def run(self, *args):
        self.calls.append(args)
        out = ""
        if args[0] == "show" and args[2].startswith("Id,NextElapseUSecRealtime,"):
            out = "\n\n".join(
                f"Id={u}\nNextElapseUSecRealtime=Thu 2026-11-14 03:20:00 PST\n"
                f"LastTriggerUSec=Wed 2026-11-13 03:20:00 PST\nSubState=waiting\n"
                f"Unit={u.removesuffix('.timer')}.service" for u in args[3:])
        return subprocess.CompletedProcess(args, 0, out, "")


SYSTEMD = FakeSystemd()
activity.SYSTEMD = SYSTEMD
profile.SYSTEMD = SYSTEMD
for who in ("ada", "iris", "cleo"):
    ls.reconcile([who], systemd=SYSTEMD)
BOX = {"slots": [{"slot": 1, "kind": "engineer job", "job": "20261113-x",
                  "title": "A job", "project": "webapp", "briefed_by": "ada",
                  "since": "2026-11-13T20:00:00Z"}],
       "queue": [], "landing": []}
activity.live_jobs = lambda: BOX

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine

results = []


def check(label, ok, detail=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:70}"
          f"{'  | ' + str(detail)[:240] if detail != '' else ''}")


class FakeBroker:
    def __init__(self):
        self.sessions = {}
        self.token = "test-token"

    async def start_session(self, *a, **k):
        raise AssertionError("no turn is started in this test")


TOKEN = TMP / "token"
TOKEN.write_text("test-token")


async def http(port, method, path, body=None):
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    def go():
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer test-token",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    return await asyncio.to_thread(go)


async def cli(port, *argv, lane=None):
    env = dict(os.environ, LOAM_BROKER_URL=f"http://127.0.0.1:{port}",
               LOAM_BROKER_TOKEN_FILE=str(TOKEN), LOAM_AGENT="ada")
    env.pop("LOAM_WAKE", None)
    if lane:
        env["LOAM_WAKE"] = lane
    proc = await asyncio.create_subprocess_exec(
        sys.executable, str(AGENTS / "bin" / "settings"), *argv, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    try:
        return json.loads(out)
    except ValueError:
        return {"ok": False, "error": f"no JSON: {out!r} {err[-400:]!r}"}


def card(who):
    return json.loads((LABS / who / "agent.json").read_text(encoding="utf-8"))


def announced_lines():
    try:
        import loam_activity as act
        return [r["title"] for r in act.setting_changes()]
    except Exception:  # noqa: BLE001
        return []


async def main():
    # This profile fixture has a connected Claude Code account.
    connected = {"claude-code"}
    profile.providers.available = lambda provider: (provider in connected, None)
    profile.providers.automatic = lambda eligible=profile.PROVIDERS: (
        "claude-code" if "claude-code" in eligible else None)
    server = broker_mod.Server.__new__(broker_mod.Server)
    fake = FakeBroker()
    server.broker = fake
    server.threads = engine_mod.ThreadEngine(fake)
    server.threads.turns[("t-abc", "ada")] = {"persona": "ada",
                                               "started_at": "2026-11-13T20:01:00Z"}
    tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    try:
        # -- the profile ------------------------------------------------------
        status, body = await http(port, "GET", "/v1/agents/ada")
        check("GET /v1/agents/ada answers 200", status == 200, body)
        check("identity: display, face, the id's own as defaults, no emoji",
              body["identity"]["display"] == "Ada" and body["identity"]["face"] is None
              and body["identity"]["default_display"] == "Ada"
              and "emoji" not in body["identity"]
              and "default_emoji" not in body["identity"]
              and "emoji" not in body["agent"], body["identity"])
        d = body["defaults"]
        check("defaults: nothing set, Claude Code effective, wakes on fable",
              d["provider"] is None and d["model"] is None
              and d["effective"]["provider"] == "claude-code"
              and d["wakes"]["model"] == "fable" and d["not_honoured"] == [], d)
        f = body["files"]
        check("files: soul, config, three memory files, as Files paths",
              f["soul"] == {"root": "spaces", "path": "ada/soul.md", "exists": True}
              and f["memory"]["map"]["path"] == "ada/map.md"
              and f["memory"]["map"]["exists"], f)
        sk_info = f["skills"]
        sk_items = sk_info["items"]
        check("files: skills counts own + unshadowed shared + loam, hides duplicates and empty/private entries",
              sk_info["count"] == 5 and sk_info["path"] == "ada/skills"
              and len(sk_items) == 5
              and [(i["scope"], i["name"]) for i in sk_items] == [
                  ("personal", "a-skill"),
                  ("personal", "notes"),
                  ("shared", "loam-override"),
                  ("shared", "team-handbook"),
                  ("loam", "loam-skills"),
              ]
              and sk_items[0]["description"] == "A personal folder skill."
              and sk_items[0]["file"] == {"root": "spaces", "path": "ada/skills/a-skill/SKILL.md", "exists": True}
              and sk_items[1]["file"] == {"root": "spaces", "path": "ada/skills/notes.md", "exists": True}
              and sk_items[2]["description"] == "Owner's version of a Loam skill."
              and sk_items[3]["file"] == {"root": "vault", "path": f"{_sys_folder}/skills/team-handbook/SKILL.md", "exists": True}
              and sk_items[4]["file"] == {"root": "vault", "path": f"{_sys_folder}/Loam/skills/loam-skills/SKILL.md", "exists": True},
              sk_info)
        c_status, c_body = await http(port, "GET", "/v1/agents/cleo")
        c_skills = c_body["files"]["skills"]
        check("an agent with no skills/ folder still counts and lists every shared and loam skill",
              c_status == 200 and c_skills["exists"] is False
              and c_skills["count"] == 4
              and [(i["scope"], i["name"]) for i in c_skills["items"]] == [
                  ("shared", "a-skill"),
                  ("shared", "loam-override"),
                  ("shared", "team-handbook"),
                  ("loam", "loam-skills"),
              ], c_skills)
        sched = body["schedule"]
        check("schedule: the wake first, labelled, in plain words",
              [r["name"] for r in sched] == ["reflection", "infra-watch"]
              and sched[0]["label"] == "Nightly wake"
              and sched[0]["plain"] == "Every day at 3:20 AM"
              and sched[1]["label"] == "Infra watch"
              and sched[1]["plain"] == "Wednesdays at 5:00 AM", sched)
        check("schedule rows are the schedules route's (enabled, next_fire, file)",
              sched[0]["enabled"] is True and sched[0]["next_fire"]
              and sched[1]["file"]["path"] == "ada/crons/infra-watch.md", sched[0])
        st = body["status"]
        check("status: the thread in flight, the job it briefed, next wake",
              st["threads"] and st["threads"][0]["thread"] == "t-abc"
              and st["jobs"] and st["jobs"][0]["job"] == "20261113-x"
              and st["next_wake"] == sched[0]["next_fire"], st)
        ids = [p["id"] for p in body["plugins"]]
        check("plugins: both agent.profile plugins, with their values",
              ids == ["loose", "voices"]
              and body["plugins"][1]["values"] == {"voice": "Kore", "style": None},
              body["plugins"])
        status, body = await http(port, "GET", "/v1/agents/nobody")
        check("an agent nobody has is a 404", status == 404, body)

        # -- identity ---------------------------------------------------------
        status, body = await http(port, "PATCH", "/v1/agents/ada",
                                  {"display": "  Clayton  "})
        check("PATCH display while mid-turn is refused with 409",
              status == 409 and "t-abc" in body.get("error", "")
              and (LABS / "ada" / "agent.json").is_file(), body)
        server.threads.turns.pop(("t-abc", "ada"), None)
        status, body = await http(port, "PATCH", "/v1/agents/ada",
                                  {"display": "  Clayton  "})
        check("PATCH display: 200, full rename to clayton",
              status == 200 and body["identity"]["id"] == "clayton"
              and body["identity"]["display"] == "Clayton"
              and body.get("renamed_from") == "ada",
              body.get("identity", body))
        text = (LABS / "clayton" / "agent.json").read_text()
        check("agent.json in its one order, folder moved, former_ids & older emoji kept",
              not (LABS / "ada").exists()
              and text == profile.render_agent(card("clayton"))
              and card("clayton")["name"] == "clayton"
              and card("clayton").get("former_ids") == ["ada"]
              and list(card("clayton"))[:3] == ["name", "display", "emoji"]
              and card("clayton")["emoji"] == "🧱", text)
        check("an @ matches the new name and the former id",
              threads.mentions("@Clayton hi") == ["clayton"]
              and threads.mentions("@ada hi") == ["clayton"])
        status, body = await http(port, "GET", "/v1/agents")
        check("the cards say the new id and name",
              any(a.get("id") == "clayton" and a.get("name") == "Clayton"
                  and a.get("face") is None and isinstance(a.get("face_slot"), int)
                  for a in body["agents"])
              and not any(a.get("id") == "ada" for a in body["agents"]), body)
        before = text
        for patch, code, label in (
                ({"display": "Iris"}, 409, "another agent's name"),
                ({"display": "iris"}, 409, "another agent's id"),
                ({"display": "all"}, 400, "a word the threads keep"),
                ({"display": ""}, 400, "an empty name"),
                ({"emoji": "🦊"}, 400, "the emoji face, retired 2026-11-16"),
                ({"colour": "red"}, 400, "a field there is none of"),
                ({}, 400, "nothing named")):
            status, body = await http(port, "PATCH", "/v1/agents/clayton", patch)
            check(f"refused: {label} ({code}), nothing written",
                  status == code and (LABS / "clayton" / "agent.json").read_text() == before,
                  body)
        status, body = await http(port, "PATCH", "/v1/agents/clayton",
                                  {"display": None})
        check("null keeps current id's capitalized display",
              status == 200 and card("clayton")["display"] == "Clayton",
              body.get("identity", body))
        status, body = await http(port, "PATCH", "/v1/agents/clayton",
                                  {"display": "Ada"})
        check("renaming back to own former id succeeds",
              status == 200 and body["identity"]["id"] == "ada"
              and card("ada")["display"] == "Ada"
              and "clayton" in card("ada").get("former_ids", []),
              body.get("identity", body))

        # -- defaults ---------------------------------------------------------
        status, body = await http(port, "PATCH", "/v1/agents/ada",
                                  {"model": "opus", "effort": "high"})
        d = body.get("defaults", {})
        check("model and thinking level on Claude Code: stored and effective",
              status == 200 and card("ada").get("model") == "opus"
              and card("ada").get("effort") == "high"
              and d["effective"] == {"provider": "claude-code", "model": "opus",
                                     "effort": "high"}
              and d["wakes"] == {"provider": "claude-code", "model": "opus",
                                 "effort": "high"}, d)
        check("a wake runs on them (lane_choice), a pinned probe on its own",
              profile.lane_choice(card("ada"), "fable") ==
              {"provider": "claude-code", "model": "opus", "effort": "high", "note": None}
              and profile.lane_choice(card("ada"), "haiku", pinned=True)["model"] == "haiku")
        settings_ada = json.loads((LABS / "ada" / ".claude" / "settings.json").read_text())
        check("a chat with no model chosen runs on it too: settings.json follows "
              "(claude_model), its other keys kept",
              settings_ada == {"model": "opus",
                               "permissions": {"defaultMode": "acceptEdits"}}
              and profile.claude_model(card("ada")) == "opus", settings_ada)
        check("a thread turn reads them (persona_defaults)",
              threads.persona_defaults("ada") == {"provider": "claude-code",
                                                   "model": "opus", "effort": "high"})
        status, body = await http(port, "PATCH", "/v1/agents/ada",
                                  {"model": "not a model!"})
        check("a model the provider does not take is a 400, nothing written",
              status == 400 and card("ada")["model"] == "opus", body)
        status, body = await http(port, "PATCH", "/v1/agents/ada", {"effort": "huge"})
        check("a level the provider does not take is a 400",
              status == 400 and card("ada")["effort"] == "high", body)
        status, body = await http(port, "PATCH", "/v1/agents/ada", {"provider": "codex"})
        d = body.get("defaults", {})
        check("a provider change clears the model and level; wakes run on Codex",
              status == 200 and card("ada").get("provider") == "codex"
              and "model" not in card("ada") and "effort" not in card("ada")
              and d["wakes"] == {"provider": "codex", "model": None, "effort": None}
              and d["not_honoured"] == [], d)
        check("on Codex, a Claude Code chat's default is the wake's model again",
              json.loads((LABS / "ada" / ".claude" / "settings.json").read_text())["model"]
              == "fable" and profile.claude_model(card("ada")) == "fable")
        check("a thread member on codex starts on Codex (default_engine)",
              threads.default_engine("ada") == "codex")
        check("a Codex wake takes the persona's Codex model and level (lane_choice)",
              profile.lane_choice({"provider": "codex", "model": "gpt-x",
                                   "effort": "high"}, "fable")
              == {"provider": "codex", "model": "gpt-x", "effort": "high", "note": None})
        status, body = await http(port, "PATCH", "/v1/agents/ada",
                                  {"provider": "antigravity"})
        d = body.get("defaults", {})
        check("Antigravity: wakes run on Antigravity, nothing not honoured",
              status == 200 and d["wakes"] == {"provider": "antigravity", "model": None, "effort": None}
              and d["not_honoured"] == [], d)
        check("an Antigravity wake takes the persona's Gemini model (lane_choice)",
              profile.lane_choice({"provider": "antigravity", "model": "gemini-4-neon-high"}, "fable")
              == {"provider": "antigravity", "model": "gemini-4-neon-high", "effort": None, "note": None})
        status, body = await http(port, "PATCH", "/v1/agents/ada",
                                  {"provider": "chatgpt"})
        check("a provider there is none of is a 400", status == 400, body)
        status, body = await http(port, "PATCH", "/v1/agents/ada", {"provider": None})
        check("provider null: back to Claude Code, the key gone",
              status == 200 and "provider" not in card("ada"), card("ada"))

        # provision keeps what was set
        kept = profile.kept({**card("ada"), "display": "Clayton", "model": "opus",
                             "verbosity": "high"})
        check("provision keeps display, face_slot, former_ids, an older emoji, verbosity and the defaults (kept)",
              kept == {"display": "Clayton", "emoji": "🧱", "model": "opus",
                       "verbosity": "high", "face_slot": card("ada")["face_slot"],
                       "former_ids": card("ada")["former_ids"]}, kept)

        # -- a persona, through bin/settings ----------------------------------
        out = await cli(port, "set", "agent.model", "sonnet", "--target", "iris")
        check("bin/settings set agent.model as Ada: read back",
              out.get("ok") and out.get("value") == "sonnet"
              and card("iris").get("model") == "sonnet", out)
        check("...and recorded in Activity (with no General created)",
              "Ada changed Iris's provider to claude-code, model to sonnet" in announced_lines()
              and "general" not in threads.index(), announced_lines())
        out = await cli(port, "set", "agent.effort", "low", "--target", "iris",
                        lane="cron:infra-watch")
        check("from an unattended lane: refused before any call",
              not out.get("ok") and "conversation" in out.get("error", "")
              and "effort" not in card("iris"), out)
        import loam_codex  # noqa: PLC0415
        import loam_antigravity  # noqa: PLC0415
        iris_ws = LABS / "iris"
        (iris_ws / "CLAUDE.md").write_text("You are Iris.\n\n@soul.md\n\n@config.md\n", encoding="utf-8")
        codex_path = loam_codex.write_instructions("iris", iris_ws)
        agy_path = loam_antigravity.write_instructions(iris_ws)
        soul_before = (iris_ws / "soul.md").read_text(encoding="utf-8")
        config_before = (iris_ws / "config.md").read_text(encoding="utf-8")
        out = await cli(port, "set", "agent.display", "Violet", "--target", "iris")
        check("bin/settings set agent.display: read back",
              out.get("ok") and out.get("value") == "Violet"
              and out.get("target") == "violet"
              and out.get("renamed_from") == "iris", out)
        violet_ws = LABS / "violet"
        violet_codex = loam_codex.CODEX_HOME / "instructions" / "violet.md"
        violet_agy = violet_ws / loam_antigravity.RULES_FILE
        claude_after = (violet_ws / "CLAUDE.md").read_text(encoding="utf-8")
        codex_after = violet_codex.read_text(encoding="utf-8")
        agy_after = violet_agy.read_text(encoding="utf-8")
        check("renaming moves folder & re-renders CLAUDE.md, Codex and Antigravity instructions at once",
              not iris_ws.exists() and not codex_path.exists()
              and claude_after.startswith("You are Violet.\n")
              and "You are Iris." not in claude_after
              and "You are Violet." in codex_after and "You are Iris." not in codex_after
              and "You are Violet." in agy_after and "You are Iris." not in agy_after,
              (claude_after[:40], codex_after[:120], agy_after[:120]))
        check("renaming does not touch hand-written soul.md or config.md",
              (violet_ws / "soul.md").read_text(encoding="utf-8") == soul_before
              and (violet_ws / "config.md").read_text(encoding="utf-8") == config_before)
        status, body = await http(port, "GET", "/v1/files/list?root=spaces")
        space = next((row for row in body.get("entries", []) if row["path"] == "violet"), {})
        check("Files lists the new name at the moved workspace address",
              status == 200 and space.get("name") == "Violet"
              and space.get("link") == "/files/spaces/violet"
              and not any(row["path"] == "iris" for row in body.get("entries", [])), body)
        status, body = await http(port, "GET", "/v1/files/list?root=spaces&path=violet")
        check("the workspace opened by its new ID has the new name",
              status == 200 and body["folder"]["name"] == "Violet", body)
        status, body = await http(port, "GET", "/v1/files/read?root=spaces&path=violet/soul.md")
        check("a file locates the renamed workspace and returns its original text",
              status == 200 and body["workspace_name"] == "Violet"
              and body["name"] == "soul.md" and body["text"] == "iris soul.md\n", body)
        status, body = await http(port, "GET", "/v1/files/list?root=spaces&path=violet/skills")
        check("a nested folder gives the current workspace name for its location",
              status == 200 and body["folder"]["workspace_name"] == "Violet"
              and body["folder"]["name"] == "skills", body)
        old_card = LABS / "cleo" / "agent.json"
        original = old_card.read_bytes()
        old_card.write_text(json.dumps({"display": "Green Hill", "archived": "2026-11-20"}))
        status, body = await http(port, "GET", "/v1/files/roots")
        check("the shortcut labels include current names for archived agents",
              status == 200 and body.get("workspace_names", {}).get("cleo") == "Green Hill", body)
        old_card.write_text(json.dumps({"name": "Legacy name", "archived": "2026-11-20"}))
        status, body = await http(port, "GET", "/v1/files/stat?root=spaces&path=cleo")
        check("an archived workspace without a display falls back to its ID's name",
              status == 200 and body["name"] == "Cleo" and body["path"] == "cleo", body)
        old_card.write_bytes(original)
        out = await cli(port, "describe", "agent.provider")
        check("describe agent.provider lists the engines",
              out.get("setting", {}).get("allowed") == list(threads.ENGINES), out)
        out = await cli(port, "describe", "persona.provider")
        check("persona.provider is retired", not out.get("ok"), out)

        # -- engineers --------------------------------------------------------
        status, body = await http(port, "GET", "/v1/engineers")
        rows = {r["project"]: r for r in body.get("engineers", [])}
        check("GET /v1/engineers: Loam first, the same choices as the others, "
              "Claude Code and its built-in model by default",
              status == 200 and body["engineers"][0]["project"] == "Loam"
              and rows["Loam"]["providers"] == rows["webapp"]["providers"]
              == ["claude-code", "codex", "antigravity", "opencode"]
              and rows["Loam"]["effective"]["provider"] == "claude-code"
              and rows["Loam"]["effective"]["source"] == "automatic"
              and rows["Loam"]["effective"]["model"] == eng.ENGINEER_MODEL, body)
        check("a project on its record: Codex, its built-in model and level",
              rows["webapp"]["effective"] == {"provider": "codex",
                                              "model": eng.CODEX_ENGINEER_MODEL,
                                              "effort": eng.CODEX_ENGINEER_EFFORT,
                                              # With no tier override, use the configured model.
                                              "tiers": {t: {"model": eng.CODEX_ENGINEER_MODEL,
                                                            "from": "model"}
                                                        for t in eng.TIERS},
                                              "source": "record"}
              and rows["webapp"]["deploy_on_land"] is False
              and rows["prproj"]["deploy_on_land"] is None
              and rows["webapp"]["jobs_running"] == 1, rows.get("webapp"))
        # The platform engineer has its own configurable provider.
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"provider": "codex"})
        loam = eng.engineer_choice(eng.platform_project())
        row = next((r for r in body.get("engineers", []) if r["project"] == "Loam"), {})
        check("Loam's engineer on Codex: its next job runs codex, Codex's built-in",
              status == 200 and eng.platform_project().runtime == "codex"
              and loam == {"runtime": "codex", "model": eng.CODEX_ENGINEER_MODEL,
                           "effort": eng.CODEX_ENGINEER_EFFORT, "source": "own"}
              and row.get("effective", {}).get("provider") == "codex", body)
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"tiers": {"hard": eng.CODEX_ENGINEER_MODEL}})
        check("...its tiers are Codex's",
              status == 200 and eng.tier_models(eng.platform_project())["hard"]
              == eng.CODEX_ENGINEER_MODEL, body)
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"provider": "antigravity"})
        loam = eng.engineer_choice(eng.platform_project())
        check("...Antigravity: Codex's tiers go with Codex",
              status == 200 and loam["runtime"] == "antigravity"
              and loam["model"] == eng.AGY_ENGINEER_MODEL
              and eng.tier_models(eng.platform_project())["hard"] is None, loam)
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"effort": "high"})
        check("...its effort refused as the others' is: the level is in the model id",
              status == 400 and "model id" in json.dumps(body), body)
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"provider": "gemini-cli"})
        check("...a provider there is none of: refused in the others' words",
              status == 400 and "`provider` for an engineer is" in json.dumps(body)
              and eng.platform_project().runtime == "antigravity", body)
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"provider": None})
        loam = eng.engineer_choice(eng.platform_project())
        check("...null: back on its built-in Claude Code",
              status == 200 and loam == {"runtime": "claude", "model": eng.ENGINEER_MODEL,
                                         "effort": None, "source": "automatic"}, loam)
        status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                  {"model": "claude-opus-5-5", "effort": "max"})
        loam = eng.engineer_choice(eng.platform_project())
        check("Loam's model and level: what its next job runs on",
              status == 200 and loam == {"runtime": "claude", "model": "claude-opus-5-5",
                                         "effort": "max", "source": "own"}, loam)
        status, body = await http(port, "PATCH", "/v1/engineers/webapp",
                                  {"provider": "claude-code", "model": "opus",
                                   "effort": "high"})
        web = eng.projects()["webapp"]
        check("webapp on Claude Code: runtime, model and level for its next job",
              status == 200 and web.runtime == "claude"
              and eng.choice_for(web, "claude") == ("opus", "high"), body)
        check("...a continuation on Codex runs on Codex's built-in",
              eng.choice_for(web, "codex") == (eng.CODEX_ENGINEER_MODEL,
                                               eng.CODEX_ENGINEER_EFFORT))
        status, body = await http(port, "PATCH", "/v1/engineers/default",
                                  {"provider": "claude-code"})
        pr = eng.projects()["prproj"]
        check("the default: a project without its own follows it",
              status == 200 and eng.engineer_choice(pr)["source"] == "default"
              and pr.runtime == "claude"
              and eng.engineer_choice(eng.platform_project())["source"] == "own",
              eng.engineer_choice(pr))
        status, body = await http(port, "GET", "/v1/engineers/default")
        check("GET /v1/engineers/default answers the default",
              status == 200 and body["own"]["provider"] == "claude-code", body)
        status, body = await http(port, "PATCH", "/v1/engineers/webapp",
                                  {"deploy_on_land": True})
        check("deploy_on_land on a project with an app: what the launcher reads",
              status == 200 and eng.deploy_default(eng.projects()["webapp"]), body)
        # For Antigravity, the model ID encodes the effort level.
        status, body = await http(port, "PATCH", "/v1/engineers/webapp",
                                  {"provider": "antigravity"})
        web = eng.projects()["webapp"]
        row = next((r for r in body.get("engineers", []) if r["project"] == "webapp"), {})
        check("Antigravity for a project engineer: its next job runs on agy",
              status == 200 and web.runtime == "antigravity"
              and eng.choice_for(web, "antigravity") == (eng.AGY_ENGINEER_MODEL, None)
              and row.get("effective", {}).get("provider") == "antigravity"
              and "antigravity" in row.get("providers", []), body)
        status, body = await http(port, "PATCH", "/v1/engineers/webapp",
                                  {"effort": "high"})
        check("...its effort is refused: the level is in the model id",
              status == 400 and "model id" in json.dumps(body), body)
        status, body = await http(port, "PATCH", "/v1/engineers/default",
                                  {"provider": "antigravity"})
        check("...the default takes it too",
              status == 200 and body["default"]["effective"]["provider"] == "antigravity"
              and body["default"]["effective"]["model"] == eng.AGY_ENGINEER_MODEL, body)
        await http(port, "PATCH", "/v1/engineers/default", {"provider": "claude-code"})
        await http(port, "PATCH", "/v1/engineers/webapp",
                   {"provider": "claude-code", "model": "opus", "effort": "high"})
        for name, patch, label in (("prproj", {"deploy_on_land": True}, "landing by PR"),
                                   ("default", {"deploy_on_land": True}, "the default"),
                                   ("webapp", {"speed": 1}, "a setting there is none of")):
            status, body = await http(port, "PATCH", f"/v1/engineers/{name}", patch)
            check(f"refused: {label}", status == 400, body)
        # App-scoped work uses the app's deploy setting.
        status, body = await http(port, "PATCH", "/v1/engineers/Loam", {"deploy_on_land": True})
        check("refused: Loam's deploy toggle with no app to deploy", status == 409, body)
        status, body = await http(port, "PATCH", "/v1/engineers/nope", {"provider": None})
        check("an engineer nobody has is a 404", status == 404, body)
        status, body = await http(port, "PATCH", "/v1/engineers/webapp", {"provider": None})
        web = eng.projects()["webapp"]
        check("provider null: back on the default, deploy_on_land kept",
              status == 200 and eng.engineer_choice(web)["source"] == "default"
              and eng.deploy_default(web), eng.engineer_settings())
        out = await cli(port, "set", "engineer.effort", "medium", "--target", "prproj")
        check("bin/settings set engineer.effort: read back, recorded in Activity",
              out.get("ok") and out.get("value") == "medium"
              and "Ada changed the prproj engineer's effort to medium" in announced_lines(),
              out)
        # Verify the platform provider change through the same route a persona uses.
        out = await cli(port, "set", "engineer.provider", "codex", "--target", "Loam")
        check("bin/settings set engineer.provider for Loam: read back, its next job codex",
              out.get("ok") and out.get("value") == "codex"
              and eng.platform_project().runtime == "codex", out)
        out = await cli(port, "set", "engineer.provider", "nope", "--target", "Loam")
        check("...an unknown provider refused, nothing changed",
              not out.get("ok") and eng.platform_project().runtime == "codex", out)
        out = await cli(port, "set", "engineer.provider", "null", "--target", "Loam")
        check("...null puts it back on Claude Code",
              out.get("ok") and eng.platform_project().runtime == "claude", out)

        # -- the reviewer -----------------------------------------------------
        status, body = await http(port, "GET", "/v1/system/reviewer")
        check("GET /v1/system/reviewer: 04:20 on fable, Claude Code",
              status == 200 and body["schedule"] == "daily at 04:20 PT"
              and body["plain"] == "Every day at 4:20 AM"
              and body["effective"]["model"] == "fable", body)
        SYSTEMD.calls.clear()
        status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                  {"schedule": "Mondays at 05:00 PT", "effort": "high"})
        import loam_contributions as contrib  # noqa: PLC0415
        timer = contrib.desired_units().get(profile.REVIEWER_TIMER, "")
        check("a schedule: the plugin's setting, and its timer follows it",
              status == 200 and body.get("on") is True
              and contrib.setting_values("reviewer").get("schedule") == "Mondays at 05:00 PT"
              and "OnCalendar=Mon *-*-* 05:00:00 America/Los_Angeles\n" in timer
              and "schedule" not in profile.reviewer_stored(), (body, timer))
        check("...it reads back in plain words, and bin/review's choice has the level",
              body.get("plain") == "Mondays at 5:00 AM"
              and profile.reviewer_choice("fable") == ("fable", "high"), body)
        for patch, label in (({"schedule": "sometimes"}, "a schedule that does not parse"),
                             ({"provider": "unknown"}, "an unknown provider"),
                             ({"model": "gpt-6"}, "a model Claude Code does not take")):
            status, body = await http(port, "PATCH", "/v1/system/reviewer", patch)
            check(f"refused: {label}", status == 400, body)

        # A reviewer model must appear in the selected provider's catalog.
        import loam_antigravity as agy_mod  # noqa: PLC0415
        import loam_opencode as oc_mod  # noqa: PLC0415
        import time as _time  # noqa: PLC0415
        saved_login = agy_mod._login_cache
        saved_oc_login = oc_mod._login_cache
        agy_mod._login_cache = (_time.monotonic() + 3600, agy_mod._login_key(), {"models": [
            {"id": "gemini-4-hydrogen-high"}, {"id": "claude-opus-5-5-high"}]})
        oc_models = [
            {"id": "opencode-go/model-var", "name": "Model Var", "efforts": ["low", "high"], "default": True},
            {"id": "fireworks-ai/accounts/fireworks/models/model-plain", "name": "Model Plain", "efforts": []},
        ]
        oc_mod._login_cache = (_time.monotonic() + 3600, oc_mod._login_key(), {
            "connected": True, "reason": None,
            "opencode_providers": ["opencode-go", "fireworks-ai"],
            "models": oc_models, "default_model": "opencode-go/model-var",
        })
        connected.update(("codex", "antigravity", "opencode"))
        try:
            status, body = await http(port, "GET", "/v1/system/reviewer")
            check("the reviewer supports all four providers and keeps Claude Code",
                  status == 200 and body["providers"] == ["claude-code", "codex", "antigravity", "opencode"]
                  and body["effective"]["provider"] == "claude-code", body)
            status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                      {"provider": "opencode"})
            row_oc = next((r for r in body.get("engineers", []) if r["project"] == "Loam"), {})
            check("Loam engineer on OpenCode: picks connected backend default model",
                  status == 200 and row_oc.get("effective", {}).get("provider") == "opencode"
                  and row_oc.get("effective", {}).get("model") == "opencode-go/model-var"
                  and eng.platform_project().runtime == "opencode", row_oc)
            status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                      {"effort": "high",
                                       "tiers": {"quick": "fireworks-ai/accounts/fireworks/models/model-plain"}})
            check("OpenCode engineer accepts valid variant and tier model",
                  status == 200 and eng.tier_models(eng.platform_project())["quick"]
                  == "fireworks-ai/accounts/fireworks/models/model-plain", body)
            status, body = await http(port, "PATCH", "/v1/engineers/Loam",
                                      {"model": "fireworks-ai/accounts/fireworks/models/model-plain"})
            check("switching OpenCode engineer to model without variants clears stale effort",
                  status == 200 and eng.engineer_choice(eng.platform_project())["effort"] is None, body)
            await http(port, "PATCH", "/v1/engineers/Loam", {"provider": None})
            status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                      {"provider": "opencode"})
            check("reviewer on OpenCode: picks connected backend default model",
                  status == 200 and body["provider"] == "opencode"
                  and body["effective"] == {"provider": "opencode",
                                            "model": "opencode-go/model-var",
                                            "effort": None}, body)
            status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                      {"effort": "high"})
            status2, body2 = await http(port, "PATCH", "/v1/system/reviewer",
                                        {"model": "fireworks-ai/accounts/fireworks/models/model-plain"})
            check("reviewer on OpenCode clears incompatible effort on model change",
                  status == 200 and status2 == 200 and body2["effective"]["effort"] is None, (body, body2))
            status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                      {"provider": "antigravity"})
            check("provider antigravity: gemini-4-hydrogen-high, no effort, the "
                  "Claude level dropped",
                  status == 200 and body["provider"] == "antigravity"
                  and body["effective"] == {"provider": "antigravity",
                                            "model": "gemini-4-hydrogen-high",
                                            "effort": None}
                  and profile.reviewer_stored() == {"provider": "antigravity"}, body)
            status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                      {"model": "claude-opus-5-5-high"})
            check("Claude Opus via Antigravity can be picked",
                  status == 200 and body["effective"]["model"] == "claude-opus-5-5-high"
                  and profile.reviewer_choice("fable") == ("claude-opus-5-5-high", None), body)
            for patch, label in (({"model": "opus"}, "a model Antigravity does not list"),
                                 ({"effort": "high"}, "an effort beside an Antigravity id")):
                status, body = await http(port, "PATCH", "/v1/system/reviewer", patch)
                check(f"refused on Antigravity: {label}", status == 400, body)
            out = await cli(port, "set", "reviewer.provider", "codex")
            check("bin/settings set reviewer.provider: a persona can choose Codex",
                  out.get("ok") and out.get("value") == "codex"
                  and profile.reviewer_stored() == {"provider": "codex"}, out)
            out = await cli(port, "set", "reviewer.provider", "claude-code")
            check("bin/settings set reviewer.provider: back on Claude Code, its model dropped",
                  out.get("ok") and out.get("value") == "claude-code"
                  and profile.reviewer_stored() == {"provider": "claude-code"}
                  and profile.reviewer_choice("fable") == ("fable", None), out)
        finally:
            connected.difference_update(("codex", "antigravity", "opencode"))
            agy_mod._login_cache = saved_login
            oc_mod._login_cache = saved_oc_login
            profile.update_reviewer({"provider": None}, server.profile_check)
        status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                  {"schedule": "daily at 04:20 PT"})
        timer = contrib.desired_units().get(profile.REVIEWER_TIMER, "")
        check("the default schedule puts the timer back at 04:20",
              status == 200 and "OnCalendar=*-*-* 04:20:00 America/Los_Angeles\n" in timer
              and "schedule" not in profile.reviewer_stored(), timer)
        import loam_plugins as lp  # noqa: PLC0415
        lp.set_on("reviewer", False, None)
        status, body = await http(port, "PATCH", "/v1/system/reviewer",
                                  {"schedule": "Mondays at 05:00 PT"})
        check("with the reviewer plugin off, a schedule is a 409 and no timer is wanted",
              status == 409 and profile.REVIEWER_TIMER not in contrib.desired_units(), body)
        lp.set_on("reviewer", True, None)

        # -- plugins ----------------------------------------------------------
        status, body = await http(port, "GET", "/v1/plugins/voices")
        check("agent_settings and agent.profile are spec, not warnings",
              status == 200 and body["plugin"]["warnings"] == []
              and body["plugin"]["agent_settings"][0]["id"] == "voice", body)
        status, body = await http(port, "PATCH", "/v1/plugins/voices/agents/ada",
                                  {"values": {"voice": "Puck", "style": "warm"}})
        stored = json.loads((TMP / "yours" / "_settings" / "voices" /
                             "agents.json").read_text())
        check("PATCH a plugin's values for an agent: stored in Yours' _settings",
              status == 200 and body["values"] == {"voice": "Puck", "style": "warm"}
              and stored == {"version": 1, "agents": {"ada": {"voice": "Puck",
                                                               "style": "warm"}}}, body)
        for values, label in (({"voice": "Nova"}, "a choice not offered"),
                              ({"pitch": "low"}, "a field not declared"),
                              ({"style": 3}, "a number for a text field")):
            status, body = await http(port, "PATCH", "/v1/plugins/voices/agents/ada",
                                      {"values": values})
            check(f"refused: {label}", status == 400, body)
        status, body = await http(port, "PATCH", "/v1/plugins/voices/agents/nobody",
                                  {"values": {"voice": "Kore"}})
        check("an agent nobody has is a 404", status == 404, body)
        status, body = await http(port, "GET", "/v1/plugins/voices/agents")
        check("GET every agent's values",
              status == 200 and body["agents"] == {"ada": {"voice": "Puck",
                                                            "style": "warm"}}, body)
        status, body = await http(port, "PATCH", "/v1/plugins/loose/agents/violet",
                                  {"values": {"anything": "goes", "count": 3}})
        check("a plugin that declares nothing keeps any slug",
              status == 200 and body["values"] == {"anything": "goes", "count": 3}, body)
        status, body = await http(port, "PATCH", "/v1/plugins/voices/agents/ada",
                                  {"values": {"voice": None}})
        check("null puts a value back to its default",
              status == 200 and body["values"]["voice"] == "Kore", body)
        status, body = await http(port, "GET", "/v1/agents/ada")
        check("the profile's plugin rows carry the agent's values",
              [p["values"] for p in body["plugins"] if p["id"] == "voices"]
              == [{"voice": "Kore", "style": "warm"}], body["plugins"])
        out = await cli(port, "set", "plugin.agent", '{"voice": "Puck"}',
                        "--target", "voices/violet")
        check("bin/settings set plugin.agent: read back",
              out.get("ok") and out.get("value", {}).get("voice") == "Puck", out)

        status, body = await http(port, "GET", "/v1/settings")
        keys = {r["key"] for r in body["settings"]}
        check("GET /v1/settings lists the new keys",
              {"agent.display", "agent.provider", "engineer.deploy_on_land",
               "reviewer.schedule", "plugin.agent"} <= keys
              and "persona.provider" not in keys)

        # -- progressive profile parts (?part=core|schedule|status) -----------
        orig_schedule = profile.schedule
        orig_live_jobs = activity.live_jobs
        orig_finished_jobs = activity.finished_jobs
        calls = {"schedule": 0, "live_jobs": 0, "finished_jobs": 0}

        def tracked_schedule(who):
            calls["schedule"] += 1
            return orig_schedule(who)

        def tracked_live_jobs():
            calls["live_jobs"] += 1
            return orig_live_jobs()

        def tracked_finished_jobs():
            calls["finished_jobs"] += 1
            return orig_finished_jobs()

        profile.schedule = tracked_schedule
        activity.live_jobs = tracked_live_jobs
        activity.finished_jobs = tracked_finished_jobs
        try:
            st_core, b_core = await http(port, "GET", "/v1/agents/ada?part=core")
            check("GET /v1/agents/ada?part=core returns fast fields without schedule or jobs",
                  st_core == 200
                  and set(b_core) == {"agent", "identity", "defaults", "files", "plugins"}
                  and calls == {"schedule": 0, "live_jobs": 0, "finished_jobs": 0},
                  (st_core, sorted(b_core), calls))

            st_sched, b_sched = await http(port, "GET", "/v1/agents/ada?part=schedule")
            check("GET /v1/agents/ada?part=schedule reads schedules only",
                  st_sched == 200
                  and "schedule" in b_sched and "status" not in b_sched
                  and len(b_sched["schedule"]) >= 1
                  and calls == {"schedule": 1, "live_jobs": 0, "finished_jobs": 0},
                  (st_sched, sorted(b_sched), calls))

            st_stat, b_stat = await http(port, "GET", "/v1/agents/ada?part=status")
            check("GET /v1/agents/ada?part=status reads live status without schedules or finished_jobs",
                  st_stat == 200
                  and "status" in b_stat and "schedule" not in b_stat
                  and b_stat["status"]["box_read"] is True
                  and b_stat["status"]["next_wake"] is None
                  and calls == {"schedule": 1, "live_jobs": 1, "finished_jobs": 0},
                  (st_stat, b_stat, calls))

            st_full, b_full = await http(port, "GET", "/v1/agents/ada")
            check("GET /v1/agents/ada (default) still returns every field and skips finished_jobs",
                  st_full == 200
                  and {"agent", "identity", "defaults", "files", "schedule", "status", "plugins"} <= set(b_full)
                  and b_full["status"]["next_wake"] is not None
                  and calls == {"schedule": 2, "live_jobs": 2, "finished_jobs": 0},
                  (st_full, sorted(b_full), calls))

            # Unknown part is 400; missing agent is 404 on every part.
            st_bad, b_bad = await http(port, "GET", "/v1/agents/ada?part=bogus")
            check("GET /v1/agents/ada?part=bogus returns 400", st_bad == 400, b_bad)
            for part in ("core", "schedule", "status"):
                st_404, _ = await http(port, "GET", f"/v1/agents/nobody?part={part}")
                check(f"GET /v1/agents/nobody?part={part} returns 404", st_404 == 404, st_404)

            # Former id resolves on every part (ada was renamed to clayton earlier? check alias)
            st_alias_c, b_alias_c = await http(port, "GET", "/v1/agents/clayton?part=core")
            st_alias_s, b_alias_s = await http(port, "GET", "/v1/agents/clayton?part=schedule")
            st_alias_t, b_alias_t = await http(port, "GET", "/v1/agents/clayton?part=status")
            check("former id resolves cleanly on all three parts",
                  st_alias_c == 200 and b_alias_c["agent"]["id"] == "ada"
                  and st_alias_s == 200 and b_alias_s["agent"]["id"] == "ada"
                  and st_alias_t == 200 and b_alias_t["agent"]["id"] == "ada",
                  (st_alias_c, st_alias_s, st_alias_t))

            # Schedule error returns cleanly in ?part=schedule without breaking core/status.
            profile.schedule = lambda who: (_ for _ in ()).throw(RuntimeError("systemd unavailable"))
            st_serr, b_serr = await http(port, "GET", "/v1/agents/ada?part=schedule")
            check("?part=schedule surfaces schedule_error cleanly",
                  st_serr == 200 and b_serr["schedule"] == []
                  and "systemd unavailable" in b_serr.get("schedule_error", ""),
                  (st_serr, b_serr))
        finally:
            profile.schedule = orig_schedule
            activity.live_jobs = orig_live_jobs
            activity.finished_jobs = orig_finished_jobs
    finally:
        tcp.close()
        await tcp.wait_closed()


asyncio.run(main())
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
