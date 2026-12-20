"""Self-update: fast-forward only, cached daily notice, never destructive."""

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

from helpers import LAUNCHER, UPDATE, SandboxCase


class UpdateTests(SandboxCase):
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

    # ---- helpers ----------------------------------------------------------

    def git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess:
        env = self.env(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                       GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
        return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                              capture_output=True, text=True, env=env)

    def commit_push(self, message: str) -> None:
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-q", "-m", message)
        self.git(self.work, "push", "-q", "origin", "main")

    def advance_remote(self, content: str = "two\n", message: str = "second") -> None:
        (self.work / "file.txt").write_text(content)
        self.commit_push(message)

    def update_cmd(self, *args: str, **env: str | None):
        return self.run_cmd(
            [sys.executable, str(UPDATE), *args], SKILL_STASH_ROOT=str(self.checkout), **env
        )

    def head(self, repo: Path | None = None) -> str:
        return self.git(repo or self.checkout, "rev-parse", "HEAD").stdout.strip()

    def cache_file(self) -> Path:
        return self.home / ".cache" / "skill-stash" / "update-check.json"

    # ---- check ------------------------------------------------------------

    def test_check_when_up_to_date(self):
        before = self.head()
        run = self.update_cmd("--check")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("up to date", run.out)
        self.assertEqual(self.head(), before)

    def test_check_reports_behind_and_changes_nothing(self):
        self.advance_remote()
        before = self.head()
        run = self.update_cmd("--check")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("1 commit(s) behind origin/main", run.out)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.checkout / "file.txt").read_text(), "one\n")

    # ---- update -----------------------------------------------------------

    def test_update_fast_forwards(self):
        self.advance_remote()
        run = self.update_cmd()
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("updated branch main", run.out)
        self.assertEqual((self.checkout / "file.txt").read_text(), "two\n")
        self.assertEqual(self.head(), self.head(self.work))

    def test_update_when_up_to_date(self):
        run = self.update_cmd()
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("nothing to update", run.out)

    def test_update_refuses_dirty_worktree(self):
        (self.checkout / "file.txt").write_text("local edit\n")
        self.advance_remote()
        before = self.head()
        run = self.update_cmd()
        self.assertEqual(run.code, 1)
        self.assertIn("uncommitted changes", run.out)
        self.assertIn("file.txt", run.out)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.checkout / "file.txt").read_text(), "local edit\n")

    def test_update_keeps_untracked_files(self):
        (self.checkout / "notes.txt").write_text("mine\n")
        self.advance_remote()
        run = self.update_cmd()
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual((self.checkout / "notes.txt").read_text(), "mine\n")

    def test_update_refuses_diverged_branch(self):
        self.advance_remote()
        (self.checkout / "local.txt").write_text("local\n")
        self.git(self.checkout, "add", "-A")
        self.git(self.checkout, "commit", "-q", "-m", "local work")
        before = self.head()
        run = self.update_cmd()
        self.assertEqual(run.code, 1)
        self.assertIn("local commits", run.out)
        self.assertEqual(self.head(), before)
        self.assertFalse((self.checkout / "file.txt").read_text() == "two\n")

    def test_update_without_upstream_changes_nothing(self):
        self.git(self.checkout, "switch", "-q", "-c", "feat/thing")
        self.advance_remote()
        before = self.head()
        check = self.update_cmd("--check")
        self.assertEqual(check.code, 0, check.err)
        self.assertIn("has no upstream", check.out)
        self.assertIn("git -C", check.out)
        run = self.update_cmd()
        self.assertEqual(run.code, 1)
        self.assertIn("no upstream", run.out)
        self.assertEqual(self.head(), before)

    def test_update_refuses_detached_head(self):
        self.git(self.checkout, "checkout", "-q", "--detach")
        run = self.update_cmd()
        self.assertEqual(run.code, 1)
        self.assertIn("detached HEAD", run.out)

    def test_not_a_git_checkout(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        for args in (["--check"], []):
            run = self.run_cmd([sys.executable, str(UPDATE), *args], SKILL_STASH_ROOT=str(plain))
            self.assertEqual(run.code, 0, run.err)
            self.assertIn("not a git checkout", run.out)

    # ---- --branch ---------------------------------------------------------

    def make_branch(self, name: str, file: str = "release.txt") -> None:
        self.git(self.work, "switch", "-q", "-c", name)
        (self.work / file).write_text(f"{name}\n")
        self.git(self.work, "add", "-A")
        self.git(self.work, "commit", "-q", "-m", f"{name} work")
        self.git(self.work, "push", "-q", "origin", name)
        self.git(self.work, "switch", "-q", "main")

    def test_branch_override_fast_forwards_to_named_branch(self):
        self.make_branch("release")
        run = self.update_cmd("--branch", "release")
        self.assertEqual(run.code, 0, run.err + run.out)
        self.assertIn("updated branch main to origin/release", run.out)
        self.assertTrue((self.checkout / "release.txt").is_file())
        self.assertEqual(self.head(), self.git(self.work, "rev-parse", "release").stdout.strip())

    def test_branch_override_check_reports_and_changes_nothing(self):
        self.make_branch("release")
        before = self.head()
        run = self.update_cmd("--check", "--branch", "release")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("1 commit(s) behind origin/release", run.out)
        self.assertIn("update --branch release", run.out)
        self.assertEqual(self.head(), before)

    def test_branch_override_unknown_branch_lists_known_ones(self):
        run = self.update_cmd("--branch", "nope")
        self.assertEqual(run.code, 1)
        self.assertIn("no remote branch 'nope'", run.out)
        self.assertIn("origin/main", run.out)

    def test_branch_override_refuses_local_commits(self):
        (self.checkout / "local.txt").write_text("local\n")
        self.git(self.checkout, "add", "-A")
        self.git(self.checkout, "commit", "-q", "-m", "local work")
        before = self.head()
        self.make_branch("release")
        run = self.update_cmd("--branch", "release")
        self.assertEqual(run.code, 1)
        self.assertIn("local commits", run.out)
        self.assertEqual(self.head(), before)
        self.assertTrue((self.checkout / "local.txt").is_file())

    def test_branch_override_updates_a_merged_branch_to_main(self):
        # The motivating case: feat/x was merged into main and its upstream is gone.
        self.make_branch("feature", file="feature.txt")
        self.git(self.work, "merge", "-q", "--no-ff", "-m", "Merge feature", "feature")
        self.git(self.work, "push", "-q", "origin", "main")
        self.git(self.checkout, "fetch", "-q")
        self.git(self.checkout, "switch", "-q", "feature")
        self.git(self.checkout, "branch", "--unset-upstream")
        main_tip = self.git(self.work, "rev-parse", "main").stdout.strip()
        run = self.update_cmd("--branch", "main")
        self.assertEqual(run.code, 0, run.err + run.out)
        self.assertEqual(self.head(), main_tip)

    # ---- the cached notice -----------------------------------------------

    def test_notify_is_silent_without_a_terminal(self):
        self.advance_remote()
        run = self.update_cmd("--notify")
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(run.out, "")
        self.assertEqual(run.err, "")
        self.assertFalse(self.cache_file().exists())

    def test_notify_off(self):
        self.advance_remote()
        run = self.update_cmd("--notify", SKILL_STASH_UPDATE_CHECK="off")
        self.assertEqual((run.code, run.out, run.err), (0, "", ""))
        self.assertFalse(self.cache_file().exists())

    def test_notify_prints_and_caches_once_a_day(self):
        self.advance_remote()
        run = self.update_cmd("--notify", SKILL_STASH_UPDATE_CHECK="always")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("1 commit(s) behind origin/main", run.err)
        cache = json.loads(self.cache_file().read_text())
        self.assertTrue(cache["ok"])

        # A second run within a day uses the cache: no fetch, same message,
        # even after the remote moved on.
        self.advance_remote("three\n", "third")
        run = self.update_cmd("--notify", SKILL_STASH_UPDATE_CHECK="always")
        self.assertIn("1 commit(s) behind", run.err)
        self.assertEqual(json.loads(self.cache_file().read_text())["checked_at"], cache["checked_at"])

        # Once the cache is stale it checks again and sees 2 commits.
        cache["checked_at"] = time.time() - 25 * 60 * 60
        self.cache_file().write_text(json.dumps(cache))
        run = self.update_cmd("--notify", SKILL_STASH_UPDATE_CHECK="always")
        self.assertIn("2 commit(s) behind", run.err)

    def test_notify_survives_unreachable_remote(self):
        subprocess.run(["rm", "-rf", str(self.remote)], check=True)
        run = self.update_cmd("--notify", SKILL_STASH_UPDATE_CHECK="always")
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(run.err, "")
        self.assertFalse(json.loads(self.cache_file().read_text())["ok"])

    # ---- launcher ---------------------------------------------------------

    def test_launcher_update_subcommand(self):
        self.advance_remote()
        run = self.run_cmd([str(LAUNCHER), "update", "--check"], SKILL_STASH_ROOT=str(self.checkout))
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("behind", run.out)


if __name__ == "__main__":
    unittest.main()
