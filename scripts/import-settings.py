#!/usr/bin/env python3
"""Save AI tool settings files (JSON) into your skill stash.

You choose the files: pass one or more JSON settings files. Each is checked
for credentials (best-effort) and, if it passes, copied to
<library>/config/<name>.json and recorded in the catalog. Live config files
are never modified.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402
from stash_results import Line, Outcome  # noqa: E402


class ImportItem:
    """One source file: either ready to write (ok) or refused with its message.

    Not a dataclass: one existing test loads this script outside sys.modules,
    where dataclasses cannot resolve annotations.
    """

    def __init__(
        self,
        status: str,
        message: str = "",
        source: Path | None = None,
        destination: Path | None = None,
        data: bytes = b"",
        record: dict | None = None,
    ) -> None:
        self.status = status
        self.message = message
        self.source = source
        self.destination = destination
        self.data = data
        self.record = record


def plan_imports(
    library: Path,
    catalog: dict,
    sources: list[str],
    name: str | None = None,
    force: bool = False,
) -> list[ImportItem]:
    """Validate every source (not stopping at the first problem) and plan the writes."""
    assets = catalog["assets"]
    items: list[ImportItem] = []
    used_names: dict[str, Path] = {}
    for raw in sources:
        source = Path(os.path.abspath(Path(raw).expanduser()))
        if not source.exists() and not source.is_symlink():
            items.append(ImportItem("refused", f"Refused: not found: {source}"))
            continue
        if source.is_symlink() or not source.is_file():
            items.append(
                ImportItem("refused", f"Refused (not a regular file; pass the real path): {source}")
            )
            continue

        name_ = name or common.sanitize_name(source.stem)
        if not name_ or not common.SAFE_NAME.fullmatch(name_):
            items.append(ImportItem("refused", f"Refused {source}: cannot derive a safe name; use --name"))
            continue
        if name_ in used_names:
            items.append(
                ImportItem(
                    "refused",
                    f"Refused: {source} and {used_names[name_]} would both be saved as "
                    f"{name_!r}; import them separately with --name",
                )
            )
            continue
        used_names[name_] = source

        try:
            data = source.read_bytes()
            parsed = json.loads(data)
            if not isinstance(parsed, dict):
                raise common.Unsafe("top-level JSON value must be an object")
            common.inspect_json_value(parsed)
            if common.INLINE_SECRET_BYTES.search(data):
                raise common.Unsafe("possible inline credential")
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
            items.append(ImportItem("refused", f"Refused {source}: invalid or unreadable JSON ({error})"))
            continue
        except common.Unsafe as error:
            items.append(ImportItem("refused", f"Refused {source}: {error}; file was not copied"))
            continue

        config_dir = library / "config"
        destination = config_dir / f"{name_}.json"
        if config_dir.exists() and not config_dir.is_dir():
            items.append(ImportItem("refused", f"Refused: {config_dir} exists and is not a directory"))
            continue
        if os.path.lexists(destination) and (
            destination.is_symlink() or not destination.is_file()
        ):
            items.append(
                ImportItem("refused", f"Refused: {destination} exists and is not a regular file")
            )
            continue
        record = {
            "name": name_,
            "path": f"config/{name_}.json",
            "source": common.tilde(source),
            "install_to": common.tilde(source),
        }
        previous = [item for item in assets if item.get("path") == record["path"]]
        if destination.exists() and not force:
            if not previous or any(item.get("source") != record["source"] for item in previous):
                items.append(
                    ImportItem(
                        "refused",
                        f"Refused: {destination} already exists and was not saved from "
                        f"{record['source']}; use --force to replace it",
                    )
                )
                continue
        items.append(
            ImportItem("ok", source=source, destination=destination, data=data, record=record)
        )
    return items


def execute_imports(library: Path, catalog: dict, items: list[ImportItem]) -> Outcome:
    """Write the planned files and record them; report the exact CLI lines."""
    assets = catalog["assets"]
    lines: list[Line] = []
    failed = False
    saved = 0
    for item in items:
        if item.status != "ok":
            continue
        try:
            common.write_private_file(item.destination, item.data)
        except OSError as error:
            lines.append(Line("error", f"Error: could not write {item.destination}: {error}"))
            failed = True
            break
        assets[:] = [entry for entry in assets if entry.get("path") != item.record["path"]]
        assets.append(item.record)
        saved += 1
        lines.append(Line("ok", f"Imported: {item.source} -> {item.destination}"))

    # Record whatever was saved, even if a later file failed.
    if saved:
        try:
            common.write_catalog(library, catalog)
        except OSError as error:
            lines.append(Line("error", f"Error: could not update catalog: {error}"))
            return Outcome(1, lines)
    if failed:
        return Outcome(1, lines)
    lines.append(Line("ok", "Review saved files before sharing them; secret scanning is best-effort."))
    return Outcome(0, lines)


def build_parser() -> argparse.ArgumentParser:
    parser = common.Parser(
        prog="stash-skill import-settings",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("sources", nargs="+", metavar="FILE", help="JSON settings file to save")
    parser.add_argument(
        "--name",
        help="name to save a single file under (default: derived from its file name)",
    )
    common.add_library_argument(parser)
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace a saved file that came from a different source",
    )
    return parser


def _probe_parser() -> argparse.ArgumentParser:
    """A permissive view of argv: every value optional, at its default."""
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("sources", nargs="*")
    probe.add_argument("--name")
    common.add_library_argument(probe)
    probe.add_argument("--force", action="store_true")
    return probe


def _prompt(prompt, argv):
    """Offer the import checklist for missing files; None keeps the CLI error."""
    from stash_prompt import usage
    from stash_flows import settings as settings_flow

    def choose(ctx, probed):
        if probed.name is not None or probed.force:
            return None  # the import flow asks its own way: keep the CLI error
        return settings_flow.flow(prompt, ctx)

    return usage.route(prompt, argv, _probe_parser(), choose)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        os.umask(0o077)  # everything we create is private to the user

        if args.name is not None:
            if len(args.sources) != 1:
                parser.error("--name can only be used with a single FILE")
            if not common.SAFE_NAME.fullmatch(args.name):
                parser.error("--name must match [a-z0-9][a-z0-9._-]*")

        try:
            library = common.resolve_library_dir(args.library_dir)
            catalog = common.load_catalog(library)
        except (ValueError, common.CatalogError) as error:
            print(f"Refused: {error}", file=sys.stderr)
            return 1

        # Inspect everything before any destination is changed.
        items = plan_imports(library, catalog, args.sources, args.name, args.force)
        for item in items:
            if item.status == "refused":
                print(item.message, file=sys.stderr)
                return 1

        outcome = execute_imports(library, catalog, items)
        for line in outcome.lines:
            print(line.message, file=sys.stderr if line.level == "error" else sys.stdout)
        return outcome.code
    except common.UsageError as error:
        from stash_prompt import usage

        return usage.run(error, argv, _prompt)


if __name__ == "__main__":
    raise SystemExit(main())
