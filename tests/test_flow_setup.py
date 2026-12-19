"""The Set up agent roles flow: detection, models, review, force and hard stops."""

import json
import shutil
import sys
import unittest
from unittest import mock

from helpers import FlowPrompter, SandboxCase, SETUP, add_scripts_path, in_sandbox, snapshot_tree, tree

add_scripts_path()

from stash_flows import setup  # noqa: E402
from stash_flows.menu import Context  # noqa: E402
from stash_prompt.widgets import Cancel  # noqa: E402

MODELS = {
    "orchestrator": "prov/strong",
    "planner": "prov/strong",
    "build": "prov/mid#high",
    "reviewer": "prov/strong",
    "deep-reviewer": "prov/top",
    "file-assistant": "other/cheap",
    "git-worker": "other/cheap",
}
PROFILE_PROMPTS = len(setup.SETUP.PROFILE_FIELDS)

# The model step asks once how to choose, then (per role or once) for a model.
USE_ONE, PER_ROLE, KEEP_CURRENT = 0, 1, 2


def frontmatter_model(text: str) -> str:
    front = text.split("\n---", 1)[0]
    lines = [line for line in front.splitlines() if line.startswith("model:")]
    assert len(lines) == 1, lines
    return lines[0].removeprefix("model:").strip()


class SetupFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.lib = self.tmp / "lib"
        self.project = self.tmp / "project"
        self.project.mkdir()

    def run_flow(self, prompt):
        ctx = Context(library=self.lib, width=80, height=24)
        with in_sandbox(self):
            return setup.flow(prompt, ctx)

    def setup_cmd(self, *args: str, **env: str | None):
        return self.run_cmd(
            [sys.executable, str(SETUP), str(self.project), "--library-dir", str(self.lib), *args],
            **env,
        )

    def roles(self):
        return setup.SETUP.load_roles(self.lib)

    def model_answers(self, **overrides):
        values = MODELS | overrides
        return [values[role["id"]] for role in self.roles()]

    def model_args(self, **overrides):
        values = MODELS | overrides
        args = []
        for role, model in values.items():
            args += ["--model", f"{role}={model}"]
        return args

    def full_texts(self, **overrides):
        """The project path, untouched profile defaults, then a model per role."""
        return [str(self.project), *[""] * PROFILE_PROMPTS, *self.model_answers(**overrides)]

    def cli_full_setup(self):
        run = self.setup_cmd("--yes", *self.model_args())
        self.assertEqual(run.code, 0, run.err)
        return run

    def read(self, relative):
        return (self.project / relative).read_text()

    # ---- parity with the CLI ------------------------------------------------

    def test_setup_with_the_same_choices_writes_the_same_files(self):
        self.cli_full_setup()
        expected = tree(self.project)
        shutil.rmtree(self.project)
        self.project.mkdir()

        prompt = FlowPrompter(selects=[PER_ROLE], texts=self.full_texts(), confirms=[True])
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)

        self.assertEqual(tree(self.project), expected)
        self.assertIn(("confirm", f"Write these files in {self.project}?", False), prompt.questions)

    def test_declining_the_review_writes_nothing(self):
        before = snapshot_tree(self.project)
        prompt = FlowPrompter(selects=[PER_ROLE], texts=self.full_texts(), confirms=[False])
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(snapshot_tree(self.project), before)
        self.assertEqual(prompt.summaries, ["Nothing written."])
        # The CLI's "not available" note is shown, and the query ran once.
        self.assertIn(
            (None, "(`opencode models` is not available; type model names yourself.)"),
            prompt.notes,
        )
        self.assertEqual([message for message, _ in prompt.spinners], ["Reading `opencode models`"])

    def test_a_missing_project_directory_is_refused_and_asked_again(self):
        missing = self.tmp / "missing"
        prompt = FlowPrompter(
            selects=[PER_ROLE],
            texts=[str(missing), str(self.project), *[""] * PROFILE_PROMPTS, *self.model_answers()],
            confirms=[False],
        )
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.run_flow(prompt)
        self.assertIn(
            (
                "Cannot set up roles",
                f"Refused: project directory not found: {missing}",
            ),
            prompt.notes,
        )
        self.assertEqual(
            [question for question in prompt.questions if question[0] == "text"][:2],
            [("text", "Project directory"), ("text", "Project directory")],
        )

    # ---- conflicts and --force ---------------------------------------------

    def test_a_conflict_shows_the_cli_text_and_offers_force_default_no(self):
        self.cli_full_setup()
        agent = self.project / ".opencode" / "agents" / "build.md"
        agent.write_text(agent.read_text() + "\nAlways run the slow tests too.\n")
        before = snapshot_tree(self.project)

        refusal = self.setup_cmd("--yes", *self.model_args()).err.strip()

        prompt = FlowPrompter(selects=[1, PER_ROLE], texts=self.full_texts(), confirms=[False])
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 1)
        self.assertIn(("Cannot set up roles", refusal), prompt.notes)
        self.assertIn(
            ("confirm", "Replace the conflicting files (--force)?", False), prompt.questions
        )
        self.assertEqual(snapshot_tree(self.project), before)

        prompt = FlowPrompter(selects=[1, PER_ROLE], texts=self.full_texts(), confirms=[True, True])
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(frontmatter_model(self.read(".opencode/agents/build.md")), MODELS["build"])
        self.assertIn(f"Wrote 1 files in {self.project}", prompt.summaries)

    def test_an_invalid_setup_json_is_a_hard_stop(self):
        (self.project / ".agents").mkdir()
        (self.project / ".agents" / "setup.json").write_text("{not json")
        before = snapshot_tree(self.project)
        refusal = self.setup_cmd("--yes", *self.model_args()).err.strip()

        prompt = FlowPrompter(texts=[str(self.project)])
        self.assertEqual(self.run_flow(prompt), 1)

        self.assertEqual(prompt.notes[-1], ("Cannot set up roles", refusal))
        self.assertEqual([q for q in prompt.questions if q[0] == "confirm"], [])
        self.assertEqual(snapshot_tree(self.project), before)

    # ---- models only and the model picker ----------------------------------

    def test_models_only_keeps_the_saved_profile(self):
        run = self.setup_cmd("--yes", "--set", "project_name=Saved", *self.model_args())
        self.assertEqual(run.code, 0, run.err)

        prompt = FlowPrompter(
            selects=[0, PER_ROLE],
            texts=[str(self.project), *self.model_answers(build="new/model#max")],
            confirms=[True],
        )
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)

        stored = json.loads(self.read(".agents/setup.json"))
        self.assertEqual(stored["profile"]["project_name"], "Saved")
        self.assertEqual(stored["roles"]["build"], "new/model#max")
        self.assertNotIn(
            "Project name", [question[1] for question in prompt.questions if question[0] == "text"]
        )

    def test_the_model_list_is_searchable_and_an_unlisted_model_needs_a_confirm(self):
        self.cli_full_setup()
        available = ["prov/strong", "prov/top", "other/cheap"]
        prompt = FlowPrompter(
            selects=[0, PER_ROLE, 0, 3, Cancel()],  # models only; a match; Type a model…; end
            texts=[str(self.project), "top", "", "unlisted/model", "prov/strong", ""],
            confirms=[False],
        )
        with mock.patch.object(setup.SETUP, "list_models", return_value=available):
            with self.assertRaises(Cancel):
                self.run_flow(prompt)

        first = [option.label for option in prompt.selects_shown[2]]
        self.assertEqual(first, ["prov/top", setup.TYPE_MODEL])
        # The role purpose rides in the select's message, not a separate note.
        orchestrator = self.roles()[0]
        self.assertIn(
            ("select", f"Model for {orchestrator['title']} ({orchestrator['purpose']})"),
            prompt.questions,
        )
        self.assertIn(
            ("confirm", "Not listed by `opencode models`. Use it anyway?", False),
            prompt.questions,
        )

    def test_one_model_for_all_roles(self):
        available = ["prov/strong", "prov/top"]
        prompt = FlowPrompter(
            selects=[USE_ONE, 0],
            texts=[str(self.project), *[""] * PROFILE_PROMPTS, "top"],
            confirms=[True],
        )
        with mock.patch.object(setup.SETUP, "list_models", return_value=available):
            self.assertEqual(self.run_flow(prompt), 0)

        stored = json.loads(self.read(".agents/setup.json"))
        self.assertEqual(set(stored["roles"].values()), {"prov/top"})
        # The mode select plus exactly one shared model select.
        self.assertEqual(len([q for q in prompt.questions if q[0] == "select"]), 2)
        self.assertEqual(
            [title for title, _ in prompt.notes if title in {r["title"] for r in self.roles()}],
            [],
        )

    def test_keeping_the_current_models_writes_nothing(self):
        self.cli_full_setup()
        prompt = FlowPrompter(selects=[0, KEEP_CURRENT], texts=[str(self.project)])
        with mock.patch.object(setup.SETUP, "list_models") as models:
            self.assertEqual(self.run_flow(prompt), 0)
        models.assert_not_called()  # keeping them needs no model list
        self.assertEqual(prompt.summaries[0], f"Already up to date: {self.project}")

    def test_profile_values_are_stripped_like_the_cli(self):
        prompt = FlowPrompter(
            selects=[PER_ROLE],
            texts=[
                str(self.project),
                "  Shop  ",
                *[""] * (PROFILE_PROMPTS - 1),
                *self.model_answers(),
            ],
            confirms=[True],
        )
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(json.loads(self.read(".agents/setup.json"))["profile"]["project_name"], "Shop")

    # ---- merges and the review ---------------------------------------------

    def test_merging_into_existing_files_matches_the_cli(self):
        cli_project = self.tmp / "cli" / "project"
        flow_project = self.tmp / "flow" / "project"
        for project in (cli_project, flow_project):
            (project / ".opencode").mkdir(parents=True)
            (project / ".opencode" / "opencode.json").write_text(
                json.dumps({"instructions": ["docs/x.md"], "theme": "dark"}) + "\n"
            )
            (project / "CLAUDE.md").write_text("# Rules\nBe careful.\n")

        run = self.run_cmd(
            [sys.executable, str(SETUP), str(cli_project), "--library-dir", str(self.lib),
             "--yes", *self.model_args()]
        )
        self.assertEqual(run.code, 0, run.err)

        prompt = FlowPrompter(
            selects=[PER_ROLE],
            texts=[str(flow_project), *[""] * PROFILE_PROMPTS, *self.model_answers()],
            confirms=[True],
        )
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)

        self.assertEqual(tree(flow_project), tree(cli_project))
        review = [message for title, message in prompt.notes if title == "Set up this project?"][0]
        self.assertIn("merge: .opencode/opencode.json", review)
        self.assertIn("merge: CLAUDE.md", review)

    def test_the_review_lists_up_to_date_files(self):
        self.cli_full_setup()
        (self.project / ".opencode" / "agents" / "reviewer.md").unlink()

        prompt = FlowPrompter(selects=[1, PER_ROLE], texts=self.full_texts(), confirms=[False])
        with mock.patch.object(setup.SETUP, "list_models", return_value=None):
            self.assertEqual(self.run_flow(prompt), 0)

        review = [message for title, message in prompt.notes if title == "Set up this project?"][0]
        self.assertIn("up-to-date: .agents/setup.json", review)
        self.assertIn("create: .opencode/agents/reviewer.md", review)


if __name__ == "__main__":
    unittest.main()
