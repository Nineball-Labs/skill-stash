"""The Import settings modal: files, name, force and per-file statuses.

ImportSettingsForm mirrors `stash-skill import-settings FILE...`: every file is
validated with plan_imports first and shown with its exact CLI message; only
when all of them are valid does execute_imports write anything.
"""

from __future__ import annotations

import stash_common as common

from ..bridge import load as load_cli
from ..widgets import Checkbox, ENTER_KEYS, ListEditor, ModalForm, TextField


def cli_import():
    """The import-settings CLI script as a module (loaded through the bridge)."""
    return load_cli("stash_cli_import_settings")


class ImportSettingsForm(ModalForm):
    """A multi-file list, an optional name, force, and the per-file statuses."""

    title = "Import settings"
    help = "tab next field  enter import  esc cancel"

    def __init__(self, app) -> None:
        super().__init__(app)
        self.files = ListEditor()
        self.add_file = TextField("add file", "")
        self.name = TextField("name", "")
        self.force = Checkbox("force replace a different-source save")
        self.items = []
        self.outcome = None
        self.problem = ""
        self.sync()

    # ---- state ---------------------------------------------------------

    def widgets(self) -> list:
        found = [self.files, self.add_file]
        if len(self.files.items) == 1:
            found.append(self.name)
        found.append(self.force)
        return found

    def is_dirty(self) -> bool:
        if self.outcome is not None and self.outcome.code == 0:
            return False
        return bool(
            self.files.items or self.add_file.value or self.name.value or self.force.checked
        )

    def can_submit(self) -> bool:
        return (
            not self.problem
            and bool(self.items)
            and all(item.status == "ok" for item in self.items)
            and not (self.outcome is not None and self.outcome.code == 0)
        )

    def sync(self) -> None:
        self.refresh()
        super().sync()

    def changed(self) -> None:
        self.outcome = None
        super().changed()

    def refresh(self) -> None:
        """Validate the name and plan every file (plan_imports never writes)."""
        self.problem = ""
        self.items = []
        name = self.name.value.strip()
        if name:
            if len(self.files.items) != 1:
                self.problem = "--name can only be used with a single FILE"
            elif not common.SAFE_NAME.fullmatch(name):
                self.problem = "--name must match [a-z0-9][a-z0-9._-]*"
        if not self.files.items:
            self.problem = self.problem or "add at least one settings file"
            return
        if self.problem:
            return
        try:
            self.items = cli_import().plan_imports(
                self.app.library,
                self.app.catalog,
                self.files.items,
                name or None,
                self.force.checked,
            )
        except (OSError, common.CatalogError) as error:
            self.problem = str(error)

    def add_path(self) -> None:
        value = self.add_file.value.strip()
        if not value:
            return
        self.files.items.append(value)
        self.files.index = len(self.files.items) - 1
        self.add_file.value = ""
        self.changed()

    # ---- keys ----------------------------------------------------------

    def handle(self, key) -> None:
        if (
            self.dialog is None
            and key in ENTER_KEYS
            and self.focused() is self.add_file
            and self.add_file.value.strip()
        ):
            self.add_path()
            return
        super().handle(key)

    def submit(self) -> None:
        if self.outcome is not None and self.outcome.code == 0:
            return
        if self.catalog_changed():
            self.outcome = None
            self.refresh()
            super().sync()
            return
        if not self.can_submit():
            self.message = self.problem or "fix the refused files first"
            return
        self.outcome = cli_import().execute_imports(
            self.app.library, self.app.catalog, self.items
        )
        for line in self.outcome.lines:
            if line.level != "ok":
                self.message = line.message
        self.app.library_view.refresh()

    # ---- rendering -----------------------------------------------------

    def body_lines(self, width: int = 0) -> list[tuple[str, str | None]]:
        focused = self.focused()
        lines: list[tuple[str, str | None]] = [(" settings files:", "accent")]
        lines += self.files.lines(focused is self.files)
        lines += self.add_file.lines(focused is self.add_file, width)
        name_lines = self.name.lines(focused is self.name, width)
        if len(self.files.items) != 1:
            name_lines = [(text + "  (only for a single file)", None) for text, _ in name_lines]
        lines += name_lines
        lines += self.force.lines(focused is self.force)
        return lines

    def preview_lines(self) -> list[tuple[str, str | None]]:
        lines: list[tuple[str, str | None]] = []
        if self.problem:
            lines.append((f" {self.problem}", "error"))
        for item in self.items:
            if item.status == "ok":
                lines.append((f" ok: {item.source} -> {item.destination}", "ok"))
            else:
                lines.append((f" {item.message}", "error"))
        if self.outcome is not None:
            lines.append(("", None))
            for line in self.outcome.lines:
                lines.append((f" {line.message}", "ok" if line.level == "ok" else "error"))
        if self.can_submit():
            lines.append((" [ Import ]  enter writes the valid files", "ok"))
        elif self.outcome is not None and self.outcome.code == 0:
            lines.append((" [ Import ]  done; esc closes", "ok"))
        else:
            lines.append((" [ Import ]  disabled until every file is valid", "info"))
        return lines
