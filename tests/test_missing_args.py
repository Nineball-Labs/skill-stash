"""Missing-argument prompting: only a missing required input opens a flow.

A terminal is simulated by patching ``available`` and ``Terminal`` and giving
the flow a scripted prompter; everything still runs in the sandbox, so the
flows read and write the temporary library for real.
"""

import argparse
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

from helpers import FlowPrompter, SandboxCase, add_scripts_path, in_sandbox

add_scripts_path()

import stash_bridge as bridge  # noqa: E402
import stash_common as common  # noqa: E402
from stash_prompt import usage  # noqa: E402
from stash_prompt.widgets import Cancel, Interrupt  # noqa: E402

LIBRARY = bridge.load("stash_cli_library")
PRESET = bridge.load("stash_cli_preset")
IMPORT = bridge.load("stash_cli_import_settings")
SAVE = bridge.load("stash_cli_save_skill")
SETUP = bridge.load("stash_cli_setup")


class MissingArgsTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.lib = self.tmp / "lib"
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)

    # ---- helpers ----------------------------------------------------------

    def call(self, module, argv, prompt):
        """Run module.main(argv) on a simulated terminal; returns (code, out, err)."""
        out, err = io.StringIO(), io.StringIO()
        layers = [
            mock.patch.object(usage, "available", return_value=True),
            mock.patch.object(usage, "Terminal", contextlib.nullcontext),
            mock.patch.object(usage, "_prompter", return_value=prompt),
            in_sandbox(self),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ]
        with contextlib.ExitStack() as stack:
            for layer in layers:
                stack.enter_context(layer)
            code = module.main(argv)
        return code, out.getvalue(), err.getvalue()

    def stash_skill(self, name="alpha"):
        skill = self.make_skill(self.tmp / "src", name)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def add_preset(self, name="front", skills=("alpha",)):
        run = self.preset("add", name, *skills, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    # ---- each command's flow ----------------------------------------------

    def test_remove_selects_an_item_and_a_no_keeps_it(self):
        self.stash_skill()
        prompt = FlowPrompter(selects=[0, 1, Cancel()], confirms=[False])
        code, _, err = self.call(LIBRARY, ["remove", "--library-dir", str(self.lib)], prompt)
        self.assertEqual(prompt.selects_shown[0][0].label, "alpha")
        self.assertEqual(prompt.questions[1], ("select", "What would you like to do?"))
        self.assertIn("Nothing removed.", prompt.summaries)
        self.assertTrue((self.lib / "skills" / "alpha" / "SKILL.md").is_file())
        # Esc at the item list reprints the original error and exits 2.
        self.assertEqual(code, 2)
        self.assertIn(
            "stash-skill remove: error: the following arguments are required: name", err
        )

    def test_preset_install_asks_for_the_preset_and_destination(self):
        self.stash_skill()
        self.add_preset()
        target = self.tmp / "installed"
        prompt = FlowPrompter(selects=[0], texts=[str(target)], confirms=[True])
        code, _, err = self.call(PRESET, ["install", "--library-dir", str(self.lib)], prompt)
        self.assertEqual(prompt.questions[0], ("select", "Which preset?"))
        self.assertEqual(prompt.questions[1], ("text", "Install skills into"))
        self.assertEqual(code, 0, err)
        self.assertTrue((target / "alpha" / "SKILL.md").is_file())

    def test_preset_install_prefills_the_named_preset(self):
        self.stash_skill()
        self.add_preset()
        target = self.tmp / "installed"
        prompt = FlowPrompter(texts=[str(target)], confirms=[True])
        code, _, err = self.call(
            PRESET, ["install", "front", "--library-dir", str(self.lib)], prompt
        )
        self.assertNotIn(("select", "Which preset?"), prompt.questions)
        self.assertEqual(code, 0, err)
        self.assertTrue((target / "alpha" / "SKILL.md").is_file())

    def test_import_settings_offers_the_checklist(self):
        prompt = FlowPrompter(multis=[[]])
        code, _, err = self.call(IMPORT, ["--library-dir", str(self.lib)], prompt)
        self.assertEqual(prompt.questions, [("multiselect", "Which settings files?")])
        self.assertEqual(code, 0, err)

    def test_save_with_no_args_offers_the_skill_checklist(self):
        prompt = FlowPrompter(multis=[[]])
        code, _, err = self.call(SAVE, ["--library-dir", str(self.lib)], prompt)
        self.assertEqual(prompt.questions[0], ("multiselect", "Which installed skills?"))
        self.assertEqual(code, 0, err)

    def test_preset_without_a_command_offers_the_submenu(self):
        prompt = FlowPrompter(selects=[Cancel()])
        code, _, err = self.call(PRESET, [], prompt)
        self.assertEqual(prompt.questions[0], ("select", "Preset command"))
        self.assertEqual(
            [option.label for option in prompt.selects_shown[0]],
            ["Add members", "Remove members", "Show a preset", "Install a preset", "Back"],
        )
        self.assertEqual(code, 2)
        self.assertIn(
            "stash-skill preset: error: the following arguments are required: command", err
        )

    def test_setup_asks_for_a_project_directory(self):
        prompt = FlowPrompter(
            texts=[str(self.cwd), *[""] * 7, "prov/model"],
            selects=[0],
            confirms=[False],
        )
        with mock.patch.object(SETUP, "list_models", return_value=None):
            code, _, err = self.call(SETUP, ["--library-dir", str(self.lib)], prompt)
        self.assertEqual(prompt.questions[0], ("text", "Project directory"))
        self.assertEqual(code, 0, err)

    def test_preset_add_creates_through_main(self):
        self.stash_skill()
        prompt = FlowPrompter(texts=["front"], multis=[[0]], confirms=[True])
        code, _, err = self.call(PRESET, ["add", "--library-dir", str(self.lib)], prompt)
        self.assertEqual(code, 0, err)
        catalog = json.loads((self.lib / "catalog.json").read_text())
        self.assertEqual(catalog["presets"][0]["name"], "front")
        self.assertEqual(catalog["presets"][0]["skills"], ["alpha"])

    def test_preset_show_prints_through_main(self):
        self.stash_skill()
        self.add_preset()
        prompt = FlowPrompter(selects=[0])
        code, _, err = self.call(PRESET, ["show", "--library-dir", str(self.lib)], prompt)
        self.assertEqual(code, 0, err)
        title, message = prompt.notes[-1]
        self.assertEqual(title, "Preset")
        self.assertIn("front: 1 skills (alpha)", message)

    def test_preset_remove_drops_the_preset_through_main(self):
        self.stash_skill()
        self.add_preset()
        prompt = FlowPrompter(selects=[0], multis=[[]], confirms=[True])
        code, _, err = self.call(PRESET, ["remove", "--library-dir", str(self.lib)], prompt)
        self.assertEqual(code, 0, err)
        catalog = json.loads((self.lib / "catalog.json").read_text())
        self.assertEqual(catalog["presets"], [])

    # ---- never prompting --------------------------------------------------

    def test_a_fully_specified_command_never_prompts(self):
        self.stash_skill()
        for module, argv in ((PRESET, ["list"]), (LIBRARY, ["list"])):
            with self.subTest(argv=argv):
                prompt = FlowPrompter()  # any widget call would raise IndexError
                code, _, err = self.call(
                    module, [*argv, "--library-dir", str(self.lib)], prompt
                )
                self.assertEqual(code, 0, err)
                self.assertEqual(prompt.questions, [])

    def test_invalid_input_never_opens_a_prompt(self):
        prompt = FlowPrompter()
        for module, argv in (
            (LIBRARY, ["show", "alpha", "--kind", "bogus"]),
            (SAVE, ["/no/such/skill"]),
        ):
            with self.subTest(argv=argv):
                code, _, err = self.call(module, argv, prompt)
                self.assertEqual(code, 2)
                self.assertIn("error:", err)
                self.assertEqual(prompt.questions, [])

    def test_an_option_the_flow_cannot_honor_keeps_the_error(self):
        self.stash_skill()
        prompt = FlowPrompter()
        code, _, err = self.call(
            LIBRARY, ["remove", "--kind", "skill", "--library-dir", str(self.lib)], prompt
        )
        self.assertEqual(code, 2)
        self.assertIn("the following arguments are required: name", err)
        self.assertEqual(prompt.questions, [])

    def test_an_empty_preset_catalog_install_reprints_the_usage_error(self):
        # The flow only printed "No presets yet": with nothing asked, the
        # original argparse error (not the flow's exit code) is the outcome.
        prompt = FlowPrompter()
        code, _, err = self.call(
            PRESET, ["install", "--library-dir", str(self.lib)], prompt
        )
        self.assertEqual(prompt.asked, 0)
        self.assertEqual(prompt.notes, [("Presets", "No presets yet")])
        self.assertEqual(code, 2)
        self.assertEqual(err, self.preset("install", "--library-dir", str(self.lib)).err)

    def test_an_empty_preset_catalog_show_reprints_the_usage_error(self):
        prompt = FlowPrompter()
        code, _, err = self.call(PRESET, ["show", "--library-dir", str(self.lib)], prompt)
        self.assertEqual(prompt.asked, 0)
        self.assertEqual(prompt.notes, [("Presets", "No presets yet")])
        self.assertEqual(code, 2)
        self.assertEqual(err, self.preset("show", "--library-dir", str(self.lib)).err)

    def test_an_empty_library_remove_reprints_the_usage_error(self):
        prompt = FlowPrompter()
        code, _, err = self.call(
            LIBRARY, ["remove", "--library-dir", str(self.lib)], prompt
        )
        self.assertEqual(prompt.asked, 0)
        self.assertEqual(prompt.notes, [("Library", LIBRARY.EMPTY_LIBRARY)])
        self.assertEqual(code, 2)
        self.assertEqual(err, self.library_cmd("remove", "--library-dir", str(self.lib)).err)

    def test_a_top_level_library_option_keeps_the_cli_error(self):
        # --library-dir belongs to the subcommands: before one, its value is
        # not the command, so no flow may open (it used to open the submenu
        # with the command name as the library).
        for command in ("show", "add"):
            argv = ["--library-dir", command]
            with self.subTest(argv=argv):
                prompt = FlowPrompter()  # any widget call would raise IndexError
                code, _, err = self.call(PRESET, argv, prompt)
                self.assertEqual(code, 2)
                self.assertEqual(err, self.preset(*argv).err)
                self.assertEqual(prompt.questions, [])

    def test_a_foreign_option_never_opens_a_flow(self):
        for argv in (
            ["show", "--force"],
            ["add", "--force"],
            ["remove", "--force"],
            ["--force"],
            ["install", "--skill", "x"],
        ):
            with self.subTest(argv=argv):
                prompt = FlowPrompter()
                code, _, err = self.call(PRESET, argv, prompt)
                self.assertEqual(code, 2, err)
                self.assertIn("error:", err)
                self.assertEqual(prompt.questions, [])

    def test_the_missing_prefix_is_argparses_own_message(self):
        class Recorder(argparse.ArgumentParser):
            def error(self, message):
                raise ValueError(message)

        parser = Recorder(prog="demo")
        parser.add_argument("name")
        parser.add_argument("--to", required=True)
        with self.assertRaises(ValueError) as caught:
            parser.parse_args([])
        message = str(caught.exception)
        self.assertTrue(message.startswith(usage.MISSING), message)
        self.assertIn("name", message)
        self.assertIn("--to", message)

    def test_closed_stdio_reprints_without_crashing(self):
        parser = LIBRARY.build_parser()
        with self.assertRaises(common.UsageError) as caught:
            parser.parse_args(["remove"])
        error = caught.exception
        with mock.patch.object(sys, "stdin", None), mock.patch.object(
            sys, "stdout", None
        ), mock.patch.object(sys, "stderr", None):
            self.assertEqual(
                usage.run(error, ["remove"], lambda *_: self.fail("the flow ran")), 2
            )

    # ---- leaving a prompt -------------------------------------------------

    def test_esc_reprints_the_original_error(self):
        prompt = FlowPrompter(selects=[Cancel()])
        code, _, err = self.call(PRESET, [], prompt)
        self.assertEqual(code, 2)
        self.assertTrue(err.startswith("usage: stash-skill preset"), err)
        self.assertTrue(
            err.endswith(
                "stash-skill preset: error: the following arguments are required: command\n"
            ),
            err,
        )

    def test_ctrl_c_prints_cancelled_and_exits_130(self):
        prompt = FlowPrompter(selects=[Interrupt()])
        code, out, err = self.call(PRESET, [], prompt)
        self.assertEqual(code, 130)
        self.assertEqual(out, "Cancelled\n")
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()
