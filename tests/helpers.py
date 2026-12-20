"""Shared test helpers. Tests never touch the real HOME or XDG directories."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
SCRIPTS = PROJECT / "scripts"
SAVE_SKILL = PROJECT / "scripts" / "save-skill.py"
IMPORT_SETTINGS = PROJECT / "scripts" / "import-settings.py"
PRESET = PROJECT / "scripts" / "preset.py"
UPDATE = PROJECT / "scripts" / "update.py"
SETUP = PROJECT / "scripts" / "setup.py"
LIBRARY = PROJECT / "scripts" / "library.py"
DOCTOR = PROJECT / "scripts" / "doctor.py"
SYNC = PROJECT / "scripts" / "sync.py"
COMPLETION = PROJECT / "scripts" / "completion.py"
LAUNCHER = PROJECT / "stash-skill"
INSTALLER = PROJECT / "install-stash-skill"


def snapshot_tree(root: Path) -> dict[str, tuple]:
    """Every file and directory under root (including __pycache__) with metadata."""
    entries: dict[str, tuple] = {}
    for current, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(current) / name
            info = path.lstat()
            entries[str(path.relative_to(root))] = (info.st_mode, info.st_size, info.st_mtime_ns)
    return entries


def tree(root: Path) -> dict[str, tuple]:
    """Every file under root with its bytes and permission bits."""
    return {
        str(path.relative_to(root)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class FakeKeys:
    """A key source fed from a list; raises when the feed runs out."""

    def __init__(self, *keys, on_empty=None) -> None:
        self.keys = list(keys)
        self.on_empty = on_empty

    def read(self):
        if not self.keys:
            error = self.on_empty or AssertionError
            raise error("the prompt read past the fed keys")
        return self.keys.pop(0)


class Result:
    def __init__(self, completed: subprocess.CompletedProcess) -> None:
        self.code = completed.returncode
        self.out = completed.stdout
        self.err = completed.stderr


class SandboxCase(unittest.TestCase):
    """Gives each test a temporary HOME/XDG_DATA_HOME and a cwd outside the project."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="skill-stash-test-")
        self.addCleanup(shutil.rmtree, self._tmp, True)
        self.tmp = Path(self._tmp).resolve()
        self.home = self.tmp / "home"
        self.xdg = self.tmp / "xdg"
        self.cwd = self.tmp / "cwd"
        for directory in (self.home, self.xdg, self.cwd):
            directory.mkdir()
        self.default_library = self.xdg / "skill-stash"

    def env(self, **extra: str | None) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.xdg),
            "LANG": "C.UTF-8",
        }
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        assert str(self.tmp) in env.get("HOME", str(self.tmp)), "HOME must be a temp dir"
        return env

    def run_cmd(
        self, argv: list[str], cwd: Path | None = None, stdin: str | None = None, **env: str | None
    ) -> Result:
        completed = subprocess.run(
            argv,
            cwd=str(cwd or self.cwd),
            env=self.env(**env),
            input=stdin if stdin is not None else "",
            capture_output=True,
            text=True,
            timeout=60,
        )
        return Result(completed)

    def save_skill(self, *args: str, **env: str | None) -> Result:
        return self.run_cmd([sys.executable, str(SAVE_SKILL), *args], **env)

    def import_settings(self, *args: str, **env: str | None) -> Result:
        return self.run_cmd([sys.executable, str(IMPORT_SETTINGS), *args], **env)

    def preset(self, *args: str, **env: str | None) -> Result:
        return self.run_cmd([sys.executable, str(PRESET), *args], **env)

    def library_cmd(self, *args: str, stdin: str | None = None, **env: str | None) -> Result:
        return self.run_cmd([sys.executable, str(LIBRARY), *args], stdin=stdin, **env)

    def make_skill(self, parent: Path, name: str = "demo-skill", body: str = "# Demo\n") -> Path:
        skill = parent / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(body)
        return skill


class FakeSpinner:
    """A spinner the flow tests inspect instead of animating."""

    def __init__(self) -> None:
        self.started = False
        self.stopped: str | None = None

    def start(self):
        self.started = True
        return self

    def stop(self, message: str | None = None) -> None:
        self.stopped = message


class FlowPrompter:
    """Scripts the prompts a flow asks and records what it showed.

    Each queue holds the answers for one widget kind, in call order; an empty
    text answer falls back to the widget's default, like the real prompt.
    """

    def __init__(self, texts=(), multis=(), confirms=(), selects=()) -> None:
        # Imported here: helpers is imported before scripts/ is on sys.path.
        from stash_prompt.theme import Theme

        self.theme = Theme()
        self.texts = list(texts)
        self.multis = list(multis)
        self.confirms = list(confirms)
        self.selects = list(selects)
        self.questions: list[tuple] = []
        self.menus: list[list[tuple[str, str]]] = []
        self.checked: list[list[int]] = []
        self.selects_shown: list[list] = []
        self.notes: list[tuple[str | None, str]] = []
        self.summaries: list[str] = []
        self.spinners: list[tuple[str, FakeSpinner]] = []

    @property
    def asked(self) -> int:
        """Interactive widgets shown, like the real Prompter's counter.

        ``questions`` records exactly the widgets that ask (text, multiselect,
        select, confirm); notes, summaries and spinners are output only.
        """
        return len(self.questions)

    def text(self, message, default="", placeholder=None):
        self.questions.append(("text", message))
        answer = self.texts.pop(0)
        return answer or default

    def multiselect(self, message, options, required=False, height=None, hint=None, checked=()):
        self.questions.append(("multiselect", message))
        self.menus.append([(option.label, option.hint) for option in options])
        self.checked.append(list(checked))
        return self.multis.pop(0)

    def select(self, message, options, default=0, height=None):
        self.questions.append(("select", message))
        self.selects_shown.append(list(options))
        answer = self.selects.pop(0)
        if isinstance(answer, BaseException):
            raise answer  # a queued Cancel/Interrupt ends the flow like Esc/Ctrl-C
        return answer

    def confirm(self, message, default=False):
        self.questions.append(("confirm", message, default))
        return self.confirms.pop(0) if self.confirms else default

    def note(self, message, title=None):
        self.notes.append((title, message))

    def summary(self, lines):
        self.summaries.extend(lines)

    def spinner(self, message, clock=None, threaded=True):
        spinner = FakeSpinner()
        self.spinners.append((message, spinner))
        return spinner

    def intro(self, title="stash-skill"):
        pass

    def outro(self, message=""):
        pass


def add_scripts_path() -> None:
    """Make the scripts directory importable (stash_bridge, stash_results, stash_common)."""
    sys.dont_write_bytecode = True
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))


@contextmanager
def in_sandbox(case):
    """Make in-process code see the same HOME, XDG and cwd as the CLI."""
    previous = os.getcwd()
    os.chdir(case.cwd)
    try:
        with mock.patch.dict(os.environ, case.env(), clear=True):
            yield
    finally:
        os.chdir(previous)
