"""Create, edit and install presets.

The flow is a thin front end over the same ``add_members`` / ``remove_members``
/ ``plan_install`` / ``execute_install`` functions the CLI uses, so catalog
changes, refusals and outcome lines are the CLI's own. ``plan_install`` is
read-only: nothing is written before the review is confirmed, and every
destructive confirmation defaults to No.

The install destination is always typed: it has no default, and a blank answer
is refused (with the CLI's own wording) rather than installing into the
current directory. A destination conflict shows the CLI's refusal; only an
explicit Yes retries the plan with ``--force``. Removing the last member
removes the preset together with its install records, so that confirmation is
spelled out and defaults to No.
"""

from __future__ import annotations

import contextlib
import io
import os
from typing import TYPE_CHECKING

import stash_common as common
from stash_bridge import load
from stash_prompt.widgets import Cancel, Option
from stash_results import Refusal

if TYPE_CHECKING:  # the menu imports this module, so never import it at runtime
    from pathlib import Path

    from stash_flows.menu import Context
    from stash_prompt.prompter import Prompter

PRESET = load("stash_cli_preset")

CREATE = "Create a new preset…"
DEFAULT_TARGET = "~/.claude/skills"
ACTIONS = ["Edit members", "Install", "Delete preset", "Back"]


def _load(prompt: Prompter, ctx: Context) -> dict | None:
    """The catalog as it is on disk now, or a reported refusal."""
    try:
        return ctx.catalog()
    except common.CatalogError as error:
        prompt.note(f"Refused: {error}", title="Cannot read the library")
        return None


def _preset_hint(entry: dict) -> str:
    """The dim hint after a preset's name: member counts and a known location."""
    hint = f"{len(entry.get('skills', []))} skills, {len(entry.get('settings', []))} settings"
    locations = sorted(
        {item["skills_to"] for item in entry.get("installs", []) if item.get("skills_to")}
    )
    if len(locations) == 1:
        hint += f"  → {locations[0]}"
    elif locations:
        hint += f"  → {len(locations)} install locations"
    return hint


def _preset_lines(entry: dict) -> list[str]:
    """`preset show`'s exact lines for one entry, captured instead of printed."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        print(PRESET.describe(entry))
        PRESET.print_installs(entry.get("installs", []))
    return buffer.getvalue().splitlines()


def _member_options(catalog: dict) -> list[Option]:
    """Every saved skill, then every saved setting, tagged by kind."""
    return [
        Option(item["name"], "skill")
        for item in catalog["skills"]
        if isinstance(item.get("name"), str)
    ] + [
        Option(item["name"], "setting")
        for item in catalog["assets"]
        if isinstance(item.get("name"), str)
    ]


def _checked_indices(options: list[Option], entry: dict | None) -> list[int]:
    """Indices of a preset's current members in the member options."""
    if entry is None:
        return []
    skills = entry.get("skills", [])
    settings = entry.get("settings", [])
    return [
        index
        for index, option in enumerate(options)
        if option.label in (skills if option.hint == "skill" else settings)
    ]


def _selected(options: list[Option], indices: list[int]) -> tuple[list[str], list[str]]:
    """Split chosen option indices into (skills, settings), keeping their order."""
    skills = [options[index].label for index in indices if options[index].hint == "skill"]
    settings = [options[index].label for index in indices if options[index].hint == "setting"]
    return skills, settings


def _select_members(
    prompt: Prompter, catalog: dict, entry: dict | None, title: str
) -> tuple[list[str], list[str]] | None:
    """Multiselect the preset's members, pre-checked from entry; None if empty."""
    options = _member_options(catalog)
    if not options:
        prompt.note("nothing saved in the library yet", title=title)
        return None
    chosen = prompt.multiselect("Members", options, checked=_checked_indices(options, entry))
    return _selected(options, chosen)


def _ask_name(prompt: Prompter) -> str:
    """A valid preset name, asking again after the CLI's own refusal text."""
    while True:
        name = prompt.text("Preset name").strip()
        problem = PRESET.name_problem(name)
        if problem is None:
            return name
        prompt.note(f"Refused: {problem}", title="Cannot use that name")


def _member_text(skills: list[str], settings: list[str]) -> str:
    lines = [f"skill: {name}" for name in skills]
    lines += [f"setting: {name}" for name in settings]
    return "\n".join(lines)


