#!/usr/bin/env python3
"""Exercise Web Push notifications end to end: RFC 8291 encryption, RFC 8292 VAPID
JWTs, VAPID secret permissions, broker routes, settings CLI parity, bin/notify,
mcp/engineer_server.py `notify` over stdio, level filtering, per-device toggles,
visible-thread presence suppression, and 410/404 subscription cleanup.

Run: python3 tests/run-all test_notifications.py
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import http.server
import importlib.machinery
import importlib.util
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-notif-test-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_HOST_SETTINGS"] = str(TMP / "broker" / "settings.json")
os.environ["LOAM_VAPID_FILE"] = str(TMP / "secrets" / "vapid.json")
os.environ["LOAM_NOTIFICATIONS_FILE"] = str(TMP / "state" / "notifications" / "state.json")
os.environ["LOAM_ALLOW_LOCAL_PUSH"] = "1"

for who, display in (("ada", "Ada Lovelace"), ("iris", "Iris")):
    (TMP / "ai-labs" / who).mkdir(parents=True)
    (TMP / "ai-labs" / who / "agent.json").write_text(
        json.dumps({"name": who, "display": display}), encoding="utf-8")
(TMP / "vault" / "15_CONVERSATIONS").mkdir(parents=True)
(TMP / "vault" / "40_PROJECTS" / "Loam").mkdir(parents=True)
(TMP / "vault" / "40_PROJECTS" / "Loam" / "notes.md").write_text("# Notes\n", encoding="utf-8")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_broker as cfg  # noqa: E402
import loam_notifications as ln  # noqa: E402
import loam_settings as settings  # noqa: E402
import loam_thread_engine as thread_engine  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p, "name": p.capitalize()} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
TOKEN_FILE = TMP / "broker" / "token"
TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
TOKEN_FILE.write_text("test-broker-token-notif\n", encoding="utf-8")
cfg.TOKEN_PATH = TOKEN_FILE
os.environ["LOAM_BROKER_TOKEN_FILE"] = str(TOKEN_FILE)

results: list[bool] = []


def check(label: str, ok: bool, detail: object = "") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:70}"
          f"{'  | ' + str(detail)[:220] if detail != '' else ''}")


def b64u_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def b64u_enc(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def decrypt_aes128gcm(body: bytes, ua_private: ec.EllipticCurvePrivateKey, auth_secret: bytes) -> bytes:
    salt = body[:16]
    _rs = struct.unpack("!I", body[16:20])[0]
    keyid_len = body[20]
    as_public = body[21 : 21 + keyid_len]
    ciphertext = body[21 + keyid_len :]
    ua_public = ua_private.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    as_pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public)
    ecdh_secret = ua_private.exchange(ec.ECDH(), as_pub_key)
    prk_key = hmac.new(auth_secret, ecdh_secret, hashlib.sha256).digest()
    ikm = hmac.new(prk_key, b"WebPush: info\x00" + ua_public + as_public + b"\x01", hashlib.sha256).digest()[:32]
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    cek = hmac.new(prk, b"Content-Encoding: aes128gcm\x00\x01", hashlib.sha256).digest()[:16]
    nonce = hmac.new(prk, b"Content-Encoding: nonce\x00\x01", hashlib.sha256).digest()[:12]
    plain_padded = AESGCM(cek).decrypt(nonce, ciphertext, None)
    idx = plain_padded.rfind(b"\x02")
    assert idx >= 0
    return plain_padded[:idx]


def verify_vapid_header(auth_header: str, expected_pub_b64: str, expected_aud: str) -> dict:
    assert auth_header.startswith("vapid ")
    parts = dict(kv.strip().split("=", 1) for kv in auth_header[6:].split(","))
    assert parts["k"] == expected_pub_b64
    h_b64, c_b64, s_b64 = parts["t"].split(".")
    header = json.loads(b64u_dec(h_b64))
    claims = json.loads(b64u_dec(c_b64))
    assert header == {"typ": "JWT", "alg": "ES256"}
    assert claims["aud"] == expected_aud
    assert claims["sub"].startswith(("https://", "mailto:"))
    raw_sig = b64u_dec(s_b64)
    assert len(raw_sig) == 64
    r = int.from_bytes(raw_sig[:32], "big")
    s = int.from_bytes(raw_sig[32:], "big")
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64u_dec(expected_pub_b64))
    pub.verify(encode_dss_signature(r, s), f"{h_b64}.{c_b64}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
    return claims


def make_subscriber() -> tuple[ec.EllipticCurvePrivateKey, str, bytes, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_b64 = b64u_enc(priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    ))
    auth = os.urandom(16)
    return priv, pub_b64, auth, b64u_enc(auth)


# -- 1. RFC 8291 Appendix A exact vector & VAPID key storage -----------------

ua_pub_vec = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
as_priv_vec = ec.derive_private_key(
    int.from_bytes(b64u_dec("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"),
    ec.SECP256R1(),
)
expected_vec = b64u_dec(
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"
    "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"
    "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)
got_vec = ln.encrypt_payload(
    b"When I grow up, I want to be a watermelon",
    ua_pub_vec,
    "BTBZMqHH6r4Tts7J_aSIgg",
    salt=b64u_dec("DGv6ra1nlYgDCS1FRnbzlw"),
    as_private_key=as_priv_vec,
    record_size=4096,
)
check("RFC 8291 Section 5 aes128gcm test vector matches byte-for-byte", got_vec == expected_vec)

vapid1 = ln.ensure_vapid()
vapid2 = ln.ensure_vapid()
vapid_file = ln.vapid_path()
check("VAPID keypair persists across calls", vapid1["public_key"] == vapid2["public_key"] and len(b64u_dec(vapid1["public_key"])) == 65)
check("VAPID file mode is 0600 inside 0700 dir",
      stat.S_IMODE(vapid_file.stat().st_mode) == 0o600
      and stat.S_IMODE(vapid_file.parent.stat().st_mode) == 0o700)

# Non-HTTPS endpoint rejected when LOAM_ALLOW_LOCAL_PUSH is unset.
os.environ.pop("LOAM_ALLOW_LOCAL_PUSH", None)
try:
    ln.subscribe_device({"endpoint": "http://127.0.0.1:9999/push", "keys": {"p256dh": ua_pub_vec, "auth": "BTBZMqHH6r4Tts7J_aSIgg"}})
    check("non-HTTPS push endpoint rejected by default", False)
except ln.NotificationError as exc:
    check("non-HTTPS push endpoint rejected by default", exc.status == 400, exc.message)
os.environ["LOAM_ALLOW_LOCAL_PUSH"] = "1"

# -- 1b. Plain-text preview formatting for automatic reply notifications ------

check("format_preview strips reply marker, markdown, links, wiki-links & preserves snake_case",
      ln.format_preview(
          "↩ m12\n## **Done!**\n\nSee [[40_PROJECTS/Loam/notes|the notes]] and "
          "[[40_PROJECTS/Loam/plan.md]] plus [status](https://example.com) in `lib/loam_notifications.py`."
      ) == "Done! See the notes and plan plus status in lib/loam_notifications.py.")

check("format_preview strips fenced visual blocks and keeps surrounding prose",
      ln.format_preview(
          "Summary ready.\n\n```visual Chart\n<svg><rect width='10' height='10'/></svg>\n```\nAll green."
      ) == "Summary ready. All green.")

check("format_preview handles visual-only, image-only, and empty messages",
      ln.format_preview("```visual Only\n<div>hi</div>\n```") == "Shared a visual"
      and ln.format_preview("![shot](attachments/a.png)") == "Sent an image"
      and ln.format_preview("", attachments=[{"name": "shot.png", "mime": "image/png"}]) == "Sent an image"
      and ln.format_preview("   ") == "Replied")

long_msg = " ".join(f"word{i}" for i in range(80))
trunc = ln.format_preview(long_msg, max_chars=80)
check("format_preview truncates long messages cleanly on word boundary",
      len(trunc) <= 80 and trunc.endswith("…") and not trunc[:-1].endswith(" "), trunc)


# -- 2. Mock push service + real loopback session-broker ---------------------

received_pushes: list[dict] = []
status_by_path: dict[str, int] = {}


class PushHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        body = self.rfile.read(length)
        status = status_by_path.get(self.path, 201)
        received_pushes.append({
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
            "status": status,
        })
        self.send_response(status)
        self.end_headers()

    def log_message(self, fmt: str, *args: object) -> None:
        pass


push_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), PushHandler)
push_port = push_server.server_address[1]
push_origin = f"http://127.0.0.1:{push_port}"
push_thread = threading.Thread(target=push_server.serve_forever, daemon=True)
push_thread.start()

loader = importlib.machinery.SourceFileLoader("session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)


def api_call(base: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{base}{path}",
        method=method,
        data=data,
        headers={"Authorization": "Bearer test-broker-token-notif", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


async def run_broker_tests() -> None:
    loop = asyncio.get_running_loop()
    broker = broker_mod.Broker()
    srv = broker_mod.Server(broker)
    server = await asyncio.start_server(srv.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    os.environ["LOAM_BROKER_URL"] = base

    def drain_notify_tasks() -> None:
        async def _drain() -> None:
            while True:
                pending = [
                    t for t in list(getattr(srv.threads, "_notify_tasks", ()) or ())
                    if not t.done()
                ]
                if not pending:
                    # Yield a tick so done callbacks (tasks.discard) run before re-checking.
                    await asyncio.sleep(0)
                    if not [
                        t for t in list(getattr(srv.threads, "_notify_tasks", ()) or ())
                        if not t.done()
                    ]:
                        break
                    continue
                await asyncio.gather(*pending, return_exceptions=True)
                await asyncio.sleep(0)

        asyncio.run_coroutine_threadsafe(_drain(), loop).result(timeout=15)

    def post_agent_reply(
        tid: str,
        persona: str,
        text: str,
        *,
        auto_title: bool = False,
        seq: int = 1,
    ) -> dict:
        class _FakeSession:
            id = f"sess-auto-{seq}"
            provider = "claude-code"
            last_activity = None

        reply = thread_engine.Reply()
        reply.ordered = [{"text": text}]
        reply.events = [{"type": "result", "seq": seq}]
        turn = thread_engine.Turn(tid, persona, 0, f"m{seq}", auto_title=auto_title)

        async def _do() -> dict:
            return srv.threads.post_reply(turn, _FakeSession(), reply, "claude-code", "claude-sonnet", "done", mentions=False)

        msg = asyncio.run_coroutine_threadsafe(_do(), loop).result(timeout=15)
        drain_notify_tasks()
        return msg

    def work() -> None:
        t_meta = threads.create(title="Notifications check", persona="ada")
        tid = t_meta["id"]

        st, data = api_call(base, "GET", "/v1/settings/notifications")
        check("GET /v1/settings/notifications returns defaults & public VAPID key",
              st == 200 and data["level"] == "everything" and data["devices"] == []
              and data["vapid_public_key"] == vapid1["public_key"] and "private_key_pem" not in data)

        # Subscribe two devices (phone + laptop).
        phone_priv, phone_pub, phone_auth, phone_auth_b64 = make_subscriber()
        laptop_priv, laptop_pub, laptop_auth, laptop_auth_b64 = make_subscriber()
        phone_ep = f"{push_origin}/push/phone"
        laptop_ep = f"{push_origin}/push/laptop"

        st, sub_phone = api_call(base, "POST", "/v1/notifications/subscriptions", {
            "endpoint": phone_ep,
            "keys": {"p256dh": phone_pub, "auth": phone_auth_b64},
            "label": "Chrome on Android",
            "origin": "https://loam.example.com",
        })
        check("subscribe phone device", st == 200 and sub_phone["ok"] and sub_phone["device"]["label"] == "Chrome on Android")
        phone_id = sub_phone["device"]["id"]
        phone_hash = sub_phone["device"]["endpoint_hash"]

        st, sub_laptop = api_call(base, "POST", "/v1/notifications/subscriptions", {
            "endpoint": laptop_ep,
            "keys": {"p256dh": laptop_pub, "auth": laptop_auth_b64},
            "label": "Chrome on macOS",
            "origin": "https://loam.example.com",
        })
        check("subscribe laptop device", st == 200 and len(sub_laptop["devices"]) == 2)
        laptop_id = sub_laptop["device"]["id"]
        laptop_hash = sub_laptop["device"]["endpoint_hash"]

        # State file permissions check.
        check("notifications state.json is mode 0600",
              stat.S_IMODE(ln.state_path().stat().st_mode) == 0o600)

        # Send via bin/notify CLI (simulating a thread turn via LOAM_SESSION_ID).
        fake_session = "sess-notif-turn-1"
        sess_dir = Path(os.environ["LOAM_THREADS_STATE"]) / "steps" / "sessions"
        sess_dir.mkdir(parents=True, exist_ok=True)
        (sess_dir / fake_session).write_text(tid, encoding="utf-8")

        received_pushes.clear()
        conv_env = {k: v for k, v in os.environ.items() if k != "LOAM_WAKE"}
        conv_env.update({"LOAM_AGENT": "ada", "LOAM_SESSION_ID": fake_session})
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--", "Deploy finished — ready to check."],
            env=conv_env,
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("bin/notify delivers to both enabled devices & auto-detects thread",
              proc.returncode == 0 and out.get("ok") and out.get("delivered") == 2
              and out.get("target") == f"/threads/{tid}", out)
        check("push service received 2 encrypted pushes", len(received_pushes) == 2)
        by_path = {p["path"]: p for p in received_pushes}
        phone_msg = json.loads(decrypt_aes128gcm(by_path["/push/phone"]["body"], phone_priv, phone_auth))
        claims = verify_vapid_header(by_path["/push/phone"]["headers"]["authorization"], vapid1["public_key"], push_origin)
        check("decrypted payload uses display name, Declarative Web Push, tag & high urgency",
              phone_msg["web_push"] == 8030
              and phone_msg["mutable"] is True
              and phone_msg["notification"]["title"] == "Ada Lovelace · Notifications check"
              and phone_msg["notification"]["body"] == "Deploy finished — ready to check."
              and phone_msg["notification"]["navigate"] == f"https://loam.example.com/threads/{tid}"
              and phone_msg["notification"]["tag"] == f"loam-thread-{tid}"
              and phone_msg["notification"]["data"]["agent"] == "ada"
              and phone_msg["notification"]["data"]["agent_name"] == "Ada Lovelace"
              and phone_msg["notification"]["data"]["thread"] == tid
              and phone_msg["notification"]["data"]["source"] == "agent"
              and by_path["/push/phone"]["headers"]["content-encoding"] == "aes128gcm"
              and by_path["/push/phone"]["headers"]["ttl"] == "86400"
              and by_path["/push/phone"]["headers"]["urgency"] == "high"
              and bool(claims["aud"]))

        # --- Automatic reply notifications in `everything` ---
        # 1) Auto-notify on agent reply with auto-title & markdown preview cleanup.
        t_new = threads.create(persona="ada")
        tid_new = t_new["id"]
        owner_msg = threads.append(tid_new, threads.OWNER, "Check the deploy please.")
        received_pushes.clear()
        post_agent_reply(
            tid_new,
            "ada",
            f"<thread-title>Deploy status</thread-title>\n↩ {owner_msg['id']}\n**All green!** See [[40_PROJECTS/Loam/notes|notes]] and [diff](https://example.com).",
            auto_title=True,
            seq=10,
        )
        check("everything auto-notifies on agent reply to both enabled devices",
              len(received_pushes) == 2)
        auto_by_path = {p["path"]: p for p in received_pushes}
        auto_phone = json.loads(decrypt_aes128gcm(auto_by_path["/push/phone"]["body"], phone_priv, phone_auth))
        check("auto-reply push carries display name, auto-titled thread, clean preview & high urgency",
              auto_phone["notification"]["title"] == "Ada Lovelace · Deploy status"
              and auto_phone["notification"]["body"] == "All green! See notes and diff."
              and auto_phone["notification"]["navigate"] == f"https://loam.example.com/threads/{tid_new}"
              and auto_phone["notification"]["tag"] == f"loam-thread-{tid_new}"
              and auto_phone["notification"]["data"]["source"] == "auto"
              and auto_by_path["/push/phone"]["headers"]["urgency"] == "high", auto_phone)

        # 2) Owner and system messages never trigger automatic push notifications.
        received_pushes.clear()
        out_owner = ln.notify_thread_message(tid_new, owner_msg, presence=broker.notification_presence)
        sys_msg = threads.append(tid_new, "system", "Ada Lovelace joined.", kind="system")
        out_sys = ln.notify_thread_message(tid_new, sys_msg, presence=broker.notification_presence)
        check("owner and system messages never trigger auto-notifications",
              out_owner.get("skipped") == "not_agent"
              and out_sys.get("skipped") == "not_message"
              and len(received_pushes) == 0)

        # 3) External `thread post` (/v1/threads/<tid>/posted) auto-notifies in `everything`.
        received_pushes.clear()
        ext_msg, _ = threads.append_once(tid, "ada", "**Heads up:** build is live.")
        st, posted_res = api_call(base, "POST", f"/v1/threads/{tid}/posted", {"message": ext_msg["id"], "by": "ada"})
        drain_notify_tasks()
        check("everything auto-notifies on external thread post",
              st == 200 and len(received_pushes) == 2, (st, posted_res, len(received_pushes)))
        post_phone = json.loads(decrypt_aes128gcm(
            {p["path"]: p for p in received_pushes}["/push/phone"]["body"], phone_priv, phone_auth))
        check("external thread post push strips markdown cleanly",
              post_phone["notification"]["body"] == "Heads up: build is live."
              and post_phone["notification"]["data"]["source"] == "auto", post_phone)

        # 4) Same-turn deduplication: explicit `notify` during an active turn suppresses the auto-reply when that turn finishes.
        received_pushes.clear()
        srv.threads.turns[(tid, "ada")] = {"persona": "ada", "engine": "claude-code", "started_ts": 0}
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--thread", tid, "--", "Explicit ping during turn."],
            env={**os.environ, "LOAM_AGENT": "ada"},
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("explicit notify during active turn delivers once",
              proc.returncode == 0 and out.get("delivered") == 2 and len(received_pushes) == 2)
        received_pushes.clear()
        post_agent_reply(tid, "ada", "Finishing the same turn after explicit notify.", seq=11)
        check("same-turn deduplication suppresses second auto-reply push",
              len(received_pushes) == 0, len(received_pushes))
        # Next turn without explicit notify DOES auto-notify.
        srv.threads.turns[(tid, "ada")] = {"persona": "ada", "engine": "claude-code", "started_ts": 1}
        post_agent_reply(tid, "ada", "Fresh turn reply.", seq=12)
        srv.threads.turns.pop((tid, "ada"), None)
        check("next turn without explicit notify auto-notifies normally",
              len(received_pushes) == 2, len(received_pushes))

        # Switch laptop off -> only phone buzzes.
        st, upd = api_call(base, "PATCH", f"/v1/notifications/devices/{laptop_id}", {"enabled": False})
        check("toggle laptop off via PATCH", st == 200 and upd["device"]["enabled"] is False)
        received_pushes.clear()
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--thread", tid, "--", "Phone only check."],
            env={**os.environ, "LOAM_AGENT": "ada"},
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("disabled laptop stays quiet while enabled phone buzzes",
              out.get("delivered") == 1 and [p["path"] for p in received_pushes] == ["/push/phone"])

        # Re-enable laptop, then test visible-thread presence suppression on both explicit & auto pushes.
        api_call(base, "PATCH", f"/v1/notifications/devices/{laptop_id}", {"enabled": True})
        st, _ = api_call(base, "POST", "/v1/notifications/presence", {"endpoint_hash": laptop_hash, "threads": [tid]})
        check("POST /v1/notifications/presence succeeds", st == 200)
        received_pushes.clear()
        post_agent_reply(tid, "ada", "Auto-reply while thread open on laptop.", seq=13)
        check("visible thread suppressed on laptop for auto-reply while phone still receives push",
              [p["path"] for p in received_pushes] == ["/push/phone"], [p["path"] for p in received_pushes])

        # Mark phone also visible on that thread -> 0 delivered, 2 suppressed.
        api_call(base, "POST", "/v1/notifications/presence", {"endpoint_hash": phone_hash, "threads": [tid]})
        received_pushes.clear()
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--thread", tid, "--", "Visible on both."],
            env={**os.environ, "LOAM_AGENT": "ada"},
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("visible thread on all devices skips sending entirely",
              out.get("delivered") == 0 and out.get("suppressed_visible") == 2
              and out.get("skipped") == "visible_on_device" and len(received_pushes) == 0, out)

        # Clear presence on both.
        api_call(base, "POST", "/v1/notifications/presence", {"endpoint_hash": laptop_hash, "threads": []})
        api_call(base, "POST", "/v1/notifications/presence", {"endpoint_hash": phone_hash, "threads": []})

        # --- Legacy state.json & API migration: `needs_owner` -> `agents` ---
        raw_state = json.loads(ln.state_path().read_text(encoding="utf-8"))
        raw_state["level"] = "needs_owner"
        ln.state_path().write_text(json.dumps(raw_state), encoding="utf-8")
        st, migrated = api_call(base, "GET", "/v1/settings/notifications")
        check("legacy state.json level=needs_owner reads cleanly as agents",
              st == 200 and migrated["level"] == "agents", migrated)

        # Setting legacy `needs_owner` via settings CLI maps cleanly to `agents`.
        api_call(base, "PATCH", "/v1/settings/notifications", {"level": "everything"})
        res_lvl = settings.change("notifications.level", "needs_owner", by="ada")
        check("settings CLI maps legacy notifications.level=needs_owner to agents",
              res_lvl["ok"] and res_lvl["value"] == "agents", res_lvl)

        # --- Middle tier: `agents` ("Up to my agents") ---
        # 1) Auto-replies and external `thread post` stay completely silent.
        received_pushes.clear()
        post_agent_reply(tid, "ada", "Routine reply in agents mode.", seq=14)
        ext_agents_msg, _ = threads.append_once(tid, "ada", "Routine thread post in agents mode.")
        st, _ = api_call(base, "POST", f"/v1/threads/{tid}/posted", {"message": ext_agents_msg["id"], "by": "ada"})
        drain_notify_tasks()
        check("level=agents suppresses auto-notifications on replies and thread posts",
              st == 200 and len(received_pushes) == 0, len(received_pushes))

        # 2) Explicit `notify` calls DO deliver in `agents` (without needing any flag).
        received_pushes.clear()
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--thread", tid, "--", "Worth a buzz from Ada."],
            env={**os.environ, "LOAM_AGENT": "ada"},
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("level=agents delivers explicit bin/notify calls",
              proc.returncode == 0 and out.get("delivered") == 2 and len(received_pushes) == 2, out)

        # 3) Legacy `--needs-owner` CLI flag is silently accepted and delivers with vault file link & high urgency.
        received_pushes.clear()
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--needs-owner", "--file", "40_PROJECTS/Loam/notes.md", "--", "Need your call on notes."],
            env={**os.environ, "LOAM_AGENT": "iris", "LOAM_WAKE": "reflection"},
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("level=agents accepts legacy --needs-owner and delivers wake vault-file push",
              out.get("delivered") == 2 and len(received_pushes) == 2
              and out.get("target") == "/files/vault/40_PROJECTS/Loam/notes.md", out)
        wake_msg = json.loads(decrypt_aes128gcm(received_pushes[0]["body"], phone_priv if received_pushes[0]["path"] == "/push/phone" else laptop_priv,
                                                phone_auth if received_pushes[0]["path"] == "/push/phone" else laptop_auth))
        check("wake vault-file notification payload carries agent name, filename, high urgency",
              wake_msg["notification"]["title"] == "Iris · notes.md"
              and wake_msg["notification"]["navigate"] == "https://loam.example.com/files/vault/40_PROJECTS/Loam/notes.md"
              and wake_msg["notification"]["data"]["file"] == "40_PROJECTS/Loam/notes.md"
              and received_pushes[0]["headers"]["urgency"] == "high")

        # --- Tier 3: `off` ---
        api_call(base, "PATCH", "/v1/settings/notifications", {"level": "off"})
        received_pushes.clear()
        post_agent_reply(tid, "ada", "Silent reply when off.", seq=15)
        proc = subprocess.run(
            [str(AGENTS / "bin" / "notify"), "--thread", tid, "--", "Silent explicit ping when off."],
            env={**os.environ, "LOAM_AGENT": "ada"},
            capture_output=True, text=True, check=False,
        )
        out = json.loads(proc.stdout or "{}")
        check("level=off suppresses both auto-replies and explicit notify calls",
              out.get("delivered") == 0 and out.get("skipped") == "level_off"
              and len(received_pushes) == 0, out)

        # Restore level=everything and test MCP engineer_server.py `notify` schema + calls over stdio!
        api_call(base, "PATCH", "/v1/settings/notifications", {"level": "everything"})
        status_by_path["/push/laptop"] = 410  # simulate expired laptop subscription
        received_pushes.clear()

        mcp_proc = subprocess.Popen(
            [sys.executable, str(AGENTS / "mcp" / "engineer_server.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "LOAM_AGENT": "ada"},
        )
        try:
            def rpc(frame: dict) -> dict | None:
                mcp_proc.stdin.write(json.dumps(frame) + "\n")
                mcp_proc.stdin.flush()
                if "id" not in frame:
                    return None
                line = mcp_proc.stdout.readline()
                return json.loads(line) if line else None

            rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}})
            rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools_res = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            notify_tool = next(t for t in tools_res["result"]["tools"] if t["name"] == "notify")
            check("MCP `notify` schema omits needs_owner and exposes text/thread/file/by",
                  sorted(notify_tool["inputSchema"]["properties"].keys()) == ["by", "file", "text", "thread"],
                  notify_tool["inputSchema"]["properties"])

            res = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"name": "notify", "arguments": {"text": "Via MCP tool!", "thread": tid}}})
            tool_json = json.loads(res["result"]["content"][0]["text"])
            check("MCP engineer_server `notify` delivers to phone & cleans up 410 expired laptop",
                  tool_json.get("ok") and tool_json.get("delivered") == 1
                  and tool_json.get("removed_expired") == [laptop_id], tool_json)

            # Legacy `needs_owner` argument on MCP `tools/call` is silently accepted & ignored.
            res_legacy = rpc({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                              "params": {"name": "notify", "arguments": {"text": "Legacy arg!", "needs_owner": True, "thread": tid}}})
            legacy_json = json.loads(res_legacy["result"]["content"][0]["text"])
            check("MCP `notify` silently accepts legacy needs_owner argument",
                  not res_legacy["result"].get("isError") and legacy_json.get("ok") and legacy_json.get("delivered") == 1,
                  res_legacy)
        finally:
            mcp_proc.stdin.close()
            mcp_proc.wait(timeout=10)

        st, after_410 = api_call(base, "GET", "/v1/settings/notifications")
        check("410-expired laptop was removed from persisted devices",
              st == 200 and [d["id"] for d in after_410["devices"]] == [phone_id])

        # Owner-only subscribe refused via settings CLI, while device.enabled works.
        try:
            settings.change("notifications.subscribe", True, by="ada")
            check("notifications.subscribe refused for persona via settings CLI", False)
        except settings.SettingsError as exc:
            check("notifications.subscribe refused for persona via settings CLI", "hands only" in exc.message, exc.message)

        dev_off = settings.change("notifications.device.enabled", False, by="ada", target=phone_id)
        check("notifications.device.enabled works via settings CLI", dev_off["ok"] and dev_off["value"] is False)
        dev_del = settings.change("notifications.device.remove", True, by="ada", target=phone_id)
        check("notifications.device.remove works via settings CLI", dev_del["ok"])
        st, final_state = api_call(base, "GET", "/v1/settings/notifications")
        check("device list empty after remove", st == 200 and final_state["devices"] == [])

    try:
        await asyncio.to_thread(work)
    finally:
        server.close()
        await server.wait_closed()
        push_server.shutdown()


asyncio.run(run_broker_tests())
print()
if all(results):
    print("OK")
    sys.exit(0)
print(f"FAILED ({results.count(False)} of {len(results)})")
sys.exit(1)
