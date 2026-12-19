"""The Doctor tab: the CLI report, filters, the JSON dialog and the ref jumps.

The report is doctor.py's own build_report, so the levels, messages and exit
code are compared against a real `doctor --json` run on the same seeded
library; refs are followed into the Library and Presets details.
"""

from __future__ import annotations

import json
import shutil
import sys
import unittest

from helpers import DOCTOR, SandboxCase
from tui_helpers import FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

import stash_common as common  # noqa: E402

from stash_tui.app import App  # noqa: E402
from stash_tui.screens.doctor import JsonDialog  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402


class DoctorCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    # ---- seeding -------------------------------------------------------

    def stash_skill(self, name: str = "alpha") -> None:
        skill = self.make_skill(self.tmp / "src", name)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def stash_settings(self, name: str = "claude-global", content: str = '{"theme": "dark"}\n') -> None:
        live = self.home / ".claude" / "settings.json"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text(content)
        run = self.import_settings(str(live), "--name", name, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def add_preset(self, *args: str) -> None:
        run = self.preset(*args, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def catalog(self) -> dict:
        return json.loads((self.lib / "catalog.json").read_text())

    def write_catalog(self, data: dict) -> None:
        (self.lib / "catalog.json").write_text(json.dumps(data))

    def doctor_cmd(self, *args: str):
        return self.run_cmd([sys.executable, str(DOCTOR), "--library-dir", str(self.lib), *args])

    def break_things(self) -> None:
        """A library with an error, a warn, info and ok messages."""
        self.stash_skill("alpha")
        self.stash_skill("broken")
        self.stash_settings("loose")
        self.add_preset("add", "front", "alpha")
        shutil.rmtree(self.lib / "skills" / "broken")  # saved files are missing
        (self.lib / "config" / "loose.json").write_text("{broken")  # a warn
        data = self.catalog()
        data["skills"] = [item for item in data["skills"] if item["name"] != "alpha"]
        self.write_catalog(data)  # the preset references a missing skill

    # ---- in-process views ---------------------------------------------

    def app(self) -> App:
        return App(self.lib, common.load_catalog(self.lib), theme=Theme(no_color=True))

    def view(self):
        view = self.app().doctor_view
        view.ensure_loaded()
        return view

    def render_app(self, app: App, width: int = 90, height: int = 40) -> FakeCanvas:
        canvas = FakeCanvas(width, height, app.theme)
        app.render(canvas)
        return canvas

    def render(self, view, width: int = 90, height: int = 40) -> FakeCanvas:
        view.app.section = 4
        view.app.focus = "pane"
        return self.render_app(view.app, width, height)

    def message_rows(self, view):
        return [row for row in view.table.rows if row.cells[0].startswith("  ")]

    def select(self, view, predicate) -> None:
        for index, row in enumerate(view.table.rows):
            if row.selectable and predicate(row.ref):
                view.table.selected = index
                return
        raise AssertionError("no matching row")


class ReportTests(DoctorCase):
    def test_tabbing_into_the_system_section_loads_the_doctor(self):
        self.stash_skill()
        with in_sandbox(self):
            app = self.app()
            app.handle_key("5")
            self.assertFalse(app.doctor_view.loaded)
            app.handle_key("\t")  # focus the pane: the checks run
            self.assertTrue(app.doctor_view.loaded)
            self.assertFalse(app.update_view.loaded)

    def test_levels_messages_and_exit_code_match_the_cli(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            data = view.report.as_dict()
            code = view.exit_code()
        run = self.doctor_cmd("--json")
        self.assertEqual(json.loads(run.out), data)
        self.assertEqual(run.code, code)
        self.assertEqual(code, 1)
        self.assertTrue(data["errors"])
        self.assertTrue(data["warnings"])

    def test_render_groups_by_level_with_counts_and_the_exit_code(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            text = self.render(view).text()
        self.assertIn("exit code 1", text)
        for level in ("OK", "INFO", "WARN", "ERROR"):
            self.assertIn(f"{level} (", text)
        self.assertIn("saved files are missing", text)
        self.assertIn("references a missing skill", text)

    def test_text_and_level_filters(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            view.handle("/")
            self.assertTrue(view.captures_text())
            for char in "preset":
                view.handle(char)
            messages = [row.cells[0].strip() for row in self.message_rows(view)]
            self.assertTrue(messages)
            self.assertTrue(all("preset" in message.lower() for message in messages))
            view.handle("\x1b")  # clear and leave the filter
            self.assertFalse(view.captures_text())
            self.assertEqual(view.query, "")
            view.handle("l")  # ok only
            self.assertEqual(view.level, "ok")
            groups = [row.cells[0] for row in view.table.rows if not row.selectable]
            self.assertEqual(len(groups), 1)
            self.assertTrue(groups[0].startswith("OK ("))
            view.handle("l")  # info
            self.assertEqual(view.level, "info")

    def test_json_dialog_matches_doctor_json_byte_for_byte(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            view.handle("j")
            dialog = view.app.modals[-1]
            self.assertIsInstance(dialog, JsonDialog)
            self.render_app(view.app)
            view.app.handle_key("\x1b")  # esc closes it through the app
            self.assertEqual(view.app.modals, [])
        run = self.doctor_cmd("--json")
        self.assertEqual(dialog.text + "\n", run.out)
        self.assertEqual(json.loads(dialog.text), json.loads(run.out))


class JumpTests(DoctorCase):
    def test_enter_opens_the_referenced_skill_detail(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            self.select(view, lambda ref: ref == {"kind": "skill", "name": "broken"})
            view.handle("\n")
            app = view.app
        self.assertEqual(app.section, 0)
        self.assertEqual(app.library_view.mode, "detail")
        self.assertEqual(app.library_view.detail.record["name"], "broken")

    def test_enter_opens_the_referenced_setting_detail(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            self.select(view, lambda ref: ref == {"kind": "setting", "name": "loose"})
            view.handle("\n")
            app = view.app
        self.assertEqual(app.section, 0)
        self.assertEqual(app.focus, "pane")
        self.assertEqual(app.library_view.mode, "detail")
        self.assertEqual(app.library_view.detail.record["name"], "loose")

    def test_enter_ignores_a_stale_library_filter(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            library = view.app.library_view
            library.model.query = "no-such-item"
            library.model.kind = "skill"
            library.rebuild()
            self.select(view, lambda ref: ref == {"kind": "setting", "name": "loose"})
            view.handle("\n")
            self.assertEqual(library.mode, "detail")
            self.assertEqual(library.detail.record["name"], "loose")
            self.assertEqual(library.model.query, "")
            self.assertIsNone(library.model.kind)

    def test_enter_opens_the_referenced_preset_detail(self):
        self.break_things()
        with in_sandbox(self):
            view = self.view()
            self.select(view, lambda ref: ref is not None and ref.get("preset") == "front")
            view.handle("\n")
            app = view.app
        self.assertEqual(app.section, 2)
        self.assertEqual(app.presets_view.mode, "detail")
        self.assertEqual(app.presets_view.detail.name, "front")

    def test_preset_reveal_syncs_a_catalog_changed_after_construction(self):
        self.break_things()
        with in_sandbox(self):
            app = App(self.lib, {}, theme=Theme(no_color=True))
            app.catalog = common.load_catalog(self.lib)
            self.assertTrue(app.presets_view.reveal("front"))
            self.assertEqual(app.presets_view.detail.name, "front")

    def test_a_message_without_a_ref_reports_nothing_to_open(self):
        self.stash_skill()
        (self.lib / "catalog.json").chmod(0o644)
        with in_sandbox(self):
            view = self.view()
            self.select(view, lambda ref: ref is None)
            view.handle("\n")
            self.assertIn("Nothing to open", view.app.toast)


if __name__ == "__main__":
    unittest.main()
