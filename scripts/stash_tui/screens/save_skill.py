"""The Save section: choose a flow, then save a skill through the CLI planner.

SaveSkillForm mirrors `stash-skill SKILL`: a path or an installed name (with
search directories), a recorded source and install location, and a live
preview computed by plan_save. Nothing is written until the preview passes;
execute_save then writes the files and the catalog exactly as the CLI does.
"""

from __future__ import annotations

import curses
from pathlib import Path

import stash_common as common

from ..bridge import load as load_cli
from ..results import Refusal
from ..screens.base import Screen
from ..theme import SELECTED
from ..widgets import (
    ENTER_KEYS,
    ListEditor,
    ModalForm,
    TextField,
    clip,
)


def cli_save():
    """The save-skill CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_save_skill")


def bare_name(value: str) -> bool:
    """Whether value is a name to look up, not a path."""
    value = value.strip()
    return bool(value) and len(Path(value).parts) == 1 and value not in (".", "..")


class SaveMenu(Screen):
    """The Save section: pick the save-skill or import-settings form."""

    title = "Save"
    entries = ("Save a skill", "Import settings")

    def __init__(self, app) -> None:
        self.app = app
        self.index = 0

    def handle(self, key) -> None:
        if key in ("j", curses.KEY_DOWN):
            self.index = min(len(self.entries) - 1, self.index + 1)
        elif key in ("k", curses.KEY_UP):
            self.index = max(0, self.index - 1)
        elif key in ENTER_KEYS:
            self.open()

    def open(self) -> None:
        if self.index == 0:
            self.app.push_modal(SaveSkillForm(self.app))
            return
        from .import_settings import ImportSettingsForm

        self.app.push_modal(ImportSettingsForm(self.app))

    def hints(self) -> str:
        return " j/k choose  enter open "

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y
        canvas.addstr(y, rect.x + 2, clip("Save into the library", rect.width - 2), "accent")
        y += 2
        for index, label in enumerate(self.entries):
            if y >= rect.bottom:
                return
            chosen = index == self.index
            canvas.addstr(
                y,
                rect.x + 2,
                clip(f" {'>' if chosen else ' '} {label}", rect.width - 2),
                SELECTED if chosen else None,
            )
            y += 1


class SaveSkillForm(ModalForm):
    """Path/name, search dirs, source, install-to and a live plan_save preview."""

    title = "Save a skill"
    help = "tab next field  enter save  esc cancel"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.skill = TextField("skill", "")
        self.dirs = ListEditor()
        self.add_dir = TextField("add dir", "")
        self.source = TextField("source", "")
        self.install = TextField("install to", "")
        self.library = TextField("library", str(app.library), editable=False)
        self.plan = None
        self.resolved: Path | None = None
        self.problem = ""
        self.sync()

    # ---- state ---------------------------------------------------------

    def is_bare_name(self) -> bool:
        return bare_name(self.skill.value)

    def widgets(self) -> list:
        found = [self.skill]
        if self.is_bare_name():
            found += [self.dirs, self.add_dir]
        found += [self.source, self.install]
        return found

    def is_dirty(self) -> bool:
        return bool(
            self.skill.value
            or self.dirs.items
            or self.add_dir.value
            or self.source.value
            or self.install.value
        )

    def can_save(self) -> bool:
        return self.plan is not None

    def sync(self) -> None:
        self.refresh()
        super().sync()

    def refresh(self) -> None:
        """Resolve the source and recompute the plan (or the refusal)."""
        self.plan = None
        self.resolved = None
        self.problem = ""
        value = self.skill.value.strip()
        if not value:
            self.problem = "type a skill name or directory path"
            return
        search = [
            Path(directory).expanduser().resolve()
            for directory in self.dirs.items
            if directory.strip()
        ]
        try:
            self.resolved = cli_save().locate_skill(value, search)
        except ValueError as error:
            self.problem = str(error)
            return
        if not (self.resolved / "SKILL.md").is_file():
            self.problem = "skill must be a directory containing SKILL.md"
            return
        try:
            self.plan = cli_save().plan_save(
                self.app.library,
                self.resolved,
                self.source.value.strip() or None,
                self.install.value.strip() or None,
            )
        except Refusal as error:
            self.problem = str(error)
        except (OSError, common.CatalogError, ValueError) as error:
            self.problem = f"Refused skill: {error}"

    def add_search_dir(self) -> None:
        value = self.add_dir.value.strip()
        if not value:
            return
        self.dirs.items.append(value)
        self.dirs.index = len(self.dirs.items) - 1
        self.add_dir.value = ""
        self.changed()

    # ---- keys ----------------------------------------------------------

    def handle(self, key) -> None:
        if (
            self.dialog is None
            and key in ENTER_KEYS
            and self.focused() is self.add_dir
            and self.add_dir.value.strip()
        ):
            self.add_search_dir()
            return
        super().handle(key)

    def submit(self) -> None:
        if self.catalog_changed():
            self.sync()
            return
        if self.plan is None:
            self.message = self.problem or "nothing to save yet"
            return
        outcome = cli_save().execute_save(self.app.library, self.plan)
        messages = [line.message for line in outcome.lines]
        if outcome.code != 0:
            self.message = "; ".join(messages) or "the save failed"
            return
        self.app.show_toast("; ".join(messages))
        self.close()
        self.app.library_view.refresh()

    # ---- rendering -----------------------------------------------------

    def body_lines(self, width: int = 0) -> list[tuple[str, str | None]]:
        focused = self.focused()
        lines = list(self.skill.lines(focused is self.skill, width))
        if self.is_bare_name():
            lines.append((" search directories:", "accent"))
            lines += self.dirs.lines(focused is self.dirs)
            if self.resolved is not None:
                lines.append((f" resolved: {self.resolved}", "ok"))
            lines += self.add_dir.lines(focused is self.add_dir, width)
        lines += self.source.lines(focused is self.source, width)
        lines += self.install.lines(focused is self.install, width)
        lines += self.library.lines(False, width)
        return lines

    def preview_lines(self) -> list[tuple[str, str | None]]:
        lines: list[tuple[str, str | None]] = [(" preview:", "accent")]
        if self.problem:
            lines.append((f" refused: {self.problem}", "error"))
        elif self.plan is not None:
            plan = self.plan
            lines.append((f" files to copy: {len(plan.files)}", "ok"))
            lines.append((f" destination: {plan.destination}", None))
            skipped = ", ".join(str(path) for path in plan.skipped) or "none"
            lines.append((f" skipped: {skipped}", "warn" if plan.skipped else None))
            lines.append((f" install to: {plan.record['install_to']}", None))
            lines.append((f" source: {plan.record['source']}", None))
        if self.can_save():
            lines.append((" [ Save ]  enter saves", "ok"))
        else:
            lines.append((" [ Save ]  disabled until the preview passes", "info"))
        return lines
