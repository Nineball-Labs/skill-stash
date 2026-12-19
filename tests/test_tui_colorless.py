"""No-color and no-Unicode behavior: the same text, readable anywhere.

A monochrome terminal keeps only reverse video for selection, and a terminal
whose encoding cannot draw a glyph gets an ASCII stand-in instead of an
exception or a missing character.
"""

import curses
import os
import unittest
from pathlib import Path
from unittest import mock

from tui_helpers import FakeCanvas, add_scripts_path

add_scripts_path()

from stash_tui.app import App  # noqa: E402
from stash_tui.canvas import ASCII_GLYPHS, CursesCanvas, ascii_fallback  # noqa: E402
from stash_tui.theme import PLAIN, SELECTED, TOKENS, Theme  # noqa: E402

LIBRARY = Path("/srv/skill-library")
CATALOG = {
    "skills": [{"name": "alpha"}],
    "assets": [{"name": "claude"}],
    "presets": [{"name": "frontend"}],
}


def render(theme: Theme, width: int = 80, height: int = 24) -> FakeCanvas:
    app = App(LIBRARY, CATALOG, theme=theme)
    canvas = FakeCanvas(width, height, theme)
    app.render(canvas)
    return canvas


class ThemeTests(unittest.TestCase):
    def test_no_color_resolves_every_token_to_zero(self):
        theme = Theme(no_color=True)
        theme.init_pairs()
        for token in TOKENS:
            self.assertEqual(theme.attr(token), 0, token)
        self.assertEqual(theme.attr(PLAIN), 0)
        self.assertEqual(theme.attr(None), 0)

    def test_selection_stays_reverse_video(self):
        self.assertEqual(Theme(no_color=True).attr(SELECTED), curses.A_REVERSE)

    def test_no_color_text_matches_color_text(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": ""}):
            colorless = Theme(no_color=True)
            colored = Theme()
        colored._attrs = {token: index + 1 for index, token in enumerate(TOKENS)}
        plain = render(colorless)
        rich = render(colored)
        self.assertEqual(plain.text(), rich.text())
        for attr in plain.styles():
            self.assertIn(attr, (0, curses.A_REVERSE))
        self.assertTrue(any(attr not in (0, curses.A_REVERSE) for attr in rich.styles()))


class GlyphTests(unittest.TestCase):
    def test_utf8_keeps_the_glyphs(self):
        text = "⬆ update …"
        self.assertEqual(ascii_fallback(text, "utf-8"), text)
        self.assertEqual(ascii_fallback(text, None), text)

    def test_ascii_encoding_gets_the_fallbacks(self):
        self.assertEqual(ascii_fallback("⬆ update", "ascii"), "^ update")
        self.assertEqual(ascii_fallback("a…b", "ascii"), "a...b")
        for glyph in ASCII_GLYPHS:
            self.assertTrue(ascii_fallback(glyph, "utf-8"))
            self.assertTrue(ascii_fallback(glyph, "ascii").isascii())

    def test_unknown_characters_become_a_question_mark(self):
        self.assertEqual(ascii_fallback("café", "ascii"), "caf?")


class FakeWindow:
    """The tiny curses window surface CursesCanvas uses."""

    def __init__(self, height: int = 10, width: int = 40) -> None:
        self.height = height
        self.width = width
        self.writes: list[tuple[int, int, str, int]] = []

    def getmaxyx(self):
        return self.height, self.width

    def addstr(self, y, x, text, attr=0):
        self.writes.append((y, x, text, attr))


class CursesCanvasTests(unittest.TestCase):
    def test_ascii_encoding_is_applied_at_the_drawing_boundary(self):
        window = FakeWindow()
        canvas = CursesCanvas(window, Theme(no_color=True), encoding="ascii")
        canvas.addstr(0, 0, "⬆ update …")
        self.assertEqual(window.writes[0][2], "^ update ...")

    def test_utf8_encoding_is_left_alone(self):
        window = FakeWindow()
        canvas = CursesCanvas(window, Theme(no_color=True), encoding="utf-8")
        canvas.addstr(0, 0, "⬆ update …")
        self.assertEqual(window.writes[0][2], "⬆ update …")

    def test_the_bottom_right_cell_is_never_written(self):
        window = FakeWindow(height=3, width=10)
        canvas = CursesCanvas(window, Theme(no_color=True), encoding="utf-8")
        canvas.addstr(2, 0, "0123456789")
        self.assertEqual(window.writes[0][2], "012345678")  # 9 of 10 cells


if __name__ == "__main__":
    unittest.main()
