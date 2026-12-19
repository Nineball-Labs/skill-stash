"""The Workbench frame: header, rail, pane, footer, toasts and modals.

App holds the state and draws through a Canvas; the only curses state it
touches lives in run(), so tests drive it with a fake canvas and injected keys.
"""

from __future__ import annotations

import copy
import curses
import time
from pathlib import Path

import stash_common as common

from .canvas import CursesCanvas
from .layout import Rect, layout
from .screens.base import Screen
from .screens.library import LibraryView
from .screens.presets import PresetsView
from .screens.save_skill import SaveMenu
from .screens.setup import SetupView
from .theme import SELECTED, Theme

SECTIONS = ("Library", "Save", "Presets", "Setup", "System")
RAIL = "rail"
PANE = "pane"


def _clip(text: str, width: int) -> str:
    return text[:width] if width > 0 else ""


def _spread(left: str, right: str, width: int) -> str:
    """One full-width line with left and right aligned at its ends."""
    if len(right) >= width:
        return right[:width]
    room = width - len(right) - 1
    left = _clip(left, max(0, room))
    return left + " " * (width - len(left) - len(right)) + right


class App:
    """The Workbench state and frame."""

    def __init__(self, library: Path, catalog: dict | None = None, theme: Theme | None = None,
                 clock=time.monotonic) -> None:
        self.library = Path(library)
        # Copy the catalog: the TUI mutates it in place when it saves through
        # the CLI plans (nested preset lists included), and the caller's dict
        # must not change.
        self.catalog = copy.deepcopy(catalog) if catalog is not None else {}
        for key in ("skills", "assets", "presets"):
            self.catalog.setdefault(key, [])
        self.theme = theme or Theme()
        self.clock = clock
        self.section = 0
        self.focus = RAIL
        self.running = True
        self.toast = ""
        self.toast_until = 0.0
        self.error = ""
        self.modals: list[Screen] = []
        self.dirty = False
        self.confirm_unsaved = None
        self.update_badge = ""
        self.library_view = LibraryView(self)
        self.save_view = SaveMenu(self)
        self.presets_view = PresetsView(self)
        self.setup_view = SetupView(self)

    # ---- state ---------------------------------------------------------

    def active_screen(self) -> Screen | None:
        """The screen of the current section, when that section has one."""
        if self.section == 0:
            return self.library_view
        if self.section == 1:
            return self.save_view
        if self.section == 2:
            return self.presets_view
        if self.section == 3:
            return self.setup_view
        return None

    def reload_catalog(self) -> None:
        """Reload the catalog after a screen changed it on disk."""
        self.catalog = common.load_catalog(self.library)

    def counts_text(self) -> str:
        skills = len(self.catalog.get("skills", []))
        settings = len(self.catalog.get("assets", []))
        presets = len(self.catalog.get("presets", []))
        return f"{skills} skills / {settings} settings / {presets} presets"

    def section_label(self) -> str:
        return SECTIONS[self.section]

    def select_section(self, index: int) -> None:
        if 0 <= index < len(SECTIONS):
            self.section = index

    def move_section(self, delta: int) -> None:
        self.section = max(0, min(len(SECTIONS) - 1, self.section + delta))

    def toggle_focus(self) -> None:
        self.focus = PANE if self.focus == RAIL else RAIL

    def show_toast(self, message: str, seconds: float = 3.0) -> None:
        self.toast = message
        self.toast_until = self.clock() + seconds

    def toast_active(self) -> bool:
        return bool(self.toast) and self.clock() < self.toast_until

    def push_modal(self, screen: Screen) -> None:
        self.modals.append(screen)

    def pop_modal(self) -> Screen | None:
        return self.modals.pop() if self.modals else None

    def request_quit(self) -> bool:
        if self.dirty and not (self.confirm_unsaved and self.confirm_unsaved()):
            self.show_toast("Unsaved changes: finish or discard the form first")
            return False
        self.running = False
        return True

    # ---- keys ----------------------------------------------------------

    def handle_key(self, key) -> None:
        if self.modals:
            modal = self.modals[-1]
            modal.handle(key)
            if getattr(modal, "closed", False):
                self.pop_modal()
                self.dirty = False
            return
        if key == "\x03":
            self.request_quit()
            return
        screen = self.active_screen() if self.focus == PANE else None
        if screen is not None and screen.captures_text():
            screen.handle(key)  # a text field owns printable keys, q and digits too
            return
        if key == "q":
            self.request_quit()
        elif key == "\t":
            self.toggle_focus()
        elif isinstance(key, str) and key in "12345":
            self.select_section(int(key) - 1)
        elif key == "?":
            self.show_toast("Help arrives in a later milestone")
        elif self.focus == RAIL:
            if key in ("j", curses.KEY_DOWN):
                self.move_section(1)
            elif key in ("k", curses.KEY_UP):
                self.move_section(-1)
        elif screen is not None:
            screen.handle(key)

    # ---- rendering -----------------------------------------------------

    def render(self, canvas) -> None:
        width, height = canvas.size()
        canvas.fill(Rect(0, 0, height, width))
        frame = layout(width, height)
        if frame.too_small:
            message = f"Terminal too small ({width}x{height}); the Workbench needs at least 80x24."
            canvas.addstr(0, 0, _clip(message, width), "warn")
            return
        self.render_header(canvas, frame)
        if not frame.rail_collapsed:
            self.render_rail(canvas, frame.rail)
        self.render_pane(canvas, frame.pane)
        self.render_footer(canvas, frame.footer)

    def render_header(self, canvas, frame) -> None:
        rect = frame.header
        left = f" stash-skill  {common.tilde(self.library)}"
        right = " ".join(part for part in (self.update_badge, self.counts_text()) if part)
        canvas.addstr(rect.y, 0, _spread(left, right, rect.width), "accent")
        if frame.rail_collapsed and rect.height > 1:
            self.render_tabs(canvas, rect.y + 1, rect.width)

    def render_tabs(self, canvas, y: int, width: int) -> None:
        x = 1
        for index, label in enumerate(SECTIONS):
            text = f"{index + 1} {label}"
            if x + len(text) > width:
                break
            canvas.addstr(y, x, text, SELECTED if index == self.section else None)
            x += len(text) + 2

    def render_rail(self, canvas, rect) -> None:
        if rect.width < 4 or rect.height < 2:
            return
        canvas.box(rect)
        for index, label in enumerate(SECTIONS):
            y = rect.y + 1 + index
            if y >= rect.bottom - 1:
                break
            canvas.addstr(y, rect.x + 2, f"{index + 1} {label}", SELECTED if index == self.section else None)

    def render_pane(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y
        if self.error:
            canvas.addstr(y, rect.x, _clip(f" {self.error}", rect.width), "error")
            y += 1
        if self.modals:
            modal_rect = Rect(y, rect.x, max(0, rect.bottom - y), rect.width)
            self.modals[-1].render(canvas, modal_rect)
            return
        screen = self.active_screen()
        if screen is not None:
            screen.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))
            return
        if y < rect.bottom:
            canvas.addstr(y, rect.x + 2, self.section_label(), "accent")
        if y + 1 < rect.bottom:
            canvas.addstr(y + 1, rect.x + 2, "not built yet", None)

    def render_footer(self, canvas, rect) -> None:
        if rect.empty:
            return
        right = self.toast if self.toast_active() else ""
        canvas.addstr(rect.y, 0, _spread(self.footer_hints(), right, rect.width), "accent")

    def footer_hints(self) -> str:
        if self.modals:
            modal = self.modals[-1]
            return modal.hints() or " esc cancel  enter confirm "
        if self.focus == RAIL:
            return " 1-5 section  j/k move  tab pane  q quit "
        screen = self.active_screen()
        if screen is not None and screen.hints():
            return screen.hints()
        return " tab rail  q quit "

    # ---- curses loop ---------------------------------------------------

    def run(self, stdscr) -> None:
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.theme.init_pairs()
        stdscr.keypad(True)  # get_wch() returns KEY_* codes for special keys
        stdscr.timeout(200)
        while self.running:
            stdscr.erase()
            self.render(CursesCanvas(stdscr, self.theme))
            stdscr.refresh()
            try:
                key = stdscr.get_wch()
            except curses.error:
                continue  # the 200 ms timeout: redraw so toasts can expire
            except KeyboardInterrupt:
                self.request_quit()
                continue
            if key == curses.KEY_RESIZE:
                continue  # the next loop redraws at the new size
            self.handle_key(key)
