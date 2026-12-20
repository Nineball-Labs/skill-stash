#!/usr/bin/env python3
"""Manage presets: named selections of saved skills and settings files.

A preset references members by catalog name; the library stays the source of
truth. Preset definitions and their install records live together in
catalog.json. `preset install` copies each saved skill into a target directory
and each setting back to its recorded live path. Before writing anything it
checks that every member (and its saved content) resolved and every destination
was free or --force was given. If a write still fails partway through, what
already landed is recorded in the ledger and the command exits non-zero.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402
from stash_results import Line, Refusal  # noqa: E402


def find_preset(catalog: dict, name: str) -> dict | None:
    for item in catalog["presets"]:
        if item.get("name") == name:
            return item
    return None


def remove_entry(catalog: dict, entry: dict) -> None:
    """Remove a preset entry by identity (dict equality could match another)."""
    for index, item in enumerate(catalog["presets"]):
        if item is entry:
            del catalog["presets"][index]
            return


def member_records(catalog: dict) -> tuple[dict, dict]:
    """Name -> record maps for saved skills and saved settings."""
    skills = {item["name"]: item for item in catalog["skills"] if isinstance(item.get("name"), str)}
    assets = {item["name"]: item for item in catalog["assets"] if isinstance(item.get("name"), str)}
    return skills, assets


def describe(preset: dict) -> str:
    skills = preset.get("skills", [])
    settings = preset.get("settings", [])
    return (
        f"{preset['name']}: {len(skills)} skills ({', '.join(skills)}), "
        f"{len(settings)} settings ({', '.join(settings)})"
    )


def print_installs(installs: list) -> None:
    for install in installs:
        parts = []
        if install.get("skills_to"):
            parts.append(f"skills at {install['skills_to']}")
        if install.get("settings"):
            parts.append(f"settings at {', '.join(install['settings'])}")
        print(f"  installed: {', '.join(parts) if parts else 'nothing recorded'}")


def name_problem(name: str) -> str | None:
    """Why name cannot be a preset name (None when it can), as the CLI says it."""
    if not common.SAFE_NAME.fullmatch(name):
        return f"preset name must match [a-z0-9][a-z0-9._-]*: {name!r}"
    return None


def empty_problem(name: str) -> str:
    """The refusal for a preset operation with no members to work on."""
    return f"nothing to add to {name!r}; pass skills or --settings NAME"


EMPTY_PRESETS = "No presets yet. Create one with: stash-skill preset add NAME SKILL..."


def add_message(name: str, entry: dict, created: bool) -> str:
    """The line `preset add` prints on success, shared with the interactive flows."""
    verb = "Created" if created else "Updated"
    return f"{verb} preset {name}: {len(entry['skills'])} skills, {len(entry['settings'])} settings"


def remove_message(name: str, entry: dict, removed_whole: bool) -> str:
    """The line `preset remove` prints on success, shared with the interactive flows."""
    if removed_whole:
        return f"Removed preset {name} together with its install records"
    return (
        f"Removed from preset {name}: "
        f"{len(entry['skills'])} skills, {len(entry['settings'])} settings remain"
    )


def record_install(catalog: dict, name: str, skills_to: str | None, settings: list[str]) -> None:
    """Record an install: one entry per skills location, settings merged in."""
    entry = find_preset(catalog, name)
    if entry is None:
        entry = {"name": name, "skills": [], "settings": [], "installs": []}
        catalog["presets"].append(entry)
    installs = entry.setdefault("installs", [])

    if skills_to is not None:
        # A partial re-install must not duplicate a location on the ledger.
        existing = next(
            (item for item in installs if item.get("skills_to") == skills_to), None
        )
        if existing is not None:
            merged = list(existing.get("settings", []))
            merged.extend(setting for setting in settings if setting not in merged)
            existing["settings"] = merged
            return
        installs.append({"skills_to": skills_to, "settings": list(settings)})
        return

    # Settings-only installs have no skills destination to key on.
    key = tuple(settings)
    if not any(
        item.get("skills_to") is None and tuple(item.get("settings", [])) == key
        for item in installs
    ):
        installs.append({"settings": list(settings)})


def copy_skill(source: Path, staging: Path) -> None:
    """Copy a saved skill directory into a staging directory (exec bits kept)."""
    # os.walk is silent on a missing dir; an empty skill must never be installed.
    if not source.is_dir() or not (source / "SKILL.md").is_file():
        raise ValueError(f"saved skill is missing or incomplete: {source}")
    for current, dirnames, filenames in os.walk(source):
        here = Path(current)
        for dirname in dirnames:
            path = here / dirname
            if path.is_symlink():
                raise ValueError(f"symlink is not copied: {path.relative_to(source)}")
        for filename in filenames:
            path = here / filename
            relative = path.relative_to(source)
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"not a regular file: {relative}")
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
            target.chmod(0o700 if path.stat().st_mode & 0o111 else 0o600)


def remove_existing(path: Path) -> None:
    """Delete a destination that --force is replacing."""
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def add_members(catalog: dict, name: str, skills: list[str], settings: list[str]) -> tuple[dict, bool]:
    """Add members to a preset (creating it); returns (entry, created)."""
    skills = list(dict.fromkeys(skills))
    settings = list(dict.fromkeys(settings))
    skill_records, asset_records = member_records(catalog)
    missing_skill = [member for member in skills if member not in skill_records]
    missing_setting = [member for member in settings if member not in asset_records]
    if missing_skill or missing_setting:
        problems = [f"  skill: {member}" for member in missing_skill] + [
            f"  setting: {member}" for member in missing_setting
        ]
        raise Refusal("Refused", "members not yet saved in the library:\n" + "\n".join(problems))

    entry = find_preset(catalog, name)
    created = entry is None
    if created:
        entry = {"name": name, "skills": [], "settings": [], "installs": []}
        catalog["presets"].append(entry)
    entry["skills"] = list(dict.fromkeys(entry.get("skills", []) + skills))
    entry["settings"] = list(dict.fromkeys(entry.get("settings", []) + settings))
    return entry, created


def cmd_add(args: argparse.Namespace) -> int:
    problem = name_problem(args.name)
    if problem:
        print(f"Refused: {problem}", file=sys.stderr)
        return 1
    if not args.skills and not args.settings:
        print(f"Refused: {empty_problem(args.name)}", file=sys.stderr)
        return 1
    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    try:
        entry, created = add_members(catalog, args.name, args.skills, args.settings)
    except Refusal as refusal:
        print(refusal, file=sys.stderr)
        return 1
    try:
        common.write_catalog(library, catalog)
    except OSError as error:
        print(f"Refused: could not write catalog: {error}", file=sys.stderr)
        return 1
    print(add_message(args.name, entry, created))
    return 0


def remove_members(catalog: dict, name: str, skills: list[str], settings: list[str]) -> tuple[dict, bool]:
    """Drop members from a preset (or the whole preset); returns (entry, removed_whole)."""
    entry = find_preset(catalog, name)
    if entry is None:
        raise Refusal("Refused", f"no preset named {name!r}")
    drop_skills = list(skills)
    drop_settings = list(settings)
    if drop_skills or drop_settings:
        unknown = [
            f"  skill: {member}" for member in drop_skills if member not in entry.get("skills", [])
        ] + [
            f"  setting: {member}"
            for member in drop_settings
            if member not in entry.get("settings", [])
        ]
        if unknown:
            raise Refusal("Refused", "not a member of the preset: \n" + "\n".join(unknown))
        entry["skills"] = [m for m in entry.get("skills", []) if m not in drop_skills]
        entry["settings"] = [m for m in entry.get("settings", []) if m not in drop_settings]
    removed_whole = not (drop_skills or drop_settings) or (
        not entry.get("skills") and not entry.get("settings")
    )
    if removed_whole:
        remove_entry(catalog, entry)
    return entry, removed_whole


def cmd_remove(args: argparse.Namespace) -> int:
    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    try:
        entry, removed_whole = remove_members(
            catalog, args.name, args.skill or [], args.setting or []
        )
    except Refusal as refusal:
        print(refusal, file=sys.stderr)
        return 1
    try:
        common.write_catalog(library, catalog)
    except OSError as error:
        print(f"Refused: could not write catalog: {error}", file=sys.stderr)
        return 1
    print(remove_message(args.name, entry, removed_whole))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    if not catalog["presets"]:
        print(EMPTY_PRESETS)
        return 0
    for preset in sorted(catalog["presets"], key=lambda item: item["name"]):
        print(describe(preset))
        print_installs(preset.get("installs", []))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    entry = find_preset(catalog, args.name)
    if entry is None:
        print(f"Refused: no preset named {args.name!r}", file=sys.stderr)
        return 1
    print(describe(entry))
    print_installs(entry.get("installs", []))
    return 0


@dataclass
class InstallPlan:
    """A checked install: every member and destination resolved before writing."""

    target: Path
    skills: list[str]
    settings: list[str]
    setting_dests: dict[str, Path]
    skill_records: dict
    asset_records: dict
    force: bool
    preset: str | None = None


@dataclass
class InstallOutcome:
    """What an install did, and the lines the CLI prints for it."""

    code: int
    lines: list[Line] = field(default_factory=list)
    installed_skills: list[str] = field(default_factory=list)
    installed_settings: list[str] = field(default_factory=list)


def _blank_target(to: str | Path) -> bool:
    """Whether to is no destination at all (Path("") is the cwd, not a target)."""
    if isinstance(to, Path):
        return not to.parts
    return not str(to).strip()


def plan_install(
    library: Path,
    catalog: dict,
    members: list[tuple[str, str]],
    to: str | Path,
    force: bool = False,
    preset: str | None = None,
) -> InstallPlan:
    """Resolve members and destinations; Refusal with the CLI's exact wording on trouble."""
    skills = [name for kind, name in members if kind == "skill"]
    settings = [name for kind, name in members if kind == "setting"]

    # Resolve every member against the catalog before anything is written.
    skill_records, asset_records = member_records(catalog)
    missing = [f"skill: {name}" for name in skills if name not in skill_records] + [
        f"setting: {name}" for name in settings if name not in asset_records
    ]
    # Saved content may be deleted while the catalog still lists the member.
    for name in skills:
        if name not in skill_records:
            continue
        record = skill_records[name]
        path = record.get("path")
        source = library / path if isinstance(path, str) else None
        if source is None or not source.is_dir() or not (source / "SKILL.md").is_file():
            missing.append(f"skill content: {name}")
    for name in settings:
        if name not in asset_records:
            continue
        path = asset_records[name].get("path")
        source = library / path if isinstance(path, str) else None
        if source is None or not source.is_file():
            missing.append(f"setting content: {name}")
    if missing:
        subject = "preset references members" if preset is not None else "members"
        raise Refusal(
            "Refused",
            f"{subject} missing from the library:\n"
            + "\n".join(f"  {line}" for line in missing),
            code="missing-members",
        )

    if _blank_target(to):
        # Path("") is the cwd: never install into whatever directory happens
        # to be current because the destination was left blank.
        raise Refusal("Refused", "install target must not be empty", code="empty-target")
    target = Path(os.path.abspath(Path(to).expanduser()))
    if target.exists() and not target.is_dir():
        raise Refusal(
            "Refused", f"install target is not a directory: {target}", code="target-not-directory"
        )

    setting_dests = {
        name: common.expand_home(
            asset_records[name].get("install_to") or asset_records[name]["path"]
        )
        for name in settings
    }

    # lexists catches dangling symlinks. Without --force, only a settings file
    # from its own recorded path may refresh in place; everything else refuses.
    conflicts: list[str] = []
    for name in skills:
        if not force and os.path.lexists(target / name):
            conflicts.append(f"skill: {target / name}")
    for name, dest in setting_dests.items():
        if not force and os.path.lexists(dest):
            if dest.is_symlink() or not dest.is_file():
                conflicts.append(f"setting: {dest}")
            elif asset_records[name].get("source") != common.tilde(dest):
                conflicts.append(f"setting: {dest}")
    if conflicts:
        raise Refusal(
            "Refused",
            "destination already exists (use --force to replace):\n"
            + "\n".join(f"  {line}" for line in dict.fromkeys(conflicts)),
            code="destination-conflict",
        )
    return InstallPlan(
        target, skills, settings, setting_dests, skill_records, asset_records, force, preset
    )


