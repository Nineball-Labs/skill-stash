"""The Save skill modal: resolution, preview, refusals and the real save.

The form is driven with keys against a sandbox library; plan_save and
execute_save are the CLI's own functions, so every refusal here is the CLI's
wording and the library is only written when the preview passes.
"""

from __future__ import annotations

import json
import os
import shutil
import unittest

from helpers import SandboxCase, snapshot_tree
from tui_helpers import FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.results import Refusal  # noqa: E402
from stash_tui.screens.save_skill import SaveSkillForm  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402

SAVE = bridge.load("stash_cli_save_skill")
LIBRARY = bridge.load("stash_cli_library")


class SaveCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"
        self.src = self.tmp / "src"

    def open_form(self):
        app = App(self.lib, {}, theme=Theme(no_color=True))
        form = SaveSkillForm(app)
        app.push_modal(form)
        return app, form

    def type_text(self, form, text: str) -> None:
        for char in text:
            form.handle(char)

    def render(self, app) -> FakeCanvas:
        canvas = FakeCanvas(80, 24, app.theme)
        app.render(canvas)
        return canvas


class ResolutionTests(SaveCase):
    def test_bare_name_resolves_from_a_search_dir_and_the_path_is_shown(self):
        installed = self.tmp / "installed"
        skill = self.make_skill(installed, "alpha")
        with in_sandbox(self):
            app, form = self.open_form()
            self.type_text(form, "alpha")
            self.assertIsNone(form.resolved)  # not in cwd, HOME or the system dirs
            form.dirs.items.append(str(installed))
            form.sync()
            self.assertEqual(form.resolved, skill.resolve())
            text = self.render(app).text()
        self.assertIn("resolved:", text)
        self.assertIn(str(skill.resolve()), text)
        self.assertIn("search directories:", text)

    def test_search_dir_can_be_added_and_removed(self):
        installed = self.tmp / "installed"
        self.make_skill(installed, "alpha")
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, "alpha")
            form.handle("\t")  # the dirs list
            form.handle("\t")  # the add field
            self.type_text(form, str(installed))
            form.handle("\n")  # adds instead of saving
            self.assertEqual(form.dirs.items, [str(installed)])
            self.assertEqual(form.add_dir.value, "")
            self.assertEqual(form.resolved, (installed / "alpha").resolve())
            form.dirs.handle("\x7f")  # backspace on the list removes the entry
            form.sync()
            self.assertEqual(form.dirs.items, [])
            self.assertIsNone(form.resolved)

    def test_a_path_value_hides_the_search_dirs(self):
        skill = self.make_skill(self.src, "alpha")
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertFalse(form.is_bare_name())
            self.assertNotIn(form.add_dir, form.widgets())
            self.assertEqual(form.resolved, skill.resolve())


class PreviewTests(SaveCase):
    def test_counts_files_and_lists_skipped_names_sorted(self):
        skill = self.make_skill(self.src, "alpha")
        (skill / "notes.txt").write_text("notes\n")
        (skill / ".env").write_text("SECRET=1\n")
        (skill / "cache").mkdir()
        (skill / "cache" / "junk").write_text("junk\n")
        with in_sandbox(self):
            app, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertIsNotNone(form.plan)
            self.assertEqual(len(form.plan.files), 2)  # SKILL.md and notes.txt
            self.assertEqual([str(path) for path in form.plan.skipped], [".env", "cache"])
            text = self.render(app).text()
        self.assertIn("files to copy: 2", text)
        self.assertIn("skipped: .env, cache", text)

    def test_missing_skill_md_is_refused(self):
        empty = self.tmp / "src" / "empty"
        empty.mkdir(parents=True)
        (empty / "notes.txt").write_text("x\n")
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, str(empty))
            self.assertIn("SKILL.md", form.problem)
            self.assertFalse(form.can_save())

    def test_symlink_is_refused(self):
        skill = self.make_skill(self.src, "alpha")
        (skill / "real.txt").write_text("x\n")
        os.symlink(skill / "real.txt", skill / "link.txt")
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertIn("symlink is not copied: link.txt", form.problem)
            self.assertFalse(form.can_save())

    def test_credential_is_refused(self):
        skill = self.make_skill(self.src, "beta")
        (skill / "settings.json").write_text(json.dumps({"apiKey": "abc"}))
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertIn("credential-like field at $.apiKey", form.problem)
            self.assertFalse(form.can_save())

    def test_duplicate_destination_and_catalog_are_refused(self):
        skill = self.make_skill(self.src, "alpha")
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertIn("already exists", form.problem)
            self.assertFalse(form.can_save())

    def test_catalog_only_duplicate_is_refused(self):
        skill = self.make_skill(self.src, "alpha")
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        shutil.rmtree(self.lib / "skills" / "alpha")  # the entry outlives the files
        with in_sandbox(self):
            _, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertIn("already in the catalog", form.problem)
            self.assertFalse(form.can_save())


