#!/usr/bin/env python3
"""Set up agent roles for a project: profile first, then a model per role.

`stash-skill setup DIR` asks for the project profile (detected values are
offered as defaults), then for the model each role runs on, then writes:

  .agents/setup.json                 the profile and each role's model
  .agents/routing.md                 routing rules and the role table
  .opencode/agents/<role>.md         one agent per role, on its model
  .opencode/commands/agent-setup.md  /agent-setup, to adjust this later
  .opencode/opencode.json            routing.md added to instructions (merged)
  CLAUDE.md                          @.agents/routing.md import (merged)

Templates ship with the tool; a file at the same relative path under
<library>/templates/ replaces the built-in one. Every destination is checked
before anything is written. --models changes only the model choices: the role
table in routing.md and each agent's `model:` line, keeping your other edits.
--roles-only adds agent files for roles in roles.json that an existing setup
lacks (asking one model question per new role) and extends the role table,
leaving the existing roles and their agents untouched. --save NAME stores the
profile and models in <library>/setups/NAME.json (with a catalog entry), and
--from NAME starts from a stored one, re-rendering the files from the current
templates.

With --global there is no project directory: the same files are generated in
<config>/opencode/agent-setup (the XDG config directory, usually
~/.config) and then installed for every project: agents in
<config>/opencode/agents/, the command in commands/, routing.md next to
opencode.json, and an instructions entry merged into opencode.json (all other
settings are kept; default_agent becomes orchestrator only when it is unset).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402

BUILTIN_TEMPLATES = Path(__file__).resolve().parents[1] / "templates"
SETUP_FILE = Path(".agents/setup.json")
ROUTING_FILE = Path(".agents/routing.md")
AGENTS_DIR = Path(".opencode/agents")
COMMAND_FILE = Path(".opencode/commands/agent-setup.md")
OPENCODE_CONFIG = Path(".opencode/opencode.json")
CLAUDE_FILE = Path("CLAUDE.md")
ROUTING_REFERENCE = ".agents/routing.md"
CLAUDE_IMPORT = "@.agents/routing.md"
TABLE_START = "<!-- roles:start -->"
TABLE_END = "<!-- roles:end -->"
SETUP_VERSION = 1

PROFILE_FIELDS = (
    ("project_name", "Project name"),
    ("rules_file", "Project rules file"),
    ("main_branch", "Main branch"),
    ("branch_convention", "Branch naming"),
    ("commit_convention", "Commit messages"),
    ("check_commands", "Checks to run (tests, lint, build)"),
    ("safety_rules", "Safety rules, or where they are written"),
)
PROFILE_KEYS = [key for key, _ in PROFILE_FIELDS]

# provider/model with an optional #variant; nothing that could break YAML.
MODEL_PATTERN = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._:@+-]*/[A-Za-z0-9._:/@+-]+(?:#[A-Za-z0-9._-]+)?"
)
PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
MODEL_LINE = re.compile(r"^model:[^\n]*$", re.MULTILINE)
CONVENTIONAL = re.compile(r"^[a-z]+(?:\([^)]*\))?!?: \S")

# Git subcommands that change repository state; every role but the Git worker
# is denied them (as `git X ...` and `git <option> X ...`).
GIT_WRITE_COMMANDS = (
    "add", "commit", "stash", "reset", "revert", "clean", "checkout", "switch",
    "restore", "rm", "mv", "rebase", "merge", "cherry-pick", "am", "apply",
    "pull", "push", "update-index", "update-ref", "read-tree", "checkout-index",
    "worktree",
)

DEFAULT_BRANCH_CONVENTION = (
    "`<type>/<short-kebab-description>`, where type is feat, fix, chore, docs, "
    "refactor or test"
)
DEFAULT_COMMIT_CONVENTION = (
    "Conventional Commits: `type(scope): summary` in the imperative mood"
)
DEFAULT_SAFETY_RULES = (
    "None recorded. Ask the user before any command that deletes data, touches "
    "a shared or production system, or cannot be undone."
)


class SetupError(ValueError):
    """A problem that stops setup before anything is written."""


class Aborted(Exception):
    """The user stopped setup, or interactive input ran out."""


# ---- templates ------------------------------------------------------------


def template_text(library: Path, relative: str) -> str:
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts:
        raise SetupError(f"template path must stay inside templates/: {relative}")
    for base in (library / "templates", BUILTIN_TEMPLATES):
        path = base / rel
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as error:
                raise SetupError(f"unreadable template {path}: {error}") from error
    raise SetupError(f"template not found: {relative}")


def load_roles(library: Path) -> list[dict]:
    try:
        data = json.loads(template_text(library, "roles.json"))
    except json.JSONDecodeError as error:
        raise SetupError(f"invalid roles.json template: {error}") from error
    roles = data.get("roles") if isinstance(data, dict) else None
    if not isinstance(roles, list) or not roles:
        raise SetupError("roles.json template has no roles list")
    seen: set[str] = set()
    for role in roles:
        if not isinstance(role, dict) or not all(
            isinstance(role.get(key), str) and role.get(key)
            for key in ("id", "title", "template", "purpose")
        ):
            raise SetupError("each role in roles.json needs id, title, template and purpose")
        if not common.SAFE_NAME.fullmatch(role["id"]) or role["id"] in seen:
            raise SetupError(f"invalid or duplicate role id in roles.json: {role['id']!r}")
        seen.add(role["id"])
    return roles


def render(text: str, values: dict[str, str], source: str) -> str:
    unknown = sorted({name for name in PLACEHOLDER.findall(text) if name not in values})
    if unknown:
        names = ", ".join("{{" + name + "}}" for name in unknown)
        raise SetupError(f"template {source} uses unknown placeholders: {names}")
    # One pass, so a value that itself contains {{...}} is left alone.
    return PLACEHOLDER.sub(lambda match: values[match.group(1)], text)


def git_read_only_permissions() -> str:
    resources = []
    for command in GIT_WRITE_COMMANDS:
        resources += [f"*git {command} *", f"*git * {command} *"]
    resources += ["*git -c *", "*--config-env*", "*alias.*"]
    lines = []
    for resource in resources:
        lines += ["  - action: shell", f'    resource: "{resource}"', "    effect: deny"]
    return "\n".join(lines)


def role_table(roles: list[dict], models: dict[str, str]) -> str:
    rows = [TABLE_START, "| Role | Agent | Model | Purpose |", "|---|---|---|---|"]
    for role in roles:
        purpose = role["purpose"].replace("|", "\\|")
        rows.append(f"| {role['title']} | `{role['id']}` | `{models[role['id']]}` | {purpose} |")
    rows.append(TABLE_END)
    return "\n".join(rows)


def base_values(profile: dict[str, str], roles: list[dict], models: dict[str, str],
                extra: dict[str, str] | None = None) -> dict[str, str]:
    values = {key.upper(): value for key, value in profile.items()}
    values["ROLE_TABLE"] = role_table(roles, models)
    values["GIT_READ_ONLY_PERMISSIONS"] = git_read_only_permissions()
    values["ROUTING_INTRO"] = (
        "Read by OpenCode (listed in `.opencode/opencode.json` → `instructions`) and by "
        "Claude Code\n(imported from `CLAUDE.md`). The project rules in "
        f"`{profile.get('rules_file', 'AGENTS.md')}` and the safety rules below take "
        "precedence over everything\nhere."
    )
    values.update(extra or {})
    return values


def role_values(role: dict, models: dict[str, str]) -> dict[str, str]:
    return {
        "ROLE_ID": role["id"],
        "ROLE_TITLE": role["title"],
        "ROLE_PURPOSE": role["purpose"],
        "ROLE_MODEL": models[role["id"]],
    }


# ---- detection ------------------------------------------------------------


def git_output(target: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(target), *args],
            capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def detect_main_branch(target: Path) -> str:
    head = git_output(target, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if head and "/" in head:
        return head.split("/", 1)[1]
    for name in ("main", "master", "trunk", "develop"):
        if git_output(target, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}") is not None:
            return name
    return "main"


def detect_branch_convention(target: Path) -> str:
    names: list[str] = []
    for ref, strip in (("refs/heads", 2), ("refs/remotes", 3)):
        out = git_output(target, "for-each-ref", f"--format=%(refname:lstrip={strip})", ref)
        names += (out or "").splitlines()
    prefixes = sorted({name.split("/", 1)[0] for name in names if "/" in name})
    if prefixes:
        used = ", ".join(f"{prefix}/" for prefix in prefixes)
        return f"`<type>/<short-kebab-description>`, using the prefixes already in this repository ({used})"
    return DEFAULT_BRANCH_CONVENTION


def detect_commit_convention(target: Path) -> str:
    subjects = (git_output(target, "log", "-n", "30", "--format=%s") or "").splitlines()
    if subjects and sum(bool(CONVENTIONAL.match(s)) for s in subjects) * 2 >= len(subjects):
        return DEFAULT_COMMIT_CONVENTION + ", matching this repository's history"
    return DEFAULT_COMMIT_CONVENTION


def detect_check_commands(target: Path) -> str:
    commands: list[str] = []
    package = target / "package.json"
    if package.is_file():
        try:
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts", {})
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, AttributeError):
            scripts = {}
        runner = "npm"
        for lockfile, name in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
                               ("bun.lock", "bun"), ("bun.lockb", "bun")):
            if (target / lockfile).exists():
                runner = name
                break
        if isinstance(scripts, dict):
            commands += [f"{runner} run {name}" for name in ("test", "lint", "typecheck", "check", "build")
                         if name in scripts]
    for makefile in ("Makefile", "makefile", "GNUmakefile"):
        path = target / makefile
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            commands += [f"make {name}" for name in ("test", "check", "lint")
                         if re.search(rf"^{name}:", text, re.MULTILINE)]
            break
    if (target / "Cargo.toml").is_file():
        commands.append("cargo test")
    if (target / "go.mod").is_file():
        commands.append("go test ./...")
    pyproject = target / "pyproject.toml"
    if pyproject.is_file() and "pytest" in pyproject.read_text(encoding="utf-8", errors="replace"):
        commands.append("pytest")
    elif (target / "tests").is_dir() and any((target / "tests").glob("test_*.py")):
        commands.append("python3 -m unittest discover -s tests")
    if not commands:
        return "None detected; ask the user which checks to run"
    return ", ".join(f"`{command}`" for command in dict.fromkeys(commands))


def detect_profile(target: Path) -> dict[str, str]:
    rules = next((name for name in ("AGENTS.md", "CLAUDE.md") if (target / name).is_file()), "AGENTS.md")
    return {
        "project_name": target.name,
        "rules_file": rules,
        "main_branch": detect_main_branch(target),
        "branch_convention": detect_branch_convention(target),
        "commit_convention": detect_commit_convention(target),
        "check_commands": detect_check_commands(target),
        "safety_rules": DEFAULT_SAFETY_RULES,
    }


# ---- existing setup and arguments -----------------------------------------


def validate_setup(data: object, where: str) -> dict:
    if not (
        isinstance(data, dict)
        and isinstance(data.get("profile"), dict)
        and isinstance(data.get("roles"), dict)
        and all(isinstance(v, str) for v in data["profile"].values())
        and all(isinstance(v, str) for v in data["roles"].values())
    ):
        raise SetupError(f"invalid {where}: expected profile and roles objects of strings")
    return data


def load_setup(target: Path) -> dict | None:
    path = target / SETUP_FILE
    if not os.path.lexists(path):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SetupError(f"invalid {SETUP_FILE}: {error}") from error
    return validate_setup(data, str(SETUP_FILE))


def saved_setup_path(library: Path, name: str) -> Path:
    if not common.SAFE_NAME.fullmatch(name):
        raise SetupError(f"setup name must match [a-z0-9][a-z0-9._-]*: {name!r}")
    return library / "setups" / f"{name}.json"


def load_saved_setup(library: Path, name: str) -> dict:
    path = saved_setup_path(library, name)
    if not path.is_file():
        saved = sorted(p.stem for p in (library / "setups").glob("*.json")) if (library / "setups").is_dir() else []
        hint = f"; saved setups: {', '.join(saved)}" if saved else ""
        raise SetupError(f"no saved setup named {name!r}{hint}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SetupError(f"invalid saved setup {path}: {error}") from error
    return validate_setup(data, str(path))


def save_setup(library: Path, name: str, document: dict, force: bool) -> Path:
    path = saved_setup_path(library, name)
    if path.exists() and not force:
        raise SetupError(f"a saved setup named {name!r} already exists (--force overwrites it)")
    try:
        common.write_private_file(path, (json.dumps(document, indent=2) + "\n").encode("utf-8"))
        catalog = common.load_catalog(library)
        setups = catalog.setdefault("setups", [])
        if not isinstance(setups, list):
            raise common.CatalogError("catalog 'setups' is not a list")
        setups[:] = [item for item in setups if not (isinstance(item, dict) and item.get("name") == name)]
        setups.append({"name": name, "path": str(path.relative_to(library))})
        common.write_catalog(library, catalog)
    except (OSError, common.CatalogError) as error:
        raise SetupError(f"could not save the setup: {error}") from error
    return path


def parse_pairs(items: list[str], flag: str, allowed: list[str]) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep:
            raise SetupError(f"{flag} expects KEY=VALUE: {item!r}")
        if key not in allowed:
            raise SetupError(f"{flag}: unknown name {key!r}; choose from {', '.join(allowed)}")
        pairs[key] = value.strip()
    return pairs


def check_values(profile: dict[str, str], models: dict[str, str]) -> None:
    for key in PROFILE_KEYS:
        value = profile.get(key, "")
        if not value.strip() or "\n" in value or "\r" in value:
            raise SetupError(f"profile value {key!r} must be one non-empty line")
    for role, model in models.items():
        if not MODEL_PATTERN.fullmatch(model):
            raise SetupError(f"invalid model for {role}: {model!r} (expected provider/model[#variant])")


# ---- interactive steps ----------------------------------------------------


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        print()
        raise Aborted(
            "input ended before setup finished; nothing was written "
            "(for non-interactive use pass --yes with --set and --model)"
        ) from None


def ask_profile(profile: dict[str, str], fixed: set[str]) -> None:
    print("Step 1 of 3: project profile. Press Enter to keep the value in brackets.")
    for key, label in PROFILE_FIELDS:
        if key in fixed:
            continue
        answer = ask(f"  {label} [{profile[key]}]: ").strip()
        if answer:
            profile[key] = answer
    print()


def list_models() -> list[str] | None:
    if shutil.which("opencode") is None:
        return None
    try:
        done = subprocess.run(["opencode", "models"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [line.strip() for line in done.stdout.splitlines() if "/" in line.strip()]


def ask_models(roles: list[dict], models: dict[str, str], fixed: set[str]) -> None:
    print("Step 2 of 3: a model for each role.")
    available = list_models()
    if available is None:
        print("  (`opencode models` is not available; type model names yourself.)")
    else:
        print(f"  {len(available)} models from `opencode models`. Type ?TEXT to search them.")
    print("  Enter provider/model (add #variant if you use one), a number from the")
    print("  last search, or press Enter to keep the value in brackets.")
    last: list[str] = []
    for role in roles:
        if role["id"] in fixed:
            continue
        print(f"\n  {role['title']}: {role['purpose']}")
        while True:
            current = models.get(role["id"], "")
            answer = ask(f"    model [{current or 'not set'}]: ").strip()
            if not answer:
                if current:
                    break
                print("    Choose a model for this role.")
                continue
            if answer.startswith("?"):
                if available is None:
                    print("    No model list to search.")
                    continue
                words = answer[1:].lower().split()
                last = [m for m in available if all(word in m.lower() for word in words)][:40]
                for index, model in enumerate(last, 1):
                    print(f"    {index:>3}. {model}")
                if not last:
                    print("    No match.")
                continue
            if answer.isdigit():
                index = int(answer)
                if not 1 <= index <= len(last):
                    print("    No such number in the last search.")
                    continue
                answer = last[index - 1]
            if not MODEL_PATTERN.fullmatch(answer):
                print("    Expected provider/model[#variant] without spaces.")
                continue
            if available is not None and answer.split("#", 1)[0] not in available:
                if ask("    Not listed by `opencode models`. Use it anyway? [y/N] ").strip().lower() != "y":
                    continue
            models[role["id"]] = answer
            break
    print()


# ---- planning the writes --------------------------------------------------


def read_text(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def setup_record(profile: dict[str, str], roles: list[dict], models: dict[str, str]) -> dict:
    return {
        "version": SETUP_VERSION,
        "profile": {key: profile[key] for key in PROFILE_KEYS},
        "roles": {role["id"]: models[role["id"]] for role in roles},
    }


def setup_document(profile: dict[str, str], roles: list[dict], models: dict[str, str]) -> str:
    return json.dumps(setup_record(profile, roles, models), indent=2) + "\n"


def render_agent(library: Path, role: dict, values: dict[str, str], models: dict[str, str]) -> str:
    return render(
        template_text(library, role["template"]),
        values | role_values(role, models),
        role["template"],
    )


def plan_opencode_config(target: Path, notes: list[str]) -> str | None:
    path = target / OPENCODE_CONFIG
    if os.path.lexists(target / ".opencode" / "opencode.jsonc"):
        notes.append(f"add {ROUTING_REFERENCE!r} to instructions in .opencode/opencode.jsonc yourself")
        return None
    if os.path.lexists(path):
        text = read_text(path)
        try:
            config = json.loads(text) if text is not None else None
        except json.JSONDecodeError:
            config = None
        if not isinstance(config, dict):
            notes.append(f"{OPENCODE_CONFIG} is not plain JSON; add {ROUTING_REFERENCE!r} to its instructions yourself")
            return None
    else:
        config = {"$schema": "https://opencode.ai/config.json"}
    instructions = config.setdefault("instructions", [])
    if not isinstance(instructions, list):
        notes.append(f"{OPENCODE_CONFIG} instructions is not a list; add {ROUTING_REFERENCE!r} yourself")
        return None
    if ROUTING_REFERENCE not in instructions:
        instructions.append(ROUTING_REFERENCE)
    if "default_agent" not in config:
        config["default_agent"] = "orchestrator"
    elif config["default_agent"] != "orchestrator":
        notes.append(
            f"{OPENCODE_CONFIG} keeps default_agent {config['default_agent']!r}; "
            "set it to \"orchestrator\" to start threads as the Orchestrator"
        )
    return json.dumps(config, indent=2) + "\n"


def plan_claude_import(target: Path, notes: list[str]) -> str | None:
    path = target / CLAUDE_FILE
    if not os.path.lexists(path):
        return CLAUDE_IMPORT + "\n"
    text = read_text(path)
    if text is None:
        notes.append(f"{CLAUDE_FILE} is not a readable file; add the line {CLAUDE_IMPORT} yourself")
        return None
    if any(line.strip() == CLAUDE_IMPORT for line in text.splitlines()):
        return None
    if text and not text.endswith("\n"):
        text += "\n"
    return text + ("\n" if text else "") + CLAUDE_IMPORT + "\n"


def plan_full(target: Path, library: Path, roles: list[dict], profile: dict[str, str],
              models: dict[str, str], notes: list[str], force: bool = False,
              no_claude: bool = False, extra: dict[str, str] | None = None,
              with_project_config: bool = True) -> dict[Path, str]:
    values = base_values(profile, roles, models, extra)
    generated: dict[Path, str] = {
        SETUP_FILE: setup_document(profile, roles, models),
        ROUTING_FILE: render(template_text(library, "routing.md"), values, "routing.md"),
        COMMAND_FILE: render(template_text(library, "commands/agent-setup.md"), values,
                             "commands/agent-setup.md"),
    }
    for role in roles:
        generated[AGENTS_DIR / f"{role['id']}.md"] = render_agent(library, role, values, models)

    conflicts = []
    for relative, text in generated.items():
        path = target / relative
        if not os.path.lexists(path):
            continue
        if not path.is_symlink() and path.is_dir():
            raise SetupError(f"a directory is in the way: {relative}")
        if read_text(path) != text:
            conflicts.append(str(relative))
    if conflicts and not force:
        raise SetupError(
            "these files already exist and differ (use --force to replace them, "
            "or --models to change only models):\n" + "\n".join(f"  {c}" for c in conflicts)
        )

    if with_project_config:
        merged = {OPENCODE_CONFIG: plan_opencode_config(target, notes)}
        if not no_claude:
            merged[CLAUDE_FILE] = plan_claude_import(target, notes)
        generated.update({relative: text for relative, text in merged.items() if text is not None})
    return generated


def plan_roles_only(target: Path, library: Path, roles: list[dict], profile: dict[str, str],
                    models: dict[str, str], extra: dict[str, str] | None = None) -> dict[Path, str]:
    """Install agents for roles the project lacks; leave existing agents as they are."""
    values = base_values(profile, roles, models, extra)
    planned: dict[Path, str] = {SETUP_FILE: setup_document(profile, roles, models)}
    for role in roles:
        relative = AGENTS_DIR / f"{role['id']}.md"
        if not os.path.lexists(target / relative):
            planned[relative] = render_agent(library, role, values, models)
    routing = target / ROUTING_FILE
    text = read_text(routing) if os.path.lexists(routing) else None
    if text is None:
        planned[ROUTING_FILE] = render(template_text(library, "routing.md"), values, "routing.md")
        return planned
    start, end = text.find(TABLE_START), text.find(TABLE_END)
    if start < 0 or end < start:
        raise SetupError(
            f"{ROUTING_FILE} has no role table markers ({TABLE_START} ... {TABLE_END}); "
            "restore them or rerun the full setup with --force"
        )
    planned[ROUTING_FILE] = text[:start] + values["ROLE_TABLE"] + text[end + len(TABLE_END):]
    return planned


def plan_models(target: Path, library: Path, roles: list[dict], profile: dict[str, str],
                models: dict[str, str], extra: dict[str, str] | None = None) -> dict[Path, str]:
    values = base_values(profile, roles, models, extra)
    planned: dict[Path, str] = {SETUP_FILE: setup_document(profile, roles, models)}

    routing = target / ROUTING_FILE
    if not os.path.lexists(routing):
        planned[ROUTING_FILE] = render(template_text(library, "routing.md"), values, "routing.md")
    else:
        text = read_text(routing)
        if text is None:
            raise SetupError(f"cannot read {ROUTING_FILE}")
        start, end = text.find(TABLE_START), text.find(TABLE_END)
        if start < 0 or end < start:
            raise SetupError(
                f"{ROUTING_FILE} has no role table markers ({TABLE_START} ... {TABLE_END}); "
                "restore them or rerun the full setup with --force"
            )
        planned[ROUTING_FILE] = text[:start] + values["ROLE_TABLE"] + text[end + len(TABLE_END):]

    for role in roles:
        relative = AGENTS_DIR / f"{role['id']}.md"
        path = target / relative
        if not os.path.lexists(path):
            planned[relative] = render_agent(library, role, values, models)
            continue
        text = read_text(path)
        if text is None or not text.startswith("---\n"):
            raise SetupError(f"{relative} has no frontmatter to update")
        end = text.find("\n---", 4)
        if end < 0:
            raise SetupError(f"{relative} has unterminated frontmatter")
        front, count = MODEL_LINE.subn(f"model: {models[role['id']]}", text[:end])
        if count != 1:
            raise SetupError(f"{relative} needs exactly one model: line in its frontmatter")
        planned[relative] = front + text[end:]
    return planned


# ---- global install -------------------------------------------------------


def config_home() -> Path:
    """The OpenCode config directory: ${XDG_CONFIG_HOME:-~/.config}/opencode."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    root = Path(base) if base and os.path.isabs(base) else Path.home() / ".config"
    return root / "opencode"


