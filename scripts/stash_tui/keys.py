"""Key bindings for the Workbench, grouped by context.

The M7 help overlay renders this data, so every binding users can discover is
described here once.
"""

from __future__ import annotations

KEYMAP = {
    "global": (
        ("q", "quit"),
        ("ctrl-c", "quit"),
        ("?", "help"),
        ("tab", "switch between the section rail and the pane"),
    ),
    "rail": (
        ("1-5", "jump to a section"),
        ("j / down", "next section"),
        ("k / up", "previous section"),
    ),
    "table": (
        ("j / down", "next row"),
        ("k / up", "previous row"),
        ("enter", "open the selected item"),
        ("/", "filter"),
    ),
    "detail": (
        ("esc", "back to the table"),
    ),
    "form": (
        ("tab", "next field"),
        ("enter", "submit"),
        ("esc", "cancel"),
    ),
    "dialog": (
        ("y", "confirm"),
        ("n", "decline"),
        ("esc", "cancel"),
    ),
}

CONTEXTS = tuple(KEYMAP)
