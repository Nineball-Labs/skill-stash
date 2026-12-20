"""Import settings: pick AI-tool settings files and save them into the library.

The candidate list is data-driven: only existing regular JSON files among the
usual tool locations (home and current directory) are offered. Detection only
looks at paths and file types; it never reads or displays a file's contents,
which may hold secrets. The CLI's ``plan_imports`` does the credential scan and
every refusal keeps its exact CLI wording.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import stash_common as common
from stash_bridge import load
from stash_prompt.widgets import Option

if TYPE_CHECKING:  # the menu imports this module, so never import it at runtime
    from stash_flows.menu import Context
    from stash_prompt.prompter import Prompter

SETTINGS = load("stash_cli_import_settings")

# Settings files the AI tools use, as written from the home or current directory.
CANDIDATES = (
    "~/.claude/settings.json",
    "~/.claude.json",
    "~/.config/opencode/opencode.json",
    "~/.gemini/settings.json",
    "./.claude/settings.json",
    "./.claude/settings.local.json",
    "./.opencode/opencode.json",
    "./.mcp.json",
)


def _candidate(text: str, cwd: Path, home: Path) -> Path:
    if text.startswith("~/"):
        return home / text[2:]
    if text.startswith("./"):
        return cwd / text[2:]
    return Path(text)


def detect_settings_files(cwd: Path | None = None, home: Path | None = None) -> list[Path]:
    """Existing regular JSON settings files, each resolved path once.

    Reads no file contents: a settings file may hold credentials and the scan
    belongs to the CLI.
    """
    cwd = Path.cwd() if cwd is None else cwd
    home = Path.home() if home is None else home
    found: dict[Path, Path] = {}
    for text in CANDIDATES:
        path = _candidate(text, cwd, home)
        if path.suffix != ".json" or path.is_symlink() or not path.is_file():
            continue
        found.setdefault(path.resolve(), path)
    return list(found.values())


def _review_line(item) -> str:
    destination = item.destination
    try:
        shown = destination.relative_to(destination.parents[1])
    except (IndexError, ValueError):
        shown = destination
    return f"{common.tilde(item.source)} → {shown}"


def flow(prompt: Prompter, ctx: Context) -> int:
    """The Import settings entry: checklist, name/force, review, confirm, import."""
    files = detect_settings_files()
    options = [Option(path.name, common.tilde(path)) for path in files]
    options.append(Option("Other path…"))
    chosen = prompt.multiselect("Which settings files?", options)
    sources = [str(files[index]) for index in chosen if index < len(files)]
    if len(files) in chosen:  # the "Other path…" option
        other = prompt.text("Settings file path")
        if other.strip():
            sources.append(other.strip())
    if not sources:
        prompt.note("Nothing selected", title="Import settings")
        return 0

    name = None
    if len(sources) == 1:
        name = prompt.text("Save as (name)", placeholder="derived from the file name") or None
        if name is not None and not common.SAFE_NAME.fullmatch(name):
            prompt.note("--name must match [a-z0-9][a-z0-9._-]*", title="Refused")
            return 1
    force = prompt.confirm(
        "Replace a saved file that came from a different source?", default=False
    )

    try:
        catalog = ctx.catalog()
    except common.CatalogError as error:
        prompt.note(f"Refused: {error}", title="Refused")
        return 1
    items = SETTINGS.plan_imports(ctx.library, catalog, sources, name, force)
    refused = [item for item in items if item.status == "refused"]
    if refused:
        prompt.note("\n".join(item.message for item in refused), title="Refused")
        return 1

    prompt.note("\n".join(_review_line(item) for item in items), title="Import these settings?")
    count = len(items)
    if not prompt.confirm(f"Import {count} settings file{'s' if count != 1 else ''}?", default=False):
        return 0

    outcome = SETTINGS.execute_imports(ctx.library, catalog, items)
    prompt.summary([line.message for line in outcome.lines])
    return outcome.code


__all__ = ["CANDIDATES", "detect_settings_files", "flow"]
