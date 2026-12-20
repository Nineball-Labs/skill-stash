"""Key decoding for terminal input: escape sequences, control keys, UTF-8 text.

A :class:`Key` has a stable symbolic ``name`` ("up", "enter", "ctrl-c", ...)
and, for printable input, the ``text`` it stands for. :class:`Decoder` turns
raw bytes into keys incrementally, so a multibyte character or an escape
sequence split across reads still decodes; :class:`Keys` reads keys from a
file descriptor, using select() to tell a lone ESC from a sequence.
"""

from __future__ import annotations

import codecs
import os
import select
from dataclasses import dataclass

# How long to wait for the rest of an escape sequence before calling it ESC.
ESC_TIMEOUT = 0.05

_SEQUENCES = {
    "\x1b[A": "up",
    "\x1b[B": "down",
    "\x1b[C": "right",
    "\x1b[D": "left",
    "\x1bOA": "up",
    "\x1bOB": "down",
    "\x1bOC": "right",
    "\x1bOD": "left",
    "\x1b[H": "home",
    "\x1b[F": "end",
    "\x1bOH": "home",
    "\x1bOF": "end",
    "\x1b[1~": "home",
    "\x1b[4~": "end",
    "\x1b[5~": "page-up",
    "\x1b[6~": "page-down",
    "\x1b[3~": "delete",
}
_RAW_SEQUENCES = {sequence.encode("ascii"): name for sequence, name in _SEQUENCES.items()}

_CONTROL = {
    "\r": "enter",
    "\n": "enter",
    "\t": "tab",
    "\x7f": "backspace",
    "\x08": "backspace",
    "\x03": "ctrl-c",
    " ": "space",
}


@dataclass(frozen=True)
class Key:
    """One decoded key: a symbolic name plus printable text (empty if none)."""

    name: str
    text: str = ""


class Decoder:
    """Incremental bytes-to-Key decoder.

    Feed chunks with :meth:`feed`; call :meth:`flush` when no more bytes are
    coming (that is when a lone ESC becomes the escape key).
    """

    def __init__(self, encoding: str = "utf-8") -> None:
        self.encoding = encoding
        self._buffer = b""
        self._text = codecs.getincrementaldecoder(encoding)(errors="replace")

    @property
    def escape_pending(self) -> bool:
        """True while an unfinished escape sequence waits for more bytes."""
        return self._buffer.startswith(b"\x1b")

    def feed(self, data: bytes) -> list[Key]:
        """Decode the keys completed by data, keeping any partial key back."""
        self._buffer += data
        return self._drain(final=False)

    def flush(self) -> list[Key]:
        """Decode everything left, treating an unfinished ESC as escape."""
        return self._drain(final=True)

    def _drain(self, final: bool) -> list[Key]:
        keys: list[Key] = []
        while self._buffer:
            if self._buffer.startswith(b"\x1b"):
                match = _match(self._buffer)
                if match is not None:
                    length, key = match
                    keys.append(key)
                    self._buffer = self._buffer[length:]
                    continue
                length = _csi_length(self._buffer)
                if length is not None:
                    keys.append(Key("unknown"))
                    self._buffer = self._buffer[length:]
                    continue
                length = _ss3_length(self._buffer)
                if length is not None:
                    keys.append(Key("unknown"))
                    self._buffer = self._buffer[length:]
                    continue
                if not final and (
                    self._buffer.startswith(b"\x1b[")
                    or self._buffer.startswith(b"\x1bO")
                    or _could_extend(self._buffer)
                ):
                    break
                keys.append(Key("escape"))
                self._buffer = self._buffer[1:]
                continue
            end = self._buffer.find(b"\x1b")
            if end == -1:
                chunk, self._buffer = self._buffer, b""
            else:
                chunk, self._buffer = self._buffer[:end], self._buffer[end:]
            keys.extend(self._text_keys(chunk))
        if final:
            keys.extend(self._text_keys(b"", final=True))
        return keys

    def _text_keys(self, data: bytes, final: bool = False) -> list[Key]:
        return [_key(char) for char in self._text.decode(data, final)]


def _match(buffer: bytes) -> tuple[int, Key] | None:
    matches = [
        (len(raw), Key(name))
        for raw, name in _RAW_SEQUENCES.items()
        if buffer.startswith(raw)
    ]
    if not matches:
        return None
    length, key = max(matches, key=lambda match: match[0])
    return length, key


def _could_extend(buffer: bytes) -> bool:
    return any(sequence.startswith(buffer) for sequence in _RAW_SEQUENCES)


def _csi_length(buffer: bytes) -> int | None:
    """Length of a complete CSI sequence (ESC [ params intermediates final)."""
    if not buffer.startswith(b"\x1b["):
        return None
    index = 2
    while index < len(buffer) and 0x30 <= buffer[index] <= 0x3F:
        index += 1
    while index < len(buffer) and 0x20 <= buffer[index] <= 0x2F:
        index += 1
    if index < len(buffer) and 0x40 <= buffer[index] <= 0x7E:
        return index + 1
    return None


def _ss3_length(buffer: bytes) -> int | None:
    """Length of a complete SS3 sequence (ESC O final), e.g. F1 or shift-tab."""
    if not buffer.startswith(b"\x1bO") or len(buffer) < 3:
        return None
    if 0x40 <= buffer[2] <= 0x7E:
        return 3
    return None


def _key(char: str) -> Key:
    name = _CONTROL.get(char)
    if name is not None:
        return Key(name, " " if name == "space" else "")
    if char.isprintable():
        return Key("text", char)
    return Key("control", char)


def decode(data: bytes, encoding: str = "utf-8") -> list[Key]:
    """Decode one complete chunk; use Decoder when chunks may split a key."""
    decoder = Decoder(encoding)
    return decoder.feed(data) + decoder.flush()


class Keys:
    """Reads decoded keys from a file descriptor.

    Holds the incremental decoder and the queue of keys decoded alongside the
    one returned, so a multibyte character or escape sequence split across
    reads is never lost between calls.
    """

    def __init__(self, fd: int, encoding: str = "utf-8") -> None:
        self.fd = fd
        self.encoding = encoding
        self.decoder = Decoder(encoding)
        self._queue: list[Key] = []

    def read(self) -> Key:
        """Read one key from the descriptor, waiting ESC_TIMEOUT to tell ESC from a sequence."""
        if self._queue:
            return self._queue.pop(0)
        while True:
            data = os.read(self.fd, 1)
            if not data:
                return Key("eof")
            keys = self.decoder.feed(data)
            while not keys and self.decoder.escape_pending:
                if not select.select([self.fd], [], [], ESC_TIMEOUT)[0]:
                    keys = self.decoder.flush()
                    break
                data = os.read(self.fd, 1)
                if not data:
                    keys = self.decoder.flush()
                    break
                keys = self.decoder.feed(data)
            if keys:
                self._queue.extend(keys[1:])
                return keys[0]