def global_profile() -> dict[str, str]:
    """Neutral profile values: the routing is read from inside any project."""
    return {
        "project_name": "this project",
        "rules_file": "AGENTS.md",
        "main_branch": "the repository's default branch",
        "branch_convention": DEFAULT_BRANCH_CONVENTION,
        "commit_convention": DEFAULT_COMMIT_CONVENTION,
        "check_commands": "the project's own checks, as its rule file defines",
        "safety_rules": DEFAULT_SAFETY_RULES,
    }


def global_intro(global_dir: Path) -> str:
    return (
        f"Installed globally: read by OpenCode (listed in `{common.tilde(global_dir / 'opencode.json')}` "
        f"→ `instructions`), with the agents in `{common.tilde(global_dir / 'agents')}/`. "
        "A project's own rules (`AGENTS.md`) and more specific routing take precedence over this file."
    )


def plan_global_config(path: Path, global_dir: Path, notes: list[str]) -> str | None:
    """The global opencode.json with the routing instruction merged in, or None."""
    if not path.exists() and (global_dir / "opencode.jsonc").exists():
        notes.append("add the routing file to instructions in opencode.jsonc yourself")
        return None
    if path.exists():
        text = read_text(path)
        try:
            config = json.loads(text) if text is not None else None
        except json.JSONDecodeError:
            config = None
        if not isinstance(config, dict):
            notes.append(f"{path} is not plain JSON; add the routing file to its instructions yourself")
            return None
    else:
        config = {"$schema": "https://opencode.ai/config.json"}
    instructions = config.setdefault("instructions", [])
    if not isinstance(instructions, list):
        notes.append(f"{path} instructions is not a list; add the routing file yourself")
        return None
    changed = False
    reference = common.tilde(global_dir / "routing.md")
    if reference not in instructions:
        instructions.append(reference)
        changed = True
    if "default_agent" not in config:
        config["default_agent"] = "orchestrator"
        changed = True
    elif config["default_agent"] != "orchestrator":
        notes.append(
            f"default_agent stays {config['default_agent']!r}; set it to \"orchestrator\" "
            "to start sessions as the Orchestrator"
        )
    return json.dumps(config, indent=2) + "\n" if changed else None


