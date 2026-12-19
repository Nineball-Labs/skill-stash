"""The Library screen: browse, filter, inspect, remove, install, preset membership.

LibraryModel mirrors the CLI's list/show/remove semantics (same grouping,
filtering and refusal wording) over a loaded catalog. LibraryView draws it and
owns the small modal flows; every filesystem change goes through the extracted
CLI functions, never through ad-hoc copies.
"""

from __future__ import annotations

import curses
from pathlib import Path

from ..bridge import load as load_cli
from ..layout import Rect
from ..results import Refusal
from ..screens.base import Screen
from ..theme import SELECTED
from ..widgets import Banner, ConfirmDialog, Pager, Row, Table, clip, wrap_lines

GROUP_LABELS = {"skill": "Skills", "setting": "Settings"}
KINDS = ("skill", "setting")
# Groups always follow KINDS (the CLI's order), so a "kind" sort would be a
# no-op; the sort orders the rows inside each group.
SORTS = ("name", "location")


def cli_library():
    """The library CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_library")


def cli_preset():
    """The preset CLI script as a module (loaded once through the bridge)."""
    return load_cli("stash_cli_preset")


class LibraryModel:
    """Filter, kind, sort and grouping over a catalog, with the CLI's semantics."""

    def __init__(
        self,
        library: Path,
        catalog: dict,
        query: str = "",
        kind: str | None = None,
        sort: str = "name",
    ) -> None:
        self.library = library
        self.catalog = catalog
        self.query = query
        self.kind = kind if kind in KINDS else None
        self.sort = sort if sort in SORTS else "name"

    @property
    def search(self) -> str:
        """The query as the CLI matches it: trimmed and lowercased."""
        return self.query.strip().lower()

    @property
    def empty(self) -> bool:
        return not self.catalog.get("skills") and not self.catalog.get("assets")

    def sort_key(self, kind: str, item: dict) -> tuple:
        name = item["name"]
        if self.sort == "location":
            return (item.get("install_to") or "", name)
        return (name,)

    def items(self, kind: str) -> list[dict]:
        found = cli_library().group(self.catalog, kind, self.search, self.library)
        return sorted(found, key=lambda item: self.sort_key(kind, item))

    def groups(self) -> list[tuple[str, list[dict]]]:
        """The groups to show, in CLI order; a search hides empty groups."""
        if self.empty:
            return []
        groups = []
        for kind in KINDS:
            if self.kind is not None and self.kind != kind:
                continue
            items = self.items(kind)
            if self.search and not items:
                continue
            groups.append((kind, items))
        return groups

    def message(self) -> str:
        """The CLI's empty-library or no-match line ("" when there is a table)."""
        if self.empty:
            return "No saved skills or settings yet. Save one with: stash-skill PATH"
        if self.search and not self.groups():
            return f"No saved items match {self.search!r}."
        return ""

    def cycle_kind(self) -> str | None:
        order = (None, *KINDS)
        self.kind = order[(order.index(self.kind) + 1) % len(order)]
        return self.kind

    def cycle_sort(self) -> str:
        self.sort = SORTS[(SORTS.index(self.sort) + 1) % len(SORTS)]
        return self.sort

    def find(self, name: str, kind: str | None = None) -> tuple[str, dict]:
        """The one item called name; an ambiguous name needs a kind."""
        return cli_library().pick_entry(self.catalog, name, kind)


class DetailView:
    """One item as `show` prints it, with the content wrapped and paged."""

    def __init__(self, kind: str, record: dict, content: str) -> None:
        self.kind = kind
        self.record = record
        self.header = [
            f"{kind}: {record['name']}",
            f"  saved at:   {record.get('path')}",
            f"  source:     {record.get('source', 'not recorded')}",
            f"  install to: {record.get('install_to', 'not recorded')}",
            f"--- {'SKILL.md' if kind == 'skill' else 'content'} ---",
        ]
        text = content.rstrip("\n") if content else "(content is missing)"
        self.pager = Pager(text.splitlines())

    def handle(self, key) -> str | None:
        # q is the app-wide quit key (it never reaches this screen), so only
        # esc returns to the table.
        if key == "\x1b":
            return "back"
        if key in ("j", curses.KEY_DOWN):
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
        return None

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y
        for line in self.header:
            if y >= rect.bottom:
                return
            style = "accent" if line.startswith("---") else None
            canvas.addstr(y, rect.x, clip(line, rect.width), style)
            y += 1
        self.pager.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))


