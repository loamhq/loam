#!/usr/bin/env python3
"""Exercise per-conversation file accounting and cleanup for Antigravity engineer jobs."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-agy-files-"))
HOME = TMP / "antigravity-cli"
JOBS = TMP / "jobs"
REVIEWS = TMP / "reviewer-runs"     # bin/review's run directories
os.environ["LOAM_AGY_CLI_HOME"] = str(HOME)
os.environ["LOAM_AGY_JOB_ROOTS"] = os.pathsep.join((str(JOBS), str(REVIEWS)))
os.environ["LOAM_PROVIDER_MEMORY_BASELINE"] = str(TMP / "baseline.json")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_agy_files as af  # noqa: E402
import loam_agy_job as aj  # noqa: E402
import loam_engineer as eng  # noqa: E402
import loam_provider_memory as pm  # noqa: E402

fails = 0
DAY = 86400
NOW = time.time()


def check(label: str, got, want) -> None:
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label:64} {got!r}"[:240]
          + ("" if ok else f"   want {want!r}"))


def load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def conversation(cid: str) -> None:
    """A conversation's files as agy 1.5.9 / 1.6.4 leaves them."""
    (HOME / "conversations" / f"{cid}.db").write_text("x")
    (HOME / "brain" / cid).mkdir(parents=True)
    (HOME / "brain" / cid / "notes.md").write_text("x")
    (HOME / "annotations" / f"{cid}.pbtxt").write_text("plan_execute:true")
    con = sqlite3.connect(HOME / "conversation_summaries.db")
    con.execute("INSERT INTO conversation_summaries (conversation_id, title) VALUES (?, ?)",
                (cid, cid))
    con.execute("INSERT INTO conversations_fts (conversation_id, title, user_body) "
                "VALUES (?, ?, ?)", (cid, cid, "body"))
    con.execute("INSERT INTO conversation_parents VALUES (?, ?)", (cid, "root-" + cid))
    con.commit()
    con.close()


def a_job(job_id: str, conv: str | None, finished: float | None,
          implicit: list[str] = (), runtime: str = "antigravity") -> Path:
    d = JOBS / job_id
    d.mkdir(parents=True)
    (d / "runtime").write_text(runtime + "\n")
    if conv:
        (d / "session-id").write_text(conv + "\n")
    if finished is not None:
        (d / "result.json").write_text(json.dumps({"finished": af.iso(finished)}))
    if implicit:
        af.write_record(d, {"conversations": [conv], "implicit": list(implicit)})
    return d


def rows(table: str, column: str = "conversation_id") -> set[str]:
    con = sqlite3.connect(HOME / "conversation_summaries.db")
    try:
        return {r[0] for r in con.execute(f"SELECT {column} FROM {table}")}
    finally:
        con.close()


job = load("engineer_job_under_test_agy_files", AGENTS / "bin" / "engineer-job")

