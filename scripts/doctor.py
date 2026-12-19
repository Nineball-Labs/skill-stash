#!/usr/bin/env python3
"""Check the library and this installation for problems (read-only).

Reports, one line each:

  ok:     something that is fine
  info:   worth knowing, not a problem
  warn:   suspicious but usable (invalid JSON in a saved setting, loose
          permissions, a preset install that is gone, a dangling install link)
  error:  broken (missing saved files, a preset member that no longer exists,
          duplicate names, an unreadable catalog, a catalog path outside the
          library or pointing through a symlink)

Exit code is 1 when there is at least one error, 0 otherwise. Nothing is
changed; --json prints the same report as JSON for agents.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402

LEVELS = ("ok", "info", "warn", "error")


class Report:
    def __init__(self) -> None:
        self.lines: dict[str, list[str]] = {level: [] for level in LEVELS}
        # Parallel to lines: what each message is about, so callers can act on it.
        self.refs: dict[str, list[dict | None]] = {level: [] for level in LEVELS}

    def add(self, level: str, message: str, ref: dict | None = None) -> None:
        self.lines[level].append(message)
        self.refs[level].append(ref)

    def errors(self) -> int:
        return len(self.lines["error"])

    def warnings(self) -> int:
        return len(self.lines["warn"])

    def as_dict(self) -> dict:
        return {
            "ok": self.lines["ok"],
            "info": self.lines["info"],
            "warnings": self.lines["warn"],
            "errors": self.lines["error"],
        }

    def print(self) -> None:
        for level in LEVELS:
            for message in self.lines[level]:
                print(f"{level + ':':<7}{message}")
        print(f"{self.errors()} error(s), {self.warnings()} warning(s)")


def inside(path: Path, library: Path) -> bool:
    try:
        resolved, root = path.resolve(), library.resolve()
    except OSError:
        return False
    return resolved != root and resolved.is_relative_to(root)


def display(path: Path, library: Path) -> str:
    try:
        return str(path.relative_to(library))
    except ValueError:
        return str(path)


# ---- library checks -------------------------------------------------------


def check_skills(catalog: dict, library: Path, report: Report) -> None:
    healthy = 0
    for item in catalog["skills"]:
        name = item.get("name")
        raw = library / item["path"] if isinstance(item.get("path"), str) else None
        if not isinstance(name, str):
            report.add("error", "a skill catalog entry has no name", {"kind": "skill"})
            continue
        if raw is None:
            report.add("error", f"skill {name!r}: catalog entry has no path", {"kind": "skill", "name": name})
        elif raw.is_symlink():
            report.add("error", f"skill {name!r}: saved path is a symlink: {display(raw, library)}",
                       {"kind": "skill", "name": name})
        elif not inside(raw, library):
            report.add("error", f"skill {name!r}: saved path is outside the library: {raw}",
                       {"kind": "skill", "name": name})
        elif not raw.is_dir():
            report.add("error", f"skill {name!r}: saved files are missing: {display(raw, library)}",
                       {"kind": "skill", "name": name})
        elif not (raw / "SKILL.md").is_file():
            report.add("error", f"skill {name!r}: saved skill has no SKILL.md", {"kind": "skill", "name": name})
        else:
            healthy += 1
    if catalog["skills"]:
        report.add("ok", f"{healthy} of {len(catalog['skills'])} saved skill(s) are complete")


def check_settings(catalog: dict, library: Path, report: Report) -> None:
    healthy = 0
    for item in catalog["assets"]:
        name = item.get("name")
        raw = library / item["path"] if isinstance(item.get("path"), str) else None
        if not isinstance(name, str):
            report.add("error", "a settings catalog entry has no name", {"kind": "setting"})
            continue
        if raw is None:
            report.add("error", f"setting {name!r}: catalog entry has no path", {"kind": "setting", "name": name})
        elif raw.is_symlink():
            report.add("error", f"setting {name!r}: saved path is a symlink: {display(raw, library)}",
                       {"kind": "setting", "name": name})
        elif not inside(raw, library):
            report.add("error", f"setting {name!r}: saved path is outside the library: {raw}",
                       {"kind": "setting", "name": name})
        elif not raw.is_file():
            report.add("error", f"setting {name!r}: saved file is missing: {display(raw, library)}",
                       {"kind": "setting", "name": name})
        else:
            healthy += 1
            try:
                json.loads(raw.read_text())
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
                report.add("warn", f"setting {name!r}: saved file is not valid JSON",
                           {"kind": "setting", "name": name})
        if raw is not None and raw.is_file():
            mode = raw.stat().st_mode
            if mode & 0o077:
                report.add("warn", f"setting {name!r}: readable by group/others: {display(raw, library)}",
                           {"kind": "setting", "name": name})
    if catalog["assets"]:
        report.add("ok", f"{healthy} of {len(catalog['assets'])} saved setting(s) are present")


def check_names(catalog: dict, report: Report) -> None:
    names = {}
    for key, kind in (("skills", "skill"), ("assets", "setting")):
        found = [item["name"] for item in catalog[key] if isinstance(item.get("name"), str)]
        names[kind] = set(found)
        for duplicate in sorted({name for name in found if found.count(name) > 1}):
            report.add("error", f"duplicate {kind} name in the catalog: {duplicate!r}",
                           {"kind": kind, "name": duplicate})
    shared = sorted(names["skill"] & names["setting"])
    for name in shared:
        report.add("info", f"{name!r} is saved as both a skill and a setting; show/remove need --kind",
                       {"name": name})


def check_presets(catalog: dict, report: Report) -> None:
    skill_names = {item["name"] for item in catalog["skills"] if isinstance(item.get("name"), str)}
    asset_names = {item["name"] for item in catalog["assets"] if isinstance(item.get("name"), str)}
    for preset in catalog["presets"]:
        name = preset["name"]
        for member in preset.get("skills", []):
            if member not in skill_names:
                report.add("error", f"preset {name!r} references a missing skill: {member!r}",
                           {"preset": name, "kind": "skill", "name": member})
        for member in preset.get("settings", []):
            if member not in asset_names:
                report.add("error", f"preset {name!r} references a missing setting: {member!r}",
                           {"preset": name, "kind": "setting", "name": member})
        for install in preset.get("installs", []):
            skills_to = install.get("skills_to")
            if skills_to and not common.expand_home(skills_to).is_dir():
                report.add("warn", f"preset {name!r}: recorded install is gone: {skills_to}",
                               {"preset": name})
            for setting in install.get("settings", []):
                if not common.expand_home(setting).exists():
                    report.add("warn", f"preset {name!r}: installed setting is gone: {setting}",
                                   {"preset": name})
    if catalog["presets"]:
        report.add("ok", f"{len(catalog['presets'])} preset(s) checked")


def check_permissions(library: Path, report: Report) -> None:
    paths = [library / "catalog.json", library]
    config = library / "config"
    if config.is_dir():
        paths += sorted(config.iterdir())
    loose = []
    for path in paths:
        try:
            if path.stat().st_mode & 0o077:
                loose.append(str(path))
        except OSError:
            continue
    if loose:
        for path in loose:
            report.add("warn", f"readable by group/others: {path} (chmod 700/600 it)")
    else:
        report.add("ok", "library permissions are private")


def check_install(report: Report) -> None:
    installed = Path.home() / ".local" / "bin" / "stash-skill"
    if installed.is_symlink():
        target = installed.resolve()
        if target.exists():
            report.add("ok", f"installed: {installed} -> {target}")
        else:
            report.add("warn", f"installed link points at a missing launcher: {installed} -> {os.readlink(installed)}")
    elif installed.exists():
        report.add("info", f"{installed} is a file, not our symlink; `stash-skill update` may not find your checkout")
    else:
        report.add("info", "not installed on PATH; run ./install-stash-skill from the checkout")


def git(root: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def check_checkout(report: Report) -> None:
    root = Path(__file__).resolve().parents[1]
    if git(root, "rev-parse", "--is-inside-work-tree") != "true":
        report.add("info", f"{root} is not a git checkout; there is nothing to update")
        return
    branch = git(root, "symbolic-ref", "--short", "-q", "HEAD") or "(detached)"
    dirty = git(root, "status", "--porcelain", "--untracked-files=no")
    if dirty:
        report.add("info", f"checkout on {branch} has uncommitted changes")
    upstream = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if upstream:
        counts = git(root, "rev-list", "--left-right", "--count", f"HEAD...{upstream}")
        ahead, behind = (int(value) for value in counts.split()) if counts else (0, 0)
        if behind:
            report.add("info", f"{behind} commit(s) behind {upstream}; run 'stash-skill update'")
        elif ahead:
            report.add("info", f"{ahead} commit(s) ahead of {upstream} (not pushed yet)")
        else:
            report.add("ok", f"checkout is up to date with {upstream} (as of the last fetch)")


# ---- main -----------------------------------------------------------------


def build_report(library: Path) -> Report:
    """Every check, as the `doctor` command reports it."""
    report = Report()
    if not library.is_dir():
        report.add("ok", f"no library at {library} yet; nothing to check")
    else:
        try:
            catalog = common.load_catalog(library)
        except common.CatalogError as error:
            report.add("error", str(error))
        else:
            check_skills(catalog, library, report)
            check_settings(catalog, library, report)
            check_names(catalog, report)
            check_presets(catalog, report)
            check_permissions(library, report)
    check_install(report)
    check_checkout(report)
    return report


def run(args: argparse.Namespace) -> int:
    try:
        library = common.resolve_library_dir(args.library_dir)
    except ValueError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    report = build_report(library)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2, sort_keys=True))
    else:
        print(f"library: {library}")
        report.print()
    return 1 if report.errors() else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="stash-skill doctor",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    common.add_library_argument(parser)
    args = parser.parse_args()
    os.umask(0o077)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
