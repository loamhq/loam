#!/usr/bin/env python3
"""Verify that a fresh install seeds its starter and preset thread once and can resume a failed provision."""

from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="test-starter-"))
CONFIG = TMP / "loam.toml"
CONFIG.write_text(f'''
timezone = "America/Los_Angeles"
[owner]
id = "sam"
name = "Sam"
[paths]
home = "{TMP}"
vault = "{TMP}/vault"
workspaces = "{TMP}/agents"
state = "{TMP}/state"
''')
os.environ["LOAM_CONFIG"] = str(CONFIG)
for var in ("LOAM_VAULT", "LOAM_AI_LABS", "LOAM_THREADS_STATE", "LOAM_AGENTS_STATE"):
    os.environ.pop(var, None)
sys.path.insert(0, str(ROOT / "lib"))
import loam_config as lc  # noqa: E402
import loam_skills  # noqa: E402
import loam_starter as st  # noqa: E402
import loam_loading  # noqa: E402
import loam_threads as threads  # noqa: E402

FAILURES = 0


def check(label: str, got, want) -> None:
    global FAILURES  # noqa: PLW0603
    ok = got == want
    FAILURES += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + ("" if ok else f"\n      got  {got!r}\n      want {want!r}"))


provisioned = []


def fake_provision(agent, wake):
    provisioned.append((agent, wake))
    return "provisioned"


