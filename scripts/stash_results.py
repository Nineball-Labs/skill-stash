"""Small result types shared by the CLI scripts and the interactive flows."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Refusal(Exception):
    """A request that must not be carried out; prints as "prefix: message"."""

    prefix: str
    message: str
    code: str | None = None  # a stable reason for callers, never printed

    def __str__(self) -> str:
        return f"{self.prefix}: {self.message}"


@dataclass(frozen=True)
class Line:
    """One line of output; ref points at the catalog item it is about."""

    level: str
    message: str
    ref: dict | None = None


@dataclass
class Outcome:
    """An exit code and the lines to print for it (level "error" goes to stderr)."""

    code: int
    lines: list[Line] = field(default_factory=list)
