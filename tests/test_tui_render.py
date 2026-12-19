"""The Workbench frame renders through a fake canvas: layout, state, color."""

import curses
import os
import unittest
from pathlib import Path
from unittest import mock

from tui_helpers import FakeCanvas, OutOfBounds, add_scripts_path

add_scripts_path()

from stash_tui.app import App  # noqa: E402
from stash_tui.layout import layout  # noqa: E402
from stash_tui.screens.base import Screen  # noqa: E402
from stash_tui.screens.import_settings import ImportSettingsForm  # noqa: E402
from stash_tui.screens.save_skill import SaveSkillForm  # noqa: E402
from stash_tui.theme import PLAIN, SELECTED, TOKENS, Theme  # noqa: E402

LIBRARY = Path("/srv/skill-library")
CATALOG = {
    "skills": [{"name": "alpha"}, {"name": "beta"}],
    "assets": [{"name": "claude"}],
    "presets": [{"name": "frontend"}],
}


def make_app(**kwargs) -> App:
    kwargs.setdefault("theme", Theme(no_color=True))
    return App(LIBRARY, CATALOG, **kwargs)


def render(app: App, width: int = 80, height: int = 24) -> FakeCanvas:
    canvas = FakeCanvas(width, height, app.theme)
    app.render(canvas)
    return canvas


class LayoutTests(unittest.TestCase):
    def test_too_small_needs_80x24(self):
        self.assertTrue(layout(79, 24).too_small)
        self.assertTrue(layout(80, 23).too_small)
        self.assertFalse(layout(80, 24).too_small)
        self.assertFalse(layout(100, 24).too_small)

    def test_rail_collapses_below_100_columns(self):
        narrow = layout(99, 30)
        self.assertTrue(narrow.rail_collapsed)
        self.assertEqual(narrow.rail.width, 0)
        self.assertEqual(narrow.pane.x, 0)
        self.assertGreater(narrow.header.height, 1)
        wide = layout(100, 24)
        self.assertFalse(wide.rail_collapsed)
        self.assertGreater(wide.rail.width, 0)
        self.assertEqual(wide.pane.x, wide.rail.width)

    def test_regions_tile_the_frame(self):
        frame = layout(100, 24)
        self.assertEqual(frame.header.y, 0)
        self.assertEqual(frame.footer.bottom, 24)
        self.assertEqual(frame.rail.y, frame.header.bottom)
        self.assertEqual(frame.pane.right, 100)
        self.assertEqual(frame.pane.height, frame.rail.height)


