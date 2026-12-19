"""Base classes for Workbench screens and modals (curses-free models)."""

from __future__ import annotations


class Screen:
    """A pane or modal: renders through a Canvas and handles keys."""

    title = ""

    def render(self, canvas, rect) -> None:
        """Draw the screen into rect on canvas."""

    def handle(self, key):
        """Handle one key; return None or an action for the app to apply."""
        return None

    def captures_text(self) -> bool:
        """Whether printable keys belong to this screen right now (a text field)."""
        return False

    def hints(self) -> str:
        """Footer hints for this screen ("" falls back to the app's own)."""
        return ""