def main() -> int:
    lc.WORKSPACES.mkdir(parents=True)
    made = loam_skills.seed_vault(lc.VAULT)
    about = lc.VAULT / "About me.md"
    check("seed-vault writes About me.md at the top of the vault",
          ("About me.md" in made, about.read_text().splitlines()[0]), (True, "# About me"))
    check("...and writes no vault-root README.md",
          (lc.VAULT / "README.md").exists(), False)
    about.write_text("# About me\n\nSam's own words.\n")
    loam_skills.seed_vault(lc.VAULT)
    check("...and never writes it again", about.read_text(), "# About me\n\nSam's own words.\n")

    # Each prose paragraph needs one source line because the page renders single newlines
    # as breaks; fenced visual blocks carry their own multiline markup.
    _, hello = st.read_hello()
    prose_blocks = [p for p in hello.split("\n\n") if not p.startswith("```")]
    check("the hello message has no line break inside a prose paragraph",
          [p for p in prose_blocks if "\n" in p], [])
    check("the hello message carries the titled visual block, story link, and no three-places image",
          ("```visual How a first sitting goes\n" in hello,
           "[Loam becomes yours](/files/vault/Projects/Loam/Loam%20becomes%20yours.html)" in hello,
           "/three-places.svg" in hello,
           "{story_url}" in hello,
           "{owner}" in hello),
          (True, True, False, False, False))
    check("...and the linked starter story exists in the freshly seeded vault",
          (lc.VAULT / "Projects" / "Loam" / "Loam becomes yours.html").is_file(), True)

    # Custom vault layouts (e.g. numbered or spaced Projects folders) resolve cleanly.
    orig_projects = lc.VAULT_FOLDERS["projects"]
    try:
        lc.VAULT_FOLDERS["projects"] = "40_PROJECTS"
        check("story link and path match a numbered vault layout",
              (st.story_url(), st.story_path()),
              ("/files/vault/40_PROJECTS/Loam/Loam%20becomes%20yours.html",
               lc.VAULT / "40_PROJECTS" / "Loam" / "Loam becomes yours.html"))
        lc.VAULT_FOLDERS["projects"] = "My Projects/Work"
        check("story link and path match spaces and nested custom project folders",
              (st.story_url(), st.story_path()),
              ("/files/vault/My%20Projects/Work/Loam/Loam%20becomes%20yours.html",
               lc.VAULT / "My Projects" / "Work" / "Loam" / "Loam becomes yours.html"))
    finally:
        lc.VAULT_FOLDERS["projects"] = orig_projects

    # A retry sets aside the partial workspace left by a failed provision.
    def failing_provision(agent, wake):
        raise RuntimeError("the provider's CLI was not there yet")
    import loam_agents  # noqa: PLC0415
    try:
        st.seed(provision=failing_provision)
        failed = None
    except loam_agents.AgentsError as exc:
        failed = str(exc)
    ws = lc.WORKSPACES / "iris"
    check("a failed make raises and leaves agent.json.failed",
          (failed is not None, (ws / "agent.json.failed").exists(), (ws / "agent.json").exists()),
          (True, True, False))
    check("...with the marker saying the starter is part made",
          (st.status() or {}).get("state"), "making")

    out = st.seed(provision=fake_provision)
    aside = sorted((loam_agents.state() / "failed-starts").iterdir())
    check("the next run sets the failed start aside, kept, out of the workspaces",
          (len(aside), aside[0].name.startswith("iris-"), (aside[0] / "agent.json.failed").exists()),
          (1, True, True))
    check("...and says so", "set aside" in out.get("resumed", ""), True)
    ws = lc.WORKSPACES / "iris"
    check("the starter agent is made and provisioned once", provisioned, [("iris", out["wake"])])
    check("...from docs/starter, with understanding.md and no config.md",
          sorted(p.name for p in ws.iterdir()),
          ["agent.json", "crons", "how-i-am-here.md", "map.md",
           "memory", "nights.md", "skills", "soul.md", "threads", "understanding.md"])
    check("her understanding.md starts empty", (ws / "understanding.md").read_text(), "")
    check("her map points at her two files; her nights revisit understanding.md",
          ("`how-i-am-here.md`" in (ws / "map.md").read_text(),
           "`nights.md`" in (ws / "map.md").read_text(),
           "understanding.md" in (ws / "nights.md").read_text(),
           "ask one question" not in (ws / "map.md").read_text().lower()),
          (True, True, True, True))
    making_skill = "loam-making-an-agent"
    check("her map points to the installed agent-making skill for any thread",
          (f"`{making_skill}`" in (ws / "map.md").read_text(),
           loam_skills.seen_by(ws).get(making_skill)),
          (True, ("loam", loam_skills.loam_dir() / "skills" / making_skill)))
    check("a fresh install creates no shared owner page",
          loam_loading.owner_page().exists(), False)
    card = json.loads((ws / "agent.json").read_text())
    check("agent.json: its id and name, and no emoji face (retired 2026-11-16)",
          (card["name"], card["display"], "emoji" in card), ("iris", "Iris", False))
    texts = "".join((ws / n).read_text() for n in (
        "soul.md", "understanding.md", "map.md", "how-i-am-here.md", "nights.md"))
    check("no placeholder token is left", [t for t in ("{owner}", "@VAULT@", "@WORKSPACES@", "@SYSTEM@") if t in texts], [])
    check("...the install's names are filled in", "Sam" in texts, True)
    check("the soul is the starter's, word for word but the names",
          (ws / "soul.md").read_text(), st.fill((st.STARTER_DIR / "iris" / "soul.md").read_text()))

    import loam_identity as identity
    (ws / "CLAUDE.md").write_text("@soul.md\n@understanding.md\n@map.md\n")
    decoy, source = identity.pick_decoy(ws)
    check("a lone starter still probes its real soul against a held-out greeting phrase",
          (source, decoy in st.read_hello()[1], decoy in texts,
           "<" in decoy or "var(--" in decoy,
           identity.pick_canary(ws) in (ws / "soul.md").read_text()),
          ("starter greeting", True, False, False, True))
    other = lc.WORKSPACES / "second"
    other.mkdir()
    (other / "agent.json").write_text("{}")
    try:
        identity.pick_decoy(ws)
        refused = False
    except identity.IdentityError:
        refused = True
    check("a second agent missing its soul still refuses the wake", refused, True)
    shutil.rmtree(other)
    (ws / "CLAUDE.md").unlink()

    first_skill = "loam-the-first-conversation"
    how_text = (ws / "how-i-am-here.md").read_text()
    lean_line = next((line for line in how_text.splitlines()
                      if line.startswith("The skills I'd lean on:")), "")
    check("her how-i-am-here.md leads its hello skills with loam-the-first-conversation, "
          "and the seeded vault's library has that skill",
          (lean_line.startswith(f"The skills I'd lean on: `{first_skill}`"),
           (lc.VAULT / "System" / "Loam" / "skills" / first_skill / "SKILL.md").is_file(),
           loam_skills.seen_by(ws).get(first_skill)),
          (True, True, ("loam", loam_skills.loam_dir() / "skills" / first_skill)))

    skill = "loam-bringing-context-from-another-ai"
    check("her how-i-am-here.md offers bringing context from another AI, by "
          "the library skill, and the seeded vault's library has that skill",
          (f"`{skill}`" in (ws / "how-i-am-here.md").read_text(),
           (lc.VAULT / "System" / "Loam" / "skills" / skill / "SKILL.md").is_file(),
           (lc.VAULT / "System" / "Loam" / "skills" / skill / "inspect_export.py").is_file()),
          (True, True, True))

    build_skill = "loam-finding-something-to-build"
    check("her how-i-am-here.md points to loam-finding-something-to-build, "
          "and the seeded vault's library has that skill",
          (f"`{build_skill}`" in (ws / "how-i-am-here.md").read_text(),
           (lc.VAULT / "System" / "Loam" / "skills" / build_skill / "SKILL.md").is_file(),
           loam_skills.seen_by(ws).get(build_skill)),
          (True, True, ("loam", loam_skills.loam_dir() / "skills" / build_skill)))

    meta, msgs, path = threads.read(out["thread"])
    check("the hello thread: titled, pinned, hello, Iris its default and member",
          (meta["title"], meta.get("pinned"), meta.get("hello"), meta["default"], meta["members"]),
          ("Hello", True, True, "iris", ["iris"]))
    check("the starter enables its first weeks", st.status().get("first_weeks"), True)
    check("new starters do not write the retired week_one key or expose its helpers",
          ("week_one" in st.status(), hasattr(st, "WEEK_ONE"),
           hasattr(st, "week_one_chat"), hasattr(st, "week_one_prompt")),
          (False, False, False, False))
    nights_text = (ws / "nights.md").read_text()
    check("nights.md drops the one-week message while keeping the rest of days 3-14",
          ("At one week" in nights_text,
           "I keep unsolicited prompts out of Chats." in nights_text,
           "If the Garden plugin is on," in nights_text,
           "I respect it if they've asked for quiet." in nights_text),
          (False, True, True, True))
    check("...holding one message, by Iris, the starter's text, marked preset",
          [(m["id"], m["author"], m["kind"], m.get("preset"), m["text"]) for m in msgs],
          [("m1", "iris", "message", True, st.read_hello()[1])])
    check("...greeting the owner by the name from setup with the visual overview and story link",
          [m["text"].startswith("Welcome to your Loam, Sam 👋 I'm Iris, your first agent.\n\nHere's what we'll do together, in order:\n\n```visual How a first sitting goes\n")
           and "[Loam becomes yours](/files/vault/Projects/Loam/Loam%20becomes%20yours.html)" in m["text"]
           and "I'm a starting point, by the way: you can rename me, change how I talk, or make other agents of your own whenever you like." in m["text"]
           for m in msgs], [True])
    check("...and the record's own comment says so",
          '"preset": true' in path.read_text(), True)
    check("...in the vault's conversations folder", path.parent, lc.VAULT / "Conversations")
    row = threads.summary(out["thread"])
    check("the thread's row says hello and is unread",
          (row["hello"], row["pinned"], row["unread"]), (True, True, 1))
    check("the thread preview substitutes the visual title and leaks no markup",
          ("Visual: How a first sitting goes" in row["last"]["text"],
           "<style>" in row["last"]["text"],
           "<div" in row["last"]["text"]),
          (True, False, False))
    import loam_notifications as notifications  # noqa: PLC0415
    notif_preview = notifications.format_preview(msgs[0]["text"])
    check("notification preview strips visual markup and keeps readable opening prose",
          (notif_preview.startswith("Welcome to your Loam, Sam 👋 I'm Iris, your first agent."),
           "<style>" in notif_preview,
           "<div" in notif_preview,
           "Loam becomes yours" in notif_preview),
          (True, False, False, True))
    page = threads.page(out["thread"])
    first = page["messages"][0] if "messages" in page else None
    check("the page's read carries `preset`", (first or {}).get("preset"), True)
    told = threads.transcript(msgs)
    check("a turn is told the opening was Loam's", "(preset: Loam posted this opening" in told, True)
    check("the marker names the agent and the thread",
          {k: st.status()[k] for k in ("agent", "thread", "message")},
          {"agent": "iris", "thread": out["thread"], "message": "m1"})

    import loam_check as check_runtime
    from unittest.mock import patch
    born = check_runtime.parse_iso(st.status()["at"])
    with patch.object(check_runtime, "now", return_value=born + 1):
        check("before the first tick is due, availability is pending",
              check_runtime.current_run_status(), {"agents_can_run": None, "why": [], "action": None})
        check_runtime.STATE_FILE.write_text("broken")
        check("an unreadable first check still raises the stopped warning",
              check_runtime.current_run_status()["agents_can_run"], False)
        check_runtime.STATE_FILE.unlink()
    with patch.object(check_runtime, "now", return_value=born + check_runtime.PERIOD_S):
        check("a first tick missing for a full period raises the stopped warning",
              check_runtime.current_run_status()["why"], ["Loam's own check has stopped."])

    check("new starter has first-use hints", st.first_use(), [])
    st.use_control("Files")
    st.use_control("Settings")
    st.use_control("Files")
    check("using a control dismisses only its own caption, once",
          st.first_use(), ["Files", "Settings"])

    personal = "## My move\n\n- [ ] Pack the kettle.\n"
    note = lc.VAULT / "Inbox" / "Packing.md"
    note.parent.mkdir(exist_ok=True)
    note.write_text(personal)
    again = st.seed(provision=fake_provision)
    check("a second seed does nothing", ("skipped" in again, len(provisioned)), (True, 1))

    # A run that made the agent and stopped before the thread (the marker
    # still says making): the next one writes no second agent and finds,
    # rather than duplicates, the thread it may have begun.
    record = st.status()
    loam_agents._write_json(st.marker_path(), {"state": "making", "agent": "iris",
                                               "wake": out["wake"], "at": record["at"]})
    resumed = st.seed(provision=fake_provision)
    check("a made agent with its marker at making is finished, not remade",
          (len(provisioned), resumed.get("thread"), resumed.get("message")),
          (1, out["thread"], "m1"))
    check("...one hello thread still, holding one message",
          (sum(1 for t in threads.rebuild_index() if threads.read(t)[0].get("hello")),
           len(threads.read(out["thread"])[1])), (1, 1))

    check("retrying a seed preserves a person's note",
          note.read_text(), personal)

    # An existing install inside days 7-13 whose marker carries a legacy week_one: true
    # gets no one-week prompt on reflection, and the retired flag refuses cleanly without
    # posting. Messages already recorded with starter-week-one still read and render cleanly.
    with patch.object(lc, "TIMEZONE", "America/Los_Angeles"):
        loam_agents._write_json(st.marker_path(), {
            **record, "at": "2026-11-21T03:00:00Z", "week_one": True,
        })
        tid = out["thread"]
        threads.update(tid, title="Our first chat")
        threads.append(tid, lc.OWNER_ID, "I've been here every day.")
        wake = runpy.run_path(str(ROOT / "bin" / "wake"))
        day7 = "2026-11-27T08:00:00Z"
        day13 = "2026-12-03T08:00:00Z"
        prompt7 = wake["lane_prompt"]("iris", lc.VAULT, day7, None, ws)[0]
        prompt13 = wake["lane_prompt"]("iris", lc.VAULT, day13, None, ws)[0]
        check("a day-7..13 install with legacy week_one: true gets no one-week reflection prompt",
              ("The first week on Loam has ended" in prompt7,
               "The first week on Loam has ended" in prompt13,
               "--starter-week" in prompt7),
              (False, False, False))

        before_count = len(threads.read(tid)[1])
        env = {**os.environ, "LOAM_WAKE": "reflection", "CLAUDE_PROJECT_DIR": str(ws)}
        retired_cmd = [str(ROOT / "bin" / "thread"), "post", tid, "--by", "iris",
                       "--starter-week", "--", "One week of making together."]
        refused = subprocess.run(retired_cmd, env=env, capture_output=True, text=True)
        check("the retired --starter-week flag refuses cleanly without posting or crashing",
              (refused.returncode != 0, "unrecognized arguments" in refused.stderr,
               "Traceback" in refused.stderr, len(threads.read(tid)[1])),
              (True, True, False, before_count))

        kept = threads.append_once(tid, "iris", "Already sent last week.",
                                   occasion="starter-week-one")[0]
        _, read_msgs, _ = threads.read(tid)
        rendered = threads.render_message(kept)
        page_msgs = threads.page(tid)["messages"]
        check("existing messages carrying starter-week-one keep reading and rendering fine",
              (read_msgs[-1]["text"], read_msgs[-1].get("occasion"),
               '"occasion": "starter-week-one"' in rendered,
               page_msgs[-1]["text"]),
              ("Already sent last week.", "starter-week-one", True, "Already sent last week."))

    threads.delete(out["thread"])
    st.seed(provision=fake_provision)
    check("a deleted Hello stays deleted", out["thread"] in threads.index(), False)

    # An install whose agent of that id is its own (the owner's box): nothing.
    st.marker_path().unlink()
    (ws / "soul.md").write_text("their own soul\n")
    st.use_control("Files")
    check("an existing install never acquires a first-use marker", st.status(), None)
    check("the thread lesson is claimed once across devices on a legacy install",
          [st.use_control("Agentless thread") for _ in range(2)], [True, False])
    check("the legacy thread lesson leaves captions off", st.first_use(), None)
    before = sorted(threads.index())
    third = st.seed(provision=fake_provision)
    check("an existing agent of the starter's id is left alone",
          ("exists" in third.get("skipped", ""), (ws / "soul.md").read_text(), len(provisioned)),
          (True, "their own soul\n", 1))
    check("...and no thread is made", sorted(threads.index()), before)
    check("...and no marker written", st.status(), None)

    check_retirement(ws)

    print(f"\n{'OK' if not FAILURES else f'{FAILURES} FAILED'}")
    return 1 if FAILURES else 0


