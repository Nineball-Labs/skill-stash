#!/usr/bin/env python3
"""Open the Workbench: the full-screen interface for stash-skill.

Needs an interactive terminal. Piped input or output is refused with a
pointer back to the command line, whose output is unchanged.
"""

from __future__ import annotations

import argparse
import os
import sys

sys.dont_write_bytecode = True  # never write .pyc files next to the scripts

import stash_common as common  # noqa: E402

REFUSAL = "Refused: the TUI needs an interactive terminal (stdin and stdout must be a TTY)."
INSTEAD = "Use instead: stash-skill list|show|remove, preset, setup, update, doctor"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="stash-skill tui",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    common.add_library_argument(parser)
    parser.add_argument("--no-color", action="store_true", help="disable color (NO_COLOR is honored too)")
    args = parser.parse_args(argv)

    # argparse handles --help first, so `tui --help` still works when piped.
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(REFUSAL, file=sys.stderr)
        print(INSTEAD, file=sys.stderr)
        return 1

    term = os.environ.get("TERM", "")
    if term in ("", "dumb"):
        print(
            f"Refused: the terminal type TERM={term or '(unset)'} cannot run the TUI.",
            file=sys.stderr,
        )
        print(INSTEAD, file=sys.stderr)
        return 1

    os.umask(0o077)  # nothing the TUI writes may be group/other readable
    try:
        import curses

        from stash_tui.app import App
        from stash_tui.theme import Theme
    except ImportError as error:
        print(f"Refused: the TUI needs Python's curses module ({error}).", file=sys.stderr)
        print(INSTEAD, file=sys.stderr)
        return 1

    try:
        library = common.resolve_library_dir(args.library_dir)
        catalog = common.load_catalog(library)
    except (ValueError, common.CatalogError) as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1

    app = App(library, catalog, theme=Theme(no_color=args.no_color))
    try:
        curses.wrapper(app.run)
    except curses.error as error:
        print(f"Refused: the terminal cannot run the TUI ({error}).", file=sys.stderr)
        print(INSTEAD, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
