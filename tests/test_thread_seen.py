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

    server.threads.unlisten_list(q1)
    server.threads.unlisten_list(q2)


asyncio.run(main())
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
