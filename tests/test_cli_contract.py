"""Golden CLI outputs: the command line must not change while interactive mode is built.

Every expected string below is the literal output of the unmodified scripts.
If an extraction changes one byte of help text, JSON or refusal wording, the
matching test fails.
"""

import sys
import textwrap
import unittest

from helpers import (
    DOCTOR,
    IMPORT_SETTINGS,
    LAUNCHER,
    LIBRARY,
    PRESET,
    PROJECT,
    SAVE_SKILL,
    SETUP,
    UPDATE,
    SandboxCase,
)


def literal(text: str) -> str:
    """A triple-quoted expected output, dedented and without the leading blank."""
    return textwrap.dedent(text).lstrip("\n")


HELP = {
    "launcher": literal(
        """\
        usage: stash-skill [-h] [--search-dir DIR] [--library-dir DIR]
                           [--source SOURCE] [--install-to INSTALL_TO]
                           skill

        Save an agent skill (a directory containing SKILL.md) into your skill stash.

        SKILL is the path to a skill directory, or the name of an installed skill. A
        name is looked up in --search-dir directories and in the usual per-user and
        per-project skill locations (.agents/skills, .claude/skills, ...).

        positional arguments:
          skill                 path to a skill directory, or the name of an installed
                                skill

        options:
          -h, --help            show this help message and exit
          --search-dir DIR      directory containing skill folders to search by name
                                (repeatable)
          --library-dir DIR     where saved content is stored (default:
                                ${XDG_DATA_HOME:-~/.local/share}/skill-stash)
          --source SOURCE       record this source repo or URL in the catalog
          --install-to INSTALL_TO
                                record this install location in the catalog (default:
                                where it was found)

        See also: stash-skill import-settings --help
        """
    ),
    "library": literal(
        """\
        usage: stash-skill [-h] {list,show,remove} ...

        Manage what is already saved in the library: list, show and remove.

        `list` shows saved skills and settings (optionally filtered), `show` prints one
        item's catalog record and content, and `remove` deletes an item from the
        library after confirmation. Remove never touches installed copies, refuses
        while a preset references the item (unless --force), and only ever deletes
        paths that stay inside the library directory.

        positional arguments:
          {list,show,remove}
            list              show saved skills and settings
            show              print one saved item and its content
            remove            delete a saved item from the library

        options:
          -h, --help          show this help message and exit
        """
    ),
    "import-settings": literal(
        """\
        usage: stash-skill import-settings [-h] [--name NAME] [--library-dir DIR]
                                           [--force]
                                           FILE [FILE ...]

        Save AI tool settings files (JSON) into your skill stash.

        You choose the files: pass one or more JSON settings files. Each is checked
        for credentials (best-effort) and, if it passes, copied to
        <library>/config/<name>.json and recorded in the catalog. Live config files
        are never modified.

        positional arguments:
          FILE               JSON settings file to save

        options:
          -h, --help         show this help message and exit
          --name NAME        name to save a single file under (default: derived from
                             its file name)
          --library-dir DIR  where saved content is stored (default:
                             ${XDG_DATA_HOME:-~/.local/share}/skill-stash)
          --force            replace a saved file that came from a different source
        """
    ),
    "preset": literal(
        """\
        usage: stash-skill preset [-h] {add,remove,list,show,install} ...

        Manage presets: named selections of saved skills and settings files.

        A preset references members by catalog name; the library stays the source of
        truth. Preset definitions and their install records live together in
        catalog.json. `preset install` copies each saved skill into a target directory
        and each setting back to its recorded live path. Before writing anything it
        checks that every member (and its saved content) resolved and every destination
        was free or --force was given. If a write still fails partway through, what
        already landed is recorded in the ledger and the command exits non-zero.

        positional arguments:
          {add,remove,list,show,install}
            add                 create or extend a preset
            remove              drop members or the whole preset
            list                show presets and where they are installed
            show                show one preset in detail
            install             install a preset's skills and settings

        options:
          -h, --help            show this help message and exit
        """
    ),
    "doctor": literal(
        """\
        usage: stash-skill doctor [-h] [--json] [--library-dir DIR]

        Check the library and this installation for problems (read-only).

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

        options:
          -h, --help         show this help message and exit
          --json             print the report as JSON
          --library-dir DIR  where saved content is stored (default:
                             ${XDG_DATA_HOME:-~/.local/share}/skill-stash)
        """
    ),
    "setup": literal(
        """\
        usage: stash-skill setup [-h] [--global] [--models] [--roles-only] [--detect]
                                 [--set KEY=VALUE] [--model ROLE=MODEL] [--yes]
                                 [--force] [--no-claude] [--save NAME] [--from NAME]
                                 [--library-dir DIR]
                                 [project]

        Set up agent roles for a project: profile first, then a model per role.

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

        positional arguments:
          project             project directory to set up (for example .); omit with
                              --global

        options:
          -h, --help          show this help message and exit
          --global            install for every project in the OpenCode config
                              directory instead of one project
          --models            only change the model for each role in an existing setup
          --roles-only        only add roles from roles.json that the project is
                              missing
          --detect            print the detected profile and current models as JSON;
                              write nothing
          --set KEY=VALUE     set a profile value without asking (project_name,
                              rules_file, main_branch, branch_convention,
                              commit_convention, check_commands, safety_rules)
          --model ROLE=MODEL  set a role's model without asking, e.g.
                              build=provider/model#high
          --yes               do not ask anything; every role needs a model from
                              --model or setup.json
          --force             replace generated files that already exist and differ
          --no-claude         do not add the routing import to CLAUDE.md
          --save NAME         also save this project's profile and models in the
                              library
          --from NAME         start from a saved setup's profile and models
          --library-dir DIR   where saved content is stored (default:
                              ${XDG_DATA_HOME:-~/.local/share}/skill-stash)
        """
    ),
    "update": literal(
        """\
        usage: stash-skill update [-h] [--check] [--branch NAME] [--notify]

        Check for and install updates of the stash-skill checkout (Git fast-forward only).

        The tool runs from a git checkout (the installed command is a symlink to its
        launcher), so updating means fast-forwarding that checkout to its upstream.

          update --check    report whether the checkout is behind; change nothing
          update            fast-forward the checkout to its upstream if it is behind
          update --branch NAME
                            fast-forward to origin/NAME instead (for a merged branch)
          update --notify   (used by the launcher) print one cached "update available"
                            line at most once a day on an interactive terminal

        It never switches branches, stashes, resets or discards anything: a dirty
        worktree, a diverged branch, or a branch with no upstream is reported and left
        alone. Set SKILL_STASH_UPDATE_CHECK=off to disable the automatic check.

        options:
          -h, --help     show this help message and exit
          --check        report whether an update is available; change nothing
          --branch NAME  compare with and fast-forward to origin/NAME instead of the
                         upstream
          --notify       print the cached update notice (used by the launcher)
        """
    ),
}

