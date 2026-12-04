#!/usr/bin/env python3
"""Verify app error handoff validation, serialization, prompt rendering, and routing."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-err-handoff-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "attention")
for who in ("ada", "juno", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "display": who.capitalize()}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)
(TMP / "vault" / "Private note.md").write_text("TOP SECRET VAULT CONTENT NEVER ATTACH")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_threads as threads  # noqa: E402
import loam_attention as attention  # noqa: E402

cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
attention.persona = lambda: "juno"

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine

results = []


def check(label, cond, detail=""):
    ok = bool(cond)
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + ("" if ok else f"  ({detail})"))


def expect_error(label, fn, status=400):
    try:
        fn()
    except threads.ThreadError as exc:
        check(label, exc.status == status, f"got status {exc.status}: {exc}")
        return
    check(label, False, "did not raise ThreadError")


# 1. Normalization, redaction, bounds, version stamping
expect_error("rejects non-dict error_handoff", lambda: threads.normalize_error_handoff("nope"))
expect_error("rejects empty message", lambda: threads.normalize_error_handoff({"message": "   "}))

manifest_version = json.loads((AGENTS / "manifest.json").read_text())["version"]
norm = threads.normalize_error_handoff({
    "message": " /etc/passwd cannot be opened: outside Files' roots.\r\n ",
    "page": "Thread\nwith newline",
    "route": "/threads/t-abc",
    "surface": "thread-banner",
    "action": 'Tapped link "/etc/passwd"',
    "request": {
        "method": "get",
        "path": "https://evil.example/api/files/resolve?ref=%2Fetc%2Fpasswd&token=s3cr3t&api_key=xyz&state=abc",
        "status": 403,
    },
    "occurred_at": "2026-12-04T17:30:12.456Z",
    "first_seen_at": "2026-12-04T17:28:01.999Z",
    "session_count": 8,
    "agent": "IRIS",
    "detail": "raw --> comment breaker",
})
check("normalizes message & line endings", norm["message"] == "/etc/passwd cannot be opened: outside Files' roots.", norm)
check("flattens inline page field", norm["page"] == "Thread with newline", norm["page"])
check("uppercases method", norm["request"]["method"] == "GET", norm["request"])
check("strips origin & redacts secret query params",
      norm["request"]["path"].startswith("/api/files/resolve?")
      and "s3cr3t" not in norm["request"]["path"]
      and "xyz" not in norm["request"]["path"]
      and "evil.example" not in norm["request"]["path"]
      and "ref=%2Fetc%2Fpasswd" in norm["request"]["path"],
      norm["request"]["path"])
check("strips milliseconds from occurred_at", norm["occurred_at"] == "2026-12-04T17:30:12Z", norm["occurred_at"])
check("strips milliseconds from first_seen_at", norm["first_seen_at"] == "2026-12-04T17:28:01Z", norm["first_seen_at"])
check("stamps running Loam version from manifest when omitted", norm["version"] == manifest_version, norm.get("version"))
check("preserves repeat count", norm["session_count"] == 8, norm["session_count"])
check("clamps huge session_count", threads.normalize_error_handoff({"message": "x", "session_count": 999999})["session_count"] == 10000)
check("caps message length at 1500", len(threads.normalize_error_handoff({"message": "a" * 3000})["message"]) == 1500)
check("lowercases & resolves agent id", norm["agent"] == "iris", norm["agent"])

# 2. Markdown serialization round-trip & safe comment escaping
meta = threads.create("iris", "Scratch error check")
msg = threads.append(meta["id"], threads.OWNER, "You asked Iris about an error", error_handoff=norm)
_, parsed_msgs, rec_path = threads.read(meta["id"])
raw_md = rec_path.read_text(encoding="utf-8")
check("markdown body stays calm (no JSON dump outside comment)",
      raw_md.strip().endswith("You asked Iris about an error"), raw_md[-200:])
check("escapes --> inside loam metadata comment", "raw --> comment" not in raw_md, raw_md)
check("round-trips error_handoff verbatim", parsed_msgs[-1].get("error_handoff") == norm, parsed_msgs[-1])

# 3. Prompt rendering for turn_prompt AND steer_prompt (shared by all provider lanes)
prompt = threads.turn_prompt(meta, "iris", parsed_msgs, fresh=True, record=parsed_msgs)
steer = threads.steer_prompt(meta, "iris", parsed_msgs, record=parsed_msgs)
for label, rendered in (("turn_prompt", prompt), ("steer_prompt", steer)):
    check(f"{label} includes handoff header", "[App error handed over by the owner]" in rendered)
    check(f"{label} includes exact error words", "/etc/passwd cannot be opened: outside Files' roots." in rendered)
    check(f"{label} includes page and route", "Thread with newline (/threads/t-abc)" in rendered)
    check(f"{label} includes surface", "- Surface: thread-banner" in rendered)
    check(f"{label} includes action", 'Tapped link "/etc/passwd"' in rendered)
    check(f"{label} includes failed request & status", "GET /api/files/resolve?" in rendered and "(status 403)" in rendered)
    check(f"{label} includes UTC timestamp & local zone", "2026-12-04T17:30:12Z" in rendered and "2026-12-04" in rendered)
    check(f"{label} includes Loam version", f"- Loam version: {manifest_version}" in rendered)
    check(f"{label} includes repeat count", "repeated 8 times" in rendered)
    check(f"{label} includes detail", "raw --> comment breaker" in rendered)
    check(f"{label} includes guidance principle", "loam-filing-a-bug-or-feature" in rendered)
    check(f"{label} attaches nothing from vault notes", "TOP SECRET VAULT CONTENT" not in rendered)

single = threads.normalize_error_handoff({"message": "Boom", "agent": "juno"})
single_block = threads.error_handoff_block(single)
check("single occurrence says first time in this session", "first time in this session" in single_block, single_block)


# 4. ThreadEngine.post_person routing, idempotency, no accidental @mention fanout, queued while busy
class FakeBroker:
    remote = False


async def test_engine():
    scheduled = []
    engine = engine_mod.ThreadEngine(FakeBroker())
    orig_schedule = engine.schedule
    def capture_schedule(turn, persist=True):
        scheduled.append((turn.thread_id, turn.persona, turn.reason))
        return orig_schedule(turn, persist=persist)
    engine.schedule = lambda turn, persist=True: scheduled.append((turn.thread_id, turn.persona, turn.reason))

    # In-thread with default iris, error mentions @ada -> must go ONLY to iris
    t1 = threads.create("iris", "Normal thread")
    m1 = engine.post_person(
        t1["id"],
        "You asked Iris about an error",
        submission_id="err_sub_1",
        error_handoff={"message": "Failed for @ada and @all", "surface": "thread-banner", "agent": "iris"},
    )
    check("in-thread handoff wakes only default agent (ignores @ada/@all in error)",
          scheduled[-1] == (t1["id"], "iris", m1["id"]) and len(scheduled) == 1, scheduled)

    # Idempotent retry with same submission_id & identical handoff
    m1_retry = engine.post_person(
        t1["id"],
        "You asked Iris about an error",
        submission_id="err_sub_1",
        error_handoff={"message": "Failed for @ada and @all", "surface": "thread-banner", "agent": "iris"},
    )
    check("idempotent retry returns prior message without rescheduling",
          m1_retry["id"] == m1["id"] and len(scheduled) == 1, (m1_retry["id"], m1["id"], len(scheduled)))

    # Different handoff with same submission_id -> 409 conflict
    expect_error(
        "mismatched error_handoff on same submission_id raises 409",
        lambda: engine.post_person(
            t1["id"],
            "You asked Iris about an error",
            submission_id="err_sub_1",
            error_handoff={"message": "Different error", "surface": "thread-banner", "agent": "iris"},
        ),
        status=409,
    )

    # Empty text defaults cleanly when error_handoff is supplied
    m2 = engine.post_person(
        t1["id"],
        "",
        error_handoff={"message": "Another error", "surface": "thread-banner"},
    )
    check("empty text defaults to calm line", m2["text"] == "You asked Iris about an error", m2["text"])

    # Unaddressed thread (default=None): joins juno without changing default or setting first_tag
    t_note = threads.create(None, "Notes")
    m_note = engine.post_person(
        t_note["id"],
        "You asked Juno about an error",
        error_handoff={"message": "Link failed", "agent": "juno"},
    )
    after_meta, after_msgs, _ = threads.read(t_note["id"])
    check("unaddressed thread wakes requested agent",
          scheduled[-1] == (t_note["id"], "juno", m_note["id"]), scheduled[-1])
    check("unaddressed thread joins agent into members", "juno" in after_meta["members"], after_meta["members"])
    check("unaddressed thread keeps default=None (no silent takeover)",
          after_meta.get("default") is None and not after_msgs[-1].get("first_tag"), after_meta)

    # While agent is ALREADY working in t1: restore real queue logic (without launching real worker)
    engine.turns[(t1["id"], "iris")] = {"started_ts": 1.0, "model": None}
    fake_worker = asyncio.Future()
    engine.workers[(t1["id"], "iris")] = fake_worker
    engine.schedule = orig_schedule
    m_busy = engine.post_person(
        t1["id"],
        "You asked Iris about an error",
        submission_id="err_busy_1",
        error_handoff={"message": "Error while Iris was working", "agent": "iris", "session_count": 2},
    )
    q = engine.queues.get((t1["id"], "iris"))
    queued_items = []
    while q and not q.empty():
        queued_items.append(q.get_nowait())
    check("error during active turn is persisted and queued without wedging",
          any(t.reason == m_busy["id"] for t in queued_items), queued_items)
    fake_worker.set_result(None)

    # Durable disk check via loam_thread_inputs
    import loam_thread_inputs as thread_inputs  # noqa: E402
    disk_items = thread_inputs.items(t1["id"], "iris")
    check("error during active turn is durably recorded in thread inputs",
          any(item.get("id") == f"{t1['id']}-{m_busy['id']}-iris" for item in disk_items), disk_items)

    # Verify submission_hash backward compatibility when error_handoff is None
    h_old = engine_mod.ThreadEngine.submission_hash("hello", [], None, None)
    h_none = engine_mod.ThreadEngine.submission_hash("hello", [], None, None, None, None)
    check("submission_hash unchanged for regular messages", h_old == h_none, (h_old, h_none))


asyncio.run(test_engine())
shutil.rmtree(TMP, ignore_errors=True)

passed = sum(results)
total = len(results)
print(f"\n{passed}/{total} passed")
if passed == total:
    print("OK: 0 failure(s)")
sys.exit(0 if passed == total else 1)
