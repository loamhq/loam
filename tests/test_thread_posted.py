#!/usr/bin/env python3
"""Check that an out-of-turn post wakes mentioned members and respects thread membership rules."""

from __future__ import annotations

import asyncio
import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-posted-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state")
for who in ("ada", "cleo", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(json.dumps({"name": who.capitalize()}))
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "00_INBOX" / "from-agents").mkdir(parents=True)
sys.path.insert(0, str(ROOT / "lib"))

FAILURES = 0


def check(label, got, want):
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}"
          + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


broker_mod = load("session_broker_posted", ROOT / "bin" / "session-broker")
engine_mod = broker_mod.loam_thread_engine
threads = broker_mod.threads_rec
threads.roster = lambda: ["ada", "cleo", "iris"]
OWNER = threads.OWNER


class Writer:
    def __init__(self):
        self.chunks = []

    def write(self, d):
        self.chunks.append(d)

    async def drain(self):
        pass

    def status(self):
        return int(b"".join(self.chunks).split(b" ", 2)[1])

    def json(self):
        return json.loads(b"".join(self.chunks).decode().split("\r\n\r\n", 1)[1])


class FakeBroker:
    def __init__(self):
        self.sessions, self.record_subscribers = {}, set()
        self.stopping = False

    def live(self):
        return []


async def route(server, method, path, payload=None):
    wr = Writer()
    await server.route(method, path, {}, payload or {}, wr)
    return wr.status(), wr.json()


