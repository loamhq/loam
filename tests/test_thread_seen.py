#!/usr/bin/env python3
"""Exercise thread seen/unread semantics: GET publish_row, PATCH seen, POST /v1/threads/seen,
multi-client SSE sync, reload persistence, new reply re-marking unread, and all four providers."""

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp())
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")

PROVIDERS = [
    ("ada", "claude-code"),
    ("iris", "codex"),
    ("cleo", "antigravity"),
    ("milo", "opencode"),
]
for who, prov in PROVIDERS:
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who.capitalize(), "provider": prov}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
cfg.memory = lambda: {"available": None, "cgroup_room": None,
                      "reserve": cfg.MEMORY_RESERVE_MB}
import loam_threads as threads  # noqa: E402
OWNER = cfg.lc.OWNER_ID

cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"

loader = importlib.machinery.SourceFileLoader(
    "session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)
engine_mod = broker_mod.loam_thread_engine

results = []


def check(label, got, want):
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:66} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


class FakeWriter:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    async def drain(self):
        return None

    def json(self):
        text = b"".join(self.chunks).decode()
        return int(text.split()[1]), json.loads(text.split("\r\n\r\n", 1)[1])


async def call(server, method, path, payload=None, params=None):
    w = FakeWriter()
    try:
        await server.route(method, path, params or {}, payload or {}, w,
                           raw=b"", content_type="")
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return w.json()


def drain(queue):
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


