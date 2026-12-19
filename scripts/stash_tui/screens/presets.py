"""The Presets screen: master/detail, membership, removal and install.

Presets are read from the catalog the CLI writes; the describe/print_installs
text comes from the CLI itself, so this screen and `stash-skill preset list`
never drift. Every catalog change goes through preset.py's extracted
functions, and the catalog is written only when a flow is confirmed.
"""

from __future__ import annotations

import curses
import io
from contextlib import redirect_stdout

import stash_common as common

from ..bridge import load as load_cli
from ..layout import Rect
from ..results import Refusal
from ..screens.base import Screen
from ..widgets import (
    ENTER_KEYS,
    Banner,
    Checkbox,
    Choice,
    ConfirmDialog,
    ModalForm,
    MultiSelect,
    ResultPanel,
    Row,
    Table,
    TextField,
    clip,
    reload_catalog,
    wrap_lines,
)

def cli_preset():
    """The preset CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_preset")


def installs_lines(installs: list) -> list[str]:
    """The CLI's own install-record text (print_installs writes it to stdout)."""
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        cli_preset().print_installs(installs)
    return [line.strip() for line in buffer.getvalue().splitlines()]


def members_text(preset: dict) -> str:
    return f"{len(preset.get('skills', []))} skills, {len(preset.get('settings', []))} settings"


def installs_text(preset: dict) -> str:
    lines = installs_lines(preset.get("installs", []))
    return "; ".join(lines) if lines else "never installed"


def library_choices(catalog: dict) -> list[Choice]:
    """Every saved skill and settings file as a checkable picker line."""
    choices: list[Choice] = []
    groups = (
        ("Skills", "skill", catalog.get("skills", [])),
        ("Settings", "setting", catalog.get("assets", [])),
    )
    for label, kind, records in groups:
        names = sorted(item["name"] for item in records if isinstance(item.get("name"), str))
        choices.append(Choice(f"{label} ({len(names)})", selectable=False))
        choices += [Choice(name, ref=(kind, name)) for name in names]
        if not names:
            choices.append(Choice("(none saved)", selectable=False))
    return choices


def member_rows(catalog: dict, preset: dict) -> list[Row]:
    """The preset's members with whether the library still has them."""
    skills, assets = cli_preset().member_records(catalog)
    rows: list[Row] = []
    for kind, names, records in (
        ("skill", preset.get("skills", []), skills),
        ("setting", preset.get("settings", []), assets),
    ):
        for name in names:
            status = "saved" if name in records else "MISSING from the library"
            rows.append(Row((kind, name, status), ref=(kind, name), style=kind))
    return rows


class PresetDetail:
    """One preset: the CLI's describe/install text over its member table."""

    def __init__(self, catalog: dict, name: str) -> None:
        self.catalog = catalog
        self.name = name
        self.table = Table(("KIND", "MEMBER", "IN LIBRARY"), weights=(2, 4, 4))
        self.rebuild()

    def preset(self) -> dict | None:
        return cli_preset().find_preset(self.catalog, self.name)

    def rebuild(self) -> None:
        entry = self.preset()
        self.table.set_rows(member_rows(self.catalog, entry) if entry is not None else [])

    def header_lines(self) -> list[tuple[str, str | None]]:
        entry = self.preset()
        if entry is None:
            return [(f" preset {self.name!r} is no longer in the library", "error")]
        lines: list[tuple[str, str | None]] = [(f" {cli_preset().describe(entry)}", "accent")]
        installs = installs_lines(entry.get("installs", []))
        lines += [(f" {line}", "info") for line in installs]
        if not installs:
            lines.append((" no installs recorded", "info"))
        return lines

    def member(self) -> tuple[str, str] | None:
        row = self.table.selected_row()
        return row.ref if row is not None else None

    def handle(self, key) -> str | None:
        if key == "\x1b":
            return "back"
        if key in ("j", curses.KEY_DOWN):
            self.table.move(1)
        elif key in ("k", curses.KEY_UP):
            self.table.move(-1)
        elif key in ("g", curses.KEY_HOME):
            self.table.move(-len(self.table.rows))
        elif key in ("G", curses.KEY_END):
            self.table.move(len(self.table.rows))
        return None

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y
        for text, style in self.header_lines():
            for part in wrap_lines([text], rect.width):
                if y >= rect.bottom:
                    return
                canvas.addstr(y, rect.x, clip(part, rect.width), style)
                y += 1
        if y < rect.bottom:
            canvas.addstr(y, rect.x, clip(" members:", rect.width), "accent")
            y += 1
        self.table.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))


