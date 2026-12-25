#!/usr/bin/env python3
"""Verify that timed-out or unanswered Gemini (Antigravity) and OpenCode login
probes are treated as inconclusive rather than missing/rejected logins, while
preserving the last connected reading when sign-in files have not changed.

Run: python3 tests/run-all test_antigravity_login_timeout.py
"""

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
import threading
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))
os.environ["LOAM_USAGE_READS"] = "off"

_OWN_SCRATCH: Path | None = None
if not os.environ.get("LOAM_CONFIG"):
    _OWN_SCRATCH = Path(tempfile.mkdtemp(prefix="loam-agy-timeout-cfg-"))
    _cfg = _OWN_SCRATCH / "loam.toml"
    _cfg.write_text(
        "[owner]\nname = \"Test Owner\"\n"
        "[paths]\n"
        f"home = {json.dumps(str(_OWN_SCRATCH / 'home'))}\n"
        f"root = {json.dumps(str(AGENTS))}\n"
        f"workspaces = {json.dumps(str(_OWN_SCRATCH / 'ai-labs'))}\n"
        f"vault = {json.dumps(str(_OWN_SCRATCH / 'vault'))}\n"
        f"state = {json.dumps(str(_OWN_SCRATCH / 'state'))}\n"
        f"logs = {json.dumps(str(_OWN_SCRATCH / 'state' / 'logs'))}\n",
        encoding="utf-8",
    )
    os.environ["LOAM_CONFIG"] = str(_cfg)
    os.environ.setdefault("LOAM_ATTENTION_DIR", str(_OWN_SCRATCH / "attention"))
    os.environ.setdefault("LOAM_WAITERS_DIR", str(_OWN_SCRATCH / "waiters"))
    os.environ.setdefault("LOAM_RESULTS_KICK", "0")

import loam_antigravity as agy  # noqa: E402
import loam_antigravity_wake as aw  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_check as ck  # noqa: E402
import loam_codex as codex  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_failures as failures  # noqa: E402
import loam_keys as keys  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_opencode_job as oc_job  # noqa: E402
import loam_opencode_wake as ow  # noqa: E402
import loam_provider_defaults as pd  # noqa: E402
import loam_provider_session as ps  # noqa: E402

loader = importlib.machinery.SourceFileLoader(
    "session_broker_timeout_test", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)

wake_loader = importlib.machinery.SourceFileLoader(
    "wake_timeout_test", str(AGENTS / "bin" / "wake"))
wake_spec = importlib.util.spec_from_loader(wake_loader.name, wake_loader)
wake_mod = importlib.util.module_from_spec(wake_spec)
wake_loader.exec_module(wake_mod)

results: list[bool] = []


def check(label: str, ok, detail="") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label}"
          + (f"  | {detail}" if detail and not ok else ""))


def _clear_fireworks_key() -> None:
    try:
        keys.forget_shared("fireworks")
    except keys.KeyError_:
        pass


def make_agent(name: str, provider: str | None) -> Path:
    ws = lc.WORKSPACES / name
    (ws / ".agents").mkdir(parents=True, exist_ok=True)
    (ws / ".agents" / "mcp_config.json").write_text('{"mcpServers":{}}\n', encoding="utf-8")
    (ws / ".opencode").mkdir(parents=True, exist_ok=True)
    (ws / ".opencode" / "opencode.json").write_text("{}\n", encoding="utf-8")
    (ws / "soul.md").write_text(
        f"# {name}\n\n"
        f"I am {name}, an entirely synthetic test persona whose quiet workshop keeps neat brass instruments.\n",
        encoding="utf-8",
    )
    (ws / "CLAUDE.md").write_text("@soul.md\n", encoding="utf-8")
    card = {"name": name, "workspace": str(ws), "vault": str(lc.VAULT)}
    if provider is not None:
        card["provider"] = provider
    (ws / "agent.json").write_text(json.dumps(card), encoding="utf-8")
    return ws