try:
    for sub in ("conversations", "brain", "implicit", "annotations"):
        (HOME / sub).mkdir(parents=True)
    con = sqlite3.connect(HOME / "conversation_summaries.db")
    con.executescript(
        "CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, "
        "title text NOT NULL DEFAULT '');"
        "CREATE VIRTUAL TABLE conversations_fts USING fts5(conversation_id UNINDEXED, "
        "title, user_body);"
        "CREATE TABLE conversation_parents (conversation_id TEXT PRIMARY KEY, "
        "parent_id TEXT NOT NULL) WITHOUT ROWID;")
    con.close()

    for cid in ("OLD", "NEW", "CHAIN", "RUNNING", "PERSONA"):
        conversation(cid)
    for name in ("old-1.pb", "old-2.pb", "persona.pb"):
        (HOME / "implicit" / name).write_text("x")

    a_job("20261101-000000-00000001", "OLD", NOW - 8 * DAY, ["old-1.pb", "old-2.pb"])
    a_job("20261112-000000-00000002", "NEW", NOW - 3 * DAY)
    a_job("20261101-000000-00000003", "CHAIN", NOW - 10 * DAY)
    a_job("20261113-000000-00000004", "CHAIN", NOW - 2 * DAY)   # its continuation
    a_job("20261101-000000-00000005", "RUNNING", None)          # no verdict
    a_job("20261101-000000-00000006", "CLAUDE-SESSION", NOW - 30 * DAY,
          runtime="claude")

    check("jobs: only Antigravity jobs", sorted(r["dir"].name for r in af.jobs()),
          ["20261101-000000-00000001", "20261101-000000-00000003",
           "20261101-000000-00000005", "20261112-000000-00000002",
           "20261113-000000-00000004"])
    check("owned: every conversation a job names, finished or not",
          af.owned()[0], {"OLD", "NEW", "CHAIN", "RUNNING"})
    check("due: only the one whose every job is over a week old",
          sorted(af.due(af.jobs(), NOW)), ["OLD"])
    check("due: the chain once its last job is a week old",
          sorted(af.due(af.jobs(), NOW + 6 * DAY)), ["CHAIN", "NEW", "OLD"])

    dry = af.clear(NOW, dry=True)
    check("dry run: says what would go, removes nothing",
          ([r["conversation"] for r in dry],
           (HOME / "conversations" / "OLD.db").exists()), (["OLD"], True))

    done = af.clear(NOW)
    check("clear: one conversation, no error",
          [(r["conversation"], r["error"]) for r in done], [("OLD", None)])
    check("clear: its .db, brain, annotation and attributed implicit files gone",
          sorted(done[0]["removed"]),
          ["annotations/OLD.pbtxt", "brain/OLD", "conversations/OLD.db",
           "implicit/old-1.pb", "implicit/old-2.pb"])
    check("clear: annotations for kept conversations stay",
          sorted(p.stem for p in (HOME / "annotations").iterdir()),
          ["CHAIN", "NEW", "PERSONA", "RUNNING"])
    check("clear: its summary, search and parent rows gone",
          ("OLD" in rows("conversation_summaries"), "OLD" in rows("conversations_fts"),
           "OLD" in rows("conversation_parents"), done[0]["rows"]),
          (False, False, False, 3))
    check("clear: every other conversation untouched",
          sorted(p.stem for p in (HOME / "conversations").iterdir()),
          ["CHAIN", "NEW", "PERSONA", "RUNNING"])
    check("clear: other rows untouched",
          rows("conversation_summaries"), {"NEW", "CHAIN", "RUNNING", "PERSONA"})
    check("clear: a persona's implicit file untouched",
          sorted(p.name for p in (HOME / "implicit").iterdir()), ["persona.pb"])
    rec = af.read_record(JOBS / "20261101-000000-00000001")
    check("clear: recorded in the job's antigravity.json",
          rec["cleared"]["conversations"], ["OLD"])
    check("clear: never twice", af.clear(NOW), [])

    # A chain: both its jobs record it.
    done = af.clear(NOW + 6 * DAY)
    check("a chain cleared once its last job is a week old",
          sorted(r["conversation"] for r in done), ["CHAIN", "NEW"])
    check("...recorded by both its jobs",
          [af.read_record(JOBS / j)["cleared"]["conversations"]
           for j in ("20261101-000000-00000003", "20261113-000000-00000004")],
          [["CHAIN"], ["CHAIN"]])
    check("the running job's and the persona's stay",
          sorted(p.stem for p in (HOME / "conversations").iterdir()),
          ["PERSONA", "RUNNING"])

    # -- the reviewer's runs ---------------------------------------------------
    check("the reviewer's runs are a root the clearing reads, live",
          (lambda: (os.environ.pop("LOAM_AGY_JOB_ROOTS"),
                    af.lc.REVIEWER_STATE / "runs" in af.job_roots(),
                    os.environ.__setitem__("LOAM_AGY_JOB_ROOTS", os.pathsep.join(
                        (str(JOBS), str(REVIEWS)))))[1])(), True)
    conversation("REVIEW")
    run = REVIEWS / "20261105-042000"
    run.mkdir(parents=True)
    (run / "runtime").write_text("antigravity\n")
    (run / "run.json").write_text(json.dumps({"run": run.name,
                                              "finished": af.iso(NOW - 8 * DAY)}))
    af.write_record(run, {"conversations": ["REVIEW"], "implicit": []})
    fresh = REVIEWS / "20261114-042000"
    fresh.mkdir(parents=True)
    (fresh / "runtime").write_text("antigravity\n")
    (fresh / "run.json").write_text(json.dumps({"finished": af.iso(NOW - 1 * DAY)}))
    af.write_record(fresh, {"conversations": ["REVIEW2"]})
    conversation("REVIEW2")
    claude_run = REVIEWS / "20261101-042000"           # a Claude Code run: no runtime file
    claude_run.mkdir(parents=True)
    (claude_run / "run.json").write_text(json.dumps({"finished": af.iso(NOW - 30 * DAY)}))
    check("a reviewer run on Antigravity is read as a job, its run.json the verdict",
          sorted((r["dir"].name, r["conversations"], r["finished"] is not None)
                 for r in af.jobs() if r["dir"].parent == REVIEWS),
          [("20261105-042000", ["REVIEW"], True), ("20261114-042000", ["REVIEW2"], True)])
    done = af.clear(NOW)
    check("a reviewer run's conversation is cleared a week after the run, a fresh one kept",
          [(r["conversation"], r["error"]) for r in done], [("REVIEW", None)])
    check("...its .db and brain gone, and recorded in its antigravity.json",
          ((HOME / "conversations" / "REVIEW.db").exists(),
           (HOME / "brain" / "REVIEW").exists(),
           (HOME / "conversations" / "REVIEW2.db").exists(),
           af.read_record(run)["cleared"]["conversations"]),
          (False, False, True, ["REVIEW"]))
    shutil.rmtree(REVIEWS)
    for cid in ("REVIEW2",):
        (HOME / "conversations" / f"{cid}.db").unlink()
        shutil.rmtree(HOME / "brain" / cid)
        con = sqlite3.connect(HOME / "conversation_summaries.db")
        for table, column in af.SUMMARY_TABLES:
            con.execute(f'DELETE FROM "{table}" WHERE "{column}" = ?', (cid,))
        con.commit()
        con.close()

    # -- continue_job of a cleared job ---------------------------------------
    proj = eng.Project("p", TMP / "canon", JOBS, platform=False,
                       record={"runtime": "antigravity"})
    old = aj.CONVERSATIONS
    aj.CONVERSATIONS = HOME / "conversations"
    try:
        sid, refusal = job.resolve_continuation(proj, "20261101-000000-00000001")
        check("continue_job of a cleared job: refused, and said why",
              (sid, "was cleared on" in (refusal or ""),
               "kept a week" in (refusal or ""), "without `continue_job`" in (refusal or "")),
              (None, True, True, True))
    finally:
        aj.CONVERSATIONS = old

    # -- attribution ---------------------------------------------------------
    for db in (HOME / "conversations").iterdir():      # written a while ago
        os.utime(db, (NOW - 3600, NOW - 3600))
    before = af.snapshot()
    time.sleep(1.2)
    (HOME / "implicit" / "job.pb").write_text("x")
    (HOME / "conversations" / "J.db").write_text("x")
    rec = af.attribute(before, ["J"])
    check("attribute: a new implicit file, nothing else written: the job's",
          (rec["conversations"], rec["implicit"], "implicit_note" in rec),
          (["J"], ["job.pb"], False))
    before = af.snapshot()
    time.sleep(1.2)
    (HOME / "implicit" / "maybe.pb").write_text("x")
    (HOME / "conversations" / "J2.db").write_text("x")
    os.utime(HOME / "conversations" / "PERSONA.db")      # a persona wrote meanwhile
    rec = af.attribute(before, ["J2"])
    check("attribute: a persona's conversation written too: none attributed",
          (rec["implicit"], "PERSONA" in rec.get("implicit_note", "")), ([], True))

    # -- the memory check ----------------------------------------------------
    pm.BASELINE = TMP / "baseline.json"
    counts, grew = pm.check()
    base = dict(counts)
    check("memory check: the running job's conversation is not counted",
          (counts["antigravity brain entries"],
           counts["antigravity conversation summaries"]), (1, 1))   # PERSONA only
    a_job("20261115-000000-00000007", "JOB2", None)
    conversation("JOB2")
    counts, grew = pm.check()
    check("memory check: a new engineer job's conversation posts nothing",
          ([g for g in grew if g.startswith("antigravity")],
           counts["antigravity brain entries"]), ([], 1))
    conversation("PERSONA2")
    (HOME / "implicit" / "persona2.pb").write_text("x")
    counts, grew = pm.check()
    check("memory check: a persona's new conversation posts nothing either "
          "(2026-11-16, working state)", [g for g in grew if g.startswith("antigravity")], [])
    seen = json.loads(pm.BASELINE.read_text())
    check("...and its baseline is kept current",
          seen["antigravity brain entries"], counts["antigravity brain entries"])
    (HOME / "media_cas" / "cas").mkdir(parents=True)
    (HOME / "media_cas" / "cas" / "blob").write_bytes(b"cached-media")
    counts, grew = pm.check()
    check("memory check: known agy 1.6.x media_cas cache does not count or alert",
          ([g for g in grew if g.startswith("antigravity")],
           counts["antigravity other entries"]), ([], 0))
    # Populated annotations folder (already holding PERSONA/PERSONA2/RUNNING/JOB2
    # .pbtxt files) does not count or alert, and a saved baseline that had counted
    # it falls back to 0 silently.
    seen = json.loads(pm.BASELINE.read_text())
    seen["antigravity other entries"] = 1
    pm.BASELINE.write_text(json.dumps(seen))
    counts, grew = pm.check()
    check("memory check: populated annotations folder does not count or alert, "
          "and saved baseline falls back to 0 silently",
          ([g for g in grew if g.startswith("antigravity")],
           counts["antigravity other entries"],
           json.loads(pm.BASELINE.read_text())["antigravity other entries"]),
          ([], 0, 0))
    (HOME / "novel_store" / "sub").mkdir(parents=True)
    counts, grew = pm.check()
    check("memory check: an empty unfamiliar directory tree does not count or alert",
          ([g for g in grew if g.startswith("antigravity")],
           counts["antigravity other entries"]), ([], 0))
    # Transition: a saved baseline that already counted the empty folder falls
    # back to 0 without alerting, then alerts if it later gets a non-empty file.
    seen = json.loads(pm.BASELINE.read_text())
    seen["antigravity other entries"] = 1
    pm.BASELINE.write_text(json.dumps(seen))
    counts, grew = pm.check()
    check("memory check: saved baseline with empty folder follows down to 0 silently",
          ([g for g in grew if g.startswith("antigravity")],
           json.loads(pm.BASELINE.read_text())["antigravity other entries"]),
          ([], 0))
    (HOME / "novel_store" / "sub" / "empty.bin").write_bytes(b"")
    counts, grew = pm.check()
    check("memory check: zero-byte file in unfamiliar tree still does not alert",
          ([g for g in grew if g.startswith("antigravity")],
           counts["antigravity other entries"]), ([], 0))
    (HOME / "novel_store" / "sub" / "blob").write_bytes(b"hello")
    counts, grew = pm.check()
    agy_grew = [g for g in grew if g.startswith("antigravity")]
    check("memory check: a populated unfamiliar store alerts with new wording naming it",
          agy_grew,
          ["antigravity other entries: 1, was 0 (novel_store). An unfamiliar store "
           "appeared or grew in Antigravity's folder and is worth a look "
           "(lib/loam_provider_memory.py)."])
    counts, grew = pm.check()
    check("...once", [g for g in grew if g.startswith("antigravity")], [])
    del base

    # Other conversations expire after a week idle.
    def age(path: Path, days: float) -> None:
        when = NOW - days * DAY
        for p in [path, *path.rglob("*")] if path.is_dir() else [path]:
            os.utime(p, (when, when))

    for cid in ("IDLE", "RESUMED", "BUSY"):
        conversation(cid)
        age(HOME / "conversations" / f"{cid}.db", 20)
        age(HOME / "brain" / cid, 20)
        age(HOME / "annotations" / f"{cid}.pbtxt", 20)
    # Begun three weeks ago, resumed two days ago: the turn wrote its .db.
    age(HOME / "conversations" / "RESUMED.db", 2)
    # A summary row whose conversation's files are already gone.
    con = sqlite3.connect(HOME / "conversation_summaries.db")
    con.execute("INSERT INTO conversation_summaries (conversation_id, title) "
                "VALUES ('ORPHAN', 'x')")
    con.commit()
    con.close()
    for name, days in (("stale.pb", 9), ("young.pb", 3)):
        (HOME / "implicit" / name).write_text("x")
        age(HOME / "implicit" / name, days)
    a_job("20261101-000000-00000008", "JOBIDLE", NOW - 2 * DAY, ["jobs-own.pb"])
    (HOME / "implicit" / "jobs-own.pb").write_text("x")
    age(HOME / "implicit" / "jobs-own.pb", 20)
    conversation("JOBIDLE")
    age(HOME / "conversations" / "JOBIDLE.db", 20)
    age(HOME / "brain" / "JOBIDLE", 20)
    age(HOME / "annotations" / "JOBIDLE.pbtxt", 20)

    real_running = af.running
    af.running = lambda: {"BUSY"}           # an agy process is on it
    try:
        due_idle = af.idle(af.jobs(), NOW)
        check("idle: a week untouched, no job names it, nothing running on it",
              sorted(due_idle), ["IDLE", "ORPHAN"])
        dry = af.clear(NOW, dry=True)
        check("idle: the dry run says so and removes nothing",
              ([r["conversation"] for r in dry],
               (HOME / "conversations" / "IDLE.db").exists()),
              (["IDLE", "ORPHAN", None], True))
        done = af.clear(NOW)
        by = {r["conversation"]: r for r in done}
        check("idle: the idle conversation's .db, brain and annotation go, and its rows",
              (sorted(by["IDLE"]["removed"]), by["IDLE"]["rows"], by["IDLE"]["error"],
               "IDLE" in rows("conversation_summaries"), "IDLE" in rows("conversations_fts"),
               "IDLE" in rows("conversation_parents")),
              (["annotations/IDLE.pbtxt", "brain/IDLE", "conversations/IDLE.db"],
               3, None, False, False, False))
        check("idle: annotations for kept conversations stay",
              sorted(p.stem for p in (HOME / "annotations").iterdir()
                     if p.stem in ("IDLE", "RESUMED", "BUSY", "JOBIDLE")),
              ["BUSY", "JOBIDLE", "RESUMED"])
        check("idle: a summary row with no files left goes too",
              ("ORPHAN" in rows("conversation_summaries"), by["ORPHAN"]["rows"]), (False, 1))
        check("idle: resumed within the week, running now, or a job's: all stay",
              sorted(p.stem for p in (HOME / "conversations").iterdir()
                     if p.stem in ("RESUMED", "BUSY", "JOBIDLE")),
              ["BUSY", "JOBIDLE", "RESUMED"])
        check("idle: a week-old implicit file no job names goes; a young one "
              "and a job's stay",
              (by[None]["removed"], sorted(p.name for p in (HOME / "implicit").iterdir()
                                           if p.name in ("young.pb", "jobs-own.pb"))),
              (["implicit/stale.pb"], ["jobs-own.pb", "young.pb"]))
        check("idle: a second pass clears nothing", af.clear(NOW), [])
        af.running = lambda: set()
        done = af.clear(NOW + 4 * DAY)
        check("idle: four days on, only the one whose process ended goes",
              [r["conversation"] for r in done if r["conversation"]], ["BUSY"])
        done = af.clear(NOW + 5.1 * DAY)
        check("idle: the resumed one goes a week after its last turn; the "
              "job's a week after its job",
              sorted(r["conversation"] for r in done if r["conversation"]),
              ["JOBIDLE", "RESUMED"])
    finally:
        af.running = real_running
    check("running: reads --conversation off the process table",
          isinstance(af.running(), set), True)

    # -- the thread engine starts a fresh session for a cleared one ----------
    import loam_thread_engine as te  # noqa: E402
    import loam_threads as threads_mod  # noqa: E402

    class Live:
        thread_id = "LIVE-CONV"

    class Broker:
        sessions = {"S-live": Live()}

    conversation("LIVE-CONV")
    engine = te.ThreadEngine.__new__(te.ThreadEngine)
    engine.broker = Broker()
    turn = type("T", (), {"thread_id": "t-1", "persona": "probe1"})()
    saved_for, saved_dir = threads_mod.session_for, te.cfg.SESSION_DIR
    te.cfg.SESSION_DIR = TMP / "broker-sessions"
    te.cfg.SESSION_DIR.mkdir()
    (te.cfg.SESSION_DIR / "S-disk.json").write_text(json.dumps(
        {"provider": "antigravity", "thread_id": "IDLE"}))
    try:
        threads_mod.session_for = lambda t, p: {"session_id": "S-live",
                                                "engine": "antigravity"}
        check("engine: a kept session whose conversation is there resumes",
              engine.agy_conversation_gone(turn, "antigravity"), None)
        threads_mod.session_for = lambda t, p: {"session_id": "S-disk",
                                                "engine": "antigravity"}
        check("engine: one whose conversation was cleared starts fresh",
              engine.agy_conversation_gone(turn, "antigravity"), "IDLE")
        check("engine: another provider is never asked",
              engine.agy_conversation_gone(turn, "codex"), None)

        # -- poisoned trajectory detection (2026-11-30) ------------------------
        def write_steps_db(cid: str, rows: list[tuple[int, int, bytes]]) -> None:
            db_path = af.root() / "conversations" / f"{cid}.db"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(db_path))
            con.execute("CREATE TABLE steps (idx integer PRIMARY KEY, step_type integer, step_payload blob)")
            con.executemany("INSERT INTO steps VALUES (?, ?, ?)", rows)
            con.commit()
            con.close()

        # Protobuf field 24 (tag 0xc2 0x01) holding sub 4=1 (hidden/retried) vs sub 5=1 (terminal).
        hidden_sub = b"\x20\x01"   # field 4 varint 1
        terminal_sub = b"\x28\x01"  # field 5 varint 1
        hidden_payload = b"\xc2\x01" + bytes([len(hidden_sub)]) + hidden_sub
        terminal_payload = b"\xc2\x01" + bytes([len(terminal_sub)]) + terminal_sub

        write_steps_db("OK-RETRIED", [(0, 14, b""), (29, 17, hidden_payload), (30, 15, b"")])
        write_steps_db("POISONED", [(0, 14, b""), (38, 17, terminal_payload), (41, 15, b"")])
        check("has_terminal_error: missing DB is False",
              af.has_terminal_error("NO-SUCH-DB"), False)
        check("has_terminal_error: retried ModelOutputError (sub 4=1) is False",
              af.has_terminal_error("OK-RETRIED"), False)
        check("has_terminal_error: terminal error step (sub 5=1) is True",
              af.has_terminal_error("POISONED"), True)

        (te.cfg.SESSION_DIR / "S-ok.json").write_text(json.dumps(
            {"provider": "antigravity", "thread_id": "OK-RETRIED",
             "turns": [{"subtype": "success"}]}))
        (te.cfg.SESSION_DIR / "S-poisoned-db.json").write_text(json.dumps(
            {"provider": "antigravity", "thread_id": "POISONED",
             "turns": [{"subtype": "error_during_execution"}]}))
        (te.cfg.SESSION_DIR / "S-poisoned-turn.json").write_text(json.dumps(
            {"provider": "antigravity", "thread_id": "OK-RETRIED",
             "turns": [{"subtype": "error_during_execution", "poisoned": True,
                        "error": "NOT_FOUND (code 404): Requested entity was not found."}]}))

        threads_mod.session_for = lambda t, p: {"session_id": "S-ok", "engine": "antigravity"}
        check("engine: healthy Antigravity conversation is not poisoned",
              engine.agy_conversation_poisoned(turn, "antigravity"), None)
        threads_mod.session_for = lambda t, p: {"session_id": "S-poisoned-db", "engine": "antigravity"}
        check("engine: DB with terminal error step triggers fresh start",
              (engine.agy_conversation_poisoned(turn, "antigravity") or (None,))[0], "POISONED")
        threads_mod.session_for = lambda t, p: {"session_id": "S-poisoned-turn", "engine": "antigravity"}
        check("engine: session whose last turn was poisoned triggers fresh start",
              (engine.agy_conversation_poisoned(turn, "antigravity") or (None,))[0], "OK-RETRIED")
        check("engine: poisoned check ignores other providers",
              engine.agy_conversation_poisoned(turn, "codex"), None)
    finally:
        threads_mod.session_for, te.cfg.SESSION_DIR = saved_for, saved_dir

    # -- cli-*.log pruning (age + size cap, never touching other files) ------
    log_dir = HOME / "log"
    log_dir.mkdir(parents=True)

    def make_log(name: str, size: int, age_days: float) -> Path:
        p = log_dir / name
        p.write_bytes(b"x" * size)
        when = NOW - age_days * DAY
        os.utime(p, (when, when))
        return p

    # Non-cli files, directories, and symlinks must never be touched.
    make_log("acp-server-20261201_000000.log", 500, 30)
    make_log("other.txt", 500, 30)
    (log_dir / "cli-dir.log").mkdir()
    target_outside = TMP / "outside.log"
    target_outside.write_bytes(b"z" * 100)
    (log_dir / "cli-symlink.log").symlink_to(target_outside)

    # cli-*.log files: two older than 3 days, three within 3 days totaling 300 bytes.
    make_log("cli-20261201_000001.log", 100, 10)
    make_log("cli-20261210_000002.log", 100, 4)
    make_log("cli-20261214_000003.log", 100, 2.5)
    make_log("cli-20261215_000004.log", 100, 1.5)
    make_log("cli-20261216_000005.log", 100, 0.5)

    # Dry run with max_bytes=250: 2 old + 1 oldest young (to get <= 250) = 3 removed, 2 kept.
    dry_logs = af.clear_logs(NOW, dry=True, keep_days=3, max_bytes=250)
    check("clear_logs dry run: reports age + size removals, deletes nothing",
          (len(dry_logs), dry_logs[0]["kind"], dry_logs[0]["removed_count"],
           dry_logs[0]["removed_bytes"], dry_logs[0]["kept_count"],
           dry_logs[0]["kept_bytes"], (log_dir / "cli-20261201_000001.log").exists()),
          (1, "cli_logs", 3, 300, 2, 200, True))

    # Real run with max_bytes=250.
    done_logs = af.clear_logs(NOW, dry=False, keep_days=3, max_bytes=250)
    check("clear_logs: removes old + oldest over cap, keeps newest within cap",
          (len(done_logs), done_logs[0]["removed_count"], done_logs[0]["removed_bytes"],
           done_logs[0]["kept_count"], done_logs[0]["kept_bytes"], done_logs[0]["error"]),
          (1, 3, 300, 2, 200, None))
    check("clear_logs: only newest cli-*.log and non-cli entries remain",
          sorted(p.name for p in log_dir.iterdir()),
          ["acp-server-20261201_000000.log", "cli-20261215_000004.log",
           "cli-20261216_000005.log", "cli-dir.log", "cli-symlink.log", "other.txt"])
    check("clear_logs: symlink target untouched", target_outside.exists(), True)
    check("clear_logs: second pass is a no-op",
          af.clear_logs(NOW, dry=False, keep_days=3, max_bytes=250), [])

    # Verify clear() itself invokes clear_logs() with defaults.
    make_log("cli-20261101_000000.log", 50, 20)
    via_clear = af.clear(NOW)
    log_rows = [r for r in via_clear if r.get("kind") == "cli_logs"]
    check("clear: invokes clear_logs for stale cli-*.log",
          (len(log_rows), log_rows[0]["removed_count"],
           (log_dir / "cli-20261101_000000.log").exists()),
          (1, 1, False))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{'OK' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
