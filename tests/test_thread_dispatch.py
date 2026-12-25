#!/usr/bin/env python3
"""Kill the thread worker on either side of dispatch and after reply append.

The session host and its stream-json child are real processes throughout.
The private host socket carries the dispatch, the live reply and journal replay.
"""
import asyncio
import gc
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import time
import weakref
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))


def provider():
    scratch = Path(os.environ["TMPDIR"])
    for line in sys.stdin:
        if json.loads(line)["type"] != "user":
            continue
        with (scratch / "received").open("a") as f:
            print(os.getpid(), file=f)
        print(json.dumps({"type": "stream_event", "event": {
            "type": "content_block_delta", "delta": {
                "type": "text_delta", "text": "first "}}}), flush=True)
        import time
        while not (scratch / "finish").exists():
            time.sleep(.01)
        print(json.dumps({"type": "assistant", "message": {
            "content": [{"type": "text", "text": "first second"}]}}), flush=True)
        print(json.dumps({"type": "result", "num_turns": 1}), flush=True)


def steer_provider():
    folder = Path(os.environ["TMPDIR"])
    def emit(kind, **fields):
        print(json.dumps({"type": kind, **fields}), flush=True)
    count = 0
    for line in sys.stdin:
        event = json.loads(line)
        if event["type"] != "user":
            continue
        text = json.dumps(event["message"]["content"])
        label = next(word for word in ("fourth-input", "job-note", "second-input", "first-input")
                     if word in text)
        with (folder / "steer-reads").open("a") as f:
            print(label, file=f)
        count += 1
        if count == 1:
            emit("system", subtype="init")
        if count == 4:
            while not (folder / "finish-steers").exists():
                time.sleep(.01)
            emit("system", subtype="background_tasks_changed", tasks=[{"task_id": "bg"}])
            emit("assistant", message={"content": [{"type": "text", "text": "First reply"}]})
            emit("result", num_turns=1)
            emit("system", subtype="background_tasks_changed", tasks=[])
            emit("system", subtype="task_notification", task_id="bg", status="completed")
            emit("system", subtype="init")
            emit("assistant", message={"content": [{"type": "text", "text": "Second reply"}]})
            emit("result", num_turns=1)


def model_provider():
    """Hold /model output until the owner's next message is on stdin."""
    folder = Path(os.environ["TMPDIR"])
    model = "opus"
    for line in sys.stdin:
        event = json.loads(line)
        if event["type"] != "user":
            continue
        content = event["message"]["content"]
        if content.startswith("/model "):
            model = content.split()[1]
            continue
        if model == "fable":
            print(json.dumps({"type": "assistant", "local_command_run": {"command": "model", "args": model},
                              "message": {"model": "<synthetic>", "content": [{"type": "text", "text": "Set model"}]}}))
            print(json.dumps({"type": "result", "local_command": "model", "result": "Set model",
                              "subtype": "success", "is_error": False, "num_turns": 0}), flush=True)
            while not (folder / "finish-model").exists():
                time.sleep(.01)
        print(json.dumps({"type": "assistant", "message": {"model": model,
                          "content": [{"type": "text", "text": f"Reply on {model}"}]}}))
        print(json.dumps({"type": "result", "num_turns": 1}), flush=True)


async def model_switch(host, cli, folder):
    import loam_thread_inputs as inputs
    import loam_threads as threads
    from loam_thread_engine import ThreadEngine

    cli.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{__file__}' model\n")
    tid = threads.create("iris", "model switch")["id"]
    threads.update(tid, models={"iris": "opus"})
    key = tid, "iris"
    engine = ThreadEngine(host)
    engine._memory_pins = AsyncMock()
    engine.post_person(tid, "First question")
    await engine.workers[key]
    session = host.sessions[threads.session_for(*key)["session_id"]]
    try:
        threads.update(tid, models={"iris": "fable"})
        engine.post_person(tid, "Second question")
        async with asyncio.timeout(5):
            while not any(e.get("local_command") == "model" for e in session.replay(0)):
                await asyncio.sleep(.01)
        assert session.status() == "working" and len(session.turns) == 1
        assert session.last_message == "Reply on opus" and inputs.items(*key)
        assert [m["id"] for m in threads.read(tid)[1]] == ["m1", "m2", "m3"]
        (folder / "finish-model").touch()
        await engine.workers[key]
        replies = [m for m in threads.read(tid)[1] if m["author"] == "iris"]
        assert [(m["text"], m["model"]) for m in replies] == [
            ("Reply on opus", "opus"), ("Reply on fable", "fable")]
        assert len(session.turns) == 2 and inputs.items(*key) == []
        print("PASS resident /model acknowledgement after dispatch keeps the input pending; "
              "one real reply on each model")
    finally:
        (folder / "finish-model").touch()
        engine.stop_all_tails()
        await session.stop()


