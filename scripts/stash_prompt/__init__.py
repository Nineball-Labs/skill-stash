"""Interactive prompt toolkit for the skill-stash CLIs (standard library only).

The public façade: terminal plumbing from :mod:`stash_prompt.terminal` and key
decoding from :mod:`stash_prompt.keys`. Widgets live in later modules.
"""

from __future__ import annotations

from .keys import Decoder, Key, decode, read_key
from .terminal import Terminal, available, color_enabled, encoding, size

__all__ = [
    "Decoder",
    "Key",
    "Terminal",
    "available",
    "color_enabled",
    "decode",
    "encoding",
    "read_key",
    "size",
]
