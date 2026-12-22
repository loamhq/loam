#!/usr/bin/env python3
"""Tests for the shipped `their-year` skill and its `record.py` helper:
thread record parsing (including `bulletin` / `· woke`, `reply_to` quote
stripping, `kind: system`, legacy `<!-- turn ... -->`, fresh `Conversations/`,
legacy `15_CONVERSATIONS/`, and custom `vault.conversations`), owner detection
via `LOAM_CONFIG` and fallback, real `inspect_export.py unpack` output for
ChatGPT, Claude and Gemini (including undated messages, fenced code blocks, and
Index skipping), attachment-note deduplication, timezone year boundaries, `find`,
and shelf installation across providers.

Run: python3 tests/test_their_year_record.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "docs" / "library" / "skills" / "their-year"
RECORD = SKILL_DIR / "record.py"
INSPECT = ROOT / "docs" / "library" / "skills" / "loam-bringing-context-from-another-ai" / "inspect_export.py"

TMP = Path(tempfile.mkdtemp(prefix="test-their-year-"))
HOME = TMP / "home"
HOME.mkdir()
SCRATCH_CFG = TMP / "loam.toml"
SCRATCH_CFG.write_text(
    f'[paths]\nhome = "{HOME}"\nvault = "{HOME / "vault"}"\n'
    f'workspaces = "{HOME / "ai-labs"}"\nstate = "{HOME / "state"}"\n\n'
    f'[owner]\nid = "owner"\nname = "Sam"\nlegacy_ids = ["sam"]\n\n'
    f'[vault]\nconversations = "Conversations"\n',
    encoding="utf-8",
)
os.environ["LOAM_CONFIG"] = str(SCRATCH_CFG)
os.environ["LOAM_VAULT"] = str(HOME / "vault")
os.environ["LOAM_AI_LABS"] = str(HOME / "ai-labs")
os.environ["LOAM_THREADS_STATE"] = str(HOME / "state" / "threads")

sys.path.insert(0, str(ROOT / "lib"))
import loam_skills as sk  # noqa: E402
import loam_threads as lt  # noqa: E402

FAILURES = 0


def check(label: str, ok, detail="") -> None:
    global FAILURES  # noqa: PLW0603
    passed = bool(ok)
    FAILURES += not passed
    print(f"{'PASS' if passed else 'FAIL'}  {label}"
          + ("" if passed or detail == "" else f"\n      detail: {detail!r}"))


def run_record(script: Path, *args: str, env_override: dict[str, str | None] | None = None
               ) -> tuple[int, str, str]:
    env = os.environ.copy()
    if env_override:
        for k, v in env_override.items():
            if v is None:
                env.pop(k, None)
            else:
                env[k] = v
    proc = subprocess.run(
        [sys.executable, "-I", str(script), *map(str, args)],
        capture_output=True, text=True, env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def run_unpack(*args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, "-I", str(INSPECT), "unpack", *map(str, args)],
        capture_output=True, text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def make_agent(workspaces: Path, aid: str, display: str) -> Path:
    ws = workspaces / aid
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "agent.json").write_text(json.dumps({
        "name": aid, "display": display, "workspace": str(ws),
    }) + "\n", encoding="utf-8")
    (ws / "skills").mkdir(exist_ok=True)
    return ws


def build_chatgpt_zip(path: Path) -> Path:
    # Timestamps:
    # 2026-03-10T15:30:00Z = 1773156600 (2026-03-10 10:30 America/Chicago, CDT)
    # 2026-03-10T15:35:00Z = 1773156900 (2026-03-10 10:35 America/Chicago)
    conv = {
        "title": "Spring garden plan",
        "id": "cgpt-1",
        "create_time": 1773156600,
        "update_time": 1773156900,
        "current_node": "n4",
        "mapping": {
            "root": {"id": "root", "parent": None, "message": None},
            "n1": {"id": "n1", "parent": "root", "message": {
                "author": {"role": "user"},
                "create_time": 1773156600,
                "content": {"content_type": "text", "parts": [
                    "Help me plan raised beds.\n\n```md\n**Sam** · 2026-03-10 10:31\n\nCode block example, not a turn.\n```"
                ]},
            }},
            # Undated assistant reply (create_time omitted/null) right after a dated user turn:
            "n2": {"id": "n2", "parent": "n1", "message": {
                "author": {"role": "assistant"},
                "create_time": None,
                "content": {"content_type": "text", "parts": [
                    "UNDATED_ASSISTANT_TEXT should never bleed into the user's previous turn."
                ]},
            }},
            "n3": {"id": "n3", "parent": "n2", "message": {
                "author": {"role": "user"},
                "create_time": 1773156900,
                "content": {"content_type": "text", "parts": [
                    "Great, let's start with tomatoes and basil."
                ]},
            }},
            "n4": {"id": "n4", "parent": "n3", "message": {
                "author": {"role": "assistant"},
                "create_time": 1773156960,
                "content": {"content_type": "text", "parts": [
                    "**Summary**\n\nPlant basil beside tomatoes after the last frost."
                ]},
            }},
        },
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("conversations.json", json.dumps([conv]))
    return path


def build_claude_json(path: Path) -> Path:
    convs = [{
        "uuid": "claude-1",
        "name": "Workshop bench dimensions",
        "created_at": "2026-04-12T16:00:00Z",
        "updated_at": "2026-04-12T16:05:00Z",
        "chat_messages": [
            {
                "sender": "human",
                "created_at": "2026-04-12T16:00:00Z",
                "text": "Should a hand-plane bench be 32 or 34 inches tall?",
                "attachments": [{"file_name": "shop-layout.pdf"}],
            },
            {
                "sender": "assistant",
                "created_at": "2026-04-12T16:02:00Z",
                "text": "Measure to your wrist bone with your arms relaxed.",
            },
        ],
    }]
    path.write_text(json.dumps(convs), encoding="utf-8")
    return path


def build_gemini_json(path: Path) -> Path:
    records = [
        {
            "header": "Gemini Apps",
            "title": "Prompted Explain sourdough hydration percentages",
            "time": "2026-05-04T14:20:00.000Z",
            "titleUrl": "https://gemini.google.com/app/conv-gem-42",
            "safeHtmlItem": [{"html": "<p>Hydration is water weight divided by flour weight.</p>"}],
        },
        {
            "header": "Gemini Apps",
            "title": "Created Gemini Canvas titled Bread Formula",
            "time": "2026-05-04T14:22:00.000Z",
            "titleUrl": "https://gemini.google.com/app/conv-gem-42",
            "safeHtmlItem": [{"html": "<p>500g flour, 375g water, 100g starter.</p>"}],
        },
    ]
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def main() -> int:
    # -- 1. Shelf files & library metadata -------------------------------------
    skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    check("their-year SKILL.md and record.py exist on Loam's shelf",
          (SKILL_DIR / "SKILL.md").is_file() and RECORD.is_file()
          and sk.skill_name(SKILL_DIR) == "their-year")
    check("docs/library/README.md lists their-year",
          "`their-year`" in (ROOT / "docs" / "library" / "README.md").read_text(encoding="utf-8"))
    reach_text = (ROOT / "docs" / "library" / "skills" / "loam-what-you-can-reach" / "SKILL.md").read_text(encoding="utf-8")
    check("loam-what-you-can-reach explains schedule.create with model, effort and describe",
          "describe schedule.model" in reach_text
          and "describe schedule.effort" in reach_text
          and "do schedule.create" in reach_text
          and "`model`" in reach_text and "`effort`" in reach_text)

    # -- 2. Thread records via lib/loam_threads.py + real unpack for 3 AIs -----
    vault = HOME / "vault"
    workspaces = HOME / "ai-labs"
    conv_dir = vault / "Conversations"
    conv_dir.mkdir(parents=True, exist_ok=True)
    iris_ws = make_agent(workspaces, "iris", "Iris")
    ada_ws = make_agent(workspaces, "ada", "Ada")

    # Install library into the scratch vault and refresh skill views so we test
    # auto-discovery from <vault>/System/Loam/skills/their-year/record.py too.
    sk.install_library(vault=vault)
    sk.refresh(vault=vault, workspaces=workspaces)
    installed_record = vault / "System" / "Loam" / "skills" / "their-year" / "record.py"
    check("library install places their-year SKILL.md and record.py on vault shelf and provider views",
          installed_record.is_file()
          and (vault / "System" / "Loam" / "skills" / "their-year" / "SKILL.md").is_file()
          and (workspaces / ".claude" / "skills" / "their-year").is_symlink()
          and (iris_ws / ".agents" / "skills" / "their-year").is_symlink()
          and (ada_ws / ".agents" / "skills" / "their-year").is_symlink())

    # Write a real Loam thread record using loam_threads.render_front / render_message:
    # includes owner (current id + legacy id), active member, bulletin (`· woke`),
    # system notice (skipped), reply_to (quote stripped), and an agent who is NOT
    # in `members` (e.g. removed or renamed former_id) — must NOT be tagged owner.
    meta = {
        "id": "t-11111111",
        "title": 'What "it" means',
        "default": "iris",
        "members": ["iris"],
        "engines": {"iris": "claude-code"},
        "created": "2026-01-01T02:00:00Z",
    }
    m1 = {"id": "m1", "author": "owner", "at": "2026-01-01T02:00:00Z", "kind": "message",
          "text": "New Year's Eve in Chicago!"}  # 2025-12-31 20:00 in America/Chicago!
    m2 = {"id": "m2", "author": "sam", "at": "2026-02-14T15:00:00Z", "kind": "message",
          "text": "Legacy owner id message about tortoises."}
    m3 = {"id": "m3", "author": "iris", "at": "2026-02-14T15:01:00Z", "kind": "message",
          "reply_to": "m2", "text": "Agreed, slow and steady."}
    m4 = {"id": "m4", "author": "iris", "at": "2026-02-15T12:00:00Z", "kind": "bulletin",
          "text": "Morning reflection note from a wake."}
    m5 = {"id": "m5", "author": "system", "at": "2026-02-15T12:05:00Z", "kind": "system",
          "text": "Iris changed the title."}
    m6 = {"id": "m6", "author": "former-ada", "at": "2026-02-15T13:00:00Z", "kind": "message",
          "text": "Reply from an agent no longer listed in members."}
    m7 = {"id": "m7", "author": "owner", "at": "2026-06-01T14:00:00Z", "kind": "message",
          "text": "Look at this sketch.\n\nAttached to this message (files on disk): sketch.png"}
    m8 = {"id": "m8", "author": "owner", "at": "2026-06-02T14:00:00Z", "kind": "message",
          "text": "Attached to this message (files on disk): photo-a.jpg"}
    m9 = {"id": "m9", "author": "owner", "at": "2026-06-02T14:00:00Z", "kind": "message",
          "text": "Attached to this message (files on disk): photo-b.jpg"}

    thread_md = (
        lt.render_front(meta)
        + lt.render_message(m1)
        + lt.render_message(m2)
        + lt.render_message(m3, quoted=m2)
        + lt.render_message(m4)
        + lt.render_message(m5)
        + lt.render_message(m6)
        + lt.render_message(m7)
        + lt.render_message(m8)
        + lt.render_message(m9)
    )
    (conv_dir / "What it means.md").write_text(thread_md, encoding="utf-8")

    # Duplicate copy of m7 in a second file WITHOUT the attachment note and WITHOUT an id
    # (simulating `X.md` + `X (2).md` from old transcripts kept beside imported threads):
    dup_old = (
        "---\ntitle: Duplicate session\n---\n\n"
        "<!-- turn speaker=user timestamp=2026-06-01T14:00:00Z -->\n### Sam\n\n"
        "Look at this sketch.\n\n"
        "<!-- turn speaker=iris timestamp=2026-06-01T14:01:00Z -->\n### Iris\n\n"
        "Old transcript reply kept.\n\n"
        "<!-- turn speaker=system timestamp=2026-06-01T14:02:00Z -->\n"
        "System turn skipped.\n"
    )
    (conv_dir / "What it means (2).md").write_text(dup_old, encoding="utf-8")

    # Also a duplicate pair of old-turn files where neither has an id, one has
    # an attachment note and one does not -> deduplicated, richer copy kept:
    (conv_dir / "Old pair.md").write_text(
        "---\ntitle: Old pair\n---\n\n"
        "<!-- turn speaker=user timestamp=2026-07-01T16:00:00Z -->\n### Sam\n\n"
        "Sending the draft.\n",
        encoding="utf-8",
    )
    (conv_dir / "Old pair (2).md").write_text(
        "---\ntitle: Old pair\n---\n\n"
        "<!-- turn speaker=user timestamp=2026-07-01T16:00:00Z -->\n### Sam\n\n"
        "Sending the draft.\n\nAttached to this message (files on disk): draft.pdf\n",
        encoding="utf-8",
    )

    # Unpack real ChatGPT, Claude, and Gemini fixtures via inspect_export.py!
    fixtures = TMP / "fixtures"
    fixtures.mkdir()
    cgpt_zip = build_chatgpt_zip(fixtures / "chatgpt.zip")
    claude_json = build_claude_json(fixtures / "claude.json")
    gemini_json = build_gemini_json(fixtures / "MyActivity.json")

    rc1, _o1, e1 = run_unpack(str(cgpt_zip), str(vault / "Imports" / "ChatGPT"),
                              "--owner", "Sam", "--tz", "America/Chicago")
    rc2, _o2, e2 = run_unpack(str(claude_json), str(vault / "Imports" / "Claude"),
                              "--owner", "Sam", "--tz", "America/Chicago")
    rc3, _o3, e3 = run_unpack(str(gemini_json), str(vault / "Imports" / "Gemini"),
                              "--owner", "Sam", "--tz", "America/Chicago")
    check("inspect_export.py unpack succeeds for ChatGPT, Claude and Gemini fixtures",
          (rc1, rc2, rc3) == (0, 0, 0), (rc1, e1, rc2, e2, rc3, e3))

    # Duplicate one unpacked ChatGPT conversation page to test import dedup.
    cgpt_pages = sorted((vault / "Imports" / "ChatGPT" / "2026").glob("*.md"))
    check("ChatGPT unpack produced a 2026 conversation page and Index 2026.md",
          len(cgpt_pages) == 1 and (vault / "Imports" / "ChatGPT" / "Index 2026.md").is_file(),
          cgpt_pages)
    shutil.copy2(cgpt_pages[0], cgpt_pages[0].with_name(cgpt_pages[0].stem + " (2).md"))

    # Run installed record.py WITHOUT --vault (auto-discovery from vault shelf!) for --year 2026
    out2026 = TMP / "out-2026"
    rc, stdout, stderr = run_record(
        installed_record, "build", "--tz", "America/Chicago", "--year", "2026", "--out", str(out2026),
    )
    check("installed record.py auto-discovers vault with Conversations/ and exits 0",
          rc == 0, stderr)
    summary = json.loads(stdout)
    recs = read_jsonl(out2026 / "record.jsonl")

    # Verify year boundary in America/Chicago: m1 (2026-01-01T02:00:00Z -> 2025-12-31 20:00 CST)
    # must NOT be in 2026, and MUST be in 2025!
    check("UTC Jan 1 02:00 is excluded from --year 2026 in America/Chicago",
          all(r["id"] != "m1" for r in recs), [r["id"] for r in recs])
    out2025 = TMP / "out-2025"
    rc25, _, _ = run_record(
        installed_record, "build", "--tz", "America/Chicago", "--year", "2025", "--out", str(out2025),
    )
    recs25 = read_jsonl(out2025 / "record.jsonl")
    check("UTC Jan 1 02:00 appears on 2025-12-31 under --year 2025 in America/Chicago",
          rc25 == 0 and len(recs25) == 1 and recs25[0]["id"] == "m1"
          and recs25[0]["day"] == "2025-12-31" and recs25[0]["at"].startswith("2025-12-31T20:00"),
          recs25)

    # Verify thread record parsing details in 2026
    by_id = {r["id"]: r for r in recs if r["id"]}
    check("JSON-escaped thread title parsed cleanly",
          by_id["m2"]["where"] == 'What "it" means', by_id["m2"]["where"])
    check("legacy owner id normalized to primary owner id and marked owner=True",
          by_id["m2"]["who"] == "owner" and by_id["m2"]["owner"] is True, by_id["m2"])
    check("reply_to quote line (`> ↩ ...`) stripped from replying speaker's text",
          by_id["m3"]["text"] == "Agreed, slow and steady."
          and "tortoises" not in by_id["m3"]["text"], by_id["m3"])
    check("kind=bulletin (`### Iris · ... · woke`) is captured cleanly as its own message",
          "m4" in by_id and by_id["m4"]["who"] == "iris"
          and by_id["m4"]["text"] == "Morning reflection note from a wake.",
          by_id.get("m4"))
    check("kind=system is skipped", "m5" not in by_id)
    check("agent missing from members is NOT misclassified as owner when LOAM_CONFIG applies",
          "m6" in by_id and by_id["m6"]["who"] == "former-ada" and by_id["m6"]["owner"] is False,
          by_id.get("m6"))
    check("two distinct attachment-only messages in the same minute are both kept",
          "m8" in by_id and "m9" in by_id, (by_id.get("m8"), by_id.get("m9")))
    check("duplicate message across X.md and X (2).md (with vs without attachment note) kept once, id wins",
          sum(1 for r in recs if "Look at this sketch." in r["text"]) == 1
          and by_id["m7"]["id"] == "m7"
          and "Attached to this message" in by_id["m7"]["text"])
    old_pair_hits = [r for r in recs if "Sending the draft." in r["text"]]
    check("duplicate old-turn pair without ids keeps the copy with attachment note once",
          len(old_pair_hits) == 1 and "draft.pdf" in old_pair_hits[0]["text"], old_pair_hits)
    check("old transcript system turn skipped and agent turn kept",
          any("Old transcript reply kept." in r["text"] and not r["owner"] for r in recs)
          and not any("System turn skipped." in r["text"] for r in recs))

    # Verify ChatGPT, Claude, and Gemini unpacked imports
    by_src = summary["by_source"]
    check("all four sources (thread, ChatGPT, Claude, Gemini) appear in by_source",
          set(by_src) == {"thread", "import:ChatGPT", "import:Claude", "import:Gemini"},
          by_src)

    cgpt_recs = [r for r in recs if r["source"] == "import:ChatGPT"]
    check("ChatGPT unpacked page: 3 dated messages kept (duplicated page deduped), undated assistant did NOT bleed into user, code block NOT split",
          len(cgpt_recs) == 3
          and "Help me plan raised beds." in cgpt_recs[0]["text"]
          and "Code block example, not a turn." in cgpt_recs[0]["text"]
          and "UNDATED_ASSISTANT_TEXT" not in cgpt_recs[0]["text"]
          and cgpt_recs[0]["owner"] is True and cgpt_recs[0]["who"] == "owner"
          and cgpt_recs[0]["at"].startswith("2026-03-10T10:30")
          and cgpt_recs[1]["owner"] is True and "tomatoes and basil" in cgpt_recs[1]["text"]
          and cgpt_recs[2]["owner"] is False and cgpt_recs[2]["who"] == "chatgpt"
          and "**Summary**" in cgpt_recs[2]["text"],
          cgpt_recs)

    claude_recs = [r for r in recs if r["source"] == "import:Claude"]
    check("Claude unpacked page: both messages parsed with owner unified and attachment preserved",
          len(claude_recs) == 2
          and claude_recs[0]["owner"] is True and claude_recs[0]["who"] == "owner"
          and "shop-layout.pdf" in claude_recs[0]["text"]
          and claude_recs[1]["owner"] is False and claude_recs[1]["who"] == "claude"
          and "wrist bone" in claude_recs[1]["text"],
          claude_recs)

    gemini_recs = [r for r in recs if r["source"] == "import:Gemini"]
    check("Gemini unpacked page: user prompt, reply (same minute) and Canvas entry all kept",
          len(gemini_recs) == 3
          and gemini_recs[0]["owner"] is True and gemini_recs[0]["who"] == "owner"
          and "sourdough hydration" in gemini_recs[0]["text"]
          and gemini_recs[1]["owner"] is False and gemini_recs[1]["who"] == "gemini"
          and "water weight" in gemini_recs[1]["text"]
          and gemini_recs[2]["owner"] is False and "Bread Formula" in gemini_recs[2]["text"],
          gemini_recs)

    check("Index 2026.md pages are skipped",
          not any("Index " in r["file"] for r in recs))
    check("repeats_removed counts all 5 repeats (2 thread pairs + 3 duplicated ChatGPT turns)",
          summary["repeats_removed"] == 5, summary["repeats_removed"])

    # -- 3. Legacy 15_CONVERSATIONS/ and custom vault.conversations ------------
    legacy_vault = TMP / "legacy-vault"
    (legacy_vault / "15_CONVERSATIONS").mkdir(parents=True)
    (legacy_vault / "15_CONVERSATIONS" / "Chat.md").write_text(
        '---\nkind: thread\nid: t-2\ntitle: "Legacy chat"\ndefault: mira\nmembers: [mira]\n'
        'engines: {mira: claude-code}\ncreated: 2026-08-01T10:00:00Z\n---\n\n'
        '### Alex · 2026-08-01 10:00\n'
        '<!-- loam {"id":"m1","author":"alex","at":"2026-08-01T10:00:00Z","kind":"message"} -->\n\n'
        'Hello from a legacy vault.\n\n'
        '### Mira · 2026-08-01 10:01\n'
        '<!-- loam {"id":"m2","author":"mira","at":"2026-08-01T10:01:00Z","kind":"message"} -->\n\n'
        'Hello back.\n',
        encoding="utf-8",
    )
    out_legacy = TMP / "out-legacy"
    # Unset LOAM_CONFIG so it uses fallback detection (no matching config)
    rc_l, out_l, err_l = run_record(
        RECORD, "build", "--tz", "UTC", "--vault", str(legacy_vault), "--out", str(out_legacy),
        env_override={"LOAM_CONFIG": None},
    )
    recs_l = read_jsonl(out_legacy / "record.jsonl") if rc_l == 0 else []
    check("standalone legacy 15_CONVERSATIONS/ vault works without LOAM_CONFIG",
          rc_l == 0 and len(recs_l) == 2
          and recs_l[0]["who"] == "alex" and recs_l[0]["owner"] is True
          and recs_l[1]["who"] == "mira" and recs_l[1]["owner"] is False,
          (rc_l, err_l, recs_l))

    custom_vault = TMP / "custom-vault"
    (custom_vault / "MyChats").mkdir(parents=True)
    (custom_vault / "MyChats" / "One.md").write_text(
        '---\nkind: thread\nid: t-3\ntitle: "Custom folder"\ndefault: iris\nmembers: [iris]\n'
        'engines: {iris: codex}\ncreated: 2026-09-01T10:00:00Z\n---\n\n'
        '### Owner · 2026-09-01 10:00\n'
        '<!-- loam {"id":"m1","author":"owner","at":"2026-09-01T10:00:00Z","kind":"message"} -->\n\n'
        'Found via vault.conversations.\n',
        encoding="utf-8",
    )
    custom_cfg = TMP / "custom.toml"
    custom_cfg.write_text(
        f'[paths]\nvault = "{custom_vault}"\n[vault]\nconversations = "MyChats"\n[owner]\nid = "owner"\n',
        encoding="utf-8",
    )
    out_custom = TMP / "out-custom"
    rc_c, _, err_c = run_record(
        RECORD, "build", "--tz", "UTC", "--vault", str(custom_vault), "--out", str(out_custom),
        env_override={"LOAM_CONFIG": str(custom_cfg)},
    )
    recs_c = read_jsonl(out_custom / "record.jsonl") if rc_c == 0 else []
    check("custom vault.conversations folder resolved from LOAM_CONFIG",
          rc_c == 0 and len(recs_c) == 1 and recs_c[0]["file"] == "MyChats/One.md",
          (rc_c, err_c, recs_c))

    # -- 4. `find` subcommand --------------------------------------------------
    rc_f1, out_f1, err_f1 = run_record(RECORD, "find", "tortoises", "--who", "owner", "--out", str(out2026))
    check("find --who owner matches owner message and reports count",
          rc_f1 == 0 and "tortoises" in out_f1 and "1 matches; 1 messages shown" in err_f1,
          (rc_f1, out_f1, err_f1))
    rc_f2, out_f2, err_f2 = run_record(RECORD, "find", "tortoises", "--who", "agents", "--out", str(out2026))
    check("find --who agents does not match stripped reply_to quote of owner's word",
          rc_f2 == 0 and out_f2.strip() == "" and "0 matches; 0 messages shown" in err_f2,
          (rc_f2, out_f2, err_f2))
    rc_f3, out_f3, err_f3 = run_record(RECORD, "find", "reflection", "--who", "agents", "--out", str(out2026))
    check("find --who agents matches bulletin wake message",
          rc_f3 == 0 and "Morning reflection note" in out_f3 and "m4" in out_f3,
          (rc_f3, out_f3, err_f3))
    rc_bad, _, err_bad = run_record(RECORD, "find", "[invalid", "--out", str(out2026))
    check("find exits non-zero on invalid regex",
          rc_bad != 0 and "bad pattern" in err_bad, (rc_bad, err_bad))

    print(f"\n{'OK' if FAILURES == 0 else f'{FAILURES} FAILED'}")
    return 0 if FAILURES == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
