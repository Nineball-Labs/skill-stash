#!/usr/bin/env python3
"""Interactive entry point: the Clack-style menu for stash-skill.

The launcher routes here only for a bare invocation (optionally with
--library-dir and/or --no-color) on a real terminal; every other invocation
keeps the plain CLI. This script re-checks that gate, resolves the library
with the CLI's wording, and runs the menu until Quit, Esc or Ctrl-C.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402
from stash_flows.menu import Context, run_menu  # noqa: E402
from stash_prompt import (  # noqa: E402
    Interrupt,
    Keys,
    Prompter,
    Terminal,
    Theme,
    Writer,
    available,
    color_enabled,
    encoding,
    size,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stash-skill",
        description="Open the interactive menu (needs a terminal).",
    )
    common.add_library_argument(parser)
    parser.add_argument("--no-color", action="store_true", help="disable colored output")
    return parser


def run(argv=None, stream_in=None, stream_out=None, env=None) -> int:
    """Run the menu; returns the process exit status (never raises for Ctrl-C)."""
    args = build_parser().parse_args(argv)
    stream_in = sys.stdin if stream_in is None else stream_in
    stream_out = sys.stdout if stream_out is None else stream_out
    env = os.environ if env is None else env

    # The launcher only routes here on a terminal, but a direct call may not be.
    if not available(stream_in, stream_out, env):
        print("stash-skill: the interactive menu needs a terminal", file=sys.stderr)
        return 1

    os.umask(0o077)  # everything we create is private to the user
    try:
        library = common.resolve_library_dir(args.library_dir)
    except ValueError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1

    no_color = args.no_color or bool(env.get("NO_COLOR"))
    columns, lines = size()
    prompt = Prompter(
        Keys(stream_in.fileno(), encoding(stream_in)),
        Writer(stream_out),
        Theme(encoding=encoding(stream_in), color=color_enabled(no_color, stream_out, env)),
        width=columns,
        height=lines,
    )
    ctx = Context(library=library, no_color=no_color, width=columns, height=lines)

    try:
        with Terminal(stream_in, stream_out, env):
            return run_menu(prompt, ctx)
    except (Interrupt, KeyboardInterrupt):
        # Ctrl-C also arrives as SIGINT while the terminal is in cbreak mode;
        # by now the context manager has restored it.
        print("Cancelled", file=stream_out)
        return 130


def main() -> int:
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