def _change_text(
    added_skills: list[str],
    added_settings: list[str],
    removed_skills: list[str],
    removed_settings: list[str],
) -> str:
    lines = [
        f"{mark} {kind}: {name}"
        for mark, kind, names in (
            ("+", "skill", added_skills),
            ("+", "setting", added_settings),
            ("-", "skill", removed_skills),
            ("-", "setting", removed_settings),
        )
        for name in names
    ]
    return "\n".join(lines)


def _write(prompt: Prompter, ctx: Context, catalog: dict, title: str) -> bool:
    """Write the catalog, reporting an OSError with the CLI's wording."""
    try:
        common.write_catalog(ctx.library, catalog)
    except OSError as error:
        prompt.note(f"Refused: could not write catalog: {error}", title=title)
        return False
    return True


def _create(prompt: Prompter, ctx: Context) -> None:
    """Name a new preset, pick its members and create it."""
    catalog = _load(prompt, ctx)
    if catalog is None:
        return
    while True:
        name = _ask_name(prompt)
        if PRESET.find_preset(catalog, name) is None:
            break
        # Create never extends an existing preset: unchecking one of its
        # members must not be silently ignored.
        prompt.note(
            f"Refused: a preset named {name!r} already exists; "
            "pick it from the list and use Edit members.",
            title="Cannot create preset",
        )
    selected = _select_members(prompt, catalog, None, "Cannot create preset")
    if selected is None:
        return
    skills, settings = selected
    if not skills and not settings:
        prompt.note(f"Refused: {PRESET.empty_problem(name)}", title="Cannot create preset")
        return
    prompt.note(_member_text(skills, settings), title="Create this preset?")
    if not prompt.confirm(f"Create preset {name!r}?", default=True):
        return

    catalog = _load(prompt, ctx)  # re-read before the write
    if catalog is None:
        return
    try:
        entry, created = PRESET.add_members(catalog, name, skills, settings)
    except Refusal as refusal:
        prompt.note(str(refusal), title="Cannot create preset")
        return
    if _write(prompt, ctx, catalog, "Cannot create preset"):
        prompt.summary([PRESET.add_message(name, entry, created)])


def _edit(prompt: Prompter, ctx: Context, entry: dict) -> None:
    """Re-pick a preset's members; adds apply at once, removals are confirmed."""
    name = entry["name"]
    catalog = _load(prompt, ctx)
    if catalog is None:
        return
    entry = PRESET.find_preset(catalog, name)
    if entry is None:
        prompt.note(f"Refused: no preset named {name!r}", title="Cannot edit preset")
        return
    selected = _select_members(prompt, catalog, entry, "Cannot edit preset")
    if selected is None:
        return
    skills, settings = selected

    added_skills = [item for item in skills if item not in entry["skills"]]
    added_settings = [item for item in settings if item not in entry["settings"]]
    removed_skills = [item for item in entry["skills"] if item not in skills]
    removed_settings = [item for item in entry["settings"] if item not in settings]
    if not (added_skills or added_settings or removed_skills or removed_settings):
        prompt.summary([f"No changes to preset {name!r}."])
        return

    prompt.note(
        _change_text(added_skills, added_settings, removed_skills, removed_settings),
        title=f"Edit preset {name!r}?",
    )
    if not skills and not settings:
        question = f"Remove preset {name!r} together with its install records?"
    elif removed_skills or removed_settings:
        count = len(removed_skills) + len(removed_settings)
        question = f"Remove {count} member{'s' if count != 1 else ''} from preset {name!r}?"
    else:
        question = None
    if question is not None and not prompt.confirm(question, default=False):
        prompt.summary(["Nothing changed."])
        return

    catalog = _load(prompt, ctx)  # re-read before the write
    if catalog is None:
        return
    entry = PRESET.find_preset(catalog, name)
    if entry is None:
        prompt.note(f"Refused: no preset named {name!r}", title="Cannot edit preset")
        return
    messages = []
    created = False
    try:
        # Add first: swapping the last member then keeps the preset and its
        # install records instead of deleting and recreating it.
        if added_skills or added_settings:
            entry, created = PRESET.add_members(catalog, name, added_skills, added_settings)
        if removed_skills or removed_settings:
            entry, removed_whole = PRESET.remove_members(
                catalog, name, removed_skills, removed_settings
            )
            if removed_whole:
                messages.append(PRESET.remove_message(name, entry, removed_whole))
            elif added_skills or added_settings:
                # Both happened: one line for the final entry, not the add's
                # intermediate member count.
                messages.append(PRESET.add_message(name, entry, created))
            else:
                messages.append(PRESET.remove_message(name, entry, removed_whole))
        else:
            messages.append(PRESET.add_message(name, entry, created))
    except Refusal as refusal:
        prompt.note(str(refusal), title="Cannot edit preset")
        return
    if _write(prompt, ctx, catalog, "Cannot edit preset"):
        prompt.summary(messages)


