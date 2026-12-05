#!/usr/bin/env python3
"""Tests for Settings › What's new release parsing and synced updated-banner state."""

from __future__ import annotations

import json
import os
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


# 1. Parse real 0.2.51.md from this repo
raw_51 = (AGENTS / "docs" / "releases" / "0.2.51.md").read_text(encoding="utf-8")
parsed_51 = rn.parse_notes(raw_51)
check("0.2.51 parses 2 major items", len(parsed_51["major"]) == 2, len(parsed_51["major"]))
check("0.2.51 parses 5 small items", len(parsed_51["small"]) == 5, len(parsed_51["small"]))
check("0.2.51 parses 1 behind-the-scenes item",
      len(parsed_51["behind_the_scenes"]) == 1, len(parsed_51["behind_the_scenes"]))
check("Everyone audience normalizes to None",
      all(item["audience"] is None for item in parsed_51["major"]), parsed_51["major"])
gemini_items = [item for item in parsed_51["small"] if item["audience"]]
check("specific audience label is preserved quietly",
      len(gemini_items) == 1 and "Gemini or OpenCode" in (gemini_items[0]["audience"] or ""),
      gemini_items)

# 2. Parse wrapped multi-line bullet from real 0.2.30.md
raw_30 = (AGENTS / "docs" / "releases" / "0.2.30.md").read_text(encoding="utf-8")
parsed_30 = rn.parse_notes(raw_30)
check("0.2.30 joins wrapped lines cleanly",
      len(parsed_30["small"]) == 1
      and parsed_30["small"][0]["audience"] == "People setting up Connections"
      and "API keys keeps only OpenAI" in parsed_30["small"][0]["text"],
      parsed_30)

# 3. Build feed on real repo at 0.2.51
feed_51 = rn.build_feed(AGENTS, "0.2.51")
releases_51 = feed_51["releases"]
check("feed starts with 0.2.51 as latest",
      len(releases_51) == 5 and releases_51[0]["version"] == "0.2.51" and releases_51[0]["latest"] is True,
      [r["version"] for r in releases_51])
check("latest release has Major and Small and no behind-the-scenes",
      len(releases_51[0]["major"]) == 2 and len(releases_51[0]["small"]) == 5
      and "behind_the_scenes" not in releases_51[0],
      releases_51[0].keys())
check("earlier 4 releases are major-only and skip 0.2.50/0.2.49 (no major items)",
      [r["version"] for r in releases_51[1:]] == ["0.2.48", "0.2.47", "0.2.46", "0.2.45"]
      and all(r["latest"] is False and len(r["major"]) > 0 and r["small"] == [] for r in releases_51[1:]),
      [(r["version"], len(r["major"]), len(r["small"])) for r in releases_51[1:]])
check("every release has a tagged GitHub Full notes link",
      all(r["url"] == f"https://github.com/loamhq/loam/blob/{r['version']}/docs/releases/{r['version']}.md"
          for r in releases_51),
      [r["url"] for r in releases_51])
check("real repo tags populate release dates offline",
      releases_51[0]["date"] == "2026-12-05", releases_51[0]["date"])

# 4. Feed respects current_version (does not leak newer release files)
feed_49 = rn.build_feed(AGENTS, "0.2.49")
check("feed at 0.2.49 puts 0.2.49 first with its Small items and omits 0.2.50/0.2.51",
      feed_49["releases"][0]["version"] == "0.2.49"
      and len(feed_49["releases"][0]["small"]) == 4
      and all(r["version"] not in ("0.2.50", "0.2.51") for r in feed_49["releases"]),
      [r["version"] for r in feed_49["releases"]])

# 5. Banner state machine
SAMPLE_NOTES = {
    "0.2.51": "# Loam 0.2.51\n\n## For your agent\n\n- **Major · Everyone.** First major.\n",
    "0.2.52": "# Loam 0.2.52\n\n## For your agent\n\n- **Major · Everyone.** Second major.\n- **Small · Everyone.** Small polish.\n",
    "0.2.54": "# Loam 0.2.54\n\n## For your agent\n\n- **Major · Everyone.** Fourth major.\n",
}

# 5a. Fresh install: no whats_new.json, no last.json -> baseline set, no false banner
reset_state()
repo = make_repo(SAMPLE_NOTES, "0.2.51")
s0 = lu.whats_new_state(root=repo)
check("fresh install initializes seen_version and hides banner",
      s0["current_version"] == "0.2.51" and s0["seen_version"] == "0.2.51" and s0["banner"] is None,
      s0)

# 5b. Manual update ("by hand") from 0.2.51 -> 0.2.52 (no last.json) -> banner shows
(repo / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.52"}), encoding="utf-8")
s1 = lu.whats_new_state(root=repo)
check("manual move to 0.2.52 shows banner once",
      s1["banner"] is not None and s1["banner"]["version"] == "0.2.52"
      and s1["banner"]["from_version"] == "0.2.51" and s1["banner"]["automatic"] is False,
      s1["banner"])

# 5c. Several updates arrive before owner looks (0.2.52 -> 0.2.54) -> one banner for newest
(repo / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.54"}), encoding="utf-8")
s2 = lu.whats_new_state(root=repo)
check("multiple updates before looking show one banner for newest",
      s2["banner"] is not None and s2["banner"]["version"] == "0.2.54", s2["banner"])

# 5d. Opening What's new marks 0.2.54 seen and hides banner across devices
s3 = lu.mark_whats_new_seen("0.2.54", reason="opened", root=repo)
check("opening What's new hides banner and persists seen_version",
      s3["banner"] is None and s3["seen_version"] == "0.2.54", s3)
s3_again = lu.whats_new_state(root=repo)
check("second device sees banner gone",
      s3_again["banner"] is None and s3_again["seen_version"] == "0.2.54", s3_again)

# 5e. Stale seen call with older version never regresses seen_version
s_stale = lu.mark_whats_new_seen("0.2.52", reason="dismissed", root=repo)
check("older version never regresses seen_version",
      s_stale["seen_version"] == "0.2.54" and s_stale["banner"] is None, s_stale)

# 5f. Rollback to 0.2.51 keeps banner hidden
(repo / "manifest.json").write_text(json.dumps({"name": "loam", "version": "0.2.51"}), encoding="utf-8")
s_rb = lu.whats_new_state(root=repo)
check("rollback to older version keeps banner hidden", s_rb["banner"] is None, s_rb)

# 5g. Upgrade via loam-update (automatic=True) on a box with no whats_new.json yet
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

# 5h. Dismiss with x hides banner and never creates update notices/pushes
s_dis = lu.mark_whats_new_seen(reason="dismissed", root=repo2)
notices_dir = Path(os.environ["LOAM_UPDATE_STATE"]) / "notices"
check("dismissing hides banner and creates no notices or pushes",
      s_dis["banner"] is None and s_dis["seen_version"] == "0.2.52"
      and (not notices_dir.exists() or not list(notices_dir.glob("*.json"))),
      s_dis)

if fails:
    sys.exit(f"{len(fails)} failed: {', '.join(fails)}")
print("all passed")
