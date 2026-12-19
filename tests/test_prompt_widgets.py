"""Prompt widgets: headless key feeds, captured output and final scrollback."""

import io
import re
import unittest
from unittest import mock

from helpers import FakeKeys as _FakeKeys, add_scripts_path

add_scripts_path()

from stash_prompt.keys import Key  # noqa: E402
from stash_prompt.prompter import Prompter  # noqa: E402
from stash_prompt.terminal import color_enabled  # noqa: E402
from stash_prompt.theme import Theme, clip, display_width  # noqa: E402
from stash_prompt.widgets import (  # noqa: E402
    Cancel,
    Interrupt,
    Option,
    Spinner,
    Writer,
    confirm,
    intro,
    multiselect,
    note,
    outro,
    select,
    summary,
    text,
)

ANSI = re.compile(r"\x1b\[([0-9;]*)([A-Za-z])")


def scrollback(output: str) -> list[str]:
    """Replay clear-line and move-up control into the final screen lines."""
    lines: list[list[str]] = [[]]
    row = column = 0
    index = 0
    while index < len(output):
        match = ANSI.match(output, index)
        if match:
            params, command = match.groups()
            if command == "A":
                row = max(0, row - int(params or 1))
            elif command == "K":
                lines[row] = []
            index = match.end()
            continue
        char = output[index]
        if char == "\r":
            column = 0
        elif char == "\n":
            row += 1
            column = 0
            while len(lines) <= row:
                lines.append([])
        else:
            line = lines[row]
            while len(line) < column:
                line.append(" ")
            if column < len(line):
                line[column] = char
            else:
                line.append(char)
            column += 1
        index += 1
    return ["".join(line) for line in lines]


def rejoin(rows: list[str], original: str) -> str:
    """Put wrapped rows back together, restoring the space each break consumed."""
    out: list[str] = []
    position = 0
    for row in rows:
        out.append(row)
        position += len(row)
        if original[position : position + 1] == " ":
            out.append(" ")
            position += 1
    return "".join(out)


class Stop(Exception):
    """Ends a widget early so its last active frame can be inspected."""


class FakeKeys(_FakeKeys):
    """Keys that stop the widget when the feed runs out."""

    def __init__(self, *keys):
        super().__init__(*keys, on_empty=Stop)


def typed(value: str) -> list[Key]:
    return [Key("text", char) for char in value]


