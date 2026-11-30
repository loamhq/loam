#!/usr/bin/env python3
"""Verify standing-thread contributions, fresh-install thread state (no General),
legacy General.md preservation as an ordinary thread, and system setting-change
notice routing (standing notice thread -> Boards Chat board -> Web Push + Activity).
"""

from __future__ import annotations

import asyncio
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

AGENTS = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="loam-standing-test-"))
os.environ["LOAM_VAULT"] = str(TMP / "vault")
os.environ["LOAM_AI_LABS"] = str(TMP / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(TMP / "state" / "threads")
os.environ["LOAM_PLUGINS_DIR"] = str(TMP / "plugins")
os.environ["LOAM_PLUGIN_SHIPPED"] = str(TMP / "shipped-plugins")
os.environ["LOAM_SCHEDULE_STATE"] = str(TMP / "state" / "schedules")
os.environ["LOAM_NOTIFICATIONS_FILE"] = str(TMP / "state" / "notifications" / "state.json")
os.environ["LOAM_VAPID_FILE"] = str(TMP / "config" / "vapid.json")
os.environ["LOAM_PLUGIN_UNITS"] = "0"
os.environ["LOAM_CONTRIBUTIONS_FOLLOW"] = "1"
os.environ["LOAM_OFFLINE"] = "1"

for d in (TMP / "vault" / "15_CONVERSATIONS", TMP / "plugins", TMP / "shipped-plugins"):
    d.mkdir(parents=True, exist_ok=True)
for who in ("ada", "iris"):
    ws = TMP / "ai-labs" / who
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(json.dumps({"name": who.capitalize()}), encoding="utf-8")

sys.path.insert(0, str(AGENTS / "lib"))
import loam_activity as activity  # noqa: E402
import loam_broker as cfg  # noqa: E402
import loam_contributions as contrib  # noqa: E402
import loam_notifications as notifications  # noqa: E402
import loam_plugins as plugins  # noqa: E402
import loam_threads as threads  # noqa: E402

cfg.memory = lambda: {"available": None, "cgroup_room": None, "reserve": cfg.MEMORY_RESERVE_MB}
cfg.roster = threads.roster
cfg.roster_cards = lambda: [{"id": p} for p in threads.roster()]
cfg.VAULT = TMP / "vault"
cfg.ATTACHMENT_ROOT = cfg.VAULT / "98_ATTACHMENTS"

loader = importlib.machinery.SourceFileLoader("session_broker", str(AGENTS / "bin" / "session-broker"))
spec = importlib.util.spec_from_loader(loader.name, loader)
broker_mod = importlib.util.module_from_spec(spec)
loader.exec_module(broker_mod)

results: list[bool] = []


def check(label: str, got, want) -> None:
    ok = got == want
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {label:68} got={got!r}")
    if not ok:
        print(f"      wanted {want!r}")


class FakeWriter:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.chunks.append(data)

    async def drain(self) -> None:
        pass

    def response(self) -> tuple[int, dict]:
        raw = b"".join(self.chunks)
        head, _, body = raw.partition(b"\r\n\r\n")
        status = int(head.splitlines()[0].split()[1])
        return status, json.loads(body) if body else {}


class FakeBroker:
    def __init__(self) -> None:
        self.token = "tok"
        self.sessions = {}
        self.notification_presence = notifications.PresenceTracker()


async def call(server, method: str, path: str, body: dict | None = None,
               params: dict | None = None) -> tuple[int, dict]:
    w = FakeWriter()
    parts = [p for p in path.split("/") if p]
    try:
        if parts[:2] == ["v1", "threads"]:
            await server.threads_route(method, parts[2:], params or {}, body or {}, w)
        elif parts[:2] == ["v1", "plugins"]:
            await server.plugins_route(method, parts[2:], body or {}, w)
        elif parts[:2] == ["v1", "activity"]:
            await server.activity_route(method, parts[1:], params or {}, body or {}, w)
        else:
            raise ValueError(f"unsupported path {path}")
    except (broker_mod.BrokerError, threads.ThreadError) as exc:
        return exc.status, {"error": exc.message}
    return w.response()


def write_plugin(pid: str, manifest_body: str, *, enable: bool = False) -> Path:
    folder = TMP / "plugins" / pid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "PLUGIN.md").write_text(manifest_body, encoding="utf-8")
    if enable:
        plugins.set_on(pid, True, "owner")
    return folder