class MembershipEditor(Screen):
    """Multi-select over presets: checked means the item is a member."""

    title = "Preset membership"

    def __init__(self, catalog: dict, kind: str, name: str) -> None:
        self.kind = kind
        self.name = name
        self.presets = [preset["name"] for preset in catalog["presets"]]
        key = "skills" if kind == "skill" else "settings"
        self.checked = [name in preset.get(key, []) for preset in catalog["presets"]]
        self.original = list(self.checked)
        self.index = 0
        self.done = False
        self.cancelled = False
        self.changes: list[tuple[str, bool]] = []

    def handle(self, key) -> None:
        if self.cancelled or self.done:
            return
        if key == "\x1b":
            self.cancelled = True
        elif key in ("j", curses.KEY_DOWN):
            if self.presets:
                self.index = min(len(self.presets) - 1, self.index + 1)
        elif key in ("k", curses.KEY_UP):
            self.index = max(0, self.index - 1)
        elif key in (" ", "x", "X") and self.presets:
            self.checked[self.index] = not self.checked[self.index]
        elif key in ("\n", "\r", curses.KEY_ENTER):
            self.changes = [
                (preset, checked)
                for preset, checked, was in zip(self.presets, self.checked, self.original)
                if checked != was
            ]
            self.done = True

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y
        canvas.addstr(y, rect.x, clip(f"{self.kind}: {self.name} - preset membership", rect.width), "accent")
        y += 1
        if not self.presets:
            if y < rect.bottom:
                canvas.addstr(
                    y, rect.x,
                    clip("No presets yet. Create one with: stash-skill preset add NAME SKILL...", rect.width),
                    "info",
                )
            return
        for index, preset in enumerate(self.presets):
            if y >= rect.bottom:
                return
            mark = "[x]" if self.checked[index] else "[ ]"
            style = SELECTED if index == self.index else None
            canvas.addstr(y, rect.x, clip(f" {mark} {preset}", rect.width), style)
            y += 1
        if y < rect.bottom:
            canvas.addstr(y, rect.x, clip(" space toggles; enter applies; esc cancels", rect.width), "info")


class InstallForm(Screen):
    """Destination, conflict preflight and force choice for one item.

    Nothing is written until plan_install passes; that is the same planner and
    executor preset installs use, with no preset, so no ledger entry is recorded.
    """

    title = "Install"

    def __init__(self, library: Path, catalog: dict, kind: str, record: dict) -> None:
        self.library = library
        self.catalog = catalog
        self.kind = kind
        self.name = record["name"]
        self.record = record
        self.readonly = kind == "setting"
        self.destination = self.initial_destination()
        self.focus = "force" if self.readonly else "destination"
        self.force = False
        self.conflicts: list[str] = []
        self.message = ""
        self.outcome = None
        self.done = False
        self.cancelled = False

    def initial_destination(self) -> str:
        recorded = self.record.get("install_to") or ""
        if self.kind == "setting":
            return recorded or self.record.get("path") or ""
        if not recorded:
            return ""
        path = Path(recorded)
        return str(path.parent) if path.name == self.name else str(path)

    def target(self) -> str:
        if self.kind == "skill":
            return self.destination
        live = self.record.get("install_to")
        if not live:
            raise Refusal(
                "Refused",
                f"setting {self.name!r} has no recorded install location; re-import it from its live path",
            )
        return str(Path(live).expanduser().parent)

    def plan(self):
        return cli_preset().plan_install(
            self.library,
            self.catalog,
            [(self.kind, self.name)],
            self.target(),
            force=self.force,
            preset=None,
        )

    def preflight(self):
        """A checked plan, or None with the refusal (and every conflict) shown."""
        self.conflicts = []
        self.message = ""
        try:
            return self.plan()
        except Refusal as error:
            self.message = str(error)
            lines = error.message.splitlines()
            if len(lines) > 1:
                self.conflicts = [line.strip() for line in lines[1:] if line.strip()]
            return None

    def submit(self) -> bool:
        plan = self.preflight()
        if plan is None:
            return False
        self.outcome = cli_preset().execute_install(self.library, self.catalog, plan)
        self.done = True
        return True

    def handle(self, key) -> None:
        if self.done or self.cancelled:
            return
        if key == "\x1b":
            self.cancelled = True
        elif key == "\t":
            self.focus = "force" if self.focus == "destination" else "destination"
            if self.readonly:
                self.focus = "force"
        elif key in ("\n", "\r", curses.KEY_ENTER):
            self.submit()
        elif key == " " and self.focus == "force":
            self.force = not self.force
            self.conflicts, self.message = [], ""
        elif self.focus == "destination" and not self.readonly:
            if key in ("\x7f", "\b", curses.KEY_BACKSPACE):
                self.destination = self.destination[:-1]
            elif isinstance(key, str) and key.isprintable():
                self.destination += key
            else:
                return
            self.conflicts, self.message = [], ""

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        y = rect.y

        def line(text: str, style: str | None = None) -> None:
            nonlocal y
            if y < rect.bottom:
                canvas.addstr(y, rect.x, clip(text, rect.width), style)
                y += 1

        line(f"Install {self.kind} {self.name!r}", "accent")
        if self.readonly:
            line(f" destination: {self.destination or '(not recorded)'}  (recorded live path, read-only)")
        else:
            marker = "_" if self.focus == "destination" else ""
            line(f" destination: {self.destination}{marker}")
        focus = ">" if self.focus == "force" else " "
        line(f" {focus} [{'x' if self.force else ' '}] force replace existing destinations")
        if self.message:
            first = self.message.splitlines()[0]
            for wrapped in wrap_lines([first], max(1, rect.width - 2)):
                line(f" {wrapped}", "error")
        for conflict in self.conflicts:
            line(f"   {conflict}", "warn")
        line(" enter installs after the preflight passes; esc cancels", "info")


