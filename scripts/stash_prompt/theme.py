"""Glyphs, SGR styles and display-width helpers for the prompt widgets.

Every glyph has an ASCII fallback, chosen per glyph only when the output
encoding cannot represent it. Colors are SGR sequences only, and they are
switched off for NO_COLOR / --no-color / non-color terminals; cursor control
(used by the widgets themselves) is unaffected.
"""

from __future__ import annotations

import re
import unicodedata

GLYPHS = {
    "intro": "┌",
    "outro": "└",
    "bar": "│",
    "active": "◆",
    "submitted": "◇",
    "selected": "●",
    "unselected": "○",
    "checked": "◼",
    "unchecked": "◻",
    "ellipsis": "…",
    "tick": "✓",
    "cross": "✗",
    "check": "✔",
    "alert": "▲",
    "info": "ℹ",
    "warning": "!",
    "arrow-up": "↑",
    "arrow-down": "↓",
    "separator": "·",
    "dash": "─",
    "corner-top": "╮",
    "corner-left": "├",
    "corner-bottom": "╯",
}

ASCII_GLYPHS = {
    "intro": "+",
    "outro": "+",
    "bar": "|",
    "active": "*",
    "submitted": "o",
    "selected": "*",
    "unselected": "o",
    "checked": "[x]",
    "unchecked": "[ ]",
    "ellipsis": "...",
    "tick": "v",
    "cross": "x",
    "check": "v",
    "alert": "!",
    "info": "i",
    "warning": "!",
    "arrow-up": "^",
    "arrow-down": "v",
    "separator": "-",
    "dash": "-",
    "corner-top": "+",
    "corner-left": "+",
    "corner-bottom": "+",
}

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SPINNER_FRAMES_ASCII = "|/-\\"

SGR = {
    "reset": "\x1b[0m",
    "bold": "\x1b[1m",
    "dim": "\x1b[2m",
    "italic": "\x1b[3m",
    "inverse": "\x1b[7m",
    "red": "\x1b[31m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "cyan": "\x1b[36m",
}


def encodable(text: str, encoding: str) -> bool:
    """Whether encoding can represent text (unknown encodings say no)."""
    try:
        text.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


class Theme:
    """Glyphs and styles for one output stream."""

    def __init__(self, encoding: str = "utf-8", color: bool = False) -> None:
        self.encoding = encoding
        self.color = color

    def glyph(self, name: str) -> str:
        symbol = GLYPHS[name]
        if encodable(symbol, self.encoding):
            return symbol
        return ASCII_GLYPHS.get(name, "?")

    def frames(self) -> list[str]:
        """The spinner frames the encoding can represent."""
        if encodable(SPINNER_FRAMES, self.encoding):
            return list(SPINNER_FRAMES)
        return list(SPINNER_FRAMES_ASCII)

    def style(self, name: str, text: str) -> str:
        if not self.color or not text:
            return text
        return f"{SGR[name]}{text}{SGR['reset']}"


# SGR sequences are zero-width when measuring or clipping a line.
_SGR = re.compile(r"\x1b\[[0-9;]*m")


def char_width(char: str) -> int:
    """Display cells one character takes (0 for combining marks)."""
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def display_width(text: str) -> int:
    """Display width of text, ignoring SGR color sequences."""
    return sum(char_width(char) for char in _SGR.sub("", text))


def clip(text: str, width: int | None, ellipsis: str = "…") -> str:
    """Cut text to width display cells, keeping SGR sequences, ending in ellipsis."""
    if width is None or display_width(text) <= width:
        return text
    if width <= 0:
        return ""
    if display_width(ellipsis) > width:
        ellipsis = ""
    limit = width - display_width(ellipsis)
    out: list[str] = []
    used = 0
    styled = False
    index = 0
    while index < len(text):
        match = _SGR.match(text, index)
        if match:
            out.append(match.group())
            styled = True
            index = match.end()
            continue
        char = text[index]
        if used + char_width(char) > limit:
            break
        out.append(char)
        used += char_width(char)
        index += 1
    result = "".join(out) + ellipsis
    if styled:
        result += SGR["reset"]
    return result
