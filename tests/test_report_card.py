#!/usr/bin/env python3
"""Verify built-in thread report cards (```card report=<id> [topic=<topic>]) through
loam_cards, session-broker GET/POST /v1/threads/<tid>/cards/<cid>/report, and maker quiet mode.

Run: python3 tests/test_report_card.py
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import socket
import sys
import threading
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

import loam_cards as cards  # noqa: E402
import loam_config as lc  # noqa: E402
import loam_feedback as fb  # noqa: E402
import loam_report_delivery as delivery  # noqa: E402
from loam_report_relay import Relay  # noqa: E402
import loam_threads as threads  # noqa: E402

fails = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global fails
    fails += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {label}{'' if cond else '  | ' + detail}")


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


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    # 1. Info string parsing, title, fallback & stripping
    info = cards.parse_card_info("card report=A1B2C3D4E5F67890 topic=report:threads-lost-message")
    check("parse_card_info reads lowercased report id and topic",
          info["report"] == "a1b2c3d4e5f67890"
          and info["topic"] == "report:threads-lost-message"
          and info["title"] == ""
          and info["hosts"] == [],
          repr(info))
    check("card_title defaults for report card",
          cards.card_title("card report=a1b2c3d4e5f67890") == "Report to Loam’s makers")
    blocks = cards.parse_card_blocks("Short note.\n\n```card report=a1b2c3d4e5f67890 topic=report:lost\n```\n")
    check("empty fenced report card block is parsed",
          len(blocks) == 1 and blocks[0]["report"] == "a1b2c3d4e5f67890" and blocks[0]["topic"] == "report:lost",
          repr(blocks))
    stripped = cards.strip_card_blocks("Hi\n\n```card report=a1b2c3d4e5f67890\n```\nBye")
    check("strip_card_blocks produces plain fallback",
          "Card: Report to Loam’s makers" in stripped and "a1b2c3d4e5f67890" not in stripped,
          repr(stripped))
    bad = cards.parse_card_info("card report=not-hex topic=ok")
    check("invalid report id is ignored", bad["report"] == "", repr(bad))

    # 2. Skill pages explicitly instruct against drawing custom report cards
    skill_text = (AGENTS / "docs/library/skills/loam-filing-a-bug-or-feature/SKILL.md").read_text("utf-8")
    check("loam-filing-a-bug-or-feature names ready card and forbids custom visual/card",
          "```card report=" in skill_text
          and "Do NOT draw your own visual, HTML card, or action" in skill_text
          and "relay is unreachable" in skill_text.lower())
    inline_skill = (AGENTS / "docs/library/skills/loam-inline-cards/SKILL.md").read_text("utf-8")
    check("loam-inline-cards points agents to built-in report card",
          "loam-filing-a-bug-or-feature" in inline_skill and "report=<ID>" in inline_skill)

    # 3. Maker flag quiets error handoff guidance and provision CLAUDE.md
    with patch.object(fb, "is_maker", return_value=False):
        normal_handoff = threads.error_handoff_block({"message": "Boom", "route": "/threads/t-1"})
    with patch.object(fb, "is_maker", return_value=True):
        maker_handoff = threads.error_handoff_block({"message": "Boom", "route": "/threads/t-1"})
    check("error handoff recommends ready report card normally and stays quiet on maker install",
          "loam-filing-a-bug-or-feature" in normal_handoff
          and "do not draft or offer an upstream report" in maker_handoff.lower(),
          repr((normal_handoff[-120:], maker_handoff[-120:])))

    prov_loader = importlib.machinery.SourceFileLoader("provision_report_test", str(AGENTS / "bin" / "provision"))
    prov_spec = importlib.util.spec_from_loader("provision_report_test", prov_loader)
    pmod = importlib.util.module_from_spec(prov_spec)
    prov_loader.exec_module(pmod)
    ws = lc.WORKSPACES / "iris"
    ws.mkdir(parents=True, exist_ok=True)
    with patch.object(fb, "is_maker", return_value=False):
        normal_claude = pmod.claude_md("Iris", ws)
    with patch.object(fb, "is_maker", return_value=True):
        maker_claude = pmod.claude_md("Iris", ws)
    check("provision claude_md adds maker line only when feedback.maker = true",
          "Maker's install" not in normal_claude and "Maker's install" in maker_claude)

    # 4. End-to-end broker GET/POST /v1/threads/<tid>/cards/<cid>/report
    async def exercise_broker():
        loader = importlib.machinery.SourceFileLoader("broker_report_card_test", str(AGENTS / "bin" / "session-broker"))
        spec = importlib.util.spec_from_loader("broker_report_card_test", loader)
        bmod = importlib.util.module_from_spec(spec)
        loader.exec_module(bmod)
        server = bmod.Server.__new__(bmod.Server)
        server.broker = bmod.Broker()
        server.threads = bmod.loam_thread_engine.ThreadEngine(server.broker)
        published = []
        server.threads.publish_card = lambda tid, ev: published.append((tid, ev))

        issues = []

        def fake_github(repo, payload):
            issues.append((repo, payload))
            return 100 + len(issues)

        relay_db = lc.STATE / "report-relay-test.db"
        with Relay(0, fb.repo(), relay_db, fake_github) as relay:
            th = threading.Thread(target=relay.serve_forever, daemon=True)
            th.start()
            relay_url = f"http://127.0.0.1:{relay.server_port}/v1/reports"
            try:
                orig_get = lc.get

                def fake_get(key, default=None):
                    if key == "feedback.relay":
                        return relay_url
                    if key == "feedback.maker":
                        return False
                    return orig_get(key, default)

                with patch.object(lc, "get", side_effect=fake_get):
                    d_send = delivery.save(
                        fb.draft("bug", "Message disappears on reload", "Reloading dropped the last line.", diagnostics=False),
                        topic="report:reload-drop",
                    )
                    d_decline = delivery.save(
                        fb.draft("idea", "Sort folders alphabetically", "Would help find threads faster.", diagnostics=False),
                        topic="report:sort-folders",
                    )
                    d_privacy = delivery.save(
                        fb.draft("idea", "Clean title", "Clean body.", diagnostics=False),
                        topic="report:privacy-check",
                    )
                    # Tamper saved row on disk to force relay HTTP 422 re-scrub failure
                    with closing(delivery.database()) as db, db:
                        tampered = dict(d_privacy, title="Write to secret@example.test")
                        db.execute("UPDATE drafts SET preview=? WHERE id=?",
                                   (json.dumps(tampered), d_privacy["id"]))

                    meta = threads.create(None, "Report card test")
                    tid = meta["id"]
                    threads.update(tid, add=["iris"])
                    msg = threads.append(
                        tid, "iris",
                        f"I prepared two reports.\n\n{d_send['card']}\n\n{d_decline['card']}\n\n{d_privacy['card']}\n",
                    )
                    cards.register_message_cards(tid, msg, unattended=True)
                    pending = cards.list_pending_cards(thread_id=tid, status="pending", include_inline=True)
                    check("unattended report cards appear in pending queue with relay host",
                          len(pending) == 3 and pending[0].get("report") in {d_send["id"], d_decline["id"], d_privacy["id"]}
                          and f"127.0.0.1:{relay.server_port}" in pending[0].get("outside_hosts", []),
                          repr(pending))

                    # Agent posts a follow-up clarifying message (moved_on = True):
                    # report card must stay closeable/reopenable and actionable!
                    threads.append(tid, "iris", "The diagnostics block only includes release version and HTTP status.")

                    # Generic respond is refused on a report card
                    w = _FakeWriter()
                    await server.thread_card_action(tid, f"{msg['id']}:0", "respond",
                                                    {"action": "reply", "text": "hi"}, w)
                    code, _ = w.parsed()
                    check("generic inline respond refused on report card", code == 400, repr(code))

                    # Close & reopen still work after moved_on for report card
                    w = _FakeWriter()
                    await server.thread_card_action(tid, f"{msg['id']}:0", "close", {}, w)
                    check("close report card ok", w.parsed()[0] == 200)
                    w = _FakeWriter()
                    await server.thread_card_action(tid, f"{msg['id']}:0", "reopen", {}, w)
                    check("reopen report card allowed after agent moved on", w.parsed()[0] == 200)

                    # GET returns frozen scrubbed preview
                    w = _FakeWriter()
                    await server.thread_card_report("GET", tid, f"{msg['id']}:0", {}, w)
                    code, body = w.parsed()
                    check("GET report card returns frozen draft and open state",
                          code == 200 and body["state"] == "open"
                          and body["report"]["title"] == d_send["title"]
                          and body["relay_host"] == f"127.0.0.1:{relay.server_port}",
                          repr((code, body)))

                    # POST send files through relay, records sent, marks answered, emits SSE
                    w = _FakeWriter()
                    await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "send"}, w)
                    code, body = w.parsed()
                    want_url = f"https://github.com/{fb.repo()}/issues/101"
                    check("POST send files issue via relay and returns issue_url",
                          code == 200 and body["state"] == "sent"
                          and body["issue_url"] == want_url
                          and body["issue_number"] == 101
                          and len(issues) == 1
                          and body["card_state"]["kind"] == "report_sent",
                          repr((code, body, issues)))

                    # Idempotent second send returns same URL, creates no duplicate issue
                    w = _FakeWriter()
                    await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "send"}, w)
                    code2, body2 = w.parsed()
                    check("second POST send is idempotent",
                          code2 == 200 and body2["issue_url"] == want_url and len(issues) == 1)

                    # Decline on already-sent card returns 409
                    w = _FakeWriter()
                    await server.thread_card_report("POST", tid, f"{msg['id']}:0", {"action": "decline"}, w)
                    check("decline after send refused with 409", w.parsed()[0] == 409)

                    # POST decline records topic in offers table just like `loam report decline`
                    w = _FakeWriter()
                    await server.thread_card_report("POST", tid, f"{msg['id']}:1", {"action": "decline"}, w)
                    code, body = w.parsed()
                    check("POST decline marks declined and suppresses future offer",
                          code == 200 and body["state"] == "declined"
                          and "Stay quiet" in delivery.offer("report:sort-folders"),
                          repr((code, body)))

                    # Send on already-declined card returns 409
                    w = _FakeWriter()
                    await server.thread_card_report("POST", tid, f"{msg['id']}:1", {"action": "send"}, w)
                    check("send after decline refused with 409", w.parsed()[0] == 409)

                    # Relay HTTP 422 re-scrub rejection keeps card open with fallback_github=False
                    w = _FakeWriter()
                    await server.thread_card_report("POST", tid, f"{msg['id']}:2", {"action": "send"}, w)
                    code, body = w.parsed()
                    check("relay 422 maps cleanly without marking sent",
                          code == 422 and body.get("code") == "privacy" and body.get("fallback_github") is False,
                          repr((code, body)))

                    # Unreachable relay returns 502 with fallback_github=True and keeps card open
                    dead_url = f"http://127.0.0.1:{_unused_port()}/v1/reports"

                    def dead_get(key, default=None):
                        if key == "feedback.relay":
                            return dead_url
                        return fake_get(key, default)

                    with patch.object(lc, "get", side_effect=dead_get):
                        d_down = delivery.save(
                            fb.draft("idea", "Offline draft", "Relay down test.", diagnostics=False),
                            topic="report:down",
                        )
                        msg2 = threads.append(tid, "iris", d_down["card"])
                        w = _FakeWriter()
                        await server.thread_card_report("POST", tid, f"{msg2['id']}:0", {"action": "send"}, w)
                        code, body = w.parsed()
                        check("unreachable relay returns 502 with GitHub fallback",
                              code == 502 and body.get("code") == "unreachable" and body.get("fallback_github") is True,
                              repr((code, body)))
                        w = _FakeWriter()
                        await server.thread_card_report("GET", tid, f"{msg2['id']}:0", {}, w)
                        check("draft remains open after unreachable relay", w.parsed()[1]["state"] == "open")

                    check("SSE card.updated events published", len(published) >= 3, repr(len(published)))
            finally:
                relay.shutdown()
                th.join()

    asyncio.run(exercise_broker())
    print(f"\n{'FAILED' if fails else 'OK'}: {fails} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
