"""Drawing surfaces for the Workbench: a small interface plus a curses one.

Every screen draws through Canvas, so screen logic can be tested with a fake
canvas and never needs a terminal.
"""

from __future__ import annotations

import curses
import sys

from .layout import Rect

# What to draw instead of a character the terminal encoding cannot represent.
ASCII_GLYPHS = {
    "⬆": "^",
    "⬇": "v",
    "←": "<-",
    "→": "->",
    "↑": "^",
    "↓": "v",
    "…": "...",
    "•": "*",
}


def ascii_fallback(text: str, encoding: str | None) -> str:
    """text with unsupported glyphs replaced, for terminals without Unicode."""
    if not encoding:
        return text
    try:
        text.encode(encoding)
        return text
    except (UnicodeEncodeError, LookupError):
        for glyph, replacement in ASCII_GLYPHS.items():
            text = text.replace(glyph, replacement)
        # Anything else the encoding still cannot take becomes a plain ?.
        return text.encode(encoding, "replace").decode(encoding, "replace")


class Canvas:
    """The drawing interface every screen renders through."""

    def size(self) -> tuple[int, int]:
        """The surface size as (width, height)."""
        raise NotImplementedError

    def attr(self, style: str | None) -> int:
        """The backend attribute for a style name."""
        raise NotImplementedError

    def addstr(self, y: int, x: int, text: str, style: str | None = None) -> None:
        """Write text at (y, x) with a style name."""
        raise NotImplementedError

    def fill(self, rect: Rect, char: str = " ", style: str | None = None) -> None:
        """Fill rect with char."""
        raise NotImplementedError

    def box(self, rect: Rect, style: str | None = None) -> None:
        """Draw a border around rect."""
        raise NotImplementedError


class CursesCanvas(Canvas):
    """A Canvas over a curses window."""

    def __init__(self, window, theme, encoding: str | None = None) -> None:
        self.window = window
        self.theme = theme
        self.encoding = encoding if encoding is not None else getattr(sys.stdout, "encoding", None)

    def size(self) -> tuple[int, int]:
        height, width = self.window.getmaxyx()
        return width, height

    def attr(self, style: str | None) -> int:
        return self.theme.attr(style)

    def addstr(self, y: int, x: int, text: str, style: str | None = None) -> None:
        width, height = self.size()
        if not text or not 0 <= y < height or x < 0 or x >= width:
            return
        limit = width - x
        if y == height - 1:
            limit -= 1  # the bottom-right cell cannot be written
        text = ascii_fallback(text, self.encoding)[: max(0, limit)]
        if not text:
            return
        try:
            self.window.addstr(y, x, text, self.attr(style))
        except curses.error:
            pass  # a write at the very edge of the window

    def fill(self, rect: Rect, char: str = " ", style: str | None = None) -> None:
        if rect.empty:
            return
        row = char * rect.width
        for y in range(rect.y, rect.bottom):
            self.addstr(y, rect.x, row, style)

    def box(self, rect: Rect, style: str | None = None) -> None:
        if rect.width < 2 or rect.height < 2:
            return
        edge = "+" + "-" * (rect.width - 2) + "+"
        self.addstr(rect.y, rect.x, edge, style)
        for y in range(rect.y + 1, rect.bottom - 1):
            self.addstr(y, rect.x, "|", style)
            self.addstr(y, rect.right - 1, "|", style)
        self.addstr(rect.bottom - 1, rect.x, edge, style)
