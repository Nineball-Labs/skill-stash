"""Usage errors stay argparse's own: non-terminal runs are byte-identical.

Every case builds the real parser twice - once with the project's
``common.Parser`` (which raises instead of exiting) and once with argparse's
stock ``error`` - and compares the process's stderr and exit code against a
subprocess run of the same command with piped (non-terminal) streams.
"""

import argparse
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

from helpers import (
    IMPORT_SETTINGS,
    LIBRARY,
    PRESET,
    SAVE_SKILL,
    SETUP,
    SandboxCase,
    add_scripts_path,
    in_sandbox,
)

add_scripts_path()

import stash_bridge as bridge  # noqa: E402
import stash_common as common  # noqa: E402

MODULES = {
    "save-skill": bridge.load("stash_cli_save_skill"),
    "import-settings": bridge.load("stash_cli_import_settings"),
    "library": bridge.load("stash_cli_library"),
    "preset": bridge.load("stash_cli_preset"),
    "setup": bridge.load("stash_cli_setup"),
}

PATHS = {
    "save-skill": SAVE_SKILL,
    "import-settings": IMPORT_SETTINGS,
    "library": LIBRARY,
    "preset": PRESET,
    "setup": SETUP,
}

CASES = {
    "missing positional (top level)": ("save-skill", []),
    "missing subcommand": ("preset", []),
    "missing option and positional (subparser)": ("preset", ["install"]),
    "missing required option (subparser)": ("preset", ["install", "frontend"]),
    "missing sources": ("import-settings", []),
    "missing project": ("setup", []),
    "invalid choice": ("library", ["show", "alpha", "--kind", "bogus"]),
    "unknown option": ("preset", ["install", "frontend", "--to", "X", "--bogus"]),
    "unknown option (top level)": ("save-skill", ["demo", "--bogus"]),
}


def stock_error(module, argv):
    """What a stock argparse parser does for the same argv: (code, stderr)."""
    parser = module.build_parser()
    err = io.StringIO()
    with mock.patch.object(common.Parser, "error", argparse.ArgumentParser.error):
        with contextlib.redirect_stderr(err):
            try:
                parser.parse_args(argv)
            except SystemExit as exit_:
                return exit_.code, err.getvalue()
    raise AssertionError("argparse did not exit")


def stock_main(module, argv):
    """What the script does with argparse's stock error(): (code, stderr)."""
    err = io.StringIO()
    with mock.patch.object(common.Parser, "error", argparse.ArgumentParser.error):
        with contextlib.redirect_stderr(err):
            try:
                code = module.main(argv)
            except SystemExit as exit_:
                code = exit_.code
    return code, err.getvalue()


class CliErrorTests(SandboxCase):
    def setUp(self):
        super().setUp()
        # main() sets a private umask; restore the process's own afterwards.
        umask = os.umask(0)
        os.umask(umask)
        self.addCleanup(os.umask, umask)

    def test_non_terminal_errors_are_byte_identical_to_stock_argparse(self):
        for label, (command, argv) in CASES.items():
            with self.subTest(label):
                expected = stock_error(MODULES[command], argv)
                run = self.run_cmd([sys.executable, str(PATHS[command]), *argv])
                self.assertEqual((run.code, run.err), expected)
                self.assertEqual(run.out, "")

    def test_post_parse_validation_errors_are_byte_identical(self):
        cases = {
            "save: unlocatable skill": ("save-skill", [str(self.tmp / "missing")]),
            "import: --name with two files": (
                "import-settings",
                ["a.json", "b.json", "--name", "x"],
            ),
            "import: invalid --name": ("import-settings", ["a.json", "--name", "Bad/Name"]),
        }
        for label, (command, argv) in cases.items():
            with self.subTest(label):
                with in_sandbox(self):
                    expected = stock_main(MODULES[command], argv)
                run = self.run_cmd([sys.executable, str(PATHS[command]), *argv])
                self.assertEqual((run.code, run.err), expected)
                self.assertEqual(run.out, "")

    def test_a_dumb_term_keeps_the_plain_error(self):
        # TERM=dumb is refused by the same gate a non-terminal stream is; the
        # original error is reprinted and no prompt is built.
        expected = stock_error(MODULES["preset"], ["install"])
        with mock.patch.dict("os.environ", {"TERM": "dumb"}), mock.patch(
            "stash_prompt.usage._prompter", side_effect=AssertionError("prompted")
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = MODULES["preset"].main(["install"])
        self.assertEqual((code, err.getvalue()), expected)


if __name__ == "__main__":
    unittest.main()
