"""`stash-skill tui` behaves at the entry: TTY gate, TERM gate, --help, wiring."""

import contextlib
import io
import os
import sys
import unittest
from unittest import mock

from helpers import LAUNCHER, SandboxCase
from tui_helpers import SCRIPTS, add_scripts_path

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


class TerminalTests(SandboxCase):
    """The in-process entry, with a fake TTY and an injected curses."""

    def run_main(self, term: str | None = "xterm", wrapper=None, argv=()):
        add_scripts_path()
        import tui

        tty = mock.Mock()
        tty.isatty.return_value = True
        env = {"TERM": term} if term is not None else {}
        err = io.StringIO()
        previous = os.umask(0o022)
        try:
            with (
                mock.patch("sys.stdin", tty),
                mock.patch("sys.stdout", tty),
                mock.patch.dict(os.environ, env, clear=False),
                mock.patch("curses.wrapper", wrapper or mock.Mock()),
                contextlib.redirect_stderr(err),
            ):
                if term is None:
                    os.environ.pop("TERM", None)
                code = tui.main(list(argv) or ["--library-dir", str(self.tmp / "lib")])
        finally:
            os.umask(previous)
        return code, err.getvalue()

    def test_dumb_terminal_is_refused_before_curses(self):
        import curses

        wrapper = mock.Mock(side_effect=AssertionError("curses must not start"))
        code, err = self.run_main(term="dumb", wrapper=wrapper)
        self.assertEqual(code, 1)
        self.assertIn("TERM=dumb", err)
        self.assertIn(INSTEAD, err)
        self.assertNotIn("Traceback", err)
        wrapper.assert_not_called()

    def test_missing_term_is_refused(self):
        code, err = self.run_main(term=None)
        self.assertEqual(code, 1)
        self.assertIn("TERM=(unset)", err)
        self.assertIn(INSTEAD, err)

    def test_a_failed_curses_init_is_a_refusal_not_a_traceback(self):
        import curses

        wrapper = mock.Mock(side_effect=curses.error("no usable terminal"))
        code, err = self.run_main(term="xterm-256color", wrapper=wrapper)
        self.assertEqual(code, 1)
        self.assertIn("cannot run the TUI", err)
        self.assertIn("no usable terminal", err)
        self.assertIn(INSTEAD, err)
        self.assertNotIn("Traceback", err)

    def test_an_ordinary_terminal_starts_and_exits_cleanly(self):
        wrapper = mock.Mock(return_value=None)
        code, err = self.run_main(term="xterm-256color", wrapper=wrapper)
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        wrapper.assert_called_once()


if __name__ == "__main__":
    unittest.main()