class PresetForm(ModalForm):
    """A new preset (name + members), or the member checklist of one preset."""

    help = "tab next field  space toggle  enter apply  esc cancel"

    def __init__(self, app, preset_name: str | None = None) -> None:
        super().__init__(app)
        self.preset_name = preset_name
        self.name = TextField("name", "")
        self.picker = MultiSelect(library_choices(app.catalog))
        self.original: list[tuple[str, str]] = []
        if preset_name is None:
            self.title = "New preset"
        else:
            entry = cli_preset().find_preset(app.catalog, preset_name) or {}
            self.title = f"Members of preset {preset_name!r}"
            self.original = [
                (kind, name)
                for kind, names in (
                    ("skill", entry.get("skills", [])),
                    ("setting", entry.get("settings", [])),
                )
                for name in names
            ]
            self.picker.set_checked(self.original)
        self.applied = False
        self.result_message = ""
        self.sync()

    # ---- state ---------------------------------------------------------

    def widgets(self) -> list:
        return [self.picker] if self.preset_name is not None else [self.name, self.picker]

    def checked(self) -> list[tuple[str, str]]:
        return list(self.picker.checked_refs())

    def checked_of(self, kind: str) -> list[str]:
        return [name for member_kind, name in self.checked() if member_kind == kind]

    def is_dirty(self) -> bool:
        if self.preset_name is None:
            return bool(self.name.value or self.checked())
        return set(self.checked()) != set(self.original)

    def problem(self) -> str | None:
        if self.preset_name is not None:
            return None
        name = self.name.value
        preset = cli_preset()
        reason = preset.name_problem(name) or (
            None if self.checked() else preset.empty_problem(name)
        )
        return f"Refused: {reason}" if reason else None

    def submit(self) -> None:
        if self.catalog_changed():
            self.sync()
            return
        problem = self.problem()
        if problem:
            self.message = problem
            return
        catalog = self.app.catalog
        preset = cli_preset()
        try:
            if self.preset_name is None:
                name = self.name.value
                entry, created = preset.add_members(
                    catalog, name, self.checked_of("skill"), self.checked_of("setting")
                )
                self.result_message = preset.add_message(name, entry, created)
            else:
                self.result_message = self.apply_members(catalog, preset)
                if not self.result_message:
                    self.message = "No preset changes."
                    return
        except Refusal as error:
            self.message = str(error)
            return
        try:
            common.write_catalog(self.app.library, catalog)
        except OSError as error:
            self.message = f"Could not write the catalog: {error}"
            return
        self.applied = True
        self.close()

    def apply_members(self, catalog: dict, preset) -> str:
        """Write the checked/unchecked difference for one existing preset."""
        name = self.preset_name
        wanted = set(self.checked())
        original = set(self.original)
        added = [ref for ref in self.checked() if ref not in original]
        removed = [ref for ref in self.original if ref not in wanted]
        messages: list[str] = []
        if added:
            entry, created = preset.add_members(
                catalog,
                name,
                [member for kind, member in added if kind == "skill"],
                [member for kind, member in added if kind == "setting"],
            )
            messages.append(preset.add_message(name, entry, created))
        if removed:
            entry, removed_whole = preset.remove_members(
                catalog,
                name,
                [member for kind, member in removed if kind == "skill"],
                [member for kind, member in removed if kind == "setting"],
            )
            messages.append(preset.remove_message(name, entry, removed_whole))
        return "; ".join(messages)

    # ---- rendering -----------------------------------------------------

    def body_lines(self, width: int = 0) -> list[tuple[str, str | None]]:
        focused = self.focused()
        lines: list[tuple[str, str | None]] = []
        if self.preset_name is None:
            lines += self.name.lines(focused is self.name, width)
        else:
            lines.append((f" editing the members of {self.preset_name!r}", "accent"))
        lines.append((" members:", "accent"))
        lines += self.picker.lines(focused is self.picker)
        return lines

    def preview_lines(self) -> list[tuple[str, str | None]]:
        lines: list[tuple[str, str | None]] = []
        problem = self.problem()
        if problem:
            lines.append((f" {problem}", "error"))
        skills = len(self.checked_of("skill"))
        settings = len(self.checked_of("setting"))
        lines.append((f" selected: {skills} skills, {settings} settings", None))
        if self.preset_name is not None and self.original and not self.checked():
            lines.append(
                (" warning: unchecking every member removes the preset and its install records", "warn")
            )
        if self.preset_name is None:
            style = "info" if problem else "ok"
            lines.append((" [ Create ]  enter creates the preset", style))
        else:
            lines.append((" [ Apply ]  enter writes the membership changes", "ok"))
        return lines


