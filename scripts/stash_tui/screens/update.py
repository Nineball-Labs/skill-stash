"""The System Update tab: checkout state, launcher status and the two actions.

The state and every message come from update.py itself (``assess``,
``check_lines`` and ``apply_lines``), so refusals read exactly like the CLI:
dirty tree, diverged or ahead branch, no upstream, detached HEAD, not a
checkout, a failed fast-forward. The launcher status is doctor.check_install
on an empty Report.
"""

from __future__ import annotations

from ..bridge import load as load_cli
from ..layout import Rect
from ..screens.base import Screen
from ..theme import SELECTED
from ..widgets import ENTER_KEYS, clip, wrap_lines

BUTTONS = ("check now", "update")


def cli_update():
    """The update CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_update")


def cli_doctor():
    """The doctor CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_doctor")


class UpdateView(Screen):
    """The Update tab: checkout state lines, a launcher status and two buttons."""

    title = "Update"

    def __init__(self, app) -> None:
        self.app = app
        self.loaded = False
        self.root = None
        self.is_repo = False
        self.state: dict = {}
        self.launcher: list[tuple[str, str]] = []
        self.result: list[tuple[str, str]] = []
        self.button = 0

    # ---- state ---------------------------------------------------------

    def ensure_loaded(self) -> None:
        """Read the checkout once, on demand (it runs git and reads HOME)."""
        if self.loaded:
            return
        update = cli_update()
        self.root = update.checkout_root()
        self.is_repo = update.is_checkout(self.root)
        self.state = update.assess(self.root)
        self.launcher = self.launcher_lines()
        self.loaded = True

    def launcher_lines(self) -> list[tuple[str, str]]:
        doctor = cli_doctor()
        report = doctor.Report()
        doctor.check_install(report)
        return [
            (level, message) for level in doctor.LEVELS for message in report.lines[level]
        ]

    def branch_text(self) -> str:
        if not self.is_repo:
            return "(not a checkout)"
        return self.state.get("branch") or "(detached HEAD)"

    def upstream_text(self) -> str:
        return self.state.get("upstream") or "(none)"

    def target_text(self) -> str:
        return self.state.get("target") or "(none)"

    def position_text(self) -> str:
        if not self.is_repo:
            return "not a git checkout"
        if self.state.get("branch") is None:
            return "a detached HEAD cannot be updated"
        if self.state.get("target") is None:
            return "(no target)"
        return f"{self.state.get('behind', 0)} behind, {self.state.get('ahead', 0)} ahead"

    def run_button(self, index: int) -> None:
        update = cli_update()
        self.ensure_loaded()
        if index == 0:
            _, lines = update.check_lines(self.root)
        else:
            _, lines = update.apply_lines(self.root)
        self.result = [(line.level, line.message) for line in lines]
        self.state = update.assess(self.root)

    # ---- keys ----------------------------------------------------------

    def wants_tab(self) -> bool:
        return True  # Tab cycles the check/update buttons

    def hints(self) -> str:
        return " c check now  u update  tab button  enter run  r reread "

    def handle(self, key) -> None:
        self.ensure_loaded()
        if key == "\t":
            if self.button == len(BUTTONS) - 1:
                self.button = 0
                self.app.focus = "rail"  # tab past the last button leaves the pane
            else:
                self.button += 1
        elif key in ENTER_KEYS:
            self.run_button(self.button)
        elif key == "c":
            self.button = 0
            self.run_button(0)
        elif key == "u":
            self.button = 1
            self.run_button(1)
        elif key == "r":
            self.state = cli_update().assess(self.root)
            self.result = []

    # ---- rendering -----------------------------------------------------

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        if not self.loaded:
            canvas.addstr(
                rect.y,
                rect.x,
                clip(" Update: press a key to read the checkout ([ / ] switches to Doctor)", rect.width),
                "accent",
            )
            return
        y = rect.y

        def line(text: str, style: str | None = None) -> None:
            nonlocal y
            if y >= rect.bottom:
                return
            canvas.addstr(y, rect.x, clip(text, rect.width), style)
            y += 1

        line(f" checkout: {self.root}", "accent")
        line(f" branch: {self.branch_text()}   upstream: {self.upstream_text()}")
        line(f" target: {self.target_text()}   {self.position_text()}")
        for level, message in self.launcher:
            for part in wrap_lines([f" launcher: {message}"], max(1, rect.width)):
                line(part, level)
        if y >= rect.bottom:
            return
        x = rect.x
        for index, label in enumerate(BUTTONS):
            text = f"[{label}]"
            text = f"> {text}" if index == self.button else f"  {text}"
            if x + len(text) > rect.right:
                break
            canvas.addstr(y, x, text, SELECTED if index == self.button else "accent")
            x += len(text) + 2
        y += 1
        if self.result:
            line("")
        for level, message in self.result:
            for part in wrap_lines([message], max(1, rect.width - 1)):
                line(f" {part}", level)
