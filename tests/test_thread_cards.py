#!/usr/bin/env python3
"""Verify interactive thread cards, custom saved keys, host enforcement, and plugin card seam."""

from __future__ import annotations

import asyncio
import http.server
import importlib.machinery
import importlib.util
import json
import os
import stat
import sys
import threading
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_cards as cards  # noqa: E402
import loam_keys as keys  # noqa: E402
import loam_notifications as notif  # noqa: E402
import loam_threads as threads  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


class _CaptureServer:
    def __init__(self, handler_fn):
        outer = self
        self.requests: list[dict] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_ANY(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", errors="replace") if length else ""
                rec = {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
                outer.requests.append(rec)
                status, resp_headers, resp_body = handler_fn(rec)
                self.send_response(status)
                for hk, hv in resp_headers.items():
                    self.send_header(hk, hv)
                self.end_headers()
                if resp_body:
                    self.wfile.write(resp_body.encode("utf-8"))

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_ANY

            def log_message(self, format, *args):  # noqa: A002
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.srv.server_address[1]
        self.host = f"127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def main() -> int:
    # 1. Fence recognition & info parsing
    check("is_card_lang matches card only",
          cards.is_card_lang("card")
          and cards.is_card_lang("CARD Pick one")
          and not cards.is_card_lang("cardboard")
          and not cards.is_card_lang("visual")
          and not cards.is_card_lang("html"))

    info = cards.parse_card_info(
        'card Allow Gmail access send=accounts.google.com,https://API.Example.COM:443/v1 send="hooks.slack.com"'
    )
    check("parse_card_info extracts title and normalized hosts",
          info["title"] == "Allow Gmail access"
          and info["hosts"] == ["accounts.google.com", "api.example.com", "hooks.slack.com"],
          repr(info))

    # 2. Host classification & outside_hosts
    out = cards.outside_hosts(
        ["ada.sam.loam.example", "sam.loam.example", "accounts.google.com", "127.0.0.1:45678"],
        apps_domain="sam.loam.example",
        app_host="sam.loam.example",
    )
    check("outside_hosts filters inside-Loam apex and agent subdomains",
          out == ["accounts.google.com", "127.0.0.1:45678"], repr(out))

    check("classify_url marks /x/ as plugin",
          cards.classify_url("/x/people/api/order", apps_domain="sam.loam.example",
                             app_host="sam.loam.example")["kind"] == "plugin")
    check("classify_url marks agent subdomain as app",
          cards.classify_url("https://ada.sam.loam.example/api/rank",
                             apps_domain="sam.loam.example",
                             app_host="sam.loam.example")["kind"] == "app")
    for bad in ("/api/keys", "https://sam.loam.example/api/threads",
                "https://auth.sam.loam.example/api", "javascript:alert(1)",
                "https://user:pass@example.com/x", "/x/../api/keys"):
        try:
            cards.classify_url(bad, apps_domain="sam.loam.example", app_host="sam.loam.example")
            check(f"classify_url blocks {bad}", False, "did not raise")
        except cards.CardError:
            check(f"classify_url blocks {bad}", True)

    # 3. Snippets and notification preview strip ```card fences cleanly
    sample = (
        "Pick an option below.\n\n"
        "```card Reach out send=hooks.example.com\n"
        "<div class='ask'>How?</div><script>loam.reply('Email')</script>\n"
        "```\n"
    )
    snip = threads._snippet(sample)
    check("thread snippet replaces card fence with plain label",
          "Card: Reach out" in snip and "<script>" not in snip and "hooks.example.com" not in snip,
          repr(snip))
    prev = notif.format_preview("```card\n<div class='ask'>Secret form</div>\n```")
    check("notification preview replaces card-only message safely",
          prev == "Shared a card" and "<div" not in prev, repr(prev))

    # 4. Outbound send enforcement (declared allowed, undeclared blocked, cross-host redirect blocked)
    undeclared_srv = _CaptureServer(lambda _r: (200, {"Content-Type": "application/json"}, '{"leaked":true}'))
    declared_srv = _CaptureServer(
        lambda r: (
            (302, {"Location": f"http://{undeclared_srv.host}/bounce"}, "")
            if r["path"] == "/redirect-evil"
            else (200, {"Content-Type": "application/json"}, json.dumps({"echo": json.loads(r["body"] or "{}")}))
        )
    )
    try:
        spec_ok = cards.prepare_send(
            {
                "url": f"http://{declared_srv.host}/hook",
                "method": "POST",
                "headers": {
                    "Content-Type": "application/json",
                    "Cookie": "authelia_session=SECRET_COOKIE",
                    "Remote-User": "spoofed",
                    "X-Custom": "hello",
                },
                "body": {"choice": "yes"},
            },
            declared_hosts=[declared_srv.host],
            app_host="127.0.0.1:41000",
            broker_host="127.0.0.1:41001",
        )
        res = cards.execute_outside_send(spec_ok)
        check("declared outside host send succeeds and strips sensitive headers",
              res["ok"] and res["status"] == 200 and res["data"] == {"echo": {"choice": "yes"}}
              and "cookie" not in declared_srv.requests[-1]["headers"]
              and "remote-user" not in declared_srv.requests[-1]["headers"]
              and declared_srv.requests[-1]["headers"].get("x-custom") == "hello",
              repr((res, declared_srv.requests[-1]["headers"])))

        # Undeclared host blocked before touching network
        try:
            cards.prepare_send(
                {"url": f"http://{undeclared_srv.host}/steal", "method": "POST", "body": {"x": 1}},
                declared_hosts=[declared_srv.host],
                app_host="127.0.0.1:41000",
                broker_host="127.0.0.1:41001",
            )
            check("undeclared outside host rejected with 403", False, "did not raise")
        except cards.CardError as exc:
            check("undeclared outside host rejected with 403",
                  exc.status == 403 and len(undeclared_srv.requests) == 0,
                  f"status={exc.status} hits={len(undeclared_srv.requests)}")

        # Cross-host 302 redirect to undeclared host blocked
        try:
            spec_redir = cards.prepare_send(
                {"url": f"http://{declared_srv.host}/redirect-evil", "method": "GET"},
                declared_hosts=[declared_srv.host],
                app_host="127.0.0.1:41000",
                broker_host="127.0.0.1:41001",
            )
            cards.execute_outside_send(spec_redir)
            check("cross-host redirect to undeclared host blocked with 403", False, "did not raise")
        except cards.CardError as exc:
            check("cross-host redirect to undeclared host blocked with 403",
                  exc.status == 403 and len(undeclared_srv.requests) == 0,
                  f"status={exc.status} hits={len(undeclared_srv.requests)} msg={exc.message}")

        # Internal broker host blocked even if declared
        try:
            cards.prepare_send(
                {"url": "http://127.0.0.1:41001/v1/keys", "method": "GET"},
                declared_hosts=["127.0.0.1:41001"],
                app_host="127.0.0.1:41000",
                broker_host="127.0.0.1:41001",
            )
            check("broker loopback host always blocked", False, "did not raise")
        except cards.CardError as exc:
            check("broker loopback host always blocked", exc.status == 403)
    finally:
        declared_srv.close()
        undeclared_srv.close()

    # 5. Secret saving (custom key + scrubbing + forget)
    secret_val = "sk-loam-test-SUPERSECRET-9988776655"
    saved = cards.save_key_for_card({
        "name": "contacts-sync",
        "label": "Contacts sync key",
        "value": secret_val,
        "summary": f"Saved key {secret_val} right now",
    }, by="owner")
    check("save_key_for_card returns metadata and scrubs secret from summary",
          saved["id"] == "contacts-sync"
          and saved["name"] == "Contacts sync key"
          and saved["field"] == "CONTACTS_SYNC_KEY"
          and secret_val not in saved["summary"]
          and "[redacted]" in saved["summary"],
          repr(saved))
    env_file = keys.keys_dir() / "contacts-sync.env"
    check("custom key env file exists with 0600 permissions",
          env_file.is_file() and stat.S_IMODE(env_file.stat().st_mode) == 0o600,
          oct(env_file.stat().st_mode) if env_file.exists() else "missing")
    listed = keys.listing()["providers"]
    row = next((p for p in listed if p["id"] == "contacts-sync"), None)
    check("custom key appears in Settings API keys listing with masked value only",
          row is not None and row["set"] is True
          and secret_val not in json.dumps(row)
          and row["shown"].get("CONTACTS_SYNC_KEY") == "…6655",
          repr(row))
    val_read, src_read = keys.shared_secret("contacts-sync")
    check("shared_secret resolves custom key", val_read == secret_val and src_read == "saved")
    # Existing set_shared still refuses unknown providers with 404
    try:
        keys.set_shared("unknown-provider-xyz", {"value": "abc"})
        check("set_shared still rejects unknown provider with 404", False)
    except keys.KeyError_ as exc:
        check("set_shared still rejects unknown provider with 404", exc.status == 404)
    keys.forget_shared("contacts-sync")
    check("forget_shared removes custom key file and listing row",
          not env_file.exists()
          and all(p["id"] != "contacts-sync" for p in keys.listing()["providers"]))

    # 6. Thread inline cards lifecycle, structured submit, moved-on, unattended waiting
    # Ensure a scratch persona workspace exists so roster() recognizes it.
    ws = threads.AI_LABS / "ada"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text('{"name":"Ada"}\n', encoding="utf-8")
    meta = threads.create("ada", "Card test thread")
    tid = meta["id"]
    m1 = threads.append(
        tid, "ada",
        "Rank these.\n\n```card Who first?\n<div class='ask'>Who first?</div>\n```\n",
        kind="bulletin",
    )
    reg = cards.register_message_cards(tid, m1, unattended=True)
    check("unattended bulletin card marks waiting and emits one notify item",
          reg["changed"] and len(reg["to_notify"]) == 1 and reg["to_notify"][0]["card_id"] == f"{m1['id']}:0",
          repr(reg))
    reg2 = cards.register_message_cards(tid, m1, unattended=True)
    check("re-registering same card does not duplicate notification",
          len(reg2["to_notify"]) == 0, repr(reg2))
    waiting = cards.list_pending_cards()
    check("waiting inline card appears in unified Settings pending list",
          any(c["source"] == "inline" and c["card_id"] == f"{m1['id']}:0" for c in waiting),
          repr(waiting))

    # Close and reopen
    cards.set_inline_closed(tid, f"{m1['id']}:0", True)
    check("closing inline card removes waiting state",
          cards.find_inline_card(tid, f"{m1['id']}:0")["status"] == "closed"
          and all(c.get("card_id") != f"{m1['id']}:0" for c in cards.list_pending_cards()))
    cards.set_inline_closed(tid, f"{m1['id']}:0", False)
    check("reopening inline card restores open state",
          cards.find_inline_card(tid, f"{m1['id']}:0")["status"] == "open")

    # Structured submit kept out of markdown, injected into agent transcript prompt
    sub_msg = threads.append(
        tid, threads.OWNER, "✓ Ranked: Alex, Hossein, Aunt Mina",
        reply_to=m1["id"],
        card_receipt={"card_id": f"{m1['id']}:0", "kind": "submit", "summary": "Ranked: Alex, Hossein, Aunt Mina"},
    )
    cards.save_submission_data(tid, sub_msg["id"], f"{m1['id']}:0", {"order": ["Alex", "Hossein", "Aunt Mina"], "weights": [10, 7, 3]})
    cards.mark_inline_answered(tid, f"{m1['id']}:0", kind="submit", summary="Ranked: Alex, Hossein, Aunt Mina", message_id=sub_msg["id"])
    raw_md = threads.record_path(tid).read_text(encoding="utf-8")
    check("structured submit data is absent from thread Markdown record",
          '"weights"' not in raw_md and "✓ Ranked: Alex, Hossein, Aunt Mina" in raw_md)
    _, all_msgs, _ = threads.read(tid)
    prompt_text = threads.transcript(all_msgs, all_msgs, thread_id=tid)
    check("agent transcript receives full structured JSON data",
          '"weights": [' in prompt_text and "Alex" in prompt_text, prompt_text[-300:])

    # Key receipt prompt mentions key id without any secret
    key_msg = threads.append(
        tid, threads.OWNER, "✓ Saved Contacts sync key",
        card_receipt={"card_id": "m9:0", "kind": "save_key", "key_id": "contacts-sync", "field": "CONTACTS_SYNC_KEY"},
    )
    key_prompt = threads.transcript([key_msg], [key_msg], thread_id=tid)
    check("save_key transcript tells agent slot name and stays private",
          'under "contacts-sync"' in key_prompt and "CONTACTS_SYNC_KEY" in key_prompt and secret_val not in key_prompt)

    # Moved-on check: second card in m2 expires when ada sends m3
    m2 = threads.append(tid, "ada", "```card Pick\n<button data-reply='A'>A</button>\n```")
    cards.register_message_cards(tid, m2, unattended=True)
    m3 = threads.append(tid, "ada", "Moving on without waiting.")
    cards.register_message_cards(tid, m3, unattended=False)
    c2 = cards.find_inline_card(tid, f"{m2['id']}:0")
    check("agent moving on marks earlier unanswered card moved_on and clears Settings waiting",
          c2["moved_on"] is True
          and all(c.get("card_id") != f"{m2['id']}:0" for c in cards.list_pending_cards()))
    try:
        cards.require_inline_active(c2)
        check("moved_on card rejected with 409", False)
    except cards.CardError as exc:
        check("moved_on card rejected with 409", exc.status == 409)

    # 7. Plugin pending-card seam (upsert, update, resolve, dedupe)
    pc1, should_notify_1 = cards.create_pending_card({
        "plugin": "demo-google",
        "external_id": "act-42",
        "thread_id": tid,
        "message_id": m3["id"],
        "persona": "ada",
        "title": "Let Ada read your email with Alex?",
        "kicker": "Google · demo@example.com",
        "html": "<div class='ask'>Let Ada read your email with Alex?</div>",
        "send": ["accounts.google.com"],
        "send_labels": {"accounts.google.com": "Google"},
    }, apps_domain="sam.loam.example", app_host="sam.loam.example")
    check("plugin pending card created with outside_hosts and notify=True",
          pc1["id"].startswith("pc-") and should_notify_1 is True
          and pc1["outside_hosts"] == ["accounts.google.com"]
          and pc1["send_labels"] == {"accounts.google.com": "Google"},
          repr(pc1))

    pc1_dup, should_notify_2 = cards.create_pending_card({
        "plugin": "demo-google",
        "external_id": "act-42",
        "html": "<div class='ask'>Refreshed requestState</div>",
        "send": ["accounts.google.com"],
    }, apps_domain="sam.loam.example", app_host="sam.loam.example")
    check("same (plugin, external_id) updates in place without second notification",
          pc1_dup["id"] == pc1["id"] and should_notify_2 is False
          and "Refreshed requestState" in pc1_dup["html"])

    check("plugin pending card shows in both thread query and global Settings list",
          any(c["id"] == pc1["id"] for c in cards.list_pending_cards(thread_id=tid, include_inline=False))
          and any(c["id"] == pc1["id"] for c in cards.list_pending_cards()))

    resolved, _ = cards.resolve_pending_card(pc1["id"], status="answered", summary="Always allow reading mail", by="demo-google")
    check("resolving plugin pending card clears both thread and Settings lists",
          resolved["status"] == "answered"
          and all(c["id"] != pc1["id"] for c in cards.list_pending_cards(thread_id=tid))
          and all(c["id"] != pc1["id"] for c in cards.list_pending_cards()))

    # 8. PresenceTracker.any_visible
    pt = notif.PresenceTracker(ttl_s=60)
    check("PresenceTracker.any_visible false initially", not pt.any_visible(tid))
    pt.update("0123456789abcdef01234567", [tid])
    check("PresenceTracker.any_visible true when device watches thread", pt.any_visible(tid))
    check("PresenceTracker.any_visible false for other thread", not pt.any_visible("t-other"))

    # 9. Shared library coverage
    skill = AGENTS / "docs" / "library" / "skills" / "loam-inline-cards" / "SKILL.md"
    readme = AGENTS / "docs" / "library" / "README.md"
    visuals = AGENTS / "docs" / "library" / "skills" / "loam-inline-visuals" / "SKILL.md"
    how = AGENTS / "docs" / "library" / "skills" / "loam-how-it-works" / "SKILL.md"
    reach = AGENTS / "docs" / "library" / "skills" / "loam-what-you-can-reach" / "SKILL.md"
    plugin_skill = AGENTS / "docs" / "library" / "skills" / "loam-building-a-plugin" / "SKILL.md"
    check("loam-inline-cards skill exists with matching frontmatter",
          skill.is_file() and "name: loam-inline-cards" in skill.read_text("utf-8"))
    check("library README lists loam-inline-cards", "loam-inline-cards" in readme.read_text("utf-8"))
    check("loam-inline-visuals links to loam-inline-cards", "loam-inline-cards" in visuals.read_text("utf-8"))
    check("loam-how-it-works describes inline cards", "loam-inline-cards" in how.read_text("utf-8"))
    check("loam-what-you-can-reach mentions inline cards", "loam-inline-cards" in reach.read_text("utf-8"))
    check("loam-building-a-plugin documents /v1/cards seam", "loam.data.cards" in plugin_skill.read_text("utf-8"))

    # 10. Real session-broker route dispatch (reply wakes idle agent, submit hides JSON,
    #     save-key scrubs secret, send enforces stored message's send= list, /v1/cards seam).
    class _FakeWriter:
        def __init__(self):
            self.chunks = []

        def write(self, data):
            self.chunks.append(data)

        async def drain(self):
            return None

        def parsed(self):
            raw = b"".join(self.chunks).decode("utf-8")
            head, body = raw.split("\r\n\r\n", 1)
            return int(head.split()[1]), json.loads(body)

    async def exercise_broker():
        loader = importlib.machinery.SourceFileLoader("broker_cards_test", str(AGENTS / "bin" / "session-broker"))
        spec = importlib.util.spec_from_loader("broker_cards_test", loader)
        bmod = importlib.util.module_from_spec(spec)
        loader.exec_module(bmod)
        server = bmod.Server.__new__(bmod.Server)
        server.broker = bmod.Broker()
        server.threads = bmod.loam_thread_engine.ThreadEngine(server.broker)
        scheduled = []
        server.threads.schedule = lambda turn, persist=True: scheduled.append((turn.thread_id, turn.persona, turn.reason))

        # No-default thread: Ada posts two cards; answering wakes Ada specifically!
        bmeta = threads.create(None, "Broker card route test")
        btid = bmeta["id"]
        threads.update(btid, add=["ada"])
        ok_srv = _CaptureServer(lambda r: (200, {"Content-Type": "application/json"}, json.dumps({"got": r["path"]})))
        bad_srv = _CaptureServer(lambda _r: (200, {"Content-Type": "application/json"}, '{"bad":true}'))
        try:
            bm = threads.append(
                btid, "ada",
                f"Pick one.\n\n```card Choice\n<button data-reply='Yes'>Yes</button>\n```\n\n"
                f"```card Key\n<input type='password'>\n```\n\n"
                f"```card Rank\n<div class='ask'>Rank</div>\n```\n\n"
                f"```card Hook send={ok_srv.host}\n<button>Go</button>\n```\n",
            )
            # Reply wakes Ada even though thread has no default agent.
            w = _FakeWriter()
            await server.thread_card_action(btid, f"{bm['id']}%3A0", "respond",
                                            {"action": "reply", "text": "Yes please"}, w)
            code, body = w.parsed()
            check("broker respond reply posts receipt and wakes card author",
                  code == 200 and body["message"]["text"] == "✓ Yes please"
                  and any(t[0] == btid and t[1] == "ada" for t in scheduled),
                  repr((code, body, scheduled)))

            # Save key via broker keeps secret out of response and thread file.
            bsec = "sk-broker-route-TOPSECRET-554433"
            w = _FakeWriter()
            await server.thread_card_action(btid, f"{bm['id']}:1", "save-key",
                                            {"name": "route-sync", "label": "Route sync", "value": bsec}, w)
            code, body = w.parsed()
            md_txt = threads.record_path(btid).read_text("utf-8")
            check("broker save-key saves securely with zero secret in response or record",
                  code == 200 and body["id"] == "route-sync"
                  and bsec not in json.dumps(body) and bsec not in md_txt
                  and keys.shared_secret("route-sync")[0] == bsec,
                  repr((code, body)))
            keys.forget_shared("route-sync")

            # Structured submit via broker
            w = _FakeWriter()
            await server.thread_card_action(btid, f"{bm['id']}:2", "respond",
                                            {"action": "submit", "data": {"order": ["B", "A"]}, "summary": "Ranked: B, A"}, w)
            code, body = w.parsed()
            _, bmsgs, _ = threads.read(btid)
            check("broker submit hides JSON from record and injects into transcript",
                  code == 200 and '"order"' not in threads.record_path(btid).read_text("utf-8")
                  and '"order": [' in threads.transcript(bmsgs, bmsgs, thread_id=btid),
                  repr((code, body)))

            # Undeclared outside host rejected with 403; declared succeeds
            w = _FakeWriter()
            await server.thread_card_action(btid, f"{bm['id']}:3", "send",
                                            {"url": f"http://{bad_srv.host}/nope", "method": "POST", "body": "{}"}, w)
            code_bad, _ = w.parsed()
            w = _FakeWriter()
            await server.thread_card_action(btid, f"{bm['id']}:3", "send",
                                            {"url": f"http://{ok_srv.host}/yep", "method": "POST", "body": '{"k":1}', "summary": "Sent hook"}, w)
            code_ok, body_ok = w.parsed()
            check("broker send blocks undeclared host and permits declared host from stored message",
                  code_bad == 403 and len(bad_srv.requests) == 0
                  and code_ok == 200 and body_ok["ok"] is True and body_ok["data"] == {"got": "/yep"},
                  repr((code_bad, code_ok, body_ok)))

            # Double-answer rejected with 409
            w = _FakeWriter()
            await server.thread_card_action(btid, f"{bm['id']}:0", "respond",
                                            {"action": "reply", "text": "Again"}, w)
            code_dup, _ = w.parsed()
            check("broker rejects answering an already-answered card with 409", code_dup == 409, repr(code_dup))

            # /v1/cards create -> list -> resolve(post_receipt=True)
            w = _FakeWriter()
            await server.cards_route("POST", [], {}, {
                "plugin": "google", "external_id": "g-1", "thread_id": btid,
                "persona": "ada", "title": "Allow mail?", "html": "<p>Allow?</p>",
                "send": ["accounts.google.com"], "notify": False,
            }, w)
            code_c, body_c = w.parsed()
            cid = body_c["card"]["id"]
            w = _FakeWriter()
            await server.cards_route("POST", [cid, "resolve"], {}, {
                "status": "answered", "summary": "Allowed once", "post_receipt": True, "wake": False,
            }, w)
            code_r, body_r = w.parsed()
            check("broker /v1/cards create and resolve posts receipt and clears pending",
                  code_c == 201 and code_r == 200 and body_r["card"]["status"] == "answered"
                  and body_r["message"]["text"] == "✓ Allowed once"
                  and not cards.list_pending_cards(thread_id=btid, include_inline=False),
                  repr((code_c, code_r, body_r)))

            # 11. Multi-card sibling lifecycle: answering one card + agent reply
            #     leaves siblings open; owner typing a message does not expire them;
            #     agent moving on to a non-card reply expires remaining siblings with 409.
            class _DummySession:
                id = "sess-cards-sibling-1"
                provider = "claude-code"
                model = "claude-opus-5-5"
                seq = 1
                last_activity = 0.0

            class _DummyReply:
                model = None

                def __init__(self, text: str):
                    self._text = text
                    self.did = []
                    self.events = []
                    self.launched = []

                def spoken(self) -> str:
                    return self._text

                def before(self) -> list:
                    return []

            smeta = threads.create("ada", "Sibling cards test")
            stid = smeta["id"]
            sm = threads.append(
                stid, "ada",
                "Three choices for today.\n\n"
                "```card First\n<button data-reply='One'>One</button>\n```\n\n"
                "```card Second\n<button data-reply='Two'>Two</button>\n```\n\n"
                "```card Third\n<button data-reply='Three'>Three</button>\n```\n",
                kind="bulletin",
            )
            cards.register_message_cards(stid, sm, unattended=True)
            # Answer card 0 -> agent replies to that card receipt.
            w = _FakeWriter()
            await server.thread_card_action(stid, f"{sm['id']}:0", "respond",
                                            {"action": "reply", "text": "One"}, w)
            c0_code, c0_body = w.parsed()
            r0_id = c0_body["message"]["id"]
            t0 = bmod.loam_thread_engine.Turn(stid, "ada", 0, r0_id)
            t0.read_through = r0_id
            a0 = server.threads.post_reply(t0, _DummySession(), _DummyReply("Got One."), "claude-code", None, "done", mentions=False)
            threads.clear_cache()
            _, smsgs_after_0, _ = threads.read(stid)
            a0_disk = next(m for m in smsgs_after_0 if m["id"] == a0["id"])
            c1_after_0 = cards.find_inline_card(stid, f"{sm['id']}:1")
            c2_after_0 = cards.find_inline_card(stid, f"{sm['id']}:2")
            waiting_after_0 = {c.get("card_id") for c in cards.list_pending_cards(thread_id=stid)}
            check("answering card 0 and agent reply preserves card_reply_to and leaves siblings 1 & 2 open",
                  c0_code == 200
                  and a0_disk.get("card_reply_to") == sm["id"]
                  and c1_after_0["moved_on"] is False
                  and c2_after_0["moved_on"] is False
                  and f"{sm['id']}:1" in waiting_after_0
                  and f"{sm['id']}:2" in waiting_after_0,
                  repr((a0_disk.get("card_reply_to"), c1_after_0["moved_on"], c2_after_0["moved_on"], waiting_after_0)))

            # Answer card 1 after agent's reply -> succeeds with 200, and steered sibling keeps card 2 open.
            w = _FakeWriter()
            await server.thread_card_action(stid, f"{sm['id']}:1", "respond",
                                            {"action": "reply", "text": "Two"}, w)
            c1_code, c1_body = w.parsed()
            r1_id = c1_body["message"]["id"]
            t1 = bmod.loam_thread_engine.Turn(stid, "ada", 0, r0_id)
            t1.steered_messages.append(r1_id)
            t1.read_through = r1_id
            a1 = server.threads.post_reply(t1, _DummySession(), _DummyReply("Got Two as well."), "claude-code", None, "done", mentions=False)
            c2_after_1 = cards.find_inline_card(stid, f"{sm['id']}:2")
            check("card 1 stays answerable after agent reply and second card reply keeps card 2 open",
                  c1_code == 200
                  and a1.get("card_reply_to") == sm["id"]
                  and c2_after_1["moved_on"] is False,
                  repr((c1_code, a1.get("card_reply_to"), c2_after_1["moved_on"])))

            # Owner typing their own message in the thread does NOT expire card 2.
            owner_note = server.threads.post_person(stid, "Let's switch topics after this.")
            c2_after_owner = cards.find_inline_card(stid, f"{sm['id']}:2")
            check("owner typing a regular message does not expire remaining sibling card",
                  c2_after_owner["moved_on"] is False,
                  repr(c2_after_owner["moved_on"]))

            # Agent moving on by answering the owner's regular message DOES expire card 2 with 409.
            t_move = bmod.loam_thread_engine.Turn(stid, "ada", 0, owner_note["id"])
            t_move.read_through = owner_note["id"]
            a_move = server.threads.post_reply(t_move, _DummySession(), _DummyReply("Sure, moving on to the new topic."), "claude-code", None, "done", mentions=False)
            c2_moved = cards.find_inline_card(stid, f"{sm['id']}:2")
            w = _FakeWriter()
            await server.thread_card_action(stid, f"{sm['id']}:2", "respond",
                                            {"action": "reply", "text": "Three"}, w)
            c2_code, _ = w.parsed()
            check("agent's non-card reply moves on, clears waiting, and rejects card 2 with 409",
                  not a_move.get("card_reply_to")
                  and c2_moved["moved_on"] is True
                  and c2_code == 409
                  and f"{sm['id']}:2" not in {c.get("card_id") for c in cards.list_pending_cards(thread_id=stid)},
                  repr((a_move.get("card_reply_to"), c2_moved["moved_on"], c2_code)))

            # Steered regular owner message inside a card-answer turn also counts as moving on.
            t_mixed = bmod.loam_thread_engine.Turn(stid, "ada", 0, r1_id)
            t_mixed.steered_messages.append(owner_note["id"])
            t_mixed.read_through = owner_note["id"]
            check("card turn that also steered a regular owner message does not get card_reply_to",
                  server.threads._card_reply_to(t_mixed) is None,
                  repr(server.threads._card_reply_to(t_mixed)))

            # Account-level dismissal of the Chats Waiting on you banner persists and validates.
            check("waiting banner starts with no dismissed ids",
                  cards.waiting_banner_dismissed() == [],
                  repr(cards.waiting_banner_dismissed()))
            saved_ids = cards.dismiss_waiting_banner(["card:pc-aaa", "plugin:reader:1.3.0", "card:pc-aaa"])
            check("dismiss_waiting_banner deduplicates and persists across reads",
                  saved_ids == ["card:pc-aaa", "plugin:reader:1.3.0"]
                  and cards.waiting_banner_dismissed() == ["card:pc-aaa", "plugin:reader:1.3.0"],
                  repr((saved_ids, cards.waiting_banner_dismissed())))
            bad_dismiss = False
            try:
                cards.dismiss_waiting_banner("not-a-list")
            except cards.CardError as exc:
                bad_dismiss = exc.status == 400
            check("dismiss_waiting_banner rejects non-list input with 400", bad_dismiss)
        finally:
            ok_srv.close()
            bad_srv.close()

    asyncio.run(exercise_broker())

    print(f"\n{'OK' if not fails else 'FAILED'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
