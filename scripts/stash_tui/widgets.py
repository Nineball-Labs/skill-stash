"""Small reusable widgets for Workbench screens: table, pager, banner, dialog.

Everything draws through a Canvas, so widgets render the same under curses and
under the tests' FakeCanvas. Screens own their state; widgets only draw and
answer the few questions a screen asks about them.
"""

from __future__ import annotations

import curses
from dataclasses import dataclass

import stash_common as common

from .layout import Rect
from .screens.base import Screen
from .theme import SELECTED

ENTER_KEYS = ("\n", "\r", curses.KEY_ENTER)
LEFT_KEYS = ("h", "a", curses.KEY_LEFT)
RIGHT_KEYS = ("l", "d", curses.KEY_RIGHT)
BACKSPACE_KEYS = ("\x7f", "\b", curses.KEY_BACKSPACE)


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


def centered(rect: Rect, width: int, height: int) -> Rect:
    """A width x height box centered inside rect, never larger than it."""
    width = min(rect.width, max(0, width))
    height = min(rect.height, max(0, height))
    return Rect(
        rect.y + max(0, (rect.height - height) // 2),
        rect.x + max(0, (rect.width - width) // 2),
        height,
        width,
    )


class TextField:
    """One line of editable text with a label; the cursor stays at the end.

    lines() takes the drawing width: when the text does not fit, it shows a
    window ending at the caret instead of clipping the tail you are typing.
    """

    def __init__(self, label: str, value: str = "", editable: bool = True) -> None:
        self.label = label
        self.value = value
        self.editable = editable

    def handle(self, key) -> bool:
        """Apply one key; return whether the value changed."""
        if not self.editable:
            return False
        if key in BACKSPACE_KEYS or key == curses.KEY_DC:
            if not self.value:
                return False
            self.value = self.value[:-1]
            return True
        if isinstance(key, str) and key.isprintable():
            self.value += key
            return True
        return False

    def lines(self, focused: bool = False, width: int | None = None) -> list[tuple[str, str | None]]:
        marker = "_" if focused and self.editable else ""
        text = f" {self.label}: {self.value}{marker}"
        if width is None or width <= 0 or len(text) <= width:
            return [(text, None)]
        tail = self.value + marker
        head = f" {self.label}: …"
        room = width - len(head)
        if room >= 1:
            return [(head + tail[-room:], None)]
        return [("…" + tail[-(width - 1):] if width > 1 else tail[-width:], None)]


class Checkbox:
    """A toggleable option drawn as [x] label; space (or x) flips it."""

    def __init__(self, label: str, checked: bool = False) -> None:
        self.label = label
        self.checked = checked

    def handle(self, key) -> bool:
        if key in (" ", "x", "X"):
            self.checked = not self.checked
            return True
        return False

    def lines(self, focused: bool = False) -> list[tuple[str, str | None]]:
        cursor = ">" if focused else " "
        return [(f" {cursor} [{'x' if self.checked else ' '}] {self.label}", None)]


class ListEditor:
    """A selectable list of strings: j/k move, d, delete or backspace removes."""

    def __init__(self, items=None, limit: int = 6) -> None:
        self.items = list(items or ())
        self.index = 0
        self.limit = limit

    def handle(self, key) -> bool:
        """Apply one key; return whether the list changed."""
        if key in ("j", curses.KEY_DOWN):
            if self.items:
                self.index = min(len(self.items) - 1, self.index + 1)
        elif key in ("k", curses.KEY_UP):
            self.index = max(0, self.index - 1)
        elif key in ("d", curses.KEY_DC, *BACKSPACE_KEYS) and self.items:
            del self.items[self.index]
            self.index = max(0, min(self.index, len(self.items) - 1))
            return True
        return False

    def window(self) -> tuple[int, int]:
        """The slice shown around the selection (the list may be long)."""
        if len(self.items) <= self.limit:
            return 0, len(self.items)
        start = max(0, min(self.index - self.limit // 2, len(self.items) - self.limit))
        return start, start + self.limit

    def lines(self, focused: bool = False) -> list[tuple[str, str | None]]:
        if not self.items:
            return [(" (the list is empty)", "info")]
        start, end = self.window()
        lines: list[tuple[str, str | None]] = []
        if start:
            lines.append((f" … {start} above", "info"))
        for index in range(start, end):
            chosen = focused and index == self.index
            mark = ">" if chosen else " "
            lines.append((f" {mark} {self.items[index]}", SELECTED if chosen else None))
        if end < len(self.items):
            lines.append((f" … {len(self.items) - end} below", "info"))
        return lines


class ModelPicker:
    """A searchable model list with free text and the "use anyway" check.

    The list is what `opencode models` printed, or None when it is not
    available. Typing filters it live (a leading ? is ignored, like the CLI);
    j/k move the highlighted match while the search is empty; enter accepts the
    highlighted model, a listed model by name, or free text that matches the
    pattern. Free text the list does not contain waits in pending until the
    caller confirms it with use_anyway() or drops it with decline().
    """

    VISIBLE = 8

    def __init__(self, available, pattern, current: str = "") -> None:
        self.available = list(available) if available is not None else None
        self.pattern = pattern
        self.current = current
        self.entry = TextField("search or model", "")
        self.index = 0
        self.message = ""
        self.pending: str | None = None
        self.chosen: str | None = None
        self.cancelled = False

    def filtered(self) -> list[str]:
        if self.available is None:
            return []
        words = self.entry.value.lower().lstrip("?").split()
        return [model for model in self.available if all(word in model.lower() for word in words)][:40]

    def move(self, delta: int) -> None:
        matches = self.filtered()
        if not matches:
            self.index = 0
            return
        self.index = max(0, min(len(matches) - 1, self.index + delta))

    def choose(self, model: str) -> None:
        self.chosen = model
        self.current = model
        self.message = ""
        self.pending = None

    def resolve(self) -> None:
        """Accept the typed model or the highlighted match."""
        text = self.entry.value.strip()
        matches = self.filtered()
        if not text:
            if self.current:
                self.choose(self.current)  # enter keeps the current value
            elif matches:
                self.choose(matches[self.index])
            else:
                self.message = "type to search or enter provider/model"
            return
        if text in matches or (self.available is not None and text in self.available):
            self.choose(text)
            return
        if self.pattern.fullmatch(text):
            if self.available is not None and text.split("#", 1)[0] not in self.available:
                self.pending = text
            else:
                self.choose(text)
            return
        if matches:
            self.choose(matches[self.index])  # the typed text was a filter
            return
        self.message = "Expected provider/model[#variant] without spaces."

    def use_anyway(self) -> None:
        if self.pending is not None:
            self.choose(self.pending)

    def decline(self) -> None:
        self.pending = None
        self.message = ""

    def handle(self, key) -> bool:
        """Apply one key; return whether the picker changed."""
        if key == "\x1b":
            self.cancelled = True
            return True
        if self.pending is not None:
            return False  # the caller's confirmation dialog owns the keys
        if key == curses.KEY_DOWN or (key == "j" and not self.entry.value):
            self.move(1)
            return True
        if key == curses.KEY_UP or (key == "k" and not self.entry.value):
            self.move(-1)
            return True
        if key in ENTER_KEYS:
            self.resolve()
            return True
        if self.entry.handle(key):
            self.index = 0
            self.message = ""
            return True
        return False

    def window(self) -> tuple[int, int]:
        """The slice of matches drawn around the highlighted one."""
        matches = self.filtered()
        if len(matches) <= self.VISIBLE:
            return 0, len(matches)
        start = max(0, min(self.index - self.VISIBLE // 2, len(matches) - self.VISIBLE))
        return start, start + self.VISIBLE

    def lines(self, width: int = 0) -> list[tuple[str, str | None]]:
        lines: list[tuple[str, str | None]] = []
        if self.available is None:
            lines.append((" (`opencode models` is not available; type model names yourself.)", "info"))
        else:
            lines.append((f" {len(self.available)} models from `opencode models`; type to search them.", "info"))
        lines.append((f" current: {self.current or 'not set'}", None))
        lines += self.entry.lines(True, width)
        matches = self.filtered()
        start, end = self.window()
        if start:
            lines.append((f" … {start} above", "info"))
        for position in range(start, end):
            style = SELECTED if position == self.index else None
            lines.append((f" {position + 1:>3}. {matches[position]}", style))
        if end < len(matches):
            lines.append((f" … {len(matches) - end} below", "info"))
        if self.available is not None and not matches:
            lines.append((" no match; enter still checks the typed name", "info"))
        if self.message:
            lines.append((f" {self.message}", "error"))
        return lines


@dataclass
class Choice:
    """One MultiSelect line: a label, an optional ref, and a checkbox."""

    label: str
    ref: object = None
    selectable: bool = True
    checked: bool = False


class MultiSelect:
    """A scrolling checklist: j/k move, space toggles, headers are skipped."""

    def __init__(self, choices=None, limit: int = 6) -> None:
        self.choices: list[Choice] = list(choices or ())
        self.index = 0
        self.limit = limit
        self._ensure_selection()

    def _ensure_selection(self) -> None:
        if not self.choices or self.choices[self.index].selectable:
            return
        for index in range(self.index + 1, len(self.choices)):
            if self.choices[index].selectable:
                self.index = index
                return
        for index in range(self.index - 1, -1, -1):
            if self.choices[index].selectable:
                self.index = index
                return

    def move(self, delta: int) -> None:
        """Move by delta selectable choices, stopping at the ends."""
        step = 1 if delta > 0 else -1
        index = self.index
        for _ in range(abs(delta)):
            candidate = index + step
            while 0 <= candidate < len(self.choices) and not self.choices[candidate].selectable:
                candidate += step
            if not 0 <= candidate < len(self.choices):
                break
            index = candidate
        self.index = index

    def toggle(self) -> bool:
        """Flip the choice under the cursor; return whether anything changed."""
        if not self.choices or not self.choices[self.index].selectable:
            return False
        self.choices[self.index].checked = not self.choices[self.index].checked
        return True

    def handle(self, key) -> bool:
        """Apply one key; return whether the checked set changed."""
        if key in ("j", curses.KEY_DOWN):
            self.move(1)
        elif key in ("k", curses.KEY_UP):
            self.move(-1)
        elif key in (" ", "x", "X"):
            return self.toggle()
        return False

    def checked_refs(self) -> list:
        return [choice.ref for choice in self.choices if choice.checked]

    def set_checked(self, refs) -> None:
        wanted = list(refs)
        for choice in self.choices:
            choice.checked = choice.selectable and choice.ref in wanted

    def window(self) -> tuple[int, int]:
        """The slice shown around the selection (the list may be long)."""
        if len(self.choices) <= self.limit:
            return 0, len(self.choices)
        start = max(0, min(self.index - self.limit // 2, len(self.choices) - self.limit))
        return start, start + self.limit

    def lines(self, focused: bool = False) -> list[tuple[str, str | None]]:
        if not self.choices:
            return [(" (nothing to choose from)", "info")]
        start, end = self.window()
        lines: list[tuple[str, str | None]] = []
        if start:
            lines.append((f" … {start} above", "info"))
        for index in range(start, end):
            choice = self.choices[index]
            if not choice.selectable:
                lines.append((f" {choice.label}", "accent"))
                continue
            chosen = focused and index == self.index
            mark = ">" if chosen else " "
            box = "x" if choice.checked else " "
            lines.append((f" {mark} [{box}] {choice.label}", SELECTED if chosen else None))
        if end < len(self.choices):
            lines.append((f" … {len(self.choices) - end} below", "info"))
        return lines


class PreviewPane:
    """The dynamic block under a form: refusals, counts and per-file statuses."""

    def __init__(self) -> None:
        self.lines: list[tuple[str, str | None]] = []

    def set(self, lines) -> None:
        self.lines = list(lines)

    def wrapped(self, width: int) -> list[tuple[str, str | None]]:
        wrapped: list[tuple[str, str | None]] = []
        for text, style in self.lines:
            wrapped.extend((part, style) for part in wrap_lines([text], width) or [""])
        return wrapped

    def render(self, canvas, rect) -> int:
        """Draw what fits; return how many rows were used."""
        used = 0
        for text, style in self.wrapped(rect.width):
            if used >= rect.height:
                break
            canvas.addstr(rect.y + used, rect.x, clip(text, rect.width), style)
            used += 1
        return used


class ResultPanel:
    """What an install did: its outcome lines, the ledger and a failure banner."""

    def __init__(self) -> None:
        self.lines: list[tuple[str, str | None]] = []
        self.banner: tuple[str, str] | None = None  # (message, style)

    def set(self, lines, banner: tuple[str, str] | None = None) -> None:
        self.lines = list(lines)
        self.banner = banner

    def clear(self) -> None:
        self.lines = []
        self.banner = None

    def wrapped(self, width: int) -> list[tuple[str, str | None]]:
        entries = ([self.banner] if self.banner is not None else []) + self.lines
        wrapped: list[tuple[str, str | None]] = []
        for text, style in entries:
            wrapped.extend((part, style) for part in wrap_lines([text], width) or [""])
        return wrapped

    def render(self, canvas, rect) -> int:
        """Draw what fits; return how many rows were used."""
        used = 0
        for text, style in self.wrapped(rect.width):
            if used >= rect.height:
                break
            canvas.addstr(rect.y + used, rect.x, clip(text, rect.width), style)
            used += 1
        return used


def reload_catalog(app) -> str | None:
    """Reload the app's catalog; a refusal message when it changed under a form.

    Forms plan against the catalog they opened with. If catalog.json changed on
    disk meanwhile (another process, another terminal), writing that snapshot
    would clobber it, so the caller must refuse once and re-plan.
    """
    try:
        fresh = common.load_catalog(app.library)
    except (OSError, ValueError, common.CatalogError) as error:
        return f"Could not reload the catalog: {error}"
    if fresh != app.catalog:
        app.catalog = fresh
        return (
            "The library catalog changed on disk; the plan was refreshed from it. "
            "Review it and press enter again."
        )
    return None


class ModalForm(Screen):
    """A centered modal form: focusable widgets, a preview and a discard prompt.

    Subclasses provide widgets(), body_lines() and preview_lines(), and may
    override submit(), is_dirty() and discard(). Tab cycles the focus, enter
    submits, esc and ctrl-c close after asking when the form is dirty, and q
    closes from anything that is not a text field.
    """

    title = ""
    width = 76
    help = "tab next field  enter submit  esc cancel"

    def __init__(self, app) -> None:
        self.app = app
        self.focus = 0
        self.dialog: ConfirmDialog | None = None
        self.preview = PreviewPane()
        self.message = ""
        self.closed = False

    # ---- hooks ---------------------------------------------------------

    def widgets(self) -> list:
        """The focusable widgets, in tab order."""
        return []

    def body_lines(self, width: int = 0) -> list[tuple[str, str | None]]:
        """Everything drawn above the preview: the fields themselves."""
        return []

    def preview_lines(self) -> list[tuple[str, str | None]]:
        """The dynamic preview (refusals, counts, statuses, the action state)."""
        return []

    def submit(self) -> None:
        """Act on enter; a form with nothing to do refuses in its preview."""

    def is_dirty(self) -> bool:
        """Whether closing now would throw away typed input."""
        return False

    def discard(self) -> None:
        self.close()

    # ---- state ---------------------------------------------------------

    def focused(self):
        widgets = self.widgets()
        return widgets[self.focus] if widgets else None

    def sync(self) -> None:
        """Recompute the preview, clamp the focus and update the frame."""
        count = len(self.widgets())
        self.focus = max(0, min(self.focus, count - 1)) if count else 0
        lines = list(self.preview_lines())
        if self.message and not any(text.strip() == self.message for text, _ in lines):
            lines.append((self.message, "error"))
        self.preview.set(lines)
        self.app.dirty = self.is_dirty()

    def changed(self) -> None:
        self.message = ""
        self.sync()

    def catalog_changed(self) -> bool:
        """Refuse once when catalog.json changed under the form (see reload_catalog)."""
        problem = reload_catalog(self.app)
        if problem is None:
            return False
        self.message = problem
        return True

    def close(self) -> None:
        self.closed = True
        self.app.dirty = False

    def request_close(self) -> None:
        if not self.is_dirty():
            self.close()
            return
        self.dialog = ConfirmDialog(
            "Discard this form?",
            "Nothing has been written yet.",
            options=("Discard", "Cancel"),
        )

    # ---- keys ----------------------------------------------------------

    def handle(self, key) -> None:
        if self.dialog is not None:
            self.dialog.handle(key)
            choice = self.dialog.choice
            if choice is not None:
                self.dialog = None
                if choice == "Discard":
                    self.discard()
            return
        if key in ("\x1b", "\x03"):
            self.request_close()
            return
        if key == "\t":
            count = len(self.widgets())
            if count:
                self.focus = (self.focus + 1) % count
            return
        focused = self.focused()
        if key in ENTER_KEYS:
            self.submit()
            if not self.closed:
                self.sync()
            return
        if key == "q" and not isinstance(focused, TextField):
            self.request_close()
            return
        if focused is not None and focused.handle(key):
            self.changed()

    def hints(self) -> str:
        return f" {self.help} "

    # ---- rendering -----------------------------------------------------

    def wrapped(self, lines, width: int) -> list[tuple[str, str | None]]:
        wrapped: list[tuple[str, str | None]] = []
        for text, style in lines:
            wrapped.extend((part, style) for part in wrap_lines([text], width) or [""])
        return wrapped

    def draw(self, canvas, lines, y: int, x: int, width: int, limit: int) -> int:
        for text, style in lines:
            if y >= limit:
                break
            canvas.addstr(y, x, clip(text, width), style)
            y += 1
        return y

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        width = min(rect.width, self.width)
        inner = max(1, width - 4)
        body = self.wrapped(
            [(self.title, "accent"), ("", None), *self.body_lines(inner)], inner
        )
        help_lines = self.wrapped([(self.help, "info")], inner)
        preview_rows = len(self.preview.wrapped(inner))
        height = min(rect.height, len(body) + preview_rows + len(help_lines) + 2)
        box = centered(rect, width, height)
        canvas.box(box)
        help_y = max(box.y + 1, box.bottom - 1 - len(help_lines))
        y = self.draw(canvas, body, box.y + 1, box.x + 2, inner, help_y)
        self.preview.render(canvas, Rect(y, box.x + 2, max(0, help_y - y), inner))
        self.draw(canvas, help_lines, help_y, box.x + 2, inner, box.bottom - 1)
        if self.dialog is not None:
            self.dialog.render(canvas, rect)
