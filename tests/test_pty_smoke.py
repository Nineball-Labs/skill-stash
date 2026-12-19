"""Smoke test of the interactive prompts on a real pseudo-terminal.

The real launcher runs against a temporary HOME/XDG in a pty it controls.
Each step waits for an expected marker before sending keys (never a sleep),
and every read is bounded by select() so a broken prompt fails the test
instead of hanging it.
"""

from __future__ import annotations

import os
import select
import subprocess
import time
import unittest

try:
    import fcntl
    import pty
    import termios
except ImportError:  # no POSIX pseudo-terminals: skip the whole module's tests
    fcntl = pty = termios = None

from helpers import LAUNCHER, SandboxCase

ESC = b"\x1b"
CTRL_C = b"\x03"
TIMEOUT = 10.0
MENU = b"What would you like to do?"


@unittest.skipUnless(
    pty is not None and hasattr(pty, "openpty"), "needs a pseudo-terminal"
)
class PtySmokeTests(SandboxCase):
    def spawn(self, *args):
        """Run the launcher on a pty; returns (process, master, restore, saved)."""
        master, slave = pty.openpty()
        saved = termios.tcgetattr(slave)
        restore = os.dup(slave)  # to put the terminal back afterwards

        def controlling_terminal():
            # The pty must be this child's controlling terminal, so Ctrl-C
            # reaches it as SIGINT exactly as it would in a real shell.
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        try:
            process = subprocess.Popen(
                [str(LAUNCHER), *args],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=str(self.cwd),
                env=self.env(TERM="xterm", SKILL_STASH_UPDATE_CHECK="off"),
                close_fds=True,
                preexec_fn=controlling_terminal,
            )
        except BaseException:
            os.close(slave)
            os.close(restore)
            os.close(master)
            raise
        os.close(slave)
        return process, master, restore, saved

    def read_until(self, master, output: bytes, marker: bytes) -> bytes:
        """Accumulate output until marker appears; every read is bounded."""
        deadline = time.monotonic() + TIMEOUT
        while marker not in output:
            remaining = deadline - time.monotonic()
            self.assertGreater(
                remaining, 0, f"timed out waiting for {marker!r}: {output!r}"
            )
            if not select.select([master], [], [], remaining)[0]:
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:  # the child closed the terminal
                break
            if not chunk:
                break
            output += chunk
        self.assertIn(marker, output)
        return output

    def run_in_pty(self, args, keys: bytes, marker: bytes):
        """Run the launcher, wait for marker, send keys; returns (code, output)."""
        process, master, restore, saved = self.spawn(*args)
        output = b""
        try:
            output = self.read_until(master, output, marker)
            os.write(master, keys)
            code = process.wait(timeout=TIMEOUT)
            # Drain what the child wrote before exiting, still bounded.
            deadline = time.monotonic() + TIMEOUT
            while time.monotonic() < deadline and select.select(
                [master], [], [], 0.2
            )[0]:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                output += chunk
            return code, output.decode("utf-8", "replace")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            if termios.tcgetattr(restore) != saved:
                termios.tcsetattr(restore, termios.TCSADRAIN, saved)
            os.close(restore)
            os.close(master)

    def test_menu_escape_quits_cleanly(self):
        code, output = self.run_in_pty([], ESC, MENU)
        self.assertEqual(code, 0, output)
        self.assertIn("Bye", output)

    def test_missing_argument_escape_reprints_the_usage_error(self):
        skill = self.make_skill(self.tmp / "src", "alpha")
        self.assertEqual(self.save_skill(str(skill)).code, 0)
        self.assertEqual(self.preset("add", "front", "alpha").code, 0)
        code, output = self.run_in_pty(["preset", "install"], ESC, b"Which preset?")
        self.assertEqual(code, 2, output)
        self.assertIn("usage:", output)
        self.assertIn("the following arguments are required: name, --to", output)

    def test_ctrl_c_cancels_with_130(self):
        code, output = self.run_in_pty([], CTRL_C, MENU)
        self.assertEqual(code, 130, output)
        self.assertIn("Cancelled", output)


if __name__ == "__main__":
    unittest.main()