async def main():
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = None
    server.threads = engine_mod.ThreadEngine(None)

    q1 = server.threads.listen_list()
    q2 = server.threads.listen_list()

    # -- 1. Short unread thread marked seen on GET + broadcast to all clients --
    short = threads.create(title="Short note", persona="ada")
    sid = short["id"]
    threads.append(sid, OWNER, "Quick check?")
    threads.append(sid, "ada", "Yes, looks good.")
    check("short thread starts with unread == 1",
          server.threads.summary(sid)["unread"], 1)
    drain(q1); drain(q2)

    # seen=0 does not mark seen and does not emit thread.changed
    status, body = await call(server, "GET", f"/v1/threads/{sid}", params={"seen": "0"})
    check("GET ?seen=0 leaves unread at 1",
          (status, body["thread"]["unread"]), (200, 1))
    check("GET ?seen=0 emits no list events", (drain(q1), drain(q2)), ([], []))

    # before= pagination does not mark seen
    status, body = await call(server, "GET", f"/v1/threads/{sid}", params={"before": "m2"})
    check("GET ?before= leaves unread at 1",
          (status, body["thread"]["unread"]), (200, 1))
    check("GET ?before= emits no list events", (drain(q1), drain(q2)), ([], []))

    # Normal GET marks seen on disk AND broadcasts thread.changed (unread=0) to all list clients
    status, body = await call(server, "GET", f"/v1/threads/{sid}")
    check("GET short unread thread returns unread == 0",
          (status, body["thread"]["unread"]), (200, 0))
    ev1, ev2 = drain(q1), drain(q2)
    check("both list streams receive thread.changed with unread == 0 on GET",
          ([(e["type"], e["thread"], e["summary"]["unread"]) for e in ev1],
           [(e["type"], e["thread"], e["summary"]["unread"]) for e in ev2]),
          ([("thread.changed", sid, 0)], [("thread.changed", sid, 0)]))
    check("seen persists across fresh listing/reload",
          next(r["unread"] for r in threads.listing(archived=True) if r["id"] == sid), 0)

    # Repeat GET on already-seen thread emits no duplicate thread.changed
    status, body = await call(server, "GET", f"/v1/threads/{sid}")
    check("repeat GET on already-seen thread emits no list event",
          (status, drain(q1), drain(q2)), (200, [], []))

    # -- 2. Per-thread PATCH {seen: true} leaves vault file untouched & syncs --
    sys_thread = threads.create(title="New thread with Iris", persona="iris")
    sys_id = sys_thread["id"]
    threads.append(sys_id, "system", "Iris started this thread", kind="system")
    _, _, sys_path = threads.read(sys_id)
    before_bytes = sys_path.read_bytes()
    before_mtime = sys_path.stat().st_mtime_ns
    check("system-only thread starts with unread == 1",
          server.threads.summary(sys_id)["unread"], 1)
    tq = server.threads.listen(sys_id)
    drain(q1); drain(q2); drain(tq)

    status, body = await call(server, "PATCH", f"/v1/threads/{sys_id}", {"seen": True})
    check("PATCH {seen: true} returns unread == 0",
          (status, body["unread"]), (200, 0))
    check("PATCH {seen: true} does not rewrite the vault record",
          (sys_path.read_bytes() == before_bytes,
           sys_path.stat().st_mtime_ns == before_mtime), (True, True))
    check("PATCH {seen: true} broadcasts thread.changed to thread & list streams",
          ([(e["type"], e["summary"]["unread"]) for e in drain(tq)],
           [(e["type"], e["thread"], e["summary"]["unread"]) for e in drain(q1)],
           [(e["type"], e["thread"], e["summary"]["unread"]) for e in drain(q2)]),
          ([("thread.changed", 0)],
           [("thread.changed", sys_id, 0)],
           [("thread.changed", sys_id, 0)]))
    server.threads.unlisten(sys_id, tq)

    # -- 3. POST /v1/threads/seen marks pinned, recent, archived, system-only --
    t_pin = threads.create(title="Pinned unread", persona="ada", pinned=True)["id"]
    threads.append(t_pin, "ada", "Pinned reply")

    t_rec = threads.create(title="Recent unread", persona="cleo")["id"]
    threads.append(t_rec, "cleo", "Recent reply")

    t_arch = threads.create(title="Archived unread", persona="milo")["id"]
    threads.append(t_arch, "milo", "Archived reply")
    threads.update(t_arch, archived=True)

    t_sys2 = threads.create(title="System unread", persona="iris")["id"]
    threads.append(t_sys2, "system", "Notice", kind="system")

    t_clean = threads.create(title="Already seen", persona="ada")["id"]
    threads.append(t_clean, "ada", "Old reply")
    threads.mark_seen(t_clean, "m1")

    vault_before = {tid: threads.read(tid)[2].read_bytes()
                    for tid in (t_pin, t_rec, t_arch, t_sys2, t_clean)}
    drain(q1); drain(q2)

    status, _ = await call(server, "GET", "/v1/threads/seen")
    check("GET /v1/threads/seen returns 405", status, 405)

    status, body = await call(server, "POST", "/v1/threads/seen", {})
    want_ids = {t_pin, t_rec, t_arch, t_sys2}
    check("POST /v1/threads/seen marks all 4 unread threads (pinned, recent, archived, system)",
          (status, body["marked"], set(body["threads"])), (200, 4, want_ids))
    check("POST /v1/threads/seen leaves all vault records untouched",
          all(threads.read(tid)[2].read_bytes() == raw for tid, raw in vault_before.items()),
          True)
    check("fresh listing shows zero unread across all threads including archived",
          [r["id"] for r in threads.listing(archived=True) if r["unread"] > 0], [])
    ev1, ev2 = drain(q1), drain(q2)
    check("both list streams receive thread.changed (unread=0) for every marked thread",
          ({(e["thread"], e["summary"]["unread"]) for e in ev1 if e["type"] == "thread.changed"},
           {(e["thread"], e["summary"]["unread"]) for e in ev2 if e["type"] == "thread.changed"}),
          ({(tid, 0) for tid in want_ids}, {(tid, 0) for tid in want_ids}))

    # Repeat POST /v1/threads/seen when nothing is unread
    status, body = await call(server, "POST", "/v1/threads/seen", {})
    check("POST /v1/threads/seen with nothing unread marks 0 and emits nothing",
          (status, body, drain(q1), drain(q2)), (200, {"marked": 0, "threads": []}, [], []))

    # -- 4. New reply later re-marks unread across all four providers --
    provider_threads = {}
    for who, prov in PROVIDERS:
        tid = threads.create(title=f"Provider {prov}", persona=who)["id"]
        threads.append(tid, who, f"First from {prov}")
        provider_threads[prov] = (tid, who)

    status, body = await call(server, "POST", "/v1/threads/seen", {})
    check("all four provider threads marked seen",
          (status, body["marked"]), (200, 4))
    drain(q1); drain(q2)

    for prov, (tid, who) in provider_threads.items():
        threads.append(tid, who, f"Follow-up from {prov}")
        server.threads.publish_row(tid)
        check(f"{prov}: new reply re-marks unread == 1",
              server.threads.summary(tid)["unread"], 1)
    ev1 = drain(q1)
    check("list stream receives unread == 1 for all four provider follow-ups",
          {(e["thread"], e["summary"]["unread"]) for e in ev1 if e["type"] == "thread.changed"},
          {(tid, 1) for tid, _ in provider_threads.values()})

    # And opening each via GET clears unread again
    for prov, (tid, _) in provider_threads.items():
        status, body = await call(server, "GET", f"/v1/threads/{tid}")
        check(f"{prov}: GET clears unread back to 0",
              (status, body["thread"]["unread"]), (200, 0))

    # -- 5. Out-of-order message IDs (mid-thread branch markers & recovered replies) --
    def make_mid_branch_thread(title, *, kind="system", seen_at="m18"):
        tid = threads.create(title=title, persona="ada")["id"]
        for i in range(1, 21):
            who = OWNER if i % 2 == 1 else "ada"
            threads.append(tid, who, f"msg {i}")
        if seen_at:
            threads.mark_seen(tid, seen_at)
        extra = {"link": {"thread": "t-branch01", "title": f"From {title}"}} if kind == "system" else {}
        marker = threads.insert_after(tid, "m18", "system" if kind == "system" else "ada",
                                      f"Branched into From {title}" if kind == "system" else "Recovered reply",
                                      kind=kind, **extra)
        assert marker["id"] == "m21"
        return tid

    # 5a. Exact live shape (seen == m20, branch marker m21 inserted after m18):
    #     branch marker does not create a phantom unread dot; opening advances seen to m21.
    t_live = make_mid_branch_thread("Live shape", kind="system", seen_at="m18")
    threads.mark_seen(t_live, "m20")  # simulate legacy threads.json stuck at m20
    check("legacy seen=m20 with m21 branch marker has unread == 0 immediately",
          server.threads.summary(t_live)["unread"], 0)
    drain(q1); drain(q2)
    status, body = await call(server, "GET", f"/v1/threads/{t_live}")
    check("GET on legacy seen=m20 thread returns latest_id=m21, first_unseen=None, unread=0",
          (status, body["latest_id"], body["first_unseen_message_id"], body["thread"]["unread"]),
          (200, "m21", None, 0))
    check("GET advances stored seen from m20 to m21",
          threads.load_state("threads.json")[t_live]["seen"], "m21")
    threads.append(t_live, "ada", "New reply after branch")
    check("subsequent reply m22 marks thread unread == 1",
          server.threads.summary(t_live)["unread"], 1)

    # 5b. Unread replies m19 (owner), m20 (ada) + mid-thread branch marker m21:
    #     GET, PATCH {seen: true}, and POST /v1/threads/seen all advance seen to m21,
    #     clear unread to 0, broadcast thread.changed(unread=0), and m22 re-marks unread=1.
    for via in ("GET", "PATCH", "POST_ALL"):
        tid = make_mid_branch_thread(f"Mid branch via {via}", kind="system", seen_at="m18")
        check(f"{via}: mid-thread branch marker not counted in unread (only m20)",
              server.threads.summary(tid)["unread"], 1)
        check(f"{via}: first_unseen skips m21 branch marker and points to m20",
              threads.first_unseen(tid, threads.read(tid)[1]), "m20")
        drain(q1); drain(q2)
        if via == "GET":
            status, body = await call(server, "GET", f"/v1/threads/{tid}")
            check("GET mid-branch returns unread=0, latest_id=m21, first_unseen=m20",
                  (status, body["thread"]["unread"], body["latest_id"], body["first_unseen_message_id"]),
                  (200, 0, "m21", "m20"))
        elif via == "PATCH":
            status, body = await call(server, "PATCH", f"/v1/threads/{tid}", {"seen": True})
            check("PATCH {seen: true} mid-branch returns unread=0",
                  (status, body["unread"]), (200, 0))
        else:
            status, body = await call(server, "POST", "/v1/threads/seen", {})
            check("POST /v1/threads/seen mid-branch marks thread",
                  (status, tid in body["threads"]), (200, True))
        check(f"{via}: stored seen advanced to m21 (not m20)",
              threads.load_state("threads.json")[tid]["seen"], "m21")
        check(f"{via}: unread stays 0 after mark seen",
              server.threads.summary(tid)["unread"], 0)
        ev1, ev2 = drain(q1), drain(q2)
        check(f"{via}: broadcasts thread.changed (unread=0) to list streams",
              (any(e["type"] == "thread.changed" and e["thread"] == tid and e["summary"]["unread"] == 0 for e in ev1),
               any(e["type"] == "thread.changed" and e["thread"] == tid and e["summary"]["unread"] == 0 for e in ev2)),
              (True, True))
        m22 = threads.append(tid, "ada", "Follow-up m22")
        check(f"{via}: subsequent reply {m22['id']} brings unread back to 1",
              (m22["id"], server.threads.summary(tid)["unread"]), ("m22", 1))
        threads.mark_seen(tid, "m22")

    # 5c. Non-branch out-of-order message (kind="message", m21 after m18, seen=m20):
    #     GET, PATCH {seen: true}, and POST /v1/threads/seen all advance seen to m21.
    for via in ("GET", "PATCH", "POST_ALL"):
        tid = make_mid_branch_thread(f"Out-of-order msg via {via}", kind="message", seen_at="m20")
        check(f"{via} countable m21: starts unread == 1",
              server.threads.summary(tid)["unread"], 1)
        drain(q1); drain(q2)
        if via == "GET":
            status, body = await call(server, "GET", f"/v1/threads/{tid}")
            got_unread = body["thread"]["unread"]
        elif via == "PATCH":
            status, body = await call(server, "PATCH", f"/v1/threads/{tid}", {"seen": True})
            got_unread = body["unread"]
        else:
            status, body = await call(server, "POST", "/v1/threads/seen", {})
            got_unread = server.threads.summary(tid)["unread"]
        ev1 = drain(q1)
        check(f"{via} countable m21: clears unread to 0, stores seen=m21, broadcasts",
              (status, got_unread, threads.load_state("threads.json")[tid]["seen"],
               any(e["type"] == "thread.changed" and e["thread"] == tid and e["summary"]["unread"] == 0 for e in ev1)),
              (200, 0, "m21", True))
        threads.append(tid, "ada", "Next reply")
        check(f"{via} countable m21: m22 brings unread back to 1",
              server.threads.summary(tid)["unread"], 1)
        threads.mark_seen(tid, "m22")

    # -- 6. Long thread (>50 msgs) with m61 inserted after m2 (outside newest 50-msg page) --
    def make_long_branch_thread(title, *, kind="system", seen_at="m58"):
        tid = threads.create(title=title, persona="ada")["id"]
        for i in range(1, 61):
            who = OWNER if i % 2 == 1 else "ada"
            threads.append(tid, who, f"long msg {i}")
        threads.mark_seen(tid, seen_at)
        extra = {"link": {"thread": "t-longbr", "title": f"From {title}"}} if kind == "system" else {}
        marker = threads.insert_after(tid, "m2", "system" if kind == "system" else "ada",
                                      "Branched early" if kind == "system" else "Recovered early",
                                      kind=kind, **extra)
        assert marker["id"] == "m61"
        return tid

    for kind, seen_at in (("system", "m58"), ("message", "m60")):
        for via in ("GET", "PATCH", "POST_ALL"):
            tid = make_long_branch_thread(f"Long {kind} via {via}", kind=kind, seen_at=seen_at)
            check(f"long {kind} {via}: starts unread == 1",
                  server.threads.summary(tid)["unread"], 1)
            drain(q1); drain(q2)
            if via == "GET":
                status, body = await call(server, "GET", f"/v1/threads/{tid}", params={"limit": "50"})
                page_ids = {m["id"] for m in body["messages"]}
                check(f"long {kind} GET: m61 is outside the 50-message page yet latest_id=m61",
                      (status, "m61" in page_ids, body["latest_id"], body["thread"]["unread"]),
                      (200, False, "m61", 0))
                if kind == "system":
                    check("long system GET: first_unseen_message_id points to m60, not m61",
                          body["first_unseen_message_id"], "m60")
            elif via == "PATCH":
                status, body = await call(server, "PATCH", f"/v1/threads/{tid}", {"seen": True})
                check(f"long {kind} PATCH: clears unread to 0", (status, body["unread"]), (200, 0))
            else:
                status, body = await call(server, "POST", "/v1/threads/seen", {})
                check(f"long {kind} POST_ALL: marks thread and clears unread",
                      (status, tid in body["threads"], server.threads.summary(tid)["unread"]),
                      (200, True, 0))
            ev1 = drain(q1)
            check(f"long {kind} {via}: stored seen=m61 and broadcast unread=0",
                  (threads.load_state("threads.json")[tid]["seen"],
                   any(e["type"] == "thread.changed" and e["thread"] == tid and e["summary"]["unread"] == 0 for e in ev1)),
                  ("m61", True))

    # -- 7. Branching from an earlier message on an already-seen thread leaves no phantom unread --
    t_seen = threads.create(title="Already seen source", persona="ada")["id"]
    threads.append(t_seen, OWNER, "First question")
    threads.append(t_seen, "ada", "First answer")
    threads.append(t_seen, OWNER, "Second question")
    threads.append(t_seen, "ada", "Second answer")
    status, _ = await call(server, "GET", f"/v1/threads/{t_seen}")
    check("source thread marked seen before branching",
          (status, server.threads.summary(t_seen)["unread"],
           threads.load_state("threads.json")[t_seen]["seen"]),
          (200, 0, "m4"))
    # Modern POST /v1/threads/<id>/branch
    status, branched = await call(server, "POST", f"/v1/threads/{t_seen}/branch",
                                  {"message": "m2", "persona": "ada"})
    check("POST /branch from earlier message keeps source unread == 0",
          (status, server.threads.summary(t_seen)["unread"]), (201, 0))
    # Legacy insert_after branch marker on an already-seen thread
    m5 = threads.insert_after(t_seen, "m2", "system", "Branched into side quest",
                              kind="system", link={"thread": branched["id"], "title": "Side quest"})
    check("insert_after branch marker on already-seen thread leaves unread == 0 and advances seen to m5",
          (m5["id"], server.threads.summary(t_seen)["unread"],
           threads.load_state("threads.json")[t_seen]["seen"]),
          ("m5", 0, "m5"))
    drain(q1)
    status, body = await call(server, "GET", f"/v1/threads/{t_seen}")
    check("subsequent GET on already-seen branched thread emits no spurious thread.changed",
          (status, body["thread"]["unread"], body["first_unseen_message_id"], drain(q1)),
          (200, 0, None, []))
    m6 = threads.append(t_seen, "ada", "New real reply after branch")
    check("subsequent real reply m6 marks source thread unread == 1",
          (m6["id"], server.threads.summary(t_seen)["unread"],
           threads.first_unseen(t_seen, threads.read(t_seen)[1])),
          ("m6", 1, "m6"))

    # -- 8. latest_id and max_id helpers handle out-of-order message lists --
    check("latest_id picks highest numeric ID regardless of file order",
          threads.latest_id([{"id": "m18"}, {"id": "m21", "after": "m18"}, {"id": "m19"}, {"id": "m20"}]),
          "m21")
    check("max_id compares numerically across strings",
          threads.max_id("m9", "m21", "m20", None), "m21")

    server.threads.unlisten_list(q1)
    server.threads.unlisten_list(q2)


asyncio.run(main())
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
