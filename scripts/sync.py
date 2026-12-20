#!/usr/bin/env python3
"""Save every installed skill into the library in one go.

Scans the usual skill locations under the current directory and the home
directory (plus any --search-dir), groups copies of the same skill by name,
keeps the newest SKILL.md, skips names the library already has, and saves the
rest through the same checks as `stash-skill <skill>` (credential scan,
symlink refusal, staging) after one confirmation.

  sync --dry-run   list what would be saved
  sync --yes       save without asking
  sync             save after one y/N question
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402

# The same locations save-skill looks a name up in, under the cwd and home.
SKILL_LOCATIONS = (
    ".agents/skills",
    ".claude/skills",
    ".opencode/skills",
    ".config/opencode/skills",
    "skills",
)
SAVE_SCRIPT = Path(__file__).resolve().with_name("save-skill.py")


def search_roots(search_dirs: list[str]) -> list[Path]:
    """Existing skill roots, in order, without duplicates."""
    roots: list[Path] = []
    for base in (Path.cwd(), Path.home()):
        for location in SKILL_LOCATIONS:
            candidate = base / location
            if candidate.is_dir():
                roots.append(candidate.resolve())
    for value in search_dirs:
        candidate = Path(value).expanduser()
        if not candidate.is_dir():
            raise ValueError(f"not a directory: {value}")
        roots.append(candidate.resolve())
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def installed_skills(roots: list[Path], library: Path) -> dict[str, list[tuple[float, Path]]]:
    """Skill name -> every installed copy as (SKILL.md mtime, resolved path)."""
    found: dict[str, list[tuple[float, Path]]] = {}
    library_root = library.resolve()
    for root in roots:
        try:
            entries = sorted(root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_dir() or not (entry / "SKILL.md").is_file():
                continue
            try:
                resolved = entry.resolve()
                mtime = (resolved / "SKILL.md").stat().st_mtime
            except OSError:
                continue
            if resolved == library_root or library_root in resolved.parents:
                continue  # never save the library into itself
            name = common.sanitize_name(entry.name)
            if not name or not common.SAFE_NAME.fullmatch(name):
                continue
            found.setdefault(name, []).append((mtime, resolved))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="stash-skill sync",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--search-dir", action="append", default=[], metavar="DIR",
                        help="extra directory that contains skill folders (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="list what would be saved")
    parser.add_argument("--yes", action="store_true", help="save without asking")
    common.add_library_argument(parser)
    args = parser.parse_args()
    os.umask(0o077)

    try:
        library = common.resolve_library_dir(args.library_dir)
        roots = search_roots(args.search_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1

    found = installed_skills(roots, library)
    if not found:
        print("No installed skills found in: " + (", ".join(str(r) for r in roots) or "(no skill directories)"))
        return 0

    saved = {item["name"] for item in catalog["skills"] if isinstance(item.get("name"), str)}
    already = sorted(name for name in found if name in saved)
    chosen = {
        name: max(copies)
        for name, copies in sorted(found.items())
        if name not in saved
    }

    if already:
        print("Already saved (skipped): " + ", ".join(already))
    if not chosen:
        print("Nothing new to save.")
        return 0

    print(f"{'Would save' if args.dry_run else 'To save'} {len(chosen)} skill(s):")
    for name, (_, path) in chosen.items():
        copies = len(found[name])
        extra = f" (newest of {copies} copies)" if copies > 1 else ""
        print(f"  {name:<20} {common.tilde(path)}{extra}")
    if args.dry_run:
        return 0
    if not args.yes:
        answer = input(f"Save these {len(chosen)} skills? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing saved.")
            return 0

    failures: list[tuple[str, str]] = []
    for name, (_, path) in chosen.items():
        done = subprocess.run(
            [sys.executable, str(SAVE_SCRIPT), str(path),
             "--library-dir", str(library), "--install-to", str(path)],
            capture_output=True, text=True,
        )
        if done.returncode != 0:
            detail = (done.stderr or done.stdout).strip().splitlines()
            failures.append((name, detail[-1] if detail else f"exit code {done.returncode}"))
    saved_count = len(chosen) - len(failures)
    if saved_count:
        print(f"Saved {saved_count} skill(s) into {common.tilde(library)}.")
    for name, reason in failures:
        print(f"Failed: {name}: {reason}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