class FrameTests(unittest.TestCase):
    def test_frame_at_80x24(self):
        canvas = render(make_app())
        text = canvas.text()
        self.assertIn("stash-skill", text)
        self.assertIn("skill-library", text)
        for label in ("Library", "Save", "Presets", "Setup", "System"):
            self.assertIn(label, text)
        self.assertIn("q quit", text)
        self.assertIn("tab", text)
        self.assertIn("2 skills", text)
        self.assertIn("1 settings", text)
        self.assertIn("1 presets", text)

    def test_rail_is_rendered_when_wide(self):
        text = render(make_app(), 100, 24).text()
        for label in ("Library", "Save", "Presets", "Setup", "System"):
            self.assertIn(label, text)

    def test_section_and_focus_state(self):
        app = make_app()
        app.handle_key("3")
        self.assertEqual(app.section, 2)
        app.handle_key("\t")
        self.assertEqual(app.focus, "pane")
        app.handle_key("\t")
        self.assertEqual(app.focus, "rail")
        app.handle_key("j")
        self.assertEqual(app.section, 3)
        app.handle_key("k")
        self.assertEqual(app.section, 2)
        app.handle_key("1")
        self.assertEqual(app.section, 0)

    def test_number_keys_switch_the_rendered_section(self):
        app = make_app()
        app.handle_key("5")
        self.assertEqual(app.section, 4)
        self.assertIn("System", render(app).text())

    def test_error_banner_and_update_badge_slots(self):
        app = make_app()
        app.error = "Catalog is unreadable"
        app.update_badge = "update ready"
        canvas = render(app)
        text = canvas.text()
        self.assertIn("Catalog is unreadable", text)
        self.assertIn("update ready", text)
        self.assertIn("error", [style for _, style in canvas.cells.values()])

    def test_too_small_message(self):
        self.assertIn("too small", render(make_app(), 40, 10).text())

    def test_a_zero_sized_canvas_renders_nothing(self):
        for width, height in ((0, 0), (0, 24), (80, 0)):
            with self.subTest(width=width, height=height):
                make_app().render(FakeCanvas(width, height))

    def test_footer_leaves_the_bottom_right_cell_blank(self):
        app = make_app()
        app.show_toast("T" * 20)
        canvas = render(app)
        # The toast is right-aligned at column 78; the last cell is only the
        # fill's blank, never a footer write (which a real terminal drops).
        self.assertEqual(canvas.cells[(23, 78)], ("T", "accent"))
        self.assertEqual(canvas.cells[(23, 79)], (" ", None))
        self.assertIn("q quit", canvas.line(23))

    def test_out_of_bounds_write_is_rejected(self):
        canvas = FakeCanvas(10, 3)
        with self.assertRaises(OutOfBounds):
            canvas.addstr(0, 8, "abc")
        with self.assertRaises(OutOfBounds):
            canvas.addstr(3, 0, "a")

    def test_toast_expires_with_injected_clock(self):
        now = [100.0]
        app = make_app(clock=lambda: now[0])
        app.show_toast("Saved", seconds=5)
        self.assertTrue(app.toast_active())
        now[0] += 6
        self.assertFalse(app.toast_active())

    def test_toast_queue_shows_each_message_until_it_expires(self):
        now = [0.0]
        app = make_app(clock=lambda: now[0])
        app.show_toast("first", seconds=5)
        app.show_toast("second", seconds=10)
        self.assertEqual(app.toast, "first")
        now[0] = 6.0
        self.assertEqual(app.toast, "second")
        now[0] = 11.0
        self.assertEqual(app.toast, "")
        self.assertFalse(app.toast_active())

    def test_quit_needs_confirmation_for_a_dirty_form(self):
        app = make_app()
        app.dirty = True
        answers = [False, True]
        app.confirm_unsaved = lambda: answers.pop(0)
        app.handle_key("q")
        self.assertTrue(app.running)
        app.handle_key("\x03")
        self.assertFalse(app.running)

    def test_quit_immediately_when_clean(self):
        app = make_app()
        app.handle_key("q")
        self.assertFalse(app.running)

    def test_save_section_opens_the_save_and_import_forms(self):
        app = make_app()
        app.handle_key("2")
        self.assertEqual(app.section, 1)
        self.assertIs(app.active_screen(), app.save_view)
        for width in (80, 100):
            text = render(app, width).text()
            self.assertIn("Save a skill", text)
            self.assertIn("Import settings", text)
        app.handle_key("\t")  # focus the pane
        app.handle_key("\n")
        self.assertIsInstance(app.modals[-1], SaveSkillForm)
        app.handle_key("\x1b")  # a clean form closes and is popped
        self.assertEqual(app.modals, [])
        app.handle_key("j")
        app.handle_key("\n")
        self.assertIsInstance(app.modals[-1], ImportSettingsForm)

    def test_modal_stack_receives_keys_and_renders(self):
        class Stub(Screen):
            def __init__(self):
                self.keys = []

            def handle(self, key):
                self.keys.append(key)

            def render(self, canvas, rect):
                canvas.addstr(rect.y, rect.x, "stub modal")

        app = make_app()
        stub = Stub()
        app.push_modal(stub)
        app.handle_key("x")
        self.assertEqual(stub.keys, ["x"])
        self.assertIn("stub modal", render(app).text())
        app.pop_modal()
        self.assertEqual(app.modals, [])


class ColorTests(unittest.TestCase):
    def test_no_color_zeroes_every_token(self):
        theme = Theme(no_color=True)
        theme.init_pairs()  # a no-op: no terminal is initialized here
        for token in TOKENS:
            self.assertEqual(theme.attr(token), 0, token)
        self.assertEqual(theme.attr(PLAIN), 0)
        self.assertEqual(theme.attr(None), 0)

    def test_no_color_environment_variable(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            theme = Theme()
            for token in TOKENS:
                self.assertEqual(theme.attr(token), 0, token)

    def test_terminal_without_colors_keeps_tokens_plain(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            theme = Theme()
            with mock.patch("curses.has_colors", return_value=False):
                theme.init_pairs()
        for token in TOKENS:
            self.assertEqual(theme.attr(token), 0, token)

    def test_selection_is_reverse_not_color(self):
        self.assertEqual(Theme(no_color=True).attr(SELECTED), curses.A_REVERSE)

    def test_init_pairs_resolves_every_token_to_a_color_attribute(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            theme = Theme()
        with (
            mock.patch("curses.has_colors", return_value=True),
            mock.patch("curses.start_color"),
            mock.patch("curses.use_default_colors"),
            mock.patch("curses.init_pair") as init_pair,
            mock.patch("curses.color_pair", side_effect=lambda pair: pair * 8),
        ):
            theme.init_pairs()
        attrs = [theme.attr(token) for token in TOKENS]
        self.assertTrue(all(attrs), attrs)
        self.assertEqual(len(set(attrs)), len(TOKENS))
        self.assertEqual(init_pair.call_count, len(TOKENS))

    def test_text_is_unchanged_without_color(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            no_color = make_app(theme=Theme(no_color=True))
            default = make_app(theme=Theme())
        # Seed real attributes: without a terminal init_pairs resolves every
        # token to 0, and comparing two all-zero themes proves nothing.
        default.theme._attrs = {
            token: index + 1 for index, token in enumerate(TOKENS)
        }
        canvas = render(no_color)
        colored = render(default)
        self.assertEqual(canvas.text(), colored.text())
        for attr in canvas.styles():
            self.assertIn(attr, (0, curses.A_REVERSE))
        self.assertTrue(
            any(attr not in (0, curses.A_REVERSE) for attr in colored.styles()),
            "the seeded color attributes never reached the canvas",
        )


if __name__ == "__main__":
    unittest.main()
