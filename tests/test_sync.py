"""sync: save every installed skill, newest copy wins, nothing overwritten."""

import json
import os
import sys
import unittest
from pathlib import Path

from helpers import LAUNCHER, SYNC, SandboxCase


class SyncTests(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    # ---- helpers ----------------------------------------------------------

    def install(self, root: Path, name: str, body: str = "# Skill\n", mtime: float | None = None) -> Path:
        skill = root / name
        skill.mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text(body)
        if mtime is not None:
            os.utime(skill / "SKILL.md", (mtime, mtime))
        return skill

    def project_skills(self) -> Path:
        return self.cwd / ".agents" / "skills"

    def home_skills(self) -> Path:
        return self.home / ".claude" / "skills"

    def sync(self, *args: str, stdin: str | None = None):
        return self.run_cmd([sys.executable, str(SYNC), "--library-dir", str(self.lib), *args],
                            stdin=stdin)

    def catalog(self) -> dict:
        return json.loads((self.lib / "catalog.json").read_text())

    def saved_names(self) -> list[str]:
        return sorted(item["name"] for item in self.catalog()["skills"])

    # ---- tests ------------------------------------------------------------

    def test_nothing_installed(self):
        run = self.sync("--yes")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("No installed skills found", run.out)
        self.assertFalse(self.lib.exists())

    def test_dry_run_lists_but_saves_nothing(self):
        self.install(self.project_skills(), "alpha")
        self.install(self.home_skills(), "beta")
        run = self.sync("--dry-run")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("Would save 2 skill(s)", run.out)
        self.assertIn("alpha", run.out)
        self.assertIn("beta", run.out)
        self.assertFalse(self.lib.exists())

    def test_yes_saves_every_skill(self):
        source = self.install(self.project_skills(), "alpha")
        self.install(self.home_skills(), "beta")
        run = self.sync("--yes")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("Saved 2 skill(s)", run.out)
        self.assertEqual(self.saved_names(), ["alpha", "beta"])
        self.assertTrue((self.lib / "skills" / "alpha" / "SKILL.md").is_file())
        record = next(i for i in self.catalog()["skills"] if i["name"] == "alpha")
        self.assertEqual(record["install_to"], str(source))

    def test_already_saved_skills_are_skipped(self):
        self.install(self.project_skills(), "alpha")
        self.install(self.project_skills(), "beta")
        run = self.sync("--yes")
        self.assertEqual(run.code, 0, run.err)
        again = self.sync("--yes")
        self.assertEqual(again.code, 0, again.err)
        self.assertIn("Already saved (skipped): alpha, beta", again.out)
        self.assertIn("Nothing new to save", again.out)

    def test_newest_copy_wins(self):
        self.install(self.project_skills(), "alpha", "# Old\n", mtime=1_000_000)
        self.install(self.home_skills(), "alpha", "# New\n", mtime=2_000_000)
        run = self.sync("--yes")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("newest of 2 copies", run.out)
        self.assertEqual((self.lib / "skills" / "alpha" / "SKILL.md").read_text(), "# New\n")

    def test_declined_prompt_saves_nothing(self):
        self.install(self.project_skills(), "alpha")
        run = self.sync(stdin="n\n")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("Nothing saved", run.out)
        self.assertFalse(self.lib.exists())

    def test_confirmed_prompt_saves(self):
        self.install(self.project_skills(), "alpha")
        run = self.sync(stdin="y\n")
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(self.saved_names(), ["alpha"])

    def test_search_dir(self):
        extra = self.tmp / "extra"
        self.install(extra, "gamma")
        run = self.sync("--yes", "--search-dir", str(extra))
        self.assertEqual(run.code, 0, run.err)
        self.assertEqual(self.saved_names(), ["gamma"])
        run = self.sync("--yes", "--search-dir", str(self.tmp / "missing"))
        self.assertEqual(run.code, 1)

    def test_one_refused_skill_does_not_stop_the_rest(self):
        bad = self.install(self.project_skills(), "bad")
        (bad / "notes.txt").write_text("sk-abcdefghijklmnopqrstuvwxyz012345\n")
        self.install(self.project_skills(), "good")
        run = self.sync("--yes")
        self.assertEqual(run.code, 1)
        self.assertIn("Saved 1 skill(s)", run.out)
        self.assertIn("Failed: bad", run.err)
        self.assertEqual(self.saved_names(), ["good"])

    def test_launcher_dispatches_sync(self):
        self.install(self.project_skills(), "alpha")
        run = self.run_cmd([str(LAUNCHER), "sync", "--dry-run", "--library-dir", str(self.lib)])
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("alpha", run.out)


if __name__ == "__main__":
    unittest.main()
