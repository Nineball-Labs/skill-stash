"""The Setup screen: profile, models and install against a temp project.

The view is driven with keys in the sandbox; every plan is setup.py's own
build_plan, so statuses, notes and refusals are the CLI wording, and
snapshot_tree proves nothing is written before the final confirmation.
"""

from __future__ import annotations

import curses
import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from helpers import SETUP as SETUP_PATH
from helpers import SandboxCase, snapshot_tree
from tui_helpers import FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.screens.setup import PreviewDialog, SetupView  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402

SETUP = bridge.load("stash_cli_setup")


@contextmanager
def in_sandbox_with(case, **env):
    """The sandbox with extra environment values (for example a PATH)."""
    with in_sandbox(case):
        with mock.patch.dict(os.environ, case.env(**env), clear=True):
            yield


def frontmatter_model(text: str) -> str:
    front = text.split("\n---", 1)[0]
    lines = [line for line in front.splitlines() if line.startswith("model:")]
    assert len(lines) == 1, lines
    return lines[0].removeprefix("model:").strip()


class SetupCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"
        self.project = self.tmp / "project"
        self.project.mkdir()

    # ---- the CLI -------------------------------------------------------

    def setup_cmd(self, *args: str, stdin: str | None = None, **env: str | None):
        return self.run_cmd(
            [sys.executable, str(SETUP_PATH), str(self.project), "--library-dir", str(self.lib), *args],
            stdin=stdin,
            **env,
        )

    def role_ids(self) -> list[str]:
        return [role["id"] for role in SETUP.load_roles(self.lib)]

    def all_models(self, model: str = "prov/mid") -> dict[str, str]:
        return {role: model for role in self.role_ids()}

    def full_setup(self, *extra: str):
        args = [
            arg
            for role, model in self.all_models().items()
            for arg in ("--model", f"{role}={model}")
        ]
        run = self.setup_cmd("--yes", *args, *extra)
        self.assertEqual(run.code, 0, run.err)
        return run

    # ---- the TUI -------------------------------------------------------

    def app(self) -> App:
        return App(self.lib, {}, theme=Theme(no_color=True))

    def view(self, project: Path | None = None) -> SetupView:
        view = self.app().setup_view
        view.project.value = str(project or self.project)
        view.load_project()
        return view

    def render(self, view: SetupView, width: int = 80, height: int = 24) -> FakeCanvas:
        view.app.section = 3
        canvas = FakeCanvas(width, height, view.app.theme)
        view.app.render(canvas)
        return canvas

    def statuses(self, view: SetupView) -> dict[str, str]:
        return {row.cells[0]: row.cells[1] for row in view.install_table.rows}


class LoadingTests(SetupCase):
    def git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.project), *args],
            check=True,
            capture_output=True,
            env=self.env(
                GIT_AUTHOR_NAME="t",
                GIT_AUTHOR_EMAIL="t@example.invalid",
                GIT_COMMITTER_NAME="t",
                GIT_COMMITTER_EMAIL="t@example.invalid",
            ),
        )

    def test_detected_defaults_fill_the_profile(self):
        self.git("init", "-q", "-b", "trunk")
        self.git("commit", "-q", "--allow-empty", "-m", "feat: start")
        (self.project / "AGENTS.md").write_text("rules\n")
        with in_sandbox(self):
            view = self.view()
        values = view.profile_values()
        self.assertEqual(values["project_name"], "project")
        self.assertEqual(values["rules_file"], "AGENTS.md")
        self.assertEqual(values["main_branch"], "trunk")
        self.assertIsNone(view.existing)
        self.assertEqual(set(view.models), set(self.role_ids()))

    def test_existing_setup_values_take_precedence(self):
        self.full_setup("--set", "main_branch=release", "--set", "project_name=Shop")
        with in_sandbox(self):
            view = self.view()
        self.assertIsNotNone(view.existing)
        self.assertEqual(view.profile_values()["main_branch"], "release")
        self.assertEqual(view.profile_values()["project_name"], "Shop")
        self.assertEqual(view.models, self.all_models())

    def test_a_missing_project_directory_is_refused(self):
        with in_sandbox(self):
            view = self.view(self.tmp / "nope")
        self.assertIn("project directory not found", view.banner.message)
        self.assertIsNone(view.target)

    def test_enter_on_the_project_field_reloads_it(self):
        with in_sandbox(self):
            view = self.view()
            view.project.value = str(self.project) + "/"
            view.field_index = 0
            view.handle("\n")
        self.assertEqual(view.target, self.project.resolve())
        self.assertEqual(view.project.value, str(self.project.resolve()))


