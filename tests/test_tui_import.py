"""The Import settings modal: validation of every file, parity and the writes.

The form is driven against a sandbox library; plan_imports and
execute_imports are the CLI's own functions, so each refusal message is
compared with the real command's stderr, and nothing is written until every
file is valid.
"""

from __future__ import annotations

import json
import os
import unittest

from helpers import SandboxCase, snapshot_tree
from tui_helpers import FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.screens.import_settings import ImportSettingsForm  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402

IMPORT = bridge.load("stash_cli_import_settings")


class ImportCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    def write_json(self, relative: str, value) -> "os.PathLike":
        path = self.tmp / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def open_form(self):
        path = self.lib / "catalog.json"
        catalog = json.loads(path.read_text()) if path.exists() else {}
        app = App(self.lib, catalog, theme=Theme(no_color=True))
        form = ImportSettingsForm(app)
        app.push_modal(form)
        return app, form

    def set_files(self, form, *files) -> None:
        form.files.items = [str(path) for path in files]
        form.files.index = 0
        form.changed()

    def refused(self, form) -> list[str]:
        return [item.message for item in form.items if item.status == "refused"]

    def render(self, app) -> FakeCanvas:
        canvas = FakeCanvas(80, 24, app.theme)
        app.render(canvas)
        return canvas


