#!/usr/bin/env python3
"""Verify provider-specific session checks and concise findings."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent

fails = 0


def check(label, cond, detail=""):
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


def load():
    path = AGENTS / "bin" / "check-drift"
    loader = importlib.machinery.SourceFileLoader("check_drift", str(path))
    spec = importlib.util.spec_from_loader("check_drift", loader)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lane_checks(cd) -> None:
    import loam_engineer as eng
    saved = (
        eng.engineer_choice,
        eng.platform_project,
        cd.sess.effective_model,
        cd.sess.model_verdict,
        cd.brk.chosen_model,
        cd.loam_profile.reviewer_provider,
        cd.loam_profile.reviewer_choice,
    )
    try:
        asked = []
        eng.engineer_choice = lambda project, settings=None: {"runtime": "claude", "model": "fable"}
        eng.platform_project = lambda: None
        cd.sess.effective_model = lambda ws: (asked.append(ws.name) or
                                              ("claude-fable-5-2", "s.jsonl", None))
        cd.sess.model_verdict = lambda configured, seen, chosen: (
            ("ok", "") if configured in seen[0] else ("drift", ""))
        cd.brk.chosen_model = lambda stem: None
        prov = type("P", (), {"REVIEWER_MODEL": "fable"})

        cd.loam_profile.reviewer_provider = lambda: "antigravity"
        cd.loam_profile.reviewer_choice = lambda model, *a, **k: ("gemini-4-hydrogen-high", None)
        findings: list = []
        notes = cd.check_lane_models(findings, [], prov)
        check("the reviewer on Antigravity is not compared with a Claude session",
              "reviewer" not in asked and not findings, repr((asked, findings)))
        check("...and the note says where it runs without Claude-centric phrasing",
              any("reviewer: on Gemini" in n and "no Claude family" not in n for n in notes),
              repr(notes))

        # Non-Claude personas name their actual provider (never hardcoded to Codex).
        import tempfile, shutil
        tmp_labs = Path(tempfile.mkdtemp(prefix="loam-cd-labs-"))
        saved_labs = cd.AI_LABS
        try:
            cd.AI_LABS = tmp_labs
            for name, prov_id in (("gem", "antigravity"), ("oc", "opencode"), ("gpt", "codex")):
                d = tmp_labs / name
                d.mkdir()
                (d / "agent.json").write_text(json.dumps({"name": name, "provider": prov_id}))
            prov_with_settings = type("P", (), {"REVIEWER_MODEL": "fable",
                                                "settings": staticmethod(lambda _ws: {"model": "fable"})})
            p_findings: list = []
            p_notes = cd.check_lane_models(p_findings, ["gem", "oc", "gpt"], prov_with_settings)
            check("check_lane_models names Gemini, OpenCode, and ChatGPT accurately",
                  any("gem: wakes and crons run on Gemini" in n for n in p_notes)
                  and any("oc: wakes and crons run on OpenCode" in n for n in p_notes)
                  and any("gpt: wakes and crons run on ChatGPT" in n for n in p_notes),
                  repr(p_notes))
        finally:
            cd.AI_LABS = saved_labs
            shutil.rmtree(tmp_labs, ignore_errors=True)

        cd.loam_profile.reviewer_provider = lambda: "claude-code"
        cd.loam_profile.reviewer_choice = lambda model, *a, **k: ("opus", None)
        findings = []
        cd.check_lane_models(findings, [], prov)
        check("the reviewer on Claude Code still is",
              [f[0] for f in findings] == ["reviewer effective model"], repr(findings))
    finally:
        (
            eng.engineer_choice,
            eng.platform_project,
            cd.sess.effective_model,
            cd.sess.model_verdict,
            cd.brk.chosen_model,
            cd.loam_profile.reviewer_provider,
            cd.loam_profile.reviewer_choice,
        ) = saved


def lane_requested_model_checks(cd) -> None:
    """Exercise check_lane_models with real effective_model and model_verdict."""
    import shutil
    import tempfile
    import loam_engineer as eng

    root = Path(tempfile.mkdtemp(prefix="loam-cd-req-"))
    saved_labs = cd.AI_LABS
    saved_sess_dir = cd.sess.SESSIONS_DIR
    saved_broker_dir = cd.brk.SESSION_DIR
    saved_logs_dir = getattr(cd.sess, "LOGS_DIR", None)
    saved_eng_choice = eng.engineer_choice
    saved_eng_proj = eng.platform_project
    saved_rev_prov = cd.loam_profile.reviewer_provider
    try:
        labs = root / "ai-labs"
        ws = labs / "ada"
        ws.mkdir(parents=True)
        (ws / "agent.json").write_text(json.dumps({"name": "ada", "model": "fable"}))
        sessions = root / "claude-projects"
        proj_dir = sessions / str(ws).replace("/", "-")
        proj_dir.mkdir(parents=True)
        broker_dir = root / "broker"
        broker_dir.mkdir()
        logs_dir = root / "logs"
        logs_dir.mkdir()

        cd.AI_LABS = labs
        cd.sess.SESSIONS_DIR = sessions
        cd.brk.SESSION_DIR = broker_dir
        if saved_logs_dir is not None:
            cd.sess.LOGS_DIR = logs_dir
        eng.engineer_choice = lambda project, settings=None: {"runtime": None, "model": None}
        eng.platform_project = lambda: None
        cd.loam_profile.reviewer_provider = lambda: None
        prov = type("P", (), {"REVIEWER_MODEL": "fable",
                              "settings": staticmethod(lambda _ws: {"model": "fable"})})

        def asst(model: str, ts: str, *, requested: str | None = None) -> str:
            rec = {"type": "assistant", "timestamp": ts,
                   "message": {"role": "assistant", "model": model, "content": []}}
            if requested is not None:
                rec["requestedModel"] = requested
            return json.dumps(rec)

        def run_once(filename: str, lines: list[str]):
            for p in proj_dir.glob("*.jsonl"):
                p.unlink()
            (proj_dir / filename).write_text("\n".join(lines) + "\n", encoding="utf-8")
            findings: list = []
            notes = cd.check_lane_models(findings, ["ada"], prov)
            return findings, notes

        # 1. Explicit outside-Loam --model claude-opus-5-5 from start: no finding, noted chosen
        f, notes = run_once("manual.jsonl", [
            asst("claude-opus-5-5", "2026-12-25T10:00:00.000Z", requested="claude-opus-5-5"),
        ])
        check("check-drift: explicit outside-Loam request is not a finding",
              f == [] and any("chosen:" in n and "claude-opus-5-5" in n for n in notes),
              repr((f, notes)))

        # 1b. Explicit outside-Loam short id ("claude-haiku-4-5") resolved to
        # dated id ("claude-haiku-4-5-20251001"): no finding, noted chosen
        f, notes = run_once("manual-haiku-short.jsonl", [
            asst("claude-haiku-4-5-20251001", "2026-12-25T10:01:00.000Z",
                 requested="claude-haiku-4-5"),
        ])
        check("check-drift: short requested id matching dated actual id is not a finding",
              f == [] and any("chosen:" in n and "claude-haiku-4-5" in n for n in notes),
              repr((f, notes)))

        # 2. Refusal fallback after explicit request (even if requestedModel follows fallback): finding
        fb = json.dumps({
            "type": "system", "subtype": "model_refusal_fallback", "level": "warning",
            "timestamp": "2026-12-25T10:05:00.000Z", "trigger": "refusal",
            "direction": "retry", "scope": "session",
            "originalModel": "claude-opus-5-5", "fallbackModel": "claude-opus-4-8",
            "apiRefusalCategory": "cyber",
        })
        f, notes = run_once("fb.jsonl", [
            asst("claude-opus-5-5", "2026-12-25T10:00:00.000Z", requested="claude-opus-5-5"),
            fb,
            asst("claude-opus-4-8", "2026-12-25T10:06:00.000Z", requested="claude-opus-4-8"),
        ])
        check("check-drift: refusal fallback after explicit request is a finding",
              len(f) == 1 and "switchModelsOnFlag" in f[0][2] and "claude-opus-4-8" in f[0][2],
              repr(f))

        # 3. Requested model differs from actual model: finding naming both
        f, notes = run_once("req-diff.jsonl", [
            asst("claude-opus-4-8", "2026-12-25T10:10:00.000Z", requested="claude-opus-5-5"),
        ])
        check("check-drift: requested != actual is a finding naming both",
              len(f) == 1 and "claude-opus-5-5" in f[0][2] and "claude-opus-4-8" in f[0][2],
              repr(f))

        # 4. Loam-launched broker session (model=None) on wrong model: still a finding
        (broker_dir / "brk-def.json").write_text(json.dumps({"agent": "ada", "model": None}))
        f, notes = run_once("brk-def.jsonl", [
            asst("claude-opus-5-5", "2026-12-25T10:15:00.000Z", requested="claude-opus-5-5"),
        ])
        check("check-drift: Loam broker session (model=None) on wrong model is a finding",
              len(f) == 1 and "claude-opus-5-5" in f[0][2], repr(f))
        (broker_dir / "brk-def.json").unlink()

        # 5. Older transcript with no requestedModel: finding stating configured, actual, session
        f, notes = run_once("older.jsonl", [
            asst("claude-opus-5-5", "2026-12-25T10:20:00.000Z"),
        ])
        check("check-drift: older transcript without requestedModel is a finding",
              len(f) == 1 and "'fable'" in f[0][2] and "'claude-opus-5-5'" in f[0][2]
              and "older.jsonl" in f[0][2],
              repr(f))
    finally:
        cd.AI_LABS = saved_labs
        cd.sess.SESSIONS_DIR = saved_sess_dir
        cd.brk.SESSION_DIR = saved_broker_dir
        if saved_logs_dir is not None:
            cd.sess.LOGS_DIR = saved_logs_dir
        eng.engineer_choice = saved_eng_choice
        eng.platform_project = saved_eng_proj
        cd.loam_profile.reviewer_provider = saved_rev_prov
        shutil.rmtree(root, ignore_errors=True)


def listener_checks(cd) -> None:
    import subprocess
    import loam_deploy as dep

    def run_deploy_listeners(ss_stdout: str, systemctl_result, *, plugin_listeners=()):
        """Run bin/check-drift's real check_deploy() against fixture ss and systemctl output."""
        saved_dep = {}
        saved_cd = {}
        saved_contrib = cd.contributions.listeners

        def patch_dep(attr, val):
            saved_dep[attr] = getattr(dep, attr)
            setattr(dep, attr, val)

        def patch_cd(attr, val):
            saved_cd[attr] = getattr(cd, attr)
            setattr(cd, attr, val)

        def fake_sudo(argv):
            if argv[:2] == ["ss", "-Htlnp"]:
                return subprocess.CompletedProcess(argv, 0, ss_stdout, "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        def fake_run(argv, *a, **k):
            if argv and argv[0] == "systemctl":
                if len(argv) >= 2 and argv[1] == "show":
                    if isinstance(systemctl_result, BaseException):
                        raise systemctl_result
                    rc, out = systemctl_result
                    return subprocess.CompletedProcess(argv, rc, out, "")
                if len(argv) >= 2 and argv[1] == "is-active":
                    return subprocess.CompletedProcess(argv, 0, "active\n", "")
                if len(argv) >= 2 and argv[1] == "is-enabled":
                    return subprocess.CompletedProcess(argv, 0, "enabled\n", "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        try:
            patch_dep("generated", lambda: {})
            patch_dep("records", lambda: [])
            patch_dep("public_names", lambda: set())
            patch_dep("sites", lambda apps: [])
            patch_dep("AI_LABS", Path("/nonexistent-loam-test-ai-labs"))
            patch_dep("read_root_text", lambda p: "")
            patch_dep("moved_targets", lambda apps: [])
            patch_dep("moved_overdue", lambda: None)
            patch_dep("forward_hosts", lambda: set())
            patch_dep("landings", lambda: [])
            patch_dep("unclaimed", lambda: False)
            patch_dep("live_host_blocks", lambda s: [])
            patch_dep("live_hosts_unlogged", lambda s: [])
            patch_dep("caddy_running", lambda: {})
            patch_dep("caddy_adapted", lambda p: {})
            patch_dep("live_publishes", lambda: [])
            patch_dep("network_findings", lambda apps: [])
            patch_dep("log_findings", lambda apps: [])
            patch_dep("service_findings", lambda apps: [])
            patch_dep("login_findings", lambda: [])
            patch_dep("sight_wall_missing", lambda: [])
            patch_dep("inbound_wall_status", lambda: "inbound: IPv4:loam IPv6:loam")
            patch_dep("inbound_managed", lambda: False)
            patch_dep("docker_group_members", lambda: [])
            patch_dep("_sudo", fake_sudo)
            saved_sub_run = subprocess.run
            subprocess.run = fake_run
            cd.contributions.listeners = lambda: set(plugin_listeners)

            findings: list = []
            cd.check_deploy(findings)
            return findings
        finally:
            subprocess.run = saved_sub_run
            cd.contributions.listeners = saved_contrib
            for attr, val in saved_dep.items():
                setattr(dep, attr, val)
            for attr, val in saved_cd.items():
                setattr(cd, attr, val)

    def ss_line(addr: str, proc: str, pid: int = 1, fd: int = 64) -> str:
        peer = "[::]:*" if "[" in addr else ("*:*" if addr.startswith("*") else "0.0.0.0:*")
        return f'LISTEN 0      4096   {addr}   {peer} users:(("{proc}",pid={pid},fd={fd}))'

    def show_unit(unit_id: str, *, load="loaded", active="active", triggers="ssh.service",
                  listens=("[::]:22 (Stream)",), bind_v6="default", bind_dev="") -> str:
        lines = [
            f"BindIPv6Only={bind_v6}",
            f"BindToDevice={bind_dev}",
            *(f"Listen={x}" for x in listens),
            f"Id={unit_id}",
            f"Triggers={triggers}",
            f"LoadState={load}",
            f"ActiveState={active}",
        ]
        return "\n".join(lines) + "\n"

    not_found_sshd = show_unit("sshd.socket", load="not-found", active="inactive",
                               triggers="", listens=())

    # systemd must never be added to ALLOWED_PUBLIC_LISTENERS.
    check("systemd is not in ALLOWED_PUBLIC_LISTENERS",
          "systemd" not in dep.ALLOWED_PUBLIC_LISTENERS,
          repr(dep.ALLOWED_PUBLIC_LISTENERS))

    # 1. Both families accepted (explicit 0.0.0.0:22 and [::]:22, e.g. Ubuntu socket generator).
    both_show = (
        show_unit("ssh.socket", listens=("0.0.0.0:22 (Stream)", "[::]:22 (Stream)"),
                  bind_v6="ipv6-only")
        + "\n" + not_found_sshd
    )
    both_ss = "\n".join([
        ss_line("0.0.0.0:22", "systemd"),
        ss_line("[::]:22", "systemd"),
        ss_line("*:80", "caddy", pid=200),
        ss_line("*:443", "caddy", pid=200),
    ])
    f = run_deploy_listeners(both_ss, (0, both_show))
    check("socket-activated SSH: both families accepted", f == [], repr(f))

    # 2. Dual-stack form accepted (Listen=[::]:22 (Stream), BindIPv6Only=default -> ss *:22).
    dual_show = show_unit("ssh.socket", listens=("[::]:22 (Stream)",), bind_v6="default") + "\n" + not_found_sshd
    dual_ss = "\n".join([
        ss_line("*:22", "systemd"),
        ss_line("*:443", "caddy", pid=200),
    ])
    f = run_deploy_listeners(dual_ss, (0, dual_show))
    check("socket-activated SSH: dual-stack *:22 accepted", f == [], repr(f))

    # 2b. Alternate unit name sshd.socket -> sshd.service also accepted.
    sshd_sock_show = (
        show_unit("ssh.socket", load="not-found", active="inactive", triggers="", listens=())
        + "\n"
        + show_unit("sshd.socket", triggers="sshd.service", listens=("[::]:22 (Stream)",), bind_v6="both")
    )
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, sshd_sock_show))
    check("socket-activated SSH: sshd.socket -> sshd.service accepted", f == [], repr(f))

    # 3. Unrelated systemd socket flagged even while ssh.socket is active.
    unrelated_ss = "\n".join([
        ss_line("*:22", "systemd"),
        ss_line("*:9090", "systemd"),
    ])
    f = run_deploy_listeners(unrelated_ss, (0, dual_show))
    check("unrelated systemd socket is flagged",
          [x[0] for x in f] == ["deploy listener *:9090"], repr(f))

    # 4. Right unit with wrong endpoint flagged (port mismatch + ipv6-only mismatch).
    wrong_port_show = show_unit("ssh.socket", listens=("[::]:2222 (Stream)",)) + "\n" + not_found_sshd
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, wrong_port_show))
    check("right unit on wrong port is flagged",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    v6only_show = (
        show_unit("ssh.socket", listens=("[::]:22 (Stream)",), bind_v6="ipv6-only")
        + "\n" + not_found_sshd
    )
    f = run_deploy_listeners(
        "\n".join([ss_line("[::]:22", "systemd"), ss_line("0.0.0.0:22", "systemd"), ss_line("*:22", "systemd")]),
        (0, v6only_show),
    )
    check("BindIPv6Only=ipv6-only accepts [::]:22 but flags 0.0.0.0:22 and *:22",
          [x[0] for x in f] == ["deploy listener 0.0.0.0:22", "deploy listener *:22"], repr(f))

    # 5. Inactive unit flagged even though Listen lists the endpoint.
    inactive_show = show_unit("ssh.socket", active="inactive", listens=("[::]:22 (Stream)",)) + "\n" + not_found_sshd
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, inactive_show))
    check("inactive ssh.socket is flagged",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    # 6. Unit triggering something else (or nothing) flagged.
    wrong_trigger_show = show_unit("ssh.socket", triggers="evil.service") + "\n" + not_found_sshd
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, wrong_trigger_show))
    check("ssh.socket triggering another service is flagged",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    empty_trigger_show = show_unit("ssh.socket", triggers="") + "\n" + not_found_sshd
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, empty_trigger_show))
    check("ssh.socket with empty Triggers is flagged",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    mixed_trigger_show = show_unit("ssh.socket", triggers="ssh.service evil.service") + "\n" + not_found_sshd
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, mixed_trigger_show))
    check("ssh.socket triggering ssh.service plus another unit is flagged",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    wrong_unit_show = show_unit("rogue.socket", triggers="ssh.service") + "\n" + not_found_sshd
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (0, wrong_unit_show))
    check("non-SSH socket unit triggering ssh.service is flagged",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    # Dual-stack default with bindv6only=1 presents [::]:22 in ss.
    f = run_deploy_listeners(ss_line("[::]:22", "systemd"), (0, dual_show))
    check("BindIPv6Only=default also accepts [::]:22 (bindv6only=1)", f == [], repr(f))

    # 7. systemctl failing (non-zero exit or OSError) flagged.
    f = run_deploy_listeners(ss_line("*:22", "systemd"), (1, ""))
    check("systemctl non-zero exit flags systemd listener",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    f = run_deploy_listeners(ss_line("*:22", "systemd"), FileNotFoundError("systemctl"))
    check("systemctl OSError flags systemd listener",
          [x[0] for x in f] == ["deploy listener *:22"], repr(f))

    # 8. Plain sshd, caddy, broker exemption, box.listener, loopback unchanged; port 22 alone not proof.
    broker_addr = f"{cd.brk.BIND_ADDR}:{cd.brk.PORT}"
    plain_ss = "\n".join([
        ss_line("0.0.0.0:22", "sshd", pid=873),
        ss_line("[::]:22", "sshd", pid=873),
        ss_line("*:80", "caddy", pid=200),
        ss_line("*:443", "caddy", pid=200),
        ss_line(broker_addr, "python3", pid=300),
        ss_line("*:22000", "syncthing", pid=400),
        ss_line("127.0.0.1:8931", "systemd", pid=1),
    ])
    f = run_deploy_listeners(plain_ss, (0, inactive_show), plugin_listeners=("syncthing",))
    check("plain sshd, caddy, broker, box.listener and loopback unchanged", f == [], repr(f))

    f = run_deploy_listeners(ss_line("0.0.0.0:22", "nc", pid=999), (0, both_show))
    check("non-systemd process on port 22 is still flagged",
          [x[0] for x in f] == ["deploy listener 0.0.0.0:22"], repr(f))

    # 9. Non-Stream / Unix entries ignored; BindToDevice + specific IP matched exactly.
    non_stream_show = (
        show_unit("ssh.socket", listens=("/run/ssh-unix-local/socket (Stream)", "0.0.0.0:22 (Datagram)"))
        + "\n" + not_found_sshd
    )
    f = run_deploy_listeners(ss_line("0.0.0.0:22", "systemd"), (0, non_stream_show))
    check("non-TCP / Datagram Listen entries do not allow TCP listener",
          [x[0] for x in f] == ["deploy listener 0.0.0.0:22"], repr(f))

    dev_show = (
        show_unit("ssh.socket", listens=("203.0.113.10:2222 (Stream)",), bind_dev="eth0")
        + "\n" + not_found_sshd
    )
    f = run_deploy_listeners(
        "\n".join([ss_line("203.0.113.10%eth0:2222", "systemd"), ss_line("203.0.113.10:2222", "systemd")]),
        (0, dev_show),
    )
    check("BindToDevice matches interface-qualified endpoint and flags unqualified one",
          [x[0] for x in f] == ["deploy listener 203.0.113.10:2222"], repr(f))

    # 10. Inbound refresh timer drift check (when inbound_managed() is True).
    def run_refresh_timer_check(*, managed: bool, timer_enabled: str, timer_active: str) -> list:
        saved_dep = {}
        saved_sub_run = subprocess.run
        saved_contrib = cd.contributions.listeners

        def patch_dep(attr, val):
            saved_dep[attr] = getattr(dep, attr)
            setattr(dep, attr, val)

        def fake_sudo(argv):
            if argv[:2] == ["ss", "-Htlnp"]:
                return subprocess.CompletedProcess(argv, 0, "", "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        def fake_run(argv, **kw):
            if argv and argv[0] == "systemctl":
                if len(argv) >= 3 and argv[2] == dep.INBOUND_REFRESH_TIMER_NAME:
                    if argv[1] == "is-enabled":
                        return subprocess.CompletedProcess(argv, 0 if timer_enabled == "enabled" else 1, timer_enabled + "\n", "")
                    if argv[1] == "is-active":
                        return subprocess.CompletedProcess(argv, 0 if timer_active == "active" else 3, timer_active + "\n", "")
                if len(argv) >= 2 and argv[1] == "is-active":
                    return subprocess.CompletedProcess(argv, 0, "active\n", "")
                if len(argv) >= 2 and argv[1] == "is-enabled":
                    return subprocess.CompletedProcess(argv, 0, "enabled\n", "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        td = tempfile.TemporaryDirectory(prefix="loam-drift-fw-")
        tmp_fw = Path(td.name) / "firewall.sh"
        tmp_fw.write_text("#!/bin/sh\n", encoding="utf-8")
        try:
            patch_dep("generated", lambda: {})
            patch_dep("records", lambda: [])
            patch_dep("public_names", lambda: set())
            patch_dep("sites", lambda apps: [])
            patch_dep("AI_LABS", Path("/nonexistent-loam-test-ai-labs"))
            patch_dep("read_root_text", lambda p: "")
            patch_dep("moved_targets", lambda apps: [])
            patch_dep("moved_overdue", lambda: None)
            patch_dep("forward_hosts", lambda: set())
            patch_dep("landings", lambda: [])
            patch_dep("unclaimed", lambda: False)
            patch_dep("live_host_blocks", lambda s: [])
            patch_dep("live_hosts_unlogged", lambda s: [])
            patch_dep("caddy_running", lambda: {})
            patch_dep("caddy_adapted", lambda p: {})
            patch_dep("live_publishes", lambda: [])
            patch_dep("network_findings", lambda apps: [])
            patch_dep("log_findings", lambda apps: [])
            patch_dep("service_findings", lambda apps: [])
            patch_dep("login_findings", lambda: [])
            patch_dep("sight_wall_missing", lambda: [])
            patch_dep("inbound_wall_status", lambda: "inbound: IPv4:loam IPv6:loam")
            patch_dep("inbound_managed", lambda: managed)
            patch_dep("INBOUND_FIREWALL_SCRIPT", tmp_fw)
            patch_dep("docker_group_members", lambda: [])
            patch_dep("_sudo", fake_sudo)
            subprocess.run = fake_run
            cd.contributions.listeners = lambda: set()
            findings: list = []
            cd.check_deploy(findings)
            return findings
        finally:
            td.cleanup()
            subprocess.run = saved_sub_run
            cd.contributions.listeners = saved_contrib
            for attr, val in saved_dep.items():
                setattr(dep, attr, val)

    check("inbound refresh timer: enabled+active produces no finding",
          run_refresh_timer_check(managed=True, timer_enabled="enabled", timer_active="active") == [])
    f_ref = run_refresh_timer_check(managed=True, timer_enabled="disabled", timer_active="inactive")
    check("inbound refresh timer: disabled/inactive flagged when managed",
          [x[0] for x in f_ref] == ["deploy inbound refresh"], repr(f_ref))
    check("inbound refresh timer: ignored when firewall.manage = false",
          run_refresh_timer_check(managed=False, timer_enabled="disabled", timer_active="inactive") == [])


def main() -> int:
    cd = load()
    lane_checks(cd)
    lane_requested_model_checks(load())
    listener_checks(cd)

    # Quiet mode must identify the differing item in a single line.
    diff = ("rendered from role.md @ aaa; the source is now @ bbb. Re-render.\n"
            "--- live:x\n+++ generator\n@@ -24,2 +24,3 @@\n same\n+- **New line.**")
    line = cd.one_line(diff)
    check("--quiet: a moved source and its diff are one line",
          line == "rendered from role.md @ aaa; the source is now @ bbb: +1/-0 "
                  "line(s) against the generator from line 24, first +- **New line.**",
          repr(line))
    check("--quiet: a message alone is its first line",
          cd.one_line("\nfirst\nsecond") == "first", cd.one_line("\nfirst\nsecond"))
    check("--quiet: a long line is cut", len(cd.one_line("x" * 500)) == 240)

    print(f"\n{'OK' if not fails else f'{fails} FAILED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
