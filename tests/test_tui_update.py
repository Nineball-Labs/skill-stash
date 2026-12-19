"""The Update tab and the header badge, against a temp git checkout.

SKILL_STASH_ROOT points the view at the temp repo (update.py supports it), so
behind state, check-now, a successful fast-forward and every refusal are the
CLI's own assess/check_lines/apply_lines output. The badge tests seed the
launcher's cache file and prove the TUI only ever reads it.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from helpers import SandboxCase
from tui_helpers import FakeCanvas, add_scripts_path, in_sandbox

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402


@contextmanager
def in_sandbox_with(case, **env):
    """The sandbox with extra environment values (SKILL_STASH_ROOT here)."""
    with in_sandbox(case):
        with mock.patch.dict(os.environ, case.env(**env), clear=True):
            yield


class UpdateCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.remote = self.tmp / "remote.git"
        self.work = self.tmp / "work"
        self.checkout = self.tmp / "checkout"
        self.git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git(self.tmp, "clone", "-q", str(self.remote), str(self.work))
        (self.work / "file.txt").write_text("one\n")
        self.commit_push("initial")
        self.git(self.tmp, "clone", "-q", str(self.remote), str(self.checkout))

    # ---- helpers -------------------------------------------------------

    def git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        env = self.env(
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.invalid",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.invalid",
        )
        return subprocess.run(
            ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env
        )

    def commit_push(self, message: str) -> None:
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-q", "-m", message)
        self.git(self.work, "push", "-q", "origin", "main")

    def advance_remote(self, content: str = "two\n", message: str = "second") -> None:
        (self.work / "file.txt").write_text(content)
        self.commit_push(message)

    def view(self, root: Path | None = None):
        app = App(self.tmp / "lib", {}, theme=Theme(no_color=True))
        with in_sandbox_with(self, SKILL_STASH_ROOT=str(root or self.checkout)):
            app.update_view.ensure_loaded()
        return app.update_view

    def render(self, view, width: int = 100, height: int = 30) -> FakeCanvas:
        view.app.section = 4
        view.app.focus = "pane"
        view.app.system_tab = 1  # the Update tab
        canvas = FakeCanvas(width, height, view.app.theme)
        view.app.render(canvas)
        return canvas

    def run_key(self, view, key) -> None:
        with in_sandbox_with(self, SKILL_STASH_ROOT=str(view.root)):
            view.handle(key)

    def result_text(self, view) -> str:
        return " ".join(message for _, message in view.result)

    def head(self, repo: Path | None = None) -> str:
        return self.git(repo or self.checkout, "rev-parse", "HEAD").stdout.strip()


class StateTests(UpdateCase):
    def test_state_shows_checkout_branch_upstream_and_position(self):
        view = self.view()
        self.assertEqual(view.root, self.checkout)
        self.assertTrue(view.is_repo)
        self.assertEqual(view.state["branch"], "main")
        self.assertEqual(view.state["upstream"], "origin/main")
        self.assertEqual(view.state["target"], "origin/main")
        self.assertEqual((view.state["behind"], view.state["ahead"]), (0, 0))
        text = self.render(view).text()
        self.assertIn(f"checkout: {self.checkout}", text)
        self.assertIn("branch: main", text)
        self.assertIn("origin/main", text)
        self.assertIn("0 behind, 0 ahead", text)

    def test_launcher_symlink_status_comes_from_check_install(self):
        (self.checkout / "stash-skill").write_text("# launcher\n")
        bin_dir = self.home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        os.symlink(self.checkout / "stash-skill", bin_dir / "stash-skill")
        view = self.view()
        text = self.render(view).text()
        self.assertIn("launcher: installed:", text)
        self.assertIn(str(bin_dir / "stash-skill"), text)

    def test_a_detached_head_is_named(self):
        self.git(self.checkout, "checkout", "-q", "--detach")
        view = self.view()
        self.assertEqual(view.branch_text(), "(detached HEAD)")
        self.assertIn("detached HEAD", self.render(view).text())

    def test_bracket_keys_switch_between_the_system_tabs(self):
        app = App(self.tmp / "lib", {}, theme=Theme(no_color=True))
        app.section = 4
        app.focus = "pane"
        app.handle_key("]")
        self.assertEqual(app.system_tab, 1)
        self.assertIs(app.active_screen(), app.update_view)
        app.handle_key("[")
        self.assertEqual(app.system_tab, 0)
        self.assertIs(app.active_screen(), app.doctor_view)

    def test_position_text_without_a_target(self):
        self.git(self.checkout, "remote", "remove", "origin")
        view = self.view()
        self.assertEqual(view.branch_text(), "main")
        self.assertIsNone(view.state["target"])
        self.assertEqual(view.position_text(), "(no target)")
        self.assertIn("(no target)", self.render(view).text())


class CheckNowTests(UpdateCase):
    def test_check_now_fetches_then_reassesses(self):
        self.advance_remote()
        view = self.view()
        self.assertEqual(view.state["behind"], 0)  # nothing fetched yet
        self.run_key(view, "c")
        self.assertEqual(view.state["behind"], 1)
        self.assertIn("1 commit(s) behind origin/main", self.result_text(view))
        self.assertIn("1 commit(s) behind origin/main", self.render(view).text())

    def test_update_fast_forwards(self):
        self.advance_remote()
        view = self.view()
        self.run_key(view, "u")
        self.assertEqual((self.checkout / "file.txt").read_text(), "two\n")
        self.assertEqual(self.head(), self.head(self.work))
        self.assertEqual(view.state["behind"], 0)
        self.assertIn("updated branch main", self.result_text(view))

    def test_update_when_up_to_date_says_nothing_to_update(self):
        view = self.view()
        self.run_key(view, "u")
        self.assertIn("nothing to update", self.result_text(view))

    def test_tab_and_enter_run_the_focused_button_through_the_app(self):
        self.advance_remote()
        app = App(self.tmp / "lib", {}, theme=Theme(no_color=True))
        app.section = 4
        app.system_tab = 1
        app.focus = "pane"
        with in_sandbox_with(self, SKILL_STASH_ROOT=str(self.checkout)):
            app.handle_key("\t")  # App lets the Update tab claim Tab
            self.assertEqual(app.update_view.button, 1)
            app.handle_key("\n")
        self.assertEqual((self.checkout / "file.txt").read_text(), "two\n")

    def test_tab_cycles_back_to_the_rail_after_the_last_button(self):
        app = App(self.tmp / "lib", {}, theme=Theme(no_color=True))
        app.section = 4
        app.system_tab = 1
        app.focus = "pane"
        with in_sandbox_with(self, SKILL_STASH_ROOT=str(self.checkout)):
            app.handle_key("\t")
            self.assertEqual((app.focus, app.update_view.button), ("pane", 1))
            app.handle_key("\t")  # past the last button: back to the rail
            self.assertEqual((app.focus, app.update_view.button), ("rail", 0))
            app.handle_key("\t")  # and into the pane again
            self.assertEqual((app.focus, app.update_view.button), ("pane", 0))


class RefusalTests(UpdateCase):
    def test_dirty_worktree_refusal_shows_the_cli_text(self):
        (self.checkout / "file.txt").write_text("local edit\n")
        self.advance_remote()
        view = self.view()
        self.run_key(view, "u")
        text = self.result_text(view)
        self.assertIn("uncommitted changes", text)
        self.assertIn("file.txt", text)
        self.assertEqual((self.checkout / "file.txt").read_text(), "local edit\n")

    def test_diverged_branch_refusal_shows_the_cli_text(self):
        self.advance_remote()
        (self.checkout / "local.txt").write_text("local\n")
        self.git(self.checkout, "add", "-A")
        self.git(self.checkout, "commit", "-q", "-m", "local work")
        before = self.head()
        view = self.view()
        self.run_key(view, "u")
        self.assertIn("local commits", self.result_text(view))
        self.assertEqual(self.head(), before)

    def test_no_upstream_refusal_shows_the_cli_text(self):
        self.git(self.checkout, "switch", "-q", "-c", "feat/thing")
        self.advance_remote()
        view = self.view()
        self.run_key(view, "u")
        self.assertIn("no upstream", self.result_text(view))

    def test_detached_head_refusal_shows_the_cli_text(self):
        self.git(self.checkout, "checkout", "-q", "--detach")
        view = self.view()
        self.run_key(view, "u")
        self.assertIn("detached HEAD", self.result_text(view))

    def test_not_a_checkout_shows_the_cli_text(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        view = self.view(plain)
        self.assertFalse(view.is_repo)
        self.run_key(view, "u")
        self.assertIn("not a git checkout", self.result_text(view))

    def test_failed_fast_forward_shows_the_git_detail(self):
        self.advance_remote()
        view = self.view()
        # Resolve the module now: another test may have reloaded the bridge.
        update = bridge.load("stash_cli_update")
        real_git = update.git

        def failing_pull(root, *args, **kwargs):
            if args[:1] == ("pull",):
                return subprocess.CompletedProcess(
                    ["git"], 1, "", "fatal: not possible to fast-forward"
                )
            return real_git(root, *args, **kwargs)

        with in_sandbox_with(self, SKILL_STASH_ROOT=str(self.checkout)):
            with mock.patch.object(update, "git", side_effect=failing_pull):
                view.handle("u")
        text = self.result_text(view)
        self.assertIn("fast-forward failed", text)
        self.assertIn("not possible to fast-forward", text)


class BadgeTests(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"
        self.cache = self.home / ".cache" / "skill-stash" / "update-check.json"

    def seed(self, ok: bool = True, message: str = "1 commit(s) behind origin/main") -> None:
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(json.dumps({"checked_at": time.time(), "ok": ok, "message": message}))

    def badge(self, **env) -> str:
        with in_sandbox_with(self, **env):
            app = App(self.lib, {}, theme=Theme(no_color=True))
            app.refresh_update_badge()
            return app.update_badge

    def test_badge_shown_when_the_cache_reports_an_update(self):
        self.seed()
        self.assertEqual(self.badge(), "⬆ update")

    def test_badge_hidden_when_the_cache_is_empty_or_not_ok(self):
        self.seed(message="")
        self.assertEqual(self.badge(), "")
        self.seed(ok=False)
        self.assertEqual(self.badge(), "")
        self.cache.unlink()
        self.assertEqual(self.badge(), "")

    def test_badge_hidden_when_checks_are_off(self):
        self.seed()
        self.assertEqual(self.badge(SKILL_STASH_UPDATE_CHECK="off"), "")

    def test_the_tui_never_writes_the_cache(self):
        self.seed()
        before = (self.cache.read_bytes(), self.cache.stat().st_mtime_ns)
        self.assertEqual(self.badge(), "⬆ update")
        self.assertEqual((self.cache.read_bytes(), self.cache.stat().st_mtime_ns), before)

    def test_the_badge_renders_in_the_header(self):
        self.seed()
        with in_sandbox_with(self):
            app = App(self.lib, {}, theme=Theme(no_color=True))
            app.refresh_update_badge()
            canvas = FakeCanvas(100, 24, app.theme)
            app.render(canvas)
        self.assertIn("⬆ update", canvas.text())

    def test_run_refreshes_the_badge_at_startup(self):
        app = App(self.lib, {}, theme=Theme(no_color=True))
        app.running = False
        with mock.patch.object(app, "refresh_update_badge") as refresh:
            app.run(mock.Mock())
        refresh.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
