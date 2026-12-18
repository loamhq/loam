#!/usr/bin/env python3
"""End-to-end verification of OpenCode image sanitization, per-attachment
undelivered marks (persisted and streamed over SSE without overloading failure
marks), text-only model gating, stuck-chat rescue, and cross-provider
bad_attachment thumbnail marking.
"""

from __future__ import annotations

import asyncio
import base64
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-opencode-images-"))

os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_ATTENTION_DIR"] = str(TMP / "state" / "attention")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "state" / "schedule")
os.environ["LOAM_WAITERS_DIR"] = str(TMP / "state" / "waiters")
os.environ["LOAM_AUTH_REFUSALS_FILE"] = str(TMP / "state" / "provider-auth-refusals.json")

for who in ("ada", "iris"):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "vault": str(TMP / "vault")}),
        encoding="utf-8",
    )
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "98_ATTACHMENTS" / "loam-ui" / "2026-12-17").mkdir(parents=True)
(TMP / "logs").mkdir(parents=True)

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
import loam_failures as failures  # noqa: E402
import loam_opencode as opencode  # noqa: E402
import loam_provider_session as ps  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"
cfg.STATE_DIR = TMP / "state" / "broker"
cfg.SESSION_DIR = cfg.STATE_DIR / "sessions"
cfg.STATE_DIR.mkdir(parents=True, exist_ok=True)


def load_bin(name: str, filename: str):
    loader = importlib.machinery.SourceFileLoader(name, str(AGENTS / "bin" / filename))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


broker_mod = load_bin("session_broker_img", "session-broker")
engine_mod = broker_mod.loam_thread_engine
engine_mod._stored_provider_usage = lambda _engine: None

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:74} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


def make_image_with_ffmpeg(path: Path, *, color: str = "blue", size: str = "64x64") -> Path:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", f"color={color}:size={size}", "-frames:v", "1", "-threads", "1",
         str(path)],
        check=True,
    )
    return path


def make_animated_gif(path: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
         "-i", "testsrc=duration=0.3:size=64x48:rate=10", "-threads", "1",
         str(path)],
        check=True,
    )
    return path


def att_dict(path: Path, mime: str | None = None) -> dict:
    return {
        "path": str(path),
        "name": path.name,
        "size": path.stat().st_size,
        "type": mime or cfg.attachment_type(path.name) or "application/octet-stream",
    }


