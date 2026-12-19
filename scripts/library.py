#!/usr/bin/env python3
"""Manage what is already saved in the library: list, show and remove.

`list` shows saved skills and settings (optionally filtered), `show` prints one
item's catalog record and content, and `remove` deletes an item from the
library after confirmation. Remove never touches installed copies, refuses
while a preset references the item (unless --force), and only ever deletes
paths that stay inside the library directory.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402
from stash_results import Line, Outcome, Refusal  # noqa: E402

KINDS = ("skill", "setting")
CATALOG_KEYS = {"skill": "skills", "setting": "assets"}
PRESET_KEYS = {"skill": "skills", "setting": "settings"}
EMPTY_LIBRARY = "No saved skills or settings yet. Save one with: stash-skill PATH"


class Refused(Refusal):
    """A request that must not be carried out; prints as "Refused: message"."""

    def __init__(self, message: str) -> None:
        super().__init__("Refused", message)


# ---- catalog lookups ------------------------------------------------------


def entries(catalog: dict):
    """Yield (kind, record) for every named saved item, skills first."""
    for kind in KINDS:
        for item in catalog[CATALOG_KEYS[kind]]:
            if isinstance(item.get("name"), str):
                yield kind, item


def pick_entry(catalog: dict, name: str, kind: str | None) -> tuple[str, dict]:
    """The one saved item called name, or Refused when it is missing or ambiguous."""
    hits = [(k, item) for k, item in entries(catalog) if item["name"] == name]
    if kind is not None:
        hits = [hit for hit in hits if hit[0] == kind]
    if not hits:
        known = sorted({item["name"] for _, item in entries(catalog)})
        hint = difflib.get_close_matches(name, known, n=3)
        message = f"no saved {' or '.join(KINDS) if kind is None else kind} named {name!r}"
        if hint:
            message += f"; did you mean: {', '.join(hint)}?"
        raise Refused(message)
    if len(hits) > 1:
        raise Refused(f"{name!r} is both a skill and a setting; pass --kind skill or --kind setting")
    return hits[0]


def saved_path(library: Path, record: dict) -> Path:
    path = record.get("path")
    if not isinstance(path, str) or not path:
        raise Refused(f"catalog entry {record.get('name')!r} has no path")
    return library / path


def presets_using(catalog: dict, kind: str, name: str) -> list[str]:
    key = PRESET_KEYS[kind]
    return [preset["name"] for preset in catalog["presets"] if name in preset.get(key, [])]


# ---- list -----------------------------------------------------------------


def skill_matches(library: Path, record: dict, query: str) -> bool:
    if query in record["name"].lower():
        return True
    try:
        return query in (saved_path(library, record) / "SKILL.md").read_text().lower()
    except (OSError, UnicodeDecodeError):
        return False


def group(catalog: dict, kind: str, query: str, library: Path) -> list[dict]:
    found = []
    for entry_kind, item in entries(catalog):
        if entry_kind != kind:
            continue
        if query and not (skill_matches(library, item, query) if kind == "skill" else query in item["name"].lower()):
            continue
        found.append(item)
    return found


def print_group(label: str, items: list[dict]) -> None:
    print(f"{label} ({len(items)}):")
    if not items:
        return
    width = max(len(item["name"]) for item in items)
    for item in items:
        where = item.get("install_to") or "install location not recorded"
        print(f"  {item['name']:<{width}}  {where}")


def cmd_list(args: argparse.Namespace, library: Path, catalog: dict) -> int:
    query = (args.query or "").strip().lower()
    if args.json:
        data = {
            CATALOG_KEYS[kind]: group(catalog, kind, query, library)
            for kind in KINDS
            if args.kind in (None, kind)
        }
        print(json.dumps(data, indent=2, sort_keys=True))
        return 0
    if not catalog["skills"] and not catalog["assets"]:
        print(EMPTY_LIBRARY)
        return 0
    shown = 0
    for kind, label in (("skill", "Skills"), ("setting", "Settings")):
        if args.kind not in (None, kind):
            continue
        items = group(catalog, kind, query, library)
        if query and not items:
            continue  # a search hides the groups it found nothing in
        print_group(label, items)
        shown += 1
    if query and shown == 0:
        print(f"No saved items match {query!r}.")
    return 0


# ---- show -----------------------------------------------------------------


def read_entry(
    library: Path, catalog: dict, name: str, kind: str | None = None
) -> tuple[str, dict, str]:
    """The saved item called name and its content ("" when it cannot be read)."""
    kind, record = pick_entry(catalog, name, kind)
    path = saved_path(library, record)
    content = ""
    try:
        content = (path / "SKILL.md").read_text() if kind == "skill" else path.read_text()
    except (OSError, UnicodeDecodeError):
        content = ""
    return kind, record, content


def cmd_show(args: argparse.Namespace, library: Path, catalog: dict) -> int:
    kind, record, content = read_entry(library, catalog, args.name, args.kind)
    if args.json:
        print(json.dumps({"kind": kind, "record": record, "content": content}, indent=2, sort_keys=True))
        return 0
    print(f"{kind}: {record['name']}")
    print(f"  saved at:   {record.get('path')}")
    print(f"  source:     {record.get('source', 'not recorded')}")
    print(f"  install to: {record.get('install_to', 'not recorded')}")
    label = "SKILL.md" if kind == "skill" else "content"
    print(f"--- {label} ---")
    print(content.rstrip("\n") if content else "(content is missing)")
    return 0


# ---- remove ---------------------------------------------------------------


def ensure_inside(library: Path, path: Path) -> Path:
    """The path to delete, once proven to stay strictly inside the library."""
    if path.is_symlink():
        raise Refused(f"saved path is a symlink; refusing to follow it: {path}")
    resolved = path.resolve()
    root = library.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise Refused(f"saved path points outside the library: {path} -> {resolved}")
    return path


@dataclass
class RemovePlan:
    """A checked removal: the files may already be gone, the catalog entry is not."""

    kind: str
    name: str
    record: dict
    path: Path
    exists: bool
    users: list[str]


def plan_remove(
    library: Path, catalog: dict, name: str, kind: str | None = None, force: bool = False
) -> RemovePlan:
    """Check that name can be removed; raise Refused with the CLI's exact wording."""
    kind, record = pick_entry(catalog, name, kind)
    name = record["name"]
    path = ensure_inside(library, saved_path(library, record))
    users = presets_using(catalog, kind, name)
    if users and not force:
        raise Refused(
            f"{kind} {name!r} is used by preset(s): {', '.join(users)}; "
            "remove it from them first, or pass --force"
        )
    return RemovePlan(kind, name, record, path, os.path.lexists(path), users)


