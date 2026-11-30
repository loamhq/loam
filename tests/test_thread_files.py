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

    def test_delete_move_guard_follows_active_thread_file(self):
        import asyncio
        import importlib.util
        import os
        from unittest.mock import patch
        import loam_files

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            vault = root / "vault"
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
            checklists_dir = plugins_dir / "checklists"
            checklists_dir.mkdir(parents=True)
            (checklists_dir / "PLUGIN.md").write_text(
                "---\n"
                "id: checklists\n"
                "name: Checklists\n"
                "version: 0.1.0\n"
                "api: 0\n"
                "kind: [extension]\n"
                "places: [thread.header.action]\n"
                "touches: {record: write, memory: none, server: false}\n"
                "contributes:\n"
                "  thread.file:\n"
                "    - label: checklist\n"
                "      suffix: \" — steps\"\n"
                "      initial: \"# {title} — steps\"\n"
                "---\n",
                encoding="utf-8",
            )
            (vault / "Boards").mkdir(parents=True)
            (vault / "Notes").mkdir(parents=True)
            chat_board = vault / "Boards" / "Chat board.md"
            chat_board.write_text("# Chat board\n\n- shared note\n", encoding="utf-8")

            server_path = Path(__file__).resolve().parents[1] / "mcp" / "read_epub_server.py"
            spec = importlib.util.spec_from_file_location("loam_epub_test", server_path)
            mcp_mod = importlib.util.module_from_spec(spec)
            with patch.dict(os.environ, {
                "LOAM_VAULT": str(vault),
                "LOAM_AI_LABS": str(root / "people"),
                "LOAM_AGENT": "tester",
                "LOAM_AGENT_WORKSPACE": str(root / "people" / "tester"),
                "LOAM_PLUGINS_DIR": str(plugins_dir),
            }):
                spec.loader.exec_module(mcp_mod)

            def fake_broker_call(method, route, payload):
                op = loam_files.delete if route.endswith("/delete") else loam_files.restore
                try:
                    return op(payload)
                except loam_files.FilesError as exc:
                    raise mcp_mod.SettingsError(exc.message, exc.status) from exc

            with patch.multiple(threads, VAULT=vault, STATE=root / "state",
                                AI_LABS=root / "people"), \
                    patch.object(threads, "roster", return_value=[]), \
                    patch.object(loam_files.cfg, "VAULT", vault), \
                    patch.object(mcp_mod, "VAULT", vault.resolve()), \
                    patch.object(mcp_mod, "broker_call", fake_broker_call), \
                    patch.dict(os.environ, {"LOAM_PLUGINS_DIR": str(plugins_dir)}):
                import loam_plugins as lp
                lp.set_on("boards", True)
                lp.set_on("checklists", True)
                files.configure(contributions.active())

                t1 = threads.create(title="Alpha", thread_id="t-alpha")
                t2 = threads.create(title="Beta", thread_id="t-beta")
                t3 = threads.create(title="Gamma", thread_id="t-gamma")
                t4 = threads.create(title="Delta", thread_id="t-delta")

                for t in (t1, t2, t3, t4):
                    snap = files.document("boards", t["id"])
                    files.document("boards", t["id"], {
                        "base_revision": snap["revision"],
                        "markdown": f"# {t['title']} — board\n\n- item for {t['title']}\n",
                    })
                cl_snap = files.document("checklists", t1["id"])
                cl_rel = cl_snap["path"]
                alpha_rel = "Boards/Alpha — board.md"
                beta_rel = "Boards/Beta — board.md"
                gamma_rel = "Boards/Gamma — board.md"
                delta_rel = "Boards/Delta — board.md"

                # 1. Active thread.file: owned_paths includes bound files (not Chat board),
                # and Files delete/rename/move + MCP delete_file are all refused.
                owned_on = files.owned_paths()
                for rel in (alpha_rel, beta_rel, gamma_rel, delta_rel, cl_rel):
                    self.assertIn(rel, owned_on)
                self.assertNotIn("Boards/Chat board.md", owned_on)

                alpha_caps = loam_files.stat_resource("vault", alpha_rel)["capabilities"]
                self.assertFalse(alpha_caps["rename"])
                self.assertNotIn("delete", alpha_caps)
                chat_caps = loam_files.stat_resource("vault", "Boards/Chat board.md")["capabilities"]
                self.assertTrue(chat_caps["rename"])
                self.assertTrue(chat_caps["delete"])

                with self.assertRaises(loam_files.FilesError) as del_err:
                    loam_files.delete({"root": "vault", "path": alpha_rel})
                self.assertEqual(del_err.exception.status, 403)
                self.assertIn("an extension manages a thread file here", del_err.exception.message)
                self.assertTrue((vault / alpha_rel).is_file())

                with self.assertRaises(loam_files.FilesError) as ren_err:
                    loam_files.rename({"root": "vault", "path": alpha_rel, "name": "Alpha2.md"})
                self.assertEqual(ren_err.exception.status, 403)
                self.assertIn("an extension manages a thread file here", ren_err.exception.message)

                with self.assertRaises(loam_files.FilesError) as mv_err:
                    loam_files.rename({"root": "vault", "path": alpha_rel, "to": "Notes/Alpha.md"})
                self.assertEqual(mv_err.exception.status, 403)
                self.assertIn("an extension manages a thread file here", mv_err.exception.message)

                mcp_refused = asyncio.run(mcp_mod.delete_file(str(vault / alpha_rel)))
                self.assertFalse(mcp_refused["ok"])
                self.assertEqual(mcp_refused["error"], "boundary")
                self.assertIn("an extension manages a thread file here", mcp_refused["detail"])
                self.assertTrue((vault / alpha_rel).is_file())

                # 2a. Inactive via when: false -> boards paths leave owned_paths while
                # checklists stays guarded; Files delete/move and MCP delete_file/move_file succeed.
                contributions.set_setting("boards", "thread_boards", "off")
                owned_when_off = files.owned_paths()
                for rel in (alpha_rel, beta_rel, gamma_rel, delta_rel):
                    self.assertNotIn(rel, owned_when_off)
                self.assertIn(cl_rel, owned_when_off)

                with self.assertRaises(loam_files.FilesError) as cl_err:
                    loam_files.delete({"root": "vault", "path": cl_rel})
                self.assertEqual(cl_err.exception.status, 403)

                alpha_caps_off = loam_files.stat_resource("vault", alpha_rel)["capabilities"]
                self.assertTrue(alpha_caps_off["rename"])
                self.assertTrue(alpha_caps_off["delete"])

                # Delete Alpha via broker/Files delete -> moves cleanly to trash.
                del_alpha = loam_files.delete({"root": "vault", "path": alpha_rel})
                self.assertTrue(del_alpha["ok"])
                self.assertFalse((vault / alpha_rel).exists())
                trash_alpha = vault / ".trash" / "loam-files-trash" / del_alpha["restore_id"] / "file"
                self.assertEqual(trash_alpha.read_text("utf-8"), "# Alpha — board\n\n- item for Alpha\n")

                # Delete Beta via MCP delete_file -> moves cleanly to trash.
                del_beta = asyncio.run(mcp_mod.delete_file(str(vault / beta_rel)))
                self.assertTrue(del_beta["ok"], del_beta)
                self.assertEqual(del_beta["kind"], "file")
                self.assertFalse((vault / beta_rel).exists())
                trash_beta = vault / ".trash" / "loam-files-trash" / del_beta["restore_id"] / "file"
                self.assertEqual(trash_beta.read_text("utf-8"), "# Beta — board\n\n- item for Beta\n")

                # Move Gamma via broker/Files rename(to=...) -> succeeds cleanly.
                mv_gamma = loam_files.rename({"root": "vault", "path": gamma_rel,
                                              "to": "Notes/Gamma Archive.md"})
                self.assertEqual(mv_gamma["path"], "Notes/Gamma Archive.md")
                self.assertFalse((vault / gamma_rel).exists())
                self.assertEqual((vault / "Notes" / "Gamma Archive.md").read_text("utf-8"),
                                 "# Gamma — board\n\n- item for Gamma\n")

                # Move Delta via MCP move_file -> succeeds cleanly.
                mv_delta = asyncio.run(mcp_mod.move_file(
                    str(vault / delta_rel), str(vault / "Notes" / "Delta Moved.md")))
                self.assertTrue(mv_delta["ok"], mv_delta)
                self.assertFalse((vault / delta_rel).exists())
                self.assertEqual((vault / "Notes" / "Delta Moved.md").read_text("utf-8"),
                                 "# Delta — board\n\n- item for Delta\n")

                # 2b. Inactive via disabling plugin -> owned_paths omits checklists too; delete succeeds.
                lp.set_on("checklists", False)
                files.configure(contributions.active())
                self.assertEqual(files.owned_paths(), frozenset())
                del_cl = loam_files.delete({"root": "vault", "path": cl_rel})
                self.assertTrue(del_cl["ok"])
                self.assertFalse((vault / cl_rel).exists())

                # Re-enable checklists and verify document() recreates cleanly.
                lp.set_on("checklists", True)
                files.configure(contributions.active())
                self.assertEqual(list(files.existing_documents("checklists")), [])
                cl_recreated = files.document("checklists", t1["id"])
                self.assertEqual(cl_recreated["markdown"], "# Alpha — steps\n\n")
                self.assertTrue((vault / cl_recreated["path"]).is_file())

                # 3. Rename t1 and delete t3 while thread_boards is off, then turn thread_boards back on.
                t1_renamed = threads.update(t1["id"], title="Alpha Renamed")
                threads.delete(t3["id"])
                self.assertTrue((vault / "Notes" / "Gamma Archive.md").is_file())

                contributions.set_setting("boards", "thread_boards", "on")
                self.assertEqual(list(files.existing_documents("boards")), [])
                self.assertFalse(files.has_content(t2))

                # locations() completes rename catch-up cleanly even though old file was deleted.
                loc_alpha = files.locations(t1_renamed)["boards"]["path"]
                self.assertTrue(loc_alpha.endswith("Boards/Alpha Renamed — board.md"), loc_alpha)
                self.assertFalse(Path(loc_alpha).exists())
                loc_beta = files.locations(t2)["boards"]["path"]
                self.assertTrue(loc_beta.endswith("Boards/Beta — board.md"), loc_beta)
                self.assertFalse(Path(loc_beta).exists())

                # document() recreates deleted thread files cleanly on demand.
                re_alpha = files.document("boards", t1["id"])
                self.assertEqual(re_alpha["path"], "Boards/Alpha Renamed — board.md")
                self.assertEqual(re_alpha["markdown"], "# Alpha Renamed — board\n\n")
                self.assertTrue((vault / re_alpha["path"]).is_file())

                re_beta = files.document("boards", t2["id"])
                self.assertEqual(re_beta["path"], "Boards/Beta — board.md")
                self.assertEqual(re_beta["markdown"], "# Beta — board\n\n")
                self.assertTrue((vault / re_beta["path"]).is_file())

                self.assertEqual(sorted(tid for tid, _ in files.existing_documents("boards")),
                                 ["t-alpha", "t-beta"])

                # Guard is back in force for active thread files, including blocking trash restore
                # onto an active path, while Chat board and moved notes remain unaffected.
                with self.assertRaises(loam_files.FilesError) as re_del_err:
                    loam_files.delete({"root": "vault", "path": re_alpha["path"]})
                self.assertEqual(re_del_err.exception.status, 403)
                self.assertIn("an extension manages a thread file here", re_del_err.exception.message)

                with self.assertRaises(loam_files.FilesError) as rest_err:
                    loam_files.restore({"root": "vault", "restore_id": del_beta["restore_id"]})
                self.assertEqual(rest_err.exception.status, 403)
                self.assertIn("an extension manages a thread file here", rest_err.exception.message)

                self.assertEqual(chat_board.read_text("utf-8"), "# Chat board\n\n- shared note\n")
                self.assertTrue(loam_files.stat_resource("vault", "Boards/Chat board.md")["capabilities"]["delete"])
                self.assertTrue((vault / "Notes" / "Gamma Archive.md").is_file())
                self.assertTrue((vault / "Notes" / "Delta Moved.md").is_file())


if __name__ == "__main__":
    main()
