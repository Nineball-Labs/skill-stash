"""The Prompter façade the flows use.

It holds the key source, the writer and the theme, and delegates every
component to :mod:`stash_prompt.widgets`; the only thing it records itself is
how many interactive widgets it showed (``asked``).
"""

from __future__ import annotations

import os
import sys
import time

from . import terminal, widgets
from .keys import Keys
from .theme import Theme
from .widgets import Spinner, Writer


class Prompter:
    """Clack-style prompts over one key source and one output writer."""

    def __init__(
        self,
        keys,
        writer: Writer,
        theme: Theme | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        self.keys = keys
        self.writer = writer
        self.theme = Theme() if theme is None else theme
        if width is None or height is None:
            columns, lines = terminal.size()
            width = columns if width is None else width
            height = lines if height is None else height
        self.width = width
        self.height = height
        # Interactive widgets shown, so a flow that only printed notes can be
        # told apart from one that asked something. Output-only calls
        # (note, summary, intro, outro, spinner) never count.
        self.asked = 0

    @classmethod
    def from_terminal(
        cls,
        stream_in=None,
        stream_out=None,
        env=None,
        no_color: bool = False,
        width: int | None = None,
        height: int | None = None,
    ) -> "Prompter":
        """The Prompter for one terminal session; the menu and CLI recovery share it."""
        stream_in = sys.stdin if stream_in is None else stream_in
        stream_out = sys.stdout if stream_out is None else stream_out
        env = os.environ if env is None else env
        if width is None or height is None:
            columns, lines = terminal.size()
            width = columns if width is None else width
            height = lines if height is None else height
        return cls(
            Keys(stream_in.fileno(), terminal.encoding(stream_in)),
            Writer(stream_out),
            Theme(
                encoding=terminal.encoding(stream_in),
                color=terminal.color_enabled(no_color, stream_out, env),
            ),
            width=width,
            height=height,
        )

    def intro(self, title: str = "stash-skill") -> None:
        widgets.intro(self.writer, title, self.theme, self.width)

    def outro(self, message: str = "") -> None:
        widgets.outro(self.writer, message, self.theme, self.width)

    def note(self, message: str, title: str | None = None) -> None:
        widgets.note(self.writer, message, title, self.theme, self.width)

    def select(
        self,
        message: str,
        options,
        default: int = 0,
        height: int | None = None,
    ) -> int:
        self.asked += 1
        return widgets.select(
            self.keys,
            self.writer,
            message,
            options,
            self.theme,
            default,
            self.height if height is None else height,
            self.width,
        )

    def multiselect(
        self,
        message: str,
        options,
        required: bool = False,
        height: int | None = None,
        hint: str | None = None,
        checked=(),
    ) -> list[int]:
        self.asked += 1
        return widgets.multiselect(
            self.keys,
            self.writer,
            message,
            options,
            self.theme,
            self.height if height is None else height,
            self.width,
            required,
            hint,
            checked,
        )

    def text(
        self,
        message: str,
        default: str = "",
        placeholder: str | None = None,
    ) -> str:
        self.asked += 1
        return widgets.text(
            self.keys,
            self.writer,
            message,
            default,
            placeholder,
            self.theme,
            self.width,
        )

    def confirm(self, message: str, default: bool = False) -> bool:
        self.asked += 1
        return widgets.confirm(
            self.keys, self.writer, message, default, self.theme, self.width
        )

    def spinner(
        self,
        message: str,
        clock=time.monotonic,
        threaded: bool = True,
    ) -> Spinner:
        return Spinner(
            self.writer,
            message,
            self.theme,
            clock=clock,
            threaded=threaded,
            width=self.width,
        )

    def summary(self, lines: list[str]) -> None:
        widgets.summary(self.writer, lines, self.theme, self.width)


__all__ = ["Prompter"]