LIST_JSON = literal(
    """\
    {
      "assets": [
        {
          "install_to": "~/.claude/settings.json",
          "name": "claude-global",
          "path": "config/claude-global.json",
          "source": "~/.claude/settings.json"
        }
      ],
      "skills": [
        {
          "install_to": "~/.claude/skills/alpha",
          "name": "alpha",
          "path": "skills/alpha",
          "source": "https://example.com/alpha"
        }
      ]
    }
    """
)

SHOW_JSON = literal(
    """\
    {
      "content": "# Alpha\\nDo alpha things.\\n",
      "kind": "skill",
      "record": {
        "install_to": "~/.claude/skills/alpha",
        "name": "alpha",
        "path": "skills/alpha",
        "source": "https://example.com/alpha"
      }
    }
    """
)

DOCTOR_JSON = literal(
    """\
    {
      "errors": [
        "preset 'broken' references a missing skill: 'gamma'"
      ],
      "info": [
        "not installed on PATH; run ./install-stash-skill from the checkout",
        "@PROJECT@ is not a git checkout; there is nothing to update"
      ],
      "ok": [
        "1 of 1 saved skill(s) are complete",
        "1 of 1 saved setting(s) are present",
        "2 preset(s) checked",
        "library permissions are private"
      ],
      "warnings": []
    }
    """
).replace("@PROJECT@", str(PROJECT))

REMOVE_REFUSAL = (
    "Refused: skill 'alpha' is used by preset(s): frontend; "
    "remove it from them first, or pass --force\n"
)

