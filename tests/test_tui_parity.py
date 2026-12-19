"""In-process parity for the extracted functions.

Each refusal scenario runs the real command in the sandbox and the extracted
function in this process (with HOME, XDG and the cwd patched to match), then
checks that the message the TUI would show appears verbatim in the CLI output
and that neither side wrote anything. The last class calls every extracted
function directly.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from contextlib import contextmanager
from unittest import mock

from helpers import SETUP as SETUP_PATH
from helpers import SandboxCase, snapshot_tree
from tui_helpers import add_scripts_path

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.results import Line, Refusal  # noqa: E402

LIBRARY = bridge.load("stash_cli_library")
SAVE = bridge.load("stash_cli_save_skill")
IMPORT = bridge.load("stash_cli_import_settings")
PRESET = bridge.load("stash_cli_preset")
DOCTOR = bridge.load("stash_cli_doctor")
SETUP = bridge.load("stash_cli_setup")
UPDATE = bridge.load("stash_cli_update")


@contextmanager
def in_sandbox(case: SandboxCase):
    """Make in-process code see the same HOME, XDG, PATH and cwd as the CLI."""
    previous = os.getcwd()
    os.chdir(case.cwd)
    try:
        with mock.patch.dict(os.environ, case.env(), clear=True):
            yield
    finally:
        os.chdir(previous)


class ParityTests(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    def save_one(self, name: str = "alpha") -> "object":
        skill = self.make_skill(self.tmp / "src", name)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        return skill

    def test_remove_in_preset_refusal(self):
        self.save_one()
        run = self.preset("add", "frontend", "alpha", "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        before = snapshot_tree(self.lib)

        cli = self.library_cmd("remove", "alpha", "--yes", "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)
        self.assertEqual(snapshot_tree(self.lib), before)

        with in_sandbox(self):
            catalog = LIBRARY.common.load_catalog(self.lib)
            with self.assertRaises(LIBRARY.Refused) as caught:
                LIBRARY.plan_remove(self.lib, catalog, "alpha")
        self.assertIn(str(caught.exception), cli.err)
        self.assertIn("frontend", cli.err)
        self.assertEqual(snapshot_tree(self.lib), before)

    def test_duplicate_save_refusal(self):
        skill = self.save_one()
        before = snapshot_tree(self.lib)

        cli = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)
        self.assertEqual(snapshot_tree(self.lib), before)

        with in_sandbox(self):
            with self.assertRaises(Refusal) as caught:
                SAVE.plan_save(self.lib, skill, None, None)
        self.assertIn(str(caught.exception), cli.err)
        self.assertIn("already exists", cli.err)
        self.assertEqual(snapshot_tree(self.lib), before)

    def test_credentialed_settings_refusal(self):
        source = self.tmp / "settings.json"
        source.write_text(json.dumps({"provider": {"apiKey": "abc123"}}))
        before = snapshot_tree(self.tmp)

        cli = self.import_settings(str(source), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)
        self.assertEqual(snapshot_tree(self.tmp), before)

        with in_sandbox(self):
            catalog = IMPORT.common.load_catalog(self.lib)
            items = IMPORT.plan_imports(self.lib, catalog, [str(source)], None, False)
        refused = [item for item in items if item.status == "refused"]
        self.assertEqual(len(refused), 1)
        self.assertIn(refused[0].message, cli.err)
        self.assertIn("credential-like field at $.provider.apiKey", cli.err)
        self.assertEqual(snapshot_tree(self.tmp), before)

    def test_preset_install_missing_member_refusal(self):
        self.save_one()
        run = self.preset("add", "frontend", "alpha", "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        data = json.loads((self.lib / "catalog.json").read_text())
        data["presets"][0]["skills"].append("gamma")
        (self.lib / "catalog.json").write_text(json.dumps(data))
        target = self.tmp / "target"
        before = snapshot_tree(self.lib)

        cli = self.preset("install", "frontend", "--to", str(target), "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)
        self.assertFalse(target.exists())
        self.assertEqual(snapshot_tree(self.lib), before)

        with in_sandbox(self):
            catalog = PRESET.common.load_catalog(self.lib)
            members = [("skill", name) for name in catalog["presets"][0]["skills"]]
            with self.assertRaises(Refusal) as caught:
                PRESET.plan_install(self.lib, catalog, members, str(target), preset="frontend")
        self.assertIn(str(caught.exception), cli.err)
        self.assertIn("skill: gamma", cli.err)
        self.assertFalse(target.exists())
        self.assertEqual(snapshot_tree(self.lib), before)

    def test_setup_conflicting_file_refusal(self):
        project = self.tmp / "project"
        project.mkdir()
        (project / ".agents").mkdir()
        (project / ".agents" / "routing.md").write_text("mine\n")
        with in_sandbox(self):
            roles = SETUP.load_roles(self.lib)
        model_args = [arg for role in roles for arg in ("--model", f"{role['id']}=prov/mid")]
        before = snapshot_tree(project)

        cli = self.run_cmd(
            [sys.executable, str(SETUP_PATH), str(project), "--library-dir", str(self.lib),
             "--yes", *model_args]
        )
        self.assertEqual(cli.code, 1)
        self.assertEqual((project / ".agents" / "routing.md").read_text(), "mine\n")
        self.assertEqual(snapshot_tree(project), before)

        with in_sandbox(self):
            roles = SETUP.load_roles(self.lib)
            profile = SETUP.detect_profile(project)
            models = {role["id"]: "prov/mid" for role in roles}
            with self.assertRaises(SETUP.SetupError) as caught:
                SETUP.build_plan(project, self.lib, roles, profile, models, False, False, False)
        self.assertIn(str(caught.exception), cli.err)
        self.assertIn("already exist and differ", cli.err)
        self.assertEqual(snapshot_tree(project), before)


class DirectTests(SandboxCase):
    """Every extracted function, called on its own."""

    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    def save_one(self, name: str = "alpha") -> "object":
        skill = self.make_skill(self.tmp / "src", name)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        return skill

    def test_library_read_entry(self):
        self.save_one()
        with in_sandbox(self):
            catalog = LIBRARY.common.load_catalog(self.lib)
            kind, record, content = LIBRARY.read_entry(self.lib, catalog, "alpha")
            self.assertEqual((kind, record["name"]), ("skill", "alpha"))
            self.assertEqual(content, "# Demo\n")
            # The library root is the one that decides where content is read.
            elsewhere = self.tmp / "elsewhere"
            elsewhere.mkdir()
            self.assertEqual(LIBRARY.read_entry(elsewhere, catalog, "alpha")[2], "")
            with self.assertRaises(LIBRARY.Refused):
                LIBRARY.read_entry(self.lib, catalog, "missing")

    def test_library_refusal_is_the_shared_type(self):
        self.assertTrue(issubclass(LIBRARY.Refused, Refusal))
        self.assertEqual(str(LIBRARY.Refused("boom")), "Refused: boom")

    def test_library_plan_and_apply_remove(self):
        self.save_one()
        with in_sandbox(self):
            catalog = LIBRARY.common.load_catalog(self.lib)
            plan = LIBRARY.plan_remove(self.lib, catalog, "alpha")
            self.assertTrue(plan.exists)
            outcome = LIBRARY.apply_remove(self.lib, catalog, plan)
        self.assertEqual(outcome.code, 0)
        self.assertEqual([line.level for line in outcome.lines], ["ok"])
        self.assertFalse((self.lib / "skills" / "alpha").exists())
        self.assertEqual(json.loads((self.lib / "catalog.json").read_text())["skills"], [])

    def test_save_plan_and_execute(self):
        skill = self.make_skill(self.tmp / "src", "beta")
        with in_sandbox(self):
            plan = SAVE.plan_save(self.lib, skill, "https://example.com/b", None)
            self.assertEqual(plan.record["source"], "https://example.com/b")
            outcome = SAVE.execute_save(self.lib, plan)
        self.assertEqual(outcome.code, 0, [line.message for line in outcome.lines])
        self.assertTrue((self.lib / "skills" / "beta" / "SKILL.md").is_file())
        catalog = json.loads((self.lib / "catalog.json").read_text())
        self.assertEqual(catalog["skills"][0]["name"], "beta")

    def test_imports_validate_every_file_then_execute(self):
        first = self.tmp / "first.json"
        first.write_text(json.dumps({"password": "x"}))
        second = self.tmp / "second.json"
        second.write_text("{not json")
        with in_sandbox(self):
            catalog = IMPORT.common.load_catalog(self.lib)
            items = IMPORT.plan_imports(self.lib, catalog, [str(first), str(second)], None, False)
        self.assertEqual([item.status for item in items], ["refused", "refused"])

        good = self.tmp / "good.json"
        good.write_text(json.dumps({"theme": "dark"}))
        with in_sandbox(self):
            catalog = IMPORT.common.load_catalog(self.lib)
            items = IMPORT.plan_imports(self.lib, catalog, [str(good)], None, False)
            outcome = IMPORT.execute_imports(self.lib, catalog, items)
        self.assertEqual(outcome.code, 0)
        self.assertTrue((self.lib / "config" / "good.json").is_file())
        self.assertEqual(json.loads((self.lib / "catalog.json").read_text())["assets"][0]["name"], "good")

    def test_preset_plan_and_execute_install(self):
        self.save_one()
        target = self.tmp / "target"
        with in_sandbox(self):
            catalog = PRESET.common.load_catalog(self.lib)
            plan = PRESET.plan_install(self.lib, catalog, [("skill", "alpha")], str(target))
            outcome = PRESET.execute_install(self.lib, catalog, plan)
        self.assertEqual(outcome.code, 0, [line.message for line in outcome.lines])
        self.assertEqual(outcome.installed_skills, ["alpha"])
        self.assertTrue((target / "alpha" / "SKILL.md").is_file())
        # A library-detail install (no preset) records no ledger entry.
        self.assertEqual(catalog["presets"], [])

    def test_preset_install_with_a_preset_records_the_ledger(self):
        self.save_one()
        target = self.tmp / "target"
        with in_sandbox(self):
            catalog = PRESET.common.load_catalog(self.lib)
            plan = PRESET.plan_install(
                self.lib, catalog, [("skill", "alpha")], str(target), preset="frontend"
            )
            outcome = PRESET.execute_install(self.lib, catalog, plan)
        self.assertEqual(outcome.code, 0)
        installs = catalog["presets"][0]["installs"]
        self.assertEqual(installs[0]["skills_to"], PRESET.common.tilde(target))

    def test_preset_add_and_remove_members(self):
        self.save_one()
        with in_sandbox(self):
            catalog = PRESET.common.load_catalog(self.lib)
            entry, created = PRESET.add_members(catalog, "frontend", ["alpha"], [])
            self.assertTrue(created)
            self.assertEqual(entry["skills"], ["alpha"])
            with self.assertRaises(Refusal):
                PRESET.add_members(catalog, "frontend", ["ghost"], [])
            entry, removed_whole = PRESET.remove_members(catalog, "frontend", ["alpha"], [])
        self.assertTrue(removed_whole)
        self.assertEqual(catalog["presets"], [])

    def test_doctor_build_report_keeps_shape_and_adds_refs(self):
        self.save_one()
        (self.lib / "skills" / "alpha" / "SKILL.md").unlink()
        with in_sandbox(self):
            report = DOCTOR.build_report(self.lib)
        data = report.as_dict()
        self.assertEqual(list(data), ["ok", "info", "warnings", "errors"])
        for level in DOCTOR.LEVELS:
            self.assertEqual(len(report.refs[level]), len(report.lines[level]))
        self.assertIn({"kind": "skill", "name": "alpha"}, report.refs["error"])

    def test_setup_build_and_write_plan(self):
        project = self.tmp / "project"
        project.mkdir()
        with in_sandbox(self):
            roles = SETUP.load_roles(self.lib)
            profile = SETUP.detect_profile(project)
            models = {role["id"]: "prov/mid" for role in roles}
            planned, notes = SETUP.build_plan(
                project, self.lib, roles, profile, models, False, False, True
            )
            self.assertEqual(notes, [])
            changes = {
                rel: text
                for rel, text in planned.items()
                if SETUP.read_text(project / rel) != text
            }
            written, error = SETUP.write_plan(project, changes)
        self.assertIsNone(error)
        self.assertEqual(len(written), len(changes))
        self.assertTrue((project / ".agents" / "routing.md").is_file())

    def test_update_check_and_apply_lines(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        with in_sandbox(self):
            for build in (UPDATE.check_lines, UPDATE.apply_lines):
                code, lines = build(plain)
                self.assertEqual(code, 0)
                self.assertTrue(all(isinstance(line, Line) for line in lines))
                self.assertIn("not a git checkout", lines[0].message)


if __name__ == "__main__":
    unittest.main()
