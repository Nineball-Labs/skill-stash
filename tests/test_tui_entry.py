"""`stash-skill tui` behaves at the entry: TTY gate, --help, launcher wiring."""

import sys
import unittest

from helpers import LAUNCHER, SandboxCase
from tui_helpers import SCRIPTS

TUI = SCRIPTS / "tui.py"

REFUSAL = "Refused: the TUI needs an interactive terminal (stdin and stdout must be a TTY)."
INSTEAD = "Use instead: stash-skill list|show|remove, preset, setup, update, doctor"


class TuiEntryTests(SandboxCase):
    def test_piped_stdio_is_refused(self):
        for argv in ([str(LAUNCHER), "tui"], [sys.executable, str(TUI)]):
            with self.subTest(argv=argv):
                run = self.run_cmd(argv)
                self.assertEqual(run.code, 1)
                self.assertEqual(run.err.strip(), REFUSAL + "\n" + INSTEAD)
                self.assertEqual(run.out, "")
                # The refusal must come before curses could draw anything.
                self.assertNotIn("\x1b", run.out + run.err)

    def test_help_works_when_piped(self):
        for argv in ([str(LAUNCHER), "tui", "--help"], [sys.executable, str(TUI), "--help"]):
            with self.subTest(argv=argv):
                run = self.run_cmd(argv)
                self.assertEqual(run.code, 0)
                self.assertIn("usage:", run.out)
                self.assertIn("--library-dir", run.out)
                self.assertIn("--no-color", run.out)


if __name__ == "__main__":
    unittest.main()