class PresetInstallForm(Screen):
    """Destination, force choice, full preflight and the install result.

    Nothing is written until plan_install passes; it lists every missing
    member and every conflict. execute_install then records the ledger, and a
    partial failure (settings after skills landed) gets a red banner.
    """

    title = "Install preset"

    def __init__(self, app, preset_name: str) -> None:
        self.app = app
        self.preset_name = preset_name
        self.destination = TextField("destination", self.initial_destination())
        self.force = Checkbox("force replace existing destinations")
        self.focus = "destination"
        self.plan = None
        self.message = ""
        self.missing: list[str] = []
        self.conflicts: list[str] = []
        self.outcome = None
        self.result = ResultPanel()
        self.cancelled = False
        self.sync()

    # ---- state ---------------------------------------------------------

    def initial_destination(self) -> str:
        entry = cli_preset().find_preset(self.app.catalog, self.preset_name) or {}
        for install in reversed(entry.get("installs", [])):
            if install.get("skills_to"):
                return install["skills_to"]
        return ""

    def members(self) -> list[tuple[str, str]]:
        entry = cli_preset().find_preset(self.app.catalog, self.preset_name) or {}
        return [("skill", name) for name in entry.get("skills", [])] + [
            ("setting", name) for name in entry.get("settings", [])
        ]

    def focused(self):
        return self.force if self.focus == "force" else self.destination

    def sync(self) -> None:
        """Re-run the whole preflight (it never writes) and split its refusal."""
        if self.outcome is not None:
            return
        self.plan = None
        self.message = ""
        self.missing = []
        self.conflicts = []
        try:
            self.plan = cli_preset().plan_install(
                self.app.library,
                self.app.catalog,
                self.members(),
                self.destination.value,
                self.force.checked,
                preset=self.preset_name,
            )
        except Refusal as error:
            lines = error.message.splitlines()
            self.message = f"Refused: {lines[0]}" if lines else str(error)
            rest = [line.strip() for line in lines[1:] if line.strip()]
            if error.code == "missing-members":
                self.missing = rest
            elif error.code == "destination-conflict":
                self.conflicts = rest

    def reason(self) -> str:
        if self.missing:
            return f"{len(self.missing)} member(s) missing from the library"
        if not self.destination.value.strip():
            return "type a destination first"
        if self.conflicts:
            return f"{len(self.conflicts)} destination conflict(s); force replaces them"
        return self.message or "the preflight did not pass"

    def button(self) -> str:
        if self.outcome is not None:
            return "[ Install ]  finished; esc closes"
        if self.plan is not None:
            parts = []
            if self.plan.skills:
                parts.append(f"{len(self.plan.skills)} skill(s)")
            if self.plan.settings:
                parts.append(f"{len(self.plan.settings)} setting(s)")
            return f"[ Install ]  enter installs {' and '.join(parts) or 'nothing'}"
        return f"[ Install ]  disabled: {self.reason()}"

    def execute(self) -> None:
        plan = self.plan
        self.outcome = cli_preset().execute_install(self.app.library, self.app.catalog, plan)
        outcome = self.outcome
        partial = (
            outcome.code != 0
            and bool(outcome.installed_skills)
            and bool(plan.settings)
            and len(outcome.installed_settings) < len(plan.settings)
        )
        lines = [
            (line.message, "ok" if line.level == "ok" else "error") for line in outcome.lines
        ]
        entry = cli_preset().find_preset(self.app.catalog, self.preset_name) or {}
        ledger = installs_lines(entry.get("installs", []))
        lines.append(("", None))
        lines.append((" install ledger:", "accent"))
        lines += [(f" {line}", None) for line in ledger] or [(" (nothing recorded)", "info")]
        banner = None
        if partial:
            banner = (
                f"PARTIAL: {len(outcome.installed_skills)} skill(s) landed in {plan.target} "
                "but the settings failed; the preset ledger records what landed.",
                "error",
            )
        self.result.set(lines, banner)

    # ---- keys ----------------------------------------------------------

    def handle(self, key) -> None:
        if self.outcome is not None:
            if key == "\x1b":
                self.cancelled = True
            return
        if key == "\x1b":
            self.cancelled = True
        elif key == "\t":
            self.focus = "force" if self.focus == "destination" else "destination"
        elif key in ENTER_KEYS:
            problem = reload_catalog(self.app)
            self.sync()
            if problem is not None:
                self.message = problem
                return
            if self.plan is not None:
                self.execute()
        elif self.focused().handle(key):
            self.sync()

    # ---- rendering -----------------------------------------------------

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y

        def line(text: str, style: str | None = None) -> None:
            nonlocal y
            if y < rect.bottom:
                canvas.addstr(y, rect.x, clip(text, rect.width), style)
                y += 1

        line(f" Install preset {self.preset_name!r}", "accent")
        if self.outcome is not None:
            y += self.result.render(
                canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width)
            )
            line(f" {self.button()}", "ok")
            return
        for text, style in self.destination.lines(self.focus == "destination", rect.width):
            line(text, style)
        for text, style in self.force.lines(self.focus == "force"):
            line(text, style)
        if self.message:
            for part in wrap_lines([self.message], max(1, rect.width - 2)):
                line(f" {part}", "error")
        for entry in self.missing:
            line(f"   missing: {entry}", "warn")
        for entry in self.conflicts:
            line(f"   conflict: {entry}", "warn")
        line(f" {self.button()}", "ok" if self.plan is not None else "info")
        line(" enter checks and installs; esc cancels", "info")