async def main():
    server = broker_mod.Server.__new__(broker_mod.Server)
    server.broker = FakeBroker()
    engine = server.threads = engine_mod.ThreadEngine(server.broker)
    turns = []
    engine.schedule = lambda turn: turns.append((turn.persona, turn.chain, turn.reason))
    meta = threads.create("ada", "Two agents", members=["ada", "cleo"])
    tid = meta["id"]
    stream = asyncio.Queue()
    engine.listeners.setdefault(tid, set()).add(stream)

    threads.append(tid, OWNER, "Ada, ask Cleo about the page.")
    post = threads.append(tid, "ada", "@cleo can you look at the front page?")
    code, body = await route(server, "POST", f"/v1/threads/{tid}/posted",
                             {"message": post["id"], "by": "ada"})
    check("a post naming a member wakes that member", (code, body["woke"], turns),
          (200, ["cleo"], [("cleo", 1, "mention")]))
    events = []
    while not stream.empty():
        events.append(stream.get_nowait())
    check("...and the post is on the thread's stream at once",
          [e["message"]["id"] for e in events if e.get("type") == "message.done"], [post["id"]])
    code, body = await route(server, "POST", f"/v1/threads/{tid}/posted",
                             {"message": post["id"], "by": "ada"})
    check("the same post told twice wakes nobody twice", (code, body["woke"], len(turns)),
          (200, [], 1))

    plain = threads.append(tid, "ada", "Nothing for anyone here. @all of it is fine.")
    code, body = await route(server, "POST", f"/v1/threads/{tid}/posted",
                             {"message": plain["id"], "by": "ada"})
    check("a post naming nobody gives no turn; @all from an agent is text",
          (body["woke"], len(turns)), ([], 1))

    # Ping-pong by posts: bounded by the cap, then the thread's own mark.
    turns.clear()
    who = ["cleo", "ada"]
    for i in range(6):
        by, other = who[i % 2], who[(i + 1) % 2]
        msg = threads.append(tid, by, f"@{other} round {i}")
        await route(server, "POST", f"/v1/threads/{tid}/posted", {"message": msg["id"], "by": by})
    cap = threads.AGENT_CHAIN_CAP
    check(f"two agents posting at each other stop at the cap ({cap})",
          max(c for _, c, _ in turns) <= cap and len(turns) < 6, True)
    lines = [m["text"] for m in threads.read(tid)[1] if m.get("kind") == "system"]
    check("...with no line in the record", any(line.startswith("Paused after") for line in lines), False)
    marks = [m["text"] for m in server.threads.marks_for(tid)]
    check("...and a mark on the thread that says so",
          any(t.startswith("Paused after") for t in marks), True)
    threads.append(tid, OWNER, "Carry on, both of you.")
    turns.clear()
    again = threads.append(tid, "ada", "@cleo once more")
    code, body = await route(server, "POST", f"/v1/threads/{tid}/posted",
                             {"message": again["id"], "by": "ada"})
    check("...and the owner writing starts a new chain", body["woke"], ["cleo"])

    try:
        code, _ = await route(server, "POST", f"/v1/threads/{tid}/posted",
                              {"message": again["id"], "by": "cleo"})
    except broker_mod.BrokerError as exc:
        code = exc.status
    check("a message that is not the poster's is refused", code, 400)

    # bin/thread post tells the broker: a stub answers as the route would.
    told = []

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            told.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            out = json.dumps({"woke": ["cleo"]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    stub = http.server.HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    cli = load("thread_cli_posted", ROOT / "bin" / "thread")
    import loam_broker as cfg
    cfg.BIND_ADDR, cfg.PORT, cfg.read_token = "127.0.0.1", stub.server_address[1], lambda: "t"
    import contextlib
    import io
    out = io.StringIO()
    sys.argv = ["thread", "post", tid, "@cleo from the command", "--by", "ada"]
    with contextlib.redirect_stdout(out):
        rc = cli.main()
    printed = json.loads(out.getvalue())
    check("bin/thread post tells the broker which message, by whom",
          (rc, told[0][0], told[0][1]), (0, f"/v1/threads/{tid}/posted",
                                         {"message": printed["message"]["id"], "by": "ada"}))
    check("...and says who was woken", printed.get("woke"), ["cleo"])
    out = io.StringIO()
    sys.argv = ["thread", "post", tid, "@cleo from the command", "--by", "ada"]
    with contextlib.redirect_stdout(out):
        repeat_rc = cli.main()
    repeat = json.loads(out.getvalue())
    check("identical ordinary posts are both stored and delivered",
          (repeat_rc, repeat["message"]["id"] != printed["message"]["id"],
           [m["text"] for m in threads.read(tid)[1]
            if m["text"] == "@cleo from the command"], len(told)),
          (0, True, ["@cleo from the command", "@cleo from the command"], 2))
    stub.shutdown()

    # --- Stale failure mark clearing on out-of-band posts & persistent dismiss ---
    tid2 = threads.create("ada", "Failure marks", members=["ada", "cleo"])["id"]
    stream2 = asyncio.Queue()
    engine.listeners.setdefault(tid2, set()).add(stream2)

    def drain(q):
        out_ev = []
        while not q.empty():
            out_ev.append(q.get_nowait())
        return out_ev

    # 1. Both Ada and Cleo have persisted failed-turn marks on tid2.
    m_owner = threads.append(tid2, OWNER, "Both of you, check this.")
    engine.mark(tid2, "ada", "Ada's turn failed: provider error",
                kind="provider_error", provider="antigravity",
                error="bad flag", message_id=m_owner["id"], retryable=True)
    engine.mark(tid2, "cleo", "Cleo's turn failed: provider error",
                kind="provider_error", provider="codex",
                error="503", message_id=m_owner["id"], retryable=True)
    drain(stream2)

    # Ada posts out of band -> clears Ada's mark and broadcasts turn.mark(text=None),
    # while leaving Cleo's mark untouched.
    ada_post = threads.append(tid2, "ada", "Answered out of band.", reply_to=m_owner["id"])
    code, body = await route(server, "POST", f"/v1/threads/{tid2}/posted",
                             {"message": ada_post["id"], "by": "ada"})
    evs = drain(stream2)
    check("out-of-band post clears posting persona's mark only",
          (code, [m["persona"] for m in engine.marks_for(tid2)]),
          (200, ["cleo"]))
    check("out-of-band post broadcasts turn.mark removal over SSE",
          [(e.get("persona"), e.get("text")) for e in evs if e.get("type") == "turn.mark"],
          [("ada", None)])
    # Persisted on disk across reload.
    reloaded = engine_mod.ThreadEngine(server.broker)
    check("mark removal on post persists on disk",
          [m["persona"] for m in reloaded.marks_for(tid2)], ["cleo"])

    # 2. A failure mark created AFTER an earlier post remains visible, even if
    # a late /posted notification arrives for an older post.
    old_ada = threads.append(tid2, "ada", "Earlier post.")
    m_owner2 = threads.append(tid2, OWNER, "Follow up question")
    engine.mark(tid2, "ada", "Ada's turn failed: later error",
                kind="provider_error", provider="claude-code",
                error="timeout", message_id=m_owner2["id"], retryable=True)
    drain(stream2)
    code, _ = await route(server, "POST", f"/v1/threads/{tid2}/posted",
                          {"message": old_ada["id"], "by": "ada"})
    check("late /posted for an earlier post does not clear a newer failure mark",
          (code, sorted(m["persona"] for m in engine.marks_for(tid2))),
          (200, ["ada", "cleo"]))
    check("...and broadcasts no turn.mark clear",
          [e for e in drain(stream2) if e.get("type") == "turn.mark"], [])

    # 3. A wake bulletin (--bulletin) clears the poster's stale mark and wakes nobody.
    turns.clear()
    bul = threads.append(tid2, "ada", "@cleo quick wake note", kind="bulletin")
    code, body = await route(server, "POST", f"/v1/threads/{tid2}/posted",
                             {"message": bul["id"], "by": "ada"})
    evs = drain(stream2)
    check("bulletin post clears poster's stale mark and wakes nobody",
          (code, body["woke"], turns, [m["persona"] for m in engine.marks_for(tid2)]),
          (200, [], [], ["cleo"]))
    check("bulletin post broadcasts turn.mark clear and message.done",
          ([e.get("type") for e in evs if e.get("type") in ("turn.mark", "message.done")]),
          ["turn.mark", "message.done"])

    # 4. Dismissing Cleo's mark via POST /v1/threads/<id>/dismiss-mark clears it
    # persistently across reloads and broadcasts over SSE.
    code, body = await route(server, "POST", f"/v1/threads/{tid2}/dismiss-mark",
                             {"persona": "cleo"})
    evs = drain(stream2)
    check("POST /dismiss-mark returns ok, cleared=True, empty marks",
          (code, body["ok"], body["cleared"], body["marks"]),
          (200, True, True, []))
    check("dismiss broadcasts turn.mark removal over SSE",
          [(e.get("persona"), e.get("text")) for e in evs if e.get("type") == "turn.mark"],
          [("cleo", None)])
    reloaded2 = engine_mod.ThreadEngine(server.broker)
    check("dismiss persists across reloads", reloaded2.marks_for(tid2), [])

    # Idempotent second dismiss.
    code, body = await route(server, "POST", f"/v1/threads/{tid2}/dismiss-mark",
                             {"persona": "cleo"})
    check("repeating dismiss is idempotent (cleared=False, 200)",
          (code, body["ok"], body["cleared"]), (200, True, False))

    # 405 on wrong method, 404 on unknown thread.
    try:
        await route(server, "GET", f"/v1/threads/{tid2}/dismiss-mark")
        wrong_method = 200
    except broker_mod.BrokerError as exc:
        wrong_method = exc.status
    check("GET /dismiss-mark returns 405", wrong_method, 405)
    try:
        await route(server, "POST", "/v1/threads/no-such-thread/dismiss-mark", {"persona": "ada"})
        missing_code = 200
    except broker_mod.BrokerError as exc:
        missing_code = exc.status
    check("POST /dismiss-mark on missing thread returns 404", missing_code, 404)

    # 5. bin/thread post --bulletin notifies the broker too.
    told_bul = []

    class StubBul(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            told_bul.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            out_b = json.dumps({"woke": []}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out_b)))
            self.end_headers()
            self.wfile.write(out_b)

        def log_message(self, *a):
            pass

    stub_bul = http.server.HTTPServer(("127.0.0.1", 0), StubBul)
    threading.Thread(target=stub_bul.serve_forever, daemon=True).start()
    cfg.BIND_ADDR, cfg.PORT, cfg.read_token = "127.0.0.1", stub_bul.server_address[1], lambda: "t"
    out = io.StringIO()
    sys.argv = ["thread", "post", tid2, "Woke up.", "--bulletin", "--by", "ada"]
    with contextlib.redirect_stdout(out):
        brc = cli.main()
    bprinted = json.loads(out.getvalue())
    check("bin/thread post --bulletin tells the broker too",
          (brc, len(told_bul), told_bul[0][0], told_bul[0][1], "woke" in bprinted),
          (0, 1, f"/v1/threads/{tid2}/posted",
           {"message": bprinted["message"]["id"], "by": "ada"}, False))
    stub_bul.shutdown()


asyncio.run(main())
shutil.rmtree(TMP, ignore_errors=True)
print(f"\n{'FAILED' if FAILURES else 'OK'}: {FAILURES} failure(s)")
sys.exit(1 if FAILURES else 0)
