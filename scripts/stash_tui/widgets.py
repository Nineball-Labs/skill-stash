"""Small reusable widgets for Workbench screens: table, pager, banner, dialog.

Everything draws through a Canvas, so widgets render the same under curses and
under the tests' FakeCanvas. Screens own their state; widgets only draw and
answer the few questions a screen asks about them.
"""

from __future__ import annotations

import curses
from dataclasses import dataclass

from .layout import Rect
from .screens.base import Screen
from .theme import SELECTED

ENTER_KEYS = ("\n", "\r", curses.KEY_ENTER)
LEFT_KEYS = ("h", "a", curses.KEY_LEFT)
RIGHT_KEYS = ("l", "d", curses.KEY_RIGHT)


def clip(text: str, width: int) -> str:
    """text cut to width (nothing when width is not positive)."""
    return text[:width] if width > 0 else ""


def wrap_line(line: str, width: int) -> list[str]:
    """Wrap one line to width, splitting words longer than a whole line."""
    if width <= 0:
        return []
    if not line:
        return [""]
    chunks = []
    while len(line) > width:
        cut = line.rfind(" ", 0, width + 1)
        if cut <= 0:
            cut = width
        chunks.append(line[:cut])
        line = line[cut:]
        if line.startswith(" "):
            line = line[1:]
    chunks.append(line)
    return chunks


def wrap_lines(lines, width: int) -> list[str]:
    """Wrap every line, expanding tabs first."""
    wrapped = []
    for line in lines:
        wrapped.extend(wrap_line(line.expandtabs(4), width))
    return wrapped


@dataclass
class Row:
    """One table row: cells, an optional ref to what it shows, and a style."""

    cells: tuple[str, ...]
    ref: object = None
    selectable: bool = True
    style: str | None = None


