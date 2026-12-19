"""The Create/edit/install preset flow: membership editing and install preflight."""

import json
import os
import shutil
import unittest
from pathlib import Path

from helpers import (
    FlowPrompter,
    SandboxCase,
    add_scripts_path,
    in_sandbox,
    snapshot_tree,
    tree,
)

add_scripts_path()

import stash_common as common  # noqa: E402
from stash_flows import presets  # noqa: E402
from stash_flows.menu import Context  # noqa: E402
from stash_prompt.widgets import Cancel  # noqa: E402

INSTALL_ACTION = presets.ACTIONS.index("Install")
EDIT_ACTION = presets.ACTIONS.index("Edit members")
DELETE_ACTION = presets.ACTIONS.index("Delete preset")
BACK_ACTION = presets.ACTIONS.index("Back")


def normalized(catalog: dict, target: Path) -> dict:
    """A catalog with one install target written as <target>, for comparison."""
    data = json.loads(json.dumps(catalog))
    for preset in data["presets"]:
        for install in preset.get("installs", []):
            if "skills_to" in install:
                install["skills_to"] = install["skills_to"].replace(str(target), "<target>")
    return data


class PresetFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.lib = self.tmp / "lib"
        self.target = self.tmp / "targets" / "claude"
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)
        os.umask(0o077)  # the interactive entry sets this; flows inherit it

    def run_flow(self, prompt):
        ctx = Context(library=self.lib, width=80, height=24)
        with in_sandbox(self):
            return presets.flow(prompt, ctx)

    def catalog(self, library: Path | None = None) -> dict:
        return json.loads(((library or self.lib) / "catalog.json").read_text())

    def stash_skill(self, name="alpha", body="# Demo\n"):
        skill = self.make_skill(self.tmp / "src", name, body)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def save_settings(self, name="claude-global", content='{"theme": "dark"}\n'):
        live = self.home / ".claude" / "settings.json"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text(content)
        run = self.import_settings(str(live), "--name", name, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def add_preset(self, name="front", skills=("alpha",), settings=()):
        args = ["add", name, *skills]
        for setting in settings:
            args += ["--settings", setting]
        run = self.preset(*args, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    # ---- creating and the preset list ---------------------------------------

    def test_create_matches_the_cli_add(self):
        self.stash_skill("alpha")
        self.stash_skill("beta")
        self.save_settings()
        cli_lib = self.tmp / "cli-lib"
        shutil.copytree(self.lib, cli_lib)

        prompt = FlowPrompter(
            selects=[0, Cancel()],  # the only entry is Create, then leave the list
            texts=["frontend"],
            multis=[[0, 1, 2]],
            confirms=[True],
        )
        self.assertEqual(self.run_flow(prompt), 0)

        run = self.preset(
            "add", "frontend", "alpha", "beta", "--settings", "claude-global",
            "--library-dir", str(cli_lib),
        )
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(self.catalog(self.lib), self.catalog(cli_lib))
        self.assertEqual(prompt.summaries, ["Created preset frontend: 2 skills, 1 settings"])

    def test_create_with_no_members_shows_the_cli_empty_refusal(self):
        self.stash_skill("alpha")  # something to pick, but nothing picked
        prompt = FlowPrompter(selects=[0, Cancel()], texts=["frontend"], multis=[[]])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertIn(
            ("Cannot create preset", f"Refused: {presets.PRESET.empty_problem('frontend')}"),
            prompt.notes,
        )
        self.assertEqual(self.catalog()["presets"], [])

    def test_create_with_an_empty_library_says_so(self):
        prompt = FlowPrompter(selects=[0, Cancel()], texts=["frontend"])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertIn(("Cannot create preset", "nothing saved in the library yet"), prompt.notes)
        self.assertFalse(self.lib.exists())

    def test_create_with_an_existing_name_is_refused_and_asked_again(self):
        self.stash_skill("alpha")
        self.add_preset()
        prompt = FlowPrompter(
            selects=[1, Cancel()], texts=["front", "other"], multis=[[0]]
        )
        self.assertEqual(self.run_flow(prompt), 0)

        self.assertIn(
            (
                "Cannot create preset",
                "Refused: a preset named 'front' already exists; "
                "pick it from the list and use Edit members.",
            ),
            prompt.notes,
        )
        self.assertEqual(
            [question for question in prompt.questions if question[0] == "text"],
            [("text", "Preset name"), ("text", "Preset name")],
        )
        names = sorted(preset["name"] for preset in self.catalog()["presets"])
        self.assertEqual(names, ["front", "other"])

    def test_invalid_name_is_refused_and_asked_again(self):
        prompt = FlowPrompter(selects=[0, Cancel()], texts=["BAD NAME", "frontend"], multis=[[]])
        self.run_flow(prompt)
        self.assertIn(
            ("Cannot use that name", f"Refused: {presets.PRESET.name_problem('BAD NAME')}"),
            prompt.notes,
        )
        self.assertEqual(
            [question for question in prompt.questions if question[0] == "text"],
            [("text", "Preset name"), ("text", "Preset name")],
        )

    def test_preset_list_shows_counts_and_a_recorded_location(self):
        self.stash_skill("alpha")
        self.add_preset()
        self.preset("install", "front", "--to", str(self.target), "--library-dir", str(self.lib))
        prompt = FlowPrompter(selects=[Cancel()])
        self.assertEqual(self.run_flow(prompt), 0)
        options = prompt.selects_shown[0]
        self.assertEqual(options[0].label, "front")
        self.assertIn("1 skills, 0 settings", options[0].hint)
        self.assertIn(str(self.target), options[0].hint)
        self.assertEqual(options[-1].label, presets.CREATE)

    def test_detail_shows_the_cli_show_lines(self):
        self.stash_skill("alpha")
        self.save_settings()
        self.add_preset(settings=["claude-global"])
        shown = self.preset("show", "front", "--library-dir", str(self.lib))
        self.assertEqual(shown.code, 0, shown.err)
        prompt = FlowPrompter(selects=[0, BACK_ACTION, Cancel()])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(prompt.notes[0], ("Preset", shown.out.strip()))

    # ---- editing members ----------------------------------------------------

    def test_edit_prechecks_members_and_adds_the_selected_ones(self):
        self.stash_skill("alpha")
        self.stash_skill("beta")
        self.add_preset()
        prompt = FlowPrompter(selects=[0, EDIT_ACTION, Cancel()], multis=[[0, 1]])
        self.assertEqual(self.run_flow(prompt), 0)

        self.assertEqual(prompt.checked[0], [0])  # alpha was already a member
        self.assertEqual(
            prompt.menus[0],
            [("alpha", "skill"), ("beta", "skill")],
        )
        self.assertEqual(self.catalog()["presets"][0]["skills"], ["alpha", "beta"])
        self.assertEqual(prompt.summaries, ["Updated preset front: 2 skills, 0 settings"])

    def test_removing_the_last_member_is_explicit_and_defaults_to_no(self):
        self.stash_skill("alpha")
        self.add_preset()
        before = snapshot_tree(self.lib)
        prompt = FlowPrompter(selects=[0, EDIT_ACTION, Cancel()], multis=[[]])
        self.run_flow(prompt)

        self.assertIn(
            ("confirm", "Remove preset 'front' together with its install records?", False),
            prompt.questions,
        )
        self.assertEqual(snapshot_tree(self.lib), before)
        self.assertEqual(prompt.summaries, ["Nothing changed."])

    def test_removing_the_last_member_yes_removes_the_preset(self):
        self.stash_skill("alpha")
        self.add_preset()
        prompt = FlowPrompter(selects=[0, EDIT_ACTION, Cancel()], multis=[[]], confirms=[True])
        self.run_flow(prompt)
        self.assertEqual(self.catalog()["presets"], [])
        self.assertEqual(
            prompt.summaries, ["Removed preset front together with its install records"]
        )

    def test_swapping_the_last_member_keeps_the_preset_and_summarizes_once(self):
        self.stash_skill("alpha")
        self.stash_skill("beta")
        self.add_preset()
        self.preset("install", "front", "--to", str(self.target), "--library-dir", str(self.lib))

        prompt = FlowPrompter(selects=[0, EDIT_ACTION, Cancel()], multis=[[1]], confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)

        entry = self.catalog()["presets"][0]
        self.assertEqual(entry["skills"], ["beta"])
        self.assertTrue(entry["installs"], "the install records must survive the swap")
        # One line for the final entry: not the add's intermediate 2-skills count.
        self.assertEqual(prompt.summaries, ["Updated preset front: 1 skills, 0 settings"])

    def test_delete_preset_defaults_to_no(self):
        self.stash_skill("alpha")
        self.add_preset()
        before = snapshot_tree(self.lib)
        prompt = FlowPrompter(selects=[0, DELETE_ACTION, Cancel()])
        self.run_flow(prompt)
        self.assertIn(
            ("confirm", "Remove preset 'front' together with its install records?", False),
            prompt.questions,
        )
        self.assertEqual(snapshot_tree(self.lib), before)

        prompt = FlowPrompter(selects=[0, DELETE_ACTION, Cancel()], confirms=[True])
        self.run_flow(prompt)
        self.assertEqual(self.catalog()["presets"], [])

    # ---- install ------------------------------------------------------------

    def test_install_matches_the_cli(self):
        self.stash_skill("alpha")
        self.save_settings()
        self.add_preset(settings=["claude-global"])
        cli_lib = self.tmp / "cli-lib"
        shutil.copytree(self.lib, cli_lib)
        flow_target = self.tmp / "flow-target"
        cli_target = self.tmp / "cli-target"

        prompt = FlowPrompter(
            selects=[0, INSTALL_ACTION, Cancel()], texts=[str(flow_target)], confirms=[True]
        )
        self.assertEqual(self.run_flow(prompt), 0)
        run = self.preset(
            "install", "front", "--to", str(cli_target), "--library-dir", str(cli_lib)
        )
        self.assertEqual(run.code, 0, run.err)

        self.assertEqual(tree(flow_target), tree(cli_target))
        self.assertEqual(
            normalized(self.catalog(self.lib), flow_target),
            normalized(self.catalog(cli_lib), cli_target),
        )
        self.assertEqual(
            [line.replace(str(flow_target), "<target>") for line in prompt.summaries],
            [line.replace(str(cli_target), "<target>") for line in run.out.splitlines()],
        )
        review = [message for title, message in prompt.notes if title == "Install this preset?"][0]
        self.assertIn(f"✔ alpha → {common.tilde(flow_target / 'alpha')}", review)
        # The settings file is already live: the review marks it as replaced.
        self.assertIn("▲ claude-global → ~/.claude/settings.json (replace)", review)

    def test_declining_at_the_install_review_writes_nothing(self):
        self.stash_skill("alpha")
        self.add_preset()
        before = snapshot_tree(self.tmp)
        prompt = FlowPrompter(
            selects=[0, INSTALL_ACTION, Cancel()],
            texts=[str(self.target)],
            confirms=[False],  # the review confirm defaults to No
        )
        self.run_flow(prompt)
        self.assertEqual(snapshot_tree(self.tmp), before)
        self.assertEqual(prompt.summaries, ["Nothing installed."])

    def test_install_conflict_offers_force_only_after_a_confirm_default_no(self):
        self.stash_skill("alpha")
        self.add_preset()
        self.preset("install", "front", "--to", str(self.target), "--library-dir", str(self.lib))
        before = snapshot_tree(self.tmp)

        prompt = FlowPrompter(
            selects=[0, INSTALL_ACTION, Cancel()], texts=[str(self.target)], confirms=[False]
        )
        self.run_flow(prompt)
        self.assertEqual(snapshot_tree(self.tmp), before)
        self.assertEqual(prompt.summaries, ["Nothing installed."])
        self.assertIn(
            ("confirm", "Replace what already exists at those destinations?", False),
            prompt.questions,
        )

        refusal = self.preset(
            "install", "front", "--to", str(self.target), "--library-dir", str(self.lib)
        ).err.strip()
        self.assertTrue(refusal.startswith("Refused: destination already exists"))
        self.assertEqual(prompt.notes[-1], ("Cannot install", refusal))

    def test_install_conflict_forced_replaces_the_destination(self):
        self.stash_skill("alpha")
        self.add_preset()
        self.preset("install", "front", "--to", str(self.target), "--library-dir", str(self.lib))
        (self.target / "alpha" / "SKILL.md").write_text("# edited\n")

        prompt = FlowPrompter(
            selects=[0, INSTALL_ACTION, Cancel()], texts=[str(self.target)], confirms=[True, True]
        )
        self.run_flow(prompt)
        self.assertEqual((self.target / "alpha" / "SKILL.md").read_text(), "# Demo\n")
        self.assertEqual(
            [question[2] for question in prompt.questions if question[0] == "confirm"],
            [False, False],
        )
        self.assertIn(f"Installed 1 skills into {self.target}", prompt.summaries)

    def test_forced_install_matches_the_cli(self):
        self.stash_skill("alpha")
        self.add_preset()
        cli_lib = self.tmp / "cli-lib"
        shutil.copytree(self.lib, cli_lib)
        flow_target = self.tmp / "flow-target"
        cli_target = self.tmp / "cli-target"
        for target in (flow_target, cli_target):
            (target / "alpha").mkdir(parents=True)
            (target / "alpha" / "SKILL.md").write_text("old\n")

        prompt = FlowPrompter(
            selects=[0, INSTALL_ACTION, Cancel()],
            texts=[str(flow_target)],
            confirms=[True, True],  # replace the conflict, then install
        )
        self.assertEqual(self.run_flow(prompt), 0)
        run = self.preset(
            "install", "front", "--to", str(cli_target), "--force", "--library-dir", str(cli_lib)
        )
        self.assertEqual(run.code, 0, run.err)

        self.assertEqual(tree(flow_target), tree(cli_target))
        self.assertEqual(
            normalized(self.catalog(self.lib), flow_target),
            normalized(self.catalog(cli_lib), cli_target),
        )
        self.assertEqual(
            [line.replace(str(flow_target), "<target>") for line in prompt.summaries],
            [line.replace(str(cli_target), "<target>") for line in run.out.splitlines()],
        )
        review = [message for title, message in prompt.notes if title == "Install this preset?"][0]
        self.assertIn(
            f"▲ alpha → {common.tilde(flow_target / 'alpha')} (replace)", review
        )

    def test_settings_only_install_matches_the_cli(self):
        self.save_settings()
        self.add_preset(name="env", skills=(), settings=["claude-global"])
        cli_lib = self.tmp / "cli-lib"
        shutil.copytree(self.lib, cli_lib)
        target = self.tmp / "target"

        prompt = FlowPrompter(selects=[0, INSTALL_ACTION, Cancel()], texts=[str(target)],
                              confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        run = self.preset("install", "env", "--to", str(target), "--library-dir", str(cli_lib))
        self.assertEqual(run.code, 0, run.err)

        self.assertEqual(self.catalog(self.lib), self.catalog(cli_lib))
        self.assertEqual(prompt.summaries, run.out.splitlines())
        review = [message for title, message in prompt.notes if title == "Install this preset?"][0]
        # The settings file is already live: the review marks it as replaced.
        self.assertIn("▲ claude-global → ~/.claude/settings.json (replace)", review)

    def test_install_missing_member_shows_the_cli_refusal_and_writes_nothing(self):
        self.stash_skill("alpha")
        self.add_preset()
        data = self.catalog()
        data["presets"][0]["skills"].append("gamma")
        (self.lib / "catalog.json").write_text(json.dumps(data))
        before = snapshot_tree(self.lib)

        prompt = FlowPrompter(selects=[0, INSTALL_ACTION, Cancel()], texts=[str(self.target)])
        self.run_flow(prompt)
        refusal = self.preset(
            "install", "front", "--to", str(self.target), "--library-dir", str(self.lib)
        ).err.strip()
        self.assertEqual(prompt.notes[-1], ("Cannot install", refusal))
        self.assertIn("skill: gamma", refusal)
        self.assertEqual(snapshot_tree(self.lib), before)
        self.assertFalse(self.target.exists())

    def test_install_missing_saved_content_shows_the_cli_refusal(self):
        self.stash_skill("alpha")
        self.add_preset()
        shutil.rmtree(self.lib / "skills" / "alpha")
        prompt = FlowPrompter(selects=[0, INSTALL_ACTION, Cancel()], texts=[str(self.target)])
        self.run_flow(prompt)
        refusal = self.preset(
            "install", "front", "--to", str(self.target), "--library-dir", str(self.lib)
        ).err.strip()
        self.assertEqual(prompt.notes[-1], ("Cannot install", refusal))
        self.assertIn("skill content: alpha", refusal)
        self.assertFalse(self.target.exists())

    def test_a_blank_target_is_refused_and_asked_again(self):
        self.stash_skill("alpha")
        self.add_preset()
        prompt = FlowPrompter(
            selects=[0, INSTALL_ACTION, Cancel()], texts=["", str(self.target)], confirms=[False]
        )
        self.run_flow(prompt)
        self.assertEqual(
            [question for question in prompt.questions if question[0] == "text"],
            [("text", "Install skills into"), ("text", "Install skills into")],
        )
        self.assertIn(
            ("Cannot install", "Refused: install target must not be empty"), prompt.notes
        )
        self.assertFalse(self.target.exists())

    def test_a_target_that_is_a_file_shows_the_cli_refusal(self):
        self.stash_skill("alpha")
        self.add_preset()
        self.target.parent.mkdir(parents=True)
        self.target.write_text("not a directory")
        prompt = FlowPrompter(selects=[0, INSTALL_ACTION, Cancel()], texts=[str(self.target)])
        self.run_flow(prompt)
        self.assertEqual(
            prompt.notes[-1],
            ("Cannot install", f"Refused: install target is not a directory: {self.target}"),
        )


if __name__ == "__main__":
    unittest.main()
