"""Terminal plumbing: availability, cbreak enter/exit/suspend, color and size."""

import os
import unittest
from unittest import mock

from helpers import add_scripts_path

add_scripts_path()

from stash_prompt import terminal  # noqa: E402


class FakeStream:
    """The small part of a text stream the terminal code needs."""

    def __init__(self, tty=True, encoding="utf-8"):
        self.tty = tty
        self.encoding = encoding

    def isatty(self):
        return self.tty

    def fileno(self):
        return 7


class AvailableTests(unittest.TestCase):
    def test_both_ttys_with_a_real_term(self):
        stream = FakeStream()
        self.assertTrue(terminal.available(stream, stream, {"TERM": "xterm"}))

    def test_not_a_tty(self):
        tty, plain = FakeStream(), FakeStream(tty=False)
        self.assertFalse(terminal.available(plain, tty, {"TERM": "xterm"}))
        self.assertFalse(terminal.available(tty, plain, {"TERM": "xterm"}))

    def test_unusable_term(self):
        stream = FakeStream()
        for env in ({}, {"TERM": ""}, {"TERM": "dumb"}):
            with self.subTest(env=env):
                self.assertFalse(terminal.available(stream, stream, env))


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.stream = FakeStream()
        self.saved = ["the original attributes"]
        self.tcgetattr = mock.patch.object(
            terminal.termios, "tcgetattr", return_value=self.saved
        ).start()
        self.tcsetattr = mock.patch.object(terminal.termios, "tcsetattr").start()
        self.setcbreak = mock.patch.object(terminal.tty, "setcbreak").start()
        self.signal = mock.patch.object(terminal.signal, "signal").start()
        self.getsignal = mock.patch.object(
            terminal.signal, "getsignal", return_value=terminal.signal.SIG_DFL
        ).start()
        self.addCleanup(mock.patch.stopall)

    def terminal(self):
        return terminal.Terminal(self.stream, self.stream, {"TERM": "xterm"})

    def test_enter_and_exit_restore_the_original_attributes(self):
        with self.terminal():
            self.tcgetattr.assert_called_once_with(7)
            self.setcbreak.assert_called_once_with(7)
        self.tcsetattr.assert_called_once_with(7, terminal.termios.TCSADRAIN, self.saved)

    def test_leaving_restores_attributes_when_the_body_raises(self):
        with self.assertRaises(ValueError):
            with self.terminal():
                raise ValueError("boom")
        self.tcsetattr.assert_called_once_with(7, terminal.termios.TCSADRAIN, self.saved)

    def test_refuses_to_enter_without_a_terminal(self):
        plain = FakeStream(tty=False)
        with self.assertRaises(RuntimeError):
            with terminal.Terminal(plain, plain, {"TERM": "xterm"}):
                pass
        self.tcgetattr.assert_not_called()
        self.setcbreak.assert_not_called()

    def test_suspend_restores_cooked_mode_and_reenters(self):
        with self.terminal() as term:
            self.tcsetattr.reset_mock()
            self.setcbreak.reset_mock()
            with term.suspend():
                self.tcsetattr.assert_called_once_with(
                    7, terminal.termios.TCSADRAIN, self.saved
                )
                self.setcbreak.assert_not_called()
            self.setcbreak.assert_called_once_with(7)

    def test_suspend_reenters_when_the_body_raises(self):
        with self.terminal() as term:
            self.setcbreak.reset_mock()
            with self.assertRaises(ValueError):
                with term.suspend():
                    raise ValueError("boom")
            self.setcbreak.assert_called_once_with(7)

    def test_nested_suspend_restores_and_reenters_only_once(self):
        with self.terminal() as term:
            self.tcsetattr.reset_mock()
            self.setcbreak.reset_mock()
            with term.suspend():
                with term.suspend():
                    self.tcsetattr.assert_called_once_with(
                        7, terminal.termios.TCSADRAIN, self.saved
                    )
                    self.setcbreak.assert_not_called()
                self.setcbreak.assert_not_called()
            self.setcbreak.assert_called_once_with(7)

    def test_closing_the_terminal_inside_suspend_never_reenters_cbreak(self):
        term = self.terminal()
        with term:
            self.setcbreak.reset_mock()
            with term.suspend():
                term.__exit__(None, None, None)  # the terminal goes away mid-suspend
                self.assertEqual(term._suspend_depth, 0)  # __exit__ resets the depth
            # The suspend's finally must clamp at zero, not go to -1.
            self.assertEqual(term._suspend_depth, 0)
            self.setcbreak.assert_not_called()

    def test_suspend_after_exit_does_not_touch_the_terminal(self):
        with self.terminal() as term:
            pass
        self.tcsetattr.reset_mock()
        self.setcbreak.reset_mock()
        with term.suspend():
            pass
        self.tcsetattr.assert_not_called()
        self.setcbreak.assert_not_called()

    def test_enter_restores_everything_when_setcbreak_fails(self):
        self.setcbreak.side_effect = OSError("boom")
        term = self.terminal()
        with self.assertRaises(OSError):
            with term:
                pass
        self.tcsetattr.assert_called_once_with(7, terminal.termios.TCSADRAIN, self.saved)
        calls = [call.args for call in self.signal.call_args_list]
        self.assertEqual(
            calls[-2:],
            [
                (terminal.signal.SIGTERM, terminal.signal.SIG_DFL),
                (terminal.signal.SIGHUP, terminal.signal.SIG_DFL),
            ],
        )
        self.tcsetattr.reset_mock()
        self.setcbreak.reset_mock()
        with term.suspend():
            pass
        self.tcsetattr.assert_not_called()
        self.setcbreak.assert_not_called()

    def test_enter_removes_handlers_installed_before_a_failure(self):
        self.getsignal.side_effect = [terminal.signal.SIG_DFL, OSError("boom")]
        with self.assertRaises(OSError):
            with self.terminal():
                pass
        self.signal.assert_called_with(terminal.signal.SIGTERM, terminal.signal.SIG_DFL)

    def test_signal_handlers_are_restored_on_exit(self):
        with self.terminal():
            pass
        calls = [call.args for call in self.signal.call_args_list]
        self.assertEqual(
            calls[-2:],
            [
                (terminal.signal.SIGTERM, terminal.signal.SIG_DFL),
                (terminal.signal.SIGHUP, terminal.signal.SIG_DFL),
            ],
        )

    def test_signal_restores_the_terminal_before_re_raising(self):
        with self.terminal() as term:
            handler = self.signal.call_args_list[0].args[1]
            self.tcsetattr.reset_mock()
            self.signal.reset_mock()
            order = []
            self.tcsetattr.side_effect = lambda *args: order.append("restore")
            with mock.patch.object(
                terminal.os, "kill", side_effect=lambda *args: order.append("kill")
            ) as kill:
                handler(terminal.signal.SIGTERM, None)
            self.assertEqual(order, ["restore", "kill"])
            self.signal.assert_called_once_with(
                terminal.signal.SIGTERM, terminal.signal.SIG_DFL
            )
            kill.assert_called_once_with(os.getpid(), terminal.signal.SIGTERM)

    def test_signal_with_no_previous_handler_falls_back_to_default(self):
        self.getsignal.return_value = None
        with self.terminal() as term:
            handler = self.signal.call_args_list[0].args[1]
            self.signal.reset_mock()
            with mock.patch.object(terminal.os, "kill"):
                handler(terminal.signal.SIGTERM, None)
            self.signal.assert_called_once_with(
                terminal.signal.SIGTERM, terminal.signal.SIG_DFL
            )