class ValidationTests(ImportCase):
    def test_every_file_is_validated_before_any_write(self):
        good = self.write_json("one/settings.json", {"theme": "dark"})
        bad = self.write_json("two/broken.json", "{not json")
        cli = self.import_settings(str(good), str(bad), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)

        with in_sandbox(self):
            app, form = self.open_form()
            self.set_files(form, good, bad)
            self.assertEqual([item.status for item in form.items], ["ok", "refused"])
            self.assertFalse(form.can_submit())
            self.assertIn(self.refused(form)[0], cli.err)
            before = snapshot_tree(self.tmp)
            form.handle("\n")
            self.assertIsNone(form.outcome)
            self.assertEqual(snapshot_tree(self.tmp), before)
        self.assertFalse((self.lib / "config" / "settings.json").exists())

    def test_duplicate_derived_names_are_refused(self):
        first = self.write_json("one/settings.json", {"one": 1})
        second = self.write_json("two/settings.json", {"two": 2})
        cli = self.import_settings(str(first), str(second), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)

        with in_sandbox(self):
            _, form = self.open_form()
            self.set_files(form, first, second)
            messages = self.refused(form)
            self.assertEqual(len(messages), 1)
            self.assertIn("would both be saved as 'settings'", messages[0])
            self.assertIn(messages[0], cli.err)
            self.assertFalse(form.can_submit())

    def test_symlinked_input_is_refused(self):
        real = self.write_json("real/settings.json", {})
        link = self.tmp / "link.json"
        os.symlink(real, link)
        cli = self.import_settings(str(link), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)

        with in_sandbox(self):
            _, form = self.open_form()
            self.set_files(form, link)
            self.assertIn("not a regular file", self.refused(form)[0])
            self.assertIn(self.refused(form)[0], cli.err)

    def test_non_object_json_is_refused(self):
        source = self.write_json("list.json", [1, 2])
        cli = self.import_settings(str(source), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)

        with in_sandbox(self):
            _, form = self.open_form()
            self.set_files(form, source)
            self.assertIn("top-level JSON value must be an object", self.refused(form)[0])
            self.assertIn(self.refused(form)[0], cli.err)

    def test_credential_is_refused(self):
        source = self.write_json("settings.json", {"provider": {"apiKey": "abc123"}})
        cli = self.import_settings(str(source), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)

        with in_sandbox(self):
            _, form = self.open_form()
            self.set_files(form, source)
            self.assertIn("credential-like field at $.provider.apiKey", self.refused(form)[0])
            self.assertIn(self.refused(form)[0], cli.err)

    def test_name_is_only_for_one_file_and_must_be_safe(self):
        first = self.write_json("one/a.json", {"a": 1})
        second = self.write_json("two/b.json", {"b": 2})

        cli = self.import_settings(str(first), str(second), "--name", "x", "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 2)
        with in_sandbox(self):
            _, form = self.open_form()
            self.set_files(form, first, second)
            form.name.value = "x"
            form.changed()
            self.assertEqual(form.problem, "--name can only be used with a single FILE")
            self.assertIn(form.problem, cli.err)
            self.assertNotIn(form.name, form.widgets())  # disabled with several files

        cli = self.import_settings(str(first), "--name", "../evil", "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 2)
        with in_sandbox(self):
            _, form = self.open_form()
            self.set_files(form, first)
            form.name.value = "../evil"
            form.changed()
            self.assertEqual(form.problem, "--name must match [a-z0-9][a-z0-9._-]*")
            self.assertIn(form.problem, cli.err)

    def test_add_file_field_accepts_enter(self):
        source = self.write_json("one/settings.json", {"a": 1})
        with in_sandbox(self):
            _, form = self.open_form()
            form.handle("\t")  # the add field
            for char in str(source):
                form.handle(char)
            form.handle("\n")
            self.assertEqual(form.files.items, [str(source)])
            self.assertEqual(form.add_file.value, "")
            self.assertEqual([item.status for item in form.items], ["ok"])


class WriteTests(ImportCase):
    def test_force_replaces_a_different_source_save(self):
        first = self.write_json("one/settings.json", {"one": 1})
        run = self.import_settings(str(first), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        second = self.write_json("two/settings.json", {"two": 2})

        with in_sandbox(self):
            app, form = self.open_form()
            self.set_files(form, second)
            self.assertFalse(form.can_submit())
            self.assertIn("use --force to replace it", self.refused(form)[0])

            form.force.checked = True
            form.changed()
            self.assertTrue(form.can_submit())
            form.handle("\n")
            self.assertIsNotNone(form.outcome)
            self.assertEqual(form.outcome.code, 0)
            self.assertIn("Imported:", self.render(app).text())
        saved = json.loads((self.lib / "config" / "settings.json").read_text())
        self.assertEqual(saved, {"two": 2})
        assets = json.loads((self.lib / "catalog.json").read_text())["assets"]
        self.assertEqual([item["source"] for item in assets], [str(second)])

    def test_success_writes_records_and_refreshes_the_library(self):
        source = self.write_json("one/tool.json", {"theme": "dark"})
        with in_sandbox(self):
            app, form = self.open_form()
            self.set_files(form, source)
            self.assertTrue(form.can_submit())
            form.handle("\n")
            self.assertEqual(
                [line.message for line in form.outcome.lines if line.message.startswith("Imported:")],
                [f"Imported: {source} -> {self.lib / 'config' / 'tool.json'}"],
            )
            self.assertFalse(app.dirty)  # a successful import is no longer pending
            rows = [row.cells[0] for row in app.library_view.table.rows if row.selectable]
            self.assertIn("tool", rows)
        self.assertTrue((self.lib / "config" / "tool.json").is_file())

    def test_clean_escape_closes_but_a_dirty_one_asks(self):
        with in_sandbox(self):
            _, form = self.open_form()
            form.handle("\x1b")
            self.assertTrue(form.closed)

            _, form = self.open_form()
            form.handle("\t")
            form.handle("x")
            form.handle("\x1b")
            self.assertIsNotNone(form.dialog)
            self.assertFalse(form.closed)
            form.handle("y")  # Discard
            self.assertTrue(form.closed)


class RenderTests(ImportCase):
    def test_status_lines_and_the_disabled_button(self):
        good = self.write_json("one/settings.json", {"theme": "dark"})
        bad = self.write_json("two/broken.json", "{not json")
        with in_sandbox(self):
            app, form = self.open_form()
            self.set_files(form, good, bad)
            canvas = self.render(app)
        text = canvas.text()
        self.assertIn("Import settings", text)
        self.assertIn(f" ok: {good} ->", text)  # the long status wraps at 72 columns
        self.assertIn(str(self.lib / "config" / "settings.json"), text)
        self.assertIn("invalid or", text)  # wrapped: "invalid or" / "unreadable JSON"
        self.assertIn("unreadable JSON", text)
        self.assertIn("[ Import ]  disabled until every file is valid", text)
        row = next(y for y in range(canvas.height) if "Import settings" in canvas.line(y))
        line = canvas.line(row)
        self.assertEqual(line[2], "|")
        self.assertEqual(line[77], "|")


if __name__ == "__main__":
    unittest.main()
