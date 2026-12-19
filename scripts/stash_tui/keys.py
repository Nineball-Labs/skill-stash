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
        ("up", "previous row"),
        ("g / G", "first / last row"),
        ("enter", "open the selected item"),
        ("/", "filter (esc clears it)"),
        ("k", "cycle the kind filter"),
        ("o", "cycle the sort order"),
        ("d", "remove the selected item"),
        ("i", "install the selected item"),
        ("p", "edit preset membership"),
    ),
    "detail": (
        ("j / k", "scroll one line"),
        ("space / b", "page down / up"),
        ("g / G", "top / bottom"),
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
