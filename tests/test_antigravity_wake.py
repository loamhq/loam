#!/usr/bin/env python3
"""Exercise reflection wakes, crons, identity preflight, error handling, and
unattended deliveries on Antigravity (Gemini) with a stub ``agy`` CLI and
isolated workspace.

Run: python3 tests/test_antigravity_wake.py"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

SCRATCH = Path(tempfile.mkdtemp(prefix="loam-agy-wake-env-"))
for var, sub in (
    ("LOAM_LOCK_DIR", "locks"),
    ("LOAM_SCHEDULE_STATE", "schedules"),
    ("LOAM_ATTENTION_DIR", "attention"),
    ("LOAM_WAITERS_DIR", "waiters"),
):
    if not os.environ.get(var):
        (SCRATCH / sub).mkdir()
        os.environ[var] = str(SCRATCH / sub)
os.environ.pop("LOAM_LIVE_LOCKS", None)

import loam_antigravity as agy  # noqa: E402
import loam_antigravity_wake as aw  # noqa: E402
import loam_identity  # noqa: E402
import loam_profile  # noqa: E402
import loam_waiters  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail="") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    if not ok and detail != "":
        print(f"      {str(detail)[:800]}")


def load_wake():
    loader = importlib.machinery.SourceFileLoader("wake_agy_test", str(AGENTS / "bin" / "wake"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def persona(root: Path, name: str, provider: str = "antigravity",
            model: str | None = "gemini-4-neon-high",
            effort: str | None = None) -> Path:
    ws = root / "ai-labs" / name
    (ws / "crons").mkdir(parents=True)
    (ws / ".agents").mkdir(parents=True)
    (ws / ".agents" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"engineer": {"command": "/bin/true"}}}, indent=2) + "\n",
        encoding="utf-8",
    )
    vault = root / "vault"
    (vault / "00_INBOX" / "from-agents").mkdir(parents=True, exist_ok=True)
    card: dict = {"name": name, "workspace": str(ws), "vault": str(vault)}
    if provider:
        card["provider"] = provider
    if model:
        card["model"] = model
    if effort:
        card["effort"] = effort
    (ws / "agent.json").write_text(json.dumps(card), encoding="utf-8")
    (ws / "soul.md").write_text(
        "# Soul\n\nI am an Antigravity probe persona built for one test and thrown away. "
        "The heron standing motionless in the tidal marsh is my mark.\n",
        encoding="utf-8",
    )
    (ws / "config.md").write_text("# Config\n\nKeep answers concise.\n", encoding="utf-8")
    (ws / "map.md").write_text("# Map\n\nThe map token is MAP-JASPER.\n", encoding="utf-8")
    (ws / "CLAUDE.md").write_text(f"# {name}\n\n@soul.md\n\n@config.md\n\n@map.md\n", encoding="utf-8")
    return ws


def add_sibling(root: Path, name: str = "sibling") -> Path:
    ws = root / "ai-labs" / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "soul.md").write_text(
        "# Soul\n\nI am a sibling soul whose unique phrase is the copper lantern by the harbor pier.\n",
        encoding="utf-8",
    )
    return ws


def make_stub_agy(root: Path, log_file: Path, mode_file: Path) -> Path:
    """Create a fake ``agy`` executable implementing stream-json for probe and wake."""
    stub = root / "fake-agy"
    stub.write_text(
        f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

log_file = Path({str(log_file)!r})
mode_file = Path({str(mode_file)!r})
mode = json.loads(mode_file.read_text(encoding="utf-8")) if mode_file.is_file() else {{}}
args = sys.argv[1:]
cwd = Path.cwd()

# Inspect --add-dir rules and workspace rules
add_dirs = []
i = 0
while i < len(args):
    if args[i] == "--add-dir" and i + 1 < len(args):
        add_dirs.append(args[i + 1])
        i += 2
    else:
        i += 1

ws_rules = {{p.name: p.read_text(encoding="utf-8") for p in sorted((cwd / ".agents" / "rules").glob("*.md"))}} if (cwd / ".agents" / "rules").is_dir() else {{}}
extra_rules = {{}}
extra_agents = {{}}
for d in add_dirs:
    rd = Path(d) / ".agents" / "rules"
    if rd.is_dir():
        for p in sorted(rd.glob("*.md")):
            extra_rules[p.name] = p.read_text(encoding="utf-8")
    ad = Path(d) / ".agents" / "agents"
    if ad.is_dir():
        for p in sorted(ad.glob("*.md")):
            extra_agents[p.name] = p.read_text(encoding="utf-8")

is_probe = "--agent" in args and aw_probe_name in args if (aw_probe_name := "loam-identity-probe") else False
record = {{
    "args": args,
    "cwd": str(cwd),
    "is_probe": is_probe,
    "loam_wake": os.environ.get("LOAM_WAKE"),
    "loam_session_id": os.environ.get("LOAM_SESSION_ID"),
    "claude_token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"),
    "gemini_api_key": os.environ.get("GEMINI_API_KEY"),
    "auto_update": os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE"),
    "ws_rules": sorted(ws_rules.keys()),
    "extra_rules": extra_rules,
    "extra_agents": extra_agents,
}}
with log_file.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(record) + "\\n")

# Create a fake conversation file under HOME so probe cleanup can be tested
home = Path(os.environ.get("HOME", str(Path.home())))
cid = "probe-conv-123" if is_probe else "wake-conv-456"
conv_db = home / ".gemini" / "antigravity-cli" / "conversations" / f"{{cid}}.db"
conv_db.parent.mkdir(parents=True, exist_ok=True)
conv_db.write_text("sqlite", encoding="utf-8")

def emit(obj):
    print(json.dumps(obj), flush=True)

model_id = "gemini-4-neon-high"
if "--model" in args:
    model_id = args[args.index("--model") + 1]

if is_probe:
    probe_mode = mode.get("probe", "ok")
    emit({{"event": "init", "conversation_id": cid, "init": {{"model": model_id}}}})
    if probe_mode == "tool_use":
        emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 1, "state": "DONE", "step_type": "run_command", "tool_name": "run_command"}}}})
        emit({{"event": "result", "result": {{"conversation_id": cid, "status": "SUCCESS", "response": "YES NO", "num_turns": 1}}}})
    elif probe_mode == "wrong_soul":
        emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "NO YES"}}}})
        emit({{"event": "result", "result": {{"conversation_id": cid, "status": "SUCCESS", "response": "NO YES", "num_turns": 1}}}})
    elif probe_mode == "quota":
        emit({{"event": "result", "result": {{"conversation_id": cid, "status": "ERROR", "error": "RESOURCE_EXHAUSTED: quota exceeded", "num_turns": 0}}}})
    else:
        emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "YES NO"}}}})
        emit({{"event": "result", "result": {{"conversation_id": cid, "status": "SUCCESS", "response": "YES NO", "num_turns": 1, "usage": {{"input_tokens": 500, "output_tokens": 2}}}}}})
    sys.exit(0)

run_mode = mode.get("run", "ok")
emit({{"event": "init", "conversation_id": cid, "init": {{"model": model_id}}}})
if run_mode == "quota":
    emit({{"event": "result", "result": {{"conversation_id": cid, "status": "ERROR", "error": "429 RESOURCE_EXHAUSTED: exhausted your capacity", "num_turns": 0}}}})
    sys.exit(1)
elif run_mode == "side_call_503":
    emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "Reflection finished cleanly.", "usage": {{"input_tokens": 1200, "cache_read_tokens": 400, "output_tokens": 80, "thinking_tokens": 20}}}}}})
    emit({{"event": "result", "result": {{"conversation_id": cid, "status": "ERROR", "error": "503 UNAVAILABLE: No capacity available for model gemini-4-hydrogen-high", "num_turns": 1}}}})
    sys.exit(0)
elif run_mode == "error":
    emit({{"event": "result", "result": {{"conversation_id": cid, "status": "ERROR", "error": "internal crash", "num_turns": 0}}}})
    sys.exit(1)
else:
    emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 1, "state": "DONE", "step_type": "run_command", "tool_name": "run_command", "usage": {{"input_tokens": 1000, "cache_read_tokens": 600, "output_tokens": 40, "thinking_tokens": 10}}}}}})
    emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 2, "state": "DONE", "step_type": "agent_response", "subagent_info": {{"id": "sub-1", "name": "helper"}}, "text_delta": "Subagent private reply", "usage": {{"input_tokens": 300, "cache_read_tokens": 0, "output_tokens": 20, "thinking_tokens": 0}}}}}})
    emit({{"event": "step_update", "step_update": {{"conversation_id": cid, "step_index": 3, "state": "DONE", "step_type": "agent_response", "text_delta": "Antigravity wake complete.", "usage": {{"input_tokens": 1100, "cache_read_tokens": 700, "output_tokens": 50, "thinking_tokens": 15}}}}}})
    emit({{"event": "result", "result": {{"conversation_id": cid, "status": "SUCCESS", "response": "Antigravity wake complete.", "num_turns": 2}}}})
    sys.exit(0)
""",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return stub


