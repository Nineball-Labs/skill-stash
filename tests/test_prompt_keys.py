"""Key decoding: escape sequences, control keys and UTF-8 split across chunks."""

import os
import unittest
from unittest import mock

from helpers import add_scripts_path

add_scripts_path()

from stash_prompt import keys as keymod  # noqa: E402
from stash_prompt.keys import Decoder, Key, decode  # noqa: E402


class DecodeTests(unittest.TestCase):
    def test_arrow_keys(self):
        cases = {
            b"\x1b[A": "up",
            b"\x1b[B": "down",
            b"\x1b[C": "right",
            b"\x1b[D": "left",
            b"\x1bOA": "up",
            b"\x1bOB": "down",
        }
        for data, name in cases.items():
            with self.subTest(data=data):
                self.assertEqual(decode(data), [Key(name)])

    def test_enter_from_carriage_return_or_newline(self):
        self.assertEqual(decode(b"\r"), [Key("enter")])
        self.assertEqual(decode(b"\n"), [Key("enter")])

    def test_tab(self):
        self.assertEqual(decode(b"\t"), [Key("tab")])

    def test_space_toggles_and_inserts(self):
        self.assertEqual(decode(b" "), [Key("space", " ")])

    def test_backspace_variants(self):
        self.assertEqual(decode(b"\x7f"), [Key("backspace")])
        self.assertEqual(decode(b"\x08"), [Key("backspace")])

    def test_ctrl_c(self):
        self.assertEqual(decode(b"\x03"), [Key("ctrl-c")])

    def test_lone_escape(self):
        self.assertEqual(decode(b"\x1b"), [Key("escape")])

    def test_escape_followed_by_a_non_sequence(self):
        self.assertEqual(decode(b"\x1bq"), [Key("escape"), Key("text", "q")])

    def test_home_and_end(self):
        for data in (b"\x1b[H", b"\x1bOH", b"\x1b[1~"):
            with self.subTest(data=data):
                self.assertEqual(decode(data), [Key("home")])
        for data in (b"\x1b[F", b"\x1bOF", b"\x1b[4~"):
            with self.subTest(data=data):
                self.assertEqual(decode(data), [Key("end")])

    def test_page_up_and_down(self):
        self.assertEqual(decode(b"\x1b[5~"), [Key("page-up")])
        self.assertEqual(decode(b"\x1b[6~"), [Key("page-down")])

    def test_plain_text(self):
        self.assertEqual(decode(b"ab"), [Key("text", "a"), Key("text", "b")])


class DecoderTests(unittest.TestCase):
    def feed_all(self, *chunks):
        decoder = Decoder()
        keys = []
        for chunk in chunks:
            keys.extend(decoder.feed(chunk))
        keys.extend(decoder.flush())
        return keys

    def test_multibyte_text_split_across_chunks(self):
        for text in ("é", "東", "🙂"):
            data = text.encode("utf-8")
            chunks = [data[index : index + 1] for index in range(len(data))]
            with self.subTest(text=text):
                self.assertEqual(self.feed_all(*chunks), [Key("text", text)])

    def test_escape_sequence_split_across_chunks(self):
        self.assertEqual(self.feed_all(b"\x1b", b"[", b"A"), [Key("up")])

    def test_escape_sequence_split_from_the_text_before_it(self):
        self.assertEqual(
            self.feed_all(b"a\x1b", b"[B"), [Key("text", "a"), Key("down")]
        )

    def test_lone_escape_is_held_until_flush(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(b"\x1b"), [])
        self.assertTrue(decoder.escape_pending)
        self.assertEqual(decoder.flush(), [Key("escape")])

    def test_flush_decodes_the_rest_of_an_incomplete_sequence(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(b"\x1b["), [])
        self.assertEqual(
            decoder.flush(), [Key("escape"), Key("text", "[")]
        )


class ReadKeyTests(unittest.TestCase):
    def setUp(self):
        keymod._pending.clear()
        self.read_fd, self.write_fd = os.pipe()
        self.addCleanup(os.close, self.read_fd)
        self.addCleanup(os.close, self.write_fd)

    def write(self, data):
        os.write(self.write_fd, data)

    def test_reads_an_arrow_sequence(self):
        self.write(b"\x1b[A")
        with mock.patch.object(
            keymod.select, "select", return_value=([self.read_fd], [], [])
        ):
            self.assertEqual(keymod.read_key(self.read_fd), Key("up"))

    def test_escape_without_more_input(self):
        self.write(b"\x1b")
        with mock.patch.object(keymod.select, "select", return_value=([], [], [])):
            self.assertEqual(keymod.read_key(self.read_fd), Key("escape"))

    def test_bytes_after_a_lone_escape_wait_for_the_next_call(self):
        self.write(b"\x1bq")
        with mock.patch.object(
            keymod.select, "select", return_value=([self.read_fd], [], [])
        ):
            self.assertEqual(keymod.read_key(self.read_fd), Key("escape"))
        self.assertEqual(keymod.read_key(self.read_fd), Key("text", "q"))

    def test_reads_multibyte_text(self):
        self.write("é".encode("utf-8"))
        self.assertEqual(keymod.read_key(self.read_fd), Key("text", "é"))


if __name__ == "__main__":
    unittest.main()