def run_tests(tmp: Path) -> None:
    fake_agy = tmp / "fake-agy"
    fake_agy.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_agy.chmod(0o755)
    fake_oc = tmp / "fake-opencode"
    fake_oc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_oc.chmod(0o755)

    # Isolate all provider login paths and caches to tmp.
    # Workspaces/logs/state already live in run-all's per-test scratch directory.
    saved = (
        agy.AGY, agy.TOKEN_FILE, agy.ACCOUNT_FILE, agy.MODELS_FILE,
        agy._login_cache, agy.subprocess.run, agy.LOGIN_INCONCLUSIVE_CACHE_S,
        agy.LOGIN_CACHE_S,
        cfg.CREDENTIALS_PATH, cfg.login_source,
        codex.AUTH_PATH,
        opencode.OPENCODE, opencode.GO_AUTH_FILE, opencode.MODELS_FILE,
        opencode._login_cache, opencode._http_json,
    )
    os.environ["LOAM_AUTH_REFUSALS_FILE"] = str(tmp / "auth-refusals.json")
    try:
        lc.WORKSPACES.mkdir(parents=True, exist_ok=True)
        lc.LOGS.mkdir(parents=True, exist_ok=True)
        lc.STATE.mkdir(parents=True, exist_ok=True)
        cfg.CREDENTIALS_PATH = tmp / "missing-claude.json"
        cfg.login_source = lambda env=None: "none"
        codex.AUTH_PATH = tmp / "missing-codex.json"
        opencode.OPENCODE = str(fake_oc)
        opencode.GO_AUTH_FILE = tmp / "missing-go.json"
        opencode.MODELS_FILE = tmp / "oc-models.json"
        opencode.invalidate_cache()
        _clear_fireworks_key()

        agy.AGY = str(fake_agy)
        agy.TOKEN_FILE = tmp / "antigravity-oauth-token"
        agy.ACCOUNT_FILE = tmp / "antigravity" / "account.json"
        agy.MODELS_FILE = tmp / "antigravity" / "models.json"
        agy.invalidate_cache()

        ada_ws = make_agent("ada", "antigravity")
        make_agent("auto", None)
        make_agent("sam", "opencode")
        import loam_threads as threads  # noqa: PLC0415
        check("0. setup: explicit agents resolve to their configured providers",
              threads.default_engine("ada") == "antigravity"
              and threads.default_engine("sam") == "opencode",
              (threads.default_engine("ada"), threads.default_engine("sam")))

        models_stdout = (
            "gemini-4-pro\tGemini 4 Pro\n"
            "gemini-4-flash-high\tGemini 4 Flash (High)\n"
        )
        at = time.time()
        real_subproc_run = subprocess.run
        vault = tmp / "vault"
        vault.mkdir(exist_ok=True)
        real_subproc_run(["git", "init", "-q"], cwd=vault, check=True)
        (vault / "note.md").write_text("hello\n", encoding="utf-8")
        real_subproc_run(["git", "add", "note.md"], cwd=vault, check=True)
        real_subproc_run(
            ["git", "-c", "user.name=Test", "-c", "user.email=t@example.test",
             "commit", "-q", "-m", "init"],
            cwd=vault, check=True,
        )

        def set_agy_models(handler):
            def wrapped(argv, **kw):
                if isinstance(argv, (list, tuple)) and len(argv) >= 2 and argv[1:] == ["models"]:
                    return handler(argv, **kw)
                return real_subproc_run(argv, **kw)
            agy.subprocess.run = wrapped

        # -- 1. Cold start TimeoutExpired (no earlier good reading) -----------
        probe_calls = 0

        def subproc_timeout(argv, **kw):
            nonlocal probe_calls
            probe_calls += 1
            raise subprocess.TimeoutExpired(argv, agy.LOGIN_TIMEOUT_S)

        set_agy_models(subproc_timeout)
        agy.invalidate_cache()

        st = agy.login_state()
        check("1. cold timeout: connected is False (key present)",
              st["connected"] is False, st)
        check("1. cold timeout: inconclusive is True",
              st.get("inconclusive") is True, st)
        check("1. cold timeout: plain sentence, not 'not signed in'",
              "could not check" in (st["reason"] or "").lower()
              and "not signed in" not in (st["reason"] or "").lower()
              and "no login" not in (st["reason"] or "").lower(),
              st["reason"])

        # Real path: loam_check.provider_logins -> logins -> tell_all -> run_status
        states = ck.provider_logins(["ada"])
        facts = ck.logins(states)
        check("1. cold timeout -> provider_logins + logins: ok is None, id login:antigravity",
              len(facts) == 1
              and facts[0]["id"] == "login:antigravity"
              and facts[0]["ok"] is None
              and "could not be read" in facts[0]["says"]
              and "sign in again" not in facts[0]["says"].lower(),
              facts)
        told_items: list[tuple] = []
        ck.tell_all(facts, tell=lambda sentence, **kw: (told_items.append((kw.get("key"), sentence)), "told")[1])
        check("1. cold timeout -> tell_all: unreadable key, no sign-in ask",
              len(told_items) == 1
              and told_items[0][0] == "unreadable:login:antigravity"
              and "sign in again" not in told_items[0][1].lower(),
              told_items)
        rs = ck.run_status(at, ["ada"], states)
        check("1. cold timeout -> run_status: couldn't read, no sign-in action",
              rs["agents_can_run"] is False
              and rs["action"] is None
              and rs["why"] == ["Loam couldn't read the Gemini sign-in."],
              rs)

        # Automatic-choice agent sees inconclusive too (never 'Sign in to Gemini again').
        auto_states = ck.provider_logins(["auto"])
        auto_facts = ck.logins(auto_states)
        auto_rs = ck.run_status(at, ["auto"], auto_states)
        check("1. cold timeout on automatic-choice agent: inconclusive, no sign-in action",
              "antigravity" in auto_states
              and any(f["id"] == "login:antigravity" and f["ok"] is None for f in auto_facts)
              and auto_rs["action"] is None
              and "Loam couldn't read the Gemini sign-in." in auto_rs["why"],
              (auto_states, auto_facts, auto_rs))

        # AntigravitySession.start refuses with 503 and plain sentence (not 409 / not connected).
        sess = ps.AntigravitySession("ada", session_id="s-timeout-cold")
        sess.workspace = ada_ws
        try:
            asyncio.run(sess.start())
            check("1. cold timeout -> AntigravitySession.start raises BrokerError", False)
        except ps.BrokerError as exc:
            check("1. cold timeout -> AntigravitySession.start: 503 + plain sentence",
                  exc.status == 503
                  and "could not check" in exc.message.lower()
                  and "not connected" not in exc.message.lower()
                  and "not signed in" not in exc.message.lower(),
                  (exc.status, exc.message))

        # Wake login_refusal returns None on inconclusive so a slow agy models
        # check never kills a scheduled run; the identity probe decides.
        check("1. cold timeout -> wake login_refusal returns None (does not block wake)",
              aw.login_refusal() is None, aw.login_refusal())

        # Real bin/wake path on Antigravity:
        # (a) inconclusive login check + good identity answer -> task runs and exits 0.
        wake_mod.LANE_PROVIDER = "antigravity"
        wake_mod.LANE_MODEL = None
        wake_mod.LANE_EFFORT = None
        wake_mod.LANE_NOTE = None
        saved_aw_exec = aw._exec_agy
        agy_runs: list[str] = []
        try:
            def fake_exec_agy_ok(cmd, cwd, **kw):
                if "--agent" in cmd and aw.PROBE_AGENT in cmd:
                    return aw.Outcome(ok=True, reply="YES NO", conversation_id="probe-ok", turns=1)
                agy_runs.append("ran")
                return aw.Outcome(ok=True, reply="Reflection finished cleanly.",
                                  conversation_id="wake-ok", turns=1)
            aw._exec_agy = fake_exec_agy_ok
            rc_ok = wake_mod.run_antigravity(
                ada_ws, "ada", vault, ck.iso(at), None, "reflection", None, None)
            rows_ok = [json.loads(line) for line in
                       (lc.LOGS / "wake-ada.jsonl").read_text(encoding="utf-8").splitlines()
                       if line.strip()]
            check("1a. Antigravity wake: inconclusive login + good identity -> task runs (exit 0)",
                  rc_ok == 0 and len(agy_runs) == 1 and rows_ok[-1].get("ok") is True,
                  (rc_ok, agy_runs, rows_ok[-1]))

            # (b) inconclusive login check + real sign-in refusal at identity probe
            #     -> filed as account_refused / signin, exit 7, task does not run.
            agy_runs.clear()
            failures.clear_auth_refusal("antigravity")

            def fake_exec_agy_unauth(cmd, cwd, **kw):
                if "--agent" in cmd and aw.PROBE_AGENT in cmd:
                    return aw.Outcome(ok=False, error="authentication failed or timed out",
                                      error_kind="ERROR", conversation_id="")
                agy_runs.append("should-not-run")
                return aw.Outcome(ok=True, reply="bad", turns=1)

            aw._exec_agy = fake_exec_agy_unauth
            rc_ref = wake_mod.run_antigravity(
                ada_ws, "ada", vault, ck.iso(at), None, "reflection", None, None)
            rows_ref = [json.loads(line) for line in
                        (lc.LOGS / "wake-ada.jsonl").read_text(encoding="utf-8").splitlines()
                        if line.strip()]
            last_ref = rows_ref[-1]
            check("1b. Antigravity wake: inconclusive login + real sign-in refusal -> exit 7, account_refused, signin",
                  rc_ref == 7
                  and agy_runs == []
                  and last_ref.get("stage") == "account_refused"
                  and last_ref.get("refused_at") == "identity"
                  and last_ref.get("task_ran") is False
                  and (last_ref.get("failure") or {}).get("kind") == "signin"
                  and "antigravity" in failures.active_auth_refusals(at),
                  (rc_ref, agy_runs, last_ref, failures.active_auth_refusals(at)))
        finally:
            aw._exec_agy = saved_aw_exec
            failures.clear_auth_refusal("antigravity")

        # Providers row reflects inconclusive with plain reason.
        row = broker_mod.Server.antigravity_row()
        check("1. cold timeout -> providers row: connected False, inconclusive True, plain reason",
              row["connected"] is False
              and row.get("inconclusive") is True
              and "could not check" in (row["reason"] or "").lower(),
              row)

        # No probe loop within LOGIN_INCONCLUSIVE_CACHE_S.
        calls_before = probe_calls
        for _ in range(5):
            agy.login_state()
        check("1. cold timeout: repeated reads within cache window do not re-probe",
              probe_calls == calls_before, (calls_before, probe_calls))

        # OSError and ambiguous non-zero exit (not matching SIGN_IN_RE) are also inconclusive.
        set_agy_models(lambda argv, **kw: (_ for _ in ()).throw(OSError("EAGAIN")))
        agy.invalidate_cache()
        st_os = agy.login_state()
        check("1. OSError is inconclusive",
              st_os["connected"] is False and st_os.get("inconclusive") is True
              and "could not check" in (st_os["reason"] or "").lower(),
              st_os)

        set_agy_models(lambda argv, **kw: subprocess.CompletedProcess(
            argv, 1, "", "503 Service Unavailable\n"))
        agy.invalidate_cache()
        st_503 = agy.login_state()
        facts_503 = ck.logins(ck.provider_logins(["ada"]))
        check("1. non-zero exit without SIGN_IN_RE is inconclusive (not login:gone)",
              st_503["connected"] is False and st_503.get("inconclusive") is True
              and facts_503[0]["id"] == "login:antigravity" and facts_503[0]["ok"] is None,
              (st_503, facts_503))

        # -- 2. Asked again soon in background without blocking ---------------
        agy.LOGIN_INCONCLUSIVE_CACHE_S = 15
        set_agy_models(subproc_timeout)
        agy.invalidate_cache()
        agy.login_state()
        # Backdate just past LOGIN_INCONCLUSIVE_CACHE_S (< LOGIN_CACHE_S).
        agy._login_cache = (time.monotonic() - agy.LOGIN_INCONCLUSIVE_CACHE_S - 1,
                            *agy._login_cache[1:])
        recovered_gate = threading.Event()

        def subproc_recover(argv, **kw):
            recovered_gate.wait(2)
            return subprocess.CompletedProcess(argv, 0, models_stdout, "")

        set_agy_models(subproc_recover)
        t0 = time.monotonic()
        st_fast = agy.login_state()
        dt = time.monotonic() - t0
        check("2. stale inconclusive returns immediately without blocking",
              st_fast["connected"] is False and st_fast.get("inconclusive") is True and dt < 0.2,
              (st_fast, dt))
        recovered_gate.set()
        for _ in range(50):
            if agy._login_cache and agy._login_cache[2].get("connected"):
                break
            time.sleep(0.02)
        st_rec = agy.login_state()
        check("2. background re-probe recovers connected state and models",
              st_rec["connected"] is True
              and st_rec.get("inconclusive") is False
              and len(st_rec["models"]) == 2,
              st_rec)

        # -- 3. Earlier good reading + unchanged _login_key + TimeoutExpired --
        agy.TOKEN_FILE.write_text("token-v1", encoding="utf-8")
        agy.remember_account("sam@example.test")
        set_agy_models(lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, models_stdout, ""))
        agy.invalidate_cache()
        good = agy.login_state()
        check("3. setup: initial good reading connected with 2 models",
              good["connected"] is True and good["account"] == "sam@example.test"
              and len(good["models"]) == 2, good)

        # Now agy models times out while sign-in files have not changed.
        set_agy_models(subproc_timeout)
        # Both explicit fresh=True and background expiry keep the good reading.
        kept_fresh = agy.login_state(fresh=True)
        check("3. timeout with unchanged key (fresh=True) keeps connected + models + account",
              kept_fresh["connected"] is True
              and kept_fresh.get("inconclusive") is False
              and kept_fresh["account"] == "sam@example.test"
              and [m["id"] for m in kept_fresh["models"]] == ["gemini-4-pro", "gemini-4-flash-high"],
              kept_fresh)

        # Also check background refresh after LOGIN_CACHE_S.
        agy._login_cache = (time.monotonic() - agy.LOGIN_CACHE_S - 1, *agy._login_cache[1:])
        bg_calls = probe_calls
        agy.login_state()
        for _ in range(50):
            if probe_calls > bg_calls and not agy._refreshing.locked():
                break
            time.sleep(0.02)
        kept_bg = agy.login_state()
        check("3. timeout with unchanged key (background refresh) keeps connected + models",
              kept_bg["connected"] is True and len(kept_bg["models"]) == 2, kept_bg)

        # Health check, wake refusal, providers row, automatic choice, and session start
        # all still see Gemini and its models.
        states_good = ck.provider_logins(["ada"])
        facts_good = ck.logins(states_good)
        check("3. kept good reading -> loam_check says login is good",
              len(facts_good) == 1 and facts_good[0]["ok"] is True
              and facts_good[0]["id"] == "login:antigravity",
              facts_good)
        check("3. kept good reading -> run_status says agents_can_run True",
              ck.run_status(at, ["ada"], states_good)["agents_can_run"] is True)
        check("3. kept good reading -> wake login_refusal is None",
              aw.login_refusal() is None)
        check("3. kept good reading -> automatic() still chooses antigravity",
              pd.automatic(("antigravity",)) == "antigravity")
        row_good = broker_mod.Server.antigravity_row()
        check("3. kept good reading -> providers row keeps connected + models",
              row_good["connected"] is True
              and len(row_good["models"]) == 2
              and "inconclusive" not in row_good,
              row_good)

        # AntigravitySession.start passes the login gate (reaches _spawn_process).
        spawn_reached = []
        sess_ok = ps.AntigravitySession("ada", session_id="s-timeout-kept")
        sess_ok.workspace = ada_ws

        async def fake_spawn(resume_id):
            spawn_reached.append(resume_id)

        sess_ok._spawn_process = fake_spawn
        sess_ok.save = lambda: None
        asyncio.run(sess_ok.start())
        check("3. kept good reading -> AntigravitySession.start proceeds past login check",
              len(spawn_reached) == 1 and sess_ok.state == "running",
              (spawn_reached, sess_ok.state))

        # -- 4. Sign-out after a good reading, followed by a timeout ----------
        # 4a. Out-of-band token removal + timeout: stale good reading must NOT survive.
        agy.TOKEN_FILE.unlink()
        st_after_unlink = agy.login_state()
        check("4a. token file removed + timeout: stale good reading does NOT survive",
              st_after_unlink["connected"] is False
              and st_after_unlink.get("inconclusive") is True
              and st_after_unlink["models"] == [],
              st_after_unlink)

        # 4b. agy.sign_out() after a good reading + timeout (even without token file).
        set_agy_models(lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, models_stdout, ""))
        agy.invalidate_cache()
        check("4b. setup: keyring-style good reading without token file",
              agy.login_state()["connected"] is True)
        set_agy_models(subproc_timeout)
        out_res = agy.sign_out()
        st_after_signout = agy.login_state()
        check("4b. sign_out() + timeout: stale good reading does NOT survive",
              st_after_signout["connected"] is False
              and st_after_signout.get("inconclusive") is True
              and out_res["login"]["source"] == "none",
              (out_res, st_after_signout))

        # 4c. Real missing login after sign-out behaves as before (definitive gone).
        set_agy_models(lambda argv, **kw: subprocess.CompletedProcess(
            argv, 1, "Please sign in\n", ""))
        out_real = agy.sign_out()
        st_missing = agy.login_state()
        facts_missing = ck.logins(ck.provider_logins(["ada"]))
        rs_missing = ck.run_status(at, ["ada"], ck.provider_logins(["ada"]))
        check("4c. real missing login: definitive connected False, inconclusive False",
              st_missing["connected"] is False
              and st_missing.get("inconclusive") is False
              and st_missing["reason"] == "no login on the box"
              and out_real["login"]["source"] == "none",
              st_missing)
        check("4c. real missing login -> loam_check emits login:antigravity:gone",
              len(facts_missing) == 1
              and facts_missing[0]["id"] == "login:antigravity:gone"
              and facts_missing[0]["ok"] is False
              and rs_missing["action"] == {
                  "kind": "provider", "provider": "antigravity",
                  "label": "Sign in to Gemini again"},
              (facts_missing, rs_missing))
        check("4c. real missing login -> wake login_refusal says 'Gemini is not signed in'",
              aw.login_refusal() == "Gemini is not signed in: no login on the box",
              aw.login_refusal())
        sess_missing = ps.AntigravitySession("ada", session_id="s-missing")
        sess_missing.workspace = ada_ws
        try:
            asyncio.run(sess_missing.start())
            check("4c. real missing login -> AntigravitySession.start raises 409", False)
        except ps.BrokerError as exc:
            check("4c. real missing login -> AntigravitySession.start raises 409",
                  exc.status == 409 and "Antigravity is not connected" in exc.message,
                  (exc.status, exc.message))

        # -- 5. Sign-in as another account & agy not installed ----------------
        agy.TOKEN_FILE.write_text("token-alice", encoding="utf-8")
        agy.remember_account("alice@example.test")
        set_agy_models(lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, models_stdout, ""))
        agy.invalidate_cache()
        check("5. signed in as alice@example.test",
              agy.login_state()["account"] == "alice@example.test")

        # Switch to bob@example.test: if probe times out, alice's state must not survive.
        agy.TOKEN_FILE.write_text("token-bob-longer", encoding="utf-8")
        agy.remember_account("bob@example.test")
        set_agy_models(subproc_timeout)
        st_switch_timeout = agy.login_state()
        check("5. account switch + timeout does not keep old account",
              st_switch_timeout["connected"] is False
              and st_switch_timeout.get("inconclusive") is True
              and st_switch_timeout["account"] is None,
              st_switch_timeout)

        # Once probe answers, bob@example.test is connected.
        set_agy_models(lambda argv, **kw: subprocess.CompletedProcess(
            argv, 0, models_stdout, ""))
        st_bob = agy.login_state(fresh=True)
        check("5. account switch succeeds once probe answers",
              st_bob["connected"] is True and st_bob["account"] == "bob@example.test",
              st_bob)

        # agy not installed behaves definitively as before.
        agy.AGY = str(tmp / "no-such-agy")
        agy.invalidate_cache()
        st_no_bin = agy.login_state()
        facts_no_bin = ck.logins(ck.provider_logins(["ada"]))
        check("5. agy not installed: definitive gone (not inconclusive)",
              st_no_bin["connected"] is False
              and st_no_bin.get("inconclusive") is False
              and st_no_bin["reason"] == "agy is not installed on the box"
              and facts_no_bin[0]["id"] == "login:antigravity:gone"
              and facts_no_bin[0]["ok"] is False,
              (st_no_bin, facts_no_bin))

        # -- 6. OpenCode same small fault (network unreachable / 5xx) ---------
        fw_env = keys.keys_dir() / "fireworks.env"
        fw_env.parent.mkdir(parents=True, exist_ok=True)
        fw_env.write_text("FIREWORKS_API_KEY=fw_test_key_123456\n", encoding="utf-8")
        opencode.MODELS_FILE.unlink(missing_ok=True)
        opencode._http_json = lambda url, headers=None, who="provider", timeout=20: (
            None, {}, f"Could not reach {who} (timed out); try again."
        )
        opencode.invalidate_cache()
        oc_cold = opencode.login_state()
        oc_states = ck.provider_logins(["sam"])
        oc_facts = ck.logins(oc_states)
        oc_rs = ck.run_status(at, ["sam"], oc_states)
        check("6. OpenCode cold timeout: inconclusive, loam_check ok is None, no key action",
              oc_cold["connected"] is False
              and oc_cold.get("inconclusive") is True
              and len(oc_facts) == 1
              and oc_facts[0]["id"] == "login:opencode"
              and oc_facts[0]["ok"] is None
              and oc_rs["action"] is None
              and oc_rs["why"] == ["Loam couldn't read the OpenCode sign-in."],
              (oc_cold, oc_facts, oc_rs))
        check("6. OpenCode cold timeout -> wake login_refusal returns None (does not block wake)",
              ow.login_refusal() is None, ow.login_refusal())
        check("6. OpenCode cold timeout -> job login_refusal returns None (does not block job)",
              oc_job.login_refusal("fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro") is None,
              oc_job.login_refusal("fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro"))

        # Real bin/wake path on OpenCode:
        # (a) inconclusive login check + good identity answer -> task runs (exit 0).
        sam_ws = lc.WORKSPACES / "sam"
        wake_mod.LANE_PROVIDER = "opencode"
        wake_mod.LANE_MODEL = "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro"
        wake_mod.LANE_EFFORT = None
        wake_mod.LANE_NOTE = None
        saved_ow = (ow.open_server, ow.drive)
        oc_runs: list[str] = []

        class _FakeOCServer:
            def __init__(self, is_probe: bool) -> None:
                self.is_probe = is_probe

            def request(self, method, path, body=None, timeout=10.0):
                return {"id": "ses-probe" if self.is_probe else "ses-wake"}

            def http(self, method, path, body=None, timeout=10.0):
                return 200, {}

            def close(self) -> None:
                pass

        try:
            ow.open_server = lambda ws, supplement=None, probe=False, env=None, session_file=None: _FakeOCServer(probe)

            def fake_drive_ok(server, sid, prompt, **kw):
                if server.is_probe:
                    return ow.Outcome(ok=True, reply="YES NO", thread_id=sid, turns=1,
                                      model=kw.get("model"))
                oc_runs.append("ran")
                return ow.Outcome(ok=True, reply="OpenCode wake ran.", thread_id=sid,
                                  turns=1, model=kw.get("model"))

            ow.drive = fake_drive_ok
            rc_oc_ok = wake_mod.run_opencode(
                sam_ws, "sam", vault, ck.iso(at), None, "reflection", None, None)
            oc_rows_ok = [json.loads(line) for line in
                          (lc.LOGS / "wake-sam.jsonl").read_text(encoding="utf-8").splitlines()
                          if line.strip()]
            check("6a. OpenCode wake: inconclusive login + good identity -> task runs (exit 0)",
                  rc_oc_ok == 0 and len(oc_runs) == 1 and oc_rows_ok[-1].get("ok") is True,
                  (rc_oc_ok, oc_runs, oc_rows_ok[-1]))

            # (b) inconclusive login check + real 401 sign-in refusal at identity probe
            #     -> exit 7, account_refused, failure.kind == signin, task does not run.
            oc_runs.clear()
            failures.clear_auth_refusal("opencode")

            def fake_drive_unauth(server, sid, prompt, **kw):
                if server.is_probe:
                    return ow.Outcome(ok=False, error="401 Unauthorized: Invalid API key",
                                      error_kind="authentication_error", thread_id=sid,
                                      model=kw.get("model"))
                oc_runs.append("should-not-run")
                return ow.Outcome(ok=True, reply="bad", thread_id=sid, turns=1)

            ow.drive = fake_drive_unauth
            rc_oc_ref = wake_mod.run_opencode(
                sam_ws, "sam", vault, ck.iso(at), None, "reflection", None, None)
            oc_rows_ref = [json.loads(line) for line in
                           (lc.LOGS / "wake-sam.jsonl").read_text(encoding="utf-8").splitlines()
                           if line.strip()]
            last_oc_ref = oc_rows_ref[-1]
            check("6b. OpenCode wake: inconclusive login + real sign-in refusal -> exit 7, account_refused, signin",
                  rc_oc_ref == 7
                  and oc_runs == []
                  and last_oc_ref.get("stage") == "account_refused"
                  and last_oc_ref.get("refused_at") == "identity"
                  and last_oc_ref.get("task_ran") is False
                  and (last_oc_ref.get("failure") or {}).get("kind") == "signin"
                  and "opencode" in failures.active_auth_refusals(at),
                  (rc_oc_ref, oc_runs, last_oc_ref, failures.active_auth_refusals(at)))
        finally:
            ow.open_server, ow.drive = saved_ow
            failures.clear_auth_refusal("opencode")

        oc_sess = ps.OpenCodeSession("sam", session_id="s-oc-cold")
        oc_sess.workspace = sam_ws
        try:
            asyncio.run(oc_sess.start())
            check("6. OpenCode cold timeout -> OpenCodeSession.start raises 503", False)
        except ps.BrokerError as exc:
            check("6. OpenCode cold timeout -> OpenCodeSession.start raises 503",
                  exc.status == 503 and "not connected" not in exc.message.lower(),
                  (exc.status, exc.message))

        # OpenCode warm good reading + HTTP 503 keeps connected + models.
        opencode._http_json = lambda url, headers=None, who="provider", timeout=20: (
            200, {"data": [{"id": "accounts/fireworks/models/kimi-k3p1-pro", "supports_tools": True}]}, ""
        )
        oc_good = opencode.login_state(fresh=True)
        check("6. OpenCode setup: good reading connected",
              oc_good["connected"] is True and len(oc_good["models"]) == 1, oc_good)
        opencode._http_json = lambda url, headers=None, who="provider", timeout=20: (
            503, {}, ""
        )
        oc_503 = opencode.login_state(fresh=True)
        check("6. OpenCode warm HTTP 503 keeps connected + models",
              oc_503["connected"] is True and len(oc_503["models"]) == 1, oc_503)

        # OpenCode real 401 is still a definitive failure.
        opencode._http_json = lambda url, headers=None, who="provider", timeout=20: (
            401, {}, ""
        )
        oc_401 = opencode.login_state(fresh=True)
        oc_facts_401 = ck.logins(ck.provider_logins(["sam"]))
        check("6. OpenCode real 401 is definitive login:opencode:gone",
              oc_401["connected"] is False
              and oc_401.get("inconclusive") is False
              and oc_facts_401[0]["id"] == "login:opencode:gone"
              and oc_facts_401[0]["ok"] is False,
              (oc_401, oc_facts_401))

        # -- 7. Non-blocking invalidate_cache() + stale held probe discarded --
        # 7a. Antigravity: invalidate_cache() returns immediately while _probe is held,
        #     and the held probe's stale answer is NOT stored in _login_cache.
        agy.AGY = str(fake_agy)
        agy.TOKEN_FILE.write_text("tok-stale", encoding="utf-8")
        agy.remember_account("stale@example.test")
        agy.invalidate_cache()
        ag_entered = threading.Event()
        ag_release = threading.Event()
        saved_ag_probe = agy._probe
        try:
            def held_ag_probe():
                ag_entered.set()
                ag_release.wait(5)
                return {
                    "source": "google-account", "connected": True, "inconclusive": False,
                    "reason": None, "account": "stale@example.test", "plan": None,
                    "expires_at": None, "days_left": None,
                    "models": [{"id": "gemini-4-pro", "name": "Gemini 4 Pro"}],
                }

            agy._probe = held_ag_probe
            t_ag = threading.Thread(target=lambda: agy.login_state(fresh=True))
            t_ag.start()
            check("7a. Antigravity held probe started", ag_entered.wait(2))
            t0 = time.monotonic()
            agy.invalidate_cache()
            inv_dt = time.monotonic() - t0
            check("7a. agy.invalidate_cache() returns at once while probe is held",
                  inv_dt < 0.1, inv_dt)
            ag_release.set()
            t_ag.join(2)
            check("7a. Antigravity held probe's stale answer is NOT kept in cache",
                  agy._login_cache is None, agy._login_cache)

            # Next read probes fresh and sees the new state (e.g. signed out).
            agy._probe = lambda: {
                "source": "none", "connected": False, "inconclusive": False,
                "reason": "no login on the box", "account": None, "plan": None,
                "expires_at": None, "days_left": None, "models": [],
            }
            st_fresh = agy.login_state()
            check("7a. Antigravity next read after invalidation gets fresh state",
                  st_fresh["connected"] is False and st_fresh["reason"] == "no login on the box",
                  st_fresh)

            # Out-of-band file deletion while a probe is held (without invalidate_cache)
            # also prevents the stale connected reading from being cached.
            agy.invalidate_cache()
            ag_entered.clear()
            ag_release.clear()
            agy._probe = held_ag_probe
            t_ag2 = threading.Thread(target=lambda: agy.login_state(fresh=True))
            t_ag2.start()
            ag_entered.wait(2)
            agy.TOKEN_FILE.unlink()
            ag_release.set()
            t_ag2.join(2)
            check("7a. Antigravity out-of-band sign-out during held probe discards stale answer",
                  agy._login_cache is None, agy._login_cache)
        finally:
            agy._probe = saved_ag_probe

        # 7b. OpenCode: invalidate_cache() returns immediately while _probe is held,
        #     and the held probe's stale answer is NOT stored in _login_cache.
        opencode.invalidate_cache()
        oc_entered = threading.Event()
        oc_release = threading.Event()
        saved_oc_probe = opencode._probe
        try:
            def held_oc_probe():
                oc_entered.set()
                oc_release.wait(5)
                return {
                    "source": "fireworks", "connected": True, "inconclusive": False,
                    "reason": None, "account": "Fireworks", "plan": "Fireworks",
                    "expires_at": None, "days_left": None, "backends": [],
                    "opencode_providers": ["fireworks-ai"],
                    "models": [{"id": "fireworks-ai/stale", "name": "Stale"}],
                    "default_model": "fireworks-ai/stale",
                }

            opencode._probe = held_oc_probe
            t_oc = threading.Thread(target=lambda: opencode.login_state(fresh=True))
            t_oc.start()
            check("7b. OpenCode held probe started", oc_entered.wait(2))
            t0 = time.monotonic()
            opencode.invalidate_cache()
            inv_oc_dt = time.monotonic() - t0
            check("7b. opencode.invalidate_cache() returns at once while probe is held",
                  inv_oc_dt < 0.1, inv_oc_dt)
            oc_release.set()
            t_oc.join(2)
            check("7b. OpenCode held probe's stale answer is NOT kept in cache",
                  opencode._login_cache is None, opencode._login_cache)

            # Next read probes fresh and sees the new state.
            opencode._probe = lambda: {
                "source": "none", "connected": False, "inconclusive": False,
                "reason": "Add a Fireworks API key or connect OpenCode Go",
                "account": None, "plan": None, "expires_at": None, "days_left": None,
                "backends": [], "opencode_providers": [], "models": [], "default_model": None,
            }
            oc_after = opencode.login_state()
            check("7b. OpenCode next read after invalidation gets fresh state",
                  oc_after["connected"] is False and oc_after["models"] == [], oc_after)
        finally:
            opencode._probe = saved_oc_probe

    finally:
        (
            agy.AGY, agy.TOKEN_FILE, agy.ACCOUNT_FILE, agy.MODELS_FILE,
            agy._login_cache, agy.subprocess.run, agy.LOGIN_INCONCLUSIVE_CACHE_S,
            agy.LOGIN_CACHE_S,
            cfg.CREDENTIALS_PATH, cfg.login_source,
            codex.AUTH_PATH,
            opencode.OPENCODE, opencode.GO_AUTH_FILE, opencode.MODELS_FILE,
            opencode._login_cache, opencode._http_json,
        ) = saved
        (keys.keys_dir() / "fireworks.env").unlink(missing_ok=True)
        _clear_fireworks_key()


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="loam-agy-login-timeout-"))
    try:
        run_tests(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if _OWN_SCRATCH is not None:
            shutil.rmtree(_OWN_SCRATCH, ignore_errors=True)
    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
