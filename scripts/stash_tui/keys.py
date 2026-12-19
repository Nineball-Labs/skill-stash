"""Key bindings for the Workbench, grouped by context.

The help overlay (``?``) renders this data, so every binding users can
discover is described here once. Contexts follow the screens: global and rail
keys, each section (library tables and details, presets, setup, the System
tabs), and the shared form, dialog and help overlays.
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
    "presets": (
        ("n", "new preset"),
        ("a", "edit the members"),
        ("i", "install the preset"),
        ("d", "remove the preset or member"),
    ),
    "setup": (
        ("tab / up / down", "move between fields and roles"),
        ("enter", "reload the project, pick a model, or write"),
        ("left / right", "previous / next step"),
        ("m", "models only"),
        ("f", "force replace differing files"),
        ("c / space", "toggle the CLAUDE.md import"),
        ("p", "preview the report JSON"),
        ("r", "refresh the install plan"),
    ),
    "system": (
        ("[ / ]", "switch between Doctor and Update"),
    ),
    "doctor": (
        ("up / down", "move between messages"),
        ("g / G", "first / last message"),
        ("enter", "open the referenced item or preset"),
        ("/", "filter messages (esc clears)"),
        ("l", "cycle the level filter"),
        ("j", "the whole report as JSON"),
        ("r", "run the checks again"),
    ),
    "update": (
        ("tab", "switch between the buttons"),
        ("enter", "run the focused button"),
        ("c", "check now (fetch, then reassess)"),
        ("u", "update (fast-forward only)"),
        ("r", "reread the checkout state"),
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
    "help": (
        ("? / esc", "close"),
        ("j / k", "scroll one line"),
        ("space / b", "page down / up"),
        ("g / G", "top / bottom"),
    ),
}

CONTEXTS = tuple(KEYMAP)
