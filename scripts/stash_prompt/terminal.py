"""Terminal plumbing: availability, cbreak mode and terminal capabilities.

POSIX only (termios/tty); every function takes its streams and environment as
arguments so tests never need a real terminal.
"""

from __future__ import annotations

import os
import shutil
import signal
import sys
import termios
import tty
from contextlib import contextmanager
from typing import Iterator, TextIO


def available(
    stream_in: TextIO | None = None,
    stream_out: TextIO | None = None,
    env: dict[str, str] | None = None,
) -> bool:
    """Both streams are a TTY and TERM names a usable terminal."""
    stream_in = sys.stdin if stream_in is None else stream_in
    stream_out = sys.stdout if stream_out is None else stream_out
    env = os.environ if env is None else env
    term = env.get("TERM", "")
    return bool(stream_in.isatty() and stream_out.isatty() and term and term != "dumb")


class Terminal:
    """Put the input stream in cbreak mode and restore it on every exit path.

    Entering requires :func:`available`; the original attributes are saved
    once and restored on exit (also when the body raises). SIGTERM and SIGHUP
    restore them before re-raising with the previous handler, and
    :meth:`suspend` gives cooked mode back around delegated work.
    """

    def __init__(
        self,
        stream_in: TextIO | None = None,
        stream_out: TextIO | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.stream_in = sys.stdin if stream_in is None else stream_in
        self.stream_out = sys.stdout if stream_out is None else stream_out
        self.env = os.environ if env is None else env
        self._fd: int | None = None
        self._saved: list | None = None
        self._handlers: dict[int, object] = {}
        self._entered = False
        self._suspend_depth = 0

    def __enter__(self) -> Terminal:
        if not available(self.stream_in, self.stream_out, self.env):
            raise RuntimeError("interactive prompts need a terminal")
        fd = self.stream_in.fileno()
        saved = termios.tcgetattr(fd)
        self._fd, self._saved = fd, saved
        try:
            self._install_signal_handlers()
            tty.setcbreak(fd)
        except BaseException:
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            finally:
                self._fd, self._saved = None, None
                self._remove_signal_handlers()
            raise
        self._entered = True
        return self

    def __exit__(self, *exc_info: object) -> bool:
        try:
            if self._entered:
                self._restore()
        finally:
            self._entered = False
            self._suspend_depth = 0
            self._fd, self._saved = None, None
            self._remove_signal_handlers()
        return False

    def _restore(self) -> None:
        if self._saved is not None and self._fd is not None:
            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._saved)

    @contextmanager
    def suspend(self) -> Iterator[None]:
        """Restore the original mode around delegated input or a subprocess.

        Nested use is safe: only the outermost suspension gives cooked mode
        back, and only its exit re-enters cbreak.
        """
        if not self._entered:
            yield
            return
        outermost = self._suspend_depth == 0
        if outermost:
            termios.tcsetattr(self._fd, termios.TCSADRAIN, self._saved)
        self._suspend_depth += 1
        try:
            yield
        finally:
            # The terminal may have been closed while this suspension was in
            # flight (its __exit__ resets the depth); never go negative and
            # never re-enter cbreak mode on a terminal that has been left.
            self._suspend_depth = max(0, self._suspend_depth - 1)
            if self._suspend_depth == 0 and self._entered:
                tty.setcbreak(self._fd)

    def _install_signal_handlers(self) -> None:
        for signum in (signal.SIGTERM, signal.SIGHUP):
            self._handlers[signum] = signal.getsignal(signum)
            signal.signal(signum, self._on_signal)

    def _remove_signal_handlers(self) -> None:
        for signum, handler in self._handlers.items():
            signal.signal(signum, handler)
        self._handlers.clear()

    def _on_signal(self, signum: int, frame: object) -> None:
        previous = self._handlers.pop(signum, None)
        self._restore()
        signal.signal(signum, signal.SIG_DFL if previous is None else previous)
        os.kill(os.getpid(), signum)


def size() -> os.terminal_size:
    """The terminal's size (shutil's environment-aware fallback is 80x24)."""
    return shutil.get_terminal_size()


def encoding(stream: TextIO | None = None) -> str:
    """The input stream's encoding, defaulting to UTF-8."""
    stream = sys.stdin if stream is None else stream
    return getattr(stream, "encoding", None) or "utf-8"


def color_enabled(
    no_color: bool = False,
    stream: TextIO | None = None,
    env: dict[str, str] | None = None,
) -> bool:
    """Whether colored output is wanted: NO_COLOR, --no-color and TERM all count."""
    if no_color:
        return False
    env = os.environ if env is None else env
    if env.get("NO_COLOR"):
        return False
    stream = sys.stdout if stream is None else stream
    term = env.get("TERM", "")
    return bool(stream.isatty() and term and term != "dumb")
