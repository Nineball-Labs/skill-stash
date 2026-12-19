"""The Setup section: profile, models and install for one project directory.

SetupView mirrors `stash-skill setup DIR`: the profile is detected and then
merged with an existing .agents/setup.json (existing values win, exactly like
run()), models come from that file, and the install step is setup.py's own
build_plan plus the same read_text comparison the CLI makes. Statuses, notes,
conflict refusals and partial writes are therefore the CLI's own wording, and
nothing is written until the final confirmation goes through write_plan.
"""

from __future__ import annotations

import curses
import json
import os
from pathlib import Path

from ..bridge import load as load_cli
from ..layout import Rect
from ..screens.base import Screen
from ..theme import SELECTED
from ..widgets import (
    ENTER_KEYS,
    Banner,
    Checkbox,
    ConfirmDialog,
    ModelPicker,
    Pager,
    Row,
    Table,
    TextField,
    centered,
    clip,
    wrap_lines,
)

STEPS = ("Profile", "Models", "Install")
STATUS_STYLES = {"create": "ok", "update": "warn", "up-to-date": "info", "skip": None}


def cli_setup():
    """The setup CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_setup")


class PreviewDialog(Screen):
    """Read-only JSON preview of what setup would install (the --detect report)."""

    title = "Preview JSON"

    def __init__(self, report: dict) -> None:
        self.report = report
        self.text = json.dumps(report, indent=2)
        self.pager = Pager(self.text.splitlines())
        self.closed = False

    def handle(self, key) -> None:
        if key == "\x1b":
            self.closed = True
        elif key in ("j", curses.KEY_DOWN):
            self.pager.scroll(1)
        elif key in ("k", curses.KEY_UP):
            self.pager.scroll(-1)
        elif key in (" ", "f", curses.KEY_NPAGE):
            self.pager.page(1)
        elif key in ("b", curses.KEY_PPAGE):
            self.pager.page(-1)
        elif key in ("g", curses.KEY_HOME):
            self.pager.home()
        elif key in ("G", curses.KEY_END):
            self.pager.end()

    def hints(self) -> str:
        return " j/k scroll  space page  esc close "

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        height = min(rect.height, max(6, min(24, len(self.pager.raw) + 3)))
        box = centered(rect, min(rect.width, 72), height)
        canvas.box(box)
        canvas.addstr(
            box.y + 1,
            box.x + 2,
            clip(f" {self.title} (read-only; esc closes)", max(0, box.width - 4)),
            "accent",
        )
        self.pager.render(
            canvas, Rect(box.y + 2, box.x + 2, max(0, box.height - 3), max(1, box.width - 4))
        )


class SetupView(Screen):
    """The Setup section: project, three steps and the install list."""

    title = "Setup"

    def __init__(self, app) -> None:
        self.app = app
        self.loaded = False
        self.banner = Banner()
        self.project = TextField("project", str(Path.cwd()))
        self.step = 0
        self.field_index = 0  # 0 is the project field, then the profile fields
        self.target: Path | None = None
        self.existing: dict | None = None
        self.config_problem = ""
        self.roles: list[dict] = []
        self.profile: dict[str, TextField] = {}
        self.models: dict[str, str] = {}
        self.model_table = Table(("ROLE", "MODEL", "PURPOSE"), weights=(3, 3, 8))
        self.picker: ModelPicker | None = None
        self.picker_role: str | None = None
        self.models_queried = False
        self.models_cache: list[str] | None = None
        self.models_only = Checkbox("models only (--models): change only the role table and model lines")
        self.force = Checkbox("force replace differing files")
        self.claude_on = True
        self.install_table = Table(("FILE", "STATUS", "NOTE"), weights=(6, 2, 6))
        self.planned: dict[Path, str] = {}
        self.changes: dict[Path, str] = {}
        self.notes: list[str] = []
        self.conflicts: list[str] = []
        self.plan_error = ""
        self.outcome: list[tuple[str, str | None]] = []
        self.dialog: ConfirmDialog | None = None
        self.dialog_action = ""

    # ---- loading -------------------------------------------------------

    def ensure_loaded(self) -> None:
        """Load the project on first use (the view is built before it is shown)."""
        if not self.loaded:
            self.load_project()

    def load_project(self) -> None:
        """Detect the profile and merge .agents/setup.json, exactly like run()."""
        self.loaded = True
        self.banner.clear()
        self.outcome = []
        self.picker = None
        self.picker_role = None
        self.config_problem = ""
        self.models_only.checked = False
        self.force.checked = False
        self.claude_on = True
        setup = cli_setup()
        target = Path(os.path.abspath(Path(self.project.value.strip() or ".").expanduser()))
        self.target = None
        if not target.is_dir():
            self.banner.set(f"Refused: project directory not found: {target}", "error")
            self.clear_plan()
            return
        self.target = target
        self.project.value = str(target)
        try:
            self.existing = setup.load_setup(target)
        except setup.SetupError as error:
            self.existing = None
            # The CLI aborts on an invalid setup.json; planning on top of it
            # (especially with force) could overwrite it, so refuse until fixed.
            self.config_problem = str(error)
            self.banner.set(f"Refused: {error}", "error")
        try:
            self.roles = setup.load_roles(self.app.library)
        except setup.SetupError as error:
            self.roles = []
            self.banner.set(f"Refused: {error}", "error")
        profile = setup.detect_profile(target)
        models: dict[str, str] = {}
        if self.existing is not None:
            profile.update(
                {
                    key: value
                    for key, value in self.existing["profile"].items()
                    if key in setup.PROFILE_KEYS
                }
            )
            role_ids = [role["id"] for role in self.roles]
            models.update(
                {
                    key: value
                    for key, value in self.existing["roles"].items()
                    if key in role_ids
                }
            )
        self.profile = {
            key: TextField(label, profile.get(key, "")) for key, label in setup.PROFILE_FIELDS
        }
        self.models = {role["id"]: models.get(role["id"], "") for role in self.roles}
        self.field_index = 1 if self.profile else 0
        self.rebuild_models()
        self.refresh_plan()

    # ---- profile state -------------------------------------------------

    def field_widgets(self) -> list[TextField]:
        return [self.project, *self.profile.values()]

    def focused_field(self) -> TextField | None:
        fields = self.field_widgets()
        if not fields:
            return None
        self.field_index = max(0, min(self.field_index, len(fields) - 1))
        return fields[self.field_index]

    def profile_values(self) -> dict[str, str]:
        return {key: field.value for key, field in self.profile.items()}

    def profile_problem(self) -> str | None:
        try:
            cli_setup().check_values(self.profile_values(), {})
        except cli_setup().SetupError as error:
            return str(error)
        return None

    def next_problem(self) -> str | None:
        if not self.roles:
            return "no roles loaded from roles.json"
        missing = [role["id"] for role in self.roles if not self.models.get(role["id"])]
        if missing:
            return (
                "no model chosen for: " + ", ".join(missing)
                + " (pass --model ROLE=provider/model for each)"
            )
        try:
            cli_setup().check_values(
                self.profile_values(), {k: v for k, v in self.models.items() if v}
            )
        except cli_setup().SetupError as error:
            return str(error)
        return None

    # ---- models state --------------------------------------------------

    def rebuild_models(self, keep=None) -> None:
        rows = [
            Row(
                (role["title"], self.models.get(role["id"]) or "not set", role["purpose"]),
                ref=role["id"],
                style="warn" if not self.models.get(role["id"]) else None,
            )
            for role in self.roles
        ]
        self.model_table.set_rows(rows, keep=keep)

    def selected_role(self) -> dict | None:
        row = self.model_table.selected_row()
        if row is None:
            return None
        return next((role for role in self.roles if role["id"] == row.ref), None)

    def open_picker(self) -> None:
        role = self.selected_role()
        if role is None:
            return
        if not self.models_queried:
            self.models_cache = cli_setup().list_models()
            self.models_queried = True
        self.picker_role = role["id"]
        self.picker = ModelPicker(
            self.models_cache, cli_setup().MODEL_PATTERN, self.models.get(role["id"], "")
        )

    def pick_model(self, model: str) -> None:
        if self.picker_role is not None:
            self.models[self.picker_role] = model
            self.rebuild_models(keep=self.picker_role)
        self.picker = None
        self.picker_role = None

    def request_anyway(self, pending: str) -> None:
        self.dialog = ConfirmDialog(
            "Not listed by `opencode models`",
            f"Use {pending!r} anyway?",
            options=("Use anyway", "Cancel"),
        )
        self.dialog_action = "anyway"

    # ---- install plan --------------------------------------------------

    def clear_plan(self) -> None:
        self.planned, self.changes, self.notes, self.conflicts = {}, {}, [], []
        self.plan_error = ""
        self.install_table.set_rows([])

    def refresh_plan(self) -> None:
        """Recompute statuses from build_plan and the same read_text comparison."""
        row = self.install_table.selected_row()
        keep = row.ref if row is not None else None
        self.planned, self.changes, self.notes, self.conflicts = {}, {}, [], []
        self.plan_error = ""
        if self.target is None:
            self.plan_error = "no project loaded"
            self.install_table.set_rows([])
            return
        if self.config_problem:
            self.plan_error = self.config_problem
            self.install_table.set_rows([])
            return
        setup = cli_setup()
        try:
            if not self.roles:
                raise setup.SetupError("no roles loaded from roles.json")
            if self.models_only.checked and not (self.target / setup.SETUP_FILE).is_file():
                raise setup.SetupError(
                    f"no {setup.SETUP_FILE} in {self.target}; run the full setup first"
                )
            profile = (
                self.existing["profile"]
                if self.models_only.checked and self.existing is not None
                else self.profile_values()
            )
            planned, notes = setup.build_plan(
                self.target,
                self.app.library,
                self.roles,
                profile,
                dict(self.models),
                self.models_only.checked,
                self.force.checked,
                not self.claude_on,
            )
        except setup.SetupError as error:
            self.plan_error = str(error)
            lines = str(error).splitlines()
            if "already exist and differ" in lines[0]:
                self.conflicts = [line.strip() for line in lines[1:] if line.strip()]
            self.install_table.set_rows([])
            return
        self.planned = planned
        self.notes = notes
        self.changes = {
            relative: text
            for relative, text in planned.items()
            if setup.read_text(self.target / relative) != text
        }
        self.rebuild_install(keep=keep)

    def rebuild_install(self, keep=None) -> None:
        setup = cli_setup()
        rows: list[Row] = []
        for relative, text in self.planned.items():
            current = setup.read_text(self.target / relative)
            if current == text:
                status = "up-to-date"
            elif os.path.lexists(self.target / relative):
                status = "update"
            else:
                status = "create"
            rows.append(
                Row((str(relative), status, ""), ref=str(relative), style=STATUS_STYLES[status])
            )
        claude = str(setup.CLAUDE_FILE)
        if self.models_only.checked:
            rows.append(Row((claude, "skip", "models only: not touched"), ref=claude, style=None))
            rows.append(
                Row((str(setup.OPENCODE_CONFIG), "skip", "models only: not touched"),
                    ref=str(setup.OPENCODE_CONFIG), style=None)
            )
        elif not self.claude_on:
            rows.append(Row((claude, "skip", "the CLAUDE.md row is off (--no-claude)"),
                            ref=claude, style=None))
        elif setup.CLAUDE_FILE not in self.planned:
            text = setup.read_text(self.target / setup.CLAUDE_FILE)
            present = text is not None and any(
                line.strip() == setup.CLAUDE_IMPORT for line in text.splitlines()
            )
            if present:
                rows.append(Row((claude, "up-to-date", ""), ref=claude, style="info"))
            else:
                rows.append(Row((claude, "skip", "not a readable file; add the import yourself"),
                                ref=claude, style=None))
        self.install_table.set_rows(rows, keep=keep)

    def toggle_claude(self) -> None:
        if self.models_only.checked:
            self.banner.set("Models only is on: CLAUDE.md is not touched.", "info")
            return
        self.claude_on = not self.claude_on
        self.refresh_plan()

    def request_write(self) -> None:
        if self.plan_error:
            self.banner.set("Refused: fix the install list first", "error")
            return
        if not self.changes:
            self.banner.set("Already up to date; nothing to write.", "info")
            return
        self.dialog = ConfirmDialog(
            "Write these files?",
            f"{len(self.changes)} file(s) change in {self.target}",
            options=("Write", "Cancel"),
        )
        self.dialog_action = "write"

    def write_files(self) -> None:
        written, error = cli_setup().write_plan(self.target, self.changes)
        self.outcome = [(f"Wrote {relative}", "ok") for relative in written]
        if error is not None:
            self.outcome.append((f"Error: {error}", "error"))
            self.banner.set(f"Error: {error}", "error")
        else:
            self.banner.set(f"Wrote {len(written)} files in {self.target}", "ok")
            self.outcome.append(
                ("Restart OpenCode in that project so it loads the new agents.", "info")
            )
            try:
                self.existing = cli_setup().load_setup(self.target)
            except cli_setup().SetupError:
                pass
        self.refresh_plan()

    def open_preview(self) -> None:
        if self.target is None:
            return
        self.app.push_modal(
            PreviewDialog(
                {
                    "project": str(self.target),
                    "configured": self.existing is not None,
                    "profile": self.profile_values(),
                    "roles": {
                        role["id"]: self.models.get(role["id"]) or None for role in self.roles
                    },
                }
            )
        )

    # ---- steps ---------------------------------------------------------

    def advance(self, need_models: bool) -> None:
        if self.step >= len(STEPS) - 1:
            return
        if need_models:
            problem = self.next_problem()
        else:
            problem = self.profile_problem()
        if problem:
            self.banner.set(f"Refused: {problem}", "error")
            return
        self.banner.clear()
        self.step += 1
        if self.step == 2:
            self.refresh_plan()

    def set_step(self, delta: int) -> None:
        step = self.step + delta
        if step > self.step:
            self.advance(need_models=step >= 2)
        elif step >= 0:
            self.banner.clear()
            self.step = step
            if self.picker is not None:
                self.picker = None
                self.picker_role = None

    # ---- keys ----------------------------------------------------------

    def captures_text(self) -> bool:
        if self.step == 0:
            return True  # every focusable in the profile step is a text field
        if self.step == 1:
            return self.picker is not None
        return False

    def hints(self) -> str:
        if self.dialog is not None:
            return " tab choose  enter confirm  esc cancel "
        if self.picker is not None:
            return " type to search  j/k pick  enter accept  esc close "
        if self.step == 0:
            return " tab next field  enter reload/next  left/right steps "
        if self.step == 1:
            return " j/k role  enter pick model  left/right steps "
        return " space toggle CLAUDE.md  m models-only  f force  p preview  enter write "

    def handle(self, key) -> None:
        self.ensure_loaded()
        if self.dialog is not None:
            self.dialog.handle(key)
            if self.dialog.choice is not None:
                self.resolve_dialog()
            return
        if self.picker is not None:
            self.handle_picker(key)
            return
        if self.step == 0:
            self.handle_profile(key)
        elif self.step == 1:
            self.handle_models(key)
        else:
            self.handle_install(key)

    def handle_profile(self, key) -> None:
        if key == "\t":
            count = len(self.field_widgets())
            if count:
                self.field_index = (self.field_index + 1) % count
            return
        if key == curses.KEY_DOWN:
            self.field_index = min(len(self.field_widgets()) - 1, self.field_index + 1)
            return
        if key == curses.KEY_UP:
            self.field_index = max(0, self.field_index - 1)
            return
        if key == curses.KEY_LEFT:
            self.set_step(-1)
            return
        if key == curses.KEY_RIGHT:
            self.set_step(1)
            return
        if key in ENTER_KEYS:
            if self.field_index == 0:
                self.load_project()
            elif self.field_index + 1 >= len(self.field_widgets()):
                self.advance(need_models=False)
            else:
                self.field_index += 1
            return
        field = self.focused_field()
        if field is not None:
            field.handle(key)

    def handle_models(self, key) -> None:
        if key in ("h", curses.KEY_LEFT):
            self.set_step(-1)
            return
        if key in ("l", curses.KEY_RIGHT):
            self.set_step(1)
            return
        if key in ("j", curses.KEY_DOWN):
            self.model_table.move(1)
        elif key in ("k", curses.KEY_UP):
            self.model_table.move(-1)
        elif key in ENTER_KEYS:
            self.open_picker()

    def handle_picker(self, key) -> None:
        picker = self.picker
        if picker is None:
            return
        picker.handle(key)
        if picker.cancelled:
            self.picker = None
            self.picker_role = None
        elif picker.pending is not None:
            self.request_anyway(picker.pending)
        elif picker.chosen is not None:
            self.pick_model(picker.chosen)

    def handle_install(self, key) -> None:
        if key in ("h", curses.KEY_LEFT):
            self.set_step(-1)
            return
        if key == "m":
            self.models_only.checked = not self.models_only.checked
            self.refresh_plan()
            return
        if key == "f":
            self.force.checked = not self.force.checked
            self.refresh_plan()
            return
        if key == "c":
            self.toggle_claude()
            return
        if key == "r":
            self.refresh_plan()
            return
        if key == "p":
            self.open_preview()
            return
        if key in ("j", curses.KEY_DOWN):
            self.install_table.move(1)
        elif key in ("k", curses.KEY_UP):
            self.install_table.move(-1)
        elif key == " ":
            row = self.install_table.selected_row()
            if row is not None and row.ref == str(cli_setup().CLAUDE_FILE):
                self.toggle_claude()
        elif key in ENTER_KEYS:
            self.request_write()

    def resolve_dialog(self) -> None:
        choice = self.dialog.choice
        action = self.dialog_action
        self.dialog = None
        self.dialog_action = ""
        picker = self.picker
        if action == "anyway" and picker is not None:
            if choice == "Use anyway":
                picker.use_anyway()
                if picker.chosen is not None:
                    self.pick_model(picker.chosen)
            else:
                picker.decline()
        elif action == "write" and choice == "Write":
            self.write_files()

    # ---- rendering -----------------------------------------------------

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        self.ensure_loaded()
        y = self.render_header(canvas, rect)
        y += self.banner.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))
        body = Rect(y, rect.x, max(0, rect.bottom - y), rect.width)
        if self.step == 0:
            self.render_profile(canvas, body)
        elif self.step == 1:
            self.render_models(canvas, body)
        else:
            self.render_install(canvas, body)
        if self.dialog is not None:
            self.dialog.render(canvas, rect)

    def render_header(self, canvas, rect) -> int:
        y = rect.y
        if y >= rect.bottom:
            return y
        canvas.addstr(
            y, rect.x,
            clip(f" Setup  step {self.step + 1} of {len(STEPS)}: {STEPS[self.step]}", rect.width),
            "accent",
        )
        y += 1
        if y < rect.bottom:
            x = rect.x + 1
            for index, label in enumerate(STEPS):
                part = f"{index + 1} {label}"
                if x + len(part) > rect.right:
                    break
                canvas.addstr(y, x, part, SELECTED if index == self.step else None)
                x += len(part) + 2
            y += 1
        if y < rect.bottom:
            focused = self.step == 0 and self.field_index == 0
            text = self.project.lines(focused, rect.width)[0][0]
            canvas.addstr(y, rect.x, clip(text, rect.width), None)
            y += 1
        return y

    def render_profile(self, canvas, rect) -> None:
        y = rect.y
        for index, (key, field) in enumerate(self.profile.items(), start=1):
            if y >= rect.bottom:
                return
            text = field.lines(index == self.field_index, rect.width)[0][0]
            canvas.addstr(y, rect.x, clip(text, rect.width), None)
            y += 1
        problem = self.profile_problem()
        if y < rect.bottom:
            text = f" [ Next: models ]  {problem or 'enter from the last field'}"
            canvas.addstr(y, rect.x, clip(text, rect.width), "info" if problem else "ok")

    def render_models(self, canvas, rect) -> None:
        if rect.empty:
            return
        if self.picker is not None:
            self.render_picker(canvas, rect)
            return
        y = rect.y
        canvas.addstr(
            y, rect.x,
            clip(" enter opens the model picker for the selected role.", rect.width),
            "info",
        )
        y += 1
        self.model_table.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))

    def render_picker(self, canvas, rect) -> None:
        y = rect.y
        role = next((item for item in self.roles if item["id"] == self.picker_role), None)
        if role is not None:
            for part in wrap_lines([f" {role['title']}: {role['purpose']}"], rect.width):
                if y >= rect.bottom:
                    return
                canvas.addstr(y, rect.x, clip(part, rect.width), "accent")
                y += 1
        for text, style in self.picker.lines(rect.width):
            if y >= rect.bottom:
                return
            canvas.addstr(y, rect.x, clip(text, rect.width), style)
            y += 1

    def render_install(self, canvas, rect) -> None:
        y = rect.y

        def line(text: str, style: str | None = None) -> None:
            nonlocal y
            if y >= rect.bottom:
                return
            canvas.addstr(y, rect.x, clip(text, rect.width), style)
            y += 1

        line(f"{self.models_only.lines(False)[0][0]}  (m toggles)")
        line(f"{self.force.lines(False)[0][0]}  (f toggles)")
        line(
            f" [{'x' if self.claude_on else ' '}] add the routing import to CLAUDE.md"
            "  (c or space on its row)"
        )
        tail: list[tuple[str, str | None]] = []
        if self.plan_error:
            tail.append((f" Refused: {self.plan_error.splitlines()[0]}", "error"))
        tail += [(f"   conflict: {entry}", "warn") for entry in self.conflicts]
        tail += [(f" note: {entry}", "info") for entry in self.notes]
        tail += self.outcome
        if self.plan_error:
            tail.append((" [ Write ]  disabled: fix the install list first", "info"))
        elif self.changes:
            tail.append((f" [ Write ]  enter confirms {len(self.changes)} file(s)", "ok"))
        else:
            tail.append((" [ Write ]  already up to date", "info"))
        height = max(
            0,
            rect.bottom - y
            - sum(len(wrap_lines([text], max(1, rect.width - 1))) for text, _ in tail),
        )
        if height >= 3:
            self.install_table.render(canvas, Rect(y, rect.x, height, rect.width))
            drawn = 2 + min(len(self.install_table.rows), height - 2)
            y += drawn
        for text, style in tail:
            for part in wrap_lines([text], max(1, rect.width - 1)):
                line(part, style)
