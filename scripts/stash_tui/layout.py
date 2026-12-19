"""Pure layout math for the Workbench frame.

Nothing here touches curses, so every size decision is testable on its own.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_WIDTH = 80
MIN_HEIGHT = 24
RAIL_FULL_WIDTH = 100  # narrower terminals fold the rail into header tabs
RAIL_WIDTH = 18
PANE_MIN_WIDTH = 20


@dataclass(frozen=True)
class Rect:
    """A rectangle on the canvas; y/x is its top-left cell."""

    y: int
    x: int
    height: int
    width: int

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def empty(self) -> bool:
        return self.width <= 0 or self.height <= 0


@dataclass(frozen=True)
class Layout:
    """The frame regions for one terminal size."""

    width: int
    height: int
    too_small: bool
    rail_collapsed: bool
    header: Rect
    rail: Rect
    pane: Rect
    footer: Rect


def layout(width: int, height: int) -> Layout:
    """Split the terminal into header, rail, pane and footer regions."""
    too_small = width < MIN_WIDTH or height < MIN_HEIGHT
    rail_collapsed = width < RAIL_FULL_WIDTH
    header_height = min(2 if rail_collapsed else 1, height)
    footer_height = 1 if height - header_height >= 1 else 0
    footer_y = height - footer_height
    body_y = header_height
    body_height = max(0, footer_y - body_y)
    rail_width = 0 if rail_collapsed else min(RAIL_WIDTH, max(0, width - PANE_MIN_WIDTH))
    return Layout(
        width=width,
        height=height,
        too_small=too_small,
        rail_collapsed=rail_collapsed,
        header=Rect(0, 0, header_height, width),
        rail=Rect(body_y, 0, body_height, rail_width),
        pane=Rect(body_y, rail_width, body_height, max(0, width - rail_width)),
        footer=Rect(footer_y, 0, footer_height, width),
    )