def install_global(global_dir: Path, state: Path, roles: list[dict], notes: list[str]) -> int:
    """Copy the generated agents, command and routing into the global config."""
    installs = {
        global_dir / "agents" / f"{role['id']}.md": state / AGENTS_DIR / f"{role['id']}.md"
        for role in roles
    }
    installs[global_dir / "commands" / "agent-setup.md"] = state / COMMAND_FILE
    installs[global_dir / "routing.md"] = state / ROUTING_FILE
    written: list[Path] = []
    failure: OSError | None = None
    for destination, source in installs.items():
        data = source.read_bytes()
        if read_text(destination) == data.decode("utf-8"):
            continue
        try:
            common.write_private_file(destination, data, 0o644)
        except OSError as error:
            failure = error
            break
        written.append(destination)
    config_path = global_dir / "opencode.json"
    known_notes = len(notes)
    config_text = plan_global_config(config_path, global_dir, notes)
    for note in notes[known_notes:]:
        print(f"Note: {note}")
    if config_text is not None:
        try:
            common.write_private_file(config_path, config_text.encode("utf-8"), 0o644)
        except OSError as error:
            failure = failure or error
        else:
            written.append(config_path)
    for path in written:
        print(f"Installed {common.tilde(path)}")
    if failure is not None:
        print(f"Error: {failure}", file=sys.stderr)
        return 1
    if not written:
        print("Global config already has these agents, command, routing and instructions.")
    print("OpenCode reloads config automatically; use /reload to apply it now.")
    return 0


