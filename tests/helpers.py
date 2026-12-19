"""Shared test helpers. Tests never touch the real HOME or XDG directories."""

from __future__ import annotations

import os
import shutil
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