class ValidationTests(SetupCase):
    def test_profile_problem_blocks_the_next_step_with_the_cli_message(self):
        with in_sandbox(self):
            view = self.view()
            view.profile["project_name"].value = ""
            view.handle(curses.KEY_RIGHT)
        self.assertEqual(view.step, 0)
        self.assertIn(
            "profile value 'project_name' must be one non-empty line", view.banner.message
        )

    def test_missing_then_invalid_models_block_the_install_step(self):
        with in_sandbox(self):
            view = self.view()
            view.handle(curses.KEY_RIGHT)  # the profile is detected and valid
            self.assertEqual(view.step, 1)
            view.handle(curses.KEY_RIGHT)
            self.assertEqual(view.step, 1)
            self.assertIn("no model chosen for: ", view.banner.message)
            view.models = self.all_models("no-slash")
            view.rebuild_models()
            view.handle(curses.KEY_RIGHT)
        self.assertEqual(view.step, 1)
        self.assertIn("invalid model for orchestrator: 'no-slash'", view.banner.message)

    def test_a_valid_setup_reaches_the_install_step(self):
        with in_sandbox(self):
            view = self.view()
            view.models = self.all_models()
            view.rebuild_models()
            view.handle(curses.KEY_RIGHT)
            view.handle(curses.KEY_RIGHT)
        self.assertEqual(view.step, 2)
        self.assertEqual(view.banner.message, "")


class PickerTests(SetupCase):
    def fake_opencode(self, lines=("prov/strong", "prov/top", "other/cheap")) -> Path:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        script = bin_dir / "opencode"
        script.write_text("#!/bin/sh\n" + "".join(f"echo '{line}'\n" for line in lines))
        script.chmod(0o755)
        return bin_dir

    def path_with(self, bin_dir: Path) -> str:
        return f"{bin_dir}:{os.environ.get('PATH', '')}"

    def open_picker(self, view: SetupView) -> None:
        view.handle(curses.KEY_RIGHT)  # models step
        view.handle("\n")  # the picker for the selected role

    def type_text(self, view: SetupView, text: str) -> None:
        for char in text:
            view.handle(char)

    def test_fake_opencode_feeds_the_picker_and_a_pick_sets_the_model(self):
        bin_dir = self.fake_opencode()
        with in_sandbox_with(self, PATH=self.path_with(bin_dir)):
            view = self.view()
            self.open_picker(view)
            picker = view.picker
            self.assertEqual(picker.available, ["prov/strong", "prov/top", "other/cheap"])
            self.type_text(view, "top")
            self.assertEqual(picker.filtered(), ["prov/top"])
            view.handle("\n")
        self.assertIsNone(view.picker)
        self.assertEqual(view.models["orchestrator"], "prov/top")

    def test_absent_opencode_shows_the_cli_note_and_keeps_free_text(self):
        empty = self.tmp / "empty-bin"
        empty.mkdir()
        with in_sandbox_with(self, PATH=str(empty)):
            view = self.view()
            self.open_picker(view)
            picker = view.picker
            self.assertIsNone(picker.available)
            text = " ".join(line for line, _ in picker.lines())
            self.assertIn("(`opencode models` is not available; type model names yourself.)", text)
            self.type_text(view, "prov/mid#high")
            view.handle("\n")
        self.assertEqual(view.models["orchestrator"], "prov/mid#high")

    def test_unlisted_model_asks_before_using_it(self):
        bin_dir = self.fake_opencode()
        with in_sandbox_with(self, PATH=self.path_with(bin_dir)):
            view = self.view()
            self.open_picker(view)
            self.type_text(view, "unlisted/model")
            view.handle("\n")
            self.assertIsNotNone(view.dialog)
            self.assertEqual(view.dialog.title, "Not listed by `opencode models`")
            view.handle("n")  # cancel keeps the picker open
            self.assertIsNone(view.dialog)
            self.assertIsNotNone(view.picker)
            view.handle("\n")
            view.handle("y")
        self.assertIsNone(view.picker)
        self.assertEqual(view.models["orchestrator"], "unlisted/model")

    def test_invalid_model_text_shows_the_cli_wording(self):
        bin_dir = self.fake_opencode()
        with in_sandbox_with(self, PATH=self.path_with(bin_dir)):
            view = self.view()
            self.open_picker(view)
            self.type_text(view, "no-slash")
            view.handle("\n")
            self.assertEqual(
                view.picker.message, "Expected provider/model[#variant] without spaces."
            )

    def test_models_are_queried_once_per_session_and_cached(self):
        calls: list[int] = []

        def fake_list():
            calls.append(1)
            return ["a/b"]

        with in_sandbox(self):
            view = self.view()
            # The bridge may have reloaded the module since import; patch the
            # object the view resolves, not a stale module-level reference.
            module = bridge.load("stash_cli_setup")
            with mock.patch.object(module, "list_models", side_effect=fake_list):
                self.open_picker(view)
                self.assertEqual(view.models_cache, ["a/b"])
                view.handle("\x1b")  # close the picker
                view.handle("\n")  # reopen: the cache answers
        self.assertEqual(len(calls), 1)

    def test_escape_closes_the_picker_without_changing_the_model(self):
        with in_sandbox(self):
            view = self.view()
            self.open_picker(view)
            view.handle("\x1b")
        self.assertIsNone(view.picker)
        self.assertNotIn("orchestrator", {role: model for role, model in view.models.items() if model})


