"""The Browse/show/remove flow: grouped list, CLI-parity show, removals."""

import json
import os
import shutil
import unittest

from helpers import FlowPrompter, SandboxCase, add_scripts_path, in_sandbox, snapshot_tree

add_scripts_path()

from stash_flows import library  # noqa: E402
from stash_flows.menu import Context  # noqa: E402
from stash_prompt.widgets import Cancel  # noqa: E402

REMOVE_QUESTION = (
    "Remove skill 'alpha' from the library? Installed copies are not touched."
)


class LibraryFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.lib = self.tmp / "lib"
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)
        os.umask(0o077)  # the interactive entry sets this; flows inherit it

    def run_flow(self, prompt):
        """Run the flow; Esc at the item list returns None like the menu sees it."""
        ctx = Context(library=self.lib, width=80, height=24)
        with in_sandbox(self):
            try:
                return library.flow(prompt, ctx)
            except Cancel:
                return None

    def stash_skill(self, name="alpha", body="# Alpha\nUseful alpha skill.\n"):
        skill = self.make_skill(self.tmp / "src", name, body)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        return skill

    def stash_settings(self, name="claude-global", content='{"theme": "dark"}\n'):
        live = self.home / ".claude" / "settings.json"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text(content)
        run = self.import_settings(str(live), "--name", name, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def catalog(self) -> dict:
        return json.loads((self.lib / "catalog.json").read_text())

    # ---- the item list ----------------------------------------------------

    def test_browse_lists_skills_then_settings_with_kind_and_location(self):
        self.stash_skill()
        self.stash_settings()
        prompt = FlowPrompter(selects=[Cancel()])
        self.assertIsNone(self.run_flow(prompt))

        options = prompt.selects_shown[0]
        self.assertEqual([option.label for option in options], ["alpha", "claude-global"])
        self.assertEqual(options[0].hint, f"skill  {self.tmp / 'src' / 'alpha'}")
        self.assertEqual(options[1].hint, "setting  ~/.claude/settings.json")

    def test_a_name_saved_twice_is_two_distinguishable_options(self):
        self.stash_skill("same")
        self.stash_settings(name="same")
        prompt = FlowPrompter(selects=[1, 2, Cancel()])  # the setting, then Back
        self.assertIsNone(self.run_flow(prompt))

        options = prompt.selects_shown[0]
        self.assertEqual([option.label for option in options], ["same", "same"])
        self.assertTrue(options[0].hint.startswith("skill  "))
        self.assertTrue(options[1].hint.startswith("setting  "))
        self.assertIn("setting: same", prompt.notes[-1][1])

    def test_empty_library_shows_the_cli_message_and_returns(self):
        prompt = FlowPrompter()
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(prompt.notes, [("Library", library.EMPTY)])
        self.assertEqual(prompt.selects_shown, [])

    def test_the_empty_message_is_the_cli_text(self):
        run = self.library_cmd("list", "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(run.out.strip(), library.EMPTY)

    def test_an_unreadable_catalog_is_reported(self):
        self.lib.mkdir(parents=True)
        (self.lib / "catalog.json").write_text("{not json")
        prompt = FlowPrompter()
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertEqual(prompt.notes[-1][0], "Cannot read the library")
        self.assertTrue(prompt.notes[-1][1].startswith("Refused: invalid catalog"))

    def test_escape_in_the_detail_returns_to_the_item_list(self):
        self.stash_skill()
        prompt = FlowPrompter(selects=[0, Cancel(), Cancel()])
        self.assertIsNone(self.run_flow(prompt))
        self.assertEqual(len(prompt.selects_shown), 3)
        self.assertEqual(prompt.selects_shown[1], ["Show content", "Remove", "Back"])
        self.assertEqual(prompt.selects_shown[2], prompt.selects_shown[0])

    # ---- show -------------------------------------------------------------

    def test_show_displays_exactly_the_cli_show_output(self):
        self.stash_skill(body="# Alpha\nfirst line\n\nthird line\n")
        expected = self.library_cmd("show", "alpha", "--library-dir", str(self.lib)).out
        prompt = FlowPrompter(selects=[0, 0, 2, Cancel()])  # item, content, Back
        self.assertIsNone(self.run_flow(prompt))

        lines = expected.splitlines()
        self.assertEqual(prompt.notes[-1], ("Saved item", "\n".join(lines[:4])))
        self.assertEqual(prompt.summaries, lines[4:])

    def test_long_content_is_capped_with_a_pointer_to_the_cli(self):
        self.stash_skill(body="\n".join(f"line {index}" for index in range(100)) + "\n")
        prompt = FlowPrompter(selects=[0, 0, 2, Cancel()])
        self.assertIsNone(self.run_flow(prompt))

        self.assertEqual(len(prompt.summaries), 20)  # height 24 minus the chrome
        self.assertEqual(
            prompt.notes[-1][1], "81 more lines - run: stash-skill show alpha --kind skill"
        )

    # ---- remove -----------------------------------------------------------

    def test_remove_no_leaves_the_library_unchanged(self):
        self.stash_skill()
        before = snapshot_tree(self.lib)
        prompt = FlowPrompter(selects=[0, 1, Cancel()], confirms=[False])
        self.assertIsNone(self.run_flow(prompt))
        self.assertEqual(snapshot_tree(self.lib), before)
        self.assertEqual(prompt.summaries, ["Nothing removed."])
        self.assertIn(("confirm", REMOVE_QUESTION, False), prompt.questions)

    def test_remove_yes_deletes_files_and_the_catalog_entry(self):
        self.stash_skill()
        prompt = FlowPrompter(selects=[0, 1], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)  # the list is empty afterwards
        self.assertFalse((self.lib / "skills" / "alpha").exists())
        self.assertEqual(self.catalog()["skills"], [])
        self.assertEqual(prompt.summaries, ["Removed skill 'alpha' from the library."])

    def test_preset_referenced_item_refuses_and_offers_force_only_after(self):
        self.stash_skill()
        self.assertEqual(
            self.preset("add", "front", "alpha", "--library-dir", str(self.lib)).code, 0
        )
        refusal = self.library_cmd(
            "remove", "alpha", "--library-dir", str(self.lib)
        ).err.strip()
        before = snapshot_tree(self.lib)
        prompt = FlowPrompter(selects=[0, 1, Cancel()], confirms=[False])
        self.assertIsNone(self.run_flow(prompt))

        self.assertEqual(prompt.notes[-1], ("Cannot remove", refusal))
        self.assertIn("--force", refusal)
        confirms = [question for question in prompt.questions if question[0] == "confirm"]
        self.assertEqual(
            confirms,
            [("confirm", "Remove it anyway? Presets that use it will report it missing.", False)],
        )
        self.assertEqual(snapshot_tree(self.lib), before)
        self.assertTrue((self.lib / "skills" / "alpha").exists())

    def test_force_removes_and_warns_about_the_preset(self):
        self.stash_skill()
        self.assertEqual(
            self.preset("add", "front", "alpha", "--library-dir", str(self.lib)).code, 0
        )
        prompt = FlowPrompter(selects=[0, 1], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        # The force confirm answered the removal question too: only one confirm.
        self.assertEqual(len([q for q in prompt.questions if q[0] == "confirm"]), 1)
        self.assertFalse((self.lib / "skills" / "alpha").exists())
        self.assertEqual(self.catalog()["skills"], [])
        self.assertIn("Removed skill 'alpha' from the library.", prompt.summaries)
        self.assertIn(
            "Preset(s) front still reference 'alpha'; they will report it missing.",
            prompt.summaries,
        )

    def test_a_non_preset_refusal_does_not_offer_force(self):
        self.stash_skill()
        saved = self.lib / "skills" / "alpha"
        outside = self.tmp / "outside-alpha"
        saved.rename(outside)
        os.symlink(outside, saved)
        prompt = FlowPrompter(selects=[0, 1, Cancel()])
        self.assertIsNone(self.run_flow(prompt))
        self.assertEqual(prompt.notes[-1][0], "Cannot remove")
        self.assertIn("Refused: saved path is a symlink", prompt.notes[-1][1])
        self.assertEqual([q for q in prompt.questions if q[0] == "confirm"], [])

    def test_a_setting_is_removed(self):
        self.stash_settings()
        prompt = FlowPrompter(selects=[0, 1], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(self.catalog()["assets"], [])
        self.assertIn("Removed setting 'claude-global' from the library.", prompt.summaries)
        self.assertFalse((self.lib / "config" / "claude-global.json").exists())

    def test_missing_saved_file_still_cleans_the_catalog_entry(self):
        self.stash_skill()
        shutil.rmtree(self.lib / "skills" / "alpha")
        prompt = FlowPrompter(selects=[0, 1], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertIn(
            f"Note: the saved files for 'alpha' are already gone: {self.lib / 'skills' / 'alpha'}",
            prompt.summaries,
        )
        self.assertEqual(self.catalog()["skills"], [])


if __name__ == "__main__":
    unittest.main()
