#!/usr/bin/env python3
"""Save an agent skill (a directory containing SKILL.md) into your skill stash.

SKILL is the path to a skill directory, or the name of an installed skill. A
name is looked up in --search-dir directories and in the usual per-user and
per-project skill locations (.agents/skills, .claude/skills, ...).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402
from stash_results import Line, Outcome, Refusal  # noqa: E402

EXCLUDED = {".git", "backups", "cache", "node_modules", "sessions", "telemetry"}
EXCLUDED_NAME = re.compile(
    r"(?:^\.env(?:\..*)?$|^\.?credentials?(?:\..*)?$|^auth\.json$|"
    r"^secrets?(?:\..*)?$|^tokens?(?:\.json)?$|.*\.(?:key|pem|p12|pfx)$)",
    re.IGNORECASE,
)
# Looked up under both the current directory and the home directory.
SKILL_LOCATIONS = (
    ".agents/skills",
    ".claude/skills",
    ".opencode/skills",
    ".config/opencode/skills",
    "skills",
)


def locate_skill(value: str, search_dirs: list[Path]) -> Path:
    if not value:
        raise ValueError("skill name or path must not be empty")
    requested = Path(value).expanduser()
    if requested.is_dir():
        return requested.resolve()
    if len(requested.parts) != 1:
        raise ValueError(f"not a directory: {value}")

    name = requested.name
    candidates: list[Path] = [directory / name for directory in search_dirs]
    for root in (Path.cwd(), Path.home()):
        candidates.extend(root / location / name for location in SKILL_LOCATIONS)

    matches: list[tuple[float, Path]] = []
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "SKILL.md").is_file():
            resolved = candidate.resolve()
            if resolved not in seen:
                matches.append(((resolved / "SKILL.md").stat().st_mtime, resolved))
                seen.add(resolved)
    if not matches:
        raise ValueError(
            f"could not find installed skill {name!r}; pass its directory path "
            "or add --search-dir"
        )
    return max(matches, key=lambda item: item[0])[1]


def find_lock_source(skill_dir: Path, name: str) -> str | None:
    """Best-effort: read the skill's origin from a Skills CLI lockfile."""
    install_dir = skill_dir.parent
    project = install_dir.parent.parent
    home_agents = Path.home() / ".agents"
    lockfiles = (
        project / "skills-lock.json",
        project / ".agents" / "skills-lock.json",
        project / ".agents" / ".skill-lock.json",
        install_dir / ".skill-lock.json",
        home_agents / "skills-lock.json",
        home_agents / ".skill-lock.json",
    )

    def source_from(record: object) -> str | None:
        if not isinstance(record, dict):
            return None
        for key in ("source", "url", "repository", "repo"):
            item = record.get(key)
            if isinstance(item, str):
                return item
            if isinstance(item, dict):
                for subkey in ("url", "repository", "repo", "source"):
                    subitem = item.get(subkey)
                    if isinstance(subitem, str):
                        return subitem
        return None

    def search(value: object) -> str | None:
        if isinstance(value, dict):
            if value.get("name") == name:
                found = source_from(value)
                if found:
                    return found
            if name in value:
                found = source_from(value[name])
                if found:
                    return found
            for item in value.values():
                found = search(item)
                if found:
                    return found
        elif isinstance(value, list):
            for item in value:
                found = search(item)
                if found:
                    return found
        return None

    for lockfile in lockfiles:
        try:
            lock = json.loads(lockfile.read_text())
            found = search(lock)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            continue
        if found:
            return found
    return None


def is_excluded(part: str) -> bool:
    return part in EXCLUDED or bool(EXCLUDED_NAME.fullmatch(part))


def collect_files(source: Path) -> tuple[list[tuple[Path, bytes, int]], list[Path]]:
    """Return (files to copy, excluded paths); raise ValueError if unsafe."""
    files: list[tuple[Path, bytes, int]] = []
    skipped: list[Path] = []
    for current, dirnames, filenames in os.walk(source):
        here = Path(current)
        kept: list[str] = []
        for dirname in dirnames:
            path = here / dirname
            if is_excluded(dirname):
                skipped.append(path.relative_to(source))
            elif path.is_symlink():
                raise ValueError(f"symlink is not copied: {path.relative_to(source)}")
            else:
                kept.append(dirname)
        dirnames[:] = kept  # do not descend into excluded directories
        for filename in filenames:
            path = here / filename
            relative = path.relative_to(source)
            if is_excluded(filename):
                skipped.append(relative)
                continue
            if path.is_symlink():
                raise ValueError(f"symlink is not copied: {relative}")
            if not path.is_file():
                raise ValueError(f"not a regular file: {relative}")
            data = path.read_bytes()
            if common.INLINE_SECRET_BYTES.search(data):
                raise ValueError(f"possible inline credential in {relative}")
            if path.suffix.lower() == ".json":
                try:
                    try:
                        parsed = json.loads(data)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        parsed = None
                    if parsed is not None:
                        common.inspect_json_value(parsed)
                except common.Unsafe as error:
                    raise ValueError(f"{error} in {relative}") from error
                except RecursionError as error:
                    raise ValueError(
                        f"JSON nested too deeply to scan in {relative}"
                    ) from error
            mode = 0o700 if path.stat().st_mode & 0o111 else 0o600
            files.append((relative, data, mode))
    files.sort(key=lambda entry: entry[0].parts)
    if not any(path == Path("SKILL.md") for path, _, _ in files):
        raise ValueError("SKILL.md was excluded or could not be read")
    return files, sorted(skipped, key=lambda p: p.parts)


