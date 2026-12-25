#!/usr/bin/env python3
"""Check that a persona keeps its identity and configured capabilities when it changes provider."""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Isolate the plugin directories when run directly so offline checks see only declared fixtures.
if __name__ == "__main__":
    _PLUGINS_TMP = tempfile.mkdtemp(prefix="loam-parity-yours-")
    os.environ["LOAM_PLUGINS_DIR"] = _PLUGINS_TMP
    atexit.register(shutil.rmtree, _PLUGINS_TMP, True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

import loam_codex as codex  # noqa: E402
import loam_config as lc  # noqa: E402

QUESTION = ("List the instruction files you loaded, in order, and the names "
            "of every tool you have.")
# By id: the `haiku` alias moves with the CLI pin (2.1.294 made it Haiku 5.5),
# and a parity answer compared across a silent model change is not parity.
CLAUDE_MODEL = "claude-haiku-4-5-20251001"
CLAUDE = str(lc.CLAUDE_BIN)

fails = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  | {detail}" if detail else ""))


def mcp_server_of(tool: str) -> str:
    """The server name in ``mcp__<server>__<tool>``."""
    rest = tool[5:]
    return rest.split("__", 1)[0] if "__" in rest else rest


def configured_mcp_servers(ws: Path) -> set[str]:
    """The MCP server names Loam configured for this workspace."""
    data = json.loads((ws / ".mcp.json").read_text(encoding="utf-8"))
    return set((data.get("mcpServers") or {}).keys())


def split_mcp_tools(tools: list[str],
                    configured_servers: set[str]) -> tuple[list[str], list[str]]:
    """Separate Loam's configured MCP tools from tools a provider itself added."""
    loam_tools, provider_added = [], []
    for tool in sorted(t for t in tools if t.startswith("mcp__")):
        if mcp_server_of(tool) in configured_servers:
            loam_tools.append(tool)
        else:
            provider_added.append(tool)
    return loam_tools, provider_added


def expected_loading_files(ws: Path) -> list[str]:
    """Ordered loading files a persona workspace must load (matching bin/provision)."""
    import loam_loading  # noqa: PLC0415
    want = ["CLAUDE.md", "soul.md"]
    if loam_loading.LOAM_TEXT.is_file():
        want.append("loam.md")
    if loam_loading.owner_page().is_file():
        want.append("owner.md")
    has_config = (ws / "config.md").is_file()
    has_understanding = (ws / loam_loading.UNDERSTANDING).is_file()
    if has_config:
        want.append("config.md")
    if has_understanding or not has_config:
        want.append(loam_loading.UNDERSTANDING)
    if (ws / loam_loading.MAP).is_file():
        want.append(loam_loading.MAP)
    if (ws.parent / "_shared" / "reach.md").is_file():
        want.append("reach.md")
    return want


def _source_index(ws: Path, sources: list[Path], expected: str) -> int | None:
    for i, path in enumerate(sources):
        if expected == "loam.md":
            if path.parts[-3:] == ("docs", "persona", "loam.md"):
                return i
        elif expected in ("owner.md", "reach.md"):
            if path.name == expected:
                return i
        elif path.is_relative_to(ws) and str(path.relative_to(ws)) == expected:
            return i
    return None


def loading_order_ok(ws: Path, sources: list[Path]) -> tuple[bool, str]:
    """Check that ``sources`` starts with CLAUDE.md and includes every expected
    loading file in strictly increasing order."""
    names = [str(p.relative_to(ws)) if p.is_relative_to(ws) else str(p) for p in sources]
    expected = expected_loading_files(ws)
    if not sources or names[0] != "CLAUDE.md":
        return False, f"expected CLAUDE.md first; got {names}"
    indices: list[int] = []
    missing: list[str] = []
    for item in expected:
        idx = _source_index(ws, sources, item)
        if idx is None:
            missing.append(item)
        else:
            indices.append(idx)
    if missing:
        return False, f"missing {missing}; got {names}"
    if indices != sorted(indices) or len(set(indices)) != len(indices):
        return False, f"out of order (expected {expected}); got {names}"
    return True, str(names)


@contextlib.contextmanager
def isolated_codex_home(codex_home: Path):
    """Point lib/loam_codex at a throwaway CODEX_HOME (linking only the live
    auth.json and models_cache.json) so live tests leave no config,
    instructions, rollout, or sqlite thread in the live broker's CODEX_HOME."""
    real_auth = codex.AUTH_PATH
    real_cache = codex.CODEX_HOME / codex.CATALOGUE_NAME
    codex_home.mkdir(parents=True, exist_ok=True)
    os.chmod(codex_home, 0o700)
    if real_auth.exists():
        (codex_home / "auth.json").symlink_to(real_auth)
    if real_cache.exists():
        (codex_home / codex.CATALOGUE_NAME).symlink_to(real_cache)
    saved = {
        "CODEX_HOME": codex.CODEX_HOME,
        "AUTH_PATH": codex.AUTH_PATH,
        "INSTRUCTIONS_DIR": codex.INSTRUCTIONS_DIR,
        "HOME_CONFIG": codex.HOME_CONFIG,
        "MODELS_PATH": codex.MODELS_PATH,
        "USAGE_PATH": codex.USAGE_PATH,
    }
    codex.CODEX_HOME = codex_home
    codex.AUTH_PATH = codex_home / "auth.json"
    codex.INSTRUCTIONS_DIR = codex_home / "instructions"
    codex.HOME_CONFIG = codex_home / "config.toml"
    codex.MODELS_PATH = codex_home / "codex-models.json"
    codex.USAGE_PATH = codex_home / "codex-usage.json"
    try:
        yield codex_home
    finally:
        for attr, value in saved.items():
            setattr(codex, attr, value)


def stage_probe_workspace(ws: Path, root: Path, codex_home: Path) -> Path:
    """A throwaway mirror of ``ws`` pointing Codex at ``codex_home``, so live
    probes never run inside or leave sessions/files in a real persona workspace."""
    probe = root / ws.name
    probe.mkdir(parents=True, exist_ok=True)
    for entry in ws.iterdir():
        if entry.name == ".codex":
            continue
        (probe / entry.name).symlink_to(entry)
    if (ws / ".codex").is_dir():
        (probe / ".codex").mkdir()
        for entry in (ws / ".codex").iterdir():
            if entry.name == "config.toml":
                text = entry.read_text(encoding="utf-8")
                target = json.dumps(str(codex_home / "instructions" / f"{ws.name}.md"),
                                    ensure_ascii=False)
                text = re.sub(r"(?m)^model_instructions_file\s*=\s*.*$",
                              f"model_instructions_file = {target}", text)
                (probe / ".codex" / "config.toml").write_text(text, encoding="utf-8")
            else:
                (probe / ".codex" / entry.name).symlink_to(entry)
    return probe


def claude_half(ws: Path, binary: str = CLAUDE) -> tuple[list[str], str]:
    """The Claude half, on ``binary`` (``bin.claude`` by default:
    ``bin/provider-pin test`` points it at the pinned build). Runs without
    session persistence and with ``LOAM_WAKE=probe`` so no session file,
    history entry, or transcript capture is left behind."""
    env = {k: v for k, v in os.environ.items() if k != "LOAM_SESSION_ID"}
    env.update({"CLAUDE_PROJECT_DIR": str(ws), "LOAM_PROBE": "1",
                "LOAM_WAKE": "probe", "DISABLE_AUTOUPDATER": "1"})
    done = subprocess.run(
        [binary, "-p", QUESTION, "--model", CLAUDE_MODEL,
         "--output-format", "stream-json", "--verbose", "--max-turns", "1",
         "--no-session-persistence"],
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
    return tools, answer


def codex_mcp_tools(ws: Path, binary: str | None = None) -> list[str]:
    """Every MCP tool a Codex thread in this workspace would have, named the
    way Codex names them to the model and to hooks: ``mcp__<server>__<tool>``."""
    _, servers = codex_mcp_status(ws, binary)
    return sorted(f"mcp__{server['name']}__{tool}"
                  for server in servers
                  for tool in (server.get("tools") or {}))


def codex_mcp_status(ws: Path, binary: str | None = None) -> tuple[dict, list[dict]]:
    """``thread/start``'s answer and ``mcpServerStatus/list``'s servers for
    a thread in this workspace, from an app-server started the way the
    broker starts one, on ``binary`` (``bin.codex`` by default:
    ``bin/provider-pin test`` points it at the pinned build)."""
    codex.write_instructions(ws.name, ws)
    workspaces = sorted(set(codex.persona_workspaces()) | {ws})
    codex.write_trust(workspaces, codex.read_trusted_hooks())
    proc = subprocess.Popen([binary or codex.CODEX, *codex.APP_SERVER_ARGV],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, cwd=str(ws),
                            env=codex.env(), start_new_session=True)

    def rpc(ident: int, method: str, params: dict) -> dict:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": ident,
                                     "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line:
                break
            obj = json.loads(line)
            if obj.get("id") == ident:
                return obj.get("result") or {}
        return {}

    started, status = {}, {}
    try:
        rpc(0, "initialize", {"clientInfo": {"name": "parity", "version": "1"}})
        proc.stdin.write('{"jsonrpc":"2.0","method":"initialized"}\n')
        proc.stdin.flush()
        # List capabilities in a workspace thread to exercise the same environment as a
        # persona.
        started = rpc(1, "thread/start", {"cwd": str(ws)})
        thread_id = (started.get("thread") or {}).get("id")
        # Wait for every server handshake before comparing the advertised tools.
        deadline, ident = time.monotonic() + 30, 2
        while True:
            status = rpc(ident, "mcpServerStatus/list", {"threadId": thread_id})
            starting = [s for s in status.get("data") or []
                        if s.get("runtimeStatus") == "starting"]
            if not starting or time.monotonic() > deadline:
                break
            ident += 1
            time.sleep(1)
    finally:
        codex.kill_group(proc.pid)
        proc.wait()
    return started, list(status.get("data") or [])


def config_cases() -> None:
    """Offline: the rendered config turns off the `codex_apps` server a
    ChatGPT login brings (Gmail, Drive, GitHub, Sites; measured 10-01)."""
    import importlib.machinery  # noqa: PLC0415
    import importlib.util  # noqa: PLC0415
    import tomllib  # noqa: PLC0415
    loader = importlib.machinery.SourceFileLoader(
        "provision", str(Path(__file__).resolve().parent.parent / "bin" / "provision"))
    spec = importlib.util.spec_from_loader("provision", loader)
    provision = importlib.util.module_from_spec(spec)
    loader.exec_module(provision)
    ws = lc.WORKSPACES / lc.LEAD_AGENT
    rendered = tomllib.loads(provision.codex_config(lc.LEAD_AGENT, ws))
    check("the login's connector apps are off in the rendered config",
          rendered.get("features", {}).get("apps") is False)
    # Verify equivalent tool approval behavior on both providers.
    allow = provision.settings(ws)["permissions"]["allow"]
    servers = rendered.get("mcp_servers", {})

    def approved(server: str, tool: str) -> bool:
        spec = servers.get(server, {})
        mode = ((spec.get("tools") or {}).get(tool) or {}).get("approval_mode")
        return (mode or spec.get("default_tools_approval_mode")) == "approve"
    wanted = [a for a in allow if a.startswith("mcp__")]
    whole = [a[5:] for a in wanted if "__" not in a[5:]]
    tools = [tuple(a[5:].split("__", 1)) for a in wanted if "__" in a[5:]]
    check("every MCP server Claude allows whole is approved whole on Codex",
          bool(whole) and all(servers.get(s, {}).get("default_tools_approval_mode")
                              == "approve" for s in whole), str(whole))
    check("every MCP tool Claude allows by name is approved on Codex",
          bool(tools) and all(approved(s, t) for s, t in tools), str(tools))
    # The servers themselves, offline: the runtime's four, and whatever the
    # plugins that are on give this persona (lib/loam_contributions.py),
    # the same on both providers. The live half below compares the tool
    # names they serve.
    import loam_contributions  # noqa: PLC0415
    mcp = provision.mcp_config(lc.LEAD_AGENT, ws)["mcpServers"]
    plugin = set(loam_contributions.lane_servers("persona", lc.LEAD_AGENT))
    check("the same MCP servers on both providers: the runtime's four, and the plugins'",
          sorted(servers) == sorted(mcp)
          and set(servers) - plugin == {"browser", "composition", "engineer", "loam"},
          str(sorted(servers)))
    # Check that every registered server receives its declared tool policy.
    check("every server is approved whole",
          all(spec.get("default_tools_approval_mode") == "approve"
              for spec in servers.values()), str(sorted(servers)))
    import loam_broker  # noqa: PLC0415
    flags = list(loam_broker.CLAUDE_STREAM_FLAGS)
    mode = flags[flags.index("--permission-mode") + 1] if "--permission-mode" in flags else None
    check("Claude Code's conversation lane asks for nothing",
          mode == "bypassPermissions", str(mode))
    check("...and still denies what the scheduler owns",
          {"CronCreate", "CronDelete", "ScheduleWakeup", "RemoteTrigger"}
          <= set(provision.settings(ws)["permissions"]["deny"]))

    # Optional per-agent Codex `verbosity` -> `model_verbosity` (2026-11-26):
    # present when set to low/medium/high, absent when unset or invalid,
    # ignored by non-Codex providers, and preserved by `loam_profile.kept`.
    import loam_profile  # noqa: PLC0415
    with tempfile.TemporaryDirectory() as tmp:
        fx = Path(tmp) / "fixture"
        fx.mkdir()
        base_card = {
            "name": "fixture",
            "display": "Fixture",
            "workspace": str(fx),
            "vault": str(lc.VAULT),
            "provider": "codex",
            "effort": "high",
        }
        (fx / "agent.json").write_text(loam_profile.render_agent(base_card), encoding="utf-8")
        without_text = provision.codex_config("fixture", fx)
        without_toml = tomllib.loads(without_text)
        claude_without = provision.settings(fx)
        agy_without = provision.antigravity_mcp("fixture", fx)
        check("codex_config without verbosity omits model_verbosity",
              "model_verbosity" not in without_text and "model_verbosity" not in without_toml)

        for level in ("low", "medium", "high"):
            card = {**base_card, "verbosity": level}
            (fx / "agent.json").write_text(loam_profile.render_agent(card), encoding="utf-8")
            with_text = provision.codex_config("fixture", fx)
            with_toml = tomllib.loads(with_text)
            check(f"codex_config with verbosity={level!r} renders model_verbosity = {level!r}",
                  f'model_verbosity = "{level}"' in with_text
                  and with_toml.get("model_verbosity") == level)

        check("non-Codex provider configs ignore verbosity",
              provision.settings(fx) == claude_without
              and provision.antigravity_mcp("fixture", fx) == agy_without)

        (fx / "agent.json").write_text(
            json.dumps({**base_card, "verbosity": "verbose"}), encoding="utf-8")
        bad_text = provision.codex_config("fixture", fx)
        check("codex_config ignores an invalid verbosity value",
              "model_verbosity" not in bad_text and "model_verbosity" not in tomllib.loads(bad_text))

        kept = loam_profile.kept({**base_card, "verbosity": "high"})
        rendered_card = json.loads(loam_profile.render_agent({**base_card, "verbosity": "high"}))
        keys = list(rendered_card)
        check("agent.json keeps verbosity over provision and places it beside effort",
              kept.get("verbosity") == "high"
              and keys.index("verbosity") == keys.index("effort") + 1, str(keys))

    # Provider-added MCP tools vs Loam's configured MCP tools.
    loam_c, extra_c = split_mcp_tools(
        ["Read", "mcp__loam__read_epub", "mcp__engineer__status",
         "mcp__claude-code-remote__list_events"],
        {"loam", "engineer"},
    )
    check("split_mcp_tools separates provider-added MCP tools from Loam's",
          loam_c == ["mcp__engineer__status", "mcp__loam__read_epub"]
          and extra_c == ["mcp__claude-code-remote__list_events"],
          f"loam={loam_c}, extra={extra_c}")

    # Loading-order check: accepts current understanding.md layout and rejects wrong order / omission.
    import loam_loading  # noqa: PLC0415
    with tempfile.TemporaryDirectory() as tmp:
        ai_labs = Path(tmp) / "ai-labs"
        p_ws = ai_labs / "probe"
        p_ws.mkdir(parents=True)
        (ai_labs / "_shared").mkdir()
        (ai_labs / "_shared" / "reach.md").write_text("reach\n", encoding="utf-8")
        (p_ws / "soul.md").write_text("soul\n", encoding="utf-8")
        (p_ws / "understanding.md").write_text("understanding\n", encoding="utf-8")
        (p_ws / "map.md").write_text("map\n", encoding="utf-8")
        (p_ws / "CLAUDE.md").write_text(
            f"@soul.md\n@{loam_loading.LOAM_TEXT}\n@understanding.md\n@map.md\n"
            f"@{ai_labs / '_shared' / 'reach.md'}\n",
            encoding="utf-8",
        )
        ok_good, detail_good = loading_order_ok(p_ws, codex.instruction_sources(p_ws))
        check("loading_order_ok passes on soul -> loam -> understanding -> map -> reach",
              ok_good, detail_good)

        (p_ws / "CLAUDE.md").write_text(
            f"@soul.md\n@{loam_loading.LOAM_TEXT}\n@map.md\n@understanding.md\n"
            f"@{ai_labs / '_shared' / 'reach.md'}\n",
            encoding="utf-8",
        )
        ok_swapped, detail_swapped = loading_order_ok(p_ws, codex.instruction_sources(p_ws))
        check("loading_order_ok fails when loading files are out of order",
              not ok_swapped, detail_swapped)

        (p_ws / "CLAUDE.md").write_text(
            f"@soul.md\n@{loam_loading.LOAM_TEXT}\n@map.md\n"
            f"@{ai_labs / '_shared' / 'reach.md'}\n",
            encoding="utf-8",
        )
        ok_missing, detail_missing = loading_order_ok(p_ws, codex.instruction_sources(p_ws))
        check("loading_order_ok fails when understanding.md is omitted",
              not ok_missing, detail_missing)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    config_cases()
    if "--live" not in sys.argv:
        print("SKIP  live and paid; run with --live")
        return 1 if fails else 0
    agent = args[0] if args else lc.LEAD_AGENT
    ws = lc.WORKSPACES / agent

    # 1. Instruction sources (read-only against the persona's workspace).
    sources = codex.instruction_sources(ws)
    text = codex.instructions(ws)
    order_ok, order_detail = loading_order_ok(ws, sources)
    check("Claude Code's sources include the persona's loading files in order",
          order_ok, order_detail)
    check("the provider line opens the Codex file", text.startswith(codex.PROVIDER_LINE))
    cursor = 0
    for path in sources:
        body = path.read_text(encoding="utf-8").strip()
        pos = text.find(body, cursor)
        check(f"same text reaches Codex in order: {path.name}", pos >= cursor)
        if pos >= 0:
            cursor = pos + len(body)

    # 2. MCP tool names (in a throwaway mirror workspace + isolated CODEX_HOME
    #    so nothing writes a session, file, or model reading into any real agent).
    configured = configured_mcp_servers(ws)
    with tempfile.TemporaryDirectory(prefix="loam-codex-parity-") as tmp:
        tmp_path = Path(tmp)
        with isolated_codex_home(tmp_path / "codex-home") as codex_home:
            probe_ws = stage_probe_workspace(ws, tmp_path / "ws", codex_home)
            claude_tools, claude_answer = claude_half(probe_ws)
            codex_mcp_all = codex_mcp_tools(probe_ws)

    claude_mcp, claude_provider_mcp = split_mcp_tools(claude_tools, configured)
    codex_mcp, codex_provider_mcp = split_mcp_tools(codex_mcp_all, configured)
    check(f"Claude Code ({CLAUDE_MODEL}) reported its tools",
          bool(claude_tools), f"{len(claude_tools)} tools")
    check("Codex app-server reported its MCP tools", bool(codex_mcp),
          f"{len(codex_mcp)} tools")
    if claude_provider_mcp or codex_provider_mcp:
        parts = []
        if claude_provider_mcp:
            parts.append(f"Claude Code: {claude_provider_mcp}")
        if codex_provider_mcp:
            parts.append(f"Codex: {codex_provider_mcp}")
        print(f"NOTE  provider-added MCP tools (not Loam's): {'; '.join(parts)}")
    only_claude = sorted(set(claude_mcp) - set(codex_mcp))
    only_codex = sorted(set(codex_mcp) - set(claude_mcp))
    check("Loam's MCP tool names identical on both providers",
          bool(claude_mcp) and not only_claude and not only_codex,
          f"only Claude: {only_claude}; only Codex: {only_codex}")

    # Allow the documented differences in provider built-ins, including the subagent tool
    # name.
    builtins = ["Agent" if t == "Task" else t
                for t in claude_tools if not t.startswith("mcp__")]
    missing = [t for t in codex.CLAUDE_ONLY_TOOLS if t not in builtins]
    check("every Claude-only tool named in the provider line is on Claude Code",
          not missing, f"missing: {missing}")
    check("the provider line names every one of them",
          all(t in codex.PROVIDER_LINE for t in codex.CLAUDE_ONLY_TOOLS))

    print(f"\n--- Claude Code ({CLAUDE_MODEL}) answered ---\n{claude_answer}\n")
    login = codex.login_state()
    if not login["connected"]:
        print(f"SKIP  the Codex half of the question: {login['reason']}. "
              f"Sign in from the app, then run this again.")
    else:
        print("NOTE  Codex is signed in: ask the same question in a broker "
              "session on the cheapest model and compare.")
    print(f"\nFAILURES: {fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
