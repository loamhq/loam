#!/usr/bin/env python3
"""Tests for Settings › What's new release parsing, fallback, images, and banner state."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AGENTS / "lib"))

TMP = Path(tempfile.mkdtemp(prefix="loam-whats-new-"))
os.environ["LOAM_UPDATE_STATE"] = str(TMP / "update-state")

import loam_release_notes as rn  # noqa: E402
import loam_update as lu  # noqa: E402

fails: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    if ok:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name}: {detail}")
        fails.append(name)


def reset_state() -> None:
    state_dir = Path(os.environ["LOAM_UPDATE_STATE"])
    if state_dir.exists():
        for p in sorted(state_dir.rglob("*"), reverse=True):
            if p.is_file() or p.is_symlink():
                p.unlink()
            elif p.is_dir():
                p.rmdir()
    lu.STATE = state_dir


def make_repo(versions: dict[str, str], current: str) -> Path:
    repo = Path(tempfile.mkdtemp(dir=TMP, prefix="repo-"))
    (repo / "manifest.json").write_text(
        json.dumps({"name": "loam", "version": current, "license": "AGPL-3.0-only"}),
        encoding="utf-8",
    )
    rel = repo / "docs" / "releases"
    rel.mkdir(parents=True)
    for ver, body in versions.items():
        (rel / f"{ver}.md").write_text(body, encoding="utf-8")
    return repo


# 1. Parse real 0.2.51.md For your agent section (kept intact for agents & GitHub)
raw_51 = (AGENTS / "docs" / "releases" / "0.2.51.md").read_text(encoding="utf-8")
parsed_51 = rn.parse_notes(raw_51)
check("0.2.51 For your agent parses 2 major, 5 small, 1 behind-the-scenes",
      len(parsed_51["major"]) == 2 and len(parsed_51["small"]) == 5 and len(parsed_51["behind_the_scenes"]) == 1,
      parsed_51)

# 2. Parse real 0.2.51.md In the app section
app_51 = rn.parse_app_notes(raw_51, images_dir=AGENTS / "docs" / "releases" / "images")
check("0.2.51 In the app parses 2 major and 5 small items",
      app_51 is not None and len(app_51["major"]) == 2 and len(app_51["small"]) == 5,
      app_51)
check("0.2.51 major items include title, summary, where, image, show_me, and ask",
      app_51 is not None
      and app_51["major"][0]["title"] == "Interactive cards right in chat"
      and app_51["major"][0]["image"] == "0.2.51-cards.png"
      and app_51["major"][0]["show_me"] is None
      and bool(app_51["major"][0]["ask"])
      and app_51["major"][1]["title"] == "Choose how hard an agent thinks"
      and app_51["major"][1]["image"] == "0.2.51-thinking.png"
      and app_51["major"][1]["show_me"] == "chat:new",
      app_51["major"] if app_51 else None)

# 2b. Parse real 0.2.52.md In the app section (working messages has Ask only, no dead-end Show me)
raw_52 = (AGENTS / "docs" / "releases" / "0.2.52.md").read_text(encoding="utf-8")
app_52 = rn.parse_app_notes(raw_52, images_dir=AGENTS / "docs" / "releases" / "images")
check("0.2.52 In the app parses 2 major and 5 small items without chat:new dead end",
      app_52 is not None
      and len(app_52["major"]) == 2
      and len(app_52["small"]) == 5
      and app_52["major"][0]["show_me"] is None
      and bool(app_52["major"][0]["ask"])
      and app_52["major"][1]["title"] == "See everything an agent says while it works"
      and app_52["major"][1]["show_me"] is None
      and bool(app_52["major"][1]["ask"]),
      app_52["major"] if app_52 else None)

# 3. Every release from 0.2.45 through 0.2.52 has a valid In the app section, images, and show_me targets
EXPECTED_SHOW_ME = {
    "0.2.45": ["settings:connections", "files"],
    "0.2.46": ["settings:notifications"],
    "0.2.47": ["settings:account", "settings:notifications", None],
    "0.2.48": ["files"],
    "0.2.49": [],
    "0.2.50": [],
    "0.2.51": [None, "chat:new"],
    "0.2.52": [None, None],
}
for ver in ("0.2.45", "0.2.46", "0.2.47", "0.2.48", "0.2.49", "0.2.50", "0.2.51", "0.2.52"):
    text_v = (AGENTS / "docs" / "releases" / f"{ver}.md").read_text(encoding="utf-8")
    parsed_v = rn.parse_app_notes(text_v, images_dir=AGENTS / "docs" / "releases" / "images")
    check(f"{ver} has a valid In the app section", parsed_v is not None, ver)
    if parsed_v:
        got_show_me = [item.get("show_me") for item in parsed_v["major"]]
        check(f"{ver} show_me targets match audited destinations",
              got_show_me == EXPECTED_SHOW_ME[ver],
              {"got": got_show_me, "expected": EXPECTED_SHOW_ME[ver]})
        for item in parsed_v["major"]:
            if item.get("image"):
                resolved = rn.resolve_image(AGENTS, item["image"])
                check(f"{ver} image {item['image']} resolves on disk",
                      resolved is not None and resolved[1] == "image/png", resolved)

# 3b. show_me validation accepts supported targets (including files:vault) and drops invalid ones
sample_targets = """# Loam 9.9.9