class CapabilityTests(unittest.TestCase):
    def test_size_comes_from_shutil(self):
        expected = os.terminal_size((100, 40))
        with mock.patch.object(
            terminal.shutil, "get_terminal_size", return_value=expected
        ):
            self.assertEqual(terminal.size(), expected)

    def test_encoding_falls_back_to_utf8(self):
        self.assertEqual(terminal.encoding(FakeStream(encoding="latin-1")), "latin-1")
        self.assertEqual(terminal.encoding(FakeStream(encoding=None)), "utf-8")

    def test_color_enabled(self):
        stream = FakeStream()
        self.assertTrue(terminal.color_enabled(False, stream, {"TERM": "xterm"}))
        self.assertFalse(terminal.color_enabled(True, stream, {"TERM": "xterm"}))
        self.assertFalse(
            terminal.color_enabled(False, stream, {"TERM": "xterm", "NO_COLOR": "1"})
        )
        self.assertTrue(
            terminal.color_enabled(False, stream, {"TERM": "xterm", "NO_COLOR": ""})
        )
        self.assertFalse(terminal.color_enabled(False, stream, {"TERM": "dumb"}))
        self.assertFalse(
            terminal.color_enabled(False, FakeStream(tty=False), {"TERM": "xterm"})
        )


class FacadeTests(unittest.TestCase):
    def test_public_names(self):
        import stash_prompt

        for name in (
            "Decoder",
            "Key",
            "Keys",
            "Terminal",
            "available",
            "color_enabled",
            "decode",
            "encoding",
            "size",
        ):
            with self.subTest(name=name):
                self.assertTrue(hasattr(stash_prompt, name))


if __name__ == "__main__":
    unittest.main()