# ---- main -----------------------------------------------------------------


def build_plan(target: Path, library: Path, roles: list[dict], profile: dict[str, str],
               models: dict[str, str], models_only: bool, force: bool,
               no_claude: bool, roles_only: bool = False,
               extra: dict[str, str] | None = None,
               with_project_config: bool = True) -> tuple[dict[Path, str], list[str]]:
    """The files to write and the notes to print, without writing anything."""
    notes: list[str] = []
    if roles_only:
        planned = plan_roles_only(target, library, roles, profile, models, extra)
    elif models_only:
        planned = plan_models(target, library, roles, profile, models, extra)
    else:
        planned = plan_full(target, library, roles, profile, models, notes, force, no_claude,
                            extra, with_project_config)
    return planned, notes


def write_plan(target: Path, changes: dict[Path, str]) -> tuple[list[Path], OSError | None]:
    """Write the changed files; returns what was written and the error that stopped it."""
    written: list[Path] = []
    try:
        for relative, text in changes.items():
            path = target / relative
            if path.is_symlink():
                path.unlink()
            common.write_private_file(path, text.encode("utf-8"), 0o644)
            written.append(relative)
    except OSError as error:
        return written, error
    return written, None


def run(args: argparse.Namespace) -> int:
    try:
        library = common.resolve_library_dir(args.library_dir)
    except ValueError as error:
        raise SetupError(str(error)) from error
    roles = load_roles(library)
    role_ids = [role["id"] for role in roles]
    notes: list[str] = []
    extra: dict[str, str] | None = None

    if args.global_install:
        if args.project:
            raise SetupError("pass either a project directory or --global, not both")
        global_dir = config_home()
        target = global_dir / "agent-setup"
        if not args.detect:
            try:
                target.mkdir(parents=True, exist_ok=True)
            except OSError as error:
                raise SetupError(f"cannot create {target}: {error}") from error
        defaults = global_profile()
        extra = {"ROUTING_INTRO": global_intro(global_dir)}
    else:
        if not args.project:
            raise SetupError("a project directory is required (or --global)")
        target = Path(os.path.abspath(Path(args.project).expanduser()))
        if not target.is_dir():
            raise SetupError(f"project directory not found: {target}")
        defaults = detect_profile(target)

    if args.detect and (args.save or args.from_setup):
        raise SetupError("--detect writes nothing; it cannot be combined with --save or --from")
    existing = load_setup(target)
    from_document = load_saved_setup(library, args.from_setup) if args.from_setup else None
    sets = parse_pairs(args.set, "--set", PROFILE_KEYS)
    chosen = parse_pairs(args.model, "--model", role_ids)

    if args.models and existing is None:
        raise SetupError(f"no {SETUP_FILE} in {target}; run the full setup first")
    if args.models and sets:
        raise SetupError("--set changes the profile; it cannot be combined with --models")
    if args.roles_only and args.models:
        raise SetupError("--roles-only cannot be combined with --models")
    if args.roles_only and sets:
        raise SetupError("--set changes the profile; it cannot be combined with --roles-only")
    if args.roles_only and existing is None:
        raise SetupError(f"no {SETUP_FILE} in {target}; run the full setup first")

    profile = defaults
    models: dict[str, str] = {}
    if existing is not None:
        profile.update({k: v for k, v in existing["profile"].items() if k in PROFILE_KEYS})
        models.update({k: v for k, v in existing["roles"].items() if k in role_ids})
    if from_document is not None:
        profile.update({k: v for k, v in from_document["profile"].items() if k in PROFILE_KEYS})
        models.update({k: v for k, v in from_document["roles"].items() if k in role_ids})
    profile.update(sets)
    models.update(chosen)
    project_roles = existing["roles"] if existing is not None else {}
    new_roles = [role for role in roles if role["id"] not in project_roles] if args.roles_only else []
    if args.roles_only and not new_roles and not args.detect:
        print(f"All roles from roles.json are already set up in {target}.")
        return 0

    if args.detect:
        report = {
            "project": str(target),
            "global": args.global_install,
            "configured": existing is not None,
            "profile": profile,
            "roles": {role["id"]: models.get(role["id"]) for role in roles},
        }
        print(json.dumps(report, indent=2))
        return 0

    interactive = not args.yes
    if interactive:
        if args.roles_only:
            ask_models(new_roles, models, set(chosen))
        else:
            if not args.models:
                ask_profile(profile, set(sets))
            ask_models(roles, models, set(chosen))
    missing = [role_id for role_id in role_ids if not models.get(role_id)]
    if missing:
        raise SetupError(
            "no model chosen for: " + ", ".join(missing)
            + " (pass --model ROLE=provider/model for each)"
        )
    check_values(profile, models)

    planned, notes = build_plan(
        target, library, roles, profile, models, args.models, args.force, args.no_claude,
        roles_only=args.roles_only, extra=extra,
        with_project_config=not args.global_install,
    )
    changes = {rel: text for rel, text in planned.items() if read_text(target / rel) != text}

    if interactive:
        print("Step 3 of 3: install.")
    if changes:
        for relative in changes:
            verb = "update" if os.path.lexists(target / relative) else "create"
            print(f"  {verb} {relative}")
        if interactive and ask("Write these files? [y/N] ").strip().lower() != "y":
            raise Aborted("nothing was written")

        written: list[Path] = []
        try:
            for relative, text in changes.items():
                path = target / relative
                if path.is_symlink():
                    path.unlink()
                common.write_private_file(path, text.encode("utf-8"), 0o644)
                written.append(relative)
        except OSError as error:
            for relative in written:
                print(f"Wrote {relative}")
            print(f"Error: {error}", file=sys.stderr)
            return 1
        print(f"Wrote {len(written)} files in {target}")
    elif not args.global_install:
        print(f"Already up to date: {target}")
    for note in notes:
        print(f"Note: {note}")

    if args.save:
        path = save_setup(library, args.save, setup_record(profile, roles, models), args.force)
        print(f"Saved setup {args.save!r} in {common.tilde(path)}.")
    if args.global_install:
        return install_global(global_dir, target, roles, notes)
    if changes:
        print("Restart OpenCode in that project so it loads the new agents.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = common.Parser(
        prog="stash-skill setup",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("project", nargs="?", help="project directory to set up (for example .); omit with --global")
    parser.add_argument("--global", dest="global_install", action="store_true",
                        help="install for every project in the OpenCode config directory instead of one project")
    parser.add_argument("--models", action="store_true",
                        help="only change the model for each role in an existing setup")
    parser.add_argument("--roles-only", action="store_true",
                        help="only add roles from roles.json that the project is missing")
    parser.add_argument("--detect", action="store_true",
                        help="print the detected profile and current models as JSON; write nothing")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help=f"set a profile value without asking ({', '.join(PROFILE_KEYS)})")
    parser.add_argument("--model", action="append", default=[], metavar="ROLE=MODEL",
                        help="set a role's model without asking, e.g. build=provider/model#high")
    parser.add_argument("--yes", action="store_true",
                        help="do not ask anything; every role needs a model from --model or setup.json")
    parser.add_argument("--force", action="store_true",
                        help="replace generated files that already exist and differ")
    parser.add_argument("--no-claude", action="store_true",
                        help="do not add the routing import to CLAUDE.md")
    parser.add_argument("--save", metavar="NAME",
                        help="also save this project's profile and models in the library")
    parser.add_argument("--from", dest="from_setup", metavar="NAME",
                        help="start from a saved setup's profile and models")
    common.add_library_argument(parser)
    return parser


