"""Recover from a missing-argument usage error with the interactive flows.

A CLI whose required arguments are missing on a terminal offers the matching
flow instead of the bare argparse error. Everything else - an invalid choice,
an unknown option, a malformed value, a fully specified command and every
non-terminal run - keeps argparse's own error and exit code 2.

The gate and the session handling are the interactive menu's: the same
:func:`stash_prompt.terminal.available` check, the :class:`Terminal` context,
umask 0o077, ``Cancelled`` with exit 130 on Ctrl-C, and the original error
reprinted (exit 2) on Esc.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys

from .prompter import Prompter
from .terminal import Terminal, available
from .widgets import Cancel, Interrupt

# argparse's wording for a missing positional or required option; the only
# usage error that opens a flow.
MISSING = "the following arguments are required:"


def is_missing_required(error: Exception) -> bool:
    """Whether error is argparse's message for missing required input."""
    return str(getattr(error, "message", "")).startswith(MISSING)


def reprint(error) -> int:
    """Write the original argparse error to stderr, byte for byte; return 2.

    With stderr closed (None) nothing is written, so the exit code is still 2.
    """
    if sys.stderr is not None:
        parser = error.parser
        sys.stderr.write(parser.format_usage())
        sys.stderr.write(f"{parser.prog}: error: {error.message}\n")
    return 2


def probe(parser: argparse.ArgumentParser, argv, allow_extras: bool = False):
    """Parse argv permissively; None when argparse would reject something.

    The probe parser has every positional optional and every option at its
    default, so it only answers "which values were given". Anything it cannot
    place - an unknown option, a bad choice - means the original error stands.

    With ``allow_extras`` unplaceable arguments are ignored: the preset
    routing uses that first pass only to learn which subcommand was named.
    """
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            args, extras = parser.parse_known_args(argv)
    except SystemExit:
        return None
    if extras and not allow_extras:
        return None
    return args


def route(prompt, argv, parser, choose, accept=None):
    """Probe argv, resolve the library, then call ``choose(ctx, probed)``.

    ``accept`` may veto the probe before anything is resolved or shown.
    Returns None when the probe cannot be honored or the flow asked nothing
    (the caller reprints the original error), 1 after a library refusal, or
    choose's exit code.
    """
    probed = probe(parser, argv)
    if probed is None or (accept is not None and not accept(probed)):
        return None
    ctx = context(getattr(probed, "library_dir", None), prompt)
    if ctx is None:
        return 1
    result = choose(ctx, probed)
    if not prompt.asked:
        # Nothing was asked (an empty library or catalog, a named item that is
        # gone): the flow only printed notes, so the original usage error is
        # the honest outcome, not its exit code.
        return None
    return result


def context(library_dir, prompt=None):
    """The menu Context for a probe's --library-dir, or None after a refusal."""
    import stash_common as common

    try:
        library = common.resolve_library_dir(library_dir)
    except ValueError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return None
    from stash_flows.menu import Context

    return Context(
        library=library,
        width=getattr(prompt, "width", None),
        height=getattr(prompt, "height", None),
    )


def _prompter() -> Prompter:
    """The real prompter over this process's terminal (tests patch this)."""
    return Prompter.from_terminal()


def run(error, argv, flow) -> int:
    """Offer flow for a missing argument on a terminal; else reprint error.

    ``flow(prompt, argv)`` returns the session's exit code, or None when argv
    holds something the flow cannot honor or the flow asked nothing (the
    original error is reprinted). Esc reprints the error and returns 2; Ctrl-C
    prints ``Cancelled`` and returns 130. Closed stdio counts as no terminal.
    """
    if (
        not is_missing_required(error)
        or sys.stdin is None
        or sys.stdout is None
        or not available()
    ):
        return reprint(error)
    try:
        with Terminal():
            os.umask(0o077)  # everything the flows create is private to the user
            result = flow(_prompter(), list(argv))
    except Cancel:
        return reprint(error)
    except (Interrupt, KeyboardInterrupt):
        print("Cancelled")
        return 130
    return reprint(error) if result is None else result


__all__ = ["context", "is_missing_required", "probe", "reprint", "route", "run"]