## In the app

### Major

#### Files vault target
Direct vault folder.
- **Show me:** files:vault

#### Files spaces target
Agent files root.
- **Show me:** files:spaces

#### Bad files target
Should drop traversal target.
- **Show me:** files:../etc

#### Bad scheme target
Should drop javascript target.
- **Show me:** javascript:alert(1)
"""
parsed_targets = rn.parse_app_notes(sample_targets)
check("parse_app_notes accepts files:vault / files:spaces and rejects invalid show_me targets",
      parsed_targets is not None
      and [m["show_me"] for m in parsed_targets["major"]] == ["files:vault", "files:spaces", None, None],
      parsed_targets)

# 3c. HTML-comment metadata parses in-app and is hidden/stripped from public GitHub copy
sample_comment_meta = """# Loam 9.9.10

## In the app

### Major

#### Hidden app metadata
Plain sentence for people.
<!-- editorial note ignored by parser -->
- **Where:** Settings › Agents
<!-- Image: 0.2.51-cards.png -->
<!-- Show me: settings:agents -->
<!-- Ask: What changed on agent profiles? -->

#### Legacy bullet metadata
Another plain sentence.
- **Where:** Settings › Plugins
- **Show me:** settings:plugins
- **Ask:** How do plugins work?

### Small

- **Small fix** — Short line.

## For your agent