async def notification_during_ack(host, cli, folder):
    """A notification arriving while a final steer settles stays subscribed."""
    from loam_thread_engine import ThreadEngine
    import loam_threads as threads

    cli.write_text("#!/usr/bin/env python3\n" + """
import json, os, sys, time
from pathlib import Path
folder = Path(os.environ['TMPDIR'])
for line in sys.stdin:
    if json.loads(line)['type'] == 'user':
        for n, text in enumerate(['first reply', 'background reply']):
            while not (folder / f'reply-{n}').exists():
                time.sleep(.01)
            print(json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':text}]}}), flush=True)
            print(json.dumps({'type':'result','num_turns':n+1}), flush=True)
""")
    tid = threads.create("iris", "late acknowledgement")["id"]
    key = tid, "iris"
    engine = ThreadEngine(host)
    engine._memory_pins = AsyncMock()
    lock = engine.steer_locks[key] = asyncio.Lock()

    async def until(check):
        async with asyncio.timeout(5):
            while not check():
                await asyncio.sleep(.01)

    engine.post_person(tid, "probe")
    await until(lambda: key in engine.turn_watch)
    session = engine.turn_sessions[key]
    try:
        async with lock:
            (folder / "reply-0").touch()
            await until(lambda: key not in engine.turn_watch)
            (folder / "reply-1").touch()
            await until(lambda: len(session.turns) == 2)
        await until(lambda: len(threads.read(tid)[1]) == 3)
        assert [r["text"] for r in threads.read(tid)[1]] == ["probe", "first reply", "background reply"]
        print("PASS background reply received while a final acknowledgement held the worker")
    finally:
        engine.stop_all_tails()
        await session.stop()


