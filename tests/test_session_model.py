#!/usr/bin/env python3
"""Read effective models from provider-shaped transcripts for drift and scheduled checks.
A family setting allows a point release. An explicit model ID requires that version."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

# A fault's fact for the system persona lands in scratch, never the box's.
os.environ.setdefault("LOAM_ATTENTION_DIR", tempfile.mkdtemp(prefix="loam-attention-"))
os.environ.setdefault("LOAM_WAITERS_DIR", os.environ["LOAM_ATTENTION_DIR"] + "/waiters")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
import loam_session  # noqa: E402

results = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:56} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


def assistant(model: str, ts: str, *, requested: str | None = None) -> str:
    rec = {
        "type": "assistant", "timestamp": ts,
        "message": {"role": "assistant", "model": model, "content": []},
    }
    if requested is not None:
        rec["requestedModel"] = requested
    return json.dumps(rec)


# Fields the CLI records for a session-scoped fallback after a refusal.
FALLBACK = json.dumps({
    "type": "system", "subtype": "model_refusal_fallback", "level": "warning",
    "timestamp": "2026-09-25T18:16:34.204Z", "trigger": "refusal",
    "direction": "retry", "scope": "session",
    "originalModel": "claude-fable-5-1", "fallbackModel": "claude-opus-4-8",
    "apiRefusalCategory": "cyber",
})

root = Path(tempfile.mkdtemp(prefix="loam-model-test-"))
saved = loam_session.SESSIONS_DIR
try:
    loam_session.SESSIONS_DIR = root

    # A provider fallback changes the effective model for the rest of the session.
    ws = Path("/home/loam/ai-labs/ada")
    d = root / str(ws).replace("/", "-")
    d.mkdir(parents=True)
    (d / "switched.jsonl").write_text("\n".join([
        assistant("claude-fable-5-1", "2026-09-25T17:00:00Z"),
        FALLBACK,
        assistant("claude-opus-4-8", "2026-09-25T18:16:24Z"),
    ]) + "\n", encoding="utf-8")

    seen = loam_session.effective_model(ws)
    check("the LAST turn's model is the effective one", seen[0],
          "claude-opus-4-8")
    check("the session file is named", seen[1], "switched.jsonl")
    check("the refusal record is carried into the report",
          "claude-fable-5-1 -> claude-opus-4-8" in seen[2], True)
    check("the refusal category is carried too", "'cyber'" in seen[2], True)
    check("a switched lane does not match its config",
          loam_session.model_matches("fable", seen[0]), False)

    # A lane with no transcript at all is not a finding: a newly provisioned
    # agent has never run, and reporting it as drift would make provisioning
    # fail its own check.
    check("a lane with no transcript reports nothing",
          loam_session.effective_model(Path("/home/loam/ai-labs/nobody")),
          None)

    # Only the most recent session is read, which is the only way a finding
    # can clear while the offending session is still live and still open.
    later = d / "recovered.jsonl"
    later.write_text(assistant("claude-fable-5-1", "2026-09-26T09:00:00Z") + "\n",
                     encoding="utf-8")
    import os
    os.utime(later, (2 ** 31, 2 ** 31))
    check("a newer clean session clears the finding",
          loam_session.model_matches("fable",
                                     loam_session.effective_model(ws)[0]), True)
    check("and carries no refusal note", loam_session.effective_model(ws)[2], "")

    # A family tolerates a point release; an explicit id tolerates nothing.
    check("family: fable accepts claude-fable-5-1",
          loam_session.model_matches("fable", "claude-fable-5-1"), True)
    check("family: fable accepts a later Fable",
          loam_session.model_matches("fable", "claude-fable-6"), True)
    check("family: fable rejects an Opus",
          loam_session.model_matches("fable", "claude-opus-4-8"), False)
    check("family: a [1m] suffix names a window, not a model",
          loam_session.model_matches("fable[1m]", "claude-fable-5-1"), True)
    check("id: claude-opus-5 accepts itself",
          loam_session.model_matches("claude-opus-5", "claude-opus-5"), True)
    check("id: claude-opus-5 REJECTS an older Opus (the 09-25 rule)",
          loam_session.model_matches("claude-opus-5", "claude-opus-4-8"), False)
    check("id: and would reject a newer one until the pin is moved",
          loam_session.model_matches("claude-opus-5", "claude-opus-5-5"), False)
    check("id: claude-opus-4-8 REJECTS claude-opus-5-5",
          loam_session.model_matches("claude-opus-4-8", "claude-opus-5-5"), False)
    check("id: undated id accepts the same id with an 8-digit release date",
          loam_session.model_matches("claude-haiku-4-5", "claude-haiku-4-5-20251001"), True)
    check("id: dated id accepts the same undated id",
          loam_session.model_matches("claude-haiku-4-5-20251001", "claude-haiku-4-5"), True)
    check("id: undated id with [1m] suffix accepts its dated id",
          loam_session.model_matches("claude-haiku-4-5[1m]", "claude-haiku-4-5-20251001"), True)
    check("id: two different dates of the same id still differ",
          loam_session.model_matches("claude-haiku-4-5-20251001", "claude-haiku-4-5-20260101"), False)
    check("id: undated id still rejects a different point release with a date",
          loam_session.model_matches("claude-opus-5", "claude-opus-5-5-20260101"), False)
    check("id: non-8-digit numeric suffix is not a release date",
          loam_session.model_matches("claude-haiku-4-5", "claude-haiku-4-5-2025100"), False)
    check("family alone would have missed the stale Opus",
          loam_session.model_family("claude-opus-4-8")
          == loam_session.model_family("claude-opus-5"), True)

    # The finding delivered to the agent should identify the actual model
    # refusal in its first sentence, including both models and its origin.
    import importlib.machinery
    import importlib.util
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))

    ldr = importlib.machinery.SourceFileLoader(
        "rcp", str(Path(__file__).resolve().parent.parent / "bin" / "lane-check"))
    spc = importlib.util.spec_from_loader("rcp", ldr)
    rcp = importlib.util.module_from_spec(spc)
    ldr.exec_module(rcp)

    lane = root / "lane"
    (lane / ".claude").mkdir(parents=True)
    (lane / ".claude" / "settings.json").write_text(
        json.dumps({"model": "fable"}), encoding="utf-8")
    ld = root / str(lane).replace("/", "-")
    ld.mkdir(parents=True)
    (ld / "s.jsonl").write_text("\n".join([
        assistant("claude-fable-5-1", "2026-09-25T17:00:00Z"),
        FALLBACK,
        assistant("claude-opus-4-8", "2026-09-25T18:16:24Z"),
    ]) + "\n", encoding="utf-8")

    # A model chosen for a chat overrides its lane default.
    import loam_broker  # noqa: PLC0415
    saved_broker = loam_broker.SESSION_DIR
    loam_broker.SESSION_DIR = root / "broker"
    (root / "broker").mkdir()

    def asked_for(model):
        (root / "broker" / "s.json").write_text(
            json.dumps({"agent": "lane", "model": model}), encoding="utf-8")

    def ran(model):
        (ld / "s.jsonl").write_text(assistant(model, "2026-09-25T20:00:00Z")
                                    + "\n", encoding="utf-8")

    ran("claude-opus-5")
    asked_for("opus")
    rcp.MODEL_MEMORY = root / "model-alarm"

    def flagged():
        return rcp.model_problem(lane) is not None

    check("a model the chat ASKED for is not a finding", flagged(), False)
    asked_for(None)
    check("the same model with nobody asking IS a finding", flagged(), True)
    asked_for("opus")
    ran("claude-haiku-4-5-20251001")
    check("asked for opus but ran something else IS a finding", flagged(), True)

    # An ADOPTED session's record is named for the conversation it adopted;
    # the transcript being written is the fork, whose id the record keeps as
    # `cli_session_id`. The lookup has to find the record from that side.
    (root / "broker" / "s.json").unlink()
    (root / "broker" / "adopted.json").write_text(json.dumps(
        {"agent": "lane", "model": "opus", "cli_session_id": "s"}),
        encoding="utf-8")
    ran("claude-opus-5")
    check("a choice on an adopted record is found by its fork's id",
          flagged(), False)
    (root / "broker" / "adopted.json").unlink()

    # Read the configured model from the agent's profile.
    (lane / "agent.json").write_text(json.dumps({"name": "lane", "model": "opus"}))
    ran("claude-opus-5-5")
    check("profile opus, a session on Opus nobody asked for is not a finding",
          flagged(), False)
    ran("claude-fable-5-2")
    check("profile opus, a session on Fable nobody asked for IS a finding",
          flagged(), True)
    asked_for("fable")
    check("profile opus, a thread that chose Fable is not a finding",
          flagged(), False)
    (root / "broker" / "s.json").unlink()
    (lane / "agent.json").unlink()
    loam_broker.SESSION_DIR = saved_broker

    (ld / "s.jsonl").write_text("\n".join([
        assistant("claude-fable-5-1", "2026-09-25T17:00:00Z"),
        FALLBACK,
        assistant("claude-opus-4-8", "2026-09-25T18:16:24Z"),
    ]) + "\n", encoding="utf-8")
    model_problem = (rcp.model_problem(lane) or ("",))[0]
    line = model_problem.partition(". ")[0]
    check("a model finding is raised at all", bool(model_problem), True)
    check("the surviving sentence names the refusal",
          "refusal" in line, True)
    check("it clears the run that found it",
          "not this run" in line, True)
    check("it clears the launch path",
          "no launch path chose it" in line, True)
    check("it names both models",
          "`fable`" in line and "`claude-opus-4-8`" in line, True)

    # Session selection, explicit choice and deduplication

    def set_model(text: str, ts: str, kind: str = "user") -> str:
        body = f"<local-command-stdout>Set model to {text}</local-command-stdout>"
        if kind == "system":
            return json.dumps({"type": "system", "subtype": "local_command",
                               "timestamp": ts, "content": body})
        return json.dumps({"type": "user", "timestamp": ts,
                           "message": {"role": "user", "content": body}})

    # A background server can update an undated latch in an old session. File mtime
    # then outranks the latest real turn; select by dated session events.
    rc = root / "rc-lane"
    rd = root / str(rc).replace("/", "-")
    rd.mkdir(parents=True)
    stale = rd / "65f9d85d-6c5f-5204-b3c3-5b2ab13f9f94.jsonl"
    stale.write_text("\n".join([
        assistant("claude-opus-5", "2026-09-11T17:40:26.398Z"),
        assistant("claude-opus-5", "2026-09-17T20:02:46.382Z"),
        json.dumps({"type": "atis-latch", "atis": "",
                    "sessionId": stale.stem}),
    ]) + "\n", encoding="utf-8")
    fresh = rd / "bf3c7767-2d79-4ead-9dc9-a3b7d609af4f.jsonl"
    fresh.write_text(assistant("claude-fable-5-1", "2026-09-27T10:02:00.000Z")
                     + "\n", encoding="utf-8")
    os.utime(fresh, (1_790_500_000, 1_790_500_000))   # 2026-09-27
    os.utime(stale, (1_790_587_000, 1_790_587_000))   # the next night, later
    check("fixture: the stale file IS the newer by mtime",
          stale.stat().st_mtime > fresh.stat().st_mtime, True)
    seen = loam_session.effective_model(rc)
    check("the newest DATED turn wins, not the newest touch",
          seen.session, fresh.name)
    check("and its model is what is read", seen.model, "claude-fable-5-1")
    check("and its last record is what ranked it",
          seen.last, "2026-09-27T10:02:00.000Z")
    fresh.unlink()
    check("with nothing newer, the old session is still read",
          loam_session.effective_model(rc).session, stale.name)
    stale.unlink()

    # A later explicit model choice supersedes an earlier refusal fallback.
    (rd / "ada.jsonl").write_text("\n".join([
        assistant("claude-fable-5", "2026-09-03T01:39:00.000Z"),
        FALLBACK.replace("2026-09-25T18:16:34.204Z", "2026-09-03T01:40:06.606Z"),
        assistant("claude-opus-4-8", "2026-09-03T01:40:10.000Z"),
        set_model("claude-fable-5", "2026-09-03T01:42:00.000Z"),
        assistant("claude-fable-5", "2026-09-03T01:43:00.000Z"),
        set_model("`claude-opus-5`", "2026-09-11T17:27:00.000Z"),
        assistant("claude-opus-5", "2026-09-12T08:31:00.000Z"),
    ]) + "\n", encoding="utf-8")
    seen = loam_session.effective_model(rc)
    check("a later /model clears the earlier refusal", seen.refusal, "")
    check("chosen: /model then its model is 'chosen'",
          loam_session.model_verdict("fable", seen, None)[0], "chosen")
    check("chosen: the reason names the command",
          "/model claude-opus-5" in loam_session.model_verdict("fable", seen, None)[1],
          True)

    # The broker's own shape of the same command: a system record, a
    # marketing name, a trailing clause, and a <synthetic> acknowledgement
    # turn that is not a model anything ran on.
    (rd / "ada.jsonl").write_text("\n".join([
        assistant("claude-fable-5-1", "2026-09-22T02:16:00.000Z"),
        set_model("`Opus 5` for this session only\n     .claude/settings.json "
                  "pins `Fable 5.1` — that applies on restart",
                  "2026-09-22T02:16:41.166Z", kind="system"),
        assistant("<synthetic>", "2026-09-22T02:16:41.200Z"),
        assistant("claude-opus-5", "2026-09-22T02:17:00.000Z"),
    ]) + "\n", encoding="utf-8")
    seen = loam_session.effective_model(rc)
    check("the app's `Opus 5` names the opus family",
          seen.chosen.split(" at ")[0], "opus-5")
    check("chosen: Opus 5 picked in-session is chosen",
          loam_session.model_verdict("fable", seen, None)[0], "chosen")
    (rd / "ada.jsonl").write_text("\n".join([
        assistant("claude-opus-5", "2026-09-22T02:17:00.000Z"),
        set_model("`Opus 5` for this session only", "2026-09-22T02:18:00.000Z",
                  kind="system"),
        assistant("<synthetic>", "2026-09-22T02:18:00.100Z"),
    ]) + "\n", encoding="utf-8")
    check("a <synthetic> turn is never the effective model",
          loam_session.effective_model(rc).model, "claude-opus-5")

    # Drift, unchanged: a refusal after the choice is drift again, and so is
    # a model no record explains at all.
    (rd / "ada.jsonl").write_text("\n".join([
        set_model("fable", "2026-09-25T17:00:00.000Z"),
        assistant("claude-fable-5-1", "2026-09-25T17:00:01.000Z"),
        FALLBACK,
        assistant("claude-opus-4-8", "2026-09-25T18:16:40.000Z"),
    ]) + "\n", encoding="utf-8")
    seen = loam_session.effective_model(rc)
    check("drift: a refusal after a /model is drift",
          loam_session.model_verdict("fable", seen, None)[0], "drift")
    check("drift: and the refusal is what explains the last turn",
          seen.refusal_to == seen.model, True)
    (rd / "ada.jsonl").write_text(
        assistant("claude-opus-4-8", "2026-09-25T18:16:40.000Z") + "\n",
        encoding="utf-8")
    check("drift: a model no record explains",
          loam_session.model_verdict("fable",
                                     loam_session.effective_model(rc), None)[0],
          "drift")
    (rd / "ada.jsonl").unlink()

    # 3. ONCE, AND LABELLED RIGHT, through lane-check's real main().
    vault = root / "vault"
    (vault / "00_INBOX" / "from-agents").mkdir(parents=True)
    lane_cfg = root / "lane-project"
    lane_cfg.mkdir()
    (lane_cfg / "agent.json").write_text(json.dumps({
        "name": "lane", "workspace": str(lane), "vault": str(vault)}))
    (lane / "map.md").write_text("Map.\n")
    reported: list[str] = []

    def start() -> None:
        """One daily read by the check on a clock: ``lane-check --json``."""
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            rcp.main(["--json", str(lane_cfg)])
        reported.extend(p for p in json.loads(out.getvalue())["problems"] if "EARLIER" in p)

    shutil.rmtree(rcp.MODEL_MEMORY, ignore_errors=True)
    # A refusal to Opus 4.8, and a last turn on Opus 5 nothing chose: the
    # line must name Opus 5, and must not blame the refusal for it.
    (ld / "s.jsonl").write_text("\n".join([
        assistant("claude-fable-5-1", "2026-09-25T17:00:00Z"),
        FALLBACK,
        assistant("claude-opus-4-8", "2026-09-25T18:16:24Z"),
        assistant("claude-opus-5", "2026-09-25T19:00:00Z"),
    ]) + "\n", encoding="utf-8")
    text = rcp.model_problem(lane)[0]
    check("label: the line names the model the last turn ran",
          "`claude-opus-5`" in text and "opus-4-8" not in text, True)
    check("label: and does not blame a refusal that moved it elsewhere",
          "refusal" in text, False)

    start()
    check("once: the first read reports it", len(reported), 1)
    memory = json.loads((rcp.MODEL_MEMORY / "lane.json").read_text())
    check("once: the memory holds the session and its last turn",
          (memory["session"], memory["last"]), ("s.jsonl", "2026-09-25T19:00:00Z"))
    start()
    check("once: the next read does not report it again", len(reported), 1)
    # The same session going on drifting is still the same session.
    with (ld / "s.jsonl").open("a") as fh:
        fh.write(assistant("claude-opus-5", "2026-09-26T09:00:00Z") + "\n")
    start()
    check("once: new turns in a reported session are not a new report",
          len(reported), 1)
    # A different, newer drifted session IS new.
    (ld / "t.jsonl").write_text(
        assistant("claude-haiku-4-5-20251001", "2026-09-27T09:00:00Z") + "\n",
        encoding="utf-8")
    start()
    check("once: a newer drifted session is reported", len(reported), 2)
    check("once: naming its own model",
          "claude-haiku-4-5-20251001" in reported[-1], True)
    (ld / "t.jsonl").unlink()

    # A scheduled lane running its configured model must not report drift.
    shutil.rmtree(rcp.MODEL_MEMORY, ignore_errors=True)
    (ld / "u.jsonl").write_text(assistant("claude-opus-5-5", "2026-09-28T09:00:00Z") + "\n",
                                encoding="utf-8")
    (lane / "agent.json").write_text(json.dumps({"name": "lane", "model": "opus"}))
    check("lane model: a session on agent.json's model is not drift",
          rcp.model_problem(lane), None)
    (lane / "agent.json").write_text(json.dumps({"name": "lane", "model": "haiku"}))
    check("lane model: on neither model it still is",
          bool(rcp.model_problem(lane)), True)
    (lane / "agent.json").unlink()
    (ld / "u.jsonl").unlink()

    # 4. Requested model in transcripts (issue #64): explicit outside-Loam
    # requests, real fallbacks, honest wording without a request record, and
    # Loam-launched mismatch detection.
    saved_broker_2 = loam_broker.SESSION_DIR
    saved_logs = getattr(loam_session, "LOGS_DIR", None)
    loam_broker.SESSION_DIR = root / "broker2"
    (root / "broker2").mkdir()
    logs_dir = root / "logs2"
    logs_dir.mkdir()
    if saved_logs is not None:
        loam_session.LOGS_DIR = logs_dir

    def run_lane_check_json() -> list[str]:
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = rcp.main(["--json", str(lane_cfg)])
        check("lane-check --json exits 0", code, 0)
        return json.loads(out.getvalue())["problems"]

    def clear_lane_dir() -> None:
        for p in ld.glob("*.jsonl"):
            p.unlink()
        shutil.rmtree(rcp.MODEL_MEMORY, ignore_errors=True)

    try:
        (lane / "agent.json").write_text(json.dumps({"name": "lane", "model": "fable"}))

        # 4.1 Issue #64 fixture: agent default is Fable; outside Loam someone
        # runs `--model claude-opus-5-5` with requestedModel == message.model
        # from the first event and no switch.
        clear_lane_dir()
        (ld / "manual-opus.jsonl").write_text("\n".join([
            assistant("claude-opus-5-5", "2026-12-25T10:00:00.000Z",
                      requested="claude-opus-5-5"),
            assistant("claude-opus-5-5", "2026-12-25T10:01:00.000Z",
                      requested="claude-opus-5-5"),
        ]) + "\n", encoding="utf-8")
        seen = loam_session.effective_model(lane)
        check("issue #64: positional unpacking keeps (model, session, refusal)",
              seen[:3], ("claude-opus-5-5", "manual-opus.jsonl", ""))
        check("issue #64: model_verdict accepts explicit start request",
              loam_session.model_verdict("fable", seen, None)[0], "chosen")
        check("issue #64: lane-check main() reports no problem",
              run_lane_check_json(), [])

        # 4.1b Undated requestedModel ("claude-haiku-4-5") resolved by CLI to
        # its dated snapshot ("claude-haiku-4-5-20251001"): must be accepted
        # both as an explicit outside-Loam choice and when configured to that id.
        clear_lane_dir()
        (ld / "manual-haiku-short.jsonl").write_text(
            assistant("claude-haiku-4-5-20251001", "2026-12-25T10:02:00.000Z",
                      requested="claude-haiku-4-5") + "\n",
            encoding="utf-8",
        )
        seen = loam_session.effective_model(lane)
        check("short id vs dated id: requested_throughout is True",
              seen.requested_throughout, True)
        check("short id vs dated id: verdict is chosen when config is fable",
              loam_session.model_verdict("fable", seen, None)[0], "chosen")
        check("short id vs dated id: verdict is ok when config is claude-haiku-4-5",
              loam_session.model_verdict("claude-haiku-4-5", seen, None)[0], "ok")
        check("short id vs dated id: verdict is ok when config is haiku",
              loam_session.model_verdict("haiku", seen, None)[0], "ok")
        check("short id vs dated id: lane-check main() reports no problem (config fable)",
              run_lane_check_json(), [])
        (lane / "agent.json").write_text(json.dumps({"name": "lane", "model": "claude-haiku-4-5"}))
        shutil.rmtree(rcp.MODEL_MEMORY, ignore_errors=True)
        check("short id vs dated id: lane-check main() reports no problem (config claude-haiku-4-5)",
              run_lane_check_json(), [])
        (lane / "agent.json").write_text(json.dumps({"name": "lane", "model": "fable"}))

        # Two different dates of the same id still report drift.
        clear_lane_dir()
        (ld / "diff-date.jsonl").write_text(
            assistant("claude-haiku-4-5-20260101", "2026-12-25T10:03:00.000Z",
                      requested="claude-haiku-4-5-20251001") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("different dates of same id: still reported as drift",
              len(probs) == 1
              and "claude-haiku-4-5-20251001" in probs[0]
              and "claude-haiku-4-5-20260101" in probs[0],
              True)

        # 4.2 Real fallbacks are still reported:
        # (a) refusal fallback where requestedModel follows the fallback model
        clear_lane_dir()
        (ld / "fb-follows.jsonl").write_text("\n".join([
            assistant("claude-fable-5-1", "2026-12-25T11:00:00.000Z",
                      requested="claude-fable-5-1"),
            FALLBACK.replace("2026-09-25T18:16:34.204Z", "2026-12-25T11:00:30.000Z"),
            assistant("claude-opus-4-8", "2026-12-25T11:01:00.000Z",
                      requested="claude-opus-4-8"),
        ]) + "\n", encoding="utf-8")
        probs = run_lane_check_json()
        check("fallback (requested follows): still reported as problem",
              len(probs) == 1 and "refusal" in probs[0] and "claude-opus-4-8" in probs[0],
              True)

        # (b) turn-1 refusal fallback before any assistant message, requested follows
        clear_lane_dir()
        (ld / "fb-turn1.jsonl").write_text("\n".join([
            FALLBACK.replace("2026-09-25T18:16:34.204Z", "2026-12-25T11:05:00.000Z"),
            assistant("claude-opus-4-8", "2026-12-25T11:05:05.000Z",
                      requested="claude-opus-4-8"),
        ]) + "\n", encoding="utf-8")
        probs = run_lane_check_json()
        check("fallback (turn-1, requested follows): still reported",
              len(probs) == 1 and "refusal" in probs[0], True)

        # (c) later refusal fallback after an explicit --model claude-opus-5-5 request
        clear_lane_dir()
        explicit_fb = json.dumps({
            "type": "system", "subtype": "model_refusal_fallback", "level": "warning",
            "timestamp": "2026-12-25T11:10:30.000Z", "trigger": "refusal",
            "direction": "retry", "scope": "session",
            "originalModel": "claude-opus-5-5", "fallbackModel": "claude-opus-4-8",
            "apiRefusalCategory": "cyber",
        })
        (ld / "fb-after-explicit.jsonl").write_text("\n".join([
            assistant("claude-opus-5-5", "2026-12-25T11:10:00.000Z",
                      requested="claude-opus-5-5"),
            explicit_fb,
            assistant("claude-opus-4-8", "2026-12-25T11:11:00.000Z",
                      requested="claude-opus-4-8"),
        ]) + "\n", encoding="utf-8")
        probs = run_lane_check_json()
        check("fallback after explicit request: still reported with refusal",
              len(probs) == 1 and "refusal" in probs[0] and "claude-opus-4-8" in probs[0],
              True)

        # (c2) later refusal fallback after explicit request onto the configured family
        clear_lane_dir()
        explicit_fb_to_fable = json.dumps({
            "type": "system", "subtype": "model_refusal_fallback", "level": "warning",
            "timestamp": "2026-12-25T11:15:30.000Z", "trigger": "refusal",
            "direction": "retry", "scope": "session",
            "originalModel": "claude-opus-5-5", "fallbackModel": "claude-fable-5-2",
            "apiRefusalCategory": "cyber",
        })
        (ld / "fb-to-configured.jsonl").write_text("\n".join([
            assistant("claude-opus-5-5", "2026-12-25T11:15:00.000Z",
                      requested="claude-opus-5-5"),
            explicit_fb_to_fable,
            assistant("claude-fable-5-2", "2026-12-25T11:16:00.000Z",
                      requested="claude-fable-5-2"),
        ]) + "\n", encoding="utf-8")
        probs = run_lane_check_json()
        check("fallback after explicit request onto configured family: still reported",
              len(probs) == 1 and "refusal" in probs[0] and "claude-fable-5-2" in probs[0],
              True)

        # (d) requestedModel differs from actual message.model (no refusal event)
        clear_lane_dir()
        (ld / "req-mismatch.jsonl").write_text(
            assistant("claude-opus-4-8", "2026-12-25T11:20:00.000Z",
                      requested="claude-opus-5-5") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("requested != actual: reported and names both models",
              len(probs) == 1
              and "claude-opus-5-5" in probs[0]
              and "claude-opus-4-8" in probs[0]
              and "nothing on this box asked" not in probs[0],
              True)

        # (d2) requestedModel differs from actual even when actual matches configured
        clear_lane_dir()
        (ld / "req-mismatch-cfg.jsonl").write_text(
            assistant("claude-fable-5-2", "2026-12-25T11:25:00.000Z",
                      requested="claude-opus-5-5") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("requested != actual (actual matches config): still reported",
              len(probs) == 1
              and "claude-opus-5-5" in probs[0]
              and "claude-fable-5-2" in probs[0],
              True)

        # (e) silent mid-session switch without /model (requested follows switch)
        clear_lane_dir()
        (ld / "mid-switch.jsonl").write_text("\n".join([
            assistant("claude-fable-5-1", "2026-12-25T11:30:00.000Z",
                      requested="claude-fable-5-1"),
            assistant("claude-opus-5-5", "2026-12-25T11:31:00.000Z",
                      requested="claude-opus-5-5"),
        ]) + "\n", encoding="utf-8")
        probs = run_lane_check_json()
        check("mid-session switch without /model: still reported",
              len(probs) == 1 and "claude-opus-5-5" in probs[0], True)

        # (f) turn-scoped model_fallback event invalidates start-of-session choice
        clear_lane_dir()
        (ld / "turn-fallback.jsonl").write_text("\n".join([
            json.dumps({
                "type": "system", "subtype": "model_fallback", "level": "warning",
                "timestamp": "2026-12-25T11:35:00.000Z", "trigger": "overloaded",
            }),
            assistant("claude-opus-5-5", "2026-12-25T11:35:05.000Z",
                      requested="claude-opus-5-5"),
        ]) + "\n", encoding="utf-8")
        probs = run_lane_check_json()
        check("model_fallback event: still reported",
              len(probs) == 1 and "claude-opus-5-5" in probs[0], True)

        # 4.3 Older transcript with no requestedModel: states configured, actual,
        # and session without claiming that nobody chose it.
        clear_lane_dir()
        (ld / "no-request.jsonl").write_text(
            assistant("claude-opus-5-5", "2026-12-25T12:00:00.000Z") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("no request record: reported with configured, actual, session",
              len(probs) == 1
              and "`fable`" in probs[0]
              and "`claude-opus-5-5`" in probs[0]
              and "`no-request.jsonl`" in probs[0],
              True)
        check("no request record: does not claim nobody asked",
              len(probs) == 1 and "nothing on this box asked" not in probs[0],
              True)
        # Once-per-session still holds on the updated wording
        check("no request record: second run is silent (once per session)",
              run_lane_check_json(), [])

        # 4.4 Loam-launched sessions disagreeing with profile are STILL reported
        # even when requestedModel == message.model from the first turn.
        # (a) Broker session with model=None (default lane model expected)
        clear_lane_dir()
        (root / "broker2" / "broker-default.json").write_text(
            json.dumps({"agent": "lane", "model": None}), encoding="utf-8",
        )
        (ld / "broker-default.jsonl").write_text(
            assistant("claude-opus-5-5", "2026-12-25T12:10:00.000Z",
                      requested="claude-opus-5-5") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("Loam broker session (model=None) on wrong model: still reported",
              len(probs) == 1 and "claude-opus-5-5" in probs[0], True)
        (root / "broker2" / "broker-default.json").unlink()

        # (b) Broker session with model="opus" that actually ran haiku
        clear_lane_dir()
        (root / "broker2" / "broker-wrong.json").write_text(
            json.dumps({"agent": "lane", "model": "opus"}), encoding="utf-8",
        )
        (ld / "broker-wrong.jsonl").write_text(
            assistant("claude-haiku-4-5-20251001", "2026-12-25T12:15:00.000Z",
                      requested="claude-haiku-4-5-20251001") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("Loam broker session (model='opus') ran haiku: still reported",
              len(probs) == 1 and "claude-haiku-4-5-20251001" in probs[0], True)
        (root / "broker2" / "broker-wrong.json").unlink()

        # (c) Wake-launched session logged in logs/wake-lane.jsonl
        clear_lane_dir()
        (logs_dir / "wake-lane.jsonl").write_text(
            json.dumps({"lane": "reflection", "model": "opus",
                        "session_id": "wake-wrong", "ok": True}) + "\n",
            encoding="utf-8",
        )
        (ld / "wake-wrong.jsonl").write_text(
            assistant("claude-opus-5-5", "2026-12-25T12:20:00.000Z",
                      requested="claude-opus-5-5") + "\n",
            encoding="utf-8",
        )
        probs = run_lane_check_json()
        check("Loam wake session on wrong model: still reported",
              len(probs) == 1 and "claude-opus-5-5" in probs[0], True)
        (logs_dir / "wake-lane.jsonl").unlink()
    finally:
        loam_broker.SESSION_DIR = saved_broker_2
        if saved_logs is not None:
            loam_session.LOGS_DIR = saved_logs
        (lane / "agent.json").unlink(missing_ok=True)
        clear_lane_dir()
finally:
    loam_session.SESSIONS_DIR = saved
    shutil.rmtree(root, ignore_errors=True)

print()
print("FAILURES:", results.count(False))
sys.exit(1 if False in results else 0)
