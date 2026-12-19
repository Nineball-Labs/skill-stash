"""Load the hyphenated CLI scripts as modules, so interactive flows can call them in-process.

Each script is loaded once under a stable name and cached in sys.modules; the
scripts directory is put on sys.path once so every script shares the same
stash_common module. Loading a script runs only its definitions: the
``if __name__ == "__main__"`` guard stays inactive under these names.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent

MODULES = {
    "stash_cli_save_skill": "save-skill.py",
    "stash_cli_import_settings": "import-settings.py",
    "stash_cli_library": "library.py",
    "stash_cli_preset": "preset.py",
    "stash_cli_doctor": "doctor.py",
    "stash_cli_setup": "setup.py",
    "stash_cli_update": "update.py",
}

_prepared = False


def _prepare() -> None:
    """Put scripts/ on sys.path (once) and keep the interpreter from writing bytecode."""
    global _prepared
    if _prepared:
        return
    sys.dont_write_bytecode = True
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    _prepared = True


def load(name: str):
    """The module registered under name, loading it on first use."""
    if name in sys.modules:
        return sys.modules[name]
    if name not in MODULES:
        raise KeyError(f"unknown script module: {name}")
    _prepare()
    path = SCRIPTS / MODULES[name]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def load_all() -> dict:
    """Every script module, loaded once, keyed by its stable name."""
    return {name: load(name) for name in MODULES}
