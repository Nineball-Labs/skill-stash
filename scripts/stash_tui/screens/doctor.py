"""The System Doctor: the CLI report grouped by level, filterable and jumpable.

The report is doctor.py's own build_report, so levels, messages and the exit
code match ``stash-skill doctor``; its refs lead to the Library or Presets
detail. The JSON dialog is exactly what ``doctor --json`` prints.
"""

from __future__ import annotations

import curses
import json

from ..bridge import load as load_cli
from ..layout import Rect
from ..screens.base import Screen
from ..widgets import ENTER_KEYS, Pager, Row, Table, centered, clip


def cli_doctor():
    """The doctor CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_doctor")


class JsonDialog(Screen):
    """Read-only JSON of the whole report (the same text as ``doctor --json``)."""

    title = "Doctor report JSON"

    def __init__(self, report) -> None:
        self.text = json.dumps(report.as_dict(), indent=2, sort_keys=True)
        self.pager = Pager(self.text.splitlines())
        self.closed = False

    def handle(self, key) -> None:
        if key == "\x1b":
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
        return " j/k scroll  space page  esc close "

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        height = min(rect.height, max(6, min(24, len(self.pager.raw) + 3)))
        box = centered(rect, min(rect.width, 72), height)
        if box.width < 6 or box.height < 3:
            return
        canvas.box(box)
        canvas.addstr(
            box.y + 1,
            box.x + 2,
            clip(f" {self.title} (read-only; esc closes)", max(0, box.width - 4)),
            "accent",
        )
        self.pager.render(
            canvas, Rect(box.y + 2, box.x + 2, max(0, box.height - 3), max(1, box.width - 4))
        )


class DoctorView(Screen):
    """The Doctor tab: the report table, filters and the JSON dialog."""

    title = "Doctor"

    def __init__(self, app) -> None:
        self.app = app
        self.loaded = False
        self.report = None
        self.table = Table(("MESSAGE",))
        self.level: str | None = None
        self.query = ""
        self.mode = "table"

    # ---- state ---------------------------------------------------------

    def ensure_loaded(self) -> None:
        """Run the checks once, on demand: they read HOME and the checkout."""
        if self.loaded:
            return
        self.report = cli_doctor().build_report(self.app.library)
        self.loaded = True
        self.rebuild()

    def levels(self) -> tuple[str, ...]:
        """The CLI's own level order."""
        return cli_doctor().LEVELS

    def exit_code(self) -> int:
        return 1 if self.report is not None and self.report.errors() else 0

    def counts(self) -> dict[str, int]:
        if self.report is None:
            return {level: 0 for level in self.levels()}
        return {level: len(self.report.lines[level]) for level in self.levels()}

    def matches(self, level: str, message: str) -> bool:
        if self.level is not None and level != self.level:
            return False
        return self.query.lower() in message.lower()

    def rebuild(self, keep=None) -> None:
        rows: list[Row] = []
        if self.report is not None:
            for level in self.levels():
                found = [
                    (message, ref)
                    for message, ref in zip(self.report.lines[level], self.report.refs[level])
                    if self.matches(level, message)
                ]
                if not found:
                    continue
                rows.append(Row((f"{level.upper()} ({len(found)})",), selectable=False, style=level))
                rows.extend(Row((f"  {message}",), ref=ref, style=level) for message, ref in found)
        self.table.set_rows(rows, keep=keep)

    def selected_ref(self):
        row = self.table.selected_row()
        return row.ref if row is not None else None

    def cycle_level(self) -> None:
        order = (None, *self.levels())
        self.level = order[(order.index(self.level) + 1) % len(order)]
        self.rebuild()

    # ---- keys ----------------------------------------------------------

    def captures_text(self) -> bool:
        return self.mode == "filter"

    def hints(self) -> str:
        if self.mode == "filter":
            return " type to filter  enter done  esc clear "
        return " up/down move  enter open  / filter  l level  j JSON  r rerun "

    def handle(self, key) -> None:
        self.ensure_loaded()
        if self.mode == "filter":
            self.handle_filter(key)
            return
        if key == "j":
            self.app.push_modal(JsonDialog(self.report))
        elif key == "l":
            self.cycle_level()
        elif key == "/":
            self.mode = "filter"
        elif key == "r":
            self.loaded = False
            self.query, self.level = "", None
            self.ensure_loaded()
        elif key == "\x1b":
            if self.query or self.level is not None:
                self.query, self.level = "", None
                self.rebuild()
        elif key in ENTER_KEYS:
            ref = self.selected_ref()
            if ref is None or not self.app.open_ref(ref):
                self.app.show_toast("Nothing to open for this message")
        elif key == curses.KEY_DOWN:
            self.table.move(1)
        elif key == curses.KEY_UP:
            self.table.move(-1)
        elif key in ("g", curses.KEY_HOME):
            self.table.move(-len(self.table.rows))
        elif key in ("G", curses.KEY_END):
            self.table.move(len(self.table.rows))

    def handle_filter(self, key) -> None:
        if key == "\x1b":
            self.query = ""
            self.mode = "table"
            self.rebuild()
        elif key in ("\n", "\r", "\t"):
            self.mode = "table"
        elif key in ("\x7f", "\b", curses.KEY_BACKSPACE, curses.KEY_DC):
            self.query = self.query[:-1]
            self.rebuild()
        elif isinstance(key, str) and key.isprintable():
            self.query += key
            self.rebuild()

    # ---- rendering -----------------------------------------------------

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y
        if not self.loaded:
            canvas.addstr(
                y,
                rect.x,
                clip(" Doctor: press a key to run the checks ([ / ] switches to Update)", rect.width),
                "accent",
            )
            return
        by_level = self.counts()
        summary = "  ".join(f"{level} {by_level[level]}" for level in self.levels())
        canvas.addstr(
            y,
            rect.x,
            clip(f" exit code {self.exit_code()}   {summary}", rect.width),
            "error" if self.exit_code() else "ok",
        )
        y += 1
        if y >= rect.bottom:
            return
        parts = [f"/{self.query}_" if self.mode == "filter" else f"filter: {self.query}"]
        if self.query and self.mode != "filter":
            parts[0] += "  (esc clears)"
        parts.append(f"level: {self.level or 'all'}  (l cycles)")
        canvas.addstr(y, rect.x, clip("  ".join(parts), rect.width), "accent")
        y += 1
        if y >= rect.bottom:
            return
        if not self.table.rows:
            canvas.addstr(y, rect.x, clip(" No messages match the filters.", rect.width), "info")
            return
        self.table.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))
