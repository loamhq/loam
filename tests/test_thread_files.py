"""Exercise a contributed file across the thread lifecycle in a scratch installation."""

import sys
import tempfile
from pathlib import Path
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import loam_threads as threads
import loam_thread_files as files
import loam_contributions as contributions


class ThreadFileTest(TestCase):
    def test_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            from unittest.mock import patch
            with patch.multiple(threads, VAULT=root / "vault", STATE=root / "state",
                                AI_LABS=root / "people"), patch.object(threads, "roster", return_value=[]), \
                    patch.dict("os.environ", {"LOAM_PLUGINS_DIR": str(root / "plugins")}):
                self.exercise()

    def exercise(self):
        entries = contributions.contributes_of({"thread.file": [{"label": "checklist",
            "suffix": " — steps", "initial": "# {title}"}]}, None, [])
        install = [{"id": "checklists", "contributes": entries}]
        files.configure(install)
        a = threads.create(title="Trip", thread_id="t-first")
        b = threads.create(title="Trip", thread_id="t-second")
        inbox = threads.lc.vault_folder("inbox")
        legacy = f"{inbox}/checklists/Trip — steps.md"
        files.adopt("checklists", [(b["id"], b["title"], legacy), (a["id"], a["title"], legacy)])
        first = files.locations(a)["checklists"]["path"]
        second = files.locations(b)["checklists"]["path"]
        self.assertNotEqual(first, second)
        self.assertFalse(Path(first).exists())
        self.assertFalse(Path(second).exists())
        snapshot = files.document("checklists", a["id"])
        raw = b"# Trip\r\n- one\r\n"
        Path(first).write_bytes(raw)
        with self.assertRaises(threads.ThreadError) as fail:
            files.document("checklists", a["id"], {"base_revision": snapshot["revision"], "markdown": "older"})
        self.assertEqual(fail.exception.status, 409)
        snap = files.document("checklists", a["id"])
        before = Path(first).stat()
        files.document("checklists", a["id"], {**snap, "base_revision": snap["revision"]})
        self.assertEqual(Path(first).stat().st_mtime_ns, before.st_mtime_ns)
        with self.assertRaises(threads.ThreadError) as refused:
            threads.delete(a["id"], only_empty=True)
        self.assertEqual(refused.exception.status, 409)
        self.assertEqual(Path(first).read_bytes(), raw)
        meta = threads.update(a["id"], title="Holiday")
        moved = Path(files.locations(meta)["checklists"]["path"])
        self.assertFalse(Path(first).exists())
        self.assertEqual(moved.read_bytes(), raw)
        self.assertTrue(files._binding_file().is_file())
        self.assertIn(str(moved), threads.turn_prompt(meta, "tester", [], True))
        files.configure([])
        self.assertNotIn(str(moved), threads.turn_prompt(meta, "tester", [], True))
        self.assertTrue(moved.exists())
        with self.assertRaises(threads.ThreadError) as fail:
            files.document("checklists", a["id"])
        self.assertEqual(fail.exception.status, 404)
        files.configure(install)
        files.document("checklists", b["id"])
        threads.delete(a["id"])
        self.assertTrue(Path(second).exists())
        self.assertFalse(moved.exists())
        files.configure([])
        threads.delete(b["id"])
        files.configure(install)
        self.assertTrue(Path(second).is_file())
        self.assertNotIn(b["id"], files._bindings()["checklists"])
        self.assertEqual(list(files.existing_documents("checklists")), [])

    def test_legacy_boards_config_and_turn_prompt_resilience(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            from unittest.mock import patch
            with patch.multiple(threads, VAULT=root / "vault", STATE=root / "state",
                                AI_LABS=root / "people"), \
                    patch.object(threads, "roster", return_value=[]), \
                    patch.dict("os.environ", {"LOAM_PLUGINS_DIR": str(root / "plugins")}), \
                    patch.dict(threads.lc.VAULT_FOLDERS,
                               {"inbox": "00_INBOX", "boards": "00_INBOX/boards"}):
                entries = contributions.contributes_of({"thread.file": [{
                    "label": "board", "suffix": " — board", "initial": "# {title}"}]}, None, [])
                files.configure([{"id": "boards", "contributes": entries}])
                t = threads.create(title="Design", thread_id="t-design")
                # Migrated Boards/ path is accepted even if loam.toml still says 00_INBOX/boards.
                files._save_bindings({"boards": {
                    t["id"]: {"path": "Boards/Design — board.md", "title": "Design"},
                }})
                loc = files.locations(t)["boards"]["path"]
                self.assertTrue(loc.endswith("Boards/Design — board.md"), loc)
                self.assertIn(loc, threads.turn_prompt(t, "tester", [], True))
                # An out-of-bounds binding still fails document() with 409,
                # but never prevents turn_prompt() from starting a persona turn.
                files._save_bindings({"boards": {
                    t["id"]: {"path": "Outside/Design — board.md", "title": "Design"},
                }})
                with self.assertRaises(threads.ThreadError) as fail:
                    files.document("boards", t["id"])
                self.assertEqual(fail.exception.status, 409)
                prompt = threads.turn_prompt(t, "tester", [], True)
                self.assertIn('Loam thread "Design"', prompt)
                self.assertNotIn("Outside/Design", prompt)

    def test_conditional_when_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            from unittest.mock import patch
            plugins_dir = root / "plugins"
            boards_dir = plugins_dir / "boards"
            boards_dir.mkdir(parents=True)
            (boards_dir / "PLUGIN.md").write_text(
                "---\n"
                "id: boards\n"
                "name: Boards\n"
                "version: 0.3.1\n"
                "api: 0\n"
                "kind: [extension]\n"
                "places: [rail.action, thread.list.action, thread.header.action]\n"
                "touches: {record: write, memory: none, server: false}\n"
                "contributes:\n"
                "  settings.entry:\n"
                "    - key: thread_boards\n"
                "      label: Thread boards\n"
                "      choices: [\"on\", \"off\"]\n"
                "      default: \"on\"\n"
                "      control: switch\n"
                "    - key: chat_board\n"
                "      label: Chat board\n"
                "      choices: [\"on\", \"off\"]\n"
                "      default: \"on\"\n"
                "      control: switch\n"
                "  thread.file:\n"
                "    - label: board\n"
                "      suffix: \" — board\"\n"
                "      initial: \"# {title} — board\"\n"
                "      when:\n"
                "        setting: thread_boards\n"
                "        in: [\"on\"]\n"
                "---\n",
                encoding="utf-8",
            )
            with patch.multiple(threads, VAULT=root / "vault", STATE=root / "state",
                                AI_LABS=root / "people"), \
                    patch.object(threads, "roster", return_value=[]), \
                    patch.dict("os.environ", {"LOAM_PLUGINS_DIR": str(plugins_dir)}):
                import loam_plugins as lp
                lp.set_on("boards", True)
                files.configure(contributions.active())

                t1 = threads.create(title="Alpha", thread_id="t-alpha")
                t2 = threads.create(title="Beta", thread_id="t-beta")
                t3 = threads.create(title="Gamma", thread_id="t-gamma")

                # With thread_boards on (default), prompt includes board path and API works.
                loc1 = files.locations(t1)["boards"]["path"]
                self.assertIn(f"The board is {loc1}.", threads.turn_prompt(t1, "tester", [], True))
                snap1 = files.document("boards", t1["id"])
                saved1 = "# Alpha — board\n\n- keep me\n"
                files.document("boards", t1["id"], {
                    "base_revision": snap1["revision"],
                    "markdown": saved1,
                })
                snap2 = files.document("boards", t2["id"])
                saved2 = "# Beta — board\n\n- beta note\n"
                files.document("boards", t2["id"], {
                    "base_revision": snap2["revision"],
                    "markdown": saved2,
                })
                path1 = Path(loc1)
                path2 = Path(files.locations(t2)["boards"]["path"])
                self.assertEqual(path1.read_text("utf-8"), saved1)
                self.assertEqual(sorted(tid for tid, _ in files.existing_documents("boards")),
                                 ["t-alpha", "t-beta"])

                # Turn thread_boards off: prompt omits board, API returns 404 without creating,
                # existing_documents yields nothing without raising, and files stay untouched.
                res_off = contributions.set_setting("boards", "thread_boards", "off")
                self.assertEqual(res_off["value"], "off")
                self.assertTrue(res_off.get("thread_files"))
                self.assertEqual(files.locations(t1), {})
                prompt_off = threads.turn_prompt(t1, "tester", [], True)
                self.assertNotIn("The board is", prompt_off)
                self.assertNotIn(loc1, prompt_off)
                with self.assertRaises(threads.ThreadError) as fail_get:
                    files.document("boards", t1["id"])
                self.assertEqual(fail_get.exception.status, 404)
                with self.assertRaises(threads.ThreadError) as fail_new:
                    files.document("boards", t3["id"])
                self.assertEqual(fail_new.exception.status, 404)
                self.assertFalse((threads.VAULT / "Boards" / "Gamma — board.md").exists())
                self.assertEqual(list(files.existing_documents("boards")), [])

                # Renaming or deleting a thread while thread_boards is off leaves existing
                # board files untouched on disk.
                t1_renamed = threads.update(t1["id"], title="Alpha Renamed")
                self.assertTrue(path1.is_file())
                self.assertEqual(path1.read_text("utf-8"), saved1)
                threads.delete(t2["id"])
                self.assertTrue(path2.is_file())
                self.assertEqual(path2.read_text("utf-8"), saved2)

                # Turn thread_boards back on: prompt injection, API access, and rename catch-up
                # return cleanly with all preserved content intact.
                res_on = contributions.set_setting("boards", "thread_boards", "on")
                self.assertEqual(res_on["value"], "on")
                self.assertTrue(res_on.get("thread_files"))
                loc1_after = files.locations(t1_renamed)["boards"]["path"]
                self.assertTrue(loc1_after.endswith("Boards/Alpha Renamed — board.md"), loc1_after)
                self.assertFalse(path1.exists())
                self.assertEqual(Path(loc1_after).read_text("utf-8"), saved1)
                prompt_on = threads.turn_prompt(t1_renamed, "tester", [], True)
                self.assertIn(f"The board is {loc1_after}.", prompt_on)
                self.assertEqual(files.document("boards", t1["id"])["markdown"], saved1)
                self.assertEqual([tid for tid, _ in files.existing_documents("boards")], ["t-alpha"])


if __name__ == "__main__":
    main()
