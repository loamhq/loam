#!/usr/bin/env python3
"""Tests for app-icon shortcuts: manifest validation, when-gating, tier priority,
host persistence (loam_shortcuts), icon asset serving, and settings catalog.

Run: python3 tests/test_shortcuts.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import loam_appearance  # noqa: E402
import loam_contributions as c  # noqa: E402
import loam_plugins as lp  # noqa: E402
import loam_settings  # noqa: E402
import loam_shortcuts as ls  # noqa: E402

results: list[bool] = []


def check(label: str, ok: bool, detail="") -> None:
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {label:68}  | {str(detail)[:200]}")


# -- 1. web.shortcut validation: optional icon and when -----------------------

valid_contrib = c.contributes_of(
    {
        "settings.entry": [
            {"key": "actions", "label": "Actions", "choices": ["both", "new-note", "daily-note"], "default": "both"},
        ],
        "web.shortcut": [
            {
                "id": "new-note",
                "name": "New note",
                "short_name": "New note",
                "description": "Create a note",
                "icon": "assets/shortcut-new-note.svg",
                "when": {"setting": "actions", "in": ["both", "new-note"]},
            },
            {
                "id": "daily-note",
                "name": "Add to daily",
                "icon": "assets/daily.png",
                "when": {"setting": "actions", "in": ["both", "daily-note"]},
            },
        ],
    },
    None,
    [],
    plugin_id="quick-actions",
)
sc = valid_contrib["web.shortcut"]
check("web.shortcut keeps validated icon and when fields",
      sc[0].get("icon") == "assets/shortcut-new-note.svg"
      and sc[0].get("when") == {"setting": "actions", "in": ["both", "new-note"]}
      and sc[1].get("icon") == "assets/daily.png",
      sc)

for bad_icon in ("", "/etc/passwd", "../evil.svg", "assets/icon.ico", "assets/icon.txt", 123):
    try:
        c.contributes_of({"web.shortcut": [{"id": "go", "name": "Go", "icon": bad_icon}]}, None, [], plugin_id="demo")
        check(f"web.shortcut rejects bad icon {bad_icon!r}", False, "accepted")
    except c.ContributionError as exc:
        check(f"web.shortcut rejects bad icon {bad_icon!r}", True, exc)

for bad_when in ({"setting": "BAD", "in": ["a"]}, {"setting": "ok", "in": []}, "both"):
    try:
        c.contributes_of({"web.shortcut": [{"id": "go", "name": "Go", "when": bad_when}]}, None, [], plugin_id="demo")
        check(f"web.shortcut rejects bad when {bad_when!r}", False, "accepted")
    except c.ContributionError as exc:
        check(f"web.shortcut rejects bad when {bad_when!r}", True, exc)

# active_shortcuts() respects `when` against both explicit values and defaults.
fake_qa = {"id": "quick-actions", "contributes": valid_contrib}
check("active_shortcuts defaults to manifest default ('both')",
      [e["id"] for e in c.active_shortcuts(fake_qa, {})] == ["new-note", "daily-note"],
      c.active_shortcuts(fake_qa, {}))
check("active_shortcuts filters when actions='new-note'",
      [e["id"] for e in c.active_shortcuts(fake_qa, {"actions": "new-note"})] == ["new-note"])
check("active_shortcuts filters when actions='daily-note'",
      [e["id"] for e in c.active_shortcuts(fake_qa, {"actions": "daily-note"})] == ["daily-note"])

# -- 2. Shipped quick-actions & listed dictation manifests & icon serving -----

qa_folder = ROOT / "plugins" / "quick-actions"
qa_fm, _ = lp.parse_frontmatter((qa_folder / "PLUGIN.md").read_text(encoding="utf-8"))
qa_man, qa_warns = lp.manifest_of(qa_fm, "quick-actions", folder=qa_folder)
check("shipped quick-actions manifest parses cleanly with 2 shortcuts",
      qa_warns == []
      and [e["id"] for e in qa_man["contributes"]["web.shortcut"]] == ["new-note", "daily-note"],
      (qa_warns, qa_man["contributes"].get("web.shortcut")))

dict_folder = ROOT / "plugins" / "_listed" / "dictation"
dict_fm, _ = lp.parse_frontmatter((dict_folder / "PLUGIN.md").read_text(encoding="utf-8"))
dict_man, dict_warns = lp.manifest_of(dict_fm, "dictation", folder=dict_folder)
dict_ver = tuple(int(p) for p in dict_man["version"].split(".")[:3]) if lp.VERSION.fullmatch(dict_man["version"]) else ()
check("listed dictation (1.4.0+) manifest parses cleanly with talk shortcut",
      dict_ver >= (1, 4, 0) and dict_warns == []
      and [e["id"] for e in dict_man["contributes"]["web.shortcut"]] == ["talk"]
      and dict_man["contributes"]["web.shortcut"][0].get("icon") == "assets/shortcut-talk.svg",
      (dict_man["version"], dict_warns, dict_man["contributes"].get("web.shortcut")))

with tempfile.TemporaryDirectory() as tmp:
    t = Path(tmp)
    old_plugins = os.environ.get("LOAM_PLUGINS_DIR")
    os.environ["LOAM_PLUGINS_DIR"] = str(t)
    old_shipped_roots = lp.shipped_roots
    lp.shipped_roots = lambda: [ROOT / "app" / "public" / "themes", ROOT / "app" / "public" / "plugins", ROOT / "plugins"]
    try:
        lp.set_on("quick-actions", True)
        svg_path, svg_ct = lp.file_for("quick-actions", ["assets", "shortcut-new-note.svg"])
        check("file_for serves quick-actions declared shortcut icon",
              svg_path.is_file() and svg_path.name == "shortcut-new-note.svg" and "svg" in svg_ct, (svg_path, svg_ct))
        daily_path, _ = lp.file_for("quick-actions", ["assets", "shortcut-daily-note.svg"])
        check("file_for serves quick-actions daily shortcut icon",
              daily_path.is_file() and daily_path.name == "shortcut-daily-note.svg", daily_path)
        try:
            lp.file_for("quick-actions", ["secret.txt"])
            check("file_for refuses undeclared plugin files", False, "served secret.txt")
        except lp.PluginError:
            check("file_for refuses undeclared plugin files", True)

        # Also verify a shortcut icon outside assets/ (e.g. icons/shortcut.svg) is served via cover.
        custom = t / "custom-sc"
        (custom / "icons").mkdir(parents=True)
        (custom / "icons" / "go.svg").write_text("<svg/>", encoding="utf-8")
        (custom / "PLUGIN.md").write_text(
            "---\nid: custom-sc\nname: Custom\nversion: 0.1.0\napi: 0\nkind: [extension]\n"
            "touches: {record: none, memory: none, server: false}\n"
            "contributes:\n  web.shortcut:\n    - id: go\n      name: Go\n      icon: icons/go.svg\n---\n",
            encoding="utf-8",
        )
        lp.set_on("custom-sc", True)
        custom_path, custom_ct = lp.file_for("custom-sc", ["icons", "go.svg"])
        check("file_for serves declared shortcut icon outside assets/",
              custom_path.is_file() and "svg" in custom_ct, (custom_path, custom_ct))

        # Verify active_shortcuts on the listing row reacts to setting changes.
        c.set_setting("quick-actions", "actions", "daily-note")
        row = next(r for r in lp.listing()["plugins"] if r["id"] == "quick-actions")
        check("listing() attaches active_shortcuts filtered by setting",
              [e["id"] for e in row.get("active_shortcuts", [])] == ["daily-note"],
              row.get("active_shortcuts"))
    finally:
        lp.shipped_roots = old_shipped_roots
        if old_plugins is None:
            os.environ.pop("LOAM_PLUGINS_DIR", None)
        else:
            os.environ["LOAM_PLUGINS_DIR"] = old_plugins

# -- 3. loam_shortcuts tier priority, customization, limits, reset ------------

SAMPLE_PLUGINS = [
    {
        "id": "reader-app", "name": "Reader", "layer": "yours", "kind": ["app"],
        "effective": True, "on": True, "broken": None, "has": {"server": True, "page": False, "page_main": False},
        "contributes": {"web.shortcut": [{"id": "resume", "name": "Continue reading", "icon": "assets/icon.svg"}]},
    },
    {
        "id": "quick-actions", "name": "Files quick actions", "layer": "shipped", "kind": ["extension"],
        "effective": True, "on": True, "broken": None, "has": {"server": False, "page": False, "page_main": False},
        "contributes": {"web.shortcut": [
            {"id": "new-note", "name": "New note", "short_name": "New note", "description": "Create a new note", "icon": "assets/shortcut-new-note.svg"},
            {"id": "daily-note", "name": "Add to daily", "short_name": "Daily note", "description": "Open today’s daily note", "icon": "assets/shortcut-daily-note.svg"},
        ]},
    },
    {
        "id": "dictation", "name": "Dictation", "layer": "installed", "kind": ["extension"],
        "effective": True, "on": True, "broken": None, "has": {"server": True, "page": True, "page_main": True},
        "contributes": {"web.shortcut": [{"id": "talk", "name": "Talk", "short_name": "Talk", "description": "Start dictating", "icon": "assets/shortcut-talk.svg"}]},
    },
    {
        "id": "quick-inbox", "name": "Quick inbox", "layer": "yours", "kind": ["extension"],
        "effective": True, "on": True, "broken": None, "has": {"server": True, "page": True, "page_main": True},
        "contributes": {"web.shortcut": [{"id": "capture", "name": "Quick capture"}]},
    },
    {
        "id": "off-plugin", "name": "Off plugin", "layer": "yours", "kind": ["extension"],
        "effective": True, "on": False, "broken": None,
        "contributes": {"web.shortcut": [{"id": "hidden", "name": "Hidden"}]},
    },
]

with tempfile.TemporaryDirectory() as tmp:
    old_path_fn = ls.path
    ls.path = lambda: Path(tmp) / "shortcuts.json"
    try:
        st = ls.read(SAMPLE_PLUGINS)
        check("default order is core -> shipped -> extensions (alpha) -> app plugins",
              [s["key"] for s in st["shortcuts"]] == [
                  "loam.new-thread",
                  "quick-actions.new-note",
                  "quick-actions.daily-note",
                  "dictation.talk",
                  "quick-inbox.capture",
                  "reader-app.resume",
              ],
              [s["key"] for s in st["shortcuts"]])
        check("default active caps at PHONE_LIMIT (4) and excludes off plugins",
              st["customized"] is False
              and st["enabled"] is None
              and st["active"] == ["loam.new-thread", "quick-actions.new-note", "quick-actions.daily-note", "dictation.talk"]
              and [s["rank"] for s in st["shortcuts"]] == [1, 2, 3, 4, None, None],
              (st["active"], [s["rank"] for s in st["shortcuts"]]))
        reader = next(s for s in st["shortcuts"] if s["key"] == "reader-app.resume")
        check("installable app shortcut defaults to /x/<id>/?shortcut=<id>.<sid> and marks is_app",
              reader["url"] == "/x/reader-app/?shortcut=reader-app.resume" and reader["is_app"] is True,
              reader)

        # Fewer than 4 non-app shortcuts: app plugin fills remaining default slots.
        few = [SAMPLE_PLUGINS[0], SAMPLE_PLUGINS[2]]
        st_few = ls.read(few)
        check("app plugin fills free default slots when under 4",
              st_few["active"] == ["loam.new-thread", "dictation.talk", "reader-app.resume"],
              st_few["active"])

        # Reordering & enabling >4 (up to 10 for desktop).
        reordered = ls.update(
            {"enabled": ["dictation.talk", "loam.new-thread", "reader-app.resume", "quick-actions.new-note", "quick-inbox.capture"]},
            SAMPLE_PLUGINS,
        )
        check("update persists custom order and enables >4 shortcuts",
              reordered["customized"] is True
              and reordered["active"] == [
                  "dictation.talk", "loam.new-thread", "reader-app.resume",
                  "quick-actions.new-note", "quick-inbox.capture",
              ]
              and (Path(tmp) / "shortcuts.json").is_file(),
              reordered["active"])

        # Turning a plugin off hides it from active while keeping its saved slot.
        without_dictation = [p for p in SAMPLE_PLUGINS if p["id"] != "dictation"]
        st_no_dict = ls.read(without_dictation)
        check("disabling a plugin drops its shortcut from active but preserves enabled list",
              "dictation.talk" not in st_no_dict["active"]
              and "dictation.talk" in (st_no_dict["enabled"] or []),
              (st_no_dict["active"], st_no_dict["enabled"]))
        st_back = ls.read(SAMPLE_PLUGINS)
        check("re-enabling that plugin restores its saved rank",
              st_back["active"][0] == "dictation.talk", st_back["active"])

        # Clearing all shortcuts (`[]`) is valid.
        cleared = ls.update({"enabled": []}, SAMPLE_PLUGINS)
        check("update accepts empty list to disable all shortcuts",
              cleared["customized"] is True and cleared["active"] == [], cleared)

        # Reset (`null`) removes shortcuts.json and returns to automatic defaults.
        reset = ls.update({"enabled": None}, SAMPLE_PLUGINS)
        check("update(enabled=None) removes shortcuts.json and restores defaults",
              reset["customized"] is False and reset["enabled"] is None
              and not (Path(tmp) / "shortcuts.json").exists()
              and len(reset["active"]) == 4,
              reset["active"])

        # Validation errors.
        for bad_patch, label in (
            ({"other": []}, "unknown key"),
            ({"enabled": "loam.new-thread"}, "non-list enabled"),
            ({"enabled": ["BAD.KEY"]}, "invalid shortcut key"),
            ({"enabled": [f"a.s{i}" for i in range(11)]}, "over desktop limit of 10"),
        ):
            try:
                ls.update(bad_patch, SAMPLE_PLUGINS)
                check(f"update rejects {label}", False, "accepted")
            except ValueError as exc:
                check(f"update rejects {label}", True, exc)
    finally:
        ls.path = old_path_fn

# -- 4. Settings catalog registration ----------------------------------------

check("shortcuts.enabled registered in loam_settings.BY_KEY",
      "shortcuts.enabled" in loam_settings.BY_KEY
      and loam_settings.PAGE_RELAY.get("rest === '/settings/shortcuts'") == ["shortcuts.enabled"],
      loam_settings.BY_KEY.get("shortcuts.enabled"))

failed = results.count(False)
print(f"\n{len(results) - failed}/{len(results)} passed")
sys.exit(1 if failed else 0)
