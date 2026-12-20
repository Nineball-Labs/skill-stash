"""Shell completion scripts for bash and zsh: complete, and actually parse."""

import shutil
import subprocess
import sys
import unittest

from helpers import COMPLETION, LAUNCHER, SandboxCase


class CompletionTests(SandboxCase):
    def completion(self, *args: str):
        return self.run_cmd([sys.executable, str(COMPLETION), *args])

    def check_syntax(self, shell: str, script: str) -> None:
        checked = subprocess.run([shell, "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_bash_script_is_complete_and_valid(self):
        run = self.completion("bash")
        self.assertEqual(run.code, 0, run.err)
        for word in ("_stash_skill", "complete -F _stash_skill stash-skill", "doctor", "sync", "completion"):
            self.assertIn(word, run.out)
        self.assertIn("--roles-only", run.out)
        self.check_syntax("bash", run.out)

    def test_zsh_script_is_complete_and_valid(self):
        run = self.completion("zsh")
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("#compdef stash-skill", run.out)
        self.assertIn("_stash_skill", run.out)
        if shutil.which("zsh") is None:
            self.skipTest("zsh is not installed")
        self.check_syntax("zsh", run.out)

    def test_unknown_or_missing_shell_is_an_usage_error(self):
        for args in ((), ("fish",)):
            with self.subTest(args=args):
                run = self.completion(*args)
                self.assertEqual(run.code, 2)

    def test_launcher_dispatches_completion(self):
        run = self.run_cmd([str(LAUNCHER), "completion", "bash"])
        self.assertEqual(run.code, 0, run.err)
        self.assertIn("complete -F _stash_skill", run.out)


if __name__ == "__main__":
    unittest.main()
