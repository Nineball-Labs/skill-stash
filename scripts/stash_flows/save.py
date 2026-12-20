"""Save a skill: one skill by path or installed name, or a discovered checklist.

The flow is a thin front end over the same ``locate_skill`` / ``plan_save`` /
``execute_save`` functions the CLI uses, so refusals and outcome lines are the
CLI's own. ``plan_save`` is read-only: nothing is written before the review is
confirmed.

With no path typed, the checklist lists the skills installed under
``SKILL_LOCATIONS`` in the current directory and in the home directory. A skill
reachable from several locations is listed once (deduplicated by resolved
path), annotated ``already saved`` when the library catalog already has its
name, and the multiselect starts with everything unchecked, so saved skills
are pre-unchecked. Each selected skill is planned, reviewed and saved in turn;
one refusal does not stop the rest.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import stash_common as common
from stash_bridge import load
from stash_prompt.widgets import Option
from stash_results import Refusal

if TYPE_CHECKING:  # the menu imports this module, so never import it at runtime
    from stash_flows.menu import Context
    from stash_prompt.prompter import Prompter

SAVE = load("stash_cli_save_skill")


def discover_skills(cwd: Path | None = None, home: Path | None = None) -> list[Path]:
    """Installed skills under the standard locations, each resolved path once.

    The first location that finds a skill wins, so a symlinked duplicate is
    listed once, under the path where it was first found.
    """
    cwd = Path.cwd() if cwd is None else cwd
    home = Path.home() if home is None else home
    found: dict[Path, Path] = {}
    for root in (cwd, home):
        for location in SAVE.SKILL_LOCATIONS:
            base = root / location
            if not base.is_dir():
                continue
            for candidate in sorted(base.iterdir()):
                if (candidate / "SKILL.md").is_file():
                    found.setdefault(candidate.resolve(), candidate)
    return list(found.values())


def _saved_names(ctx: Context) -> set[str]:
    try:
        catalog = ctx.catalog()
    except common.CatalogError:
        return set()
    return {item.get("name") for item in catalog["skills"]}


def _checklist_options(paths: list[Path], saved: set[str]) -> list[Option]:
    options = []
    for path in paths:
        hint = common.tilde(path)
        if common.sanitize_name(path.name) in saved:
            hint += " (already saved)"
        options.append(Option(path.name, hint))
    options.append(Option("Other path…"))
    return options


def _review_line(plan) -> str:
    line = f"{plan.name} → skills/{plan.name}"
    if plan.skipped:
        line += f"  (skip {', '.join(str(path) for path in plan.skipped)})"
    return line


def _plan(prompt: Prompter, ctx: Context, value: str, ask_metadata: bool = False):
    """Locate, check and plan one skill; report a refusal and return None."""
    try:
        source = SAVE.locate_skill(value, [])
    except ValueError as error:
        prompt.note(str(error), title="Cannot save")
        return None
    if not (source / "SKILL.md").is_file():
        prompt.note("skill must be a directory containing SKILL.md", title="Cannot save")
        return None
    name = common.sanitize_name(source.name)
    if not name:
        prompt.note(
            "could not derive a safe skill name from the directory", title="Cannot save"
        )
        return None

    source_text = install_to = None
    if ask_metadata:
        source_text = prompt.text("Source repo or URL (optional)") or None
        install_to = prompt.text("Install location to record (optional)") or None
    try:
        return SAVE.plan_save(ctx.library, source, source_text, install_to, name)
    except Refusal as refusal:
        prompt.note(str(refusal), title="Refused")
    except (OSError, common.CatalogError, ValueError) as error:
        prompt.note(f"Refused skill: {error}", title="Refused")
    return None


def _execute(prompt: Prompter, ctx: Context, plan) -> int:
    """Save one planned skill behind a spinner; print the CLI's outcome lines."""
    try:
        # Every plan carries the catalog it saw at planning time; refresh it
        # so saving several skills in a row never drops the earlier records.
        plan.catalog = common.load_catalog(ctx.library)
    except common.CatalogError as error:
        prompt.summary([f"Refused skill: {error}"])
        return 1
    spinner = prompt.spinner(f"Saving {plan.name}")
    spinner.start()
    outcome = SAVE.execute_save(ctx.library, plan)
    spinner.stop(f"Saved {plan.name}" if outcome.code == 0 else f"Refused {plan.name}")
    prompt.summary([line.message for line in outcome.lines])
    return outcome.code


def _single(prompt: Prompter, ctx: Context, value: str) -> int:
    plan = _plan(prompt, ctx, value, ask_metadata=True)
    if plan is None:
        return 1
    prompt.note(_review_line(plan), title="Save this skill?")
    if not prompt.confirm("Save 1 skill to the library?", default=True):
        return 0
    return _execute(prompt, ctx, plan)


def _many(prompt: Prompter, ctx: Context) -> int:
    paths = discover_skills()
    options = _checklist_options(paths, _saved_names(ctx))
    chosen = prompt.multiselect("Which installed skills?", options)
    values = [str(paths[index]) for index in chosen if index < len(paths)]
    if len(paths) in chosen:  # the "Other path…" option
        other = prompt.text("Skill path or installed name")
        if other.strip():
            values.append(other.strip())
    if not values:
        prompt.note("Nothing selected", title="Save a skill")
        return 0

    plans = []
    names = set()
    failed = 0
    for value in values:
        plan = _plan(prompt, ctx, value)
        if plan is None:
            failed += 1
        elif plan.name in names:
            prompt.note(f"Refused: {plan.destination} already exists", title="Refused")
            failed += 1
        else:
            names.add(plan.name)
            plans.append(plan)
    if not plans:
        return 1
    prompt.note("\n".join(_review_line(plan) for plan in plans), title="Save these skills?")
    count = len(plans)
    if not prompt.confirm(f"Save {count} skill{'s' if count != 1 else ''} to the library?", default=True):
        return 1 if failed else 0

    saved = 0
    for plan in plans:
        if _execute(prompt, ctx, plan) == 0:
            saved += 1
    prompt.summary([f"Saved {saved} of {count + failed} skills."])
    return 0 if saved == count and not failed else 1


def flow(prompt: Prompter, ctx: Context, checklist: bool = False) -> int:
    """The Save a skill entry: ask for a path/name, or offer the checklist.

    ``checklist`` skips the question and opens the installed-skills checklist
    directly; the missing-argument prompt uses that, the menu does not.
    """
    if not checklist:
        value = prompt.text(
            "Skill to save (path or installed name)",
            placeholder="leave empty to pick from installed skills",
        )
        if value.strip():
            return _single(prompt, ctx, value.strip())
    return _many(prompt, ctx)


__all__ = ["discover_skills", "flow"]