INSTALL_REFUSAL = (
    "Refused: preset references members missing from the library:\n"
    "  skill: gamma\n"
)

CATALOG = {
    "assets": [
        {
            "install_to": "~/.claude/settings.json",
            "name": "claude-global",
            "path": "config/claude-global.json",
            "source": "~/.claude/settings.json",
        }
    ],
    "presets": [
        {"installs": [], "name": "frontend", "settings": [], "skills": ["alpha"]},
        {"installs": [], "name": "broken", "settings": [], "skills": ["gamma"]},
    ],
    "skills": [
        {
            "install_to": "~/.claude/skills/alpha",
            "name": "alpha",
            "path": "skills/alpha",
            "source": "https://example.com/alpha",
        }
    ],
}


class ContractTests(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    def seed_library(self) -> None:
        import json

        (self.lib / "skills" / "alpha").mkdir(parents=True)
        (self.lib / "config").mkdir()
        (self.lib / "skills" / "alpha" / "SKILL.md").write_text("# Alpha\nDo alpha things.\n")
        (self.lib / "config" / "claude-global.json").write_text('{"theme": "dark"}\n')
        (self.lib / "catalog.json").write_text(json.dumps(CATALOG, indent=2, sort_keys=True) + "\n")

    # ---- help -------------------------------------------------------------

    def test_help_outputs_are_unchanged(self):
        commands = {
            "launcher": [str(LAUNCHER), "--help"],
            "library": [sys.executable, str(LIBRARY), "--help"],
            "import-settings": [sys.executable, str(IMPORT_SETTINGS), "--help"],
            "preset": [sys.executable, str(PRESET), "--help"],
            "doctor": [sys.executable, str(DOCTOR), "--help"],
            "setup": [sys.executable, str(SETUP), "--help"],
            "update": [sys.executable, str(UPDATE), "--help"],
            "save-skill": [sys.executable, str(SAVE_SKILL), "--help"],
        }
        for label, argv in commands.items():
            with self.subTest(label=label):
                run = self.run_cmd(argv)
                self.assertEqual(run.code, 0, run.err)
                expected = HELP["launcher"] if label == "save-skill" else HELP[label]
                self.assertEqual(run.out, expected)
                self.assertEqual(run.err, "")

    # ---- JSON views of a seeded library ------------------------------------

    def test_list_json_output_is_unchanged(self):
        self.seed_library()
        run = self.library_cmd("list", "--json", "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(run.out, LIST_JSON)

    def test_show_json_output_is_unchanged(self):
        self.seed_library()
        run = self.library_cmd("show", "alpha", "--json", "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(run.out, SHOW_JSON)

    def test_doctor_json_output_is_unchanged(self):
        self.seed_library()
        # Private permissions keep temporary paths out of the report, and an
        # empty PATH makes the checkout check deterministic (no git means
        # "not a git checkout"), so the literal never depends on the branch.
        for path in [self.lib, *self.lib.rglob("*")]:
            path.chmod(0o700 if path.is_dir() else 0o600)
        no_bin = self.tmp / "no-bin"
        no_bin.mkdir()
        run = self.run_cmd(
            [sys.executable, str(DOCTOR), "--json", "--library-dir", str(self.lib)],
            PATH=str(no_bin),
        )
        self.assertEqual(run.code, 1, run.err)
        self.assertEqual(run.out, DOCTOR_JSON)
        self.assertEqual(run.err, "")

    # ---- refusals ----------------------------------------------------------

    def test_remove_while_a_preset_uses_the_item_is_refused(self):
        self.seed_library()
        run = self.library_cmd("remove", "alpha", "--yes", "--library-dir", str(self.lib))
        self.assertEqual(run.code, 1)
        self.assertEqual(run.out, "")
        self.assertEqual(run.err, REMOVE_REFUSAL)
        self.assertTrue((self.lib / "skills" / "alpha" / "SKILL.md").is_file())

    def test_preset_install_with_a_missing_member_is_refused(self):
        self.seed_library()
        target = self.tmp / "target"
        run = self.preset("install", "broken", "--to", str(target), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 1)
        self.assertEqual(run.out, "")
        self.assertEqual(run.err, INSTALL_REFUSAL)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
