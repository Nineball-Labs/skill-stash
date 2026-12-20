"""The interactive entry point: launcher routing, the gate and the wiring."""

import importlib.util
import os
import pty
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

from helpers import LAUNCHER, SCRIPTS, SandboxCase, add_scripts_path

add_scripts_path()

# The exact stderr of a bare launcher invocation when stdout is not a TTY:
# the plain CLI's argparse error, byte for byte.
BARE_USAGE = (
    "usage: stash-skill [-h] [--search-dir DIR] [--library-dir DIR]\n"
    "                   [--source SOURCE] [--install-to INSTALL_TO]\n"
    "                   skill\n"
    "stash-skill: error: the following arguments are required: skill\n"
)


def load_interactive():
    path = SCRIPTS / "stash_interactive.py"
    spec = importlib.util.spec_from_file_location("stash_interactive", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeIn:
    def __init__(self, tty=True, encoding="utf-8"):
        self.tty = tty
        self.encoding = encoding

    def isatty(self):
        return self.tty

    def fileno(self):
        return 7


class FakeOut:
    def __init__(self, tty=True):
        self.tty = tty
        self.text = ""

    def isatty(self):
        return self.tty

    def write(self, text):
        self.text += text

    def flush(self):
        pass


def run_in_pty(case, argv, **env):
    """Run argv with stdin/stdout/stderr on a pseudo-terminal; return (code, output)."""
    master, slave = pty.openpty()
    process = None
    try:
        process = subprocess.Popen(
            argv,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            cwd=str(case.cwd),
            env=case.env(**env),
            close_fds=True,
        )
        os.close(slave)
        slave = None
        chunks = []
        while True:
            try:
                data = os.read(master, 1024)
            except OSError:  # the child closed the terminal
                break
            if not data:
                break
            chunks.append(data)
        return process.wait(timeout=60), b"".join(chunks).decode("utf-8", "replace")
    finally:
        if slave is not None:
            os.close(slave)
        os.close(master)
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()


@unittest.skipUnless(hasattr(pty, "openpty"), "needs a pseudo-terminal")
class LauncherRoutingTests(SandboxCase):
    def make_python_shim(self):
        """A fake python3 that prints the call it was given and NO_COLOR."""
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir(exist_ok=True)
        shim = bin_dir / "python3"
        shim.write_text(
            "#!/bin/sh\n"
            "printf 'CALL %s\\n' \"$*\"\n"
            "printf 'NO_COLOR %s\\n' \"${NO_COLOR-}\"\n"
        )
        shim.chmod(0o755)
        return bin_dir

    def route(self, *args):
        bin_dir = self.make_python_shim()
        code, output = run_in_pty(
            self,
            [str(LAUNCHER), *args],
            TERM="xterm",
            PATH=f"{bin_dir}:{os.environ.get('PATH', '')}",
        )
        self.assertEqual(code, 0, output)
        calls = [line for line in output.splitlines() if line.startswith("CALL ")]
        colors = [line for line in output.splitlines() if line.startswith("NO_COLOR ")]
        self.assertTrue(calls)
        return calls[-1], colors[-1]

    def test_bare_and_menu_options_route_to_the_menu(self):
        cases = [
            ([], "", ""),
            (["--no-color"], "", "1"),
            (["--library-dir", "X"], "--library-dir X", ""),
            (["--library-dir=X"], "--library-dir=X", ""),
            (["--no-color", "--library-dir", "X"], "--library-dir X", "1"),
            (["--library-dir", "X", "--no-color"], "--library-dir X", "1"),
        ]
        for args, tail, no_color in cases:
            with self.subTest(args=args):
                call, color = self.route(*args)
                self.assertIn("/scripts/stash_interactive.py", call)
                self.assertTrue(call.endswith(f"stash_interactive.py {tail}".rstrip()), call)
                self.assertNotIn("--no-color", call)
                self.assertEqual(color, f"NO_COLOR {no_color}")

    def test_commands_still_dispatch_to_the_plain_cli(self):
        cases = [
            (["list"], "/scripts/library.py list", ""),
            (["--library-dir", "X", "skillpath"], "/scripts/save-skill.py --library-dir X skillpath", ""),
            (["--source", "X"], "/scripts/save-skill.py --source X", ""),
            # --no-color is only stripped on the menu route.
            (["--no-color", "list"], "/scripts/save-skill.py --no-color list", ""),
            # --library-dir followed by an option is not a menu invocation.
            (["--library-dir", "--no-color"], "/scripts/save-skill.py --library-dir --no-color", ""),
            (["--library-dir="], "/scripts/save-skill.py --library-dir=", ""),
        ]
        for args, tail, no_color in cases:
            with self.subTest(args=args):
                call, color = self.route(*args)
                self.assertTrue(call.endswith(tail), call)
                self.assertEqual(color, f"NO_COLOR {no_color}")

    def test_bare_non_tty_keeps_the_exact_usage_error(self):
        run = self.run_cmd([str(LAUNCHER)], SKILL_STASH_UPDATE_CHECK="off")
        self.assertEqual(run.code, 2)
        self.assertEqual(run.out, "")
        self.assertEqual(run.err, BARE_USAGE)


class EntryGateTests(unittest.TestCase):
    def setUp(self):
        self.module = load_interactive()
        self.tty_in = FakeIn()
        self.tty_out = FakeOut()
        self.plain = FakeIn(tty=False)
        # run() sets a private umask; restore the process's own afterwards.
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)

    def test_without_a_terminal_it_refuses_and_never_enters_raw_mode(self):
        err = StringIO()
        with mock.patch.object(self.module, "Terminal") as terminal, redirect_stderr(err):
            code = self.module.run([], self.plain, self.tty_out, {"TERM": "xterm"})
        self.assertEqual(code, 1)
        terminal.assert_not_called()
        self.assertIn("needs a terminal", err.getvalue())
        self.assertEqual(self.tty_out.text, "")

    def test_a_dumb_term_is_refused_too(self):
        err = StringIO()
        with mock.patch.object(self.module, "Terminal") as terminal, redirect_stderr(err):
            code = self.module.run([], self.tty_in, self.tty_out, {"TERM": "dumb"})
        self.assertEqual(code, 1)
        terminal.assert_not_called()
        self.assertIn("needs a terminal", err.getvalue())

    def test_a_bad_library_path_uses_the_cli_wording(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "not-a-directory"
            path.write_text("x")
            err = StringIO()
            with mock.patch.object(self.module, "Terminal") as terminal, redirect_stderr(err):
                code = self.module.run(
                    ["--library-dir", str(path)], self.tty_in, self.tty_out, {"TERM": "xterm"}
                )
        self.assertEqual(code, 1)
        terminal.assert_not_called()
        self.assertEqual(err.getvalue(), f"Refused: library location is not a directory: {path}\n")

    def test_the_menu_gets_the_real_terminal_size(self):
        captured = {}
        context = mock.MagicMock()
        context.__enter__.return_value = context
        context.__exit__.return_value = False

        def fake_menu(prompt, ctx):
            captured["prompt"] = prompt
            captured["ctx"] = ctx
            return 0

        with mock.patch.object(self.module, "Terminal", return_value=context), mock.patch.object(
            self.module, "run_menu", side_effect=fake_menu
        ), mock.patch.object(self.module, "size", return_value=(101, 37)):
            code = self.module.run([], self.tty_in, self.tty_out, {"TERM": "xterm"})
        self.assertEqual(code, 0)
        self.assertEqual((captured["prompt"].width, captured["prompt"].height), (101, 37))
        self.assertEqual((captured["ctx"].width, captured["ctx"].height), (101, 37))
        self.assertEqual(captured["ctx"].no_color, False)
        context.__exit__.assert_called_once()

    def test_ctrl_c_prints_cancelled_and_exits_130(self):
        context = mock.MagicMock()
        context.__enter__.return_value = context
        context.__exit__.return_value = False
        with mock.patch.object(self.module, "Terminal", return_value=context), mock.patch.object(
            self.module, "run_menu", side_effect=KeyboardInterrupt
        ), mock.patch.object(self.module, "size", return_value=(80, 24)):
            code = self.module.run([], self.tty_in, self.tty_out, {"TERM": "xterm"})
        self.assertEqual(code, 130)
        self.assertEqual(self.tty_out.text, "Cancelled\n")

    def run_capturing(self, argv, env):
        captured = {}
        context = mock.MagicMock()
        context.__enter__.return_value = context
        context.__exit__.return_value = False

        def fake_menu(prompt, ctx):
            captured["ctx"] = ctx
            captured["theme"] = prompt.theme
            return 0

        with mock.patch.object(self.module, "Terminal", return_value=context), mock.patch.object(
            self.module, "run_menu", side_effect=fake_menu
        ), mock.patch.object(self.module, "size", return_value=(80, 24)):
            self.module.run(argv, self.tty_in, self.tty_out, env)
        return captured

    def test_no_color_flag_reaches_the_context(self):
        captured = self.run_capturing(["--no-color"], {"TERM": "xterm"})
        self.assertTrue(captured["ctx"].no_color)
        self.assertFalse(captured["theme"].color)

    def test_no_color_env_reaches_the_context(self):
        captured = self.run_capturing([], {"TERM": "xterm", "NO_COLOR": "1"})
        self.assertTrue(captured["ctx"].no_color)
        self.assertFalse(captured["theme"].color)


if __name__ == "__main__":
    unittest.main()
