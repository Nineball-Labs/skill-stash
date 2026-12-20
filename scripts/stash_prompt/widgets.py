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

from .theme import Theme, char_width, clip, display_width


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
        self.last_line: str | None = None

    def write(self, text: str) -> None:
        with self.lock:
            self.stream.write(text)
            self.stream.flush()

    def line(self, text: str = "") -> None:
        self.write(f"{text}\n")
        self.last_line = text

    def replace_line(self, text: str) -> None:
        """Atomically overwrite the current line; no newline is added."""
        with self.lock:
            self.stream.write("\r\x1b[2K")
            self.stream.write(text)
            self.stream.flush()
        row = text.rstrip("\n")
        if row:  # empty rows only clear stale lines; they are not the last line
            self.last_line = row

    def move_up(self, count: int) -> None:
        if count:
            self.write(f"\x1b[{count}A")


def _one_line(text: str) -> str:
    """Collapse tabs and line breaks: one logical line must stay one row."""
    # A CRLF pair is one line break, so it becomes one space, not two.
    return re.sub(r"\r\n?|\n|\t", " ", text)


_ANSI_SEQUENCE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-_])"
)


def _clean(text: str) -> str:
    """Caller text without control characters, raw escapes or line breaks.

    Applied when composing a line, never inside :meth:`_Block._format`: the
    theme's own SGR sequences are added around the cleaned text and must
    survive. Tabs and line breaks collapse to spaces, so even a direct write
    (intro, outro, a note title) can never move the cursor to another row.
    """
    text = _ANSI_SEQUENCE.sub("", str(text))
    printable = "".join(
        char for char in text if char in "\t\n\r" or char.isprintable()
    )
    return _one_line(printable)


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


def _closed_gutter(theme: Theme, rows: list[str]) -> list[str]:
    """Gutter output ends with exactly one bare bar row (the rule, in one place)."""
    bar = theme.glyph("bar")
    if rows and rows[-1] != bar:
        return [*rows, bar]
    return rows


def _break_at(row: list[str]) -> tuple[int, int] | None:
    """Where to split an overflowing row: at the last ``/`` or space.

    Returns ``(end, start)``: the row keeps ``row[:end]`` and the next row
    starts at ``row[start:]``. A ``/`` stays at the end of its row; a space is
    consumed by the break. None means a hard break at the row's end.
    """
    for index in range(len(row) - 1, 0, -1):
        if row[index] == "/":
            return index + 1, index + 1
        if row[index] == " ":
            return index, index + 1
    return None


def _wrap_display(text: str, limit: int) -> list[str]:
    """Wrap at limit display cells, preferring ``/`` and spaces.

    Every character is kept except a space that a break lands on.
    """
    rows: list[str] = []
    current: list[str] = []
    used = 0
    for char in text:
        cells = char_width(char)
        if current and used + cells > limit:
            split = _break_at(current)
            if split is None:
                rows.append("".join(current))
                current, used = [], 0
                if char == " ":
                    continue  # the hard break consumes the space, like a space break
            else:
                end, start = split
                rows.append("".join(current[:end]))
                current = current[start:]
                used = sum(char_width(item) for item in current)
        current.append(char)
        used += cells
    rows.append("".join(current))
    return rows


def _rows(height: int | None, chrome: int) -> int | None:
    """Option rows that leave room for the prompt's own chrome on screen."""
    if not height or height <= 0:
        return None
    return max(1, height - chrome)


