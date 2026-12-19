"""Responsive acceptance: every screen renders at 80x24 and 120x30.

FakeCanvas refuses any write outside the surface, so a render that raises
here is exactly a screen that would clip or crash on that terminal size. The
smaller sizes must show the "Terminal too small" line instead.
"""

from __future__ import annotations

import curses
import unittest

from helpers import SandboxCase
from tui_helpers import SCRIPTS, FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

import stash_common as common  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.layout import Rect  # noqa: E402
from stash_tui.screens.help import HelpOverlay  # noqa: E402
from stash_tui.screens.import_settings import ImportSettingsForm  # noqa: E402
from stash_tui.screens.presets import PresetForm, PresetInstallForm  # noqa: E402
from stash_tui.screens.save_skill import SaveSkillForm  # noqa: E402
from stash_tui.screens.setup import PreviewDialog  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402
from stash_tui.widgets import ConfirmDialog, centered  # noqa: E402

SIZES = ((80, 24), (120, 30))


def canvas_for(app: App, width: int, height: int) -> FakeCanvas:
    canvas = FakeCanvas(width, height, app.theme)
    app.render(canvas)
    return canvas


class ResponsiveCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"
        self.project = self.tmp / "project"
        self.project.mkdir()

    def seed(self) -> dict:
        """A saved skill, a saved setting and a preset, through the real CLI."""
        skill = self.make_skill(self.tmp / "src", "alpha")
        saved = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(saved.code, 0, saved.err)
        settings = self.tmp / "settings.json"
        settings.write_text('{"theme": "dark"}\n')
        imported = self.import_settings(str(settings), "--name", "claude", "--library-dir", str(self.lib))
        self.assertEqual(imported.code, 0, imported.err)
        preset = self.preset("add", "frontend", "alpha", "--settings", "claude", "--library-dir", str(self.lib))
        self.assertEqual(preset.code, 0, preset.err)
        return common.load_catalog(self.lib)

    def app(self, catalog: dict | None = None) -> App:
        return App(self.lib, catalog if catalog is not None else {}, theme=Theme(no_color=True))

    def assert_renders(self, app: App, expected: str, width: int = 80, height: int = 24) -> FakeCanvas:
        canvas = canvas_for(app, width, height)
        self.assertIn(expected, canvas.text())
        return canvas


class SmallTerminalTests(ResponsiveCase):
    def test_79x23_and_80x23_show_the_too_small_line(self):
        app = self.app()
        for width, height in ((79, 23), (80, 23), (79, 24)):
            with self.subTest(size=(width, height)):
                text = canvas_for(app, width, height).text()
                self.assertIn("Terminal too small", text)
                self.assertIn("80x24", text)

    def test_80x24_is_usable(self):
        app = self.app()
        text = canvas_for(app, 80, 24).text()
        self.assertNotIn("Terminal too small", text)
        self.assertIn("stash-skill", text)


