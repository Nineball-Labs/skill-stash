"""The Doctor and Update flows: CLI-parity rendering, read-only, confirmations."""

import json
import sys
import unittest
from unittest import mock

from helpers import DOCTOR, FlowPrompter, SandboxCase, add_scripts_path, in_sandbox, snapshot_tree

add_scripts_path()

from stash_flows import system  # noqa: E402
from stash_flows.menu import Context  # noqa: E402
from stash_results import Line  # noqa: E402

GLYPHS = {"ok": "✔", "info": "•", "warn": "▲", "error": "✖"}


def rendered(cli_out: str) -> list[str]:
    """The CLI's report lines with a glyph per level instead of its prefix."""
    rows = []
    for line in cli_out.splitlines():
        level = line[:7].strip()
        if level in ("ok:", "info:", "warn:", "error:"):
            rows.append(f"{GLYPHS[level[:-1]]} {line[7:]}")
        else:
            rows.append(line)
    return rows


class DoctorFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.lib = self.tmp / "lib"

    def run_flow(self, prompt):
        ctx = Context(library=self.lib, width=80, height=24)
        with in_sandbox(self):
            return system.doctor_flow(prompt, ctx)

    def doctor(self, *args):
        return self.run_cmd(
            [sys.executable, str(DOCTOR), "--library-dir", str(self.lib), *args]
        )

    def stash_skill(self, name="alpha"):
        skill = self.make_skill(self.tmp / "src", name)
        run = self.save_skill(str(skill), "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    def test_shows_the_same_lines_as_doctor_and_writes_nothing(self):
        self.stash_skill()
        run = self.doctor()
        self.assertEqual(run.code, 0, run.out + run.err)
        before = snapshot_tree(self.home)

        prompt = FlowPrompter(confirms=[False])  # no JSON view
        self.assertEqual(self.run_flow(prompt), 0)

        self.assertEqual(prompt.summaries, rendered(run.out))
        self.assertEqual(snapshot_tree(self.home), before)

    def test_the_json_view_is_exactly_doctor_json(self):
        self.stash_skill()
        run = self.doctor("--json")
        self.assertEqual(run.code, 0, run.err)
        expected = json.dumps(json.loads(run.out), indent=2, sort_keys=True).splitlines()

        prompt = FlowPrompter(confirms=[True])
        self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(prompt.summaries[-len(expected):], expected)

    def test_errors_return_1_like_the_cli(self):
        self.stash_skill()
        (self.lib / "skills" / "alpha" / "SKILL.md").unlink()
        run = self.doctor()
        self.assertEqual(run.code, 1)
        prompt = FlowPrompter(confirms=[False])
        self.assertEqual(self.run_flow(prompt), 1)
        self.assertIn("✖ skill 'alpha': saved skill has no SKILL.md", prompt.summaries)


class UpdateFlowTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.plain = self.tmp / "plain"
        self.plain.mkdir()

    def run_flow(self, prompt):
        ctx = Context(library=self.tmp / "lib", width=80, height=24)
        with in_sandbox(self):
            return system.update_flow(prompt, ctx)

    def test_a_non_checkout_shows_the_cli_line_and_asks_nothing(self):
        prompt = FlowPrompter()
        with mock.patch.object(system.UPDATE, "checkout_root", return_value=self.plain):
            self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(
            prompt.summaries,
            [f"skill-stash: {self.plain} is not a git checkout; there is nothing to update."],
        )
        self.assertEqual([q for q in prompt.questions if q[0] == "confirm"], [])

    def test_up_to_date_shows_the_state_without_a_confirm(self):
        lines = [Line("ok", "skill-stash: up to date: branch main at origin/main.")]
        state = {"branch": "main", "upstream": "origin/main", "target": "origin/main",
                 "behind": 0, "ahead": 0}
        prompt = FlowPrompter()
        with mock.patch.object(system.UPDATE, "checkout_root", return_value=self.plain), \
                mock.patch.object(system.UPDATE, "check_lines", return_value=(0, lines)), \
                mock.patch.object(system.UPDATE, "assess", return_value=state), \
                mock.patch.object(system.UPDATE, "apply_lines") as applied:
            self.assertEqual(self.run_flow(prompt), 0)
        self.assertEqual(prompt.summaries, [lines[0].message])
        self.assertEqual([q for q in prompt.questions if q[0] == "confirm"], [])
        applied.assert_not_called()

    def test_a_dirty_worktree_is_explained_instead_of_offered(self):
        check = [Line("ok", "skill-stash: 1 commit(s) behind origin/main on branch main; run 'stash-skill update'.")]
        state = {"branch": "main", "upstream": "origin/main", "target": "origin/main",
                 "behind": 1, "ahead": 0}
        prompt = FlowPrompter()
        with mock.patch.object(system.UPDATE, "checkout_root", return_value=self.plain), \
                mock.patch.object(system.UPDATE, "check_lines", return_value=(0, check)), \
                mock.patch.object(system.UPDATE, "assess", return_value=state), \
                mock.patch.object(system.UPDATE, "output", return_value=" M file.txt"), \
                mock.patch.object(system.UPDATE, "apply_lines") as applied:
            self.assertEqual(self.run_flow(prompt), 0)
        applied.assert_not_called()
        self.assertEqual([q for q in prompt.questions if q[0] == "confirm"], [])
        self.assertEqual(
            prompt.summaries,
            [
                check[0].message,
                "skill-stash: the working tree has uncommitted changes; commit or stash them first:",
                "   M file.txt",
            ],
        )

    def test_an_unreadable_worktree_state_is_explained_instead_of_offered(self):
        check = [Line("ok", "skill-stash: 1 commit(s) behind origin/main on branch main; run 'stash-skill update'.")]
        state = {"branch": "main", "upstream": "origin/main", "target": "origin/main",
                 "behind": 1, "ahead": 0}
        prompt = FlowPrompter()
        with mock.patch.object(system.UPDATE, "checkout_root", return_value=self.plain), \
                mock.patch.object(system.UPDATE, "check_lines", return_value=(0, check)), \
                mock.patch.object(system.UPDATE, "assess", return_value=state), \
                mock.patch.object(system.UPDATE, "output", return_value=None), \
                mock.patch.object(system.UPDATE, "apply_lines") as applied:
            self.assertEqual(self.run_flow(prompt), 1)
        applied.assert_not_called()
        self.assertEqual([q for q in prompt.questions if q[0] == "confirm"], [])
        self.assertEqual(
            prompt.summaries,
            [
                check[0].message,
                "skill-stash: could not read the working tree state.",
            ],
        )

    def test_an_available_update_is_confirmed_default_no(self):
        check = [Line("ok", "skill-stash: 1 commit(s) behind origin/main on branch main; run 'stash-skill update'.")]
        applied_lines = [Line("ok", "skill-stash: updated branch main to origin/main: abc123")]
        state = {"branch": "main", "upstream": "origin/main", "target": "origin/main",
                 "behind": 1, "ahead": 0}
        with mock.patch.object(system.UPDATE, "checkout_root", return_value=self.plain), \
                mock.patch.object(system.UPDATE, "check_lines", return_value=(0, check)), \
                mock.patch.object(system.UPDATE, "assess", return_value=state), \
                mock.patch.object(system.UPDATE, "output", return_value=""), \
                mock.patch.object(system.UPDATE, "apply_lines", return_value=(0, applied_lines)) as applied:
            prompt = FlowPrompter(confirms=[False])
            self.assertEqual(self.run_flow(prompt), 0)
            applied.assert_not_called()
            self.assertIn(
                ("confirm", "Fast-forward branch main to origin/main?", False),
                prompt.questions,
            )
            self.assertEqual(prompt.summaries, [check[0].message, "Nothing updated."])

            prompt = FlowPrompter(confirms=[True])
            self.assertEqual(self.run_flow(prompt), 0)
            self.assertEqual(applied.call_count, 1)
            self.assertEqual(prompt.summaries, [check[0].message, applied_lines[0].message])


if __name__ == "__main__":
    unittest.main()