class InstallTests(SetupCase):
    def to_install_step(self, view: SetupView) -> None:
        view.handle(curses.KEY_RIGHT)
        view.handle(curses.KEY_RIGHT)

    def test_statuses_are_create_update_and_up_to_date(self):
        self.full_setup()
        with in_sandbox(self):
            view = self.view()
            self.to_install_step(view)
            self.assertEqual(set(self.statuses(view).values()), {"up-to-date"})
            (self.project / ".agents" / "routing.md").write_text("changed\n")
            (self.project / ".opencode" / "agents" / "reviewer.md").unlink()
            view.handle("r")  # a rerun now conflicts
            self.assertIn("already exist and differ", view.plan_error)
            view.handle("f")  # force shows the same files as statuses
            statuses = self.statuses(view)
        self.assertEqual(statuses[".agents/routing.md"], "update")
        self.assertEqual(statuses[".opencode/agents/reviewer.md"], "create")
        self.assertEqual(statuses[".agents/setup.json"], "up-to-date")

    def test_conflict_refusal_lists_files_and_writes_nothing(self):
        self.full_setup()
        routing = self.project / ".agents" / "routing.md"
        routing.write_text("mine\n")
        with in_sandbox(self):
            view = self.view()
            self.to_install_step(view)
            self.assertIn("already exist and differ", view.plan_error)
            self.assertEqual(view.conflicts, [".agents/routing.md"])
            before = snapshot_tree(self.project)
            view.handle("\n")  # no confirmation while refused
            self.assertIsNone(view.dialog)
            self.assertEqual(snapshot_tree(self.project), before)
            view.handle("f")  # the force toggle
            self.assertEqual(view.plan_error, "")
            view.handle("\n")
            self.assertIsNotNone(view.dialog)
            view.handle("n")  # cancel: still nothing
            self.assertEqual(snapshot_tree(self.project), before)
            view.handle("\n")
            view.handle("y")  # write
        self.assertNotEqual(snapshot_tree(self.project), before)
        self.assertNotEqual(routing.read_text(), "mine\n")

    def test_claude_row_toggle_maps_to_no_claude(self):
        with in_sandbox(self):
            view = self.view()
            view.models = self.all_models()
            view.rebuild_models()
            self.to_install_step(view)
            self.assertTrue(view.claude_on)
            self.assertEqual(self.statuses(view)["CLAUDE.md"], "create")
            view.handle("c")
            self.assertEqual(self.statuses(view)["CLAUDE.md"], "skip")
            view.handle("\n")
            view.handle("y")
            self.assertFalse((self.project / "CLAUDE.md").exists())
            view.handle("c")  # back on
            view.handle("\n")
            view.handle("y")
        self.assertEqual((self.project / "CLAUDE.md").read_text(), "@.agents/routing.md\n")

    def test_models_only_changes_only_the_table_and_model_lines(self):
        self.full_setup()
        routing = self.project / ".agents" / "routing.md"
        routing.write_text(routing.read_text() + "\nProject note: no Friday deploys.\n")
        build = self.project / ".opencode" / "agents" / "build.md"
        build.write_text(build.read_text() + "\nRun the slow tests too.\n")
        planner_before = (self.project / ".opencode" / "agents" / "planner.md").read_text()
        with in_sandbox(self):
            view = self.view()
            self.to_install_step(view)
            view.handle("m")  # models only
            self.assertEqual(view.plan_error, "")
            view.models["build"] = "new/model#max"
            view.rebuild_models()
            view.handle("r")
            view.handle("\n")
            view.handle("y")
        text = routing.read_text()
        self.assertIn("no Friday deploys", text)
        table = text.split("<!-- roles:start -->")[1].split("<!-- roles:end -->")[0]
        self.assertIn("| `build` | `new/model#max` |", table)
        self.assertNotIn("| `build` | `prov/mid` |", table)
        self.assertEqual(frontmatter_model(build.read_text()), "new/model#max")
        self.assertIn("Run the slow tests too.", build.read_text())
        self.assertEqual(
            (self.project / ".opencode" / "agents" / "planner.md").read_text(), planner_before
        )
        stored = json.loads((self.project / ".agents" / "setup.json").read_text())
        self.assertEqual(stored["roles"]["build"], "new/model#max")

    def test_models_only_needs_an_existing_setup(self):
        with in_sandbox(self):
            view = self.view()
            view.models = self.all_models()
            view.rebuild_models()
            self.to_install_step(view)
            view.handle("m")
        self.assertIn("run the full setup first", view.plan_error)

    def test_an_invalid_setup_json_is_a_hard_stop(self):
        path = self.project / SETUP.SETUP_FILE
        path.parent.mkdir(parents=True)
        path.write_text("{not json")
        with in_sandbox(self):
            view = self.view()
            self.assertIn("invalid .agents/setup.json", view.banner.message)
            view.models = self.all_models()
            view.rebuild_models()
            self.to_install_step(view)
            self.assertIn("invalid .agents/setup.json", view.plan_error)
            self.assertEqual(view.install_table.rows, [])
            view.handle("f")  # force must not clear the refusal
            self.assertIn("invalid .agents/setup.json", view.plan_error)
            before = snapshot_tree(self.project)
            view.handle("\n")
            self.assertIsNone(view.dialog)
            self.assertEqual(snapshot_tree(self.project), before)

    def test_models_only_plans_the_stored_profile_not_the_edited_one(self):
        self.full_setup()
        with in_sandbox(self):
            view = self.view()
            self.to_install_step(view)
            view.handle("m")
            view.profile["project_name"].value = "Leaked edit"
            view.handle("r")
            stored = json.loads(view.planned[SETUP.SETUP_FILE])
        self.assertEqual(stored["profile"]["project_name"], "project")

    def test_a_failed_write_reports_what_landed(self):
        with in_sandbox(self):
            view = self.view()
            view.models = self.all_models()
            view.rebuild_models()
            self.to_install_step(view)
            blocked = self.project / ".agents" / "routing.md"
            blocked.parent.mkdir(parents=True, exist_ok=True)
            blocked.mkdir()  # a directory where the write must go
            view.handle("\n")
            view.handle("y")
            outcome = " ".join(text for text, _ in view.outcome)
            banner = view.banner.message
        self.assertIn("Wrote .agents/setup.json", outcome)
        self.assertIn("Error:", outcome)
        self.assertIn("Error:", banner)
        self.assertTrue((self.project / ".agents" / "setup.json").is_file())

    def test_reloading_a_project_resets_the_install_toggles(self):
        with in_sandbox(self):
            view = self.view()
            view.models_only.checked = True
            view.force.checked = True
            view.claude_on = False
            view.load_project()
        self.assertFalse(view.models_only.checked)
        self.assertFalse(view.force.checked)
        self.assertTrue(view.claude_on)

    def test_no_writes_before_the_final_confirmation(self):
        with in_sandbox(self):
            view = self.view()
            view.models = self.all_models()
            view.rebuild_models()
            app = view.app
            app.section = 3
            app.focus = "pane"
            before = snapshot_tree(self.project)
            app.handle_key(curses.KEY_RIGHT)
            app.handle_key(curses.KEY_RIGHT)
            self.assertEqual(view.step, 2)
            app.handle_key("p")
            self.assertIsInstance(app.modals[-1], PreviewDialog)
            self.assertEqual(snapshot_tree(self.project), before)
            app.handle_key("\x1b")
            self.assertEqual(app.modals, [])
            app.handle_key("\n")
            self.assertIsNotNone(view.dialog)
            self.assertEqual(snapshot_tree(self.project), before)
            app.handle_key("n")  # cancel
            self.assertEqual(snapshot_tree(self.project), before)
            app.handle_key("\n")
            app.handle_key("y")
        self.assertNotEqual(snapshot_tree(self.project), before)