- **Major · Everyone.** Full details for the agent.
"""
parsed_cm = rn.parse_app_notes(sample_comment_meta, images_dir=AGENTS / "docs" / "releases" / "images")
check("parse_app_notes reads Image, Show me, and Ask from HTML comments and ignores other comments",
      parsed_cm is not None
      and len(parsed_cm["major"]) == 2
      and parsed_cm["major"][0]["summary"] == "Plain sentence for people."
      and parsed_cm["major"][0]["where"] == "Settings › Agents"
      and parsed_cm["major"][0]["image"] == "0.2.51-cards.png"
      and parsed_cm["major"][0]["show_me"] == "settings:agents"
      and parsed_cm["major"][0]["ask"] == "What changed on agent profiles?"
      and parsed_cm["major"][1]["show_me"] == "settings:plugins"
      and parsed_cm["major"][1]["ask"] == "How do plugins work?",
      parsed_cm)

pub_cm = rn.public_release_body(sample_comment_meta)
check("public_release_body strips Show me, Ask, and Image (comment and bullet) while keeping Where and prose",
      "Show me" not in pub_cm
      and "settings:agents" not in pub_cm
      and "settings:plugins" not in pub_cm
      and "Ask:" not in pub_cm
      and "0.2.51-cards.png" not in pub_cm
      and "- **Where:** Settings › Agents" in pub_cm
      and "- **Where:** Settings › Plugins" in pub_cm
      and "Plain sentence for people." in pub_cm
      and "- **Small fix** — Short line." in pub_cm
      and "## For your agent" in pub_cm
      and "Full details for the agent." in pub_cm
      and "\n\n\n" not in pub_cm,
      pub_cm)

sample_no_meta = "# Loam 9.9.11\n\n## In the app\n\n### Small\n\n- **Quiet fix** — Short line.\n"
check("public_release_body returns notes without app-only metadata unchanged",
      rn.public_release_body(sample_no_meta) == sample_no_meta,
      rn.public_release_body(sample_no_meta))

# 4. resolve_image blocks path traversal and unsupported file types
check("resolve_image rejects traversal and non-images",
      rn.resolve_image(AGENTS, "../0.2.51.md") is None
      and rn.resolve_image(AGENTS, "sub/0.2.51-cards.png") is None
      and rn.resolve_image(AGENTS, "bad.svg") is None
      and rn.resolve_image(AGENTS, "missing.png") is None,
      True)

# 5. Parse wrapped multi-line bullet from real 0.2.30.md (older release without In the app)
raw_30 = (AGENTS / "docs" / "releases" / "0.2.30.md").read_text(encoding="utf-8")
parsed_30 = rn.parse_notes(raw_30)
check("0.2.30 joins wrapped lines cleanly",
      len(parsed_30["small"]) == 1
      and parsed_30["small"][0]["audience"] == "People setting up Connections"
      and "API keys keeps only OpenAI" in parsed_30["small"][0]["text"],
      parsed_30)

# 6. Build feed on real repo at 0.2.51
feed_51 = rn.build_feed(AGENTS, "0.2.51")
releases_51 = feed_51["releases"]
check("feed starts with 0.2.51 as latest with app notes",
      len(releases_51) == 5 and releases_51[0]["version"] == "0.2.51"
      and releases_51[0]["latest"] is True and releases_51[0]["has_app_notes"] is True,
      [(r["version"], r.get("has_app_notes")) for r in releases_51])
check("earlier 4 releases are major-only (0.2.48..0.2.45) with app notes",
      [r["version"] for r in releases_51[1:]] == ["0.2.48", "0.2.47", "0.2.46", "0.2.45"]
      and all(r["latest"] is False and r["has_app_notes"] is True and len(r["major"]) > 0 and r["small"] == []
              for r in releases_51[1:]),
      [(r["version"], len(r["major"]), len(r["small"])) for r in releases_51[1:]])
check("every release has a tagged GitHub Full notes link",
      all(r["url"] == f"https://github.com/loamhq/loam/blob/{r['version']}/docs/releases/{r['version']}.md"
          for r in releases_51),
      [r["url"] for r in releases_51])
check("real repo tags populate release dates offline",
      releases_51[0]["date"] == "2026-12-05", releases_51[0]["date"])

# 7. Fallback for releases WITHOUT ## In the app (e.g. 0.2.44)
feed_44 = rn.build_feed(AGENTS, "0.2.44")
rel_44 = feed_44["releases"][0]
check("release without In the app falls back to title-only with Full notes",
      rel_44["version"] == "0.2.44"
      and rel_44["has_app_notes"] is False
      and len(rel_44["major"]) == 1
      and bool(rel_44["major"][0]["title"])
      and rel_44["major"][0]["summary"] is None
      and rel_44["major"][0]["image"] is None
      and rel_44["major"][0]["show_me"] is None
      and rel_44["major"][0]["ask"] is None
      and rel_44["url"].endswith("/0.2.44/docs/releases/0.2.44.md"),
      rel_44)

# 8. requirement() enforces both ## For your agent and ## In the app
git_repo = Path(tempfile.mkdtemp(dir=TMP, prefix="git-req-"))
subprocess.run(["git", "init", "-q", str(git_repo)], check=True)
(git_repo / "docs" / "releases").mkdir(parents=True)
(git_repo / "docs" / "releases" / "1.0.0.md").write_text(
    "# Loam 1.0.0\n\n## For your agent\n\n- **Small · Everyone.** Something.\n",
    encoding="utf-8",
)
subprocess.run(["git", "-C", str(git_repo), "add", "-A"], check=True)
subprocess.run(["git", "-C", str(git_repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "no app"], check=True)
sha_no_app = subprocess.run(["git", "-C", str(git_repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
err_no_app = rn.requirement(git_repo, sha_no_app, "1.0.0")
check("requirement refuses release missing ## In the app",
      err_no_app is not None and "## In the app" in err_no_app, err_no_app)

(git_repo / "docs" / "releases" / "1.0.0.md").write_text(
    "# Loam 1.0.0\n\n## For your agent\n\n- **Small · Everyone.** Something.\n\n"
    "## In the app\n\n### Small\n\n- **Something** — Short line.\n",
    encoding="utf-8",
)
subprocess.run(["git", "-C", str(git_repo), "add", "-A"], check=True)
subprocess.run(["git", "-C", str(git_repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "with app"], check=True)
sha_with_app = subprocess.run(["git", "-C", str(git_repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
check("requirement passes when both sections are present",
      rn.requirement(git_repo, sha_with_app, "1.0.0") is None,
      rn.requirement(git_repo, sha_with_app, "1.0.0"))

# 9. Banner state machine
SAMPLE_NOTES = {
    "0.2.51": "# Loam 0.2.51\n\n## For your agent\n\n- **Major · Everyone.** First major.\n",
    "0.2.52": "# Loam 0.2.52\n\n## For your agent\n\n- **Major · Everyone.** Second major.\n- **Small · Everyone.** Small polish.\n",
    "0.2.54": "# Loam 0.2.54\n\n## For your agent\n\n- **Major · Everyone.** Fourth major.\n",
}

reset_state()
repo = make_repo(SAMPLE_NOTES, "0.2.51")
s0 = lu.whats_new_state(root=repo)
check("fresh install initializes seen_version and hides banner",
      s0["current_version"] == "0.2.51" and s0["seen_version"] == "0.2.51" and s0["banner"] is None,
      s0)

(repo / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.52"}), encoding="utf-8")
s1 = lu.whats_new_state(root=repo)
check("manual move to 0.2.52 shows banner once",
      s1["banner"] is not None and s1["banner"]["version"] == "0.2.52"
      and s1["banner"]["from_version"] == "0.2.51" and s1["banner"]["automatic"] is False,
      s1["banner"])

(repo / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.54"}), encoding="utf-8")
s2 = lu.whats_new_state(root=repo)
check("multiple updates before looking show one banner for newest",
      s2["banner"] is not None and s2["banner"]["version"] == "0.2.54", s2["banner"])

s3 = lu.mark_whats_new_seen("0.2.54", reason="opened", root=repo)
check("opening What's new hides banner and persists seen_version",
      s3["banner"] is None and s3["seen_version"] == "0.2.54", s3)
s3_again = lu.whats_new_state(root=repo)
check("second device sees banner gone",
      s3_again["banner"] is None and s3_again["seen_version"] == "0.2.54", s3_again)

s_stale = lu.mark_whats_new_seen("0.2.52", reason="dismissed", root=repo)
check("older version never regresses seen_version",
      s_stale["seen_version"] == "0.2.54" and s_stale["banner"] is None, s_stale)

(repo / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.51"}), encoding="utf-8")
s_rb = lu.whats_new_state(root=repo)
check("rollback to older version keeps banner hidden", s_rb["banner"] is None, s_rb)

reset_state()
repo2 = make_repo(SAMPLE_NOTES, "0.2.52")
lu.write_json("last.json", {
    "from_version": "0.2.51",
    "to_version": "0.2.52",
    "at": "2026-12-05T12:00:00Z",
    "automatic": True,
})
s_auto = lu.whats_new_state(root=repo2)
check("automatic update with last.json shows banner on first read",
      s_auto["banner"] is not None and s_auto["banner"]["version"] == "0.2.52"
      and s_auto["banner"]["automatic"] is True and s_auto["banner"]["from_version"] == "0.2.51",
      s_auto)

s_dis = lu.mark_whats_new_seen(reason="dismissed", root=repo2)
notices_dir = Path(os.environ["LOAM_UPDATE_STATE"]) / "notices"
check("dismissing hides banner and creates no notices or pushes",
      s_dis["banner"] is None and s_dis["seen_version"] == "0.2.52"
      and (not notices_dir.exists() or not list(notices_dir.glob("*.json"))),
      s_dis)

# 10. Mid-apply race on first upgrade (0.2.51 -> 0.2.52): broker restarted before last.json lands
reset_state()
repo3 = make_repo(SAMPLE_NOTES, "0.2.52")
lu.write_json("last.json", {
    "from_version": "0.2.50",
    "to_version": "0.2.51",
    "at": "2026-12-05T12:00:00Z",
    "automatic": True,
})
lu.write_json("pending.json", {
    "from_version": "0.2.51",
    "to_version": "0.2.52",
})
s_inflight = lu.whats_new_state(root=repo3)
check("mid-apply read with pending.json does not falsely mark 0.2.52 seen",
      s_inflight["seen_version"] == "0.2.51"
      and s_inflight["banner"] is not None
      and s_inflight["banner"]["version"] == "0.2.52"
      and s_inflight["banner"]["from_version"] == "0.2.51",
      s_inflight)

lu.write_json("last.json", {
    "from_version": "0.2.51",
    "to_version": "0.2.52",
    "at": "2026-12-06T12:00:00Z",
    "automatic": True,
})
(Path(os.environ["LOAM_UPDATE_STATE"]) / "pending.json").unlink(missing_ok=True)
s_landed = lu.whats_new_state(root=repo3)
check("banner stays visible with automatic metadata once last.json lands",
      s_landed["banner"] is not None
      and s_landed["banner"]["version"] == "0.2.52"
      and s_landed["banner"]["from_version"] == "0.2.51"
      and s_landed["banner"]["automatic"] is True,
      s_landed)

(repo3 / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.51"}), encoding="utf-8")
s_inflight_rb = lu.whats_new_state(root=repo3)
check("rollback after mid-apply read shows no false banner on 0.2.51",
      s_inflight_rb["banner"] is None and s_inflight_rb["seen_version"] == "0.2.51",
      s_inflight_rb)

if fails:
    sys.exit(f"{len(fails)} failed: {', '.join(fails)}")
print("all passed")
