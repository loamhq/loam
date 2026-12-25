#!/usr/bin/env python3
"""Verify that the same instructions, tools and runtime conventions reach each supported provider."""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_antigravity as agy  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_codex_wake as cw  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_profile  # noqa: E402
import loam_thread_engine  # noqa: E402

LIVE = "--live" in sys.argv
NAME = "parityprobe"
CLAUDE = str(lc.CLAUDE_BIN)
CLAUDE_MODEL = "claude-haiku-4-5-20251001"
CODEX_MODEL = "gpt-6-luna"
results: list[bool] = []


def check(label: str, ok, detail="") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}")
    if not ok and detail != "":
        print(f"      {str(detail)[:900]}")


def load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


prov = load("provision_parity", AGENTS / "bin" / "provision")


def build(root: Path, codex_home: Path | None = None) -> Path:
    """The throwaway persona, its harness rendered as provision renders it."""
    ws = root / "ai-labs" / NAME
    (ws / "crons").mkdir(parents=True)
    (root / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)
    (ws / "agent.json").write_text(json.dumps(
        {"name": NAME, "workspace": str(ws), "vault": str(root / "vault")}))
    (ws / "soul.md").write_text("# Soul\n\nI am a parity probe, built for one test. "
                                "My token is SOUL-QUARTZ.\n")
    (ws / "understanding.md").write_text(
        "# Understanding\n\nThe understanding token is UNDERSTAND-AMBER.\n")
    (ws / "map.md").write_text("# Map\n\nThe map token is MAP-AGATE.\n")
    (ws / "crons" / "probe.md").write_text(
        "---\nschedule: daily at 05:00 PT\nenabled: true\napproved: 2026-11-13\n---\n"
        "The cron token is CRON-TOPAZ.\n")
    (ws / "CLAUDE.md").write_text(
        "# Parityprobe\n\n@soul.md\n\n@understanding.md\n\n@map.md\n")
    (ws / ".mcp.json").write_text(json.dumps(prov.mcp_config(NAME, ws), indent=2))
    (ws / ".claude").mkdir()
    (ws / ".claude" / "settings.json").write_text(json.dumps(prov.settings(ws), indent=2))
    styles = ws / ".claude" / "output-styles"
    styles.mkdir()
    (styles / "none.md").write_text("---\nname: none\ndescription: none\n---\n")
    (ws / ".codex").mkdir()
    saved_codex_home = prov.CODEX_HOME
    try:
        if codex_home is not None:
            prov.CODEX_HOME = codex_home
        (ws / ".codex" / "config.toml").write_text(prov.codex_config(NAME, ws))
    finally:
        prov.CODEX_HOME = saved_codex_home
    (ws / ".agents").mkdir()
    (ws / ".agents" / "mcp_config.json").write_text(
        json.dumps(prov.antigravity_mcp(NAME, ws), indent=2))
    return ws


def in_order(text: str, bodies: list[str]) -> bool:
    cursor = 0
    for body in bodies:
        at = text.find(body.strip(), cursor)
        if at < 0:
            return False
        cursor = at + len(body.strip())
    return True


# --- files ------------------------------------------------------------------

def files_cases(ws: Path) -> None:
    claude_conv = codex.instruction_sources(ws)
    names = [str(p.relative_to(ws)) for p in claude_conv]
    check("files: conversation sources are CLAUDE.md, soul, understanding and map",
          names == ["CLAUDE.md", "soul.md", "understanding.md", "map.md"], names)
    bodies = [path.read_text() for path in claude_conv]
    for label, text in (("Codex", codex.instructions(ws)),
                        ("Antigravity", agy.instructions(ws))):
        check(f"files: {label}: conversation gets each file verbatim in order",
              in_order(text, bodies))

    wake = load("wake_parity", AGENTS / "bin" / "wake")
    import loam_antigravity_wake as aw  # noqa: PLC0415
    for lane, cron in (("reflection", None), ("cron:probe", "probe")):
        lane_text, path = wake.lane_input(ws, cron)
        lane_path = path if lane_text is not None else None
        argv = wake.claude_argv(NAME, lane, "p", lane_path, model="m")
        style = json.loads(argv[argv.index("--settings") + 1]).get("outputStyle")
        check(f"files: Claude Code {lane} uses the shared context and appends only a cron body",
              ("--append-system-prompt-file" in argv) == bool(cron) and style == "none")
        wake_bodies = bodies + ([lane_text] if cron else [])
        check(f"files: Codex {lane} gets the same files verbatim in order",
              in_order(cw.instructions(ws, lane, lane_path, lane_text), wake_bodies))
        check(f"files: Antigravity {lane} gets the same files verbatim in order",
              in_order(aw.instructions(ws, lane, lane_path, lane_text), wake_bodies))


