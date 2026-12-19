"""Semantic styles for the Workbench.

Screens ask for a meaning ("skill", "error"), never a color. With NO_COLOR,
--no-color or a terminal without colors every token maps to no attribute;
selection stays reverse video so it survives monochrome terminals.
"""

from __future__ import annotations

import curses
import os

PLAIN = "plain"
SELECTED = "selected"
TOKENS = ("accent", "skill", "setting", "ok", "info", "warn", "error")

# One color pair per token, and the foreground each pairs with.
_PAIRS = {token: index + 1 for index, token in enumerate(TOKENS)}
_COLORS = {
    "accent": curses.COLOR_CYAN,
    "skill": curses.COLOR_MAGENTA,
    "setting": curses.COLOR_BLUE,
    "ok": curses.COLOR_GREEN,
    "info": curses.COLOR_CYAN,
    "warn": curses.COLOR_YELLOW,
    "error": curses.COLOR_RED,
}


class Theme:
    """Resolves style names to curses attributes (all zero without color)."""

    def __init__(self, no_color: bool = False) -> None:
        self.no_color = no_color or bool(os.environ.get("NO_COLOR", ""))
        self._attrs: dict[str, int] = {}

    def init_pairs(self) -> None:
        """Create the color pairs; call once after curses is initialized."""
        if self.no_color:
            return
        try:
            if not curses.has_colors():
                return
            curses.start_color()
            try:
                curses.use_default_colors()
            except curses.error:
                pass
            for token, pair in _PAIRS.items():
                curses.init_pair(pair, _COLORS[token], -1)
                self._attrs[token] = curses.color_pair(pair)
        except curses.error:
            self._attrs.clear()

    def attr(self, style: str | None = None) -> int:
        """The curses attribute for a style name (0 for plain and no-color)."""
        if not style or style == PLAIN:
            return 0
        if style == SELECTED:
            return curses.A_REVERSE
        return self._attrs.get(style, 0)
