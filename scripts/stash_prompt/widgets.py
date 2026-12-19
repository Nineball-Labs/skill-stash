"""Clack-style prompt widgets: intro/outro, note, select, multiselect, text,
confirm, spinner and summary.

Widgets take a key source (anything with ``read() -> Key``, normally
:class:`stash_prompt.keys.Keys`) and a :class:`Writer`. They never touch the
terminal themselves, so tests feed key sequences and capture the output.
An active prompt redraws in place; once submitted it collapses to the
``◇`` + answer form so the scrollback reads as a tidy log.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

from .theme import Theme, clip


class Cancel(Exception):
    """Esc on a prompt: back out of it."""


class Interrupt(Exception):
    """Ctrl-C on a prompt: cancel the whole interactive session."""


@dataclass
class Option:
    """One choice: a label plus an optional dim hint."""

    label: str
    hint: str = ""


class Writer:
    """Writes to a stream, serializing access so a spinner can share it."""

    def __init__(self, stream, lock=None) -> None:
        self.stream = stream
        self.lock = lock or threading.Lock()

    def write(self, text: str) -> None:
        with self.lock:
            self.stream.write(text)
            self.stream.flush()

    def line(self, text: str = "") -> None:
        self.write(f"{text}\n")

    def replace_line(self, text: str) -> None:
        """Atomically overwrite the current line; no newline is added."""
        with self.lock:
            self.stream.write("\r\x1b[2K")
            self.stream.write(text)
            self.stream.flush()

    def move_up(self, count: int) -> None:
        if count:
            self.write(f"\x1b[{count}A")


def _one_line(text: str) -> str:
    """Collapse tabs and line breaks: one logical line must stay one row."""
    return text.replace("\t", " ").replace("\r", " ").replace("\n", " ")


_ANSI_SEQUENCE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-_])"
)


def _clean(text: str) -> str:
    """Caller text without control characters or raw escape sequences.

    Applied when composing a line, never inside :meth:`_Block._format`: the
    theme's own SGR sequences are added around the cleaned text and must
    survive.
    """
    text = _ANSI_SEQUENCE.sub("", str(text))
    return "".join(char for char in text if char in "\t\n\r" or char.isprintable())


class _Block:
    """A prompt that redraws itself in place and then collapses to a log entry.

    Every line goes through the same clip step, so no caller can emit a line
    that wraps and desyncs the in-place redraw.
    """

    def __init__(self, writer: Writer, theme: Theme, width: int | None = None) -> None:
        self.writer = writer
        self.theme = theme
        self.width = width
        self.height = 0

    def _format(self, line: str) -> str:
        return clip(_one_line(line), self.width, self.theme.glyph("ellipsis"))

    def draw(self, lines: list[str]) -> None:
        lines = [self._format(line) for line in lines]
        if self.height:
            self.writer.move_up(self.height)
        for line in lines:
            self.writer.replace_line(line + "\n")
        extra = self.height - len(lines)
        if extra > 0:
            for _ in range(extra):
                self.writer.replace_line("\n")
            self.writer.move_up(extra)
        self.height = len(lines)

    def finish(self, lines: list[str]) -> None:
        self.draw(lines)
        self.height = 0


def _theme(theme: Theme | None) -> Theme:
    return Theme() if theme is None else theme


def _options(options) -> list[Option]:
    return [option if isinstance(option, Option) else Option(str(option)) for option in options]


def _window(index: int, count: int, height: int | None) -> tuple[int, int]:
    if not height or height <= 0 or count <= height:
        return 0, count
    start = max(0, min(index - height // 2, count - height))
    return start, start + height


def _move(key, index: int, count: int) -> int | None:
    """The index a movement key selects, or None when the key does not move."""
    if key.name == "up" or (key.name == "text" and key.text == "k"):
        return (index - 1) % count
    if key.name == "down" or (key.name == "text" and key.text == "j"):
        return (index + 1) % count
    if key.name == "home":
        return 0
    if key.name == "end":
        return count - 1
    return None


def _submitted(theme: Theme, message: str) -> str:
    return f"{theme.style('dim', theme.glyph('submitted'))}  {_clean(message)}"


def _answer(theme: Theme, answer: str) -> str:
    return f"{theme.glyph('bar')}  {theme.style('dim', _clean(answer))}"


def _active(theme: Theme, message: str) -> str:
    return f"{theme.glyph('active')}  {_clean(message)}"


def _choice(theme: Theme, glyph: str, option: Option) -> str:
    text = f"{theme.glyph('bar')}  {theme.glyph(glyph)} {_clean(option.label)}"
    if option.hint:
        text += " " + theme.style("dim", _clean(option.hint))
    return text


def _settled(theme: Theme, message: str, answer: str) -> list[str]:
    """The collapsed log entry: dim question, dim answer, blank gutter."""
    return [_submitted(theme, message), _answer(theme, answer), theme.glyph("bar")]


def _abandon(block: _Block, theme: Theme, message: str, reason: str) -> None:
    block.finish(_settled(theme, message, reason))


def intro(
    writer: Writer,
    title: str = "stash-skill",
    theme: Theme | None = None,
    width: int | None = None,
) -> None:
    """Open the session with the app title."""
    theme = _theme(theme)
    writer.line(clip(f"{theme.glyph('intro')}  {_clean(title)}", width, theme.glyph("ellipsis")))
    writer.line(theme.glyph("bar"))


def outro(
    writer: Writer,
    message: str = "",
    theme: Theme | None = None,
    width: int | None = None,
) -> None:
    """Close the session."""
    theme = _theme(theme)
    writer.line(
        clip(f"{theme.glyph('outro')}  {_clean(message)}".rstrip(), width, theme.glyph("ellipsis"))
    )


def note(
    writer: Writer,
    message: str,
    title: str | None = None,
    theme: Theme | None = None,
    width: int | None = None,
) -> None:
    """Write an informational note in the gutter."""
    theme = _theme(theme)
    if title:
        writer.line(
            clip(
                f"{theme.glyph('bar')}  {theme.style('bold', _clean(title))}",
                width,
                theme.glyph("ellipsis"),
            )
        )
    for line in str(message).splitlines() or [""]:
        writer.line(
            clip(f"{theme.glyph('bar')}  {_clean(line)}", width, theme.glyph("ellipsis"))
        )


def select(
    keys,
    writer: Writer,
    message: str,
    options,
    theme: Theme | None = None,
    default: int = 0,
    height: int | None = None,
    width: int | None = None,
) -> int:
    """Pick one option; arrows or j/k move (wrapping), Enter returns the index."""
    theme = _theme(theme)
    options = _options(options)
    if not options:
        raise ValueError("select needs at least one option")
    index = max(0, min(default, len(options) - 1))
    block = _Block(writer, theme, width)

    def render() -> None:
        lines = [_active(theme, message)]
        start, end = _window(index, len(options), height)
        if start > 0:
            lines.append(f"{theme.glyph('bar')}  {theme.style('dim', theme.glyph('arrow-up'))}")
        for position in range(start, end):
            glyph = "selected" if position == index else "unselected"
            lines.append(_choice(theme, glyph, options[position]))
        if end < len(options):
            lines.append(f"{theme.glyph('bar')}  {theme.style('dim', theme.glyph('arrow-down'))}")
        lines.append(theme.glyph("outro"))
        block.draw(lines)

    render()
    while True:
        key = keys.read()
        if key.name == "ctrl-c":
            _abandon(block, theme, message, "interrupted")
            raise Interrupt()
        if key.name in ("escape", "eof"):
            _abandon(block, theme, message, "cancelled")
            raise Cancel()
        if key.name == "enter":
            option = options[index]
            answer = option.label + (f" {option.hint}" if option.hint else "")
            block.finish(_settled(theme, message, answer))
            return index
        moved = _move(key, index, len(options))
        if moved is not None and moved != index:
            index = moved
            render()


def multiselect(
    keys,
    writer: Writer,
    message: str,
    options,
    theme: Theme | None = None,
    height: int | None = None,
    width: int | None = None,
    required: bool = False,
    hint: str | None = None,
) -> list[int]:
    """Pick any number of options; space toggles, Enter returns the indices."""
    theme = _theme(theme)
    options = _options(options)
    if not options:
        raise ValueError("multiselect needs at least one option")
    chosen: set[int] = set()
    index = 0
    warning: str | None = None
    block = _Block(writer, theme, width)

    def render() -> None:
        lines = [_active(theme, message)]
        start, end = _window(index, len(options), height)
        if start > 0:
            lines.append(f"{theme.glyph('bar')}  {theme.style('dim', theme.glyph('arrow-up'))}")
        for position in range(start, end):
            glyph = "checked" if position in chosen else "unchecked"
            lines.append(_choice(theme, glyph, options[position]))
        if end < len(options):
            lines.append(f"{theme.glyph('bar')}  {theme.style('dim', theme.glyph('arrow-down'))}")
        shown_hint = (
            f"space toggle {theme.glyph('separator')} enter confirm"
            if hint is None
            else hint
        )
        if shown_hint:
            lines.append(f"{theme.glyph('bar')}  {theme.style('dim', _clean(shown_hint))}")
        if warning:
            lines.append(f"{theme.glyph('bar')}  {theme.style('yellow', _clean(warning))}")
        lines.append(theme.glyph("outro"))
        block.draw(lines)

    render()
    while True:
        key = keys.read()
        if key.name == "ctrl-c":
            _abandon(block, theme, message, "interrupted")
            raise Interrupt()
        if key.name in ("escape", "eof"):
            _abandon(block, theme, message, "cancelled")
            raise Cancel()
        if key.name == "space" or (key.name == "text" and key.text == " "):
            chosen.symmetric_difference_update({index})
            warning = None
            render()
            continue
        if key.name == "enter":
            if required and not chosen:
                warning = "select at least one"
                render()
                continue
            labels = [options[position].label for position in sorted(chosen)]
            block.finish(_settled(theme, message, ", ".join(labels) or "none"))
            return sorted(chosen)
        moved = _move(key, index, len(options))
        if moved is not None and moved != index:
            index = moved
            render()


def text(
    keys,
    writer: Writer,
    message: str,
    default: str = "",
    placeholder: str | None = None,
    theme: Theme | None = None,
    width: int | None = None,
) -> str:
    """Free text; the default shows as a placeholder and Enter on empty returns it."""
    theme = _theme(theme)
    placeholder = default if placeholder is None else placeholder
    value = ""
    cursor = 0
    block = _Block(writer, theme, width)

    def body() -> str:
        if not value:
            return theme.style("dim", _clean(placeholder))
        if cursor < len(value):
            return value[:cursor] + theme.style("inverse", value[cursor]) + value[cursor + 1 :]
        return value + theme.style("inverse", " ")

    def render() -> None:
        block.draw(
            [
                _active(theme, message),
                f"{theme.glyph('bar')}  {body()}",
                theme.glyph("outro"),
            ]
        )

    render()
    while True:
        key = keys.read()
        if key.name == "ctrl-c":
            _abandon(block, theme, message, "interrupted")
            raise Interrupt()
        if key.name in ("escape", "eof"):
            _abandon(block, theme, message, "cancelled")
            raise Cancel()
        if key.name == "enter":
            answer = value or default
            block.finish(_settled(theme, message, answer))
            return answer
        if key.name in ("text", "space"):
            value = value[:cursor] + key.text + value[cursor:]
            cursor += len(key.text)
        elif key.name == "backspace":
            if cursor:
                value = value[: cursor - 1] + value[cursor:]
                cursor -= 1
        elif key.name == "delete":
            value = value[:cursor] + value[cursor + 1 :]
        elif key.name == "left":
            cursor = max(0, cursor - 1)
        elif key.name == "right":
            cursor = min(len(value), cursor + 1)
        elif key.name == "home":
            cursor = 0
        elif key.name == "end":
            cursor = len(value)
        else:
            continue
        render()


def confirm(
    keys,
    writer: Writer,
    message: str,
    default: bool = False,
    theme: Theme | None = None,
    width: int | None = None,
) -> bool:
    """Yes/no; y and n answer at once, Enter picks the highlighted choice."""
    theme = _theme(theme)
    choice = default
    block = _Block(writer, theme, width)

    def render() -> None:
        yes = theme.glyph("selected" if choice else "unselected")
        no = theme.glyph("selected" if not choice else "unselected")
        block.draw(
            [
                _active(theme, message),
                f"{theme.glyph('bar')}  {yes} Yes  {no} No",
                theme.glyph("outro"),
            ]
        )

    def finish(answer: bool) -> bool:
        block.finish(_settled(theme, message, "Yes" if answer else "No"))
        return answer

    render()
    while True:
        key = keys.read()
        if key.name == "ctrl-c":
            _abandon(block, theme, message, "interrupted")
            raise Interrupt()
        if key.name in ("escape", "eof"):
            _abandon(block, theme, message, "cancelled")
            raise Cancel()
        if key.name == "enter":
            return finish(choice)
        if key.name == "text" and key.text in ("y", "Y", "n", "N"):
            return finish(key.text.lower() == "y")
        if key.name in ("left", "right", "tab") or (
            key.name == "text" and key.text in ("h", "l")
        ):
            choice = not choice
            render()


class Spinner:
    """A one-line braille spinner.

    In production ``threaded=True`` animates it on a daemon thread; tests use
    the default no-thread mode and drive :meth:`tick` with an injected clock.
    ``start`` and ``stop`` are idempotent, so a doubled call leaks no thread.
    """

    def __init__(
        self,
        writer: Writer,
        message: str = "",
        theme: Theme | None = None,
        clock=time.monotonic,
        interval: float = 0.08,
        threaded: bool = False,
        width: int | None = None,
    ) -> None:
        self.writer = writer
        self.message = message
        self.theme = _theme(theme)
        self.clock = clock
        self.interval = interval
        self.threaded = threaded
        self.width = width
        self._frames = self.theme.frames()
        self._started = 0.0
        self._last_frame = -1
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _line(self, symbol: str, message: str) -> str:
        return clip(
            _one_line(f"{self.theme.glyph('bar')}  {symbol} {_clean(message)}"),
            self.width,
            self.theme.glyph("ellipsis"),
        )

    def start(self) -> Spinner:
        if self._running:
            return self
        self._running = True
        self._started = self.clock()
        self._last_frame = -1
        self._stop_event.clear()
        self.tick()
        if self.threaded:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def tick(self) -> None:
        if not self._running:
            return
        index = int(max(self.clock() - self._started, 0.0) / self.interval) % len(self._frames)
        if index == self._last_frame:
            return
        self._last_frame = index
        self.writer.replace_line(
            self._line(self.theme.style("cyan", self._frames[index]), self.message)
        )

    def _run(self) -> None:
        while not self._stop_event.wait(self.interval):
            self.tick()

    def stop(self, message: str | None = None) -> None:
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        final = self.message if message is None else message
        tick = self.theme.style("green", self.theme.glyph("tick"))
        self.writer.replace_line(self._line(tick, final) + "\n")


def summary(
    writer: Writer,
    lines: list[str],
    theme: Theme | None = None,
    width: int | None = None,
) -> None:
    """Write the given summary lines, clipped to the width."""
    theme = _theme(theme)
    for line in lines:
        writer.line(clip(_one_line(_clean(line)), width, theme.glyph("ellipsis")))


__all__ = [
    "Cancel",
    "Interrupt",
    "Option",
    "Spinner",
    "Writer",
    "confirm",
    "intro",
    "multiselect",
    "note",
    "outro",
    "select",
    "summary",
    "text",
]
