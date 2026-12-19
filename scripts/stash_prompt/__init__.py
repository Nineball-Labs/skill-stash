"""Interactive prompt toolkit for the skill-stash CLIs (standard library only).

The public façade: terminal plumbing from :mod:`stash_prompt.terminal`, key
decoding from :mod:`stash_prompt.keys`, and the Clack-style components from
:mod:`stash_prompt.widgets` behind :class:`stash_prompt.prompter.Prompter`.
"""

from __future__ import annotations

from .keys import Decoder, Key, Keys, decode
from .prompter import Prompter
from .terminal import Terminal, available, color_enabled, encoding, size
from .theme import Theme
from .widgets import (
    Cancel,
    Interrupt,
    Option,
    Spinner,
    Writer,
    confirm,
    intro,
    multiselect,
    note,
    outro,
    select,
    summary,
    text,
)

__all__ = [
    "Cancel",
    "Decoder",
    "Interrupt",
    "Key",
    "Keys",
    "Option",
    "Prompter",
    "Spinner",
    "Terminal",
    "Theme",
    "Writer",
    "available",
    "color_enabled",
    "confirm",
    "decode",
    "encoding",
    "intro",
    "multiselect",
    "note",
    "outro",
    "select",
    "size",
    "summary",
    "text",
]
