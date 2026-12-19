"""The interactive main menu and its entry registry.

A flow is a callable ``flow(prompt, ctx) -> int``:

* ``prompt`` is a :class:`stash_prompt.prompter.Prompter`: the widgets the flow
  drives (``select``, ``text``, ``note``, ...). It carries the terminal width
  and height, so every flow redraws row-safely.
* ``ctx`` is a :class:`Context`: the resolved library directory, the color
  setting and the terminal size. ``ctx.catalog()`` loads the library catalog.
* the returned status is the flow's own exit code; the menu ignores it and
  shows itself again once the flow returns. A flow that backs out raises
  :class:`stash_prompt.widgets.Cancel`, which also returns to the menu; a flow
  that wants to end the whole session raises :class:`Quit`.

Entries whose flow has not landed yet use :func:`placeholder`, so a new
milestone only has to put its real callable in :func:`default_entries`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import stash_common as common
from stash_flows import library, save, settings
from stash_prompt.prompter import Prompter
from stash_prompt.widgets import Cancel, Interrupt


class Quit(Exception):
    """The Quit entry was chosen: leave the menu."""


@dataclass
class Context:
    """What a flow may need besides the prompt itself."""

    library: Path
    no_color: bool = False
    width: int | None = None
    height: int | None = None

    def catalog(self) -> dict:
        """The library catalog (raises ``stash_common.CatalogError``)."""
        return common.load_catalog(self.library)


Flow = Callable[[Prompter, Context], int]


@dataclass
class Entry:
    """One menu line: the label shown and the flow it starts."""

    label: str
    flow: Flow


def placeholder(label: str) -> Flow:
    """A flow for an entry whose real one has not landed yet."""

    def flow(prompt: Prompter, ctx: Context) -> int:
        prompt.note("not available yet", title=label)
        return 0

    return flow


def _quit(prompt: Prompter, ctx: Context) -> int:
    raise Quit()


def default_entries() -> list[Entry]:
    """The menu, in display order; replace a placeholder when its flow lands."""
    return [
        Entry("Save a skill", save.flow),
        Entry("Import settings", settings.flow),
        Entry("Browse/show/remove library items", library.flow),
        Entry("Create/edit/install a preset", placeholder("Create/edit/install a preset")),
        Entry("Set up agent roles for a project", placeholder("Set up agent roles for a project")),
        Entry("Doctor", placeholder("Doctor")),
        Entry("Update", placeholder("Update")),
        Entry("Quit", _quit),
    ]


ENTRIES = default_entries()


def run_menu(prompt: Prompter, ctx: Context, entries: list[Entry] | None = None) -> int:
    """Loop over the menu until Quit (0), Esc (0) or Ctrl-C (130).

    After every flow the menu returns with a blank line separating the flow's
    output from the next menu, the way Clack stacks prompts.
    """
    entries = ENTRIES if entries is None else list(entries)
    prompt.intro("stash-skill")
    while True:
        try:
            index = prompt.select(
                "What would you like to do?", [entry.label for entry in entries]
            )
        except Cancel:
            # Esc on the top-level menu quits; there is no parent to return to.
            prompt.outro("Bye")
            return 0
        except (Interrupt, KeyboardInterrupt):
            prompt.writer.line("Cancelled")
            return 130
        try:
            entries[index].flow(prompt, ctx)
        except Quit:
            prompt.outro("Bye")
            return 0
        except Cancel:
            pass  # the flow backed out: show the menu again
        except (Interrupt, KeyboardInterrupt):
            prompt.writer.line("Cancelled")
            return 130
        # One gutter row between the flow's output and the menu: gutter
        # primitives already end with one, plain output gets one, and a bare
        # bar needs nothing after it.
        bar = prompt.theme.glyph("bar")
        last = getattr(prompt.writer, "last_line", None)
        if last is None:
            prompt.writer.line()
        elif last != bar:
            prompt.writer.line(bar)


__all__ = [
    "Context",
    "ENTRIES",
    "Entry",
    "Flow",
    "Quit",
    "default_entries",
    "placeholder",
    "run_menu",
]