def _probe_parser() -> argparse.ArgumentParser:
    """A permissive view of argv: every value optional, at its default."""
    probe = argparse.ArgumentParser(add_help=False)
    probe.add_argument("project", nargs="?")
    probe.add_argument("--models", action="store_true")
    probe.add_argument("--detect", action="store_true")
    probe.add_argument("--set", action="append", default=[])
    probe.add_argument("--model", action="append", default=[])
    probe.add_argument("--yes", action="store_true")
    probe.add_argument("--force", action="store_true")
    probe.add_argument("--no-claude", action="store_true")
    common.add_library_argument(probe)
    return probe


def _flow_can_honor(probed: argparse.Namespace) -> bool:
    """Whether the setup flow can handle argv: it asks its own questions otherwise."""
    return not (probed.models or probed.detect or probed.set or probed.model
                or probed.yes or probed.force or probed.no_claude)


def _prompt(prompt, argv):
    """Run the setup flow for a missing project directory; None keeps the error."""
    from stash_prompt import usage
    from stash_flows import setup as setup_flow

    def choose(ctx, probed):
        if not _flow_can_honor(probed):
            return None  # the flow asks its own questions: keep the CLI error
        return setup_flow.flow(prompt, ctx)

    return usage.route(prompt, argv, _probe_parser(), choose)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except common.UsageError as error:
        from stash_prompt import usage

        return usage.run(error, argv, _prompt)
    if args.project is None and not args.global_install:
        # project is optional only so --global can omit it. On a terminal a
        # bare run still gets the setup flow, as when argparse required it.
        from stash_prompt import usage

        probed = usage.probe(_probe_parser(), argv)
        if (
            probed is not None
            and _flow_can_honor(probed)
            and sys.stdin is not None
            and sys.stdout is not None
            and usage.available()
        ):
            error = common.UsageError(parser, "the following arguments are required: project")
            return usage.run(error, argv, _prompt)
    try:
        return run(args)
    except SetupError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    except Aborted as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
