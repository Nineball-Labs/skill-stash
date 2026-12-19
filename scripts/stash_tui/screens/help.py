"""The help overlay: every binding from keys.py, grouped by context."""

from __future__ import annotations

import curses

from ..keys import CONTEXTS, KEYMAP
from ..layout import Rect
from ..screens.base import Screen
from ..widgets import Pager, centered, clip

TITLES = {
    "global": "Global",
    "rail": "Section rail",
    "table": "Tables",
    "detail": "Detail view",
    "presets": "Presets",
    "setup": "Setup",
    "system": "System section",
    "doctor": "Doctor",
    "update": "Update",
    "form": "Forms",
    "dialog": "Dialogs",
    "help": "Help",
}


def keymap_lines(keymap: dict) -> list[str]:
    """The keymap as readable lines: a title per context, one line per binding."""
    lines: list[str] = []
    for context in CONTEXTS:
        lines.append(TITLES.get(context, context.replace("_", " ").title()))
        lines.extend(f"  {keys:<16} {action}" for keys, action in keymap[context])
        lines.append("")
    return lines


class HelpOverlay(Screen):
    """The full keymap in a pager; ? and esc close it."""

    title = "Help"

    def __init__(self) -> None:
        self.pager = Pager(keymap_lines(KEYMAP))
        self.closed = False

    def handle(self, key) -> None:
        if key in ("?", "\x1b"):
            self.closed = True
        elif key in ("j", curses.KEY_DOWN):
            self.pager.scroll(1)
        elif key in ("k", curses.KEY_UP):
            self.pager.scroll(-1)
        elif key in (" ", "f", curses.KEY_NPAGE):
            self.pager.page(1)
        elif key in ("b", curses.KEY_PPAGE):
            self.pager.page(-1)
        elif key in ("g", curses.KEY_HOME):
            self.pager.home()
        elif key in ("G", curses.KEY_END):
            self.pager.end()

    def hints(self) -> str:
        return " ?/esc close  j/k scroll  space page "

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        box = centered(rect, min(rect.width, 76), rect.height)
        if box.width < 6 or box.height < 3:
            return
        canvas.box(box)
        canvas.addstr(
            box.y,
            box.x + 2,
            clip(" Help  (every context; ? or esc closes) ", max(0, box.width - 4)),
            "accent",
        )
        self.pager.render(
            canvas, Rect(box.y + 1, box.x + 2, box.height - 2, max(1, box.width - 4))
        )