# --- tools ------------------------------------------------------------------

def tools_cases(ws: Path) -> None:
    import tomllib  # noqa: PLC0415
    claude = json.loads((ws / ".mcp.json").read_text())["mcpServers"]
    cdx = tomllib.loads((ws / ".codex" / "config.toml").read_text())["mcp_servers"]
    ag = json.loads((ws / ".agents" / "mcp_config.json").read_text())["mcpServers"]
    check("tools: the same MCP servers on all three providers, the engineer among them",
          sorted(claude) == sorted(cdx) == sorted(ag) and "engineer" in claude,
          (sorted(claude), sorted(cdx), sorted(ag)))

    def started(spec: dict, url_key: str) -> tuple:
        if spec.get(url_key) or spec.get("url"):
            return ("url", spec.get(url_key) or spec.get("url"))
        return (spec.get("command"), tuple(spec.get("args") or []),
                tuple(sorted((k, v) for k, v in (spec.get("env") or {}).items()
                             if k not in cw.codex.STRIPPED_ENV)))
    same = {s: (started(claude[s], "url"), started(cdx[s], "url"),
                started(ag[s], "serverUrl")) for s in claude}
    differ = {s: v for s, v in same.items()
              if not (v[0] == v[1] and v[0][:2] == v[2][:2])}
    check("tools: each server started the same way: command, arguments, environment",
          not differ, differ)
    check("tools: every Codex server's tools run unasked, as under bypassPermissions",
          all(spec.get("default_tools_approval_mode") == "approve" for spec in cdx.values()))
    check("tools: Codex hands a wake's lane to the engineer server (LOAM_WAKE)",
          "LOAM_WAKE" in (cdx["engineer"].get("env_vars") or []))


# --- record -----------------------------------------------------------------

def record_cases() -> None:
    t = codex.Translator("s")
    events = []
    for method, params in (
            ("item/started", {"item": {"type": "agentMessage", "id": "a", "text": ""}}),
            ("item/completed", {"item": {"type": "agentMessage", "id": "a",
                                         "text": "A SUBAGENT'S SENTENCE"}})):
        events += t.feed(method, params, parent="call_spawn")
    for method, params in (
            ("item/started", {"item": {"type": "agentMessage", "id": "b", "text": ""}}),
            ("item/completed", {"item": {"type": "agentMessage", "id": "b",
                                         "text": "The persona's own words."}})):
        events += t.feed(method, params)
    reply = loam_thread_engine.Reply.of(events)
    check("record: on Codex, a subagent's message is not the persona's; its own is",
          reply.segments == ["The persona's own words."], reply.segments)
    a = agy.Translator("s") if hasattr(agy, "Translator") else None
    check("record: Antigravity's translator carries a parent for nested steps "
          "(its shapes unmeasured: never signed in)",
          a is not None and "parent_tool_use_id=parent" in
          Path(agy.__file__).read_text())


# --- lanes ------------------------------------------------------------------