def dry_run_lines(name: str, plan: InstallPlan) -> list[str]:
    """What `preset install --dry-run` reports: every destination, nothing written."""
    lines = [f"Would install preset {name!r} (nothing is written):"]
    if plan.skills:
        lines.append(f"  skills into {plan.target}:")
        for skill in plan.skills:
            marker = " (replaces existing)" if os.path.lexists(plan.target / skill) else ""
            lines.append(f"    {skill}{marker}")
    for setting, dest in plan.setting_dests.items():
        marker = " (replaces existing)" if os.path.lexists(dest) else ""
        lines.append(f"  setting {setting} -> {dest}{marker}")
    lines.append("  and record the install in the catalog")
    return lines


def execute_install(library: Path, catalog: dict, plan: InstallPlan) -> InstallOutcome:
    """Stage, copy and record the install; report the exact CLI lines."""
    target = plan.target
    # Stage all copies before any rename so a copy failure installs nothing.
    staged: list[tuple[str, Path]] = []
    try:
        if plan.skills:
            target.mkdir(parents=True, exist_ok=True)
        for name in plan.skills:
            source = library / plan.skill_records[name]["path"]
            box = Path(tempfile.mkdtemp(prefix=f".{name}-", dir=target))
            staged.append((name, box))
            copy_skill(source, box)
    except (ValueError, OSError) as error:
        for _, box in staged:
            shutil.rmtree(box, ignore_errors=True)
        return InstallOutcome(
            1, [Line("error", f"Refused: could not install skills into {target}: {error}")]
        )
    except BaseException:
        for _, box in staged:
            shutil.rmtree(box, ignore_errors=True)
        raise

    installed_skills: list[str] = []
    failure: Exception | None = None
    try:
        for name, box in staged:
            dest = target / name
            if os.path.lexists(dest):
                remove_existing(dest)
            os.rename(box, dest)
            installed_skills.append(name)
    except OSError as error:
        failure = error
    for _, box in staged:
        if box.exists():
            shutil.rmtree(box, ignore_errors=True)

    installed_settings: list[str] = []
    try:
        for name in plan.settings:
            dest = plan.setting_dests[name]
            if os.path.lexists(dest) and plan.force:
                remove_existing(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            common.write_private_file(
                dest, (library / plan.asset_records[name]["path"]).read_bytes()
            )
            installed_settings.append(common.tilde(dest))
    except OSError as error:
        if failure is None:
            failure = error

    lines: list[Line] = []
    # Record what landed, even on a partial failure.
    if plan.preset is not None and (installed_skills or installed_settings):
        record_install(
            catalog,
            plan.preset,
            common.tilde(target) if installed_skills else None,
            installed_settings,
        )
        try:
            common.write_catalog(library, catalog)
        except OSError as error:
            lines.append(Line("error", f"Error: could not update catalog: {error}"))

    if failure is not None:
        if installed_skills:
            lines.append(Line("ok", f"Installed {len(installed_skills)} skills into {target}"))
        lines.append(Line("error", f"Error: {failure}"))
        return InstallOutcome(1, lines, installed_skills, installed_settings)

    if plan.skills:
        lines.append(Line("ok", f"Installed {len(plan.skills)} skills into {target}"))
    if plan.settings:
        lines.append(
            Line("ok", f"Installed {len(plan.settings)} settings: {', '.join(installed_settings)}")
        )
    if plan.preset is not None:
        lines.append(Line("ok", f"Preset {plan.preset!r} recorded as installed"))
    lines.append(
        Line("ok", "Review saved files before sharing them; secret scanning is best-effort.")
    )
    return InstallOutcome(0, lines, installed_skills, installed_settings)


def cmd_install(args: argparse.Namespace) -> int:
    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    entry = find_preset(catalog, args.name)
    if entry is None:
        print(f"Refused: no preset named {args.name!r}", file=sys.stderr)
        return 1
    members = [("skill", name) for name in entry.get("skills", [])] + [
        ("setting", name) for name in entry.get("settings", [])
    ]
    try:
        plan = plan_install(library, catalog, members, args.to, args.force, preset=args.name)
    except Refusal as refusal:
        print(refusal, file=sys.stderr)
        return 1
    if args.dry_run:
        print("\n".join(dry_run_lines(args.name, plan)))
        return 0
    outcome = execute_install(library, catalog, plan)
    for line in outcome.lines:
        print(line.message, file=sys.stderr if line.level == "error" else sys.stdout)
    return outcome.code


def build_parser() -> argparse.ArgumentParser:
    parser = common.Parser(
        prog="stash-skill preset",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="create or extend a preset")
    add.add_argument("name", help="preset name to create or extend")
    add.add_argument("skills", nargs="*", metavar="SKILL", help="saved skill names to include")
    add.add_argument("--settings", action="append", default=[], metavar="NAME",
                      help="saved settings file to include (repeatable)")
    common.add_library_argument(add)

    remove = sub.add_parser("remove", help="drop members or the whole preset")
    remove.add_argument("name", help="preset name")
    remove.add_argument("--skill", action="append", default=[], metavar="NAME",
                        help="skill member to drop (repeatable)")
    remove.add_argument("--setting", action="append", default=[], metavar="NAME",
                        help="settings member to drop (repeatable)")
    common.add_library_argument(remove)

    list_parser = sub.add_parser("list", help="show presets and where they are installed")
    common.add_library_argument(list_parser)

    show = sub.add_parser("show", help="show one preset in detail")
    show.add_argument("name", help="preset name")
    common.add_library_argument(show)

    install = sub.add_parser("install", help="install a preset's skills and settings")
    install.add_argument("name", help="preset name to install")
    install.add_argument("--to", required=True, metavar="DIR",
                          help="directory to install skills into (e.g. ~/.claude/skills)")
    install.add_argument("--dry-run", action="store_true",
                          help="show what would be installed where, then stop")
    install.add_argument("--force", action="store_true",
                          help="replace whatever already exists at every destination")
    common.add_library_argument(install)

    return parser


def _command_parser() -> argparse.ArgumentParser:
    """The real top-level parser, permissively: it knows only the command.

    ``--library-dir`` belongs to each subcommand, not to ``preset`` itself, so
    it must stay unknown here: otherwise its value would be taken for the
    command and a valueless use would open a flow the CLI would have refused.
    """
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("command", nargs="?")
    return probe


def _probe_parser(command: str | None = None) -> argparse.ArgumentParser:
    """A permissive view of argv for one subcommand: only its own options.

    Anything another subcommand owns is an extra here, so a foreign option
    makes the CLI error stand instead of opening a flow that would ignore it.
    """
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("command", nargs="?")
    common.add_library_argument(probe)
    if command == "add":
        probe.add_argument("name", nargs="?")
        probe.add_argument("skills", nargs="*")
        probe.add_argument("--settings", action="append", default=[])
    elif command == "remove":
        probe.add_argument("name", nargs="?")
        probe.add_argument("--skill", action="append", default=[])
        probe.add_argument("--setting", action="append", default=[])
    elif command == "show":
        probe.add_argument("name", nargs="?")
    elif command == "install":
        probe.add_argument("name", nargs="?")
        probe.add_argument("--to")
        probe.add_argument("--dry-run", action="store_true")
        probe.add_argument("--force", action="store_true")
    return probe


def _prompt(prompt, argv):
    """Route a missing preset argument to its flow; None keeps the CLI error."""
    from stash_prompt import usage

    # First pass: which subcommand was named, seen the way the real top-level
    # parser sees it (its options are not known yet).
    first = usage.probe(_command_parser(), argv, allow_extras=True)
    if first is None:
        return None
    from stash_flows import presets as preset_flows

    def choose(ctx, probed):
        command = probed.command
        if command is None:
            return preset_flows.submenu_flow(prompt, ctx)
        if command == "add":
            if probed.settings:
                return None  # the create flow cannot honor them
            return preset_flows.add_flow(prompt, ctx)
        if command == "remove":
            if probed.skill or probed.setting:
                return None
            return preset_flows.remove_flow(prompt, ctx)
        if command == "show":
            return preset_flows.show_flow(prompt, ctx)
        if command == "install" and not probed.force:
            return preset_flows.install_flow(prompt, ctx, probed.name, probed.to, probed.dry_run)
        return None  # list, or an option the flow cannot honor

    # Second pass: the named subcommand's own option set, strictly. A command
    # that differs from the first pass means an option swallowed it (e.g.
    # `--library-dir show`): the original CLI error stands.
    return usage.route(
        prompt,
        argv,
        _probe_parser(first.command),
        choose,
        accept=lambda probed: probed.command == first.command,
    )


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except common.UsageError as error:
        from stash_prompt import usage

        return usage.run(error, argv, _prompt)
    os.umask(0o077)

    handlers = {
        "add": cmd_add,
        "remove": cmd_remove,
        "list": cmd_list,
        "show": cmd_show,
        "install": cmd_install,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
