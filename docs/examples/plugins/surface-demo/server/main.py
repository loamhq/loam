"""Surface Demo: minimal reference surface plugin (stdlib only, no broker token).

See ../PLUGIN.md for the manifest and contract.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

PORT = int(os.environ.get("PORT", "8000"))
SURFACE_URL = os.environ.get("LOAM_PLUGIN_SURFACE_URL", "").rstrip("/")
SURFACE_TOKEN_FILE = os.environ.get("LOAM_PLUGIN_SURFACE_TOKEN_FILE", "")


class SurfaceError(RuntimeError):
    def __init__(self, status: int, body: Any):
        self.status = status
        self.body = body
        super().__init__(f"surface HTTP {status}: {body}")


class SurfaceClient:
    """Thin stdlib client for a plugin's scoped Loam surface endpoint."""

    def __init__(self, base_url: str | None = None, token_file: str | None = None):
        self.base_url = (base_url or SURFACE_URL).rstrip("/")
        self.token_file = token_file or SURFACE_TOKEN_FILE
        if not self.base_url:
            raise RuntimeError("LOAM_PLUGIN_SURFACE_URL is not set")
        if not self.token_file:
            raise RuntimeError("LOAM_PLUGIN_SURFACE_TOKEN_FILE is not set")
        parsed = urllib.parse.urlsplit(self.base_url)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
            raise RuntimeError(f"unexpected surface URL: {self.base_url!r}")
        self._host = parsed.hostname or "127.0.0.1"
        self._port = parsed.port or 80
        self._prefix = parsed.path.rstrip("/")

    def _token(self) -> str:
        return Path(self.token_file).read_text(encoding="utf-8").strip()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"X-Loam-Surface-Token": self._token()}
        if extra:
            headers.update(extra)
        return headers

    def request(self, method: str, path: str, body: dict | None = None,
                *, timeout: float = 30.0) -> tuple[int, Any]:
        raw = b""
        headers = self._headers()
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw))
        conn = http.client.HTTPConnection(self._host, self._port, timeout=timeout)
        try:
            conn.request(method, f"{self._prefix}{path}", body=raw or None, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        finally:
            conn.close()
        try:
            parsed = json.loads(data.decode("utf-8")) if data else {}
        except ValueError:
            parsed = data.decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise SurfaceError(resp.status, parsed)
        return resp.status, parsed

    def upload_attachment(self, thread_id: str, filename: str, content: bytes,
                          content_type: str = "audio/ogg") -> dict[str, Any]:
        boundary = f"loam-surface-{uuid.uuid4().hex}"
        part_head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        part_tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
        payload = part_head + content + part_tail
        headers = self._headers({
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(payload)),
        })
        conn = http.client.HTTPConnection(self._host, self._port, timeout=30.0)
        try:
            conn.request(
                "POST",
                f"{self._prefix}/threads/{urllib.parse.quote(thread_id, safe='')}/attachments",
                body=payload,
                headers=headers,
            )
            resp = conn.getresponse()
            data = resp.read()
        finally:
            conn.close()
        parsed = json.loads(data.decode("utf-8")) if data else {}
        if resp.status >= 400:
            raise SurfaceError(resp.status, parsed)
        if isinstance(parsed, dict) and isinstance(parsed.get("attachments"), list) and parsed["attachments"]:
            return parsed["attachments"][0]
        return parsed

    def stream_events(self, path: str = "/events",
                      stop_event: threading.Event | None = None,
                      *, timeout: float = 15.0) -> Iterator[dict[str, Any]]:
        conn = http.client.HTTPConnection(self._host, self._port, timeout=timeout)
        try:
            conn.request("GET", f"{self._prefix}{path}", headers=self._headers({
                "Accept": "text/event-stream",
            }))
            resp = conn.getresponse()
            if resp.status >= 400:
                raw = resp.read().decode("utf-8", errors="replace")
                raise SurfaceError(resp.status, raw)
            sock = getattr(getattr(resp.fp, "raw", None), "_sock", None)
            if sock is not None:
                sock.settimeout(0.25)
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    line = resp.readline()
                except TimeoutError:
                    continue
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text.startswith("data:"):
                    payload = text[5:].strip()
                    if payload:
                        try:
                            yield json.loads(payload)
                        except ValueError:
                            continue
        finally:
            conn.close()

    def agents(self) -> list[dict[str, Any]]:
        _, data = self.request("GET", "/agents")
        return list(data.get("agents") or [])

    def list_threads(self, archived: bool = False) -> list[dict[str, Any]]:
        qs = "?archived=1" if archived else ""
        _, data = self.request("GET", f"/threads{qs}")
        return list(data.get("threads") or [])

    def create_thread(self, members: list[str] | None = None,
                      default: str | None = None,
                      title: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if members is not None:
            body["members"] = members
        if default is not None:
            body["default"] = default
        if title is not None:
            body["title"] = title
        _, data = self.request("POST", "/threads", body)
        return data

    def get_thread(self, thread_id: str, *, after: str | None = None,
                   limit: int | None = None) -> dict[str, Any]:
        params = {}
        if after:
            params["after"] = after
        if limit is not None:
            params["limit"] = str(limit)
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        _, data = self.request(
            "GET", f"/threads/{urllib.parse.quote(thread_id, safe='')}{qs}"
        )
        return data

    def send_message(self, thread_id: str, text: str, sender: dict[str, Any],
                     *, attachments: list[str | dict[str, Any]] | None = None,
                     reply_to: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"text": text, "sender": sender}
        if attachments:
            body["attachments"] = [
                a["path"] if isinstance(a, dict) else a for a in attachments
            ]
        if reply_to:
            body["reply_to"] = reply_to
        _, data = self.request(
            "POST",
            f"/threads/{urllib.parse.quote(thread_id, safe='')}/messages",
            body,
        )
        return data

    def stop_turn(self, thread_id: str, persona: str | None = None) -> dict[str, Any]:
        body = {"persona": persona} if persona else {}
        _, data = self.request(
            "POST",
            f"/threads/{urllib.parse.quote(thread_id, safe='')}/stop",
            body,
        )
        return data

    def retry_turn(self, thread_id: str, persona: str | None = None) -> dict[str, Any]:
        body = {"persona": persona} if persona else {}
        _, data = self.request(
            "POST",
            f"/threads/{urllib.parse.quote(thread_id, safe='')}/retry",
            body,
        )
        return data


def sample_ogg_bytes() -> bytes:
    """Minimal valid Ogg/Opus header bytes for testing voice-note uploads."""
    return b"OggS\x00\x02" + b"\x00" * 22 + b"OpusHead\x01\x01\x38\x01\x80\xbb\x00\x00\x00\x00\x00"


def _wait_for_event(events: list[dict[str, Any]], cond: threading.Condition,
                    predicate, timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    with cond:
        while True:
            for ev in events:
                if predicate(ev):
                    return ev
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for surface event")
            cond.wait(timeout=min(0.25, remaining))


def run_roundtrip(client: SurfaceClient, *,
                  agent: str | None = None,
                  title: str = "Surface demo round trip",
                  no_seat_prompt: str = "please-trigger-no-seat",
                  on_ready_for_agent_post=None) -> dict[str, Any]:
    """Exercise the full surface lifecycle through Loam's scoped gateway.

    Steps:
      1. Start a conversation with an agent.
      2. Send as owner and hear the reply over SSE and polling.
      3. Send as a named non-owner (Jordan) and hear the reply.
      4. Upload and send a voice-note (.ogg) attachment and hear the reply.
      5. Trigger a capacity failure (NoSeat), hear its plain-word mark, and retry.
      6. Hear an agent speak first (out-of-band post into this conversation).
    """
    agents = client.agents()
    if not agents:
        raise RuntimeError("no agents available on surface")
    chosen = agent or agents[0]["id"]

    created = client.create_thread(members=[chosen], default=chosen, title=title)
    tid = created["id"]
    log: dict[str, Any] = {
        "agent": chosen,
        "thread_id": tid,
        "surface": created.get("surface"),
        "steps": [],
    }

    events: list[dict[str, Any]] = []
    cond = threading.Condition()
    stop_sse = threading.Event()
    sse_ready = threading.Event()

    def _reader() -> None:
        try:
            for ev in client.stream_events(
                f"/threads/{urllib.parse.quote(tid, safe='')}/events",
                stop_event=stop_sse,
                timeout=30.0,
            ):
                with cond:
                    events.append(ev)
                    if ev.get("type") == "thread.snapshot":
                        sse_ready.set()
                    cond.notify_all()
        except OSError:
            pass

    reader_thread = threading.Thread(target=_reader, daemon=True)
    reader_thread.start()
    if not sse_ready.wait(timeout=10.0):
        stop_sse.set()
        raise TimeoutError("thread SSE stream did not open")

    try:
        # Step 1: Send as owner and hear reply (SSE + polling)
        sent_owner = client.send_message(
            tid, "Hello from the owner on Surface Demo.",
            sender={"role": "owner"},
        )
        owner_msg_id = sent_owner["message"]["id"]
        reply_owner = _wait_for_event(
            events, cond,
            lambda e: e.get("type") == "message.done"
            and (e.get("message") or {}).get("author") == chosen
            and (e.get("message") or {}).get("id") != owner_msg_id,
        )["message"]
        polled = client.get_thread(tid, after=owner_msg_id)
        log["steps"].append({
            "step": "owner_message",
            "sent_id": owner_msg_id,
            "reply_id": reply_owner["id"],
            "reply_text": reply_owner["text"],
            "polled_ids": [m["id"] for m in polled.get("messages", [])],
        })

        # Step 2: Send as a named non-owner
        seen_ids = {owner_msg_id, reply_owner["id"]}
        sent_other = client.send_message(
            tid, "Hi, this is Jordan checking in from the same chat.",
            sender={"role": "other", "name": "Jordan"},
        )
        other_msg_id = sent_other["message"]["id"]
        seen_ids.add(other_msg_id)
        reply_other = _wait_for_event(
            events, cond,
            lambda e: e.get("type") == "message.done"
            and (e.get("message") or {}).get("author") == chosen
            and (e.get("message") or {}).get("id") not in seen_ids,
        )["message"]
        seen_ids.add(reply_other["id"])
        log["steps"].append({
            "step": "non_owner_message",
            "sent_id": other_msg_id,
            "sent_author": sent_other["message"].get("author"),
            "sent_sender": sent_other["message"].get("sender"),
            "reply_id": reply_other["id"],
            "reply_text": reply_other["text"],
        })

        # Step 3: Upload and send a voice attachment (.ogg)
        uploaded = client.upload_attachment(
            tid, "voice-note.ogg", sample_ogg_bytes(), "audio/ogg"
        )
        sent_voice = client.send_message(
            tid, "Voice note attached.",
            sender={"role": "owner"},
            attachments=[uploaded["path"]],
        )
        voice_msg_id = sent_voice["message"]["id"]
        seen_ids.add(voice_msg_id)
        reply_voice = _wait_for_event(
            events, cond,
            lambda e: e.get("type") == "message.done"
            and (e.get("message") or {}).get("author") == chosen
            and (e.get("message") or {}).get("id") not in seen_ids,
        )["message"]
        seen_ids.add(reply_voice["id"])
        log["steps"].append({
            "step": "voice_attachment",
            "attachment": uploaded,
            "sent_id": voice_msg_id,
            "reply_id": reply_voice["id"],
            "reply_text": reply_voice["text"],
        })

        # Step 4: Hear a failure with its plain-word reason (e.g. NoSeat) and retry
        sent_fail = client.send_message(
            tid, no_seat_prompt,
            sender={"role": "owner"},
        )
        fail_msg_id = sent_fail["message"]["id"]
        seen_ids.add(fail_msg_id)
        mark_ev = _wait_for_event(
            events, cond,
            lambda e: e.get("type") == "turn.mark"
            and e.get("persona") == chosen
            and bool(e.get("text"))
            and bool(e.get("kind")),
        )
        mark = {k: v for k, v in mark_ev.items() if k != "type"}
        polled_after_fail = client.get_thread(tid, after=voice_msg_id)
        client.retry_turn(tid, persona=chosen)
        reply_retry = _wait_for_event(
            events, cond,
            lambda e: e.get("type") == "message.done"
            and (e.get("message") or {}).get("author") == chosen
            and (e.get("message") or {}).get("id") not in seen_ids,
        )["message"]
        seen_ids.add(reply_retry["id"])
        log["steps"].append({
            "step": "failure_and_retry",
            "mark": mark,
            "polled_marks": polled_after_fail.get("marks", []),
            "retry_reply_id": reply_retry["id"],
            "retry_reply_text": reply_retry["text"],
        })

        # Step 5: Hear an agent speak first (unsolicited post)
        if on_ready_for_agent_post is not None:
            on_ready_for_agent_post(tid, chosen)
            first_ev = _wait_for_event(
                events, cond,
                lambda e: e.get("type") == "message.done"
                and (e.get("message") or {}).get("author") == chosen
                and (e.get("message") or {}).get("id") not in seen_ids,
            )["message"]
            seen_ids.add(first_ev["id"])
            polled_first = client.get_thread(tid, after=reply_retry["id"])
            log["steps"].append({
                "step": "agent_speaks_first",
                "message_id": first_ev["id"],
                "text": first_ev["text"],
                "polled_ids": [m["id"] for m in polled_first.get("messages", [])],
            })
    finally:
        stop_sse.set()
        reader_thread.join(timeout=2.0)

    return log


def _serve() -> None:
    events_seen: list[dict[str, Any]] = []
    lock = threading.Lock()
    stop_event = threading.Event()

    def _watch_surface() -> None:
        if not SURFACE_URL or not SURFACE_TOKEN_FILE:
            return
        client = SurfaceClient()
        while not stop_event.is_set():
            try:
                for ev in client.stream_events("/events", stop_event=stop_event, timeout=60.0):
                    with lock:
                        events_seen.append(ev)
                        if len(events_seen) > 50:
                            del events_seen[:-50]
            except (OSError, SurfaceError):
                time.sleep(2.0)

    threading.Thread(target=_watch_surface, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            threads_list: list[dict[str, Any]] = []
            err: str | None = None
            if SURFACE_URL and SURFACE_TOKEN_FILE:
                try:
                    threads_list = SurfaceClient().list_threads()
                except Exception as exc:  # noqa: BLE001
                    err = str(exc)
            with lock:
                recent = list(events_seen[-10:])
            body = json.dumps({
                "plugin": os.environ.get("LOAM_PLUGIN_ID", "surface-demo"),
                "surface_url": SURFACE_URL,
                "threads": len(threads_list),
                "recent_events": len(recent),
                "error": err,
            }, indent=2).encode("utf-8") + b"\n"
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            print("surface-demo: " + fmt % args, flush=True)

    print(f"surface-demo: listening on 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Loam Surface Demo plugin")
    parser.add_argument("--roundtrip", action="store_true",
                        help="Run the full surface conversation round trip and print JSON")
    parser.add_argument("--agent", default=None, help="Agent id to talk to")
    args = parser.parse_args(argv)
    if args.roundtrip:
        result = run_roundtrip(SurfaceClient(), agent=args.agent)
        print(json.dumps(result, indent=2))
        return 0
    _serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
