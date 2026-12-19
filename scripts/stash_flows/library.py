"""Browse, show and remove saved library items.

The flow is a thin front end over the same ``entries`` / ``cmd_show`` /
``plan_remove`` / ``apply_remove`` functions the CLI uses, so the record view,
the refusals and the outcome lines are the CLI's own. ``plan_remove`` is
read-only: nothing is deleted before the confirmation is answered, and that
confirmation defaults to No. A removal a preset still references shows the
CLI's refusal first; ``--force`` is only offered behind a second confirm.

Esc backs out one level (actions -> item list -> main menu); Ctrl-C cancels
the session. After a removal the item list is shown again, reloaded from the
catalog on disk.
"""

from __future__ import annotations

import argparse
import contextlib
import io
from pathlib import Path
from typing import TYPE_CHECKING

import stash_common as common
from stash_bridge import load
from stash_prompt.widgets import Cancel, Option
from stash_results import Refusal

if TYPE_CHECKING:  # the menu imports this module, so never import it at runtime
    from stash_flows.menu import Context
    from stash_prompt.prompter import Prompter

LIBRARY = load("stash_cli_library")

# cmd_list's wording, taken from the CLI module so the two cannot drift.
EMPTY = LIBRARY.EMPTY_LIBRARY


def _items(catalog: dict) -> list[tuple[str, dict]]:
    """Every named saved item, skills first (the CLI's own order)."""
    return list(LIBRARY.entries(catalog))


def _option(kind: str, record: dict) -> Option:
    where = record.get("install_to") or "install location not recorded"
    return Option(record["name"], f"{kind}  {where}")


def _show_lines(library: Path, catalog: dict, kind: str, name: str) -> list[str]:
    """cmd_show's exact output for one item, captured instead of printed."""
    args = argparse.Namespace(name=name, kind=kind, json=False)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        LIBRARY.cmd_show(args, library, catalog)
    return buffer.getvalue().splitlines()


def _show_content(prompt: Prompter, ctx: Context, kind: str, name: str, lines: list[str]) -> None:
    """Print the content part in the gutter, capped to what one screen shows."""
    limit = max(1, (ctx.height or 24) - 4)
    prompt.summary(lines[:limit])
    if len(lines) > limit:
        prompt.note(
            f"{len(lines) - limit} more lines - run: stash-skill show {name} --kind {kind}"
        )


def _remove(prompt: Prompter, ctx: Context, catalog: dict, kind: str, name: str) -> int:
    """Plan, confirm and apply one removal; returns the CLI's exit code."""
    library = ctx.library
    force_confirmed = False
    try:
        plan = LIBRARY.plan_remove(library, catalog, name, kind)
    except Refusal as refusal:
        prompt.note(str(refusal), title="Cannot remove")
        # --force is offered only after the refusal was shown, and only when
        # it is the preset-reference refusal (a forced plan then succeeds).
        try:
            forced = LIBRARY.plan_remove(library, catalog, name, kind, force=True)
        except Refusal:
            return 1
        if not prompt.confirm(
            "Remove it anyway? Presets that use it will report it missing.", default=False
        ):
            return 0
        plan = forced
        force_confirmed = True  # that confirm answered the removal question too

    if not plan.exists:
        prompt.summary(
            [f"Note: the saved files for {plan.name!r} are already gone: {plan.path}"]
        )
    if not force_confirmed:
        question = (
            f"Remove {plan.kind} {plan.name!r} from the library? "
            "Installed copies are not touched."
        )
        if not prompt.confirm(question, default=False):
            prompt.summary(["Nothing removed."])
            return 1
    try:
        outcome = LIBRARY.apply_remove(library, catalog, plan)
    except Refusal as refusal:
        prompt.note(str(refusal), title="Cannot remove")
        return 1
    prompt.summary([line.message for line in outcome.lines])
    if outcome.code == 0 and plan.users:
        prompt.summary(
            [
                f"Preset(s) {', '.join(plan.users)} still reference {plan.name!r}; "
                "they will report it missing."
            ]
        )
    return outcome.code


def _detail(prompt: Prompter, ctx: Context, catalog: dict, kind: str, name: str) -> None:
    """Show one item's record, then its actions until Back or Esc."""
    try:
        lines = _show_lines(ctx.library, catalog, kind, name)
    except Refusal as refusal:
        prompt.note(str(refusal), title="Cannot show")
        return
    # cmd_show prints four record rows, then the content header and content.
    prompt.note("\n".join(lines[:4]), title="Saved item")
    actions = ["Show content", "Remove", "Back"]
    while True:
        action = prompt.select("What would you like to do?", actions)
        if action == 0:
            _show_content(prompt, ctx, kind, name, lines[4:])
        elif action == 1:
            _remove(prompt, ctx, catalog, kind, name)
            return
        else:
            return


def flow(prompt: Prompter, ctx: Context) -> int:
    """The Browse/show/remove entry: pick an item, act on it, come back for more."""
    while True:
        try:
            catalog = ctx.catalog()
        except common.CatalogError as error:
            prompt.note(f"Refused: {error}", title="Cannot read the library")
            return 1
        items = _items(catalog)
        if not items:
            prompt.note(EMPTY, title="Library")
            return 0
        index = prompt.select("Which saved item?", [_option(*item) for item in items])
        kind, record = items[index]
        try:
            _detail(prompt, ctx, catalog, kind, record["name"])
        except Cancel:
            continue  # Esc in the detail: back to the item list


__all__ = ["EMPTY", "flow"]