def _delete(prompt: Prompter, ctx: Context, entry: dict) -> None:
    """Remove a whole preset, install records included, behind a No confirm."""
    name = entry["name"]
    if not prompt.confirm(
        f"Remove preset {name!r} together with its install records?", default=False
    ):
        prompt.summary(["Nothing removed."])
        return
    catalog = _load(prompt, ctx)  # re-read before the write
    if catalog is None:
        return
    try:
        entry, removed_whole = PRESET.remove_members(catalog, name, [], [])
    except Refusal as refusal:
        prompt.note(str(refusal), title="Cannot remove preset")
        return
    if _write(prompt, ctx, catalog, "Cannot remove preset"):
        prompt.summary([PRESET.remove_message(name, entry, removed_whole)])


def _install_review(prompt: Prompter, plan) -> str:
    """One row per destination the plan will write: new, or replaced."""
    check = prompt.theme.glyph("check")
    alert = prompt.theme.glyph("alert")

    def row(name: str, destination: Path) -> str:
        if os.path.lexists(destination):
            return f"{alert} {name} → {common.tilde(destination)} (replace)"
        return f"{check} {name} → {common.tilde(destination)}"

    rows = [row(name, plan.target / name) for name in plan.skills]
    rows += [row(name, destination) for name, destination in plan.setting_dests.items()]
    return "\n".join(rows)


def _install(
    prompt: Prompter, ctx: Context, entry: dict, target: str | None = None,
    dry_run: bool = False,
) -> int:
    """Type a destination (unless one was given), preflight, review, confirm, install."""
    name = entry["name"]
    catalog = _load(prompt, ctx)
    if catalog is None:
        return 1
    entry = PRESET.find_preset(catalog, name)
    if entry is None:
        prompt.note(f"Refused: no preset named {name!r}", title="Cannot install")
        return 1
    members = [("skill", item) for item in entry.get("skills", [])] + [
        ("setting", item) for item in entry.get("settings", [])
    ]
    if not members:
        prompt.note("preset has no members to install", title="Cannot install")
        return 1

    if target is None:
        target = prompt.text("Install skills into", placeholder=DEFAULT_TARGET)
    while True:
        try:
            plan = PRESET.plan_install(ctx.library, catalog, members, target, preset=name)
        except Refusal as refusal:
            prompt.note(str(refusal), title="Cannot install")
            if refusal.code == "empty-target":
                # No default: the destination has to be typed again.
                target = prompt.text("Install skills into", placeholder=DEFAULT_TARGET)
                continue
            if refusal.code != "destination-conflict":
                return 1
            if not prompt.confirm(
                "Replace what already exists at those destinations?", default=False
            ):
                prompt.summary(["Nothing installed."])
                return 0
            try:
                plan = PRESET.plan_install(
                    ctx.library, catalog, members, target, force=True, preset=name
                )
            except Refusal as forced_refusal:
                prompt.note(str(forced_refusal), title="Cannot install")
                return 1
            break
        else:
            break

    prompt.note(_install_review(prompt, plan), title="Install this preset?")
    if not prompt.confirm(f"Install preset {name!r}?", default=False):
        prompt.summary(["Nothing installed."])
        return 0

    if dry_run:
        prompt.summary(PRESET.dry_run_lines(name, plan))
        return 0

    catalog = _load(prompt, ctx)  # the ledger is written into the current catalog
    if catalog is None:
        return 1
    spinner = prompt.spinner(f"Installing {name}")
    spinner.start()
    outcome = PRESET.execute_install(ctx.library, catalog, plan)
    spinner.stop(f"Installed {name}" if outcome.code == 0 else f"Refused {name}")
    prompt.summary([line.message for line in outcome.lines])
    return outcome.code


