"""The Import settings flow: detection, review, refusals and CLI parity."""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from helpers import (
    FlowPrompter,
    SandboxCase,
    add_scripts_path,
    in_sandbox,
    snapshot_tree,
    tree,
)

add_scripts_path()

from stash_flows import settings  # noqa: E402
from stash_flows.menu import Context  # noqa: E402


class ImportFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.library = self.tmp / "library"
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)
        os.umask(0o077)  # the interactive entry sets this; flows inherit it

    def write_json(self, relative, value):
        path = self.tmp / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        return path

    def run_flow(self, prompt):
        ctx = Context(library=self.library, width=80, height=24)
        with in_sandbox(self):
            return settings.flow(prompt, ctx)

    def test_detection_lists_only_existing_regular_json_files(self):
        home_settings = self.write_json("home/.claude/settings.json", {})
        cwd_mcp = self.write_json("cwd/.mcp.json", {})
        self.write_json("home/.claude/settings.local.json", {})  # not a candidate
        (self.home / ".claude.json").mkdir()  # a candidate that is not a file
        link = self.cwd / ".opencode" / "opencode.json"
        link.parent.mkdir(parents=True)
        os.symlink(home_settings, link)  # a symlink is not offered
        with in_sandbox(self):
            found = settings.detect_settings_files()
        self.assertEqual(found, [home_settings, cwd_mcp])

    def test_detection_never_reads_file_contents(self):
        self.write_json("home/.claude/settings.json", {"secret": "value"})
        with in_sandbox(self), mock.patch.object(
            Path, "read_text", side_effect=AssertionError("read_text")
        ), mock.patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes")):
            found = settings.detect_settings_files()
        self.assertEqual(len(found), 1)

    def test_import_flow_matches_the_cli(self):
        first = self.write_json("home/.claude/settings.json", {"theme": "dark"})
        second = self.write_json("cwd/.mcp.json", {"x": 1})
        prompt = FlowPrompter(multis=[[0, 1]], confirms=[False, True])
        self.assertEqual(self.run_flow(prompt), 0)

        cli_library = self.tmp / "cli-library"
        run = self.import_settings(str(first), str(second), "--library-dir", str(cli_library))
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(
            json.loads((self.library / "catalog.json").read_text()),
            json.loads((cli_library / "catalog.json").read_text()),
        )
        self.assertEqual(tree(self.library), tree(cli_library))
        self.assertEqual(
            [line.replace(str(self.library), "<library>") for line in prompt.summaries],
            [line.replace(str(cli_library), "<library>") for line in run.out.splitlines()],
        )

    def test_name_is_only_asked_for_a_single_file(self):
        self.write_json("home/.claude/settings.json", {"a": 1})
        self.write_json("cwd/.mcp.json", {"b": 2})
        prompt = FlowPrompter(multis=[[0, 1]], confirms=[False, False])
        self.run_flow(prompt)
        self.assertNotIn("Save as (name)", [question[1] for question in prompt.questions])

        prompt = FlowPrompter(multis=[[0]], texts=[""], confirms=[False, False])
        self.run_flow(prompt)
        self.assertIn("Save as (name)", [question[1] for question in prompt.questions])

    def test_invalid_name_is_refused_before_any_plan(self):
        self.write_json("home/.claude/settings.json", {"a": 1})
        prompt = FlowPrompter(multis=[[0]], texts=["BAD NAME"])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertEqual(
            prompt.notes[-1], ("Refused", "--name must match [a-z0-9][a-z0-9._-]*")
        )
        self.assertFalse(self.library.exists())

    def test_import_confirm_defaults_to_no(self):
        self.write_json("home/.claude/settings.json", {"a": 1})
        prompt = FlowPrompter(multis=[[0]], texts=[""])  # no confirms queued: defaults
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertIn(("confirm", "Import 1 settings file?", False), prompt.questions)
        self.assertFalse(self.library.exists())

    def test_no_confirm_writes_nothing(self):
        self.write_json("home/.claude/settings.json", {"a": 1})
        before = snapshot_tree(self.tmp)
        prompt = FlowPrompter(multis=[[0]], texts=[""], confirms=[False, False])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(snapshot_tree(self.tmp), before)
        self.assertFalse(self.library.exists())

    def test_credentialed_json_shows_the_cli_text_and_returns_1(self):
        source = self.write_json("home/.claude/settings.json", {"provider": {"apiKey": "abc123"}})
        prompt = FlowPrompter(multis=[[0]], texts=[""], confirms=[False])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertEqual(
            prompt.notes[-1],
            (
                "Refused",
                f"Refused {source}: credential-like field at $.provider.apiKey; "
                "file was not copied",
            ),
        )
        self.assertFalse(self.library.exists())

    def test_force_replaces_a_file_from_another_source(self):
        a = self.write_json("a/settings.json", {"from": "a"})
        b = self.write_json("b/settings.json", {"from": "b"})
        self.assertEqual(self.import_settings(str(a), "--library-dir", str(self.library)).code, 0)

        prompt = FlowPrompter(multis=[[0]], texts=[str(b), ""], confirms=[False])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertIn("--force", prompt.notes[-1][1])
        self.assertEqual(
            json.loads((self.library / "config" / "settings.json").read_text()), {"from": "a"}
        )

        prompt = FlowPrompter(multis=[[0]], texts=[str(b), ""], confirms=[True, True])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(
            json.loads((self.library / "config" / "settings.json").read_text()), {"from": "b"}
        )


if __name__ == "__main__":
    unittest.main()
