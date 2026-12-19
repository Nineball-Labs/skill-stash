"""The interactive menu: entry registry, flow contract and exit handling."""

import io
import unittest
from pathlib import Path

from helpers import add_scripts_path

add_scripts_path()

from stash_flows import library, presets, save, settings  # noqa: E402
from stash_flows.menu import (  # noqa: E402
    Context,
    Entry,
    default_entries,
    placeholder,
    run_menu,
)
from stash_prompt.keys import Key  # noqa: E402
from stash_prompt.prompter import Prompter  # noqa: E402
from stash_prompt.theme import Theme  # noqa: E402
from stash_prompt.widgets import Cancel, Interrupt, Writer  # noqa: E402

PLANNED = [
    "Save a skill",
    "Import settings",
    "Browse/show/remove library items",
    "Create/edit/install a preset",
    "Set up agent roles for a project",
    "Doctor",
    "Update",
    "Quit",
]


class FakePrompter:
    """Records what the menu asks for and replays queued answers or errors."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.options = []
        self.intros = []
        self.outros = []
        self.notes = []
        self.lines = []
        self.last_line = None
        self.theme = Theme()
        self.writer = self

    def intro(self, title="stash-skill"):
        self.intros.append(title)

    def outro(self, message=""):
        self.outros.append(message)

    def note(self, message, title=None):
        self.notes.append((title, message))

    def select(self, message, options, default=0, height=None):
        self.options.append(list(options))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def line(self, text=""):
        self.lines.append(text)
        self.last_line = text


class FakeKeys:
    def __init__(self, *keys):
        self.keys = list(keys)

    def read(self):
        if not self.keys:
            raise AssertionError("the menu read past the fed keys")
        return self.keys.pop(0)


def quit_index(entries):
    return [entry.label for entry in entries].index("Quit")


class RegistryTests(unittest.TestCase):
    def test_every_planned_entry_is_registered_in_order(self):
        self.assertEqual([entry.label for entry in default_entries()], PLANNED)

    def test_placeholders_note_that_they_are_not_available_yet(self):
        prompt = FakePrompter()
        ctx = Context(library=Path("/tmp/library"))
        landed = (
            "Quit",
            "Save a skill",
            "Import settings",
            "Browse/show/remove library items",
            "Create/edit/install a preset",
        )
        for entry in default_entries():
            if entry.label in landed:
                continue
            with self.subTest(entry=entry.label):
                self.assertEqual(entry.flow(prompt, ctx), 0)
                self.assertEqual(prompt.notes[-1], (entry.label, "not available yet"))

    def test_landed_flows_are_registered(self):
        flows = {entry.label: entry.flow for entry in default_entries()}
        self.assertIs(flows["Save a skill"], save.flow)
        self.assertIs(flows["Import settings"], settings.flow)
        self.assertIs(flows["Browse/show/remove library items"], library.flow)
        self.assertIs(flows["Create/edit/install a preset"], presets.flow)

    def test_placeholder_returns_a_fresh_flow(self):
        first, second = placeholder("Save a skill"), placeholder("Save a skill")
        self.assertIsNot(first, second)


class MenuLoopTests(unittest.TestCase):
    def setUp(self):
        self.ctx = Context(library=Path("/tmp/library"))
        self.entries = default_entries()
        self.quit = quit_index(self.entries)

    def test_enter_runs_the_registered_flow_and_returns_to_the_menu(self):
        calls = []

        def flow(prompt, ctx):
            calls.append(ctx.library)
            return 0

        self.entries[0].flow = flow
        prompt = FakePrompter(0, self.quit)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        self.assertEqual(calls, [self.ctx.library])
        self.assertEqual(prompt.intros, ["stash-skill"])
        self.assertEqual(prompt.outros, ["Bye"])
        self.assertIn("", prompt.lines)  # blank gutter line after the flow
        self.assertEqual(len(prompt.options), 2)  # the menu was shown again

    def test_no_blank_line_after_a_flow_that_ends_on_a_gutter(self):
        def flow(prompt, ctx):
            prompt.writer.line("│")
            return 0

        self.entries[0].flow = flow
        prompt = FakePrompter(0, self.quit)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        # The flow's own gutter line separates its output from the menu.
        self.assertEqual(prompt.lines, ["│"])

    def test_a_gutter_break_separates_gutter_output_from_the_menu(self):
        def flow(prompt, ctx):
            prompt.writer.line("│  Removed skill 'alpha' from the library.")
            return 0

        self.entries[0].flow = flow
        prompt = FakePrompter(0, self.quit)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        # Gutter content gets a bare bar row, not a blank one.
        self.assertEqual(prompt.lines, ["│  Removed skill 'alpha' from the library.", "│"])

    def test_plain_output_gets_a_bar(self):
        def flow(prompt, ctx):
            prompt.writer.line("Saved alpha")
            return 0

        self.entries[0].flow = flow
        prompt = FakePrompter(0, self.quit)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        self.assertEqual(prompt.lines, ["Saved alpha", "│"])

    def test_quit_exits_zero(self):
        prompt = FakePrompter(self.quit)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        self.assertEqual(prompt.outros, ["Bye"])
        self.assertEqual(prompt.lines, [])

    def test_escape_on_the_top_level_menu_quits(self):
        prompt = FakePrompter(Cancel())
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        self.assertEqual(prompt.outros, ["Bye"])

    def test_a_flow_that_backs_out_returns_to_the_menu(self):
        def flow(prompt, ctx):
            raise Cancel()

        self.entries[0].flow = flow
        prompt = FakePrompter(0, self.quit)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 0)
        self.assertEqual(len(prompt.options), 2)

    def test_ctrl_c_prints_cancelled_and_exits_130(self):
        prompt = FakePrompter(Interrupt())
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 130)
        self.assertEqual(prompt.lines, ["Cancelled"])
        self.assertEqual(prompt.outros, [])

    def test_a_sigint_while_selecting_also_exits_130(self):
        prompt = FakePrompter(KeyboardInterrupt())
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 130)
        self.assertEqual(prompt.lines, ["Cancelled"])

    def test_ctrl_c_inside_a_flow_exits_130(self):
        def flow(prompt, ctx):
            raise Interrupt()

        self.entries[0].flow = flow
        prompt = FakePrompter(0)
        self.assertEqual(run_menu(prompt, self.ctx, self.entries), 130)
        self.assertEqual(prompt.lines, ["Cancelled"])


class RealWidgetTests(unittest.TestCase):
    """One run through the real widgets, so the arrows really move."""

    def test_arrows_move_and_enter_runs_the_highlighted_flow(self):
        calls = []

        def alpha(prompt, ctx):
            calls.append("alpha")
            return 0

        def beta(prompt, ctx):
            calls.append("beta")
            return 0

        entries = [Entry("Alpha", alpha), Entry("Beta", beta)]
        stream = io.StringIO()
        prompt = Prompter(
            FakeKeys(Key("down"), Key("enter"), Key("ctrl-c")),
            Writer(stream),
            Theme(),
            width=80,
            height=24,
        )
        result = run_menu(prompt, Context(library=Path("/tmp/library")), entries)
        self.assertEqual(result, 130)
        self.assertEqual(calls, ["beta"])  # Down moved from Alpha to Beta
        self.assertIn("● Alpha", stream.getvalue())
        self.assertIn("● Beta", stream.getvalue())
        self.assertIn("Cancelled", stream.getvalue())

    def test_exactly_one_bar_between_a_flow_note_and_the_menu(self):
        def note_flow(prompt, ctx):
            prompt.note("body", title="Title")
            return 0

        entries = default_entries()
        entries[0].flow = note_flow
        stream = io.StringIO()
        prompt = Prompter(
            FakeKeys(Key("enter"), Key("escape")),
            Writer(stream),
            Theme(),
            width=80,
            height=24,
        )
        self.assertEqual(run_menu(prompt, Context(library=Path("/tmp/library")), entries), 0)
        # Between the note's box and the next menu prompt: the note's own bar only.
        before_menu = stream.getvalue().split("╯", 1)[1].split("◆", 1)[0]
        self.assertEqual(before_menu.count("│\n"), 1, before_menu)


if __name__ == "__main__":
    unittest.main()
