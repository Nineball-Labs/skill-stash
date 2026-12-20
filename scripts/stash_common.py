"""Helpers shared by the skill-stash scripts (standard library only)."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from pathlib import Path

APP_NAME = "skill-stash"

# Field names that usually hold credentials. Deliberately broad: it also
# matches harmless names such as "author" or "max_tokens" (best-effort scan).
SENSITIVE_FIELD = re.compile(
    r"(?:api.?key|access.?key|auth|credential|password|private.?key|secret|token)",
    re.IGNORECASE,
)
# A value that only points at an environment variable is fine to store.
ENV_REFERENCE = re.compile(
    r"^(?:\$\{?[A-Z_][A-Z0-9_]*\}?|\{env:[A-Z_][A-Z0-9_]*\})$"
)
# Well-known credential shapes. Case-sensitive on purpose: real tokens use
# these exact prefixes, while ordinary kebab/snake-case words such as
# "skill-installation-guide" must not match. The lookbehind avoids matching
# the tail of ordinary words (for example "task_description_...").
_INLINE_SECRET = (
    r"(?:-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
    r"|(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{20,}"
    r"|(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,})"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|AKIA[0-9A-Z]{16})"
)
INLINE_SECRET = re.compile(_INLINE_SECRET)
INLINE_SECRET_BYTES = re.compile(_INLINE_SECRET.encode("ascii"))

SAFE_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")


class Unsafe(ValueError):
    """Content that looks like it contains a credential."""


class CatalogError(ValueError):
    """The catalog file is unreadable or has an unexpected shape."""


class UsageError(Exception):
    """An argparse usage error, kept instead of exiting so a prompt can recover.

    ``parser`` is the parser that raised it (a subparser for a subcommand), so
    :func:`stash_prompt.usage.reprint` reproduces argparse's output byte for byte.
    """

    def __init__(self, parser: argparse.ArgumentParser, message: str) -> None:
        super().__init__(message)
        self.parser = parser
        self.message = message


class Parser(argparse.ArgumentParser):
    """An ArgumentParser whose ``error`` raises :class:`UsageError`.

    Subparsers created by :meth:`add_subparsers` are this class too, so a
    subcommand's error carries the subparser's ``prog`` and usage.
    """

    def error(self, message: str) -> None:
        raise UsageError(self, message)


def inspect_json_value(value: object, location: str = "$") -> None:
    """Raise Unsafe for populated credential-like fields or inline secrets."""
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{location}.{key}"
            if SENSITIVE_FIELD.search(str(key)) and child not in (None, "", False):
                if not (
                    isinstance(child, str) and ENV_REFERENCE.fullmatch(child.strip())
                ):
                    raise Unsafe(f"credential-like field at {path}")
            inspect_json_value(child, path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            inspect_json_value(child, f"{location}[{index}]")
    elif isinstance(value, str) and INLINE_SECRET.search(value):
        raise Unsafe(f"possible inline credential at {location}")


def sanitize_name(text: str) -> str:
    """Lowercase and reduce text to a filesystem-safe name (may be empty)."""
    name = re.sub(r"[^a-z0-9._-]+", "-", text.lower()).strip("-.")
    return "" if name in {".", ".."} else name


def default_library_dir() -> Path:
    """${XDG_DATA_HOME:-~/.local/share}/skill-stash (XDG: must be absolute)."""
    xdg = os.environ.get("XDG_DATA_HOME", "")
    if xdg and os.path.isabs(xdg):
        base = Path(xdg)
    else:
        base = Path.home() / ".local" / "share"
    return base / APP_NAME


def add_library_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--library-dir",
        metavar="DIR",
        help=(
            "where saved content is stored "
            "(default: ${XDG_DATA_HOME:-~/.local/share}/skill-stash)"
        ),
    )


def resolve_library_dir(value: str | None) -> Path:
    path = Path(value).expanduser() if value else default_library_dir()
    path = Path(os.path.abspath(path))
    if path.exists() and not path.is_dir():
        raise ValueError(f"library location is not a directory: {path}")
    return path


def tilde(path: Path) -> str:
    """Abbreviate the home directory as ~ for catalog entries."""
    try:
        relative = path.relative_to(Path.home())
    except (ValueError, RuntimeError):
        return str(path)
    return "~" if relative == Path(".") else f"~/{relative}"


def load_catalog(library: Path) -> dict:
    catalog_path = library / "catalog.json"
    if not catalog_path.exists():
        catalog: object = {}
    else:
        try:
            catalog = json.loads(catalog_path.read_text())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
            raise CatalogError(f"invalid catalog {catalog_path}: {error}") from error
    if not isinstance(catalog, dict):
        raise CatalogError(f"invalid catalog {catalog_path}: not a JSON object")
    for key in ("skills", "assets", "presets"):
        items = catalog.setdefault(key, [])
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise CatalogError(f"invalid catalog {catalog_path}: {key!r} is not a list of objects")
    for item in catalog["presets"]:
        name = item.get("name")
        if not isinstance(name, str):
            raise CatalogError(f"invalid catalog {catalog_path}: preset without a name")
        for key, kind in (("skills", str), ("settings", str), ("installs", dict)):
            value = item.setdefault(key, [])
            if not isinstance(value, list) or not all(isinstance(m, kind) for m in value):
                raise CatalogError(
                    f"invalid catalog {catalog_path}: preset {name!r} {key!r} "
                    f"is not a list of {kind.__name__} items"
                )
    return catalog


def write_private_file(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Write via a temporary file in the same directory, then rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_catalog(library: Path, catalog: dict) -> None:
    text = json.dumps(catalog, indent=2, sort_keys=True) + "\n"
    write_private_file(library / "catalog.json", text.encode("utf-8"))


def expand_home(recorded: str) -> Path:
    """Expand a tilde-abbreviated recorded path back to an absolute Path."""
    return Path(recorded).expanduser()