def test_parse_stream_and_usage() -> None:
    lines = [
        json.dumps({"event": "init", "conversation_id": "c-1", "init": {"model": "gemini-4-neon-high"}}),
        json.dumps({"event": "step_update", "step_update": {
            "conversation_id": "c-1", "step_index": 0, "state": "DONE", "step_type": "user_input"}}),
        json.dumps({"event": "step_update", "step_update": {
            "conversation_id": "c-1", "step_index": 1, "state": "DONE", "step_type": "run_command",
            "usage": {"input_tokens": 100, "cache_read_tokens": 50, "output_tokens": 20, "thinking_tokens": 5}}}),
        json.dumps({"event": "step_update", "step_update": {
            "conversation_id": "c-1", "step_index": 2, "state": "DONE", "step_type": "agent_response",
            "subagent_info": {"id": "s1"}, "text_delta": "SUBAGENT",
            "usage": {"input_tokens": 40, "cache_read_tokens": 0, "output_tokens": 10, "thinking_tokens": 0}}}),
        json.dumps({"event": "step_update", "step_update": {
            "conversation_id": "c-1", "step_index": 3, "state": "DONE", "step_type": "agent_response",
            "text_delta": "ROOT REPLY",
            "usage": {"input_tokens": 200, "cache_read_tokens": 100, "output_tokens": 30, "thinking_tokens": 10}}}),
        json.dumps({"event": "result", "result": {
            "conversation_id": "c-1", "status": "SUCCESS", "response": "ROOT REPLY", "num_turns": 2}}),
    ]
    out, seen = aw.parse_stream(lines)
    check("parse_stream: status, reply, model, conversation_id",
          seen and out.ok and out.reply == "ROOT REPLY" and out.model == "gemini-4-neon-high"
          and out.conversation_id == "c-1", out)
    check("parse_stream: turns, tool_calls, subagents, round_trips",
          out.turns == 1 and out.tool_calls == 1 and out.subagents == 1
          and out.round_trips == 2 and out.num_turns == 2, out)
    norm = aw.claude_usage(out.usage)
    check("claude_usage: normalized token counts summed across steps",
          norm == {"input_tokens": 340, "cache_read_input_tokens": 150,
                   "output_tokens": 60, "thinking_tokens": 15}, norm)


