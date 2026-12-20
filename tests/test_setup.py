"""Agent role setup: profile, a model per role, templates rendered into a project."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import LAUNCHER, SETUP, SandboxCase, snapshot_tree

ROLES = ["orchestrator", "planner", "build", "reviewer", "deep-reviewer", "file-assistant", "git-worker"]
MODELS = {
    "orchestrator": "prov/strong",
    "planner": "prov/strong",
    "build": "prov/mid#high",
    "reviewer": "prov/strong",
    "deep-reviewer": "prov/top",
    "file-assistant": "other/cheap",
    "git-worker": "other/cheap",
}
GENERATED = [
    ".agents/setup.json",
    ".agents/routing.md",
    ".opencode/commands/agent-setup.md",
    ".opencode/opencode.json",
    "CLAUDE.md",
] + [f".opencode/agents/{role}.md" for role in ROLES]


def model_args(**overrides: str) -> list[str]:
    args: list[str] = []
    for role, model in (MODELS | overrides).items():
        args += ["--model", f"{role}={model}"]
    return args


def frontmatter_model(text: str) -> str:
    front = text.split("\n---", 1)[0]
    lines = [line for line in front.splitlines() if line.startswith("model:")]
    assert len(lines) == 1, lines
    return lines[0].removeprefix("model:").strip()


class SetupTests(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"
        self.project = self.tmp / "project"
        self.project.mkdir()

    def setup_cmd(self, *args: str, stdin: str | None = None, **env: str | None):
        return self.run_cmd(
            [sys.executable, str(SETUP), str(self.project), "--library-dir", str(self.lib), *args],
            stdin=stdin,
            **env,
        )

    def full_setup(self, *extra: str, **overrides: str):
        run = self.setup_cmd("--yes", *model_args(**overrides), *extra)
        self.assertEqual(run.code, 0, run.err)
        return run

    def read(self, relative: str) -> str:
        return (self.project / relative).read_text()

    def setup_json(self) -> dict:
        return json.loads(self.read(".agents/setup.json"))

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.project), *args], check=True, capture_output=True,
                       env=self.env(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                                    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid"))

    # ---- full setup --------------------------------------------------------

    def test_writes_every_file_with_each_roles_model(self):
        run = self.full_setup("--set", "safety_rules=Never touch the shared database.")
        for relative in GENERATED:
            self.assertTrue((self.project / relative).is_file(), relative)
        for role in ROLES:
            text = self.read(f".opencode/agents/{role}.md")
            self.assertEqual(frontmatter_model(text), MODELS[role], role)
            self.assertNotIn("{{", text, role)
        routing = self.read(".agents/routing.md")
        self.assertNotIn("{{", routing)
        self.assertIn("Never touch the shared database.", routing)
        for role, model in MODELS.items():
            self.assertIn(f"| `{role}` | `{model}` |", routing)
        stored = self.setup_json()
        self.assertEqual(stored["roles"], MODELS)
        self.assertEqual(stored["profile"]["project_name"], "project")
        self.assertIn("Restart OpenCode", run.out)

    def test_wires_routing_into_opencode_and_claude(self):
        self.full_setup()
        config = json.loads(self.read(".opencode/opencode.json"))
        self.assertEqual(config["instructions"], [".agents/routing.md"])
        self.assertEqual(config["default_agent"], "orchestrator")
        self.assertEqual(self.read("CLAUDE.md"), "@.agents/routing.md\n")

    def test_merges_existing_opencode_config_and_claude_file(self):
        (self.project / ".opencode").mkdir()
        (self.project / ".opencode" / "opencode.json").write_text(
            json.dumps({"default_agent": "planner", "instructions": ["docs/x.md"], "theme": "dark"})
        )
        (self.project / "CLAUDE.md").write_text("# Rules\nBe careful.")
        run = self.full_setup()
        config = json.loads(self.read(".opencode/opencode.json"))
        self.assertEqual(config["instructions"], ["docs/x.md", ".agents/routing.md"])
        self.assertEqual(config["default_agent"], "planner")
        self.assertEqual(config["theme"], "dark")
        self.assertIn("keeps default_agent 'planner'", run.out)
        self.assertEqual(self.read("CLAUDE.md"), "# Rules\nBe careful.\n\n@.agents/routing.md\n")
        self.full_setup()  # a rerun does not add the import twice
        self.assertEqual(self.read("CLAUDE.md").count("@.agents/routing.md"), 1)

    def test_no_claude_leaves_claude_file_alone(self):
        self.full_setup("--no-claude")
        self.assertFalse((self.project / "CLAUDE.md").exists())

    def test_rerun_with_same_choices_changes_nothing(self):
        self.full_setup()
        before = snapshot_tree(self.project)
        run = self.full_setup()
        self.assertIn("Already up to date", run.out)
        self.assertEqual(snapshot_tree(self.project), before)

    def test_refuses_to_replace_changed_files_without_force(self):
        self.full_setup()
        before = snapshot_tree(self.project)
        run = self.setup_cmd("--yes", *model_args(build="prov/other"))
        self.assertEqual(run.code, 1)
        self.assertIn(".opencode/agents/build.md", run.err)
        self.assertIn("--force", run.err)
        self.assertEqual(snapshot_tree(self.project), before)
        self.full_setup("--force", build="prov/other")
        self.assertEqual(frontmatter_model(self.read(".opencode/agents/build.md")), "prov/other")

    def test_refuses_existing_unrelated_file_and_writes_nothing(self):
        (self.project / ".agents").mkdir()
        (self.project / ".agents" / "routing.md").write_text("mine\n")
        run = self.setup_cmd("--yes", *model_args())
        self.assertEqual(run.code, 1)
        self.assertEqual(self.read(".agents/routing.md"), "mine\n")
        self.assertFalse((self.project / ".agents" / "setup.json").exists())
        self.assertFalse((self.project / ".opencode").exists())

    def test_missing_model_refuses_and_writes_nothing(self):
        args = model_args()
        args = args[:-2]  # drop git-worker
        run = self.setup_cmd("--yes", *args)
        self.assertEqual(run.code, 1)
        self.assertIn("git-worker", run.err)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_rejects_bad_arguments(self):
        cases = [
            ["--model", "nobody=prov/x"],
            ["--model", "build=no-slash"],
            ["--model", "build=prov/x\nmode: primary"],
            ["--set", "unknown=1"],
            ["--set", "project_name"],
            ["--set", "project_name=   "],
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                run = self.setup_cmd("--yes", *model_args(), *extra)
                self.assertEqual(run.code, 1, run.out)
                self.assertTrue(run.err.startswith("Refused:"), run.err)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_refuses_missing_project_directory(self):
        run = self.run_cmd([sys.executable, str(SETUP), str(self.tmp / "nope"), "--yes", *model_args()])
        self.assertEqual(run.code, 1)
        self.assertIn("not found", run.err)

    # ---- --models ----------------------------------------------------------

    def test_models_changes_only_model_choices_and_keeps_edits(self):
        self.full_setup()
        routing = self.project / ".agents" / "routing.md"
        routing.write_text(routing.read_text() + "\nProject note: deploys on Fridays are banned.\n")
        build = self.project / ".opencode" / "agents" / "build.md"
        build.write_text(build.read_text() + "\nAlways run the slow tests too.\n")
        planner_before = self.read(".opencode/agents/planner.md")

        run = self.setup_cmd("--models", "--yes", "--model", "build=new/model#max")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("deploys on Fridays are banned", self.read(".agents/routing.md"))
        self.assertIn("| `build` | `new/model#max` |", self.read(".agents/routing.md"))
        self.assertNotIn("prov/mid#high", self.read(".agents/routing.md"))
        text = self.read(".opencode/agents/build.md")
        self.assertEqual(frontmatter_model(text), "new/model#max")
        self.assertIn("Always run the slow tests too.", text)
        self.assertEqual(self.read(".opencode/agents/planner.md"), planner_before)
        self.assertEqual(self.setup_json()["roles"]["build"], "new/model#max")
        self.assertEqual(self.setup_json()["roles"]["planner"], MODELS["planner"])

    def test_models_recreates_a_deleted_agent(self):
        self.full_setup()
        (self.project / ".opencode" / "agents" / "reviewer.md").unlink()
        run = self.setup_cmd("--models", "--yes")
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(frontmatter_model(self.read(".opencode/agents/reviewer.md")), MODELS["reviewer"])

    def test_models_needs_an_existing_setup(self):
        run = self.setup_cmd("--models", "--yes", *model_args())
        self.assertEqual(run.code, 1)
        self.assertIn("run the full setup first", run.err)

    def test_models_refuses_without_table_markers(self):
        self.full_setup()
        routing = self.project / ".agents" / "routing.md"
        routing.write_text(routing.read_text().replace("<!-- roles:start -->", ""))
        before = snapshot_tree(self.project)
        run = self.setup_cmd("--models", "--yes", "--model", "build=new/model")
        self.assertEqual(run.code, 1)
        self.assertIn("role table markers", run.err)
        self.assertEqual(snapshot_tree(self.project), before)

    def test_models_rejects_set(self):
        self.full_setup()
        run = self.setup_cmd("--models", "--yes", "--set", "project_name=x")
        self.assertEqual(run.code, 1)

    # ---- detection ---------------------------------------------------------

    def test_detect_reports_profile_and_writes_nothing(self):
        self.git("init", "-q", "-b", "trunk")
        self.git("commit", "-q", "--allow-empty", "-m", "feat: start")
        self.git("branch", "fix/thing")
        (self.project / "package.json").write_text(json.dumps({"scripts": {"test": "x", "lint": "y"}}))
        (self.project / "pnpm-lock.yaml").write_text("")
        (self.project / "AGENTS.md").write_text("rules\n")
        before = snapshot_tree(self.project)
        run = self.setup_cmd("--detect")
        self.assertEqual(run.code, 0, run.err)
        report = json.loads(run.out)
        profile = report["profile"]
        self.assertFalse(report["configured"])
        self.assertEqual(profile["main_branch"], "trunk")
        self.assertEqual(profile["rules_file"], "AGENTS.md")
        self.assertIn("fix/", profile["branch_convention"])
        self.assertIn("`pnpm run test`", profile["check_commands"])
        self.assertIn("`pnpm run lint`", profile["check_commands"])
        self.assertIsNone(report["roles"]["build"])
        self.assertEqual(snapshot_tree(self.project), before)

    def test_detect_after_setup_shows_saved_choices(self):
        self.full_setup("--set", "main_branch=release")
        report = json.loads(self.setup_cmd("--detect").out)
        self.assertTrue(report["configured"])
        self.assertEqual(report["profile"]["main_branch"], "release")
        self.assertEqual(report["roles"], MODELS)

    # ---- templates ---------------------------------------------------------

    def test_library_template_overrides_builtin(self):
        override = self.lib / "templates" / "routing.md"
        override.parent.mkdir(parents=True)
        override.write_text("# Custom for {{PROJECT_NAME}}\n\n{{ROLE_TABLE}}\n")
        self.full_setup()
        routing = self.read(".agents/routing.md")
        self.assertTrue(routing.startswith("# Custom for project\n"))
        self.assertIn("<!-- roles:start -->", routing)

    def test_unknown_placeholder_in_template_is_refused(self):
        override = self.lib / "templates" / "agents" / "build.md"
        override.parent.mkdir(parents=True)
        override.write_text("---\nmodel: {{ROLE_MODEL}}\n---\n{{TYPO_HERE}}\n")
        run = self.setup_cmd("--yes", *model_args())
        self.assertEqual(run.code, 1)
        self.assertIn("{{TYPO_HERE}}", run.err)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_values_are_not_expanded_twice(self):
        self.full_setup("--set", "safety_rules=Literal {{ROLE_MODEL}} text")
        self.assertIn("Literal {{ROLE_MODEL}} text", self.read(".agents/routing.md"))

    def test_only_git_worker_may_change_git_state(self):
        self.full_setup()
        for role in ("orchestrator", "build"):
            text = self.read(f".opencode/agents/{role}.md")
            for command in ("commit", "push", "switch", "add", "reset"):
                self.assertIn(f'resource: "*git {command} *"\n    effect: deny', text, (role, command))
        worker = self.read(".opencode/agents/git-worker.md")
        for resource, effect in [
            ("git status*", "allow"),
            ("git diff*", "allow"),
            ("git commit *", "ask"),
            ("git add *", "ask"),
            ("git switch *", "ask"),
            ("git push*", "ask"),
            ("gh pr create*", "ask"),
            ("*--force*", "deny"),
            ("*git commit*--amend*", "deny"),
            ("*git add -A*", "deny"),
        ]:
            self.assertIn(f'resource: "{resource}"\n    effect: {effect}', worker, resource)
        # Deny rules come after the allows they restrict (last match wins).
        self.assertLess(worker.index('"git push*"'), worker.index('"*--force*"'))

    # ---- interactive -------------------------------------------------------

    def fake_opencode(self) -> str:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        script = bin_dir / "opencode"
        script.write_text('#!/bin/sh\nprintf "prov/strong\\nprov/top\\nother/cheap\\n"\n')
        script.chmod(0o755)
        return f"{bin_dir}:{os.environ.get('PATH', '')}"

    def test_interactive_profile_then_models_then_confirm(self):
        answers = [
            "Shop",  # project name
            "", "", "", "", "",  # keep detected values
            "Read SAFETY.md first",  # safety rules
            "?top", "1",  # orchestrator: search, then pick
            "prov/strong",  # planner
            "unlisted/model", "n", "prov/strong",  # builder: decline the unlisted model
            "prov/strong",  # reviewer
            "prov/top",  # deep reviewer
            "other/cheap",  # file assistant
            "",  # git worker: nothing chosen yet, so it asks again
            "other/cheap",
            "y",  # write
        ]
        run = self.setup_cmd(stdin="\n".join(answers) + "\n", PATH=self.fake_opencode())
        self.assertEqual(run.code, 0, run.err + run.out)
        stored = self.setup_json()
        self.assertEqual(stored["profile"]["project_name"], "Shop")
        self.assertEqual(stored["profile"]["safety_rules"], "Read SAFETY.md first")
        self.assertEqual(stored["roles"]["orchestrator"], "prov/top")
        self.assertEqual(stored["roles"]["build"], "prov/strong")
        self.assertIn("Step 2 of 3", run.out)

    def test_interactive_decline_or_end_of_input_writes_nothing(self):
        path = self.fake_opencode()
        answers = [""] * 7 + ["prov/strong"] * 7 + ["n"]
        run = self.setup_cmd(stdin="\n".join(answers) + "\n", PATH=path)
        self.assertEqual(run.code, 1)
        self.assertIn("nothing was written", run.err)
        run = self.setup_cmd(stdin="\n\n", PATH=path)
        self.assertEqual(run.code, 1)
        self.assertIn("input ended", run.err)
        self.assertEqual(list(self.project.iterdir()), [])

    # ---- saved setups ------------------------------------------------------

    def saved_setup(self, name: str = "stack") -> dict:
        return json.loads((self.lib / "setups" / f"{name}.json").read_text())

    def test_save_and_apply_a_saved_setup(self):
        self.full_setup("--save", "stack")
        self.assertTrue((self.lib / "setups" / "stack.json").is_file())
        catalog = json.loads((self.lib / "catalog.json").read_text())
        self.assertEqual(catalog["setups"][0]["name"], "stack")

        other = self.tmp / "other"
        other.mkdir()
        run = self.run_cmd([sys.executable, str(SETUP), str(other), "--from", "stack",
                            "--yes", "--library-dir", str(self.lib)])
        self.assertEqual(run.code, 0, run.err + run.out)
        stored = json.loads((other / ".agents" / "setup.json").read_text())
        self.assertEqual(stored["roles"], MODELS)
        self.assertEqual(stored["profile"], self.saved_setup()["profile"])
        agent = (other / ".opencode" / "agents" / "build.md").read_text()
        self.assertEqual(frontmatter_model(agent), MODELS["build"])

    def test_from_unknown_setup_is_refused_and_lists_saved_ones(self):
        self.full_setup("--save", "stack")
        other = self.tmp / "other"
        other.mkdir()
        run = self.run_cmd([sys.executable, str(SETUP), str(other), "--from", "nope",
                            "--yes", "--library-dir", str(self.lib)])
        self.assertEqual(run.code, 1)
        self.assertIn("no saved setup named 'nope'", run.err)
        self.assertIn("stack", run.err)
        self.assertEqual(list(other.iterdir()), [])

    def test_save_refuses_an_existing_name_without_force(self):
        self.full_setup("--save", "stack")
        run = self.setup_cmd("--save", "stack", "--yes")
        self.assertEqual(run.code, 1)
        self.assertIn("already exists", run.err)
        forced = self.setup_cmd("--save", "stack", "--yes", "--force")
        self.assertEqual(forced.code, 0, forced.err + forced.out)

    def test_save_name_must_be_safe(self):
        self.full_setup()
        run = self.setup_cmd("--save", "Bad Name", "--yes")
        self.assertEqual(run.code, 1)
        self.assertIn("setup name must match", run.err)

    def test_detect_cannot_save_or_load(self):
        for extra in (["--save", "x"], ["--from", "x"]):
            with self.subTest(extra=extra):
                run = self.setup_cmd("--detect", *extra)
                self.assertEqual(run.code, 1)
                self.assertIn("--detect", run.err)

    # ---- roles only --------------------------------------------------------

    def drop_role(self, role: str) -> None:
        """Make the project look like it was set up before role existed."""
        state = self.setup_json()
        state["roles"].pop(role)
        (self.project / ".agents" / "setup.json").write_text(json.dumps(state, indent=2) + "\n")
        (self.project / ".opencode" / "agents" / f"{role}.md").unlink()

    def test_roles_only_adds_a_missing_role_and_keeps_the_rest(self):
        self.full_setup()
        build_before = self.read(".opencode/agents/build.md")
        self.drop_role("git-worker")
        run = self.setup_cmd("--roles-only", "--yes", "--model", "git-worker=other/worker")
        self.assertEqual(run.code, 0, run.err + run.out)
        self.assertEqual(frontmatter_model(self.read(".opencode/agents/git-worker.md")), "other/worker")
        stored = self.setup_json()["roles"]
        self.assertEqual(stored["git-worker"], "other/worker")
        self.assertEqual(stored["build"], MODELS["build"])
        self.assertEqual(self.read(".opencode/agents/build.md"), build_before)
        self.assertIn("| `git-worker` | `other/worker` |", self.read(".agents/routing.md"))

    def test_roles_only_with_nothing_missing(self):
        self.full_setup()
        before = snapshot_tree(self.project)
        run = self.setup_cmd("--roles-only", "--yes")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("already set up", run.out)
        self.assertEqual(snapshot_tree(self.project), before)

    def test_roles_only_needs_an_existing_setup(self):
        run = self.setup_cmd("--roles-only", "--yes", *model_args())
        self.assertEqual(run.code, 1)
        self.assertIn("run the full setup first", run.err)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_roles_only_refuses_models_and_set(self):
        self.full_setup()
        for extra in (["--models"], ["--set", "project_name=x"]):
            run = self.setup_cmd("--roles-only", "--yes", *extra)
            self.assertEqual(run.code, 1, extra)
            self.assertIn("cannot be combined", run.err)

    def test_roles_only_without_a_model_for_the_new_role_refuses(self):
        self.full_setup()
        self.drop_role("git-worker")
        run = self.setup_cmd("--roles-only", "--yes")
        self.assertEqual(run.code, 1)
        self.assertIn("git-worker", run.err)
        self.assertFalse((self.project / ".opencode" / "agents" / "git-worker.md").exists())

    def test_roles_only_interactive_asks_only_for_the_new_role(self):
        self.full_setup()
        self.drop_role("git-worker")
        run = self.setup_cmd("--roles-only", stdin="other/cheap\ny\n", PATH=self.fake_opencode())
        self.assertEqual(run.code, 0, run.err + run.out)
        self.assertEqual(frontmatter_model(self.read(".opencode/agents/git-worker.md")), "other/cheap")
        self.assertNotIn("Planner:", run.out)  # existing roles are not asked about

    # ---- global install ----------------------------------------------------

    def global_cmd(self, *args: str, stdin: str | None = None):
        return self.run_cmd(
            [sys.executable, str(SETUP), "--global", "--library-dir", str(self.lib), *args],
            stdin=stdin,
        )

    def global_setup(self, *extra: str, **overrides: str):
        run = self.global_cmd("--yes", *model_args(**overrides), *extra)
        self.assertEqual(run.code, 0, run.err + run.out)
        return run

    @property
    def global_dir(self) -> Path:
        return self.home / ".config" / "opencode"

    @property
    def state_dir(self) -> Path:
        return self.global_dir / "agent-setup"

    def global_config(self) -> dict:
        return json.loads((self.global_dir / "opencode.json").read_text())

    def test_global_installs_agents_command_routing_and_config(self):
        self.global_setup()
        for role in ROLES:
            path = self.global_dir / "agents" / f"{role}.md"
            self.assertTrue(path.is_file(), role)
            self.assertEqual(frontmatter_model(path.read_text()), MODELS[role], role)
        self.assertTrue((self.global_dir / "commands" / "agent-setup.md").is_file())
        routing = (self.global_dir / "routing.md").read_text()
        self.assertIn("Installed globally:", routing)
        self.assertIn("| `build` | `prov/mid#high` |", routing)
        self.assertNotIn("{{", routing)
        config = self.global_config()
        self.assertEqual(config["instructions"], ["~/.config/opencode/routing.md"])
        self.assertEqual(config["default_agent"], "orchestrator")
        state = json.loads((self.state_dir / ".agents" / "setup.json").read_text())
        self.assertEqual(state["roles"], MODELS)
        self.assertFalse((self.state_dir / "CLAUDE.md").exists())
        self.assertFalse((self.global_dir / "CLAUDE.md").exists())

    def test_global_keeps_existing_global_config(self):
        self.global_dir.mkdir(parents=True)
        existing = {
            "mcp": {"servers": {"x": {"type": "local", "command": ["x"]}}},
            "default_agent": "build",
            "instructions": ["extra.md"],
            "theme": "dark",
        }
        (self.global_dir / "opencode.json").write_text(json.dumps(existing))
        run = self.global_setup()
        config = self.global_config()
        self.assertEqual(config["mcp"], existing["mcp"])
        self.assertEqual(config["default_agent"], "build")
        self.assertEqual(config["instructions"], ["extra.md", "~/.config/opencode/routing.md"])
        self.assertEqual(config["theme"], "dark")
        self.assertIn("default_agent stays 'build'", run.out)

    def test_global_models_only_updates_agents_and_table(self):
        self.global_setup()
        run = self.global_cmd("--models", "--yes", "--model", "build=new/model#max")
        self.assertEqual(run.code, 0, run.err + run.out)
        self.assertEqual(
            frontmatter_model((self.global_dir / "agents" / "build.md").read_text()), "new/model#max"
        )
        routing = (self.global_dir / "routing.md").read_text()
        self.assertIn("| `build` | `new/model#max` |", routing)
        self.assertNotIn("prov/mid#high", routing)
        self.assertEqual(
            frontmatter_model((self.global_dir / "agents" / "planner.md").read_text()),
            MODELS["planner"],
        )

    def test_global_second_run_is_idempotent(self):
        self.global_setup()
        before = snapshot_tree(self.global_dir)
        run = self.global_setup()
        self.assertIn("Global config already has these agents", run.out)
        self.assertEqual(snapshot_tree(self.global_dir), before)

    def test_global_detect_writes_nothing(self):
        run = self.global_cmd("--detect")
        self.assertEqual(run.code, 0, run.err)
        report = json.loads(run.out)
        self.assertTrue(report["global"])
        self.assertEqual(report["profile"]["project_name"], "this project")
        self.assertFalse(self.global_dir.exists())

    def test_global_refuses_a_project_directory(self):
        run = self.global_cmd("--yes", str(self.project), *model_args())
        self.assertEqual(run.code, 1)
        self.assertIn("not both", run.err)

    def test_project_is_required_without_global(self):
        run = self.run_cmd([sys.executable, str(SETUP), "--yes", "--library-dir", str(self.lib)])
        self.assertEqual(run.code, 1)
        self.assertIn("project directory is required", run.err)

    # ---- launcher ----------------------------------------------------------

    def test_launcher_setup_subcommand(self):
        run = self.run_cmd([str(LAUNCHER), "setup", str(self.project), "--library-dir", str(self.lib),
                            "--yes", *model_args()])
        self.assertEqual(run.code, 0, run.err)
        self.assertTrue((self.project / ".agents" / "routing.md").is_file())
        self.assertFalse((self.lib).exists(), "setup must not create the library")


if __name__ == "__main__":
    unittest.main()