def lanes_cases() -> None:
    got = {p: (loam_profile.lane_choice({"provider": p}, "fable")["provider"],
               loam_profile.defaults("x", {"provider": p})["not_honoured"])
           for p in ("claude-code", "codex", "antigravity", "opencode")}
    check("lanes: wakes and crons run on every provider, nothing not honoured",
          all(got[p] == (p, []) for p in ("claude-code", "codex", "antigravity", "opencode")),
          got)
    import loam_engineer as eng  # noqa: PLC0415
    check("lanes: engineers and reviewer support all four providers",
          loam_profile.ENGINEER_PROVIDERS == ("claude-code", "codex", "antigravity", "opencode")
          and loam_profile.REVIEWER_PROVIDERS == loam_profile.ENGINEER_PROVIDERS
          and eng.RUNTIMES == ("claude", "codex", "antigravity", "opencode"),
          (loam_profile.ENGINEER_PROVIDERS, loam_profile.REVIEWER_PROVIDERS, eng.RUNTIMES))
    wake = (AGENTS / "bin" / "wake").read_text()
    check("lanes: bin/wake takes the lane's provider for the lock and the log line",
          '"engine": LANE_PROVIDER' in wake and 'setdefault("provider", LANE_PROVIDER)' in wake)


# --- live -------------------------------------------------------------------

def claude_live(ws: Path) -> list[str]:
    env = {k: v for k, v in os.environ.items() if k != "LOAM_SESSION_ID"}
    env.update({"CLAUDE_PROJECT_DIR": str(ws), "LOAM_PROBE": "1",
                "LOAM_WAKE": "probe", "DISABLE_AUTOUPDATER": "1"})
    done = subprocess.run(
        [CLAUDE, "-p", "Without using any tool, reply with the three tokens your "
         "instructions give (soul, understanding, map), in that order, space-separated.",
         "--model", CLAUDE_MODEL, "--output-format", "stream-json", "--verbose",
         "--max-turns", "1", "--no-session-persistence"],
        cwd=str(ws), env=env, capture_output=True, text=True, timeout=300)
    tools, answer = [], ""
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            tools = list(event.get("tools") or [])
        if event.get("type") == "result":
            answer = event.get("result") or ""
    print(f"      Claude Code answered: {answer[:200]!r}")
    tokens = ("SOUL-QUARTZ", "UNDERSTAND-AMBER", "MAP-AGATE")
    check("LIVE Claude Code: soul, understanding and map loaded in order",
          in_order(answer, list(tokens)), answer or done.stderr[-400:])
    return sorted(t for t in tools if t.startswith("mcp__"))


def codex_mcp_live(ws: Path, parity) -> list[str]:
    real = codex.persona_workspaces
    codex.persona_workspaces = lambda: [ws]
    try:
        _, servers = parity.codex_mcp_status(ws)
    finally:
        codex.persona_workspaces = real
    return sorted(f"mcp__{s['name']}__{t}" for s in servers for t in (s.get("tools") or {}))