class Table:
    """A scrolling table with a selectable row and non-selectable headers."""

    def __init__(self, headers, rows=None, weights=None) -> None:
        self.headers = tuple(headers)
        self.weights = tuple(weights or (1,) * len(self.headers))
        self.rows: list[Row] = list(rows or ())
        self.selected = 0
        self.offset = 0
        self._ensure_selection()

    # ---- rows ----------------------------------------------------------

    def _ensure_selection(self) -> None:
        if not self.rows:
            self.selected = 0
            return
        if self.rows[self.selected].selectable:
            return
        for index in range(self.selected + 1, len(self.rows)):
            if self.rows[index].selectable:
                self.selected = index
                return
        for index in range(self.selected - 1, -1, -1):
            if self.rows[index].selectable:
                self.selected = index
                return

    def set_rows(self, rows, keep=None) -> None:
        """Replace the rows, keeping the selection on keep when it survives."""
        self.rows = list(rows)
        self.selected = 0
        if keep is not None:
            for index, row in enumerate(self.rows):
                if row.selectable and row.ref == keep:
                    self.selected = index
                    break
        self._ensure_selection()
        self.offset = 0

    def move(self, delta: int) -> None:
        """Move the selection by delta selectable rows, stopping at the ends."""
        step = 1 if delta > 0 else -1
        index = self.selected
        for _ in range(abs(delta)):
            candidate = index + step
            while 0 <= candidate < len(self.rows) and not self.rows[candidate].selectable:
                candidate += step
            if not 0 <= candidate < len(self.rows):
                break
            index = candidate
        self.selected = index

    def selected_row(self) -> Row | None:
        if not self.rows or not self.rows[self.selected].selectable:
            return None
        return self.rows[self.selected]

    # ---- rendering -----------------------------------------------------

    def widths(self, total: int) -> list[int]:
        count = len(self.headers)
        if total <= 0 or count == 0:
            return [0] * count
        if total < count:
            return [1] * total + [0] * (count - total)
        scale = sum(self.weights)
        widths = [max(1, total * weight // scale) for weight in self.weights]
        widths[-1] += total - sum(widths)
        return widths

    @staticmethod
    def _cell(text: str, width: int) -> str:
        return text[:width].ljust(width) if width > 0 else ""

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        widths = self.widths(rect.width)
        y = rect.y
        canvas.addstr(y, rect.x, clip("".join(
            self._cell(title, width) for title, width in zip(self.headers, widths)
        ), rect.width), "accent")
        y += 1
        if y < rect.bottom:
            canvas.addstr(y, rect.x, clip("-" * rect.width, rect.width))
            y += 1
        visible = rect.bottom - y
        if visible <= 0:
            return
        if self.selected < self.offset:
            self.offset = self.selected
        if self.selected >= self.offset + visible:
            self.offset = self.selected - visible + 1
        for index in range(self.offset, min(len(self.rows), self.offset + visible)):
            row = self.rows[index]
            text = "".join(
                self._cell(cell, width) for cell, width in zip(row.cells, widths)
            )
            style = SELECTED if index == self.selected and row.selectable else row.style
            canvas.addstr(y, rect.x, clip(text, rect.width), style)
            y += 1


class Pager:
    """Wrapped, paged text with a page indicator."""

    def __init__(self, lines=None) -> None:
        self.raw: list[str] = list(lines or ())
        self.lines: list[str] = []
        self.width = 0
        self.height = 1
        self.offset = 0

    def set_lines(self, lines) -> None:
        self.raw = list(lines)
        self.lines = []
        self.width = 0
        self.offset = 0

    def layout(self, width: int, height: int) -> None:
        self.height = max(1, height)
        if width != self.width:
            self.width = width
            self.lines = wrap_lines(self.raw, width)
        self.clamp()

    def clamp(self) -> None:
        self.offset = max(0, min(self.offset, max(0, len(self.lines) - self.height)))

    def scroll(self, delta: int) -> None:
        self.offset += delta
        self.clamp()

    def page(self, delta: int) -> None:
        self.scroll(delta * self.height)

    def home(self) -> None:
        self.offset = 0

    def end(self) -> None:
        self.offset = max(0, len(self.lines) - self.height)

    def pages(self) -> int:
        return max(1, (len(self.lines) + self.height - 1) // self.height)

    def page_index(self) -> int:
        return min(self.pages(), self.offset // self.height + 1)

    def indicator(self) -> str:
        return f"{self.page_index()}/{self.pages()}"

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        height = rect.height - 1 if rect.height >= 2 else rect.height
        self.layout(rect.width, max(1, height))
        for index, line in enumerate(self.lines[self.offset:self.offset + height]):
            canvas.addstr(rect.y + index, rect.x, clip(line, rect.width))
        if rect.height >= 2:
            text = f" {self.indicator()} "
            x = rect.right - len(text)
            if x >= rect.x:
                canvas.addstr(rect.bottom - 1, x, text, "accent")


class Banner:
    """Short messages shown above a screen's main content, one per row."""

    def __init__(self) -> None:
        self.entries: list[tuple[str, str]] = []

    def set(self, message: str, level: str = "info") -> None:
        self.entries = [(level, message)]

    def add(self, message: str, level: str = "info") -> None:
        self.entries.append((level, message))

    def clear(self) -> None:
        self.entries.clear()

    @property
    def message(self) -> str:
        return self.entries[-1][1] if self.entries else ""

    def render(self, canvas, rect) -> int:
        """Draw what fits; return how many rows were used."""
        drawn = 0
        for level, message in self.entries:
            if drawn >= rect.height:
                break
            canvas.addstr(rect.y + drawn, rect.x, clip(f" {message}", rect.width), level)
            drawn += 1
        return drawn


class ConfirmDialog(Screen):
    """A modal question with options; the cursor starts where the caller says.

    handle() records the chosen option's label in choice (None until chosen).
    Enter picks the option under the cursor, y the first one, and n/esc the
    option labelled "Cancel" (or None when there is none).
    """

    def __init__(self, title: str, message="", options=("Confirm", "Cancel"), default=None) -> None:
        self.title = title
        self.message = [message] if isinstance(message, str) else list(message)
        self.options = list(options)
        self.cursor = len(self.options) - 1 if default is None else default
        self.cursor = max(0, min(self.cursor, len(self.options) - 1))
        self.choice: str | None = None

    def cancel_label(self) -> str | None:
        return next((option for option in self.options if option.lower() == "cancel"), None)

    def handle(self, key) -> None:
        if self.choice is not None:
            return
        if key in ENTER_KEYS:
            self.choice = self.options[self.cursor]
        elif key in RIGHT_KEYS or key == "\t":
            self.cursor = (self.cursor + 1) % len(self.options)
        elif key in LEFT_KEYS:
            self.cursor = (self.cursor - 1) % len(self.options)
        elif key in ("y", "Y"):
            self.choice = self.options[0]
        elif key in ("n", "N", "\x1b"):
            self.choice = self.cancel_label()

    def height(self, width: int) -> int:
        inner = max(1, width - 4)
        content = 1 + 1 + len(wrap_lines(self.message, inner)) + 1 + len(self.options)
        return content + 2

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        width = min(rect.width, 64)
        height = min(rect.height, self.height(width))
        x = rect.x + max(0, (rect.width - width) // 2)
        y = rect.y + max(0, (rect.height - height) // 2)
        box = Rect(y, x, height, width)
        canvas.box(box)
        inner = max(1, width - 4)
        lines: list[tuple[str, str | None]] = [(clip(self.title, inner), "accent")]
        lines.append(("", None))
        lines += [(line, None) for line in wrap_lines(self.message, inner)]
        lines.append(("", None))
        for index, option in enumerate(self.options):
            marker = ">" if index == self.cursor else " "
            lines.append((clip(f"{marker} [ {option} ]", inner), SELECTED if index == self.cursor else None))
        for offset, (text, style) in enumerate(lines):
            row = box.y + 1 + offset
            if row >= box.bottom - 1:
                break
            canvas.addstr(row, box.x + 2, clip(text, inner), style)