class SaveTests(SaveCase):
    def test_library_is_untouched_until_save_then_catalog_and_list_update(self):
        skill = self.make_skill(self.src, "alpha")
        (skill / ".env").write_text("SECRET=1\n")
        with in_sandbox(self):
            app, form = self.open_form()
            before = snapshot_tree(self.lib)
            self.type_text(form, str(skill))  # every keystroke runs the live preview
            self.assertTrue(form.can_save())
            self.assertEqual(snapshot_tree(self.lib), before)  # the preview wrote nothing
            self.assertFalse((self.lib / "skills" / "alpha").exists())

            app.handle_key("\n")  # the app routes it to the modal and pops it when done
            self.assertTrue(form.closed)
            self.assertEqual(app.modals, [])
            self.assertNotEqual(snapshot_tree(self.lib), before)  # the save did write
            self.assertTrue((self.lib / "skills" / "alpha" / "SKILL.md").is_file())
            self.assertFalse((self.lib / "skills" / "alpha" / ".env").exists())
            catalog = LIBRARY.common.load_catalog(self.lib)
            self.assertEqual([item["name"] for item in catalog["skills"]], ["alpha"])
            self.assertIn("Saved alpha", app.toast)
            self.assertIn("Cataloged original install location", app.toast)
            self.assertIn("Skipped (excluded): .env", app.toast)
            rows = [row.cells[0] for row in app.library_view.table.rows if row.selectable]
            self.assertEqual(rows, ["alpha"])

    def test_plan_save_refuses_a_name_that_escapes_the_library(self):
        skill = self.make_skill(self.src, "alpha")
        with in_sandbox(self):
            with self.assertRaises(Refusal) as caught:
                SAVE.plan_save(self.lib, skill, name="../x")
            self.assertIn("could not derive a safe skill name", str(caught.exception))
            # A safe override still works and stays under skills/.
            plan = SAVE.plan_save(self.lib, skill, name="renamed")
            self.assertEqual(plan.destination, self.lib / "skills" / "renamed")
        self.assertFalse((self.tmp / "x").exists())

    def test_a_catalog_changed_under_the_form_is_refused_once(self):
        skill = self.make_skill(self.src, "alpha")
        other = self.make_skill(self.tmp / "other", "beta")
        with in_sandbox(self):
            app, form = self.open_form()
            self.type_text(form, str(skill))
            self.assertTrue(form.can_save())
            run = self.save_skill(str(other), "--library-dir", str(self.lib))
            self.assertEqual(run.code, 0, run.err)
            before = snapshot_tree(self.lib)

            app.handle_key("\n")  # would clobber the catalog snapshot: refused
            self.assertFalse(form.closed)
            self.assertIn("changed on disk", form.message)
            self.assertEqual(snapshot_tree(self.lib), before)
            self.assertEqual(
                [item["name"] for item in LIBRARY.common.load_catalog(self.lib)["skills"]],
                ["beta"],
            )

            app.handle_key("\n")  # the refreshed plan goes through
            self.assertTrue(form.closed)
        self.assertEqual(
            sorted(item["name"] for item in LIBRARY.common.load_catalog(self.lib)["skills"]),
            ["alpha", "beta"],
        )


class CloseTests(SaveCase):
    def test_clean_escape_closes_without_a_prompt(self):
        with in_sandbox(self):
            app, form = self.open_form()
            form.handle("\x1b")
            self.assertTrue(form.closed)
            self.assertIsNone(form.dialog)

    def test_dirty_escape_asks_and_cancel_keeps_editing(self):
        with in_sandbox(self):
            app, form = self.open_form()
            self.type_text(form, "alpha")
            self.assertTrue(app.dirty)
            form.handle("\x1b")
            self.assertIsNotNone(form.dialog)
            self.assertFalse(form.closed)
            form.handle("\n")  # the cursor starts on Cancel
            self.assertIsNone(form.dialog)
            self.assertFalse(form.closed)

    def test_discard_closes_and_clears_dirty(self):
        with in_sandbox(self):
            app, form = self.open_form()
            self.type_text(form, "alpha")
            form.handle("\x03")
            self.assertIsNotNone(form.dialog)
            form.handle("y")
            self.assertTrue(form.closed)
            self.assertFalse(app.dirty)


class RenderTests(SaveCase):
    def test_modal_is_centered_and_the_save_button_starts_disabled(self):
        with in_sandbox(self):
            app, _ = self.open_form()
            canvas = self.render(app)
        text = canvas.text()
        self.assertIn("Save a skill", text)
        self.assertIn("[ Save ]  disabled until the preview passes", text)
        row = next(y for y in range(canvas.height) if "Save a skill" in canvas.line(y))
        line = canvas.line(row)
        self.assertEqual(line[2], "|")   # 76 wide in an 80-wide pane: x = 2
        self.assertEqual(line[77], "|")
        self.assertTrue(line[4:].startswith("Save a skill"))


if __name__ == "__main__":
    unittest.main()
