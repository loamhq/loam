#!/usr/bin/env python3
"""Verify pre-run identity check refusals and probe errors across all four providers.

Checks that:
- Wrong-verdict refusals (NO NO, NO YES, YES YES) are classified as
  ``identity_check`` everywhere (wake log, attention notice, lane notice,
  failure log, Activity, loam-check, report diagnostics), never as
  ``provider_error`` ("<provider> couldn't answer").
- Probe model and requested task model are kept strictly separate:
  ``identity_probe_model`` is always recorded when a probe ran,
  ``requested_model`` + ``task_ran: false`` mark the task as not run,
  ``model`` is omitted so model-based run/usage counters never count the task
  model.
- Each wrong verdict states truthfully what the probe answered without claiming
  a cause it cannot know.
- No-probe IdentityErrors (import resolution, canary, decoy) never claim a
  probe answered.
- Real provider/network/subprocess errors during the probe remain recognized as
  network/provider/auth/limit errors and are attributed to the probe model,
  never the task model.
- Existing guarantees (exit 5, no retry on wrong verdict, proceeding after
  ProbeMisbehaved, AccountRefused exit 7, reading old rows without new fields)
  stay intact.

Run: python3 tests/test_identity_refusal.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-id-refusal-"))
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "attention")
os.environ["LOAM_AUTH_REFUSALS_FILE"] = str(TMP / "auth-refusals.json")
os.environ["LOAM_LANE_NOTICE_LOGS"] = str(TMP / "logs")
os.environ["LOAM_LANE_NOTICE_STATE"] = str(TMP / "lane-notice")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_activity as activity  # noqa: E402
import loam_antigravity_wake as aw  # noqa: E402
import loam_attention as attention  # noqa: E402
import loam_check as check_mod  # noqa: E402
import loam_codex_wake as cw  # noqa: E402
import loam_failures as failures  # noqa: E402
import loam_identity as li  # noqa: E402
import loam_inbox as inbox  # noqa: E402
import loam_lane_notice as lane_notice  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_opencode_wake as ow  # noqa: E402
import loam_report_diagnostics as diagnostics  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail="") -> None:
    global fails
    if not cond:
        fails += 1
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond and detail != "":
        print(f"      detail: {detail!r}")


def load_script(name: str, rel_path: str):
    loader = importlib.machinery.SourceFileLoader(name, str(AGENTS / rel_path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CANARY = "She keeps the workshop tidy before the morning bell rings."
DECOY = "She watches the harbor fog lift over the breakwater every dawn."

VERDICT_EXPECTATIONS = {
    "NO NO": ("'NO NO'", "no to this agent's phrase", "no to a sibling's phrase"),
    "NO YES": ("'NO YES'", "no to this agent's phrase", "yes to a sibling's phrase"),
    "YES YES": ("'YES YES'", "yes to this agent's phrase", "yes to a sibling's phrase"),
}


class _ClaudeDone:
    def __init__(self, stdout: str, stderr: str = "", returncode: int = 0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


def build_fixture(root: Path) -> tuple[Path, Path, Path]:
    labs = root / "ai-labs"
    vault = root / "vault"
    ws = labs / "ada"
    sib = labs / "iris"
    (ws / "crons").mkdir(parents=True, exist_ok=True)
    sib.mkdir(parents=True, exist_ok=True)
    (vault / inbox.FAILURE_LOG).parent.mkdir(parents=True, exist_ok=True)
    (ws / "soul.md").write_text(f"# Ada\n\n{CANARY}\n", encoding="utf-8")
    (sib / "soul.md").write_text(f"# Iris\n\n{DECOY}\n", encoding="utf-8")
    (ws / "CLAUDE.md").write_text("@soul.md\n", encoding="utf-8")
    (ws / "agent.json").write_text(
        json.dumps({"name": "ada", "workspace": str(ws), "vault": str(vault)}),
        encoding="utf-8",
    )
    (ws / "crons" / "thinking-proof.md").write_text(
        "---\nschedule: daily at 04:15 PT\nenabled: true\n---\n\nCheck thinking.\n",
        encoding="utf-8",
    )
    (ws / "crons" / "reflection.md").write_text(
        "---\nschedule: daily at 03:00 PT\nenabled: true\n---\n\nReflect.\n",
        encoding="utf-8",
    )
    return labs, vault, ws


def clear_state(root: Path, vault: Path) -> None:
    attention.done(attention.pending())
    (root / "attention" / "seen.json").unlink(missing_ok=True)
    Path(os.environ["LOAM_AUTH_REFUSALS_FILE"]).unlink(missing_ok=True)
    flog = vault / inbox.FAILURE_LOG
    if flog.exists():
        flog.unlink()
    wlog = root / "logs" / "wake-ada.jsonl"
    if wlog.exists():
        wlog.unlink()
    activity.WAKE_LOG_INDEX.cache.clear()


def run_provider_case(
    wake,
    ws: Path,
    vault: Path,
    provider: str,
    task_model: str,
    probe_model_stub,
    probe_action,
    *,
    cron: str | None = "thinking-proof",
    ts: str = "2026-12-24T12:15:01Z",
    effort: str | None = "low",
    login_refusal_msg: str | None = None,
    task_outcome=None,
    stored_usage_stub=...,
) -> tuple[int, int, int]:
    """Drive the real bin/wake gate for ``provider``.

    Returns ``(rc, probe_calls, task_calls)``.
    ``probe_action`` is either a string reply or a callable raising/returning.
    """
    wake.LANE_PROVIDER = provider
    wake.LANE_MODEL = task_model
    wake.LANE_EFFORT = effort
    probe_calls = 0
    task_calls = 0

    def do_probe():
        nonlocal probe_calls
        probe_calls += 1
        if callable(probe_action):
            return probe_action()
        return probe_action

    real_probe_model = li.probe_model
    real_cw = (cw.login_refusal, cw.ask, cw.run)
    real_aw = (aw.login_refusal, aw.ask, aw.run)
    real_ow = (ow.login_refusal, ow.ask, ow.run, opencode.default_model)
    real_wake_sub = wake.subprocess.run
    real_li_sub = li.subprocess.run
    real_claude_run = li.claude_stop.run_claude
    real_stored_usage = failures.stored_provider_usage

    try:
        if probe_model_stub is not ...:
            li.probe_model = lambda _p, _m=probe_model_stub: _m
        if stored_usage_stub is not ...:
            failures.stored_provider_usage = (
                stored_usage_stub
                if callable(stored_usage_stub)
                else (lambda _p, _u=stored_usage_stub: _u)
            )

        if provider == "codex":
            cw.login_refusal = lambda _m=login_refusal_msg: _m
            cw.ask = lambda project, instr, model, prompt, env=None: do_probe()
            def fake_codex_run(*a, **kw):
                nonlocal task_calls
                task_calls += 1
                if callable(task_outcome):
                    return task_outcome()
                if task_outcome is not None:
                    return task_outcome
                return cw.Outcome(ok=True, reply="done", thread_id="th-1", model=task_model, turns=1)
            cw.run = fake_codex_run
        elif provider == "antigravity":
            aw.login_refusal = lambda _m=login_refusal_msg: _m
            aw.ask = lambda project, model, prompt, env=None: do_probe()
            def fake_agy_run(*a, **kw):
                nonlocal task_calls
                task_calls += 1
                if callable(task_outcome):
                    return task_outcome()
                if task_outcome is not None:
                    return task_outcome
                return aw.Outcome(ok=True, reply="done", conversation_id="conv-1", model=task_model, turns=1)
            aw.run = fake_agy_run
        elif provider == "opencode":
            ow.login_refusal = lambda _m=login_refusal_msg: _m
            if probe_model_stub is not ...:
                opencode.default_model = lambda _m=probe_model_stub: _m
            ow.ask = lambda project, model, prompt, env=None: do_probe()
            def fake_oc_run(*a, **kw):
                nonlocal task_calls
                task_calls += 1
                if callable(task_outcome):
                    return task_outcome()
                if task_outcome is not None:
                    return task_outcome
                return ow.Outcome(ok=True, reply="done", thread_id="ses-1", model=task_model, turns=1)
            ow.run = fake_oc_run
        elif provider == "claude-code":
            def fake_run_claude(argv, **kwargs):
                nonlocal task_calls
                if "--output-format" in argv:
                    task_calls += 1
                    if callable(task_outcome):
                        return task_outcome()
                    if task_outcome is not None:
                        return task_outcome
                    return _ClaudeDone(json.dumps({"subtype": "success", "result": "ok", "num_turns": 1}))
                ans = do_probe()
                return _ClaudeDone(ans)
            li.claude_stop.run_claude = fake_run_claude
            wake.claude_stop.run_claude = fake_run_claude

        rc = wake.run(ws, "ada", vault, ts, cron=cron)
        return rc, probe_calls, task_calls
    finally:
        li.probe_model = real_probe_model
        cw.login_refusal, cw.ask, cw.run = real_cw
        aw.login_refusal, aw.ask, aw.run = real_aw
        ow.login_refusal, ow.ask, ow.run, opencode.default_model = real_ow
        wake.subprocess.run = real_wake_sub
        li.subprocess.run = real_li_sub
        li.claude_stop.run_claude = real_claude_run
        wake.claude_stop.run_claude = real_claude_run
        failures.stored_provider_usage = real_stored_usage


def main() -> int:
    real_ai_labs = li.AI_LABS
    real_act_logs = activity.WAKE_LOGS
    real_act_flog = activity.FAILURE_LOG
    real_diag_logs = diagnostics.lc.LOGS
    real_check_logs = check_mod.lc.LOGS
    real_check_ws = check_mod.lc.WORKSPACES
    usage_by_lane = load_script("usage_by_lane_test", "bin/usage-by-lane")

    try:
        labs, vault, ws = build_fixture(TMP)
        li.AI_LABS = labs
        wake = load_script("wake_id_refusal_test", "bin/wake")
        wake.LOG_DIR = TMP / "logs"
        wake.STATE_DIR = TMP / "state" / "wake"
        activity.WAKE_LOGS = TMP / "logs"
        activity.FAILURE_LOG = vault / inbox.FAILURE_LOG
        diagnostics.lc.LOGS = TMP / "logs"
        check_mod.lc.LOGS = TMP / "logs"
        check_mod.lc.WORKSPACES = labs

        # ------------------------------------------------------------------
        # 1. All four providers x all three wrong verdicts (NO NO, NO YES, YES YES)
        #    with distinct probe and task models.
        # ------------------------------------------------------------------
        provider_cases = [
            ("claude-code", "opus", "sonnet", "Claude"),
            ("codex", "gpt-6.2-sol", "gpt-5.4-mini", "ChatGPT"),
            ("antigravity", "gemini-4-pro", "gemini-4-flash-low", "Gemini"),
            ("opencode",
             "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
             "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
             "OpenCode"),
        ]

        now_dt = datetime.now(timezone.utc)
        recent_ts = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        for provider, probe_m, task_m, prov_display in provider_cases:
            for verdict, expected_bits in VERDICT_EXPECTATIONS.items():
                clear_state(TMP, vault)
                rc, p_calls, t_calls = run_provider_case(
                    wake, ws, vault, provider, task_m, probe_m, verdict,
                    cron="thinking-proof", ts=recent_ts,
                )
                row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
                att_facts = [r["fact"] for r in attention.pending()]
                att_text = att_facts[-1] if att_facts else ""
                flog_text = (vault / inbox.FAILURE_LOG).read_text(encoding="utf-8")
                ln_text = lane_notice.line("ada", [("cron:thinking-proof", row)], logs=wake.LOG_DIR)

                fire = activity._fire_item({
                    "id": f"fire-{provider}-{verdict}",
                    "ts": recent_ts,
                    "agent": "ada",
                    "record": "thinking-proof",
                    "outcome": "failed",
                    "lane": "cron:thinking-proof",
                    "started": recent_ts,
                    "finished": recent_ts,
                    "stage": "exit 5",
                })

                prev_wake_env = os.environ.get("LOAM_WAKE")
                os.environ["LOAM_WAKE"] = "cron:thinking-proof"
                try:
                    diag_out = diagnostics.errors("cron", "ada", "", now_dt)
                finally:
                    if prev_wake_env is None:
                        os.environ.pop("LOAM_WAKE", None)
                    else:
                        os.environ["LOAM_WAKE"] = prev_wake_env

                tag = f"{provider} {verdict}"
                check(f"{tag}: exits 5, probes once, never launches task",
                      rc == 5 and p_calls == 1 and t_calls == 0,
                      (rc, p_calls, t_calls))
                check(f"{tag}: row separates probe model and unrun requested task model",
                      row.get("ok") is False
                      and row.get("stage") == "identity"
                      and row.get("task_ran") is False
                      and row.get("requested_model") == task_m
                      and "model" not in row
                      and "effort" not in row
                      and row.get("identity_probe_asked") is True
                      and row.get("identity_probe_model") == probe_m
                      and row.get("identity_verdict") == verdict,
                      row)
                fail = row.get("failure") or {}
                check(f"{tag}: failure kind is identity_check with plain summary, never '<provider> couldn't answer'",
                      fail.get("kind") == "identity_check"
                      and fail.get("owner_action_needed") is False
                      and "couldn't answer" not in (fail.get("summary") or "").lower()
                      and "identity check" in (fail.get("summary") or "").lower()
                      and "did not run" in (fail.get("summary") or "").lower()
                      and fail.get("model") == probe_m,
                      fail)
                err_low = (row.get("error") or "").lower()
                check(f"{tag}: truthful per-verdict wording, never claims soul.md not in context",
                      "soul.md content is not in the composed context" not in err_low
                      and all(b.lower() in err_low for b in expected_bits)
                      and "task did not run" in err_low
                      and probe_m in (row.get("error") or "")
                      and task_m in (row.get("error") or ""),
                      row.get("error"))
                check(f"{tag}: attention notice names identity check, task did not run, never '{prov_display} couldn't answer'",
                      bool(att_text)
                      and "couldn't answer" not in att_text.lower()
                      and "identity check" in att_text.lower()
                      and "did not run" in att_text.lower()
                      and verdict in att_text
                      and probe_m in att_text
                      and "soul.md content is not in the composed context" not in att_text.lower(),
                      att_text)
                check(f"{tag}: failure log names identity check, probe/task models, truthful verdict",
                      "identity check" in flog_text.lower()
                      and "task did not run" in flog_text.lower()
                      and probe_m in flog_text
                      and task_m in flog_text
                      and verdict in flog_text
                      and "soul.md content is not in the composed context" not in flog_text.lower(),
                      flog_text)
                check(f"{tag}: lane notice says stopped before running with truthful verdict",
                      "stopped before running" in ln_text
                      and "did not run to the end" not in ln_text
                      and verdict in ln_text,
                      ln_text)
                check(f"{tag}: Activity fire exposes plain identity_check why and separated model fields",
                      (fire.get("failure") or {}).get("kind") == "identity_check"
                      and "couldn't answer" not in (fire.get("why") or "").lower()
                      and "identity check" in (fire.get("why") or "").lower()
                      and "did not run" in (fire.get("why") or "").lower()
                      and ((fire.get("produced") or {}).get("line") or {}).get("task_ran") is False
                      and ((fire.get("produced") or {}).get("line") or {}).get("identity_probe_model") == probe_m
                      and ((fire.get("produced") or {}).get("line") or {}).get("requested_model") == task_m,
                      fire)
                check(f"{tag}: report diagnostics uses closed enums for identity_check + verdict + task not run",
                      f"identity (identity_check, verdict {verdict}, task not run)" in diag_out
                      and probe_m not in diag_out
                      and task_m not in diag_out,
                      diag_out)
                check(f"{tag}: usage-by-lane does not count refused identity row as a launched run",
                      usage_by_lane.launched(row) is False
                      and usage_by_lane.tally(wake.LOG_DIR, 7, now_dt) == {},
                      usage_by_lane.tally(wake.LOG_DIR, 7, now_dt))

        # ------------------------------------------------------------------
        # 2. Probe model always present even when probe_model == task_model
        #    AND on Codex / Antigravity when probe_model() returns None (provider default).
        # ------------------------------------------------------------------
        for provider, probe_m, task_m, expected_probe_field in (
            ("claude-code", "opus", "opus", "opus"),
            ("opencode", "fireworks-ai/kimi", "fireworks-ai/kimi", "fireworks-ai/kimi"),
            ("codex", None, "gpt-5.4-mini", "provider default"),
            ("antigravity", None, "gemini-4-flash-low", "provider default"),
        ):
            clear_state(TMP, vault)
            rc, p_calls, t_calls = run_provider_case(
                wake, ws, vault, provider, task_m, probe_m, "NO NO",
                cron="thinking-proof", ts=recent_ts,
            )
            row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
            check(f"{provider}: identity_probe_model always present on refusal ({expected_probe_field!r})",
                  rc == 5 and t_calls == 0
                  and row.get("identity_probe_model") == expected_probe_field
                  and row.get("requested_model") == task_m
                  and row.get("task_ran") is False
                  and "model" not in row,
                  row)

        # ------------------------------------------------------------------
        # 3. No-probe IdentityError (import resolution / canary / decoy)
        #    Never claims a probe answered; never names a probe model.
        # ------------------------------------------------------------------
        clear_state(TMP, vault)
        saved_soul = (ws / "soul.md").read_text(encoding="utf-8")
        try:
            # Make soul.md have no eligible unique sentence so pick_canary raises IdentityError.
            (ws / "soul.md").write_text("# Ada\n\nToo short.\n", encoding="utf-8")
            rc, p_calls, t_calls = run_provider_case(
                wake, ws, vault, "opencode",
                "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
                "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
                "YES NO",
                cron="thinking-proof", ts=recent_ts,
            )
        finally:
            (ws / "soul.md").write_text(saved_soul, encoding="utf-8")
        row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        att_text = attention.pending()[-1]["fact"]
        flog_text = (vault / inbox.FAILURE_LOG).read_text(encoding="utf-8")
        prev_wake_env = os.environ.get("LOAM_WAKE")
        os.environ["LOAM_WAKE"] = "cron:thinking-proof"
        try:
            diag_no_probe = diagnostics.errors("cron", "ada", "", now_dt)
        finally:
            if prev_wake_env is None:
                os.environ.pop("LOAM_WAKE", None)
            else:
                os.environ["LOAM_WAKE"] = prev_wake_env
        check("no-probe IdentityError: exits 5, neither probe nor task called",
              rc == 5 and p_calls == 0 and t_calls == 0,
              (rc, p_calls, t_calls))
        check("no-probe IdentityError: no probe model recorded, kind=identity_check, truthful wording",
              row.get("stage") == "identity"
              and row.get("task_ran") is False
              and row.get("identity_probe_asked") is False
              and "identity_probe_model" not in row
              and "identity_verdict" not in row
              and "model" not in row
              and row.get("requested_model") == "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash"
              and (row.get("failure") or {}).get("kind") == "identity_check"
              and (row.get("failure") or {}).get("provider") is None
              and (row.get("failure") or {}).get("model") is None
              and "no probe was asked" in (row.get("error") or "").lower()
              and "probe answered" not in (row.get("error") or "").lower(),
              row)
        check("no-probe IdentityError: attention + failure log + diagnostics truthful",
              "couldn't answer" not in att_text.lower()
              and "no probe was asked" in att_text.lower()
              and "probe answered" not in att_text.lower()
              and "before probing" in flog_text.lower()
              and "identity (identity_check, no probe, task not run)" in diag_no_probe,
              (att_text, flog_text, diag_no_probe))

        # ------------------------------------------------------------------
        # 4. Real provider / network / subprocess errors during the probe
        #    Recognized as network / provider_error, attributed to probe model
        #    (and probe backend!), NEVER the task model.
        # ------------------------------------------------------------------
        probe_err_cases = [
            ("claude-code", "opus", "sonnet",
             lambda: (_ for _ in ()).throw(
                 subprocess.CalledProcessError(1, ["claude"], stderr="HTTP 503 Service Unavailable")
             ),
             "network", "Lost the connection", None),
            ("codex", "gpt-6.2-sol", "gpt-5.4-mini",
             lambda: (_ for _ in ()).throw(cw.CodexWakeError("connection reset by peer")),
             "network", "Lost the connection", None),
            ("antigravity", "gemini-4-pro", "gemini-4-flash-low",
             lambda: (_ for _ in ()).throw(aw.AntigravityWakeError("HTTP 502 Bad Gateway")),
             "network", "Lost the connection", None),
            # Cross-backend OpenCode: probe is opencode-go, task is fireworks-ai!
            ("opencode",
             "opencode-go/glm-5",
             "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
             lambda: (_ for _ in ()).throw(ow.OpenCodeWakeError("opencode serve exited with status 1")),
             "provider_error", "OpenCode couldn't answer", "opencode-go"),
        ]
        for provider, probe_m, task_m, err_fn, want_kind, want_summary, want_backend in probe_err_cases:
            clear_state(TMP, vault)
            rc, p_calls, t_calls = run_provider_case(
                wake, ws, vault, provider, task_m, probe_m, err_fn,
                cron="thinking-proof", ts=recent_ts,
            )
            row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
            fail = row.get("failure") or {}
            att_text = attention.pending()[-1]["fact"]
            prev_wake_env = os.environ.get("LOAM_WAKE")
            os.environ["LOAM_WAKE"] = "cron:thinking-proof"
            try:
                diag_err = diagnostics.errors("cron", "ada", "", now_dt)
            finally:
                if prev_wake_env is None:
                    os.environ.pop("LOAM_WAKE", None)
                else:
                    os.environ["LOAM_WAKE"] = prev_wake_env
            check(f"probe error ({provider}): exits 5, task never runs, recognized as {want_kind} on probe model",
                  rc == 5 and p_calls == 1 and t_calls == 0
                  and row.get("stage") == "identity"
                  and row.get("task_ran") is False
                  and row.get("identity_probe_asked") is True
                  and row.get("identity_probe_model") == probe_m
                  and row.get("requested_model") == task_m
                  and "model" not in row
                  and "identity_verdict" not in row
                  and fail.get("kind") == want_kind
                  and fail.get("summary") == want_summary
                  and fail.get("model") == probe_m
                  and (want_backend is None or fail.get("backend") == want_backend)
                  and "probe answered" not in att_text.lower()
                  and probe_m in att_text
                  and f"identity ({want_kind}, task not run)" in diag_err,
                  (row, att_text, diag_err))

        # ------------------------------------------------------------------
        # 5. loam_check.reflections surfaces plain summary for failed reflection
        # ------------------------------------------------------------------
        clear_state(TMP, vault)
        old_ts = "2026-12-24T12:15:01Z"
        os.utime(ws / "crons" / "reflection.md", (1_700_000_000, 1_700_000_000))
        run_provider_case(
            wake, ws, vault, "opencode",
            "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
            "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
            "YES YES",
            cron=None, ts=old_ts,
        )
        refl_facts = check_mod.reflections(now_dt.timestamp() + 30 * 3600, ["ada"])
        check("loam_check.reflections uses plain identity_check summary",
              len(refl_facts) == 1
              and refl_facts[0]["ok"] is False
              and "identity check" in refl_facts[0]["says"].lower()
              and "couldn't answer" not in refl_facts[0]["says"].lower(),
              refl_facts)

        # ------------------------------------------------------------------
        # 6. Backward compatibility: old stage="identity" rows without new fields
        # ------------------------------------------------------------------
        clear_state(TMP, vault)
        old_row = {
            "ts": recent_ts,
            "ok": False,
            "stage": "identity",
            "lane": "cron:thinking-proof",
            "provider": "claude-code",
            "model": "sonnet",
            "error": "soul.md content is not in the composed context (expected 'YES NO' for real/decoy, got 'NO NO')",
        }
        (wake.LOG_DIR / "wake-ada.jsonl").write_text(json.dumps(old_row) + "\n", encoding="utf-8")
        activity.WAKE_LOG_INDEX.cache.clear()
        old_classified = wake._classify_wake_failure(dict(old_row))
        old_fire = activity._fire_item({
            "id": "fire-old", "ts": recent_ts, "agent": "ada", "record": "thinking-proof",
            "outcome": "failed", "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 5",
        })
        old_ln = lane_notice.line("ada", [("cron:thinking-proof", old_row)], logs=wake.LOG_DIR)
        prev_wake_env = os.environ.get("LOAM_WAKE")
        os.environ["LOAM_WAKE"] = "cron:thinking-proof"
        try:
            old_diag = diagnostics.errors("cron", "ada", "", now_dt)
        finally:
            if prev_wake_env is None:
                os.environ.pop("LOAM_WAKE", None)
            else:
                os.environ["LOAM_WAKE"] = prev_wake_env
        check("old row without new fields still reads cleanly across classifier, Activity, lane notice, diagnostics",
              old_classified.get("kind") == "identity_check"
              and "couldn't answer" not in (old_classified.get("summary") or "").lower()
              and "identity check" in (old_fire.get("why") or "").lower()
              and "stopped before running" in old_ln
              and "identity" in old_diag
              and usage_by_lane.launched(old_row) is False,
              (old_classified, old_fire, old_ln, old_diag))

        # ------------------------------------------------------------------
        # 7. Unchanged guarantees: ProbeMisbehaved proceeds; AccountRefused exits 7
        # ------------------------------------------------------------------
        clear_state(TMP, vault)
        rc_mis, p_mis, t_mis = run_provider_case(
            wake, ws, vault, "opencode",
            "fireworks-ai/accounts/fireworks/models/deepseek-v4p1-flash",
            "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro",
            "I checked your files and everything looks good.",
            cron="thinking-proof", ts=recent_ts,
        )
        check("ProbeMisbehaved still retries once and proceeds to run the task (exit 0)",
              rc_mis == 0 and p_mis == 2 and t_mis == 1,
              (rc_mis, p_mis, t_mis))

        clear_state(TMP, vault)
        rc_acc, p_acc, t_acc = run_provider_case(
            wake, ws, vault, "claude-code", "sonnet", "opus",
            "You've hit your monthly spend limit.",
            cron="thinking-proof", ts=recent_ts, effort="low",
        )
        acc_row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        acc_fail = acc_row.get("failure") or {}
        acc_ln = lane_notice.line("ada", [("cron:thinking-proof", acc_row)], logs=wake.LOG_DIR)
        acc_fire = activity._fire_item({
            "id": "fire-claude-acc-id", "ts": recent_ts, "agent": "ada",
            "record": "thinking-proof", "outcome": "failed",
            "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 7",
        })
        check("AccountRefused during identity probe (Claude): exits 7, attributes to probe model opus, task not run",
              rc_acc == 7 and p_acc == 1 and t_acc == 0
              and acc_row.get("stage") == "account_refused"
              and acc_row.get("refused_at") == "identity"
              and acc_row.get("task_ran") is False
              and acc_row.get("requested_model") == "sonnet"
              and acc_row.get("requested_effort") == "low"
              and "model" not in acc_row
              and "effort" not in acc_row
              and acc_row.get("identity_probe_asked") is True
              and acc_row.get("identity_probe_model") == "opus"
              and acc_fail.get("kind") == "limit"
              and acc_fail.get("model") == "opus"
              and "stopped before running" in acc_ln
              and "did not run to the end" not in acc_ln
              and acc_fail.get("summary", "") in acc_ln
              and (acc_fire.get("why") or "").startswith(acc_fail.get("summary", ""))
              and "task did not run" in (acc_fire.get("why") or "").lower()
              and (acc_fire.get("failure") or {}).get("kind") == "limit"
              and usage_by_lane.launched(acc_row) is False,
              (rc_acc, p_acc, t_acc, acc_row, acc_ln, acc_fire))

        # Provider-default probe (Codex, probe_m=None) + effort=None ->
        # identity_probe_model="provider default", requested_effort omitted,
        # classified with model=None (never the task model).
        clear_state(TMP, vault)
        rc_cx, p_cx, t_cx = run_provider_case(
            wake, ws, vault, "codex", "gpt-5.4-mini", None,
            "You've hit your usage limit",
            cron="thinking-proof", ts=recent_ts, effort=None,
        )
        cx_row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        cx_fail = cx_row.get("failure") or {}
        check("AccountRefused during identity probe (Codex provider default, effort=None): never blames task model",
              rc_cx == 7 and p_cx == 1 and t_cx == 0
              and cx_row.get("stage") == "account_refused"
              and cx_row.get("refused_at") == "identity"
              and cx_row.get("task_ran") is False
              and cx_row.get("requested_model") == "gpt-5.4-mini"
              and "requested_effort" not in cx_row
              and "model" not in cx_row and "effort" not in cx_row
              and cx_row.get("identity_probe_asked") is True
              and cx_row.get("identity_probe_model") == "provider default"
              and cx_fail.get("kind") == "limit"
              and "model" not in cx_fail,
              (rc_cx, p_cx, t_cx, cx_row))

        # ------------------------------------------------------------------
        # 8. OpenCode cross-backend account refusals during identity probe:
        #    both directions (Fireworks probe + Go task, Go probe + Fireworks task),
        #    covering credit wording, reset time, and Settings target.
        # ------------------------------------------------------------------
        future_reset_dt = now_dt + timedelta(hours=2)
        future_reset_iso = future_reset_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        go_exhausted_usage = {
            "provider": "opencode",
            "five_hour": {
                "utilization": 1.0,
                "resets_at": future_reset_iso,
                "resets_at_epoch": future_reset_dt.timestamp(),
            },
        }
        fw_model = "fireworks-ai/accounts/fireworks/models/kimi-k3p1-pro"
        go_model = "opencode-go/glm-5"

        # 8a. Fireworks probe + OpenCode Go task: credit exhaustion -> Fireworks wording, NO Go reset time.
        clear_state(TMP, vault)
        rc, p_calls, t_calls = run_provider_case(
            wake, ws, vault, "opencode", go_model, fw_model,
            "402 Payment Required: credit balance is too low",
            cron="thinking-proof", ts=recent_ts, effort="low",
            stored_usage_stub=go_exhausted_usage,
        )
        row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        fail = row.get("failure") or {}
        ln_text = lane_notice.line("ada", [("cron:thinking-proof", row)], logs=wake.LOG_DIR)
        fire = activity._fire_item({
            "id": "fire-oc-fw-probe-credit", "ts": recent_ts, "agent": "ada",
            "record": "thinking-proof", "outcome": "failed",
            "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 7",
        })
        prev_wake_env = os.environ.get("LOAM_WAKE")
        os.environ["LOAM_WAKE"] = "cron:thinking-proof"
        try:
            diag_fw = diagnostics.errors("cron", "ada", "", now_dt)
        finally:
            if prev_wake_env is None:
                os.environ.pop("LOAM_WAKE", None)
            else:
                os.environ["LOAM_WAKE"] = prev_wake_env
        check("OpenCode Fireworks probe + Go task (credit): exits 7, Fireworks backend + credit wording, no Go reset time",
              rc == 7 and p_calls == 1 and t_calls == 0
              and row.get("stage") == "account_refused"
              and row.get("refused_at") == "identity"
              and row.get("task_ran") is False
              and row.get("requested_model") == go_model
              and row.get("requested_effort") == "low"
              and "model" not in row and "effort" not in row
              and row.get("identity_probe_asked") is True
              and row.get("identity_probe_model") == fw_model
              and fail.get("kind") == "limit"
              and fail.get("backend") == "fireworks"
              and fail.get("model") == fw_model
              and fail.get("summary") == "You're out of credit on Fireworks AI"
              and "resets_at" not in fail
              and fail.get("owner_action_needed") is True
              and "stopped before running" in ln_text
              and "did not run to the end" not in ln_text
              and "You're out of credit on Fireworks AI" in ln_text
              and (fire.get("why") or "").startswith("You're out of credit on Fireworks AI")
              and "task did not run" in (fire.get("why") or "").lower()
              and (fire.get("failure") or {}).get("backend") == "fireworks"
              and ((fire.get("produced") or {}).get("line") or {}).get("task_ran") is False
              and ((fire.get("produced") or {}).get("line") or {}).get("refused_at") == "identity"
              and ((fire.get("produced") or {}).get("line") or {}).get("identity_probe_model") == fw_model
              and "account_refused (identity, limit, task not run)" in diag_fw
              and fw_model not in diag_fw and go_model not in diag_fw
              and usage_by_lane.launched(row) is False,
              (rc, row, ln_text, fire, diag_fw))

        # 8b. Fireworks probe + OpenCode Go task: invalid key -> Fireworks Settings target + auth_refusals store.
        clear_state(TMP, vault)
        rc, p_calls, t_calls = run_provider_case(
            wake, ws, vault, "opencode", go_model, fw_model,
            "401 Unauthorized: invalid api key",
            cron="thinking-proof", ts=recent_ts, effort="low",
        )
        row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        fail = row.get("failure") or {}
        ln_text = lane_notice.line("ada", [("cron:thinking-proof", row)], logs=wake.LOG_DIR)
        fire = activity._fire_item({
            "id": "fire-oc-fw-probe-auth", "ts": recent_ts, "agent": "ada",
            "record": "thinking-proof", "outcome": "failed",
            "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 7",
        })
        check("OpenCode Fireworks probe + Go task (signin): Fireworks Settings target + auth refusal stored",
              rc == 7 and p_calls == 1 and t_calls == 0
              and row.get("stage") == "account_refused"
              and row.get("refused_at") == "identity"
              and row.get("task_ran") is False
              and row.get("requested_model") == go_model
              and "model" not in row
              and row.get("identity_probe_asked") is True
              and row.get("identity_probe_model") == fw_model
              and fail.get("kind") == "signin"
              and fail.get("backend") == "fireworks"
              and fail.get("model") == fw_model
              and fail.get("summary") == "OpenCode needs a valid key"
              and fail.get("button") == "check_key"
              and fail.get("button_target") == {"page": "api-key", "provider": "fireworks"}
              and "opencode" in failures.active_auth_refusals()
              and "stopped before running" in ln_text
              and "OpenCode needs a valid key" in ln_text
              and (fire.get("why") or "").startswith("OpenCode needs a valid key")
              and "task did not run" in (fire.get("why") or "").lower()
              and (fire.get("failure") or {}).get("button_target") == {"page": "api-key", "provider": "fireworks"},
              (rc, row, ln_text, fire, failures.active_auth_refusals()))

        # 8c. OpenCode Go probe + Fireworks task: usage limit -> opencode-go backend + Go reset time kept.
        clear_state(TMP, vault)
        rc, p_calls, t_calls = run_provider_case(
            wake, ws, vault, "opencode", fw_model, go_model,
            "You've hit your usage limit",
            cron="thinking-proof", ts=recent_ts, effort="low",
            stored_usage_stub=go_exhausted_usage,
        )
        row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        fail = row.get("failure") or {}
        ln_text = lane_notice.line("ada", [("cron:thinking-proof", row)], logs=wake.LOG_DIR)
        fire = activity._fire_item({
            "id": "fire-oc-go-probe-limit", "ts": recent_ts, "agent": "ada",
            "record": "thinking-proof", "outcome": "failed",
            "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 7",
        })
        check("OpenCode Go probe + Fireworks task (limit): opencode-go backend + Go reset time kept",
              rc == 7 and p_calls == 1 and t_calls == 0
              and row.get("stage") == "account_refused"
              and row.get("refused_at") == "identity"
              and row.get("task_ran") is False
              and row.get("requested_model") == fw_model
              and row.get("requested_effort") == "low"
              and "model" not in row and "effort" not in row
              and row.get("identity_probe_asked") is True
              and row.get("identity_probe_model") == go_model
              and fail.get("kind") == "limit"
              and fail.get("backend") == "opencode-go"
              and fail.get("model") == go_model
              and fail.get("resets_at") == future_reset_iso
              and (fail.get("summary") or "").startswith("You've hit your limit until ")
              and "stopped before running" in ln_text
              and "You've hit your limit until " in ln_text
              and (fire.get("why") or "").startswith("You've hit your limit until ")
              and "task did not run" in (fire.get("why") or "").lower()
              and (fire.get("failure") or {}).get("resets_at") == future_reset_iso,
              (rc, row, ln_text, fire))

        # 8d. OpenCode Go probe + Fireworks task: auth refusal -> OpenCode provider Settings target (not Fireworks).
        clear_state(TMP, vault)
        rc, p_calls, t_calls = run_provider_case(
            wake, ws, vault, "opencode", fw_model, go_model,
            "Failed to authenticate",
            cron="thinking-proof", ts=recent_ts, effort="low",
        )
        row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        fail = row.get("failure") or {}
        check("OpenCode Go probe + Fireworks task (signin): opencode-go backend + OpenCode Settings target",
              rc == 7 and p_calls == 1 and t_calls == 0
              and row.get("stage") == "account_refused"
              and row.get("refused_at") == "identity"
              and row.get("task_ran") is False
              and row.get("requested_model") == fw_model
              and "model" not in row
              and row.get("identity_probe_asked") is True
              and row.get("identity_probe_model") == go_model
              and fail.get("kind") == "signin"
              and fail.get("backend") == "opencode-go"
              and fail.get("model") == go_model
              and fail.get("button") == "check_key"
              and fail.get("button_target") == {"page": "provider", "provider": "opencode"}
              and "opencode" in failures.active_auth_refusals(),
              (rc, row))

        # ------------------------------------------------------------------
        # 9. Login refusals before any probe (Codex, Antigravity, OpenCode):
        #    no probe asked, no probe model claimed, task not run, signin kept.
        # ------------------------------------------------------------------
        login_cases = [
            ("codex", "gpt-5.4-mini", "Codex is not signed in: no login",
             "ChatGPT needs you to sign in again", "signin",
             {"page": "provider", "provider": "codex"}),
            ("antigravity", "gemini-4-flash-low", "Gemini is not signed in: no login",
             "Gemini needs you to sign in again", "signin",
             {"page": "provider", "provider": "antigravity"}),
            ("opencode", fw_model,
             "OpenCode is not connected: Add a Fireworks API key or connect OpenCode Go",
             "OpenCode needs a valid key", "check_key",
             {"page": "provider", "provider": "opencode"}),
        ]
        for prov, task_m, login_msg, want_summary, want_btn, want_target in login_cases:
            clear_state(TMP, vault)
            rc, p_calls, t_calls = run_provider_case(
                wake, ws, vault, prov, task_m, "should-never-appear",
                "YES NO",
                cron="thinking-proof", ts=recent_ts, effort="low",
                login_refusal_msg=login_msg,
            )
            row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
            fail = row.get("failure") or {}
            ln_text = lane_notice.line("ada", [("cron:thinking-proof", row)], logs=wake.LOG_DIR)
            fire = activity._fire_item({
                "id": f"fire-login-{prov}", "ts": recent_ts, "agent": "ada",
                "record": "thinking-proof", "outcome": "failed",
                "lane": "cron:thinking-proof", "started": recent_ts,
                "finished": recent_ts, "stage": "exit 7",
            })
            prev_wake_env = os.environ.get("LOAM_WAKE")
            os.environ["LOAM_WAKE"] = "cron:thinking-proof"
            try:
                diag_login = diagnostics.errors("cron", "ada", "", now_dt)
            finally:
                if prev_wake_env is None:
                    os.environ.pop("LOAM_WAKE", None)
                else:
                    os.environ["LOAM_WAKE"] = prev_wake_env
            check(f"login_refusal ({prov}): exits 7 before probe, claims no probe model, signin + task not run",
                  rc == 7 and p_calls == 0 and t_calls == 0
                  and row.get("stage") == "account_refused"
                  and row.get("refused_at") == "identity"
                  and row.get("task_ran") is False
                  and row.get("requested_model") == task_m
                  and row.get("requested_effort") == "low"
                  and "model" not in row and "effort" not in row
                  and row.get("identity_probe_asked") is False
                  and "identity_probe_model" not in row
                  and fail.get("kind") == "signin"
                  and "model" not in fail
                  and "backend" not in fail
                  and fail.get("summary") == want_summary
                  and fail.get("button") == want_btn
                  and fail.get("button_target") == want_target
                  and fail.get("owner_action_needed") is True
                  and prov in failures.active_auth_refusals()
                  and "stopped before running" in ln_text
                  and "did not run to the end" not in ln_text
                  and want_summary in ln_text
                  and (fire.get("why") or "").startswith(want_summary)
                  and "task did not run" in (fire.get("why") or "").lower()
                  and (fire.get("failure") or {}).get("button_target") == want_target
                  and "account_refused (identity, signin, no probe, task not run)" in diag_login
                  and usage_by_lane.launched(row) is False,
                  (rc, p_calls, t_calls, row, ln_text, fire, diag_login))

        # ------------------------------------------------------------------
        # 10. Refusal at invoke: UNCHANGED (task model ran into it).
        # ------------------------------------------------------------------
        clear_state(TMP, vault)
        rc_inv, p_inv, t_inv = run_provider_case(
            wake, ws, vault, "opencode", fw_model, go_model,
            "YES NO",
            cron="thinking-proof", ts=recent_ts, effort="low",
            task_outcome=ow.Outcome(
                ok=False,
                error="402 Payment Required: credit balance is too low",
                thread_id="ses-inv-1",
                model=fw_model,
                turns=1,
            ),
            stored_usage_stub=go_exhausted_usage,
        )
        inv_row = json.loads((wake.LOG_DIR / "wake-ada.jsonl").read_text().splitlines()[-1])
        inv_fail = inv_row.get("failure") or {}
        inv_ln = lane_notice.line("ada", [("cron:thinking-proof", inv_row)], logs=wake.LOG_DIR)
        inv_fire = activity._fire_item({
            "id": "fire-oc-invoke-refused", "ts": recent_ts, "agent": "ada",
            "record": "thinking-proof", "outcome": "failed",
            "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 7",
        })
        check("AccountRefused at invoke: unchanged (task model ran, classified against task model)",
              rc_inv == 7 and p_inv == 1 and t_inv == 1
              and inv_row.get("stage") == "account_refused"
              and inv_row.get("refused_at") == "invoke"
              and "task_ran" not in inv_row
              and "requested_model" not in inv_row
              and "identity_probe_asked" not in inv_row
              and "identity_probe_model" not in inv_row
              and inv_row.get("model") == fw_model
              and inv_row.get("effort") == "low"
              and inv_fail.get("kind") == "limit"
              and inv_fail.get("backend") == "fireworks"
              and inv_fail.get("model") == fw_model
              and inv_fail.get("summary") == "You're out of credit on Fireworks AI"
              and "did not run to the end" in inv_ln
              and "stopped before running" not in inv_ln
              and inv_fire.get("why") == "You're out of credit on Fireworks AI"
              and usage_by_lane.launched(inv_row) is True,
              (rc_inv, p_inv, t_inv, inv_row, inv_ln, inv_fire))

        # ------------------------------------------------------------------
        # 11. Old account_refused (identity) row without new fields + readers
        #     cope with model absent on new account_refused rows.
        # ------------------------------------------------------------------
        clear_state(TMP, vault)
        old_acc_row = {
            "ts": recent_ts,
            "ok": False,
            "stage": "account_refused",
            "refused_at": "identity",
            "lane": "cron:thinking-proof",
            "provider": "claude-code",
            "model": "sonnet",
            "error": "You've hit your monthly spend limit.",
        }
        (wake.LOG_DIR / "wake-ada.jsonl").write_text(
            json.dumps(old_acc_row) + "\n", encoding="utf-8",
        )
        activity.WAKE_LOG_INDEX.cache.clear()
        old_acc_classified = wake._classify_wake_failure(dict(old_acc_row))
        old_acc_ln = lane_notice.line("ada", [("cron:thinking-proof", old_acc_row)], logs=wake.LOG_DIR)
        old_acc_fire = activity._fire_item({
            "id": "fire-old-acc", "ts": recent_ts, "agent": "ada",
            "record": "thinking-proof", "outcome": "failed",
            "lane": "cron:thinking-proof", "started": recent_ts,
            "finished": recent_ts, "stage": "exit 7",
        })
        check("old account_refused (identity) row without new fields still reads cleanly",
              old_acc_classified.get("kind") == "limit"
              and "stopped before running" in old_acc_ln
              and "did not run to the end" not in old_acc_ln
              and "task did not run" in (old_acc_fire.get("why") or "").lower()
              and (old_acc_fire.get("failure") or {}).get("kind") == "limit"
              and usage_by_lane.launched(old_acc_row) is False,
              (old_acc_classified, old_acc_ln, old_acc_fire))

        # Readers of account_refused rows cope with `model` absent (loam_check.refused_providers).
        clear_state(TMP, vault)
        t1 = (now_dt - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
        t2 = (now_dt - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        run_provider_case(
            wake, ws, vault, "opencode", go_model, fw_model,
            "402 Payment Required: credit balance is too low",
            cron="thinking-proof", ts=t1, effort="low",
        )
        run_provider_case(
            wake, ws, vault, "opencode", go_model, fw_model,
            "402 Payment Required: credit balance is too low",
            cron="thinking-proof", ts=t2, effort="low",
        )
        refused_set = check_mod.refused_providers(now_dt.timestamp(), ["ada"], {"opencode"})
        check("loam_check.refused_providers handles model-less account_refused rows",
              refused_set == {"opencode"},
              refused_set)
    finally:
        li.AI_LABS = real_ai_labs
        activity.WAKE_LOGS = real_act_logs
        activity.FAILURE_LOG = real_act_flog
        diagnostics.lc.LOGS = real_diag_logs
        check_mod.lc.LOGS = real_check_logs
        check_mod.lc.WORKSPACES = real_check_ws
        shutil.rmtree(TMP, ignore_errors=True)

    print()
    print("FAILURES:", fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
