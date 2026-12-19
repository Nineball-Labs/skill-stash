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

    def test_unknown_csi_sequence_is_one_key(self):
        # Shift-tab and a modified arrow carry a tail that must never be typed.
        for data in (b"\x1b[Z", b"\x1b[1;5C", b"\x1b[99~"):
            with self.subTest(data=data):
                self.assertEqual(decode(data), [Key("unknown")])

    def test_unknown_csi_sequence_waits_for_its_final_byte(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(b"\x1b["), [])
        self.assertEqual(decoder.feed(b"1;5"), [])
        self.assertEqual(decoder.feed(b"C"), [Key("unknown")])

    def test_unknown_csi_sequence_after_text(self):
        self.assertEqual(
            decode(b"a\x1b[Zb"),
            [Key("text", "a"), Key("unknown"), Key("text", "b")],
        )

    def test_unknown_ss3_sequence_is_one_key(self):
        # F1 and other SS3 keys have no widget meaning but must not leak.
        for data in (b"\x1bOP", b"\x1bOX"):
            with self.subTest(data=data):
                self.assertEqual(decode(data), [Key("unknown")])

    def test_known_ss3_sequences_still_map(self):
        self.assertEqual(decode(b"\x1bOA"), [Key("up")])

    def test_unknown_ss3_sequence_waits_for_its_final_byte(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(b"\x1bO"), [])
        self.assertEqual(decoder.feed(b"X"), [Key("unknown")])

    def test_unknown_ss3_sequence_after_text(self):
        self.assertEqual(
            decode(b"a\x1bOXb"),
            [Key("text", "a"), Key("unknown"), Key("text", "b")],
        )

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

    def test_multibyte_text_right_after_an_escape_keeps_its_bytes(self):
        data = "é".encode("utf-8")
        self.assertEqual(
            self.feed_all(b"\x1b", data[:1], data[1:]),
            [Key("escape"), Key("text", "é")],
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


class KeysTests(unittest.TestCase):
    def setUp(self):
        self.read_fd, self.write_fd = os.pipe()
        self.addCleanup(self._close_fd, "read_fd")
        self.addCleanup(self._close_fd, "write_fd")

    def _close_fd(self, name):
        fd = getattr(self, name)
        if fd is not None:
            os.close(fd)
            setattr(self, name, None)

    def write(self, data):
        os.write(self.write_fd, data)

    def keys(self):
        return keymod.Keys(self.read_fd)

    def test_reads_an_arrow_sequence(self):
        self.write(b"\x1b[A")
        with mock.patch.object(
            keymod.select, "select", return_value=([self.read_fd], [], [])
        ):
            self.assertEqual(self.keys().read(), Key("up"))

    def test_escape_without_more_input(self):
        self.write(b"\x1b")
        with mock.patch.object(keymod.select, "select", return_value=([], [], [])):
            self.assertEqual(self.keys().read(), Key("escape"))

    def test_bytes_after_a_lone_escape_wait_for_the_next_call(self):
        keys = self.keys()
        self.write(b"\x1bq")
        with mock.patch.object(
            keymod.select, "select", return_value=([self.read_fd], [], [])
        ):
            self.assertEqual(keys.read(), Key("escape"))
        self.assertEqual(keys.read(), Key("text", "q"))

    def test_reads_multibyte_text(self):
        self.write("é".encode("utf-8"))
        self.assertEqual(self.keys().read(), Key("text", "é"))

    def test_multibyte_text_after_an_escape_is_not_lost(self):
        keys = self.keys()
        self.write(b"\x1b" + "é".encode("utf-8"))
        with mock.patch.object(
            keymod.select, "select", return_value=([self.read_fd], [], [])
        ):
            self.assertEqual(keys.read(), Key("escape"))
        self.assertEqual(keys.read(), Key("text", "é"))

    def test_eof(self):
        os.close(self.write_fd)
        self.write_fd = None
        self.assertEqual(self.keys().read(), Key("eof"))


if __name__ == "__main__":
    unittest.main()
