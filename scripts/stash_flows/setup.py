"""Set up agent roles for a project: profile, models, review, write.

The flow is a thin front end over the same ``detect_profile`` / ``build_plan``
/ ``write_plan`` functions the CLI uses, so detected defaults, refusals and
outcome lines are the CLI's own. ``build_plan`` is read-only: nothing is
written before the review is confirmed, and that confirmation defaults to No.
A conflict shows the CLI's exact refusal; ``--force`` is only retried after an
explicit Yes. An invalid existing setup.json is a hard stop: its refusal is
shown and the flow ends instead of offering to replace it.

When a setup already exists, changing only the models (the CLI's ``--models``)
is the first choice, and that path keeps the saved profile untouched.
`opencode models` is read once per session behind a spinner; when it is not
available the CLI's note is shown and model names are typed instead.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from stash_bridge import load
from stash_prompt.widgets import Option

if TYPE_CHECKING:  # the menu imports this module, so never import it at runtime
    from stash_flows.menu import Context
    from stash_prompt.prompter import Prompter

SETUP = load("stash_cli_setup")

MODELS_ONLY = "Change models only"
FULL_SETUP = "Review the profile and models too"
USE_ONE = "Use one model for all roles"
PER_ROLE = "Choose a model per role"
KEEP_CURRENT = "Keep current models"
TYPE_MODEL = "Type a model…"
ALL_MODELS = "(all models)"


def _project(prompt: Prompter) -> Path:
    """The project directory, asked until it exists (default: the cwd)."""
    while True:
        answer = prompt.text("Project directory", default=".")
        target = Path(os.path.abspath(Path(answer).expanduser()))
        if target.is_dir():
            return target
        prompt.note(
            f"Refused: project directory not found: {target}",
            title="Cannot set up roles",
        )


def _profile(prompt: Prompter, profile: dict[str, str]) -> dict[str, str]:
    """Every profile field with its current value as the default."""
    for key, label in SETUP.PROFILE_FIELDS:
        while True:
            default = profile.get(key, "")
            # Like the CLI: the typed answer is stripped, and an empty one
            # keeps the value in brackets.
            value = prompt.text(label, default=default).strip() or default
            if value and "\n" not in value and "\r" not in value:
                profile[key] = value
                break
            prompt.note(
                f"Refused: profile value {key!r} must be one non-empty line",
                title="Cannot use that value",
            )
    return profile


def _available_models(prompt: Prompter) -> list[str] | None:
    """`opencode models`, read once behind a spinner; None when unavailable."""
    spinner = prompt.spinner("Reading `opencode models`")
    spinner.start()
    available = SETUP.list_models()
    spinner.stop(
        f"{len(available)} models"
        if available is not None
        else "`opencode models` is not available"
    )
    if available is None:
        prompt.note("(`opencode models` is not available; type model names yourself.)")
    return available


def _model_text(
    prompt: Prompter, label: str, current: str, available: list[str] | None
) -> str:
    """A valid provider/model[#variant], re-asked until it is one."""
    while True:
        model = prompt.text(label, default=current).strip()
        if not SETUP.MODEL_PATTERN.fullmatch(model):
            prompt.note(
                "Expected provider/model[#variant] without spaces.",
                title="Cannot use that model",
            )
            continue
        if available is not None and model.split("#", 1)[0] not in available:
            if not prompt.confirm(
                "Not listed by `opencode models`. Use it anyway?", default=False
            ):
                continue
        return model


def _search(prompt: Prompter) -> list[str]:
    """Search words for the model list; an empty answer means every model."""
    query = prompt.text(
        "Search models", default=ALL_MODELS, placeholder="words to filter; empty lists all"
    )
    return [] if query == ALL_MODELS else query.lower().split()


def _pick_model(
    prompt: Prompter,
    current: str,
    available: list[str] | None,
    role: dict | None = None,
) -> str:
    """A model: search and pick from the list, or type it.

    With a role the purpose rides in the select's message; without one (the
    shared model) the prompt speaks for every role.
    """
    title = "all roles" if role is None else role["title"]
    if available is None:
        return _model_text(prompt, f"Model for {title}", current, available)
    while True:
        words = _search(prompt)
        matches = [model for model in available if all(word in model.lower() for word in words)][:40]
        options = [Option(model) for model in matches] + [Option(TYPE_MODEL)]
        default = matches.index(current) if current in matches else 0
        message = f"Model for {title}"
        if role is not None:
            message += f" ({role['purpose']})"
        index = prompt.select(message, options, default=default)
        if index < len(matches):
            return matches[index]
        return _model_text(prompt, f"Model for {title}", current, available)


def _model_step(
    prompt: Prompter, roles: list[dict], models: dict[str, str]
) -> dict[str, str]:
    """Ask once whether one model covers every role, or pick per role."""
    options = [USE_ONE, PER_ROLE]
    if len(set(models.values())) > 1:
        # Existing per-role choices differ: keeping them is a real option.
        options.append(KEEP_CURRENT)
    index = prompt.select(
        "How should the roles get their models?", options, default=1 if models else 0
    )
    choice = options[index]
    if choice == KEEP_CURRENT:
        return models
    available = _available_models(prompt)
    if choice == USE_ONE:
        shared = _pick_model(prompt, next(iter(models.values()), ""), available)
        return {role["id"]: shared for role in roles}
    for role in roles:
        models[role["id"]] = _pick_model(
            prompt, models.get(role["id"], ""), available, role
        )
    return models


def _review(target: Path, planned: dict[Path, str], notes: list[str]) -> str:
    """One row per planned file with its action, then the CLI's notes."""
    merged = {SETUP.OPENCODE_CONFIG, SETUP.CLAUDE_FILE}
    rows = []
    for relative, text in planned.items():
        path = target / relative
        if SETUP.read_text(path) == text:
            action = "up-to-date"
        elif not os.path.lexists(path):
            action = "create"
        elif relative in merged:
            action = "merge"
        else:
            action = "update"
        rows.append(f"{action}: {relative}")
    rows += [f"Note: {note}" for note in notes]
    return "\n".join(rows)


def _plan(
    prompt: Prompter,
    target: Path,
    ctx: Context,
    roles: list[dict],
    profile: dict[str, str],
    models: dict[str, str],
    models_only: bool,
) -> tuple[dict[Path, str], list[str]] | None:
    """The plan, offering --force only after a conflict refusal."""
    try:
        return SETUP.build_plan(
            target, ctx.library, roles, profile, models, models_only, False, False
        )
    except SETUP.SetupError as error:
        prompt.note(f"Refused: {error}", title="Cannot set up roles")
        if models_only or "--force" not in str(error):
            return None
        if not prompt.confirm("Replace the conflicting files (--force)?", default=False):
            return None
        try:
            return SETUP.build_plan(
                target, ctx.library, roles, profile, models, models_only, True, False
            )
        except SETUP.SetupError as forced:
            prompt.note(f"Refused: {forced}", title="Cannot set up roles")
            return None


def flow(prompt: Prompter, ctx: Context) -> int:
    """The Set up agent roles entry: detect, ask, review, confirm and write."""
    target = _project(prompt)
    try:
        roles = SETUP.load_roles(ctx.library)
    except SETUP.SetupError as error:
        prompt.note(f"Refused: {error}", title="Cannot set up roles")
        return 1
    try:
        existing = SETUP.load_setup(target)
    except SETUP.SetupError as error:
        # Hard stop: an unreadable setup.json is never replaced behind --force.
        prompt.note(f"Refused: {error}", title="Cannot set up roles")
        return 1

    models_only = False
    if existing is not None:
        models_only = (
            prompt.select("What would you like to do?", [MODELS_ONLY, FULL_SETUP]) == 0
        )

    profile = SETUP.detect_profile(target)
    if existing is not None:
        profile.update(
            {key: value for key, value in existing["profile"].items() if key in SETUP.PROFILE_KEYS}
        )
    if not models_only:
        profile = _profile(prompt, profile)

    models: dict[str, str] = {}
    if existing is not None:
        role_ids = [role["id"] for role in roles]
        models.update(
            {key: value for key, value in existing["roles"].items() if key in role_ids}
        )
    models = _model_step(prompt, roles, models)

    try:
        SETUP.check_values(profile, models)
    except SETUP.SetupError as error:
        prompt.note(f"Refused: {error}", title="Cannot set up roles")
        return 1

    planned = _plan(prompt, target, ctx, roles, profile, models, models_only)
    if planned is None:
        return 1
    files, notes = planned
    changes = {
        relative: text
        for relative, text in files.items()
        if SETUP.read_text(target / relative) != text
    }
    if not changes:
        prompt.summary(
            [f"Already up to date: {target}", *[f"Note: {note}" for note in notes]]
        )
        return 0

    prompt.note(_review(target, files, notes), title="Set up this project?")
    if not prompt.confirm(f"Write these files in {target}?", default=False):
        prompt.summary(["Nothing written."])
        return 0

    written, error = SETUP.write_plan(target, changes)
    if error is not None:
        prompt.summary([f"Wrote {relative}" for relative in written])
        prompt.note(f"Error: {error}", title="Cannot write the files")
        return 1
    prompt.summary(
        [
            f"Wrote {len(written)} files in {target}",
            *[f"Note: {note}" for note in notes],
            "Restart OpenCode in that project so it loads the new agents.",
        ]
    )
    return 0


__all__ = [
    "ALL_MODELS",
    "FULL_SETUP",
    "KEEP_CURRENT",
    "MODELS_ONLY",
    "PER_ROLE",
    "TYPE_MODEL",
    "USE_ONE",
    "flow",
]