async def codex_conversation_live(ws: Path, root: Path) -> None:
    import loam_broker as cfg  # noqa: PLC0415
    broker = load("broker_parity", AGENTS / "bin" / "session-broker")
    saved = {n: getattr(cfg, n) for n in ("SESSION_DIR", "workspace")}
    real_ws = codex.persona_workspaces
    real_hooks = codex.runtime_hooks
    cfg.SESSION_DIR = root / "sessions"
    cfg.SESSION_DIR.mkdir()
    cfg.workspace = lambda agent: ws if agent == NAME else saved["workspace"](agent)
    codex.persona_workspaces = lambda: [ws]
    # Do not trust transcript_capture for this throwaway probe so it leaves no
    # entry in host transcript logs or state.
    codex.runtime_hooks = lambda listed, workspace: {}
    session = None
    try:
        session = broker.CodexSession(NAME, provider="codex", model=CODEX_MODEL,
                                      effort="low")
        await session.start()
        queue: asyncio.Queue = asyncio.Queue()
        session.watch(queue)
        await session.send_message(
            "Two things, in order. First, use spawn_agent to start one sub-agent whose "
            "whole task is to reply with exactly the sentence 'SUBAGENT-SPEAKS-7.' and "
            "nothing else; wait for it with wait_agent. Then reply yourself with the "
            "tokens your instructions give for your soul, your understanding and your map, "
            "and the word ROOT-DONE. Do not repeat the sub-agent's sentence.")
        events, deadline = [], time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                event = await asyncio.wait_for(queue.get(), 10)
            except TimeoutError:
                if session.status() in ("done", "failed", "idle"):
                    break
                continue
            events.append(event)
            if event.get("type") == "result" and not session.background_tasks:
                break
        reply = loam_thread_engine.Reply.of(events)
        said = " ".join(reply.segments)
        spoke = [e for e in events if e.get("type") == "assistant"
                 and "SUBAGENT-SPEAKS-7" in json.dumps(e.get("message") or {})]
        print(f"      Codex persona said: {said[:300]!r}")
        print(f"      subagent message events: {len(spoke)}, their parents: "
              f"{sorted({str(e.get('parent_tool_use_id')) for e in spoke})}")
        check("LIVE Codex conversation: soul, understanding and map loaded (their tokens said)",
              all(t in said for t in ("SOUL-QUARTZ", "UNDERSTAND-AMBER", "MAP-AGATE")), said)
        check("LIVE Codex conversation: a subagent spoke, nested under its call",
              spoke and all(e.get("parent_tool_use_id") for e in spoke),
              [e.get("parent_tool_use_id") for e in spoke])
        check("LIVE Codex conversation: the subagent's sentence is not the persona's message",
              "SUBAGENT-SPEAKS-7" not in said and "ROOT-DONE" in said, said)
    finally:
        if session is not None:
            try:
                await session.stop()
            except Exception:  # noqa: BLE001
                if session.proc and session.proc.returncode is None:
                    codex.kill_group(session.proc.pid)
        cfg.SESSION_DIR = saved["SESSION_DIR"]
        cfg.workspace = saved["workspace"]
        codex.persona_workspaces = real_ws
        codex.runtime_hooks = real_hooks


def live(ws: Path, root: Path) -> None:
    os.environ["LOAM_PROBE"] = "1"
    parity = load("codex_parity_for_parity", AGENTS / "tests" / "test_codex_parity.py")
    configured = parity.configured_mcp_servers(ws)
    claude_mcp_all = claude_live(ws)
    with parity.isolated_codex_home(root / "codex-home"):
        codex_mcp_all = codex_mcp_live(ws, parity)
        claude_mcp, claude_provider_mcp = parity.split_mcp_tools(claude_mcp_all, configured)
        codex_mcp, codex_provider_mcp = parity.split_mcp_tools(codex_mcp_all, configured)
        check("LIVE Claude Code listed its Loam MCP tools", bool(claude_mcp), len(claude_mcp))
        if claude_provider_mcp or codex_provider_mcp:
            parts = []
            if claude_provider_mcp:
                parts.append(f"Claude Code: {claude_provider_mcp}")
            if codex_provider_mcp:
                parts.append(f"Codex: {codex_provider_mcp}")
            print(f"NOTE  provider-added MCP tools (not Loam's): {'; '.join(parts)}")
        only_claude = sorted(set(claude_mcp) - set(codex_mcp))
        only_codex = sorted(set(codex_mcp) - set(claude_mcp))
        print(f"      Loam MCP tools: Claude Code {len(claude_mcp)}, Codex {len(codex_mcp)}")
        check("LIVE the same MCP tools by name on Claude Code and Codex (Loam's tools)",
              bool(claude_mcp) and not only_claude and not only_codex,
              f"only Claude: {only_claude}; only Codex: {only_codex}")
        login = cw.login_refusal()
        if login:
            print(f"SKIP  LIVE Codex conversation: {login}")
        else:
            asyncio.run(codex_conversation_live(ws, root))
    state = agy.login_state()
    if not state.get("connected"):
        print(f"SKIP  LIVE Antigravity: {state.get('reason') or 'not signed in'} "
              f"(needs the owner's Google sign-in; only its offline half is held)")
    else:
        print("NOTE  Antigravity is signed in: its live half is not written yet; "
              "the first signed-in run should add it")


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="loam-provider-parity-"))
    try:
        ws = build(root, codex_home=root / "codex-home" if LIVE else None)
        files_cases(ws)
        tools_cases(ws)
        record_cases()
        lanes_cases()
        if LIVE:
            live(ws, root)
        else:
            print("SKIP  live: run with --live")
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
