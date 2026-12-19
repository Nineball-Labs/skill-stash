"""The help overlay: every keys.py context renders, pages and dismisses."""

from __future__ import annotations

import unittest
from pathlib import Path

from tui_helpers import FakeCanvas, add_scripts_path

add_scripts_path()

from stash_tui.app import App  # noqa: E402
from stash_tui.keys import CONTEXTS, KEYMAP  # noqa: E402
from stash_tui.layout import Rect  # noqa: E402
from stash_tui.screens.help import TITLES, HelpOverlay  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402

LIBRARY = Path("/srv/skill-library")


def make_app() -> App:
    return App(LIBRARY, {}, theme=Theme(no_color=True))


def render(app: App, width: int = 80, height: int = 24) -> FakeCanvas:
    canvas = FakeCanvas(width, height, app.theme)
    app.render(canvas)
    return canvas


class HelpTests(unittest.TestCase):
    def test_question_mark_opens_and_question_mark_or_esc_closes(self):
        app = make_app()
        app.handle_key("?")
        self.assertIsInstance(app.modals[-1], HelpOverlay)
        self.assertIn("Help", render(app).text())
        app.handle_key("?")
        self.assertEqual(app.modals, [])
        app.handle_key("?")
        app.handle_key("\x1b")
        self.assertEqual(app.modals, [])

    def test_every_context_group_renders(self):
        overlay = HelpOverlay()
        canvas = FakeCanvas(100, 100)
        overlay.render(canvas, Rect(0, 0, 100, 100))
        text = canvas.text()
        for context in CONTEXTS:
            self.assertIn(TITLES[context], text, context)

    def test_the_overlay_fits_and_pages_at_80x24(self):
        app = make_app()
        app.handle_key("?")
        overlay = app.modals[-1]
        render(app)  # lays the pager out for the pane
        self.assertGreater(len(overlay.pager.lines), overlay.pager.height)
        app.handle_key(" ")
        self.assertGreater(overlay.pager.offset, 0)
        app.handle_key("g")
        self.assertEqual(overlay.pager.offset, 0)
        app.handle_key("G")
        self.assertGreater(overlay.pager.offset, 0)

    def test_the_keymap_covers_every_screen(self):
        for context in (
            "global", "rail", "table", "detail", "presets", "setup",
            "system", "doctor", "update", "form", "dialog", "help",
        ):
            self.assertIn(context, KEYMAP)
            self.assertTrue(KEYMAP[context], context)
        setup_keys = " ".join(keys for keys, _ in KEYMAP["setup"])
        self.assertIn("left / right", setup_keys)
        self.assertIn("m", setup_keys)
        for context, bindings in KEYMAP.items():
            for keys, action in bindings:
                self.assertTrue(keys and action, context)


if __name__ == "__main__":
    unittest.main()
