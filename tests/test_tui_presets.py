"""The Presets screen: master/detail, membership, removal and install.

The forms are driven with keys against a real sandbox library; the preflight
is preset.py's own plan_install, so every refusal here is the CLI wording and
snapshot_tree proves that a refusal writes nothing.
"""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from helpers import SandboxCase, snapshot_tree
from tui_helpers import FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.results import Refusal  # noqa: E402
from stash_tui.screens.presets import PresetForm, PresetInstallForm  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402

LIBRARY = bridge.load("stash_cli_library")
PRESET = bridge.load("stash_cli_preset")


class PresetCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"
        self.target = self.tmp / "target"

    # ---- seeding -------------------------------------------------------

    def save(self, name: str = "alpha", body: str = "# Alpha\n") -> Path:
        skill = self.make_skill(self.tmp / "src", name, body)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        return skill

    def save_settings(self, name: str = "claude-global", content: str = '{"theme": "dark"}\n') -> Path:
        live = self.home / ".claude" / "settings.json"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text(content)
        run = self.import_settings(str(live), "--name", name, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        return live

    def add_preset(self, *args: str) -> None:
        run = self.preset(*args, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def install_preset(self, name: str = "frontend") -> None:
        run = self.preset("install", name, "--to", str(self.target), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    # ---- in-process views ---------------------------------------------

    def catalog(self) -> dict:
        return LIBRARY.common.load_catalog(self.lib)

    def write_catalog(self, catalog: dict) -> None:
        (self.lib / "catalog.json").write_text(json.dumps(catalog))

    def app(self) -> App:
        app = App(self.lib, self.catalog(), theme=Theme(no_color=True))
        app.handle_key("3")  # the Presets section
        app.handle_key("\t")  # focus the pane
        return app

    def view(self):
        return self.app().presets_view

    def render(self, app: App, width: int = 80, height: int = 24) -> FakeCanvas:
        canvas = FakeCanvas(width, height, app.theme)
        app.render(canvas)
        return canvas


class MasterDetailTests(PresetCase):
    def test_master_table_shows_names_counts_and_install_text(self):
        self.save("alpha")
        self.save_settings()
        self.add_preset("add", "frontend", "alpha", "--settings", "claude-global")
        self.install_preset()
        view = self.view()
        row = view.table.rows[0]
        self.assertEqual(row.cells[0], "frontend")
        self.assertEqual(row.cells[1], "1 skills, 1 settings")
        self.assertIn("skills at", row.cells[2])
        self.assertIn(str(self.target), row.cells[2])
        self.assertIn("settings at", row.cells[2])

    def test_detail_lists_members_with_presence_and_recorded_installs(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        self.install_preset()
        data = self.catalog()
        data["presets"][0]["skills"].append("gamma")
        self.write_catalog(data)
        view = self.view()
        view.handle("\n")
        detail = view.detail
        self.assertIsNotNone(detail)
        self.assertEqual(
            [row.ref for row in detail.table.rows],
            [("skill", "alpha"), ("skill", "gamma")],
        )
        self.assertEqual(
            [row.cells[2] for row in detail.table.rows],
            ["saved", "MISSING from the library"],
        )
        header = " ".join(text for text, _ in detail.header_lines())
        self.assertIn("frontend: 2 skills (alpha, gamma)", header)
        self.assertIn("installed: skills at", header)

    def test_unknown_preset_in_a_stale_detail_is_reported(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        view = self.view()
        view.handle("\n")
        data = self.catalog()
        data["presets"] = []
        self.write_catalog(data)
        view.refresh()
        self.assertEqual(view.detail.table.rows, [])
        self.assertIn("no longer in the library", view.detail.header_lines()[0][0])


class NewPresetTests(PresetCase):
    def test_only_a_confirmed_form_writes_the_catalog(self):
        self.save("alpha")
        self.save_settings()
        with in_sandbox(self):
            view = self.view()
            before = snapshot_tree(self.lib)
            view.handle("n")
            form = view.form
            self.assertIsInstance(form, PresetForm)
            for char in "frontend":
                form.handle(char)
            form.handle("\t")  # the member picker
            form.handle(" ")  # skill alpha
            self.assertEqual(snapshot_tree(self.lib), before)
            form.handle("j")  # the next selectable line is the settings file
            form.handle(" ")  # setting claude-global
            self.assertEqual(snapshot_tree(self.lib), before)
            view.handle("\n")
        self.assertIsNone(view.form)
        self.assertNotEqual(snapshot_tree(self.lib), before)
        entry = self.catalog()["presets"][0]
        self.assertEqual(entry["name"], "frontend")
        self.assertEqual(entry["skills"], ["alpha"])
        self.assertEqual(entry["settings"], ["claude-global"])
        self.assertEqual(entry["installs"], [])
        self.assertEqual(view.banner.message, "Created preset frontend: 1 skills, 1 settings")

    def test_unsafe_name_and_empty_selection_use_the_cli_text(self):
        self.save("alpha")
        unsafe = self.preset("add", "Frontend!", "alpha", "--library-dir", str(self.lib))
        self.assertEqual(unsafe.code, 1)
        empty = self.preset("add", "frontend", "--library-dir", str(self.lib))
        self.assertEqual(empty.code, 1)
        with in_sandbox(self):
            view = self.view()
            before_lib = snapshot_tree(self.lib)
            before_target = snapshot_tree(self.target)
            view.handle("n")
            form = view.form
            for char in "Frontend!":
                form.handle(char)
            form.handle("\n")
            self.assertIn("preset name must match [a-z0-9][a-z0-9._-]*: 'Frontend!'", form.message)
            self.assertIn(form.message, unsafe.err)
            self.assertEqual(snapshot_tree(self.lib), before_lib)
            self.assertEqual(snapshot_tree(self.target), before_target)

            view.handle("\x1b")  # discard the dirty form
            view.handle("y")
            self.assertIsNone(view.form)

            view.handle("n")
            form = view.form
            for char in "frontend":
                form.handle(char)
            form.handle("\n")
            self.assertIn("nothing to add to 'frontend'; pass skills or --settings NAME", form.message)
            self.assertIn(form.message, empty.err)
            self.assertEqual(snapshot_tree(self.lib), before_lib)
            self.assertEqual(snapshot_tree(self.target), before_target)

    def test_membership_edits_round_trip_through_the_catalog(self):
        self.save("alpha")
        self.save("beta")
        self.save_settings()
        self.add_preset("add", "frontend", "alpha")
        with in_sandbox(self):
            view = self.view()
            view.handle("a")
            form = view.form
            self.assertEqual(form.picker.checked_refs(), [("skill", "alpha")])
            form.handle("j")  # beta
            form.handle(" ")
            form.handle("j")  # claude-global (the Settings header is skipped)
            form.handle(" ")
            view.handle("\n")
        entry = self.catalog()["presets"][0]
        self.assertEqual(entry["skills"], ["alpha", "beta"])
        self.assertEqual(entry["settings"], ["claude-global"])
        self.assertIn("Updated preset frontend", view.banner.message)

        with in_sandbox(self):
            view = self.view()
            view.handle("a")
            form = view.form
            form.handle("j")  # beta (already checked)
            form.handle(" ")  # uncheck it
            view.handle("\n")
        entry = self.catalog()["presets"][0]
        self.assertEqual(entry["skills"], ["alpha"])
        self.assertEqual(entry["settings"], ["claude-global"])
        self.assertEqual(
            view.banner.message, "Removed from preset frontend: 1 skills, 1 settings remain"
        )


class RemoveTests(PresetCase):
    def test_remove_preset_confirmation_mentions_install_records(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        self.install_preset()
        with in_sandbox(self):
            view = self.view()
            view.handle("d")
            self.assertIn("install record", " ".join(view.dialog.message))
            view.handle("\n")  # the cursor starts on Cancel
            self.assertIsNone(view.dialog)
        self.assertEqual(len(self.catalog()["presets"]), 1)

        with in_sandbox(self):
            view = self.view()
            view.handle("d")
            view.handle("y")
        self.assertEqual(self.catalog()["presets"], [])
        self.assertEqual(
            view.banner.message, "Removed preset frontend together with its install records"
        )

    def test_remove_member_uses_the_cmd_remove_message(self):
        self.save("alpha")
        self.save("beta")
        self.add_preset("add", "frontend", "alpha", "beta")
        with in_sandbox(self):
            view = self.view()
            view.handle("\n")  # detail
            view.handle("d")  # remove the selected member (alpha)
            self.assertIn("alpha", view.dialog.title)
            view.handle("y")
        self.assertEqual(
            view.banner.message, "Removed from preset frontend: 1 skills, 0 settings remain"
        )
        self.assertEqual(self.catalog()["presets"][0]["skills"], ["beta"])

    def test_removing_the_last_member_drops_the_preset_and_returns_to_the_table(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        with in_sandbox(self):
            view = self.view()
            view.handle("\n")
            view.handle("d")
            view.handle("y")
        self.assertEqual(self.catalog()["presets"], [])
        self.assertEqual(view.mode, "table")
        self.assertIsNone(view.detail)
        self.assertEqual(
            view.banner.message, "Removed preset frontend together with its install records"
        )

    def test_unchecking_the_last_member_warns_then_returns_to_the_table(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        self.install_preset()
        with in_sandbox(self):
            view = self.view()
            view.handle("\n")  # detail
            view.handle("a")  # the membership form
            form = view.form
            form.handle(" ")  # uncheck the only member
            warning = " ".join(text for text, _ in form.preview_lines())
            self.assertIn("removes the preset and its install records", warning)
            view.handle("\n")
        self.assertEqual(self.catalog()["presets"], [])
        self.assertEqual(view.mode, "table")
        self.assertIsNone(view.detail)


class InstallTests(PresetCase):
    def open_install(self, destination: str | None = None) -> PresetInstallForm:
        view = self.view()
        view.handle("i")
        form = view.install
        self.assertIsInstance(form, PresetInstallForm)
        if destination is not None:
            form.destination.value = destination
            form.sync()
        return form

    def test_missing_members_and_content_disable_install_and_list_all(self):
        self.save("alpha")
        self.save("beta")
        self.save_settings()
        self.add_preset("add", "frontend", "alpha", "beta", "--settings", "claude-global")
        data = self.catalog()
        data["presets"][0]["skills"].append("gamma")
        data["presets"][0]["settings"].append("gone")
        self.write_catalog(data)
        shutil.rmtree(self.lib / "skills" / "beta")
        with in_sandbox(self):
            app = self.app()
            view = app.presets_view
            view.handle("i")
            form = view.install
            self.assertIsNone(form.plan)
            self.assertEqual(
                form.missing,
                ["skill: gamma", "setting: gone", "skill content: beta"],
            )
            before_lib = snapshot_tree(self.lib)
            before_target = snapshot_tree(self.target)
            view.handle("\n")
            self.assertEqual(snapshot_tree(self.lib), before_lib)
            self.assertEqual(snapshot_tree(self.target), before_target)
            self.assertFalse(self.target.exists())
            text = self.render(app).text()
        self.assertIn("[ Install ]  disabled: 3 member(s) missing from the library", text)
        self.assertIn("missing: skill: gamma", text)
        self.assertIn("missing: setting: gone", text)

    def test_conflicts_are_listed_and_force_installs(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        conflict = self.target / "alpha"
        conflict.mkdir(parents=True)
        (conflict / "old.txt").write_text("old\n")
        before = snapshot_tree(self.target)
        with in_sandbox(self):
            view = self.view()
            view.handle("i")
            form = view.install
            form.destination.value = str(self.target)
            form.sync()
            self.assertIsNone(form.plan)
            self.assertEqual(form.conflicts, [f"skill: {conflict}"])
            view.handle("\n")  # the preflight refuses
            self.assertEqual(snapshot_tree(self.target), before)
            self.assertFalse((conflict / "SKILL.md").exists())

            form.handle("\t")  # the force checkbox
            form.handle(" ")
            self.assertIsNotNone(form.plan)
            view.handle("\n")
        self.assertEqual(form.outcome.code, 0)
        self.assertTrue((conflict / "SKILL.md").is_file())
        self.assertFalse((conflict / "old.txt").exists())
        installs = self.catalog()["presets"][0]["installs"]
        self.assertEqual(installs[0]["skills_to"], str(self.target))

    def test_blank_destination_is_refused_and_writes_nothing(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        with in_sandbox(self):
            app = self.app()
            view = app.presets_view
            view.handle("i")
            form = view.install
            self.assertEqual(form.destination.value, "")
            self.assertIn("install target must not be empty", form.message)
            before = snapshot_tree(self.lib)
            view.handle("\n")
            self.assertEqual(snapshot_tree(self.lib), before)
            self.assertFalse(self.target.exists())
            text = self.render(app).text()
        self.assertIn("[ Install ]  disabled: type a destination first", text)

    def test_partial_failure_records_what_landed_and_shows_the_banner(self):
        self.save("alpha")
        live_settings = self.save_settings()
        self.add_preset("add", "frontend", "alpha", "--settings", "claude-global")
        with in_sandbox(self):
            view = self.view()
            view.handle("i")
            form = view.install
            form.destination.value = str(self.target)
            form.force.checked = True
            form.sync()
            self.assertIsNotNone(form.plan)
            # The live settings directory turns into a file after the
            # preflight, so the settings write fails once the skills landed.
            shutil.rmtree(live_settings.parent)
            live_settings.parent.write_text("not a directory")
            view.handle("\n")
        self.assertIsNotNone(form.outcome)
        self.assertEqual(form.outcome.code, 1)
        self.assertEqual(form.outcome.installed_skills, ["alpha"])
        self.assertEqual(form.outcome.installed_settings, [])
        self.assertIsNotNone(form.result.banner)
        banner, level = form.result.banner
        self.assertEqual(level, "error")
        self.assertIn("PARTIAL", banner)
        self.assertTrue((self.target / "alpha" / "SKILL.md").is_file())
        install = self.catalog()["presets"][0]["installs"][0]
        self.assertEqual(install["skills_to"], str(self.target))
        self.assertEqual(install["settings"], [])
        lines = " ".join(text for text, _ in form.result.lines)
        self.assertIn("installed: skills at", lines)

    def test_successful_install_shows_the_ledger(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        with in_sandbox(self):
            app = self.app()
            view = app.presets_view
            view.handle("i")
            form = view.install
            form.destination.value = str(self.target)
            form.sync()
            view.handle("\n")
            text = self.render(app).text()
        self.assertEqual(form.outcome.code, 0)
        self.assertTrue((self.target / "alpha" / "SKILL.md").is_file())
        self.assertEqual(
            self.catalog()["presets"][0]["installs"][0]["skills_to"], str(self.target)
        )
        self.assertIn("Installed 1 skills into", text)
        self.assertIn("install ledger:", text)
        self.assertIn("installed: skills at", text)
        self.assertIn("finished; esc closes", text)

    def test_deleted_saved_settings_content_disables_install(self):
        self.save("alpha")
        self.save_settings()
        self.add_preset("add", "frontend", "alpha", "--settings", "claude-global")
        saved = self.lib / self.catalog()["assets"][0]["path"]
        saved.unlink()
        with in_sandbox(self):
            view = self.view()
            view.handle("i")
            form = view.install
            self.assertIsNone(form.plan)
            self.assertIn("setting content: claude-global", form.missing)

    def test_plan_install_refuses_an_empty_path_target(self):
        self.save("alpha")
        with in_sandbox(self):
            catalog = self.catalog()
            with self.assertRaises(Refusal) as caught:
                PRESET.plan_install(self.lib, catalog, [("skill", "alpha")], Path(""))
        self.assertIn("install target must not be empty", str(caught.exception))
        self.assertFalse((self.cwd / "alpha").exists())


class RenderTests(PresetCase):
    def test_master_and_detail_smoke_at_80x24(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        app = self.app()
        text = self.render(app).text()
        for expected in ("NAME", "MEMBERS", "INSTALLED", "frontend", "1 skills", "n new"):
            self.assertIn(expected, text)
        app.handle_key("\n")  # the detail
        text = self.render(app).text()
        for expected in (
            "frontend: 1 skills (alpha)",
            "no installs recorded",
            "members:",
            "MEMBER",
            "IN LIBRARY",
            "saved",
            "esc back",
        ):
            self.assertIn(expected, text)

    def test_empty_presets_show_the_cli_line(self):
        text = self.render(self.app()).text()
        self.assertIn("No presets yet. Create one with: stash-skill preset add", text)

    def test_presets_section_is_reached_from_the_rail(self):
        app = App(self.lib, self.catalog(), theme=Theme(no_color=True))
        app.handle_key("3")
        self.assertEqual(app.section, 2)
        self.assertIs(app.active_screen(), app.presets_view)


if __name__ == "__main__":
    unittest.main()
