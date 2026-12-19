"""The import bridge loads each CLI script once, sharing one stash_common."""

import sys
import unittest

from helpers import PROJECT, snapshot_tree
from tui_helpers import SCRIPTS, add_scripts_path

add_scripts_path()

from stash_tui import bridge  # noqa: E402


class BridgeTests(unittest.TestCase):
    def test_each_script_loads_once(self):
        for name in bridge.MODULES:
            with self.subTest(name=name):
                first = bridge.load(name)
                self.assertIs(bridge.load(name), first)
                self.assertIs(sys.modules[name], first)
                self.assertEqual(first.__name__, name)

    def test_all_scripts_share_one_stash_common(self):
        modules = bridge.load_all()
        shared = {id(module.common) for module in modules.values()}
        self.assertEqual(len(shared), 1)
        self.assertIs(next(iter(modules.values())).common, sys.modules["stash_common"])

    def test_loading_writes_no_bytecode(self):
        for name in bridge.MODULES:
            sys.modules.pop(name, None)
        before = snapshot_tree(SCRIPTS)
        bridge.load_all()
        self.assertEqual(snapshot_tree(SCRIPTS), before)
        self.assertFalse((PROJECT / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
