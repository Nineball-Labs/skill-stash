"""The Save a skill flow: single path, discovery checklist and CLI parity."""

import io
import json
import os
import unittest

from helpers import (
    FakeKeys,
    FlowPrompter,
    SandboxCase,
    add_scripts_path,
    in_sandbox,
    snapshot_tree,
    tree,
)

add_scripts_path()

from stash_flows import save  # noqa: E402
from stash_flows.menu import Context  # noqa: E402
from stash_prompt.keys import Key  # noqa: E402
from stash_prompt.prompter import Prompter  # noqa: E402
from stash_prompt.theme import Theme  # noqa: E402
from stash_prompt.widgets import Writer  # noqa: E402


class SaveFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.library = self.tmp / "library"
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)
        os.umask(0o077)  # the interactive entry sets this; flows inherit it

    def run_flow(self, prompt):
        ctx = Context(library=self.library, width=80, height=24)
        with in_sandbox(self):
            return save.flow(prompt, ctx)

    def test_save_flow_matches_the_cli(self):
        skill = self.make_skill(self.tmp / "src")
        (skill / ".env").write_text("A=1\n")
        (skill / "refs").mkdir()
        (skill / "refs" / "notes.md").write_text("notes\n")

        prompt = FlowPrompter(texts=[str(skill), "", ""], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)

        cli_library = self.tmp / "cli-library"
        run = self.save_skill(str(skill), "--library-dir", str(cli_library))
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(
            json.loads((self.library / "catalog.json").read_text()),
            json.loads((cli_library / "catalog.json").read_text()),
        )
        self.assertEqual(tree(self.library), tree(cli_library))
        # Outcome lines are the CLI's own, unchanged (modulo the library path).
        self.assertEqual(
            [line.replace(str(self.library), "<library>") for line in prompt.summaries],
            [line.replace(str(cli_library), "<library>") for line in run.out.splitlines()],
        )

    def test_no_confirm_writes_nothing(self):
        self.make_skill(self.tmp / "src")
        before = snapshot_tree(self.tmp)
        skill = self.tmp / "src" / "demo-skill"
        prompt = FlowPrompter(texts=[str(skill), "", ""], confirms=[False])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(snapshot_tree(self.tmp), before)
        self.assertFalse(self.library.exists())

    def test_duplicate_save_shows_the_cli_refusal_and_returns_1(self):
        skill = self.make_skill(self.tmp / "src")
        self.assertEqual(self.save_skill(str(skill), "--library-dir", str(self.library)).code, 0)
        before = snapshot_tree(self.library)
        prompt = FlowPrompter(texts=[str(skill), "", ""])
        self.assertEqual(self.run_flow(prompt), 1)
        destination = self.library / "skills" / "demo-skill"
        self.assertEqual(prompt.notes[-1], ("Refused", f"Refused: {destination} already exists"))
        self.assertEqual(snapshot_tree(self.library), before)

    def test_credentialed_skill_shows_the_cli_text_and_returns_1(self):
        skill = self.make_skill(self.tmp / "src")
        (skill / "run.sh").write_text("TOKEN=ghp_" + "a" * 30 + "\n")
        prompt = FlowPrompter(texts=[str(skill), "", ""])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertEqual(
            prompt.notes[-1], ("Refused", "Refused skill: possible inline credential in run.sh")
        )
        self.assertFalse(self.library.exists())

    def test_missing_skill_md_reports_the_cli_wording(self):
        folder = self.tmp / "plain"
        folder.mkdir()
        prompt = FlowPrompter(texts=[str(folder)])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertEqual(
            prompt.notes[-1],
            ("Cannot save", "skill must be a directory containing SKILL.md"),
        )
        self.assertFalse(self.library.exists())

    def test_discovery_finds_home_and_cwd_skills_once(self):
        home_skill = self.make_skill(self.home / ".claude" / "skills", "from-home")
        self.make_skill(self.cwd / ".agents" / "skills", "from-cwd")
        duplicate = self.home / ".agents" / "skills" / "from-home"
        duplicate.parent.mkdir(parents=True)
        os.symlink(home_skill, duplicate)
        with in_sandbox(self):
            found = save.discover_skills()
        names = [path.name for path in found]
        self.assertEqual(names.count("from-home"), 1)
        self.assertIn("from-cwd", names)

    def test_checklist_marks_already_saved_and_offers_other_path(self):
        installed = self.make_skill(self.home / ".claude" / "skills", "saved-one")
        self.assertEqual(
            self.save_skill(str(installed), "--library-dir", str(self.library)).code, 0
        )
        prompt = FlowPrompter(texts=[""], multis=[[]])
        self.assertEqual(self.run_flow(prompt), 0)
        options = dict(prompt.menus[0])
        self.assertIn("already saved", options["saved-one"])
        self.assertEqual(list(options)[-1], "Other path…")

    def test_other_path_option_saves_what_was_typed(self):
        skill = self.make_skill(self.tmp / "src")
        prompt = FlowPrompter(texts=["", str(skill)], multis=[[0]], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertTrue((self.library / "skills" / "demo-skill" / "SKILL.md").is_file())

    def test_checklist_saves_every_selected_skill(self):
        self.make_skill(self.home / ".claude" / "skills", "alpha")
        self.make_skill(self.home / ".claude" / "skills", "beta")
        prompt = FlowPrompter(texts=[""], multis=[[0, 1]], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        names = sorted(
            item["name"] for item in json.loads((self.library / "catalog.json").read_text())["skills"]
        )
        self.assertEqual(names, ["alpha", "beta"])

    def test_one_refusal_does_not_stop_the_rest(self):
        self.make_skill(self.home / ".claude" / "skills", "good")
        bad = self.make_skill(self.home / ".claude" / "skills", "bad")
        (bad / "run.sh").write_text("TOKEN=ghp_" + "a" * 30 + "\n")
        prompt = FlowPrompter(texts=[""], multis=[[0, 1]], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertTrue((self.library / "skills" / "good" / "SKILL.md").is_file())
        self.assertFalse((self.library / "skills" / "bad").exists())
        self.assertIn("Saved 1 of 2 skills.", prompt.summaries)

    def test_source_and_install_to_are_recorded(self):
        skill = self.make_skill(self.tmp / "src")
        prompt = FlowPrompter(
            texts=[str(skill), "https://example.com/r", "~/custom"],
            confirms=[True],
        )
        self.assertEqual(self.run_flow(prompt), 0)
        record = json.loads((self.library / "catalog.json").read_text())["skills"][0]
        self.assertEqual(record["source"], "https://example.com/r")
        self.assertEqual(record["install_to"], "~/custom")

    def test_key_feed_drives_one_checklist_end_to_end(self):
        self.make_skill(self.home / ".claude" / "skills", "fed-skill")
        stream = io.StringIO()
        prompt = Prompter(
            FakeKeys(Key("enter"), Key("space", " "), Key("enter"), Key("enter")),
            Writer(stream),
            Theme(),
            width=80,
            height=24,
        )
        ctx = Context(library=self.library, width=80, height=24)
        with in_sandbox(self):
            code = save.flow(prompt, ctx)
        self.assertEqual(code, 0)
        self.assertTrue((self.library / "skills" / "fed-skill" / "SKILL.md").is_file())
        output = stream.getvalue()
        self.assertIn("Save these skills?", output)
        self.assertIn("Save 1 skill to the library?", output)
        self.assertIn("Saved 1 of 1 skills.", output)


if __name__ == "__main__":
    unittest.main()