class LibraryView(Screen):
    """The Library section: table, filter, detail and the modal flows."""

    title = "Library"

    def __init__(self, app) -> None:
        self.app = app
        self.model = LibraryModel(app.library, app.catalog)
        self.table = Table(("NAME", "INSTALLED TO", "SOURCE"), weights=(3, 5, 4))
        self.banner = Banner()
        self.mode = "table"
        self.detail: DetailView | None = None
        self.dialog: ConfirmDialog | None = None
        self.dialog_action: tuple[str, str] | None = None
        self.install: InstallForm | None = None
        self.membership: MembershipEditor | None = None
        self.rebuild()

    # ---- state ---------------------------------------------------------

    def rebuild(self, keep=None) -> None:
        rows = []
        for kind, items in self.model.groups():
            rows.append(
                Row((f"{GROUP_LABELS[kind]} ({len(items)}):",), selectable=False, style="accent")
            )
            for item in items:
                where = item.get("install_to") or "install location not recorded"
                rows.append(
                    Row(
                        (item["name"], where, item.get("source", "not recorded")),
                        ref=(kind, item["name"]),
                        style=kind,
                    )
                )
        self.table.set_rows(rows, keep=keep)

    def refresh(self, keep=None) -> None:
        try:
            self.app.reload_catalog()
        except ValueError as error:
            self.banner.set(f"Could not reload the catalog: {error}", "error")
            return
        self.model = LibraryModel(
            self.app.library, self.app.catalog, self.model.query, self.model.kind, self.model.sort
        )
        self.rebuild(keep)

    def selected_ref(self) -> tuple[str, str] | None:
        row = self.table.selected_row()
        return row.ref if row is not None and isinstance(row.ref, tuple) else None

    def reveal(self, kind: str, name: str) -> bool:
        """Select one item and open its detail; False when it is not in the table."""
        self.mode = "table"
        self.detail = None
        self.model.query = ""  # a jump must not be hidden by a stale filter
        self.model.kind = None
        self.rebuild(keep=(kind, name))
        if self.selected_ref() != (kind, name):
            return False
        self.open_detail()
        return self.detail is not None

    def captures_text(self) -> bool:
        # An open dialog or form owns keys (digits included); q is text there.
        return (
            self.mode == "filter"
            or self.dialog is not None
            or self.install is not None
            or self.membership is not None
        )

    def hints(self) -> str:
        if self.dialog is not None:
            return " tab choose  enter confirm  esc cancel "
        if self.install is not None:
            return " type destination  tab force  enter install  esc cancel "
        if self.membership is not None:
            return " j/k move  space toggle  enter apply  esc cancel "
        if self.mode == "detail":
            return " j/k scroll  space page  g/G ends  esc back "
        if self.mode == "filter":
            return " type to filter  enter done  esc clear "
        return " / filter  k kind  o sort  enter open  d remove  i install  p presets "

    # ---- keys ----------------------------------------------------------

    def handle(self, key) -> None:
        if self.dialog is not None:
            self.dialog.handle(key)
            if self.dialog.choice is not None:
                self.resolve_dialog()
            return
        if self.install is not None:
            self.install.handle(key)
            if self.install.cancelled:
                self.install = None
            elif self.install.done:
                self.finish_install()
            return
        if self.membership is not None:
            self.membership.handle(key)
            if self.membership.cancelled:
                self.membership = None
            elif self.membership.done:
                self.apply_membership()
            return
        if self.mode == "detail" and self.detail is not None:
            if self.detail.handle(key) == "back":
                self.detail = None
                self.mode = "table"
            return
        if self.mode == "filter":
            self.handle_filter(key)
            return
        self.handle_table(key)

    def handle_filter(self, key) -> None:
        if key == "\x1b":
            self.model.query = ""
            self.mode = "table"
            self.rebuild()
        elif key in ("\n", "\r", "\t"):
            self.mode = "table"
        elif key in ("\x7f", "\b", curses.KEY_BACKSPACE, curses.KEY_DC):
            self.model.query = self.model.query[:-1]
            self.rebuild()
        elif isinstance(key, str) and key.isprintable():
            self.model.query += key
            self.rebuild()

    def handle_table(self, key) -> None:
        if key in ("j", curses.KEY_DOWN):
            self.table.move(1)
        elif key == curses.KEY_UP:
            self.table.move(-1)
        elif key in ("k",):
            self.model.cycle_kind()
            self.rebuild(keep=self.selected_ref())
        elif key in ("\x1b",):
            if self.model.query:
                self.model.query = ""
                self.rebuild()
        elif key == "o":
            self.model.cycle_sort()
            self.rebuild(keep=self.selected_ref())
        elif key in ("\n", "\r", curses.KEY_ENTER):
            self.open_detail()
        elif key == "/":
            self.mode = "filter"
        elif key == "d":
            self.request_remove()
        elif key == "i":
            self.request_install()
        elif key == "p":
            self.request_membership()
        elif key in ("g", curses.KEY_HOME):
            self.table.move(-len(self.table.rows))
        elif key in ("G", curses.KEY_END):
            self.table.move(len(self.table.rows))

    # ---- detail --------------------------------------------------------

    def open_detail(self) -> None:
        ref = self.selected_ref()
        if ref is None:
            return
        kind, name = ref
        try:
            kind, record, content = cli_library().read_entry(
                self.app.library, self.app.catalog, name, kind
            )
        except Refusal as error:
            self.banner.set(str(error), "error")
            return
        self.detail = DetailView(kind, record, content)
        self.mode = "detail"

    # ---- remove --------------------------------------------------------

    def request_remove(self) -> None:
        ref = self.selected_ref()
        if ref is None:
            return
        kind, name = ref
        self.dialog = ConfirmDialog(
            f"Remove {kind} {name!r}?",
            "Installed copies are not touched.",
            options=("Remove", "Cancel"),
        )
        self.dialog_action = (kind, name)

    def resolve_dialog(self) -> None:
        choice = self.dialog.choice
        action = self.dialog_action
        self.dialog = None
        self.dialog_action = None
        if action is None:
            return
        kind, name = action
        if choice == "Remove":
            self.try_remove(kind, name, force=False)
        elif choice == "Force remove":
            self.try_remove(kind, name, force=True)

    def try_remove(self, kind: str, name: str, force: bool) -> None:
        try:
            plan = cli_library().plan_remove(
                self.app.library, self.app.catalog, name, kind, force
            )
        except Refusal as error:
            users = cli_library().presets_using(self.app.catalog, kind, name)
            if force or not users:
                self.banner.set(str(error), "error")
            else:
                # Force only helps when presets still reference the item.
                self.dialog = ConfirmDialog(
                    f"Remove {kind} {name!r}?",
                    str(error),
                    options=("Force remove", "Cancel"),
                )
                self.dialog_action = (kind, name)
            return
        self.apply_remove(plan)

    def apply_remove(self, plan) -> None:
        if not plan.exists:
            self.banner.set(
                f"Note: the saved files for {plan.name!r} are already gone: {plan.path}", "info"
            )
        try:
            outcome = cli_library().apply_remove(self.app.library, self.app.catalog, plan)
        except Refusal as error:
            self.banner.set(str(error), "error")
            return
        for line in outcome.lines:
            self.banner.add(line.message, "ok" if line.level == "ok" else "error")
        if plan.users:
            self.banner.add(
                f"Preset(s) {', '.join(plan.users)} still reference {plan.name!r}; "
                "they will report it missing.",
                "warn",
            )
        self.refresh()

    # ---- install -------------------------------------------------------

    def request_install(self) -> None:
        ref = self.selected_ref()
        if ref is None:
            return
        kind, name = ref
        try:
            kind, record, _ = cli_library().read_entry(
                self.app.library, self.app.catalog, name, kind
            )
        except Refusal as error:
            self.banner.set(str(error), "error")
            return
        self.install = InstallForm(self.app.library, self.app.catalog, kind, record)

    def finish_install(self) -> None:
        form = self.install
        self.install = None
        if form is None or form.outcome is None:
            return
        for line in form.outcome.lines:
            self.banner.add(line.message, "ok" if line.level == "ok" else "error")
        self.refresh(keep=(form.kind, form.name))

    # ---- preset membership --------------------------------------------

    def request_membership(self) -> None:
        ref = self.selected_ref()
        if ref is None:
            return
        kind, name = ref
        self.membership = MembershipEditor(self.app.catalog, kind, name)

    def apply_membership(self) -> None:
        editor = self.membership
        self.membership = None
        if editor is None:
            return
        preset = cli_preset()
        skills = [editor.name] if editor.kind == "skill" else []
        settings = [editor.name] if editor.kind == "setting" else []
        try:
            if editor.changes:
                for preset_name, wanted in editor.changes:
                    if wanted:
                        preset.add_members(self.app.catalog, preset_name, skills, settings)
                    else:
                        preset.remove_members(self.app.catalog, preset_name, skills, settings)
                cli_library().common.write_catalog(self.app.library, self.app.catalog)
        except Refusal as error:
            self.banner.set(str(error), "error")
            self.refresh(keep=(editor.kind, editor.name))
            return
        except OSError as error:
            self.banner.set(f"Could not write the catalog: {error}", "error")
            self.refresh(keep=(editor.kind, editor.name))
            return
        if editor.changes:
            self.banner.set(
                f"Updated preset membership for {editor.kind} {editor.name!r}.", "ok"
            )
        else:
            self.banner.set("No preset membership changes.", "info")
        self.refresh(keep=(editor.kind, editor.name))

    # ---- rendering -----------------------------------------------------

    def render(self, canvas, rect) -> None:
        if rect.empty:
            return
        if self.mode == "detail" and self.detail is not None:
            self.detail.render(canvas, rect)
            return
        if self.install is not None:
            self.install.render(canvas, rect)
            return
        if self.membership is not None:
            self.membership.render(canvas, rect)
            return
        self.render_table(canvas, rect)
        if self.dialog is not None:
            self.dialog.render(canvas, rect)

    def render_table(self, canvas, rect) -> None:
        y = rect.y
        if self.mode == "filter":
            canvas.addstr(y, rect.x, clip(f"/{self.model.query}_", rect.width), "accent")
            y += 1
        elif self.model.search:
            canvas.addstr(
                y, rect.x,
                clip(f"filter: {self.model.search}  (esc clears)", rect.width),
                "accent",
            )
            y += 1
        y += self.banner.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))
        message = self.model.message()
        if message:
            if y < rect.bottom:
                canvas.addstr(y, rect.x, clip(message, rect.width), "info")
            return
        self.table.render(canvas, Rect(y, rect.x, max(0, rect.bottom - y), rect.width))