def apply_remove(library: Path, catalog: dict, plan: RemovePlan) -> Outcome:
    """Delete the saved files and catalog entry; return the lines to print."""
    if plan.exists:
        try:
            if plan.path.is_dir():
                shutil.rmtree(plan.path)
            else:
                plan.path.unlink()
        except OSError as error:
            raise Refused(f"could not delete {plan.path}: {error}") from error
    catalog[CATALOG_KEYS[plan.kind]].remove(plan.record)
    try:
        common.write_catalog(library, catalog)
    except OSError as error:
        return Outcome(
            1, [Line("error", f"Error: files removed but the catalog was not updated: {error}")]
        )
    return Outcome(0, [Line("ok", f"Removed {plan.kind} {plan.name!r} from the library.")])


def cmd_remove(args: argparse.Namespace, library: Path, catalog: dict) -> int:
    plan = plan_remove(library, catalog, args.name, args.kind, args.force)
    if not plan.exists:
        print(f"Note: the saved files for {plan.name!r} are already gone: {plan.path}")
    if args.dry_run:
        print(f"Would remove {plan.kind} {plan.name!r} from the library: {plan.record.get('path')}")
    else:
        if not args.yes:
            answer = input(
                f"Remove {plan.kind} {plan.name!r} from the library? Installed copies are not touched. [y/N] "
            )
            if answer.strip().lower() not in ("y", "yes"):
                print("Nothing removed.")
                return 1
        outcome = apply_remove(library, catalog, plan)
        for line in outcome.lines:
            print(line.message, file=sys.stderr if line.level == "error" else sys.stdout)
        if outcome.code:
            return outcome.code
    if plan.users:
        print(f"Preset(s) {', '.join(plan.users)} still reference {plan.name!r}; they will report it missing.")
    return 0


# ---- main -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = common.Parser(
        prog="stash-skill",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    list_parser = sub.add_parser("list", help="show saved skills and settings")
    list_parser.add_argument("query", nargs="?", default=None,
                             help="only items whose name (or skill text) contains this")
    list_parser.add_argument("--kind", choices=KINDS, help="only skills or only settings")
    list_parser.add_argument("--json", action="store_true", help="print catalog records as JSON")
    common.add_library_argument(list_parser)

    show = sub.add_parser("show", help="print one saved item and its content")
    show.add_argument("name", help="saved item name")
    show.add_argument("--kind", choices=KINDS, help="needed when a skill and a setting share the name")
    show.add_argument("--json", action="store_true", help="print the record and content as JSON")
    common.add_library_argument(show)

    remove = sub.add_parser("remove", help="delete a saved item from the library")
    remove.add_argument("name", help="saved item name")
    remove.add_argument("--kind", choices=KINDS, help="needed when a skill and a setting share the name")
    remove.add_argument("--force", action="store_true", help="remove even while a preset references it")
    remove.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    remove.add_argument("--dry-run", action="store_true", help="show what would be removed and stop")
    common.add_library_argument(remove)

    return parser


def _probe_parser() -> argparse.ArgumentParser:
    """A permissive view of argv: every value optional, at its default."""
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("command", nargs="?")
    probe.add_argument("name", nargs="?")
    probe.add_argument("--kind")
    probe.add_argument("--json", action="store_true")
    probe.add_argument("--force", action="store_true")
    probe.add_argument("--yes", action="store_true")
    probe.add_argument("--dry-run", action="store_true")
    common.add_library_argument(probe)
    return probe


def _prompt(prompt, argv):
    """Browse for a missing name; None keeps the CLI's own error."""
    from stash_prompt import usage
    from stash_flows import library as library_flow

    def choose(ctx, probed):
        if probed.command not in ("show", "remove"):
            return None
        if probed.kind or probed.json or probed.force or probed.yes or probed.dry_run:
            return None  # the browse flow cannot honor these: keep the CLI error
        return library_flow.flow(prompt, ctx)

    return usage.route(prompt, argv, _probe_parser(), choose)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except common.UsageError as error:
        from stash_prompt import usage

        return usage.run(error, argv, _prompt)
    os.umask(0o077)
    handlers = {"list": cmd_list, "show": cmd_show, "remove": cmd_remove}
    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
        return handlers[args.command](args, library, catalog)
    except Refusal as error:
        print(str(error), file=sys.stderr)
        return 1
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    except EOFError:
        print("Nothing removed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