def test_supplement_splitting(root: Path) -> None:
    extra = root / "split-test"
    big = "Line of cron instruction.\n" * 1500
    written = aw._write_supplement_rules(extra, aw.wake_supplement("cron `big`", Path("/tmp/big.md"), big))
    check("supplement rules: split into multiple <=20KB files with always_on frontmatter",
          len(written) >= 2
          and all(p.name.startswith("loam-lane-") for p in written)
          and all(agy.RULE_TRIGGER_RE.match(p.read_text(encoding="utf-8")) for p in written)
          and all(len(p.read_bytes()) <= agy.AGY_RULE_LIMIT_BYTES for p in written),
          [(p.name, len(p.read_bytes())) for p in written])


def test_wake_e2e_stub(root: Path) -> None:
    fake_home = root / "home"
    fake_home.mkdir()
    ws = persona(root, "gemwake")
    add_sibling(root, "gemsib")
    vault = root / "vault"
    subprocess.run(["git", "-C", str(vault), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(vault), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(vault), "config", "user.name", "t"], check=True)
    (vault / "note.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(vault), "add", "."], check=True)
    subprocess.run(["git", "-C", str(vault), "commit", "-q", "-m", "init"], check=True)
    (ws / "crons" / "reflection.md").write_text(
        "---\nschedule: daily at 03:00 PT\nenabled: true\n---\nReflect gently.\n",
        encoding="utf-8",
    )
    (ws / "crons" / "morning.md").write_text(
        "---\nschedule: daily at 07:00 PT\nenabled: true\n---\nThe cron token is CRON-AMBER.\n",
        encoding="utf-8",
    )

    log_file = root / "agy-calls.jsonl"
    mode_file = root / "agy-mode.json"
    stub = make_stub_agy(root, log_file, mode_file)

    wake = load_wake()
    saved_agy = agy.AGY
    saved_login = agy.login_state
    saved_ai_labs = loam_identity.AI_LABS
    saved_state = wake.STATE_DIR
    saved_logs = wake.LOG_DIR
    saved_home = os.environ.get("HOME")
    saved_env = {k: os.environ.get(k) for k in ("LOAM_SESSION_ID", "CLAUDE_CODE_OAUTH_TOKEN", "GEMINI_API_KEY")}

    os.environ["HOME"] = str(fake_home)
    os.environ["LOAM_SESSION_ID"] = "should-be-stripped"
    os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = "should-be-stripped"
    os.environ["GEMINI_API_KEY"] = "should-be-stripped"
    agy.AGY = str(stub)
    agy.login_state = lambda fresh=False: {"connected": True, "source": "google-account", "account": "t@example.com", "reason": None}
    loam_identity.AI_LABS = root / "ai-labs"
    wake.STATE_DIR = root / "state" / "wake"
    wake.LOG_DIR = root / "logs"

    try:
        # 1. Reflection wake
        mode_file.write_text(json.dumps({"probe": "ok", "run": "ok"}))
        sys.argv = ["wake", str(ws)]
        rc = wake.main()
        calls = [json.loads(ln) for ln in log_file.read_text().splitlines()]
        lines = [json.loads(ln) for ln in (root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()]
        probe_call, wake_call = calls[0], calls[1]
        probe_db = fake_home / ".gemini" / "antigravity-cli" / "conversations" / "probe-conv-123.db"
        check("reflection: exits 0 and runs probe then wake",
              rc == 0 and len(calls) == 2 and probe_call["is_probe"] and not wake_call["is_probe"],
              (rc, len(calls)))
        check("reflection: probe uses inheritMcp: false and cleans up its conversation db",
              "inheritMcp: false" in probe_call["extra_agents"].get("loam-identity-probe.md", "")
              and not probe_db.exists(),
              (probe_call["extra_agents"], probe_db.exists()))
        check("reflection: env strips LOAM_SESSION_ID, CLAUDE_CODE_OAUTH_TOKEN, GEMINI_API_KEY and sets LOAM_WAKE",
              wake_call["loam_wake"] == "reflection"
              and wake_call["loam_session_id"] is None
              and wake_call["claude_token"] is None
              and wake_call["gemini_api_key"] is None
              and wake_call["auto_update"] == "true",
              wake_call)
        check("reflection: workspace rules rendered and wake supplement loaded via --add-dir",
              "loam-persona-01.md" in wake_call["ws_rules"]
              and any("wake launcher on Antigravity" in v for v in wake_call["extra_rules"].values()),
              (wake_call["ws_rules"], wake_call["extra_rules"]))
        check("reflection: log line records provider, model, conversation, usage, canary, decoy, marker advanced",
              lines[-1]["ok"] is True
              and lines[-1]["provider"] == "antigravity"
              and lines[-1]["model"] == "gemini-4-neon-high"
              and lines[-1]["antigravity_conversation"] == "wake-conv-456"
              and lines[-1]["subagents"] == 1
              and lines[-1]["api_turns"] == 2
              and lines[-1]["usage"]["input_tokens"] == 2400
              and "Antigravity probe persona" in (lines[-1].get("identity_canary") or "")
              and lines[-1].get("identity_decoy_from") == "gemsib"
              and (wake.STATE_DIR / "gemwake.json").is_file(),
              lines[-1])

        # 2. Named cron
        log_file.unlink()
        sys.argv = ["wake", str(ws), "--cron", "morning"]
        rc_cron = wake.main()
        cron_calls = [json.loads(ln) for ln in log_file.read_text().splitlines()]
        cron_line = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("cron: exits 0, passes LOAM_WAKE=cron:morning, loads cron body in extra rules",
              rc_cron == 0
              and cron_calls[1]["loam_wake"] == "cron:morning"
              and any("CRON-AMBER" in v for v in cron_calls[1]["extra_rules"].values())
              and cron_line["ok"] is True and cron_line["lane"] == "cron:morning"
              and cron_line["provider"] == "antigravity",
              (rc_cron, cron_calls[1]["extra_rules"], cron_line))

        # 3. Identity probe wrong-soul refusal -> exit 5, wake never launched
        log_file.unlink()
        mode_file.write_text(json.dumps({"probe": "wrong_soul", "run": "ok"}))
        sys.argv = ["wake", str(ws)]
        rc_id = wake.main()
        id_calls = [json.loads(ln) for ln in log_file.read_text().splitlines()]
        id_line = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("identity failure: exits 5 and never launches the wake",
              rc_id == 5 and len(id_calls) == 1 and id_line["stage"] == "identity" and id_line["ok"] is False,
              (rc_id, len(id_calls), id_line))

        # 4. Account quota refusal on invoke -> exit 7, stage account_refused
        log_file.unlink()
        mode_file.write_text(json.dumps({"probe": "ok", "run": "quota"}))
        sys.argv = ["wake", str(ws)]
        rc_q = wake.main()
        q_line = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("account refusal: quota error exits 7 with stage=account_refused",
              rc_q == 7 and q_line["stage"] == "account_refused" and q_line["refused_at"] == "invoke",
              (rc_q, q_line))

        # 5. Transient side-call 503 on another model after root reply -> still succeeds
        log_file.unlink()
        mode_file.write_text(json.dumps({"probe": "ok", "run": "side_call_503"}))
        sys.argv = ["wake", str(ws)]
        rc_sc = wake.main()
        sc_line = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("side-call 503: tolerated when root replied and error is another model's 503",
              rc_sc == 0 and sc_line["ok"] is True
              and "gemini-4-hydrogen-high" in (sc_line.get("ignored_side_call_error") or ""),
              (rc_sc, sc_line))

        # 6. --results delivery on Antigravity
        log_file.unlink()
        mode_file.write_text(json.dumps({"probe": "ok", "run": "ok"}))
        job_dir = root / "jobs" / "20261204-000001-aabbccdd"
        job_dir.mkdir(parents=True)
        (job_dir / "brief.md").write_text("---\ntitle: Fix thing\n---\nFix the thing.\n", encoding="utf-8")
        (job_dir / "result.json").write_text(
            json.dumps({"finished": "2026-12-04T16:00:00Z", "outcome": "completed", "landed": True}),
            encoding="utf-8",
        )
        loam_waiters.write({
            "job": "20261204-000001-aabbccdd",
            "persona": "gemwake",
            "caller": "cron",
            "caller_lane": "cron:morning",
            "job_dir": str(job_dir),
            "since": "2026-12-04T15:55:00Z",
        })
        sys.argv = ["wake", str(ws), "--results"]
        rc_res = wake.main()
        res_calls = [json.loads(ln) for ln in log_file.read_text().splitlines()]
        res_line = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("--results delivery: runs fresh Antigravity turn with cron body and records delivery",
              rc_res == 0 and len(res_calls) == 1
              and any("CRON-AMBER" in v for v in res_calls[0]["extra_rules"].values())
              and res_line["ok"] is True and res_line["provider"] == "antigravity"
              and res_line["resumed"] is False
              and "Gemini" in (res_line.get("not_resumed") or ""),
              (rc_res, res_line))

        # 6b. --results delivery resumed on Antigravity (passes --conversation)
        log_file.unlink()
        conv_db = fake_home / ".gemini" / "antigravity-cli" / "conversations" / "wake-conv-456.db"
        conv_db.parent.mkdir(parents=True, exist_ok=True)
        conv_db.unlink(missing_ok=True)
        import sqlite3  # noqa: PLC0415
        con = sqlite3.connect(str(conv_db))
        con.execute("CREATE TABLE steps (step_index INTEGER, step_type INTEGER, step_payload BLOB)")
        con.commit()
        con.close()
        job_dir2 = root / "jobs" / "20261204-000002-aabbccde"
        job_dir2.mkdir(parents=True)
        (job_dir2 / "brief.md").write_text("---\ntitle: Resume thing\n---\nResume the thing.\n", encoding="utf-8")
        (job_dir2 / "result.json").write_text(
            json.dumps({"finished": "2026-12-04T16:05:00Z", "outcome": "completed", "landed": True}),
            encoding="utf-8",
        )
        loam_waiters.write({
            "job": "20261204-000002-aabbccde",
            "persona": "gemwake",
            "caller": "cron",
            "caller_lane": "cron:morning",
            "caller_session": "wake-conv-456",
            "job_dir": str(job_dir2),
            "since": "2026-12-04T16:00:00Z",
        })
        orig_agy_cli_home = os.environ.get("LOAM_AGY_CLI_HOME")
        os.environ["LOAM_AGY_CLI_HOME"] = str(fake_home / ".gemini" / "antigravity-cli")
        try:
            sys.argv = ["wake", str(ws), "--results"]
            rc_res2 = wake.main()
        finally:
            if orig_agy_cli_home is None:
                os.environ.pop("LOAM_AGY_CLI_HOME", None)
            else:
                os.environ["LOAM_AGY_CLI_HOME"] = orig_agy_cli_home
        res_calls2 = [json.loads(ln) for ln in log_file.read_text().splitlines()]
        res_line2 = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("--results delivery resumed: passes --conversation wake-conv-456 and logs resumed=True",
              rc_res2 == 0 and len(res_calls2) == 1
              and "--conversation" in res_calls2[0]["args"]
              and res_calls2[0]["args"][res_calls2[0]["args"].index("--conversation") + 1] == "wake-conv-456"
              and res_line2["ok"] is True and res_line2["resumed"] is True
              and res_line2["antigravity_conversation"] == "wake-conv-456",
              (rc_res2, res_calls2, res_line2))

        # 7. Tool-using identity probe is refused by aw.ask()
        log_file.unlink()
        mode_file.write_text(json.dumps({"probe": "tool_use", "run": "ok"}))
        tool_ans = aw.ask(ws, "gemini-4-neon-high", "probe?", env=aw.env_for_lane())
        check("identity probe: tool use is rejected by ask()",
              "identity probe used tools" in tool_ans, tool_ans)

        # 8. Attention delivery on Antigravity
        import loam_attention as la  # noqa: PLC0415
        log_file.unlink()
        mode_file.write_text(json.dumps({"probe": "ok", "run": "ok"}))
        saved_persona = la.persona
        la.persona = lambda: "gemwake"
        try:
            la.tell("disk check found a drift item", by="loam-check", key="test-agy-attn")
            sys.argv = ["wake", str(ws), "--results"]
            rc_attn = wake.main()
        finally:
            la.persona = saved_persona
        attn_line = json.loads((root / "logs" / "wake-gemwake.jsonl").read_text().splitlines()[-1])
        check("attention delivery: runs on Antigravity and marks facts done",
              rc_attn == 0 and attn_line["ok"] is True and attn_line["lane"] == la.LANE
              and attn_line["provider"] == "antigravity"
              and not la.pending(),
              (rc_attn, attn_line, la.pending()))
    finally:
        agy.AGY = saved_agy
        agy.login_state = saved_login
        loam_identity.AI_LABS = saved_ai_labs
        wake.STATE_DIR = saved_state
        wake.LOG_DIR = saved_logs
        if saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = saved_home
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="loam-agy-wake-"))
    try:
        test_parse_stream_and_usage()
        test_supplement_splitting(root)
        test_wake_e2e_stub(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(SCRATCH, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