def test_inline_image_sanitization() -> None:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required for image sanitization tests")

    att_dir = TMP / "inline-cases"
    att_dir.mkdir(parents=True, exist_ok=True)

    # 1. Tall JPEG missing EOI marker -> repaired, bounded <= 2000px, original untouched.
    tall_jpg = make_image_with_ffmpeg(att_dir / "tall.jpg", color="blue", size="400x2500")
    no_eoi = tall_jpg.read_bytes()[:-2]
    tall_jpg.write_bytes(no_eoi)
    repaired = opencode.inline_image(att_dict(tall_jpg, "image/jpeg"))
    raw_out = base64.b64decode(repaired["uri"].split(",", 1)[1]) if repaired else b""
    check("truncated JPEG (missing EOI) repaired to valid JPEG, original unchanged",
          (bool(repaired), repaired["uri"].startswith("data:image/jpeg;base64,") if repaired else False,
           raw_out.startswith(b"\xff\xd8"), raw_out.endswith(b"\xff\xd9"),
           tall_jpg.read_bytes() == no_eoi),
          (True, True, True, True, True))

    # Verify height was bounded <= 2000px.
    out_probe = att_dir / "repaired_out.jpg"
    out_probe.write_bytes(raw_out)
    dims = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(out_probe)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    w, h = (int(v) for v in dims.split(","))
    check("repaired tall JPEG is bounded to <= 2000px edge", (w <= 2000, h == 2000), (True, True))

    # 2. Truncated mid-scan JPEG -> still repaired, original unchanged.
    mid_jpg = make_image_with_ffmpeg(att_dir / "mid.jpg", color="green", size="320x240")
    mid_orig = mid_jpg.read_bytes()
    mid_cut = mid_orig[: max(1, int(len(mid_orig) * 0.6))]
    mid_jpg.write_bytes(mid_cut)
    repaired_mid = opencode.inline_image(att_dict(mid_jpg, "image/jpeg"))
    raw_mid = base64.b64decode(repaired_mid["uri"].split(",", 1)[1]) if repaired_mid else b""
    check("mid-truncated JPEG repaired cleanly, original unchanged",
          (raw_mid.startswith(b"\xff\xd8"), raw_mid.endswith(b"\xff\xd9"),
           mid_jpg.read_bytes() == mid_cut),
          (True, True, True))

    # 3. Valid PNG -> fresh PNG, original untouched; truncated PNG -> None.
    png = make_image_with_ffmpeg(att_dir / "sample.png", color="red", size="64x64")
    png_orig = png.read_bytes()
    clean_png = opencode.inline_image(att_dict(png, "image/png"))
    check("valid PNG becomes fresh PNG with original name, disk bytes unchanged",
          (bool(clean_png), clean_png["uri"].startswith("data:image/png;base64,") if clean_png else False,
           clean_png["name"] if clean_png else None, png.read_bytes() == png_orig),
          (True, True, "sample.png", True))

    trunc_png = att_dir / "truncated.png"
    trunc_png_bytes = png_orig[: max(16, len(png_orig) // 2)]
    trunc_png.write_bytes(trunc_png_bytes)
    check("truncated PNG returns None and leaves original bytes unchanged",
          (opencode.inline_image(att_dict(trunc_png, "image/png")),
           trunc_png.read_bytes() == trunc_png_bytes),
          (None, True))

    # 4. 300-byte stubs for JPEG, PNG, GIF, WebP -> all rejected (None), untouched.
    for stub_name, mime, header in [
        ("stub.jpg", "image/jpeg", b"\xff\xd8\xff\xe0"),
        ("stub.png", "image/png", b"\x89PNG\r\n\x1a\n"),
        ("stub.gif", "image/gif", b"GIF89a"),
        ("stub.webp", "image/webp", b"RIFF\x20\x01\x00\x00WEBP"),
    ]:
        stub = att_dir / stub_name
        stub_bytes = header + b"\x00" * (300 - len(header))
        stub.write_bytes(stub_bytes)
        check(f"300-byte {stub_name} stub omitted and untouched",
              (opencode.inline_image(att_dict(stub, mime)), stub.read_bytes() == stub_bytes),
              (None, True))

    # 5. Valid GIF (static + animated) & valid WebP go through the exact same re-encode door.
    gif = make_animated_gif(att_dir / "wave.gif")
    gif_orig = gif.read_bytes()
    clean_gif = opencode.inline_image(att_dict(gif, "image/gif"))
    raw_gif = base64.b64decode(clean_gif["uri"].split(",", 1)[1]) if clean_gif else b""
    check("animated GIF re-encoded cleanly through ffmpeg, disk bytes unchanged",
          (bool(clean_gif), clean_gif["uri"].startswith("data:image/png;base64,") if clean_gif else False,
           raw_gif.startswith(b"\x89PNG\r\n\x1a\n"), clean_gif["name"] if clean_gif else None,
           gif.read_bytes() == gif_orig),
          (True, True, True, "wave.gif", True))

    webp = make_image_with_ffmpeg(att_dir / "photo.webp", color="yellow", size="96x72")
    webp_orig = webp.read_bytes()
    clean_webp = opencode.inline_image(att_dict(webp, "image/webp"))
    raw_webp = base64.b64decode(clean_webp["uri"].split(",", 1)[1]) if clean_webp else b""
    check("valid WebP re-encoded cleanly through ffmpeg, disk bytes unchanged",
          (bool(clean_webp), clean_webp["uri"].startswith("data:image/png;base64,") if clean_webp else False,
           raw_webp.startswith(b"\x89PNG\r\n\x1a\n"), clean_webp["name"] if clean_webp else None,
           webp.read_bytes() == webp_orig),
          (True, True, True, "photo.webp", True))

    trunc_webp = att_dir / "truncated.webp"
    trunc_webp_bytes = webp_orig[: max(16, len(webp_orig) // 2)]
    trunc_webp.write_bytes(trunc_webp_bytes)
    check("truncated WebP returns None (never sent raw)",
          (opencode.inline_image(att_dict(trunc_webp, "image/webp")),
           trunc_webp.read_bytes() == trunc_webp_bytes),
          (None, True))

    # 6. Unknown image MIME type never falls back to raw passthrough.
    unknown = att_dir / "mystery.avif"
    unknown.write_bytes(b"\x00\x00\x00\x18ftypavif" + b"\x00" * 64)
    check("unknown image type is never sent raw",
          opencode.inline_image({"path": str(unknown), "name": "mystery.avif", "type": "image/avif"}),
          None)

    # 7. Misnamed PNG saved with .jpg extension still decodes cleanly via magic sniffing.
    misnamed = att_dir / "actually-png.jpg"
    misnamed.write_bytes(png_orig)
    clean_mis = opencode.inline_image(att_dict(misnamed, "image/jpeg"))
    check("PNG bytes named .jpg sniffed and re-encoded cleanly",
          bool(clean_mis and clean_mis["uri"].startswith("data:image/png;base64,")),
          True)


async def test_opencode_session_payload_and_steer() -> None:
    att_dir = TMP / "session-cases"
    att_dir.mkdir(parents=True, exist_ok=True)
    good = make_image_with_ffmpeg(att_dir / "shore.jpg", color="blue", size="80x60")
    bad = att_dir / "bird.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 292)

    class StubOpenCodeSession(ps.OpenCodeSession):
        def __init__(self, model: str, model_rows: list[dict]):
            super().__init__("ada", model=model)
            self.state = "running"
            self.proc = type("FakeProc", (), {"returncode": None, "pid": 1234})()
            self.thread_id = "oc-thread-1"
            self._port = 9999
            self._model_rows = model_rows
            self.sent_requests: list[tuple[str, str, dict | None]] = []
            self.emitted: list[dict] = []

        def save(self) -> None:
            return None

        async def emit(self, event: dict) -> dict:
            self.seq += 1
            event["seq"] = self.seq
            self.emitted.append(dict(event))
            return event

        async def _request(self, method: str, path: str, body: dict | None = None,
                           timeout: float | None = None):
            self.sent_requests.append((method, path, body))
            if method == "GET" and path == "/api/model":
                return self._model_rows
            return {"id": "inbox-1"}

        async def _http(self, method: str, path: str, body: dict | None = None,
                        timeout: float | None = None):
            if path == "/api/session/active":
                return 200, {"data": {self.thread_id: True}}
            return 200, {}

    # A. Vision model + 1 good JPEG + 1 bad PNG -> sends good only, tells agent, emits structured omission.
    vision_rows = [{"providerID": "fireworks-ai", "id": "accounts/fireworks/models/vlm",
                    "capabilities": {"input": ["text", "image"]}}]
    sess = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/vlm", vision_rows)
    await sess.send_message("Check these two", [att_dict(good, "image/jpeg"), att_dict(bad, "image/png")],
                            dispatch_id="disp-1")
    prompt_post = [b for m, p, b in sess.sent_requests if m == "POST" and p.endswith("/prompt")][0]
    omitted_evs = [e for e in sess.emitted if e.get("type") == "broker.attachment_omitted"]
    check("vision OpenCode sends only good image inline",
          [f["name"] for f in prompt_post.get("files") or []], ["shore.jpg"])
    check("vision OpenCode tells agent about omitted image only",
          ("bird.png" in prompt_post["text"], "shore.jpg" in prompt_post["text"].split("OpenCode continued without")[-1]),
          (True, False))
    check("vision OpenCode emits structured broker.attachment_omitted",
          (len(omitted_evs), omitted_evs[0]["attachments"], omitted_evs[0].get("dispatch_id")),
          (1, [{"path": str(bad), "name": "bird.png", "reason": "damaged"}], "disp-1"))

    # B. Text-only model + valid JPEG -> sends NO files, tells agent text-only, emits reason='text_only'.
    text_rows = [{"providerID": "fireworks-ai", "id": "accounts/fireworks/models/text-only",
                  "capabilities": {"input": ["text"]}}]
    sess_txt = StubOpenCodeSession("fireworks-ai/accounts/fireworks/models/text-only", text_rows)
    await sess_txt.send_message("Describe this", [att_dict(good, "image/jpeg")], dispatch_id="disp-2")
    prompt_txt = [b for m, p, b in sess_txt.sent_requests if m == "POST" and p.endswith("/prompt")][0]
    omitted_txt = [e for e in sess_txt.emitted if e.get("type") == "broker.attachment_omitted"]
    check("text-only OpenCode omits valid image from files[]", "files" in prompt_txt, False)
    check("text-only OpenCode tells agent model accepts text only",
          "this model accepts text only" in prompt_txt["text"] and "shore.jpg" in prompt_txt["text"],
          True)
    check("text-only OpenCode emits reason='text_only'",
          (len(omitted_txt), omitted_txt[0]["attachments"]),
          (1, [{"path": str(good), "name": "shore.jpg", "reason": "text_only"}]))

    # C. Steer with damaged image also emits broker.attachment_omitted with steer dispatch_id.
    sess._turn_active = True
    steer_seq = await sess.steer("Also look at this", [att_dict(bad, "image/png")], dispatch_id="steer-1")
    steer_omitted = [e for e in sess.emitted
                     if e.get("type") == "broker.attachment_omitted" and e.get("dispatch_id") == "steer-1"]
    check("steered message with damaged image emits structured omission",
          (steer_seq is not None, len(steer_omitted),
           steer_omitted[0]["attachments"][0]["reason"] if steer_omitted else None),
          (True, 1, "damaged"))


class FakeSession:
    n = 0

    def __init__(self, agent: str, provider: str, script: list[dict], *,
                 step_delay: float = 0.002):
        FakeSession.n += 1
        self.agent = agent
        self.provider = provider
        self.id = f"img-sess-{FakeSession.n}"
        self.model = None
        self.subs: set[asyncio.Queue] = set()
        self.script = list(script)
        self.step_delay = step_delay
        self.prompts: list[tuple[str, list[dict]]] = []
        self.background_tasks: list[dict] = []
        self.state = "running"
        self.seq = 0
        self.stopped = False

    def watch(self, q: asyncio.Queue) -> None:
        self.subs.add(q)

    def unwatch(self, q: asyncio.Queue) -> None:
        self.subs.discard(q)

    def replay(self, since: int = 0) -> list[dict]:
        return []

    def working_behind(self) -> bool:
        return False

    def busy(self) -> bool:
        return False

    def is_live(self) -> bool:
        return self.state == "running"

    def save(self) -> None:
        return None

    async def stop(self, reason: str | None = None) -> None:
        self.stopped = True
        self.state = "exited"

    async def send_message(self, text: str, attachments: list[dict] | None = None) -> int:
        self.prompts.append((text, list(attachments or [])))
        self.seq += 1
        events = list(self.script)

        async def pump() -> None:
            for ev in events:
                await asyncio.sleep(self.step_delay)
                self.seq += 1
                item = {**ev, "seq": self.seq}
                for q in list(self.subs):
                    q.put_nowait(item)

        asyncio.create_task(pump())
        return self.seq


class FakeBroker:
    def __init__(self) -> None:
        self.sessions: dict[str, FakeSession] = {}
        self.scripts: list[list[dict]] = []
        self.agent_scripts: dict[str, list[list[dict]]] = {}
        self.starts: list[dict] = []
        self.stopping = False
        self.remote = False
        self._active_sessions: dict[str, FakeSession] = {}

    def queue_script(self, events: list[dict], *, agent: str | None = None) -> None:
        if agent:
            self.agent_scripts.setdefault(agent, []).append(events)
        else:
            self.scripts.append(events)

    async def start_session(self, agent: str, session_id: str | None = None, *,
                            resume: bool = False, provider: str | None = None,
                            model: str | None = None, effort: str | None = None,
                            loam_thread_id: str | None = None):
        if self.agent_scripts.get(agent):
            script = self.agent_scripts[agent].pop(0)
        elif self.scripts:
            script = self.scripts.pop(0)
        else:
            script = [
                {"type": "assistant", "parent_tool_use_id": None,
                 "message": {"role": "assistant", "content": [{"type": "text", "text": "OK."}]}},
                {"type": "result", "parent_tool_use_id": None, "subtype": "success",
                 "is_error": False, "num_turns": 1},
            ]
        if resume and session_id and session_id in self._active_sessions:
            sess = self._active_sessions[session_id]
            sess.script = list(script)
            sess.state = "running"
        else:
            sess = FakeSession(agent, provider or "opencode", script)
            self._active_sessions[sess.id] = sess
        self.sessions[sess.id] = sess
        self.starts.append({
            "agent": agent, "session_id": session_id, "resume": resume,
            "provider": provider, "model": model, "new_id": sess.id,
        })
        return sess


async def wait_idle(eng, tid: str, persona: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        worker = eng.workers.get((tid, persona))
        if (tid, persona) not in eng.turns and (worker is None or worker.done()):
            await asyncio.sleep(0.02)
            if (tid, persona) not in eng.turns:
                return
        await asyncio.sleep(0.01)
    raise AssertionError(f"Timed out waiting for {(tid, persona)} to settle")


async def test_thread_engine_and_rescue() -> None:
    att_dir = cfg.ATTACHMENT_ROOT / "loam-ui" / "2026-12-17"
    good_jpg = make_image_with_ffmpeg(att_dir / "shore.jpg", color="blue", size="80x60")
    bad_png = att_dir / "bird.png"
    bad_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 292)
    other_jpg = make_image_with_ffmpeg(att_dir / "ridge.jpg", color="green", size="80x60")

    broker = FakeBroker()
    eng = engine_mod.ThreadEngine(broker)
    orig_defaults = threads.persona_defaults
    threads.persona_defaults = lambda persona, override=None: {
        "provider": override or "opencode",
        "model": "fireworks-ai/accounts/fireworks/models/vlm" if (override or "opencode") == "opencode" else "claude-sonnet-4-6",
        "effort": None,
    }
    try:
        def make_thread(title: str, engine: str = "opencode") -> str:
            t = threads.create("ada", title)
            threads.update(t["id"], engines={"ada": engine})
            return t["id"]

        # 1. Two images sent, one omitted pre-send on OpenCode -> normal reply,
        #    ZERO failure mark, only bad image marked, live SSE emitted, survives reload,
        #    vault Markdown record untouched.
        tid = make_thread("Two photos", "opencode")
        sse_q = eng.listen(tid)
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(bad_png), "name": "bird.png", "reason": "damaged"}],
             "text": "OpenCode continued without these images (the attachments could not be read): bird.png."},
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Only shore.jpg came through."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        m1 = eng.post_person(tid, "Look at these two",
                             attachments=[att_dict(good_jpg, "image/jpeg"), att_dict(bad_png, "image/png")])
        await wait_idle(eng, tid, "ada")
        eng.unlisten(tid, sse_q)

        sse_events = []
        while not sse_q.empty():
            sse_events.append(sse_q.get_nowait())
        att_evs = [e for e in sse_events if e.get("type") == "attachment.undelivered"]
        check("omitted image does NOT create a failure mark on a working reply",
              eng.marks_for(tid), [])
        check("live attachment.undelivered SSE emitted for bad image only",
              (len(att_evs), att_evs[0]["message_id"], att_evs[0]["path"],
               att_evs[0]["persona"], att_evs[0]["reason"]),
              (1, m1["id"], str(bad_png), "ada", "damaged"))

        # Check reload persistence via HTTP GET /v1/threads/<id> (and vault Markdown clean).
        class FakeWriter:
            def __init__(self) -> None:
                self.chunks: list[bytes] = []

            def write(self, data: bytes) -> None:
                self.chunks.append(data)

            async def drain(self) -> None:
                return None

            def json(self):
                raw = b"".join(self.chunks).decode()
                return int(raw.split()[1]), json.loads(raw.split("\r\n\r\n", 1)[1])

        srv = broker_mod.Server(broker)
        srv.threads = eng
        w = FakeWriter()
        await srv.threads_route("GET", [tid], {}, {}, w)
        http_status, http_body = w.json()
        owner_msg = next(m for m in http_body["messages"] if m["id"] == m1["id"])
        _, _, rec_path = threads.read(tid)
        check("GET /v1/threads/<id> returns undelivered on bad image only (survives reload)",
              (http_status, "undelivered" in owner_msg["attachments"][0],
               [(u["persona"], u["reason"]) for u in owner_msg["attachments"][1].get("undelivered", [])]),
              (200, False, [("ada", "damaged")]))
        check("vault Markdown record stays untouched by undelivered state",
              "undelivered" in rec_path.read_text(encoding="utf-8"), False)

        # 2. Omitted image does NOT hide 'ended without a reply' if the turn posts nothing.
        tid_empty = make_thread("Empty after omission", "opencode")
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(bad_png), "name": "bird.png", "reason": "damaged"}],
             "text": "OpenCode continued without these images (the attachments could not be read): bird.png."},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        m_emp = eng.post_person(tid_empty, "Empty reply test",
                                attachments=[att_dict(bad_png, "image/png")])
        await wait_idle(eng, tid_empty, "ada")
        marks_emp = eng.marks_for(tid_empty)
        check("omitted image does not hide empty-reply failure mark",
              (len(marks_emp), marks_emp[0].get("kind"), marks_emp[0].get("retryable"),
               len(threads.undelivered_for(tid_empty).get(m_emp["id"], {}))),
              (1, "empty", True, 1))

        # 3. Multi-agent chat: @ada (OpenCode) misses image, @iris (Claude) gets it -> only Ada named.
        tid_multi = make_thread("Multi agent", "opencode")
        threads.update(tid_multi, add=["iris"], engines={"ada": "opencode", "iris": "claude-code"})
        broker.queue_script([
            {"type": "broker.attachment_omitted",
             "attachments": [{"path": str(bad_png), "name": "bird.png", "reason": "text_only"}],
             "text": "OpenCode continued without these images (this model accepts text only): bird.png."},
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "I can't see images."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ], agent="ada")
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "I see it fine."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ], agent="iris")
        m_multi = eng.post_person(tid_multi, "@ada @iris look",
                                  attachments=[att_dict(bad_png, "image/png")])
        await wait_idle(eng, tid_multi, "ada")
        await wait_idle(eng, tid_multi, "iris")
        multi_undel = threads.undelivered_for(tid_multi)[m_multi["id"]][str(bad_png)]
        check("multi-agent thread names only the agent that missed the image",
              [(u["persona"], u["reason"]) for u in multi_undel],
              [("ada", "text_only")])

        # 4. Stuck-chat rescue A: OpenCode provider refuses an image that got through
        #    (bad_attachment) -> image marked, session poisoned, NEXT turn starts fresh
        #    with handoff summary + recent window and succeeds without replaying image!
        tid_stuck = make_thread("Stuck rescue A", "opencode")
        # Seed a prior handoff summary so we verify the fresh session carries it.
        saved_handoffs = threads.load_state("handoffs.json")
        saved_handoffs.setdefault(tid_stuck, {})["ada"] = {
            "text": "Earlier we planned Saturday's trail walk.",
            "through": "m0",
            "at": threads.now_iso(),
            "session_id": "older-sess",
            "source_due": 0,
            "workspace_digest": __import__("hashlib").sha256(b"").hexdigest(),
        }
        threads.save_state("handoffs.json", saved_handoffs)

        starts_before = len(broker.starts)
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "HTTP 400 Bad Request: Failed to decode image"},
        ])
        m_bad = eng.post_person(tid_stuck, "What is on this trail?",
                                attachments=[att_dict(other_jpg, "image/jpeg")])
        await wait_idle(eng, tid_stuck, "ada")
        kept_after_fail = threads.session_for(tid_stuck, "ada")
        s1_id = kept_after_fail["session_id"]
        marks_stuck = eng.marks_for(tid_stuck)
        undel_stuck = threads.undelivered_for(tid_stuck).get(m_bad["id"], {}).get(str(other_jpg), [])
        check("OpenCode bad_attachment marks thumbnail, keeps non-retryable mark, poisons session",
              (marks_stuck[0]["kind"], marks_stuck[0].get("retryable"),
               [(u["persona"], u["reason"]) for u in undel_stuck],
               kept_after_fail.get("poisoned")),
              ("bad_attachment", None, [("ada", "damaged")], "bad_attachment"))

        # Next turn: plain follow-up must start a fresh session with summary + text window!
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Back online on a fresh session!"}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_stuck, "Never mind the photo, which trail is best?")
        await wait_idle(eng, tid_stuck, "ada")
        new_starts = broker.starts[starts_before:]
        s2_id = new_starts[-1]["new_id"]
        s2_sess = broker._active_sessions[s2_id]
        kept_after_ok = threads.session_for(tid_stuck, "ada")
        check("next turn after OpenCode bad_attachment starts fresh session, closes old, carries summary, clears poisoned",
              (new_starts[-1]["resume"], s2_id != s1_id, broker._active_sessions[s1_id].stopped,
               "Earlier we planned Saturday's trail walk." in s2_sess.prompts[0][0],
               s2_sess.prompts[0][1] == [],
               kept_after_ok.get("session_id") == s2_id,
               kept_after_ok.get("poisoned")),
              (False, True, True, True, True, True, None))

        # 5. Stuck-chat rescue B: pre-existing stuck OpenCode session (poisoned before deploy,
        #    no poisoned flag in sessions.json and no mark in marks.json) fails on a plain
        #    text follow-up with bad_attachment -> immediately rescues via _RetryFresh!
        tid_pre = make_thread("Already stuck chat", "opencode")
        old_sess = FakeSession("ada", "opencode", [])
        broker._active_sessions[old_sess.id] = old_sess
        broker.sessions[old_sess.id] = old_sess
        threads.remember_session(tid_pre, "ada", old_sess.id, "opencode", "m0")

        starts_pre = len(broker.starts)
        # Attempt 1 on resumed old_sess fails replaying earlier bad image; Attempt 2 on fresh session succeeds.
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "HTTP 400: cannot identify image file"},
        ])
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Unstuck right away!"}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_pre, "Can you hear me now?")
        await wait_idle(eng, tid_pre, "ada")
        pre_starts = broker.starts[starts_pre:]
        _, pre_msgs, _ = threads.read(tid_pre)
        check("pre-existing stuck OpenCode session auto-rescues on first text follow-up via fresh session",
              (len(pre_starts), pre_starts[0]["resume"], pre_starts[1]["resume"],
               pre_starts[1]["new_id"] != old_sess.id, eng.marks_for(tid_pre),
               [m["text"] for m in pre_msgs if m["author"] == "ada"]),
              (2, True, False, True, [], ["Unstuck right away!"]))

        # 6. Other three providers (Claude Code, Codex, Antigravity): bad_attachment marks thumbnail too!
        for prov in ("claude-code", "codex", "antigravity"):
            tid_p = make_thread(f"Bad image on {prov}", prov)
            broker.queue_script([
                {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
                 "is_error": True, "result": "400 invalid_image: could not process image"},
            ])
            mp = eng.post_person(tid_p, "See this", attachments=[att_dict(other_jpg, "image/jpeg")])
            await wait_idle(eng, tid_p, "ada")
            undel_p = threads.undelivered_for(tid_p).get(mp["id"], {}).get(str(other_jpg), [])
            marks_p = eng.marks_for(tid_p)
            check(f"{prov}: bad_attachment marks thumbnail and keeps failure mark",
                  (marks_p[0]["kind"], [(u["persona"], u["reason"]) for u in undel_p]),
                  ("bad_attachment", [("ada", "damaged")]))

        # 7. Retry after switching to a working model clears the undelivered mark cleanly.
        tid_clr = make_thread("Clear on retry", "opencode")
        broker.queue_script([
            {"type": "result", "parent_tool_use_id": None, "subtype": "error_during_execution",
             "is_error": True, "result": "400: this model does not support image input"},
        ])
        m_clr = eng.post_person(tid_clr, "Look", attachments=[att_dict(good_jpg, "image/jpeg")])
        await wait_idle(eng, tid_clr, "ada")
        check("provider text-only refusal marks reason='text_only'",
              [(u["persona"], u["reason"]) for u in threads.undelivered_for(tid_clr)[m_clr["id"]][str(good_jpg)]],
              [("ada", "text_only")])
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Now I see it."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.retry_turn(tid_clr, "ada", m_clr["id"])
        await wait_idle(eng, tid_clr, "ada")
        check("successful retry clears prior undelivered mark for that persona",
              threads.undelivered_for(tid_clr), {})

        # 8. Deleting a thread prunes undelivered.json.
        threads.delete(tid)
        check("threads.delete prunes undelivered.json",
              threads.undelivered_for(tid), {})

        # 8b. HTTP GET /v1/threads/<id> returns decorated undelivered attachment across reload,
        #     and pre-existing Part 1 bad_attachment mark forces a fresh OpenCode session.
        tid_p1 = make_thread("Part 1 stuck chat", "opencode")
        old_p1 = FakeSession("ada", "opencode", [])
        broker._active_sessions[old_p1.id] = old_p1
        broker.sessions[old_p1.id] = old_p1
        threads.remember_session(tid_p1, "ada", old_p1.id, "opencode", "m0")
        eng.mark(tid_p1, "ada", "Ada's turn failed: OpenCode couldn't read the attachment",
                 kind="bad_attachment", provider="opencode")
        starts_p1 = len(broker.starts)
        broker.queue_script([
            {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Fresh from Part 1 mark."}]}},
            {"type": "result", "parent_tool_use_id": None, "subtype": "success",
             "is_error": False, "num_turns": 1},
        ])
        eng.post_person(tid_p1, "Try again without image")
        await wait_idle(eng, tid_p1, "ada")
        p1_starts = broker.starts[starts_p1:]
        check("Part 1 bad_attachment mark forces fresh OpenCode session on next turn",
              (len(p1_starts), p1_starts[0]["resume"], p1_starts[0]["new_id"] != old_p1.id),
              (1, False, True))

        # 9. Classifier recognizes Fireworks/PIL/text-only image refusal messages.
        for sample, want_text_only in [
            ("HTTP 400: Failed to decode image", False),
            ("cannot identify image file <_io.BytesIO>", False),
            ("OSError: image file is truncated (42 bytes not processed)", False),
            ("This model does not support image input", True),
            ("image_url is not supported by this model", True),
        ]:
            f = failures.classify("opencode", raw_error=sample, retryable=True)
            check(f"classifier maps {sample[:40]!r} to bad_attachment",
                  (f.kind, f.retryable, failures.is_text_only_image_error(sample)),
                  ("bad_attachment", False, want_text_only))
    finally:
        threads.persona_defaults = orig_defaults


def main() -> int:
    try:
        test_inline_image_sanitization()
        asyncio.run(test_opencode_session_payload_and_steer())
        asyncio.run(test_thread_engine_and_rescue())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
