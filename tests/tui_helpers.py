"""Helpers for the Workbench TUI tests: an import path and a fake canvas."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from helpers import PROJECT

SCRIPTS = PROJECT / "scripts"


def add_scripts_path() -> None:
    """Make the scripts directory importable (stash_tui, stash_common)."""
    sys.dont_write_bytecode = True
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))


@contextmanager
def in_sandbox(case):
    """Make in-process code see the same HOME, XDG and cwd as the CLI."""
    previous = os.getcwd()
    os.chdir(case.cwd)
    try:
        with mock.patch.dict(os.environ, case.env(), clear=True):
            yield
    finally:
        os.chdir(previous)


class OutOfBounds(IndexError):
    """A write outside the fake canvas."""


class FakeCanvas:
    """Records every cell written and refuses anything out of bounds."""

    def __init__(self, width: int, height: int, theme=None) -> None:
        self.width = width
        self.height = height
        self.theme = theme
        self.cells: dict[tuple[int, int], tuple[str, str | None]] = {}

    def size(self) -> tuple[int, int]:
        return self.width, self.height

    def attr(self, style: str | None) -> int:
        return self.theme.attr(style) if self.theme is not None else 0

    def addstr(self, y: int, x: int, text: str, style: str | None = None) -> None:
        if not 0 <= y < self.height or x < 0 or x + len(text) > self.width:
            raise OutOfBounds(f"write outside {self.width}x{self.height}: y={y} x={x} text={text!r}")
        for offset, char in enumerate(text):
            self.cells[(y, x + offset)] = (char, style)

    def fill(self, rect, char: str = " ", style: str | None = None) -> None:
        for y in range(rect.y, rect.bottom):
            self.addstr(y, rect.x, char * rect.width, style)

    def box(self, rect, style: str | None = None) -> None:
        if rect.width < 2 or rect.height < 2:
            return
        edge = "+" + "-" * (rect.width - 2) + "+"
        self.addstr(rect.y, rect.x, edge, style)
        for y in range(rect.y + 1, rect.bottom - 1):
            self.addstr(y, rect.x, "|", style)
            self.addstr(y, rect.right - 1, "|", style)
        self.addstr(rect.bottom - 1, rect.x, edge, style)

    def line(self, y: int) -> str:
        return "".join(self.cells.get((y, x), (" ", None))[0] for x in range(self.width)).rstrip()

    def text(self) -> str:
        return "\n".join(self.line(y) for y in range(self.height))

    def styles(self) -> list[int]:
        """The resolved attribute of every recorded cell."""
        return [self.attr(style) for _, style in self.cells.values()]