async def main() -> None:
    server = broker_mod.Server.__new__(broker_mod.Server)
    fake = FakeBroker()
    server.broker = fake
    server.threads = broker_mod.loam_thread_engine.ThreadEngine(fake)

    # 1. Fresh install has NO General thread.
    status, body = await call(server, "GET", "/v1/threads")
    check("fresh install: GET /v1/threads returns no threads (no General)",
          (status, body["threads"]), (200, []))
    out = subprocess.run(
        [sys.executable, str(AGENTS / "bin" / "thread"), "list"],
        capture_output=True, text=True, env=dict(os.environ), check=False,
    )
    listed = json.loads(out.stdout)
    check("fresh install: bin/thread list has no General",
          (listed["ok"], listed["threads"]), (True, []))
    post_missing = subprocess.run(
        [sys.executable, str(AGENTS / "bin" / "thread"), "post", "general", "hello", "--by", "ada"],
        capture_output=True, text=True, env=dict(os.environ), check=False,
    )
    post_res = json.loads(post_missing.stdout)
    check("fresh install: bin/thread post general refuses with not found",
          (post_missing.returncode != 0, post_res["ok"], "general" in post_res["error"]),
          (True, False, True))

    # 2. Existing General.md on an upgraded box with no plugin becomes an ordinary thread.
    legacy = TMP / "vault" / "15_CONVERSATIONS" / "General.md"
    legacy.write_text(
        "---\nkind: thread\nid: general\ntitle: \"General\"\ndefault: iris\n"
        "members: [ada, iris]\nengines: {}\npinned: true\ncreated: 2026-11-09T17:21:38Z\n---\n\n"
        "### Ada · 2026-11-09 17:25\n"
        "<!-- loam {\"id\": \"m1\", \"author\": \"ada\", \"at\": \"2026-11-09T17:25:00Z\", \"kind\": \"message\"} -->\n\n"
        "Kept history.\n",
        encoding="utf-8",
    )
    threads.rebuild_index()
    status, body = await call(server, "GET", "/v1/threads")
    row = body["threads"][0]
    check("legacy General.md is preserved with its pin, history, and no locks",
          (row["id"], row["pinned"], row["locked"], row["pin_first"], "general" in row),
          ("general", True, [], False, False))
    # Ordinary pin: another newer pinned thread sorts ahead of it.
    other = threads.create("ada", "Newer pinned", pinned=True)["id"]
    threads.append(other, "ada", "Fresh message")
    status, body = await call(server, "GET", "/v1/threads")
    check("legacy General without plugin does not force pin-first",
          [t["id"] for t in body["threads"]], [other, "general"])
    # Can unpin, rename, change icon, archive, and delete it like any ordinary thread.
    status, unpinned = await call(server, "PATCH", "/v1/threads/general", {"pinned": False})
    check("legacy General can be unpinned", (status, unpinned["pinned"]), (200, False))
    status, renamed = await call(server, "PATCH", "/v1/threads/general", {"title": "Old Town Square"})
    check("legacy General can be renamed", (status, renamed["title"]), (200, "Old Town Square"))
    status, archived = await call(server, "PATCH", "/v1/threads/general", {"archived": True})
    check("legacy General can be archived", (status, archived["archived"]), (200, True))
    status, deleted = await call(server, "DELETE", "/v1/threads/general")
    check("legacy General can be deleted", (status, deleted["thread"]), (200, "general"))
    threads.delete(other)

    # 3. Notice routing on a fresh box (no standing notice thread, no Boards).
    push_calls: list[dict] = []

    def fake_send(**kw):
        push_calls.append(kw)
        return {"ok": True, "delivered": 1}

    with patch.object(notifications, "send", side_effect=fake_send):
        dest = server.announce_change("Ada changed Iris's model to sonnet", by="ada")
    check("fresh box notice falls back to Web Push notification",
          (dest, len(push_calls), push_calls[0]["by"], push_calls[0]["text"]),
          ("notification", 1, "ada", "Ada changed Iris's model to sonnet"))
    status, act_body = await call(server, "GET", "/v1/activity", params={"kind": "setting-change"})
    check("fresh box notice is recorded durably in Activity",
          (status, len(act_body["items"]), act_body["items"][0]["title"], act_body["items"][0]["delivered_to"]),
          (200, 1, "Ada changed Iris's model to sonnet", "notification"))

    # Without any subscribed devices, Activity still keeps the durable record.
    with patch.object(notifications, "send", return_value={"ok": True, "delivered": 0, "skipped": "no_devices"}):
        dest_no_dev = server.announce_change("Ada changed the default engineer's effort to high", by="ada")
    check("with no push devices, notice still lands durably in Activity",
          (dest_no_dev, len(activity.setting_changes())), ("activity", 2))

    # 4. Notice routing when Boards plugin is on with chat_board enabled.
    write_plugin("boards", """\
---
id: boards
name: Boards
version: 1.0.0
api: 0
kind: [extension]
touches:
  record: write
  memory: none
  server: false
contributes:
  settings.entry:
    - key: chat_board
      label: Chat board
      choices: ["on", "off"]
      default: "on"
      control: switch
---
Boards test fixture.
""", enable=True)
    board_path = TMP / "vault" / "Boards" / "Chat board.md"
    board_path.parent.mkdir(parents=True, exist_ok=True)
    board_path.write_text("# Chat board\n\n## Ideas\n- Keep me\n\n## From the agents · other\n- Existing note\n",
                          encoding="utf-8")
    push_calls.clear()
    with patch.object(notifications, "send", side_effect=fake_send):
        dest_board = server.announce_change("Ada changed Iris's effort to low", by="ada")
    board_text = board_path.read_text(encoding="utf-8")
    check("with Boards chat_board on, notice lands under From the agents · other",
          (dest_board, len(push_calls), "Ada changed Iris's effort to low" in board_text,
           "- Keep me" in board_text, "- Existing note" in board_text, "until " in board_text),
          ("chat_board", 0, True, True, True, True))

    # 5. Standing thread plugin (contributes.thread.standing) takes over completely.
    write_plugin("team-room", """\
---
id: team-room
name: Team Room
version: 1.0.0
api: 0
kind: [extension]
touches:
  record: write
  memory: none
  server: false
contributes:
  thread.standing:
    - id: team-room
      title: Team room
      all_agents: true
      pinned: always
      pin_first: true
      locked: [rename, archive, unpin, delete, icon]
      notices: true
---
Standing room test plugin.
""", enable=False)

    # Check declaration includes standing_threads before enable.
    info = plugins.one("team-room")["plugin"]
    check("plugin declaration exposes standing_threads",
          info["declaration"]["touches"].get("standing_threads"), ["team-room (Team room)"])

    # Turn plugin ON via broker route -> creates standing thread with all awake agents.
    status, _ = await call(server, "PATCH", "/v1/plugins/team-room", {"on": True})
    check("enabling standing-thread plugin succeeds", status, 200)
    status, body = await call(server, "GET", "/v1/threads")
    check("standing thread created with all awake agents, pinned first, and locks",
          [(t["id"], t["pinned"], t["pin_first"], t["locked"],
            sorted(m["persona"] for m in t["members"])) for t in body["threads"]],
          [("team-room", True, True, ["rename", "archive", "unpin", "delete", "icon"], ["ada", "iris"])])

    # Add a third agent -> ensure_standing adds it automatically.
    ws_cleo = TMP / "ai-labs" / "cleo"
    ws_cleo.mkdir(parents=True, exist_ok=True)
    (ws_cleo / "agent.json").write_text(json.dumps({"name": "Cleo"}), encoding="utf-8")
    status, body = await call(server, "GET", "/v1/threads")
    check("new awake agent is auto-added to all_agents standing thread",
          sorted(m["persona"] for m in body["threads"][0]["members"]), ["ada", "cleo", "iris"])

    # Another newer pinned thread still sorts AFTER pin_first standing thread.
    pinned2 = threads.create("ada", "Urgent pin", pinned=True)["id"]
    threads.append(pinned2, "ada", "Very recent")
    status, body = await call(server, "GET", "/v1/threads")
    check("pin_first standing thread leads newer pinned threads",
          [t["id"] for t in body["threads"]], ["team-room", pinned2])

    # Locked actions refused on broker and bin/thread.
    for patch_body, word in (({"title": "Nope"}, "renamed"),
                             ({"archived": True}, "archived"),
                             ({"pinned": False}, "pinned"),
                             ({"icon": "glyph:chat"}, "icon")):
        st_code, err = await call(server, "PATCH", "/v1/threads/team-room", patch_body)
        check(f"standing thread refuses {word}", (st_code, word in err["error"]), (400, True))
    st_code, err = await call(server, "DELETE", "/v1/threads/team-room")
    check("standing thread refuses delete", (st_code, "deleted" in err["error"]), (400, True))
    ren = subprocess.run(
        [sys.executable, str(AGENTS / "bin" / "thread"), "rename", "team-room", "Nope", "--by", "ada"],
        capture_output=True, text=True, env=dict(os.environ), check=False,
    )
    check("bin/thread rename refuses locked standing thread",
          (ren.returncode != 0, "Team room" in json.loads(ren.stdout)["error"]), (True, True))

    # System notice now routes to the standing thread (NOT Chat board or push).
    board_before = board_path.read_text(encoding="utf-8")
    dest_standing = server.announce_change("Ada changed Iris's model to opus", by="ada")
    _, room_msgs, _ = threads.read("team-room")
    check("standing thread with notices:true receives system notice instead of Chat board",
          (dest_standing, room_msgs[-1]["kind"], room_msgs[-1]["text"],
           board_path.read_text(encoding="utf-8") == board_before),
          ("thread:team-room", "system", "Ada changed Iris's model to opus", True))

    # Monotonic last_id floor preserves ID numbering even if all messages are swept.
    state_data = threads.load_state("threads.json")
    state_data.setdefault("team-room", {})["last_id"] = "m42"
    threads.save_state("threads.json", state_data)
    meta, _, room_path = threads.read("team-room")
    threads._write_atomic(room_path, threads.render_front(meta))
    threads._CACHE.clear()
    nxt = threads.append("team-room", "ada", "After empty sweep")
    check("monotonic last_id floor prevents ID reset after empty sweep", nxt["id"], "m43")

    # Turn standing plugin OFF -> file kept intact, locks & pin_first cleared!
    status, _ = await call(server, "PATCH", "/v1/plugins/team-room", {"on": False})
    check("disabling standing-thread plugin succeeds", status, 200)
    status, body = await call(server, "GET", "/v1/threads")
    room_row = [t for t in body["threads"] if t["id"] == "team-room"][0]
    check("disabled standing thread becomes ordinary thread without losing file",
          (room_row["pinned"], room_row["pin_first"], room_row["locked"], room_path.is_file()),
          (True, False, [], True))
    status, unpinned = await call(server, "PATCH", "/v1/threads/team-room", {"pinned": False})
    check("disabled standing thread can now be unpinned", (status, unpinned["pinned"]), (200, False))

    # 6. Manifest validation catches bad thread.standing entries.
    for bad_label, bad_entry in (
        ("bad id", [{"id": "Bad_ID", "title": "X"}]),
        ("empty title", [{"id": "ok", "title": "   "}]),
        ("bad pinned", [{"id": "ok", "title": "Ok", "pinned": "sometimes"}]),
        ("bad lock", [{"id": "ok", "title": "Ok", "locked": ["explode"]}]),
    ):
        failed = False
        try:
            contrib.contributes_of({"thread.standing": bad_entry}, None, [])
        except contrib.ContributionError:
            failed = True
        check(f"manifest validation rejects {bad_label}", failed, True)


try:
    asyncio.run(main())
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