def _detail(prompt: Prompter, ctx: Context, entry: dict) -> None:
    """Show one preset, then its actions until Back or Esc."""
    while True:
        prompt.note("\n".join(_preset_lines(entry)), title="Preset")
        try:
            action = prompt.select("What would you like to do?", ACTIONS)
        except Cancel:
            return
        if action == 0:
            try:
                _edit(prompt, ctx, entry)
            except Cancel:
                continue  # Esc in the editor: back to the actions
            return
        if action == 1:
            try:
                _install(prompt, ctx, entry)
            except Cancel:
                continue
            return
        if action == 2:
            try:
                _delete(prompt, ctx, entry)
            except Cancel:
                continue
            return
        return


def _pick(
    prompt: Prompter, ctx: Context, title: str, name: str | None = None
) -> dict | None:
    """The named preset, or one picked from the list; None after a refusal."""
    catalog = _load(prompt, ctx)
    if catalog is None:
        return None
    if name is not None:
        entry = PRESET.find_preset(catalog, name)
        if entry is None:
            prompt.note(f"Refused: no preset named {name!r}", title=title)
        return entry
    presets = sorted(catalog["presets"], key=lambda item: item["name"])
    if not presets:
        prompt.note("No presets yet", title="Presets")
        return None
    index = prompt.select(
        "Which preset?", [Option(item["name"], _preset_hint(item)) for item in presets]
    )
    return presets[index]


# The preset submenu shown when `stash-skill preset` is run without a command.
SUB_ACTIONS = (
    ("Add members", "add"),
    ("Remove members", "remove"),
    ("Show a preset", "show"),
    ("Install a preset", "install"),
    ("Back", None),
)


def add_flow(prompt: Prompter, ctx: Context) -> int:
    """`preset add` with no name: create a preset from the library."""
    _create(prompt, ctx)
    return 0


def remove_flow(prompt: Prompter, ctx: Context) -> int:
    """`preset remove` with no name: pick a preset and drop members through the editor."""
    entry = _pick(prompt, ctx, "Cannot remove preset")
    if entry is None:
        return 1
    _edit(prompt, ctx, entry)
    return 0


def show_flow(prompt: Prompter, ctx: Context) -> int:
    """`preset show` with no name: pick a preset and print it with its install records."""
    entry = _pick(prompt, ctx, "Cannot show preset")
    if entry is None:
        return 1
    prompt.note("\n".join(_preset_lines(entry)), title="Preset")
    return 0


def install_flow(
    prompt: Prompter, ctx: Context, name: str | None = None, target: str | None = None,
    dry_run: bool = False,
) -> int:
    """`preset install`: pick a preset (unless named) and install it."""
    entry = _pick(prompt, ctx, "Cannot install", name)
    if entry is None:
        return 1
    return _install(prompt, ctx, entry, target, dry_run)


def submenu_flow(prompt: Prompter, ctx: Context) -> int:
    """The `stash-skill preset` submenu: run one command, then return."""
    index = prompt.select("Preset command", [Option(label) for label, _ in SUB_ACTIONS])
    command = SUB_ACTIONS[index][1]
    if command == "add":
        return add_flow(prompt, ctx)
    if command == "remove":
        return remove_flow(prompt, ctx)
    if command == "show":
        return show_flow(prompt, ctx)
    if command == "install":
        return install_flow(prompt, ctx)
    return 0


def flow(prompt: Prompter, ctx: Context) -> int:
    """The Create/edit/install entry: pick a preset (or create one), then act."""
    while True:
        catalog = _load(prompt, ctx)
        if catalog is None:
            return 1
        presets = sorted(catalog["presets"], key=lambda item: item["name"])
        if not presets:
            prompt.note("No presets yet", title="Presets")
        options = [Option(item["name"], _preset_hint(item)) for item in presets]
        options.append(Option(CREATE))
        try:
            index = prompt.select("Which preset?", options)
        except Cancel:
            return 0  # Esc at the preset list: back to the main menu
        try:
            if index == len(presets):
                _create(prompt, ctx)
            else:
                _detail(prompt, ctx, presets[index])
        except Cancel:
            continue  # Esc inside a step: back to the preset list


__all__ = [
    "ACTIONS",
    "CREATE",
    "SUB_ACTIONS",
    "add_flow",
    "flow",
    "install_flow",
    "remove_flow",
    "show_flow",
    "submenu_flow",
]