@dataclass
class SavePlan:
    """A checked save: everything that can fail was resolved before writing."""

    catalog: dict
    skills_dir: Path
    destination: Path
    name: str
    files: list[tuple[Path, bytes, int]]
    skipped: list[Path]
    record: dict


def plan_save(
    library: Path,
    source: Path,
    source_text: str | None = None,
    install_to: str | None = None,
    name: str | None = None,
) -> SavePlan:
    """Check the destination and catalog and gather the files; Refusal on trouble."""
    name = common.sanitize_name(source.name) if name is None else name
    if not name or not common.SAFE_NAME.fullmatch(name):
        # The CLI validates its derived name first, but the interactive flows
        # call this directly: never let a name escape skills/. Keep the CLI's wording.
        raise Refusal("Refused", "could not derive a safe skill name from the directory")
    skills_dir = library / "skills"
    destination = skills_dir / name
    if os.path.lexists(destination):  # also catches a dangling symlink
        raise Refusal("Refused", f"{destination} already exists")
    catalog = common.load_catalog(library)
    skills = catalog["skills"]
    if any(item.get("name") == name for item in skills):
        raise Refusal("Refused", f"{name} is already in the catalog")
    files, skipped = collect_files(source)
    # Compute everything that can fail before anything is moved into place.
    try:
        recorded_source = (
            source_text or find_lock_source(source, name) or "not recorded by installer"
        )
    except RecursionError:
        recorded_source = source_text or "not recorded by installer"
    record = {
        "name": name,
        "path": f"skills/{name}",
        "source": recorded_source,
        "install_to": install_to or common.tilde(source),
    }
    return SavePlan(catalog, skills_dir, destination, name, files, skipped, record)


def execute_save(library: Path, plan: SavePlan) -> Outcome:
    """Stage the files, move them into place and update the catalog."""
    staging: Path | None = None
    try:
        plan.skills_dir.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{plan.name}-", dir=plan.skills_dir))
        for relative, data, mode in plan.files:
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            target.chmod(mode)
        os.rename(staging, plan.destination)
    except OSError as error:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        return Outcome(
            1, [Line("error", f"Refused skill: could not write to {plan.skills_dir}: {error}")]
        )
    except BaseException:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        raise

    plan.catalog["skills"].append(plan.record)
    try:
        common.write_catalog(library, plan.catalog)
    except OSError as error:
        shutil.rmtree(plan.destination, ignore_errors=True)
        return Outcome(1, [Line("error", f"Refused skill: could not update catalog: {error}")])

    lines = [Line("ok", f"Skipped (excluded): {path}") for path in plan.skipped]
    lines += [
        Line("ok", f"Saved {plan.name} to {plan.destination}"),
        Line("ok", f"Cataloged original install location: {plan.record['install_to']}"),
        Line("ok", "Review saved files before sharing them; secret scanning is best-effort."),
    ]
    return Outcome(0, lines)


def build_parser() -> argparse.ArgumentParser:
    parser = common.Parser(
        prog="stash-skill",
        description=__doc__,
        epilog="See also: stash-skill import-settings --help",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "skill",
        help="path to a skill directory, or the name of an installed skill",
    )
    parser.add_argument(
        "--search-dir",
        action="append",
        default=[],
        metavar="DIR",
        help="directory containing skill folders to search by name (repeatable)",
    )
    common.add_library_argument(parser)
    parser.add_argument("--source", help="record this source repo or URL in the catalog")
    parser.add_argument(
        "--install-to",
        help="record this install location in the catalog (default: where it was found)",
    )
    return parser


def _probe_parser() -> argparse.ArgumentParser:
    """A permissive view of argv: every value optional, at its default."""
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("skill", nargs="?")
    probe.add_argument("--search-dir", action="append", default=[])
    common.add_library_argument(probe)
    probe.add_argument("--source")
    probe.add_argument("--install-to")
    return probe


def _prompt(prompt, argv):
    """Offer the save checklist for a missing skill; None keeps the CLI error."""
    from stash_prompt import usage
    from stash_flows import save as save_flow

    def choose(ctx, probed):
        if probed.search_dir or probed.source is not None or probed.install_to is not None:
            return None  # the save flow cannot honor these: keep the CLI error
        return save_flow.flow(prompt, ctx, checklist=True)

    return usage.route(prompt, argv, _probe_parser(), choose)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        os.umask(0o077)  # everything we create is private to the user

        try:
            library = common.resolve_library_dir(args.library_dir)
            source = locate_skill(
                args.skill, [Path(d).expanduser().resolve() for d in args.search_dir]
            )
        except ValueError as error:
            parser.error(str(error))
        if not (source / "SKILL.md").is_file():
            parser.error("skill must be a directory containing SKILL.md")
        name = common.sanitize_name(source.name)
        if not name:
            parser.error("could not derive a safe skill name from the directory")

        try:
            plan = plan_save(library, source, args.source, args.install_to, name)
        except Refusal as refusal:
            print(refusal, file=sys.stderr)
            return 1
        except (OSError, common.CatalogError, ValueError) as error:
            print(f"Refused skill: {error}", file=sys.stderr)
            return 1
        outcome = execute_save(library, plan)
        for line in outcome.lines:
            print(line.message, file=sys.stderr if line.level == "error" else sys.stdout)
        return outcome.code
    except common.UsageError as error:
        from stash_prompt import usage

        return usage.run(error, argv, _prompt)


if __name__ == "__main__":
    raise SystemExit(main())
