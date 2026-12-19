"""Doctor and Update: the maintenance entries.

Doctor renders the same report the `doctor` command prints, with a glyph per
level, and optionally the exact `doctor --json` view. It writes nothing.

Update shows the `update --check` lines. A fast-forward is confirmed (default
No) only when an update is actually available, and the apply lines are shown
afterwards. The checkout is never switched, stashed or reset by the flow: it
calls the CLI's own safe apply.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from stash_bridge import load
from stash_prompt.theme import encodable

if TYPE_CHECKING:  # the menu imports this module, so never import it at runtime
    from stash_flows.menu import Context
    from stash_prompt.prompter import Prompter

DOCTOR = load("stash_cli_doctor")
UPDATE = load("stash_cli_update")

# The glyph per report level, and its ASCII fallback.
LEVEL_GLYPHS = {
    "ok": ("✔", "v"),
    "info": ("•", "i"),
    "warn": ("▲", "!"),
    "error": ("✖", "x"),
}


def _glyph(prompt: Prompter, level: str) -> str:
    fancy, plain = LEVEL_GLYPHS[level]
    return fancy if encodable(fancy, prompt.theme.encoding) else plain


def doctor_flow(prompt: Prompter, ctx: Context) -> int:
    """The Doctor entry: the report, then an optional JSON view; read-only."""
    report = DOCTOR.build_report(ctx.library)
    lines = [f"library: {ctx.library}"]
    for level in DOCTOR.LEVELS:
        lines += [f"{_glyph(prompt, level)} {message}" for message in report.lines[level]]
    lines.append(f"{report.errors()} error(s), {report.warnings()} warning(s)")
    prompt.summary(lines)
    if prompt.confirm("Show the JSON view?", default=False):
        prompt.summary(json.dumps(report.as_dict(), indent=2, sort_keys=True).splitlines())
    return 1 if report.errors() else 0


def update_flow(prompt: Prompter, ctx: Context) -> int:
    """The Update entry: show the state, then fast-forward on an explicit Yes."""
    root = UPDATE.checkout_root()
    code, lines = UPDATE.check_lines(root)
    prompt.summary([line.message for line in lines])
    state = UPDATE.assess(root)
    if not (state["behind"] and state["upstream"] and not state["ahead"]):
        return code
    dirty = UPDATE.output(root, "status", "--porcelain", "--untracked-files=no")
    if dirty is None:
        # The CLI's own wording: a fast-forward would only fail later.
        prompt.summary([f"{UPDATE.NOTICE_PREFIX} could not read the working tree state."])
        return 1
    if dirty:
        # The CLI's own wording from apply_lines; a fast-forward would refuse.
        prompt.summary(
            [
                f"{UPDATE.NOTICE_PREFIX} the working tree has uncommitted changes; "
                "commit or stash them first:",
                *[f"  {line}" for line in dirty.splitlines()],
            ]
        )
        return code
    if not prompt.confirm(
        f"Fast-forward branch {state['branch']} to {state['upstream']}?", default=False
    ):
        prompt.summary(["Nothing updated."])
        return code
    code, lines = UPDATE.apply_lines(root)
    prompt.summary([line.message for line in lines])
    return code


__all__ = ["doctor_flow", "update_flow"]