class PreviewTests(SetupCase):
    def test_preview_json_matches_the_detect_report(self):
        self.full_setup("--set", "main_branch=release")
        with in_sandbox(self):
            view = self.view()
            view.handle(curses.KEY_RIGHT)
            view.handle(curses.KEY_RIGHT)
            view.handle("p")
            dialog = view.app.modals[-1]
            self.assertIsInstance(dialog, PreviewDialog)
        report = json.loads(self.setup_cmd("--detect").out)
        self.assertEqual(dialog.report, report)


class RenderTests(SetupCase):
    def test_three_step_navigation_and_disabled_states(self):
        with in_sandbox(self):
            view = self.view()
            detected = view.profile["project_name"].value
            text = self.render(view).text()
            self.assertIn("step 1 of 3: Profile", text)
            for expected in ("1 Profile", "2 Models", "3 Install", "[ Next: models ]"):
                self.assertIn(expected, text)
            view.profile["project_name"].value = ""
            text = self.render(view).text()
            self.assertIn("profile value 'project_name' must be one non-empty line", text)
            view.profile["project_name"].value = detected

            view.handle(curses.KEY_RIGHT)
            text = self.render(view).text()
            self.assertIn("step 2 of 3: Models", text)
            self.assertIn("ROLE", text)
            self.assertIn("MODEL", text)
            self.assertIn("PURPOSE", text)

            view.handle(curses.KEY_RIGHT)  # refused: no models yet
            text = self.render(view).text()
            self.assertIn("step 2 of 3: Models", text)
            self.assertIn("Refused: no model chosen for:", text)

            view.models = self.all_models()
            view.rebuild_models()
            view.handle(curses.KEY_RIGHT)
            text = self.render(view).text()
            self.assertIn("step 3 of 3: Install", text)
            self.assertIn("[ Write ]  enter confirms", text)

    def test_conflict_banner_renders(self):
        self.full_setup()
        (self.project / ".agents" / "routing.md").write_text("mine\n")
        with in_sandbox(self):
            view = self.view()
            self.to_install_step(view)
            text = self.render(view).text()
        self.assertIn("already exist and differ", text)
        self.assertIn("conflict: .agents/routing.md", text)
        self.assertIn("[ Write ]  disabled", text)

    def test_a_written_setup_renders_as_up_to_date(self):
        with in_sandbox(self):
            view = self.view()
            view.models = self.all_models()
            view.rebuild_models()
            self.to_install_step(view)
            view.handle("\n")
            view.handle("y")
            text = self.render(view).text()
        self.assertIn("[ Write ]  already up to date", text)
        self.assertIn("Wrote", text)

    def to_install_step(self, view: SetupView) -> None:
        view.handle(curses.KEY_RIGHT)
        view.handle(curses.KEY_RIGHT)


if __name__ == "__main__":
    unittest.main()