def check_retirement(ws: Path) -> None:
    import loam_agents
    import loam_update
    from loam_starter_update import refresh

    prefix = loam_update.prefix() + "docs/starter/"
    def stock(name, rev="0.2.13"):
        return st.fill(loam_update.show(rev, prefix + name))

    hello = threads.create("iris", "Hello", extra={"hello": True})
    tid = hello["id"]
    _, old = st.parse_hello(stock("hello.md"))
    _, three_places = st.parse_hello(stock("hello.md", "0.2.48"))
    check("0.2.48 stock hello uses the three-places diagram",
          "/three-places.svg" in three_places, True)
    msg = threads.append(tid, "iris", old, preset=True)
    seeded = {"agent": "iris", "thread": tid, "message": msg["id"]}
    loam_agents._write_json(st.marker_path(), seeded)
    threads.update(tid, engines={"iris": "claude-code"})
    note = threads.VAULT / "Inbox" / "Welcome notes.md"
    note.parent.mkdir(exist_ok=True)
    original_note = "# Welcome\n"
    note.write_text(original_note)
    for name in ("map.md", *st.OWN_FILES):
        (ws / name).write_text(stock("iris/" + name))
    edited = stock("iris/nights.md") + "A personal instruction.\n"
    (ws / "nights.md").write_text(edited)
    refresh()
    meta, messages, path = threads.read(tid)
    check("refreshing the legacy greeting and engine preserves the original note",
          (messages[0]["text"], messages[0]["id"], meta["engines"], note.read_text()),
          (st.read_hello()[1], msg["id"], {}, original_note))
    check("each unchanged sibling refreshes and the edited Iris file survives",
          [(ws / name).read_text() for name in ("map.md", *st.OWN_FILES)],
          [st.draft()["map"], st.own_files()["how-i-am-here.md"], edited])
    check("starter refresh no longer writes week_one into starter.json",
          "week_one" in st.status(), False)
    # An untouched 0.2.58 nights.md (carrying the retired one-week text) refreshes cleanly.
    (ws / "nights.md").write_text(stock("iris/nights.md", "0.2.58"))
    loam_agents._write_json(st.marker_path(), {**seeded, "week_one": True})
    refresh()
    check("an untouched 0.2.58 nights.md refreshes to the retired template while tolerating legacy week_one",
          ((ws / "nights.md").read_text(), "At one week" in (ws / "nights.md").read_text()),
          (st.own_files()["nights.md"], False))
    (ws / "nights.md").write_text(edited)
    threads.update(tid, engines={"iris": "claude-code"})
    note.write_text(original_note + "\n")
    refresh()
    check("a later explicit engine choice and a one-byte note edit survive",
          (threads.read(tid)[0]["engines"], note.read_text()),
          ({"iris": "claude-code"}, original_note + "\n"))

    # Case 1: untouched old three-places Hello with the story page present becomes the new opening.
    threads.replace_message(tid, msg["id"], [{**msg, "text": three_places}])
    refresh()
    refreshed_text = threads.read(tid)[1][0]["text"]
    check("untouched three-places Hello refreshes to the new opening when the story page exists",
          (refreshed_text == st.read_hello()[1],
           "Welcome to your Loam, Sam 👋" in refreshed_text,
           st.story_url() in refreshed_text,
           "{owner}" in refreshed_text,
           "{story_url}" in refreshed_text),
          (True, True, True, False, False))

    # Case 2: the same untouched three-places Hello without the story page is left alone
    # (never refreshes into a dead link, while legacy engine overrides still clear).
    story = st.story_path(threads.VAULT)
    story_bytes = story.read_bytes()
    story.unlink()
    try:
        threads.replace_message(tid, msg["id"], [{**msg, "text": three_places}])
        loam_agents._write_json(st.marker_path(), seeded)
        threads.update(tid, engines={"iris": "claude-code"})
        refresh()
        meta_no_story, msgs_no_story, _ = threads.read(tid)
        check("untouched three-places Hello without the story page stays untouched (and still clears legacy engine)",
              (msgs_no_story[0]["text"], msgs_no_story[0]["id"], meta_no_story["engines"]),
              (three_places, msg["id"], {}))
    finally:
        story.write_bytes(story_bytes)

    # Case 3: a Hello the owner has replied to is left alone even when the story page exists.
    threads.replace_message(tid, msg["id"], [{**msg, "text": three_places}])
    threads.append(tid, lc.OWNER_ID, "Hello Iris.")
    before = path.read_bytes()
    note.write_text(original_note)
    loam_agents._write_json(st.marker_path(), seeded)
    refresh()
    check("a replied Hello keeps every byte of its chat and note",
          (path.read_bytes(), note.read_text()), (before, original_note))

    from loam_map_migration import initial_map
    for old in ("_active.md", "_reflection.md"):
        (ws / old).write_text(st.fill(loam_update.show("0.1.0", prefix + "iris/" + old)))
    for name in st.OWN_FILES:
        (ws / name).unlink()
    (ws / "map.md").write_text(initial_map(ws))
    refresh()
    check("a starter from before maps gets the modern files its map reads",
          [(ws / name).read_text() for name in ("map.md", *st.OWN_FILES)],
          [st.draft()["map"], *st.own_files().values()])

    from unittest.mock import patch
    import loam_claim_start as claim
    import loam_attention as attention
    import loam_inbox as inbox
    inbox_note = threads.VAULT / "Inbox" / "History.md"
    inbox_note.parent.mkdir(parents=True, exist_ok=True)
    inbox_note.write_text("An old drift finding")
    log = lc.VAULT / inbox.FAILURE_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("An old wake failure")
    attention.tell("An old check", kick=False)
    with patch.object(claim, "unclaimed", return_value=True), patch.object(
            subprocess, "check_output", return_value=""):
        claim.prepare()
    check("claim clears old facts and failure log, creates no General, and preserves inbox notes",
          (attention.pending(), "general" in threads.index(), inbox_note.read_text(), log.exists()),
          ([], False, "An old drift finding", False))
    inbox_note.write_text("The owner read this.")
    try:
        claim.prepare()
    except RuntimeError:
        pass
    check("an already claimed install keeps the note it could have read",
          inbox_note.read_text(), "The owner read this.")


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