class FrameResponsiveTests(ResponsiveCase):
    def test_every_section_renders_at_both_sizes(self):
        catalog = self.seed()
        for width, height in SIZES:
            for section, label in enumerate(("Library", "Save", "Presets", "Setup", "System")):
                with self.subTest(size=(width, height), section=label):
                    app = self.app(catalog)
                    app.handle_key(str(section + 1))
                    self.assert_renders(app, label, width, height)
                    app.handle_key("\t")  # the pane
                    self.assert_renders(app, label, width, height)

    def test_library_detail_scrolls_at_80x24(self):
        catalog = self.seed()
        app = self.app(catalog)
        app.handle_key("\t")
        app.handle_key("\n")  # the first saved item
        text = canvas_for(app, 80, 24).text()
        self.assertIn("alpha", text)
        for _ in range(60):
            app.handle_key("j")
        text = canvas_for(app, 80, 24).text()
        self.assertIn("esc", text)  # the footer stays usable after scrolling

    def test_help_overlay_scrolls_to_its_last_context(self):
        app = self.app()
        app.handle_key("?")
        overlay = app.modals[-1]
        self.assertIsInstance(overlay, HelpOverlay)
        canvas_for(app, 80, 24)
        overlay.handle("G")
        text = canvas_for(app, 80, 24).text()
        self.assertIn("Help", text)
        self.assertIn("close", text)

    def test_modals_are_centered_in_the_pane(self):
        self.assertEqual(centered(Rect(0, 0, 30, 120), 76, 20), Rect(5, 22, 20, 76))
        self.assertEqual(centered(Rect(0, 0, 5, 10), 76, 20), Rect(0, 0, 5, 10))

    def test_forms_and_dialogs_render_at_both_sizes(self):
        catalog = self.seed()
        for width, height in SIZES:
            with self.subTest(size=(width, height)):
                app = self.app(catalog)
                app.push_modal(SaveSkillForm(app))
                self.assert_renders(app, "Save a skill", width, height)
                app.pop_modal()
                app.push_modal(ImportSettingsForm(app))
                self.assert_renders(app, "Import settings", width, height)
                app.pop_modal()
                app.push_modal(ConfirmDialog("Remove preset 'frontend'?", "Its 1 install record is removed too.", options=("Remove", "Cancel")))
                self.assert_renders(app, "Remove preset", width, height)
                app.pop_modal()
                app.push_modal(HelpOverlay())
                self.assert_renders(app, "every context", width, height)


class SandboxScreensTests(ResponsiveCase):
    def test_presets_forms_render_at_both_sizes(self):
        catalog = self.seed()
        for width, height in SIZES:
            with self.subTest(size=(width, height)):
                with in_sandbox(self):
                    app = self.app(catalog)
                    view = app.presets_view
                    form = PresetForm(app)
                    app.push_modal(form)
                    self.assert_renders(app, "New preset", width, height)
                    app.pop_modal()
                    install = PresetInstallForm(app, "frontend")
                    view.install = install
                    install.destination.value = str(self.tmp / "target")
                    install.sync()
                    app.section = 2
                    app.focus = "pane"
                    self.assert_renders(app, "Install preset", width, height)
                    view.install = None

    def test_setup_steps_render_at_both_sizes(self):
        for width, height in SIZES:
            with self.subTest(size=(width, height)):
                with in_sandbox(self):
                    app = self.app()
                    view = app.setup_view
                    view.project.value = str(self.project)
                    view.load_project()
                    app.section = 3
                    app.focus = "pane"
                    self.assert_renders(app, "step 1 of 3: Profile", width, height)
                    view.models = {role["id"]: "prov/mid" for role in view.roles}
                    view.rebuild_models()
                    view.handle(curses.KEY_RIGHT)
                    self.assert_renders(app, "step 2 of 3: Models", width, height)
                    view.handle(curses.KEY_RIGHT)
                    self.assert_renders(app, "step 3 of 3: Install", width, height)
                    preview = PreviewDialog({"project": str(self.project), "profile": {}})
                    app.push_modal(preview)
                    self.assert_renders(app, "Preview JSON", width, height)

    def test_doctor_and_update_render_at_both_sizes(self):
        for width, height in SIZES:
            with self.subTest(size=(width, height)):
                with in_sandbox(self):
                    app = self.app()
                    app.handle_key("5")
                    app.handle_key("\t")  # the pane: Doctor loads
                    canvas = canvas_for(app, width, height)
                    self.assertIn("Doctor", canvas.text())
                    app.handle_key("]")  # Update
                    self.assertIn("Update", canvas_for(app, width, height).text())


class MouseTests(unittest.TestCase):
    def test_no_mouse_handling_anywhere(self):
        source = "\n".join(path.read_text() for path in (SCRIPTS / "stash_tui").rglob("*.py"))
        self.assertNotIn("mousemask", source)
        self.assertNotIn("getmouse", source)
        self.assertNotIn("curses.mouse", source)


if __name__ == "__main__":
    unittest.main()