class WidgetCase(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        self.writer = Writer(self.stream)
        self.theme = Theme()

    def output(self) -> str:
        return self.stream.getvalue()

    def screen(self) -> list[str]:
        return scrollback(self.output())

    def visible(self) -> list[str]:
        return [line for line in self.screen() if line.strip()]

    def drawn(self) -> list[str]:
        """Lines of the final active frame, before any collapse."""
        return [line for line in self.screen() if line.startswith(("◆", "│", "└"))]

    def assert_lines_fit(self, width: int) -> None:
        for line in self.screen():
            self.assertLessEqual(display_width(line), width, line)


class SelectTests(WidgetCase):
    def select(self, *keys, **kwargs):
        options = kwargs.pop("options", ["alpha", "beta", "gamma"])
        return select(FakeKeys(*keys), self.writer, "Pick one", options, self.theme, **kwargs)

    def test_arrows_move_and_enter_returns_the_index(self):
        self.assertEqual(self.select(Key("down"), Key("down"), Key("enter")), 2)

    def test_j_and_k_move(self):
        self.assertEqual(self.select(Key("text", "j"), Key("text", "k"), Key("enter")), 0)

    def test_up_wraps_from_the_first_to_the_last(self):
        self.assertEqual(self.select(Key("up"), Key("enter")), 2)

    def test_down_wraps_from_the_last_to_the_first(self):
        self.assertEqual(self.select(Key("down"), Key("enter"), default=2), 0)

    def test_default_is_clamped_to_the_options(self):
        self.assertEqual(self.select(Key("enter"), default=99), 2)
        self.assertEqual(self.select(Key("enter"), default=-5), 0)

    def test_home_and_end(self):
        self.assertEqual(self.select(Key("end"), Key("enter")), 2)
        self.assertEqual(self.select(Key("home"), Key("enter"), default=2), 0)

    def test_escape_raises_cancel(self):
        with self.assertRaises(Cancel):
            self.select(Key("escape"))
        self.assertIn("cancelled", self.output())

    def test_ctrl_c_raises_interrupt(self):
        with self.assertRaises(Interrupt):
            self.select(Key("ctrl-c"))

    def test_submitted_form_shows_the_question_and_the_answer(self):
        self.select(Key("down"), Key("enter"))
        self.assertEqual(self.visible(), ["◇  Pick one", "│  beta", "│"])

    def test_option_hints_are_shown_and_repeated_in_the_answer(self):
        options = [
            Option("~/.claude/skills", "(recorded last time)"),
            Option("~/.agents/skills"),
        ]
        self.select(Key("enter"), options=options)
        self.assertIn("(recorded last time)", self.output())
        self.assertEqual(
            self.visible(),
            ["◇  Pick one", "│  ~/.claude/skills (recorded last time)", "│"],
        )

    def test_long_lists_scroll_within_the_injected_height(self):
        options = [f"option-{index}" for index in range(8)]
        with self.assertRaises(Stop):
            self.select(*[Key("down")] * 4, options=options, height=7)
        shown = [line for line in self.drawn() if "option-" in line]
        self.assertEqual(len(shown), 3)
        self.assertNotIn("option-0", " ".join(shown))
        self.assertIn("option-4", " ".join(shown))
        self.assertIn("↑", " ".join(self.drawn()))
        self.assertIn("↓", " ".join(self.drawn()))

    def test_five_row_terminal_keeps_the_redraw_within_the_screen(self):
        options = [f"option-{index}" for index in range(8)]
        with self.assertRaises(Stop):
            self.select(Key("down"), Key("down"), options=options, height=5)
        # message + one option + both scroll indicators + closer = 5 rows
        self.assertEqual(len(self.drawn()), 5)
        self.assertIn("option-2", " ".join(self.drawn()))

    def test_a_long_settled_answer_wraps_instead_of_clipping(self):
        options = ["a very long option label that cannot possibly fit"]
        self.select(Key("enter"), options=options, width=24)
        self.assert_lines_fit(24)
        rows = [row for row in self.screen() if row]
        self.assertEqual(rows[0], "◇  Pick one")
        self.assertEqual(rows[-1], "│")
        self.assertGreater(len(rows), 3)
        self.assertEqual(rejoin([row[3:] for row in rows[1:-1]], options[0]), options[0])

    def test_scroll_indicators_are_clipped_to_the_injected_width(self):
        options = [f"option-{index}" for index in range(6)]
        with self.assertRaises(Stop):
            self.select(Key("down"), Key("down"), options=options, height=2, width=4)
        self.assert_lines_fit(4)
        self.assertIn("↑", self.output())
        self.assertIn("↓", self.output())

    def test_labels_with_line_breaks_or_tabs_stay_one_row(self):
        self.select(Key("enter"), options=["first\r\nsecond\tthird"])
        # CRLF is one line break: one space, not two.
        self.assertEqual(self.visible(), ["◇  Pick one", "│  first second third", "│"])

    def test_caller_text_cannot_smuggle_control_sequences(self):
        self.select(Key("enter"), options=["la\x1b[2Jbel\x07"])
        output = self.output()
        self.assertNotIn("\x1b[2J", output)  # no clear-screen from a label
        self.assertNotIn("\x07", output)
        self.assertEqual(self.visible(), ["◇  Pick one", "│  label", "│"])

    def test_a_message_with_a_cursor_move_is_neutralized(self):
        select(FakeKeys(Key("enter")), self.writer, "Pick\x1b[5A", ["one"], self.theme)
        self.assertNotIn("\x1b[5A", self.output())
        self.assertIn("Pick", self.output())

    def test_the_current_choice_is_a_filled_circle(self):
        with self.assertRaises(Stop):
            self.select(Key("down"))
        self.assertIn("● beta", self.output())
        self.assertIn("○ alpha", self.output())

    def test_a_wrapped_header_counts_toward_the_height_budget(self):
        message = "A header that wraps over three rows"
        options = [f"option-{index}" for index in range(8)]
        with self.assertRaises(Stop):
            select(FakeKeys(), self.writer, message, options, self.theme, height=6, width=20)
        # Three header rows + one option + the down indicator + the closer.
        self.assertEqual(len(self.drawn()), 6)

    def test_a_long_message_wraps_after_the_gutter_instead_of_clipping(self):
        purpose = (
            "Branches, stages, commits, pushes and opens pull requests for "
            "reviewed work, asking before each step."
        )
        message = f"Model for Git worker ({purpose})"
        with self.assertRaises(Stop):
            select(FakeKeys(), self.writer, message, ["one"], self.theme, width=40)
        rows = self.drawn()
        self.assertTrue(rows[0].startswith("◆  Model for Git worker"), rows)
        self.assert_lines_fit(40)
        # The tail of the purpose is on a continuation row, not clipped away.
        self.assertIn("before each step", "\n".join(rows))
        self.assertNotIn("…", "\n".join(rows))


class MultiselectTests(WidgetCase):
    def multiselect(self, *keys, **kwargs):
        options = kwargs.pop("options", ["alpha", "beta", "gamma"])
        return multiselect(FakeKeys(*keys), self.writer, "Pick many", options, self.theme, **kwargs)

    def test_space_toggles_and_enter_returns_selected_indices(self):
        result = self.multiselect(
            Key("space", " "),
            Key("down"),
            Key("space", " "),
            Key("down"),
            Key("space", " "),
            Key("enter"),
        )
        self.assertEqual(result, [0, 1, 2])

    def test_toggle_off(self):
        self.assertEqual(
            self.multiselect(Key("space", " "), Key("space", " "), Key("enter")), []
        )

    def test_navigation_wraps(self):
        self.assertEqual(
            self.multiselect(Key("up"), Key("space", " "), Key("enter")), [2]
        )

    def test_required_keeps_the_prompt_open(self):
        with self.assertRaises(Stop):
            self.multiselect(Key("enter"), required=True)
        self.assertIn("select at least one", self.output())

    def test_required_accepts_a_selection(self):
        self.assertEqual(
            self.multiselect(Key("enter"), Key("space", " "), Key("enter"), required=True), [0]
        )

    def test_hint_line_is_rendered(self):
        with self.assertRaises(Stop):
            self.multiselect()
        self.assertIn("space toggle · enter confirm", self.output())

    def test_submitted_form_lists_the_labels(self):
        self.multiselect(Key("space", " "), Key("enter"))
        self.assertEqual(self.visible(), ["◇  Pick many", "│  alpha", "│"])

    def test_ctrl_c_raises_interrupt(self):
        with self.assertRaises(Interrupt):
            self.multiselect(Key("ctrl-c"))

    def test_hint_is_clipped_to_the_injected_width(self):
        with self.assertRaises(Stop):
            self.multiselect(width=20)
        self.assert_lines_fit(20)
        self.assertIn("space toggle", self.output())

    def test_required_warning_is_clipped_to_the_injected_width(self):
        with self.assertRaises(Stop):
            self.multiselect(Key("enter"), required=True, width=20)
        self.assert_lines_fit(20)
        self.assertIn("select at least", self.output())

    def test_checked_and_unchecked_squares(self):
        with self.assertRaises(Stop):
            self.multiselect(Key("space", " "), Key("down"))
        self.assertIn("◼ alpha", self.output())
        self.assertIn("◻ beta", self.output())

    def test_checked_starts_from_an_existing_selection(self):
        self.assertEqual(self.multiselect(Key("enter"), checked=[1]), [1])
        # A pre-checked row toggles off like any other.
        self.assertEqual(
            self.multiselect(Key("down"), Key("space", " "), Key("enter"), checked=[1]), []
        )

    def test_five_row_terminal_drops_the_optional_hint(self):
        options = [f"option-{index}" for index in range(8)]
        with self.assertRaises(Stop):
            self.multiselect(Key("down"), options=options, height=5)
        # message + one option + both scroll indicators + closer = 5 rows
        self.assertEqual(len(self.drawn()), 5)
        self.assertNotIn("space toggle", " ".join(self.drawn()))

    def test_a_wrapped_header_counts_toward_the_height_budget(self):
        message = "A header that wraps over three rows"
        options = [f"option-{index}" for index in range(8)]
        with self.assertRaises(Stop):
            multiselect(FakeKeys(), self.writer, message, options, self.theme, height=6, width=20)
        # Three header rows + one option + the down indicator + the closer.
        self.assertLessEqual(len(self.drawn()), 6)


class TextTests(WidgetCase):
    def text(self, *keys, **kwargs):
        return text(FakeKeys(*keys), self.writer, "Name", **kwargs)

    def test_enter_on_empty_returns_the_default(self):
        self.assertEqual(self.text(Key("enter"), default="demo"), "demo")

    def test_the_default_is_shown_as_a_placeholder(self):
        self.text(Key("enter"), default="demo", theme=Theme(color=True))
        self.assertIn("\x1b[2mdemo", self.output())

    def test_typing_editing_and_enter(self):
        self.assertEqual(self.text(*typed("ab"), Key("left"), Key("backspace"), Key("enter")), "b")

    def test_arrows_move_the_cursor(self):
        self.assertEqual(
            self.text(*typed("ac"), Key("left"), *typed("b"), Key("enter")), "abc"
        )

    def test_home_and_end(self):
        self.assertEqual(
            self.text(*typed("ab"), Key("home"), *typed("x"), Key("enter")), "xab"
        )
        self.assertEqual(
            self.text(*typed("ab"), Key("home"), Key("end"), *typed("x"), Key("enter")), "abx"
        )

    def test_delete_removes_under_the_cursor(self):
        self.assertEqual(
            self.text(*typed("ab"), Key("left"), Key("delete"), Key("enter")), "a"
        )

    def test_enter_on_empty_returns_an_empty_string(self):
        self.assertEqual(self.text(Key("enter")), "")

    def test_an_empty_answer_settles_without_an_empty_row(self):
        self.text(Key("enter"))
        self.assertEqual(self.visible(), ["◇  Name", "│"])

    def test_escape_raises_cancel(self):
        with self.assertRaises(Cancel):
            self.text(Key("escape"))

    def test_ctrl_c_raises_interrupt(self):
        with self.assertRaises(Interrupt):
            self.text(Key("ctrl-c"))

    def test_lines_are_clipped_to_the_injected_width(self):
        with self.assertRaises(Stop):
            self.text(default="a long default value", width=12)
        self.assert_lines_fit(12)

    def test_an_empty_search_settles_as_all_models(self):
        text(
            FakeKeys(Key("enter")),
            self.writer,
            "Search models",
            default="(all models)",
            placeholder="words to filter; empty lists all",
            theme=self.theme,
        )
        self.assertEqual(self.visible(), ["◇  Search models", "│  (all models)", "│"])


class ConfirmTests(WidgetCase):
    def confirm(self, *keys, **kwargs):
        return confirm(FakeKeys(*keys), self.writer, "Save?", **kwargs)

    def test_plain_enter_defaults_to_no(self):
        self.assertFalse(self.confirm(Key("enter")))
        self.assertEqual(self.visible(), ["◇  Save?", "│  No", "│"])

    def test_default_can_be_yes_for_non_destructive_steps(self):
        self.assertTrue(self.confirm(Key("enter"), default=True))

    def test_y_and_n_answer_directly(self):
        self.assertTrue(self.confirm(Key("text", "y")))
        self.assertFalse(self.confirm(Key("text", "n")))

    def test_right_toggles_then_enter_answers(self):
        self.assertTrue(self.confirm(Key("right"), Key("enter")))

    def test_escape_raises_cancel(self):
        with self.assertRaises(Cancel):
            self.confirm(Key("escape"))

    def test_ctrl_c_raises_interrupt(self):
        with self.assertRaises(Interrupt):
            self.confirm(Key("ctrl-c"))

    def test_choice_line_is_clipped_to_the_injected_width(self):
        with self.assertRaises(Stop):
            confirm(FakeKeys(), self.writer, "Save?", width=10)
        self.assert_lines_fit(10)


class SettledWrappingTests(WidgetCase):
    """A settled question or answer wraps instead of being clipped away."""

    def assert_wrapped(self, rows, width, message, answer):
        rows = [row for row in rows if row]
        self.assertEqual(rows[0], f"◇  {message}")
        self.assertEqual(rows[-1], "│")
        for row in rows:
            self.assertLessEqual(display_width(row), width, row)
        content = [row[3:] for row in rows[1:-1]]
        self.assertGreater(len(content), 1)
        self.assertEqual(rejoin(content, answer), answer)

    def test_a_long_select_answer_rejoins_at_80_and_40(self):
        answer = (
            "a very long option label that cannot possibly fit in one row, "
            "even at eighty columns"
        )
        for width in (80, 40):
            with self.subTest(width=width):
                stream = io.StringIO()
                select(
                    FakeKeys(Key("enter")), Writer(stream), "Pick one", [answer],
                    Theme(), width=width,
                )
                self.assert_wrapped(scrollback(stream.getvalue()), width, "Pick one", answer)

    def test_a_long_text_answer_rejoins_at_80_and_40(self):
        answer = (
            "a long typed value with spaces and /slashes/that/keeps/going "
            "and going and going"
        )
        for width in (80, 40):
            with self.subTest(width=width):
                stream = io.StringIO()
                text(FakeKeys(Key("enter")), Writer(stream), "Name", default=answer, width=width)
                self.assert_wrapped(scrollback(stream.getvalue()), width, "Name", answer)


class TextWindowTests(WidgetCase):
    """The active text row scrolls around the caret instead of clipping it off."""

    VALUE = "".join(str(index % 10) for index in range(90))

    def run_text(self, *keys, color=False):
        with self.assertRaises(Stop):
            text(
                FakeKeys(*keys), self.writer, "Name", width=80, theme=Theme(color=color)
            )

    def body_rows(self):
        return [line for line in self.screen() if line.startswith("│  ")]

    def last_body_chunk(self):
        chunks = [
            chunk for chunk in self.output().split("\r\x1b[2K") if chunk.startswith("│  ")
        ]
        return chunks[-1]

    def test_end_scrolls_the_value_and_keeps_the_caret_visible(self):
        self.run_text(*typed(self.VALUE), Key("end"), color=True)
        row = self.body_rows()[-1]
        self.assertTrue(row.startswith("│  …"), row)
        self.assertLessEqual(display_width(row), 80, row)
        body = self.last_body_chunk()
        self.assertIn("\x1b[7m", body)
        self.assertGreater(body.index("\x1b[7m"), body.index("…"))
        self.assertTrue(body.rstrip("\n").endswith("\x1b[7m \x1b[0m"), body)

    def test_home_shows_the_start_of_the_value(self):
        self.run_text(*typed(self.VALUE), Key("home"))
        row = self.body_rows()[-1]
        self.assertFalse(row.startswith("│  …"), row)
        self.assertEqual(row, "│  " + self.VALUE[:77])

    def test_end_gives_the_whole_window_to_the_text_before_the_caret(self):
        self.run_text(*typed(self.VALUE), Key("end"))
        row = self.body_rows()[-1]
        # 77 cells after the gutter: the ellipsis, 75 characters, the caret.
        # The old half-window showed only ~38 characters here.
        self.assertEqual(row, "│  …" + self.VALUE[15:] + " ")
        self.assertEqual(display_width(row), 80)


class FakeClock:
    def __init__(self, *times):
        self.times = list(times)

    def __call__(self):
        return self.times.pop(0)


class SpinnerTests(WidgetCase):
    def test_start_tick_and_stop_with_an_injected_clock(self):
        clock = FakeClock(0.0, 0.0, 0.17)
        spinner = Spinner(self.writer, "Installing", self.theme, clock=clock)
        spinner.start()
        spinner.tick()
        spinner.stop()
        self.assertIsNone(spinner._thread)
        output = self.output()
        self.assertIn("⠋ Installing", output)
        self.assertIn("⠹ Installing", output)
        self.assertEqual(self.visible(), ["│  ✓ Installing", "│"])

    def test_stop_with_a_message(self):
        clock = FakeClock(0.0, 0.0)
        spinner = Spinner(self.writer, "Installing", self.theme, clock=clock)
        spinner.start()
        spinner.stop("Installed 3 skills")
        # The final row closes the gutter with exactly one bare bar row.
        self.assertEqual(self.visible(), ["│  ✓ Installed 3 skills", "│"])

    def test_start_is_idempotent(self):
        with mock.patch("stash_prompt.widgets.threading.Thread") as thread:
            spinner = Spinner(
                self.writer,
                "Working",
                self.theme,
                clock=FakeClock(0.0, 0.0),
                threaded=True,
            )
            spinner.start()
            spinner.start()
            self.assertEqual(thread.call_count, 1)
            spinner.stop()
            spinner.stop()
        thread.return_value.join.assert_called_once()

    def test_stop_twice_is_a_no_op(self):
        spinner = Spinner(self.writer, "Working", self.theme, clock=FakeClock(0.0, 0.0))
        spinner.start()
        spinner.stop()
        spinner.stop()
        self.assertEqual(self.output().count("✓"), 1)


class ChromeTests(WidgetCase):
    def test_intro_and_outro(self):
        intro(self.writer, "stash-skill", self.theme)
        outro(self.writer, "Done", self.theme)
        self.assertEqual(self.visible(), ["┌  stash-skill", "│", "└  Done"])

    def test_note(self):
        note(self.writer, "two\nlines", title="Title", theme=self.theme)
        blank = "│" + " " * 9 + "│"
        self.assertEqual(
            self.visible(),
            [
                "│",
                "◇  Title ─╮",
                blank,
                "│  two    │",
                "│  lines  │",
                blank,
                "├─────────╯",
                "│",
            ],
        )

    def test_note_without_a_title_stays_a_plain_gutter(self):
        note(self.writer, "two\nlines", theme=self.theme)
        self.assertEqual(self.visible(), ["│  two", "│  lines", "│"])

    def test_note_box_pads_to_the_widest_line(self):
        note(self.writer, "a\nlonger", title="T", theme=self.theme)
        blank = "│" + " " * 9 + "│"
        self.assertEqual(
            self.visible(),
            ["│", "◇  T ─────╮", blank, "│  a      │", "│  longer │", blank, "├─────────╯", "│"],
        )

    def test_a_short_note_stays_narrow_at_a_wide_terminal(self):
        # The width is a ceiling, not a target: a short note keeps its own size.
        note(self.writer, "two\nlines", title="Title", theme=self.theme, width=80)
        blank = "│" + " " * 9 + "│"
        self.assertEqual(
            self.visible(),
            ["│", "◇  Title ─╮", blank, "│  two    │", "│  lines  │", blank, "├─────────╯", "│"],
        )

    def test_note_strips_control_characters_from_title_and_message(self):
        note(self.writer, "two\x1b[5A\nlines\x07", title="Ti\x1b[2Jtle", theme=self.theme)
        blank = "│" + " " * 9 + "│"
        self.assertEqual(
            self.visible(),
            [
                "│",
                "◇  Title ─╮",
                blank,
                "│  two    │",
                "│  lines  │",
                blank,
                "├─────────╯",
                "│",
            ],
        )

    def test_chrome_text_cannot_move_the_cursor(self):
        intro(self.writer, "one\ntwo", self.theme)
        note(self.writer, "x", title="a\rb", theme=self.theme)
        outro(self.writer, "c\nd", self.theme)
        self.assertNotIn("\r", self.output())
        rows = self.screen()
        self.assertEqual(rows[0], "┌  one two")
        self.assertEqual(rows[1], "│")
        # The intro already ended on a bare bar, so the note has no guide row.
        self.assertEqual(rows[2], "◇  a b ─╮")
        self.assertEqual(rows[3], "│" + " " * 7 + "│")
        self.assertEqual(rows[4], "│  x    │")
        self.assertEqual(rows[5], "│" + " " * 7 + "│")
        self.assertEqual(rows[6], "├───────╯")
        self.assertEqual(rows[7], "│")  # the note closes the gutter
        self.assertEqual(rows[-2], "└  c d")
        self.assertEqual(len(rows), 10)  # 9 rows plus the trailing empty line

    def test_a_settled_prompt_and_a_note_share_one_bare_gutter_row(self):
        select(FakeKeys(Key("enter")), self.writer, "Pick one", ["alpha"], self.theme)
        note(self.writer, "body", title="Title", theme=self.theme)
        visible = self.visible()
        self.assertEqual(visible[:3], ["◇  Pick one", "│  alpha", "│"])
        self.assertEqual(visible[3], "◇  Title ─╮")  # no second bar before the box
        self.assertEqual(visible[-1], "│")  # the note closes the gutter itself
        self.assertEqual(visible.count("│"), 2)

    def test_a_long_note_wraps_inside_the_box_at_the_width(self):
        refused = (
            "Refused: /tmp/"
            + "/".join(["very-long-directory-name"] * 8)
            + "/skills/demo-skill already exists"
        )
        for width in (80, 24):
            with self.subTest(width=width):
                stream = io.StringIO()
                writer = Writer(stream)
                note(writer, refused, title="Refused", theme=self.theme, width=width)
                rows = [row for row in scrollback(stream.getvalue()) if row]
                self.assertEqual(rows[0], "│")
                self.assertIn("╮", rows[1])
                self.assertEqual(rows[-1], "│")
                self.assertTrue(rows[-2].endswith("╯"), rows[-2])
                for row in rows:
                    self.assertLessEqual(display_width(row), width, row)
                content = [
                    row[3:-2].rstrip()
                    for row in rows
                    if row.startswith("│  ") and row.endswith(" │")
                ]
                self.assertEqual(rejoin(content, refused), refused)

    def test_note_ascii_falls_back_through_the_glyph_table(self):
        note(self.writer, "body", title="Title", theme=Theme(encoding="ascii"))
        self.output().encode("ascii")
        blank = "|" + " " * 9 + "|"
        self.assertEqual(
            self.visible(), ["|", "o  Title -+", blank, "|  body   |", blank, "+---------+", "|"]
        )

    def test_summary_renders_the_given_lines_in_the_gutter(self):
        summary(self.writer, ["Saved demo", "Installed 2 files"], self.theme)
        self.assertEqual(
            self.visible(), ["│  Saved demo", "│  Installed 2 files", "│"]
        )

    def test_summary_wraps_without_dropping_text(self):
        line = "Saved demo-skill to " + "/very/long/path" * 5 + "/SKILL.md"
        summary(self.writer, [line], self.theme, width=40)
        rows = [row for row in self.screen() if row]
        self.assertEqual(rows[-1], "│")
        content = rows[:-1]
        self.assertGreater(len(content), 1)
        self.assertEqual("".join(row[3:] for row in content), line)
        for row in content:
            self.assertLessEqual(display_width(row), 40, row)
            self.assertTrue(row.startswith("│  "), row)

    def test_summary_breaks_a_long_path_at_a_separator(self):
        line = "Saved to /home/someone/" + "/".join(["a-long-directory"] * 6) + "/SKILL.md"
        summary(self.writer, [line], self.theme, width=40)
        rows = [row for row in self.screen() if row]
        self.assertEqual(rows[-1], "│")
        content = rows[:-1]
        self.assertGreater(len(content), 1)
        self.assertEqual("".join(row[3:] for row in content), line)
        for row in content:
            self.assertLessEqual(display_width(row), 40, row)
        # Every row but the last ended right after a "/", not mid-segment.
        for row in content[:-1]:
            self.assertTrue(row.endswith("/"), row)

    def test_summary_consumes_the_space_at_a_break(self):
        summary(self.writer, ["aaaa bbbb cccc"], self.theme, width=9)  # 6 content cells
        rows = [row for row in self.screen() if row]
        self.assertEqual(rows[-1], "│")
        content = [row[3:] for row in rows[:-1]]
        self.assertEqual(content, ["aaaa", "bbbb", "cccc"])
        self.assertEqual(" ".join(content), "aaaa bbbb cccc")

    def test_summary_hard_break_consumes_the_space(self):
        # No separator in the first 8 cells: the break is hard, and the space
        # it lands on is consumed like a space break instead of starting a row.
        summary(self.writer, ["xxxxxxxx yyy"], self.theme, width=11)
        rows = [row for row in self.screen() if row]
        self.assertEqual(rows, ["│  xxxxxxxx", "│  yyy", "│"])

    def test_summary_hard_breaks_a_run_without_separators(self):
        line = "x" * 100
        summary(self.writer, [line], self.theme, width=20)
        rows = [row for row in self.screen() if row]
        self.assertEqual(rows[-1], "│")
        content = rows[:-1]
        self.assertEqual("".join(row[3:] for row in content), line)
        for row in content:
            self.assertLessEqual(display_width(row), 20, row)

    def test_exactly_one_bar_closes_gutter_output(self):
        cases = {
            "summary": lambda writer: summary(writer, ["Saved alpha"], self.theme, width=80),
            "boxed note": lambda writer: note(
                writer, "body", title="Title", theme=self.theme, width=80
            ),
            "plain note": lambda writer: note(writer, "body", theme=self.theme, width=80),
        }
        for label, write_gutter in cases.items():
            with self.subTest(label):
                stream = io.StringIO()
                writer = Writer(stream)
                write_gutter(writer)
                select(FakeKeys(Key("enter")), writer, "Pick one", ["alpha"], self.theme, width=80)
                rows = [row for row in scrollback(stream.getvalue()) if row]
                prompt_row = rows.index("◇  Pick one")
                trailing = 0
                for row in reversed(rows[:prompt_row]):
                    if row != "│":
                        break
                    trailing += 1
                self.assertEqual(trailing, 1, rows)
                self.assertEqual(rows[-1], "│")  # the settled prompt keeps its own bar


class EncodingAndColorTests(WidgetCase):
    def run_select(self, theme, width=None):
        select(FakeKeys(Key("enter")), self.writer, "Pick", ["one"], theme, width=width)

    def test_ascii_encoding_falls_back_to_ascii_glyphs(self):
        self.run_select(Theme(encoding="ascii"))
        self.output().encode("ascii")  # raises if any glyph leaked through
        self.assertNotIn("◆", self.output())

    def test_utf8_uses_the_unicode_glyphs(self):
        self.run_select(Theme(encoding="utf-8"))
        for glyph in ("◆", "◇", "│"):
            self.assertIn(glyph, self.output())

    def test_every_glyph_falls_back_individually(self):
        from stash_prompt.theme import ASCII_GLYPHS, GLYPHS

        theme = Theme(encoding="ascii")
        for name in GLYPHS:
            with self.subTest(name=name):
                glyph = theme.glyph(name)
                glyph.encode("ascii")
                self.assertEqual(glyph, ASCII_GLYPHS[name])

    def test_no_color_has_no_sgr_but_keeps_cursor_control(self):
        self.run_select(Theme(color=False))
        output = self.output()
        self.assertNotRegex(output, r"\x1b\[[0-9;]*m")
        self.assertIn("\x1b[2K", output)
        self.assertRegex(output, r"\x1b\[\d+A")

    def test_no_color_env_switches_styles_off(self):
        tty = io.StringIO()
        tty.isatty = lambda: True
        env = {"TERM": "xterm", "NO_COLOR": "1"}
        self.assertFalse(color_enabled(False, tty, env))
        self.assertTrue(color_enabled(False, tty, {"TERM": "xterm"}))
        self.run_select(Theme(color=color_enabled(False, tty, env)))
        self.assertNotRegex(self.output(), r"\x1b\[[0-9;]*m")

    def test_color_adds_sgr(self):
        self.run_select(Theme(color=True))
        self.assertRegex(self.output(), r"\x1b\[[0-9;]*m")

    def test_submitted_line_dims_the_symbol_and_the_answer(self):
        select(FakeKeys(Key("enter")), self.writer, "Pick", ["one"], Theme(color=True))
        self.assertIn("\x1b[2m◇\x1b[0m  Pick", self.output())
        self.assertIn("\x1b[2mone\x1b[0m", self.output())

    def test_ascii_encoding_covers_every_widget(self):
        theme = Theme(encoding="ascii")
        stream = io.StringIO()
        writer = Writer(stream)
        intro(writer, "stash-skill", theme)
        select(FakeKeys(Key("enter")), writer, "Pick", ["one"], theme)
        with self.assertRaises(Stop):
            multiselect(FakeKeys(), writer, "Many", ["a", "b"], theme)
        with self.assertRaises(Stop):
            multiselect(FakeKeys(Key("enter")), writer, "Many", ["a"], theme, required=True)
        text(FakeKeys(Key("enter")), writer, "Name", default="demo", theme=theme)
        confirm(FakeKeys(Key("enter")), writer, "Save?", theme=theme)
        note(writer, "body", title="Title", theme=theme)
        spinner = Spinner(writer, "Working", theme, clock=FakeClock(0.0, 0.0))
        spinner.start()
        spinner.stop()
        summary(writer, ["done"], theme)
        outro(writer, "Done", theme)
        stream.getvalue().encode("ascii")

    def test_latin1_encoding_only_replaces_what_it_cannot_encode(self):
        theme = Theme(encoding="latin-1")
        for name in ("bar", "active"):
            with self.subTest(name=name):
                glyph = theme.glyph(name)
                glyph.encode("latin-1")
                self.assertNotEqual(glyph, "?")


class WidthTests(unittest.TestCase):
    def test_east_asian_characters_take_two_cells(self):
        self.assertEqual(display_width("東"), 2)
        self.assertEqual(display_width("ab東"), 4)

    def test_sgr_sequences_are_zero_width(self):
        self.assertEqual(display_width("\x1b[31mred\x1b[0m"), 3)

    def test_clip_counts_display_cells(self):
        self.assertEqual(clip("東東", 3), "東…")
        self.assertEqual(clip("abcdef", 4), "abc…")

    def test_clip_keeps_styles_and_closes_them(self):
        clipped = clip("\x1b[31mabcdef\x1b[0m", 4)
        self.assertIn("\x1b[31m", clipped)
        self.assertTrue(clipped.endswith("\x1b[0m"))
        self.assertEqual(display_width(clipped), 4)

    def test_clip_closes_a_style_even_when_only_the_ellipsis_fits(self):
        clipped = clip("\x1b[31mab", 1)
        self.assertTrue(clipped.endswith("\x1b[0m"))
        self.assertEqual(display_width(clipped), 1)

    def test_clip_leaves_short_text_alone(self):
        self.assertEqual(clip("abc", 10), "abc")
        self.assertEqual(clip("abc", None), "abc")


class PrompterTests(WidgetCase):
    def test_facade_delegates_to_the_widgets(self):
        prompter = Prompter(
            FakeKeys(Key("down"), Key("enter"), Key("text", "y")),
            self.writer,
            self.theme,
            width=60,
        )
        prompter.intro("stash-skill")
        self.assertEqual(prompter.select("Pick", ["alpha", "beta"]), 1)
        self.assertTrue(prompter.confirm("Save?"))
        prompter.outro("Done")
        self.assertEqual(
            self.visible(),
            [
                "┌  stash-skill",
                "│",
                "◇  Pick",
                "│  beta",
                "│",
                "◇  Save?",
                "│  Yes",
                "│",
                "└  Done",
            ],
        )

    def test_facade_defaults_to_the_terminal_size(self):
        with mock.patch("stash_prompt.terminal.size", return_value=(100, 40)):
            prompter = Prompter(FakeKeys(), self.writer, self.theme)
        self.assertEqual((prompter.width, prompter.height), (100, 40))

    def test_facade_keeps_an_injected_size(self):
        with mock.patch("stash_prompt.terminal.size", return_value=(100, 40)):
            prompter = Prompter(FakeKeys(), self.writer, self.theme, width=60, height=20)
        self.assertEqual((prompter.width, prompter.height), (60, 20))

    def test_facade_spinner(self):
        prompter = Prompter(FakeKeys(), self.writer, self.theme)
        spinner = prompter.spinner(
            "Working", clock=FakeClock(0.0, 0.0), threaded=False
        )
        spinner.start()
        spinner.stop()
        self.assertEqual(self.visible(), ["│  ✓ Working", "│"])


if __name__ == "__main__":
    unittest.main()