def _window(index: int, count: int, rows: int | None) -> tuple[int, int]:
    if not rows or rows <= 0 or count <= rows:
        return 0, count
    start = max(0, min(index - rows // 2, count - rows))
    return start, start + rows


def _value_window(value: str, cursor: int, limit: int) -> tuple[int, int]:
    """The [start, end) slice of value to show so the caret stays inside limit cells.

    Half the window goes to the text before the caret, the rest is filled to
    the right; a slice that starts late enough to scroll gets a leading
    ellipsis outside this range (the caller adds it). With the caret at the end
    there is nothing to show on the right, so the whole window goes left.
    """
    caret_extra = 1 if cursor >= len(value) else 0
    if caret_extra:
        half = max(0, limit - caret_extra - 1)  # one cell for the leading ellipsis
    else:
        half = max(0, (limit - caret_extra) // 2)
    start = cursor
    used = 0
    while start > 0 and used + char_width(value[start - 1]) <= half:
        start -= 1
        used += char_width(value[start])
    prefix = 1 if start > 0 else 0
    budget = max(1, limit - prefix - caret_extra)
    end = start
    used = 0
    while end < len(value) and used + char_width(value[end]) <= budget:
        used += char_width(value[end])
        end += 1
    if cursor < len(value) and end <= cursor:
        # The caret character is wider than what was left: keep it anyway.
        start, end = cursor, cursor + 1
    return start, end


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


def _active_rows(theme: Theme, message: str, limit: int | None) -> list[str]:
    """The active prompt header, wrapped after the gutter like settled rows."""
    prefix = f"{theme.glyph('active')}  "
    clean = _clean(message)
    if not limit:
        return [f"{prefix}{clean}"]
    pieces = _wrap_display(clean, max(1, limit - display_width(prefix)))
    gutter = f"{theme.glyph('bar')}  "
    return [f"{prefix}{pieces[0]}"] + [f"{gutter}{piece}" for piece in pieces[1:]]


def _choice(theme: Theme, glyph: str, option: Option) -> str:
    text = f"{theme.glyph('bar')}  {theme.glyph(glyph)} {_clean(option.label)}"
    if option.hint:
        text += " " + theme.style("dim", _clean(option.hint))
    return text


def _settled(theme: Theme, message: str, answer: str, width: int | None = None) -> list[str]:
    """The collapsed log entry: dim question, dim answer, blank gutter.

    The question and answer wrap at the width after the gutter, using the same
    helper as :func:`summary`, so nothing is clipped away. An empty answer is
    omitted rather than drawn as an empty row, so the entry still ends with
    exactly one bare bar.
    """
    gutter = f"{theme.glyph('bar')}  "
    limit = None if width is None else max(1, width - display_width(gutter))

    def entry(prefix: str, text: str, dim: bool) -> list[str]:
        clean = _clean(text)
        pieces = _wrap_display(clean, limit) if limit else [clean]
        style = (lambda piece: theme.style("dim", piece)) if dim else (lambda piece: piece)
        return [f"{prefix}{style(pieces[0])}"] + [
            f"{gutter}{style(piece)}" for piece in pieces[1:]
        ]

    rows = entry(f"{theme.style('dim', theme.glyph('submitted'))}  ", message, False)
    if answer:
        rows += entry(gutter, answer, True)
    rows.append(theme.glyph("bar"))
    return rows


def _abandon(block: _Block, theme: Theme, message: str, reason: str) -> None:
    block.finish(_settled(theme, message, reason, block.width))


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


def _note_box(theme: Theme, title: str, lines: list[str], width: int | None) -> list[str]:
    """The boxed note body: ``◇  Title ─╮`` over padded rows, closed by ``├─╯``.

    Content wraps inside the box, so the corners always survive a narrow
    terminal; the box takes the full width when one is known.
    """
    bar = theme.glyph("bar")
    dash = theme.glyph("dash")
    prefix = f"{bar}  "
    suffix = f" {bar}"
    chrome = display_width(prefix) + display_width(suffix)
    natural = max([display_width(line) for line in lines] + [display_width(title) + 1, 1])
    # As wide as the content needs, but never wider than the terminal.
    inner = natural if width is None else min(natural, max(1, width - chrome))
    wrapped: list[str] = []
    for line in lines:
        wrapped.extend(_wrap_display(line, inner))
    if not wrapped:
        wrapped = [""]
    box_width = chrome + inner

    shown_title = clip(title, max(0, inner - 1), theme.glyph("ellipsis"))
    title_width = display_width(shown_title)
    blank = f"{prefix}{' ' * inner}{suffix}"
    rows = [bar]
    rows.append(
        f"{theme.glyph('submitted')}  {theme.style('bold', shown_title)} "
        f"{dash * max(1, inner - title_width)}{theme.glyph('corner-top')}"
    )
    rows.append(blank)
    for line in wrapped:
        rows.append(f"{prefix}{line}{' ' * (inner - display_width(line))}{suffix}")
    rows.append(blank)
    rows.append(
        f"{theme.glyph('corner-left')}{dash * (box_width - 2)}{theme.glyph('corner-bottom')}"
    )
    return rows


def note(
    writer: Writer,
    message: str,
    title: str | None = None,
    theme: Theme | None = None,
    width: int | None = None,
) -> None:
    """Write an informational note in the gutter, boxed when it has a title."""
    theme = _theme(theme)
    lines = [_clean(line) for line in str(message).splitlines() or [""]]
    if title:
        rows = _note_box(theme, _clean(title), lines, width)
        # A prompt that just settled already ends on a bare gutter row.
        if writer.last_line is not None and writer.last_line.endswith(theme.glyph("bar")):
            rows = rows[1:]
    else:
        rows = [f"{theme.glyph('bar')}  {line}" for line in lines]
    for row in _closed_gutter(theme, rows):
        writer.line(clip(row, width, theme.glyph("ellipsis")))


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
        header = _active_rows(theme, message, width)
        start, end = _window(index, len(options), _rows(height, len(header) + 3))
        lines = list(header)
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
            block.finish(_settled(theme, message, answer, block.width))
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
    checked=(),
) -> list[int]:
    """Pick any number of options; space toggles, Enter returns the indices.

    ``checked`` pre-selects indices, so editing an existing selection starts
    from what is already there.
    """
    theme = _theme(theme)
    options = _options(options)
    if not options:
        raise ValueError("multiselect needs at least one option")
    chosen: set[int] = {position for position in checked if 0 <= position < len(options)}
    index = 0
    warning: str | None = None
    block = _Block(writer, theme, width)

    def render() -> None:
        header = _active_rows(theme, message, width)
        start, end = _window(index, len(options), _rows(height, len(header) + 3))
        lines = list(header)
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
        # The hint and warning are optional: drop them rather than overflow a
        # short terminal and desync the in-place redraw (the closer still fits).
        extras = []
        if shown_hint:
            extras.append(f"{theme.glyph('bar')}  {theme.style('dim', _clean(shown_hint))}")
        if warning:
            extras.append(f"{theme.glyph('bar')}  {theme.style('yellow', _clean(warning))}")
        for extra in extras:
            if height is not None and len(lines) + 2 > height:
                break
            lines.append(extra)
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
            block.finish(_settled(theme, message, ", ".join(labels) or "none", block.width))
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
        if width is None:
            start, end = 0, len(value)
        else:
            gutter = f"{theme.glyph('bar')}  "
            start, end = _value_window(value, cursor, max(1, width - display_width(gutter)))
        if cursor < end:
            shown = (
                value[start:cursor]
                + theme.style("inverse", value[cursor])
                + value[cursor + 1:end]
            )
        else:
            shown = value[start:end] + theme.style("inverse", " ")
        if start > 0:
            shown = theme.glyph("ellipsis") + shown
        return shown

    def render() -> None:
        block.draw(
            [
                *_active_rows(theme, message, width),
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
            block.finish(_settled(theme, message, answer, block.width))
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
                *_active_rows(theme, message, width),
                f"{theme.glyph('bar')}  {yes} Yes  {no} No",
                theme.glyph("outro"),
            ]
        )

    def finish(answer: bool) -> bool:
        block.finish(_settled(theme, message, "Yes" if answer else "No", block.width))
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
        rows = _closed_gutter(self.theme, [self._line(tick, final)])
        self.writer.replace_line(rows[0] + "\n")
        for row in rows[1:]:
            self.writer.line(row)


def summary(
    writer: Writer,
    lines: list[str],
    theme: Theme | None = None,
    width: int | None = None,
) -> None:
    """Write summary lines in the gutter, wrapped at the width.

    Wrapping keeps every character except a space a break lands on: a long
    saved path continues on the next gutter row instead of being clipped away.
    Like every gutter primitive, the output ends with one bare bar row.
    """
    theme = _theme(theme)
    prefix = f"{theme.glyph('bar')}  "
    limit = None if width is None else width - display_width(prefix)
    rows: list[str] = []
    for line in lines:
        text = _clean(line)
        wrapped = _wrap_display(text, limit) if limit and limit > 0 else [text]
        rows.extend(f"{prefix}{row}" for row in wrapped)
    for row in _closed_gutter(theme, rows):
        writer.line(row)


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