class PresetsView(Screen):
    """The Presets section: master/detail and the new/edit/remove/install flows."""

    title = "Presets"

    def __init__(self, app) -> None:
        self.app = app
        self.catalog = app.catalog
        self.table = Table(("NAME", "MEMBERS", "INSTALLED"), weights=(3, 3, 8))
        self.banner = Banner()
        self.mode = "table"
        self.detail: PresetDetail | None = None
        self.dialog: ConfirmDialog | None = None
        self.dialog_action: tuple | None = None
        self.form: PresetForm | None = None
        self.install: PresetInstallForm | None = None
        self.rebuild()

    # ---- state ---------------------------------------------------------

    def rebuild(self, keep=None) -> None:
        rows = [
            Row(
                (preset["name"], members_text(preset), installs_text(preset)),
                ref=preset["name"],
                style="accent",
            )
            for preset in sorted(self.catalog.get("presets", []), key=lambda item: item["name"])
        ]
        self.table.set_rows(rows, keep=keep)

    def refresh(self, keep=None) -> None:
        try:
            self.app.reload_catalog()
        except ValueError as error:
            self.banner.set(f"Could not reload the catalog: {error}", "error")
            return
        self.catalog = self.app.catalog
        self.rebuild(keep=keep)
        if self.detail is not None:
            self.detail.catalog = self.catalog
            self.detail.rebuild()

    def sync_catalog(self) -> None:
        """Pick up a catalog another screen reloaded (never while a flow owns it)."""
        if self.dialog is not None or self.form is not None or self.install is not None:
            return
        if self.app.catalog is not self.catalog:
            keep = self.selected()
            self.catalog = self.app.catalog
            self.rebuild(keep=keep)
            if self.detail is not None:
                self.detail.catalog = self.catalog
                self.detail.rebuild()

    def selected(self) -> str | None:
        row = self.table.selected_row()
        return row.ref if row is not None and isinstance(row.ref, str) else None

    def current_name(self) -> str | None:
        if self.mode == "detail" and self.detail is not None:
            return self.detail.name
        return self.selected()

    def reveal(self, name: str) -> bool:
        """Select one preset and open its detail; False when it is gone."""
        self.sync_catalog()
        self.mode = "table"
        self.detail = None
        self.rebuild(keep=name)
        if self.selected() != name:
            return False
        self.open_detail()
        return self.detail is not None

    def captures_text(self) -> bool:
        return self.dialog is not None or self.form is not None or self.install is not None

    def hints(self) -> str:
        if self.dialog is not None:
            return " tab choose  enter confirm  esc cancel "
        if self.form is not None:
            return self.form.hints()
        if self.install is not None:
            return " type destination  tab force  enter install  esc cancel "
        if self.mode == "detail":
            return " j/k move  d remove member  a members  i install  esc back "
        return " n new  enter details  a members  i install  d remove "

    # ---- keys ----------------------------------------------------------

    def handle(self, key) -> None:
        self.sync_catalog()
        if self.dialog is not None:
            self.dialog.handle(key)
            if self.dialog.choice is not None:
                self.resolve_dialog()
            return
        if self.form is not None:
            self.form.handle(key)
            if self.form.closed:
                self.finish_form()
            return
        if self.install is not None:
            self.install.handle(key)
            if self.install.cancelled:
                self.install = None
                self.refresh(keep=self.selected())
            return
        if self.mode == "detail" and self.detail is not None:
            if self.detail.handle(key) == "back":
                self.detail = None
                self.mode = "table"
                return
            if key == "d":
                self.request_remove_member()
            elif key == "a":
                self.request_edit_members()
            elif key == "i":
                self.request_install()
            return
        self.handle_table(key)

    def handle_table(self, key) -> None:
        if key in ("j", curses.KEY_DOWN):
            self.table.move(1)
        elif key in ("k", curses.KEY_UP):
            self.table.move(-1)
        elif key in ("g", curses.KEY_HOME):
            self.table.move(-len(self.table.rows))
        elif key in ("G", curses.KEY_END):
            self.table.move(len(self.table.rows))
        elif key in ENTER_KEYS:
            self.open_detail()
        elif key == "n":
            self.form = PresetForm(self.app)
        elif key == "a":
            self.request_edit_members()
        elif key == "i":
            self.request_install()
        elif key == "d":
            self.request_remove_preset()

    # ---- detail and forms ----------------------------------------------

    def open_detail(self) -> None:
        name = self.selected()
        if name is None:
            return
        self.detail = PresetDetail(self.catalog, name)
        self.mode = "detail"

    def request_edit_members(self) -> None:
        name = self.current_name()
        if name is not None:
            self.form = PresetForm(self.app, name)

    def request_install(self) -> None:
        name = self.current_name()
        if name is not None:
            self.install = PresetInstallForm(self.app, name)

    def finish_form(self) -> None:
        form = self.form
        self.form = None
        if form is None:
            return
        if form.applied:
            self.banner.set(form.result_message, "ok")
        keep = form.preset_name or (form.name.value if form.applied else self.selected())
        self.refresh(keep=keep)
        if self.mode == "detail" and self.detail is not None and self.detail.preset() is None:
            # The last member was unchecked: the preset (and its installs) is gone.
            self.detail = None
            self.mode = "table"

    # ---- removal -------------------------------------------------------

    def request_remove_preset(self) -> None:
        name = self.selected()
        if name is None:
            return
        entry = cli_preset().find_preset(self.catalog, name) or {}
        count = len(entry.get("installs", []))
        self.dialog = ConfirmDialog(
            f"Remove preset {name!r}?",
            f"Its {count} install record(s) are removed too; "
            "copies already installed are not touched.",
            options=("Remove", "Cancel"),
        )
        self.dialog_action = ("preset", name)

    def request_remove_member(self) -> None:
        if self.detail is None:
            return
        member = self.detail.member()
        if member is None:
            return
        kind, name = member
        self.dialog = ConfirmDialog(
            f"Remove {kind} {name!r} from preset {self.detail.name!r}?",
            "Install records stay unless this is the preset's last member.",
            options=("Remove", "Cancel"),
        )
        self.dialog_action = ("member", self.detail.name, kind, name)

    def resolve_dialog(self) -> None:
        choice = self.dialog.choice
        action = self.dialog_action
        self.dialog = None
        self.dialog_action = None
        if choice != "Remove" or action is None:
            return
        if action[0] == "preset":
            self.remove_members(action[1], None, None)
        else:
            _, preset_name, kind, name = action
            self.remove_members(preset_name, kind, name)

    def remove_members(self, preset_name: str, kind: str | None, name: str | None) -> None:
        skills = [name] if kind == "skill" and name else []
        settings = [name] if kind == "setting" and name else []
        preset = cli_preset()
        try:
            entry, removed_whole = preset.remove_members(
                self.app.catalog, preset_name, skills, settings
            )
        except Refusal as error:
            self.banner.set(str(error), "error")
            return
        try:
            common.write_catalog(self.app.library, self.app.catalog)
        except OSError as error:
            self.banner.set(f"Could not write the catalog: {error}", "error")
            return
        if removed_whole:
            self.detail = None
            self.mode = "table"
        self.banner.set(preset.remove_message(preset_name, entry, removed_whole), "ok")
        self.refresh(keep=preset_name)

    # ---- rendering -----------------------------------------------------

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        if self.form is not None:
            self.form.render(canvas, rect)
            return
        if self.install is not None:
            self.install.render(canvas, rect)
            return
        y = rect.y
        y += self.banner.render(
            canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width)
        )
        remaining = Rect(y, rect.x, max(0, rect.bottom - y), rect.width)
        if self.mode == "detail" and self.detail is not None:
            self.detail.render(canvas, remaining)
        elif not self.table.rows:
            if not remaining.empty:
                canvas.addstr(y, rect.x, clip(cli_preset().EMPTY_PRESETS, rect.width), "info")
        else:
            self.table.render(canvas, remaining)
        if self.dialog is not None:
            self.dialog.render(canvas, rect)