async def steering(host, cli, folder):
    """The reader goes away before the third steer's acknowledgement."""
    from loam_thread_engine import ThreadEngine, Turn
    import loam_thread_inputs as inputs
    import loam_threads as threads

    cli.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{__file__}' steers\n")
    tid = threads.create("iris", "carried inputs", members=["iris"])["id"]
    key = tid, "iris"
    engine = ThreadEngine(host)
    engine._memory_pins = AsyncMock()
    awaiting_ack = None
    engine.post_person(tid, "first-input")
    async def until(check):
        async with asyncio.timeout(10):
            while not check():
                await asyncio.sleep(.01)
    await until(lambda: key in engine.turn_watch)
    session = engine.turn_sessions[key]
    session._titled = True
    dispatch = session.dispatch

    async def delayed_ack(dispatch_id, text, *args, **kwargs):
        nonlocal awaiting_ack
        seq = await dispatch(dispatch_id, text, *args, **kwargs)
        if kwargs.get("steer") and "fourth-input" in text:
            # Simulate a host acknowledgement whose I/O no longer roots the
            # API task. The actual write and journal receipt already exist.
            pending = asyncio.get_running_loop().create_future()
            awaiting_ack = weakref.ref(pending)
            await pending
        return seq

    session.dispatch = delayed_ack
    try:
        engine.post_person(tid, "second-input")
        await until(lambda: len(engine.turn_live[key].carried) == 1)
        engine.schedule(Turn(*key, 0, "job:probe", note="job-note", briefed_at=time.time()))
        await until(lambda: len(engine.turn_live[key].carried) == 2)
        engine.post_person(tid, "fourth-input")
        await until(lambda: awaiting_ack is not None and
                    (folder / "steer-reads").exists() and
                    len((folder / "steer-reads").read_text().splitlines()) == 4)
        entries = inputs.items(*key)
        assert [e["reason"] for e in entries] == ["m1", "m2", "job:probe", "m3"]
        assert entries[-1].get("sent") is None
        gc.collect()
        assert awaiting_ack() is not None, "in-flight steer was garbage-collected"
        tasks = [engine.workers[key], *engine.steer_tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        session.dispatch = dispatch
        (folder / "finish-steers").touch()
        await until(lambda: len(session.turns) == 2)
        replacement = ThreadEngine(host)
        assert replacement.resume_inputs()["scheduled"] == 1
        await asyncio.wait_for(replacement.workers[key], 8)
        rows = [m for m in threads.read(tid)[1] if m["author"] == "iris"]
        assert [m["text"] for m in rows] == ["First reply", "Second reply"], rows
        assert rows[0]["steered"] == ["m2", "m3"]
        assert threads.session_for(*key)["through"] == "m3"
        assert inputs.items(*key) == []
        assert (folder / "steer-reads").read_text().splitlines() == [
            "first-input", "second-input", "job-note", "fourth-input"]
        replacement.stop_all_tails()
        print(f"PASS child={session.proc.pid} root/m2/job/m3 in FIFO order, third steer "
              "acknowledgement lost, both background replies filed once, inputs=0")
    finally:
        session.dispatch = dispatch
        await session.stop()


async def worker(mode, thread_id, session_id, path):
    from session_socket_reader import BoundReader
    from loam_thread_engine import ThreadEngine
    import loam_threads as threads

    class Remote(BoundReader):
        async def dispatch(self, key, text, attachments=None, **options):
            if mode == "before-write":
                os._exit(80)
            return await super().dispatch(key, text, attachments, **options)

    session = Remote(path, session_id)
    await session.connect()

    class Adapter:
        sessions = {session_id: session}

        def load(self, sid):
            assert sid == session_id
            return session

        async def start_session(self, *args, **kwargs):
            assert mode == "before-write", "recovery chose a new provider session"
            return session

    engine = ThreadEngine(Adapter())
    engine._memory_pins = AsyncMock()
    if mode == "after-append":
        def crash(*args, **kwargs):
            assert threads.read(thread_id)[1][-1]["text"] == "first second"
            os._exit(82)
        threads.remember_session = crash
    assert engine.resume_inputs()["scheduled"] == 1
    await engine.workers[thread_id, "iris"]


async def host():
    import loam_broker as cfg
    from loam_session_host import SessionHost
    import loam_thread_inputs as inputs
    import loam_thread_steps as steps
    import loam_threads as threads

    folder = Path(os.environ["TMPDIR"])
    cli = folder / "fixture-cli"
    cli.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{__file__}' provider\n")
    cli.chmod(0o700)
    cfg.CLAUDE = str(cli)
    host = SessionHost()
    session = await host.start_session("iris", provider="claude-code")
    session._titled = True
    pid = session.proc.pid
    thread_id = threads.create("iris", "dispatch probe")["id"]
    message = threads.append(thread_id, threads.OWNER, "answer this once")
    input_id = inputs.add(thread_id, "iris", {"reason": message["id"], "chain": 0})
    release_ack = asyncio.Event()

    send = session.send_message

    async def hold_ack(*args, **kwargs):
        # Output already in flight at the provider when the worker saved
        # its cursor precedes this dispatch. It cannot answer the new input.
        await session.emit({"type": "assistant", "message": {
            "content": [{"type": "text", "text": "another turn's reply"}]}})
        await session.emit({"type": "result", "num_turns": 1})
        seq = await send(*args, **kwargs)
        await release_ack.wait()
        return seq

    session.send_message = hold_ack

    async def until(predicate):
        async with asyncio.timeout(15):
            while not predicate():
                await asyncio.sleep(.01)

    from loam_session_socket import listen
    os.chdir(folder)
    path = Path("private") / "host.sock"
    endpoint = listen(host, path)
    await endpoint.__aenter__()
    workers = []
    try:
        async def launch(mode):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, __file__, "worker", mode, thread_id, session.id,
                str(path))
            workers.append(proc)
            return proc

        first = await launch("before-write")
        assert await first.wait() == 80
        intent = inputs.items(thread_id, "iris")[0]["dispatch"]
        assert intent["session_id"] == session.id and intent["through"] == "m1"
        assert not session.replay(intent["since"])
        lost = await launch("lose-ack")
        await until(lambda: any(e["type"] == "stream_event" for e in session.replay(0)))
        lost.kill()
        assert await lost.wait() == -signal.SIGKILL
        assert not inputs.items(thread_id, "iris")[0].get("sent")
        release_ack.set()
        crash = await launch("after-append")
        await until(lambda: len(session.subscribers) == 1)
        (folder / "finish").touch()
        assert await crash.wait() == 82
        assert threads.session_for(thread_id, "iris") is None
        final = await launch("recover")
        assert await final.wait() == 0
        rows = threads.read(thread_id)[1]
        assert [(m["id"], m["text"]) for m in rows] == [
            ("m1", "answer this once"), ("m2", "first second")]
        assert list(steps.read(thread_id)) == ["m2"]
        assert threads.session_for(thread_id, "iris")["through"] == "m1"
        assert inputs.items(thread_id, "iris") == []
        receipts = [e["seq"] for e in session.replay(0) if e.get("dispatch_id") == input_id]
        assert len(receipts) == 1
        assert (folder / "received").read_text().splitlines() == [str(pid)]
        assert session.proc.returncode is None
        print(f"PASS host={os.getpid()} child={pid} workers={[w.pid for w in workers]} "
              f"prompt_seqs={receipts} child_reads=1 reply=m2 'first second' inputs=0")
    finally:
        release_ack.set()
        await endpoint.__aexit__(None, None, None)
        for proc in workers:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        if session.proc.returncode is None:
            session.proc.kill()
            await session.proc.wait()
    await steering(host, cli, folder)
    await notification_during_ack(host, cli, folder)
    await model_switch(host, cli, folder)


if __name__ == "__main__":
    if sys.argv[1:2] == ["provider"]:
        provider()
    elif sys.argv[1:2] == ["steers"]:
        steer_provider()
    elif sys.argv[1:2] == ["model"]:
        model_provider()
    elif sys.argv[1:2] == ["worker"]:
        asyncio.run(worker(*sys.argv[2:]))
    elif sys.argv[1:2] == ["host"]:
        asyncio.run(asyncio.wait_for(host(), 45))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            suite = runpy.run_path(str(ROOT / "tests/run-all"))
            suite["MACHINE"]["paths"]["home"] = tmp
            env = suite["sealed_env"](Path(tmp))
            # Both the host and its replacement workers use the fixture engine.
            card_path = Path(tmp) / "ai-labs/iris/agent.json"
            card = json.loads(card_path.read_text())
            card_path.write_text(json.dumps({**card, "provider": "claude-code"}))
            subprocess.run([sys.executable, __file__, "host"], env=env, check=True)
