"""The Library screen: CLI-parity model, remove flows, install preflight, render.

The model tests compare the screen's semantics with the real CLI (grouping,
filtering, empty states). The view tests drive keys against a real sandbox
library; the install preflight proves with snapshot_tree that a refusal writes
nothing.
"""

from __future__ import annotations

import curses
import json
import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from helpers import SandboxCase, snapshot_tree
from tui_helpers import FakeCanvas, add_scripts_path

add_scripts_path()

from stash_tui import bridge  # noqa: E402
from stash_tui.app import App  # noqa: E402
from stash_tui.results import Refusal  # noqa: E402
from stash_tui.screens.library import LibraryModel  # noqa: E402
from stash_tui.theme import Theme  # noqa: E402

LIBRARY = bridge.load("stash_cli_library")
PRESET = bridge.load("stash_cli_preset")


@contextmanager
def in_sandbox(case: SandboxCase):
    """Make in-process code see the same HOME, XDG and cwd as the CLI."""
    previous = os.getcwd()
    os.chdir(case.cwd)
    try:
        with mock.patch.dict(os.environ, case.env(), clear=True):
            yield
    finally:
        os.chdir(previous)


class LibraryCase(SandboxCase):
    def setUp(self) -> None:
        super().setUp()
        self.lib = self.tmp / "lib"

    # ---- seeding -------------------------------------------------------

    def save(self, name: str = "alpha", body: str = "# Alpha\nUseful.\n", install_to: str | None = None):
        skill = self.make_skill(self.tmp / "src", name, body)
        args = [str(skill), "--library-dir", str(self.lib)]
        if install_to is not None:
            args += ["--install-to", install_to]
        run = self.save_skill(*args)
        self.assertEqual(run.code, 0, run.err)
        return skill

    def stash_settings(self, name: str = "claude-global", content: str = '{"theme": "dark"}\n') -> Path:
        live = self.home / ".claude" / "settings.json"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text(content)
        run = self.import_settings(str(live), "--name", name, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)
        return live

    def add_preset(self, *args: str) -> None:
        run = self.preset(*args, "--library-dir", str(self.lib))
        self.assertEqual(run.code, 0, run.err)

    # ---- in-process views ---------------------------------------------

    def catalog(self) -> dict:
        return LIBRARY.common.load_catalog(self.lib)

    def model(self, **kwargs) -> LibraryModel:
        return LibraryModel(self.lib, self.catalog(), **kwargs)

    def view(self):
        app = App(self.lib, self.catalog(), theme=Theme(no_color=True))
        return app.library_view

    def names(self, model: LibraryModel) -> list[str]:
        return [item["name"] for _, items in model.groups() for item in items]


class ModelTests(LibraryCase):
    def test_empty_library_message_is_the_cli_line(self):
        model = LibraryModel(self.lib, {"skills": [], "assets": [], "presets": []})
        self.assertEqual(model.groups(), [])
        self.assertEqual(
            model.message(), "No saved skills or settings yet. Save one with: stash-skill PATH"
        )
        run = self.library_cmd("list", "--library-dir", str(self.lib))
        self.assertIn(model.message(), run.out)

    def test_filter_matches_skill_name_and_text_but_never_settings_content(self):
        self.save("alpha", "# Alpha\nmentions zebra\n")
        self.save("beta", "# Beta\n")
        self.stash_settings(content='{"zebra": true}\n')

        by_text = self.model(query="ZEBRA")
        self.assertEqual([kind for kind, _ in by_text.groups()], ["skill"])
        self.assertEqual(self.names(by_text), ["alpha"])
        cli = self.library_cmd("list", "zebra", "--library-dir", str(self.lib))
        self.assertIn("alpha", cli.out)
        self.assertNotIn("Settings", cli.out)  # saved config content is never echoed

        by_name = self.model(query="ALP")
        self.assertEqual(self.names(by_name), ["alpha"])

    def test_no_match_message_is_the_cli_line(self):
        self.save("alpha")
        model = self.model(query="zzz")
        self.assertEqual(model.groups(), [])
        self.assertEqual(model.message(), "No saved items match 'zzz'.")
        run = self.library_cmd("list", "zzz", "--library-dir", str(self.lib))
        self.assertIn(model.message(), run.out)

    def test_groups_keep_empty_headers_without_a_query_and_hide_them_with_one(self):
        self.save("alpha")
        plain = self.model()
        self.assertEqual([(kind, len(items)) for kind, items in plain.groups()],
                         [("skill", 1), ("setting", 0)])
        filtered = self.model(query="alpha")
        self.assertEqual([kind for kind, _ in filtered.groups()], ["skill"])

    def test_kind_cycle_filters_groups(self):
        self.save("alpha")
        self.stash_settings()
        model = self.model()
        self.assertEqual([kind for kind, _ in model.groups()], ["skill", "setting"])
        self.assertEqual(model.cycle_kind(), "skill")
        self.assertEqual([kind for kind, _ in model.groups()], ["skill"])
        self.assertEqual(model.cycle_kind(), "setting")
        self.assertEqual([kind for kind, _ in model.groups()], ["setting"])
        self.assertEqual(model.cycle_kind(), None)

    def test_sort_cycle_orders_by_name_and_location_within_fixed_groups(self):
        self.save("alpha", install_to="~/z/alpha")
        self.save("beta", install_to="~/a/beta")
        self.stash_settings(name="delta")
        model = self.model()
        # Groups always follow the CLI's kind order, whatever the sort is.
        self.assertEqual([kind for kind, _ in model.groups()], ["skill", "setting"])
        self.assertEqual(self.names(model), ["alpha", "beta", "delta"])
        self.assertEqual(model.cycle_sort(), "location")
        self.assertEqual(self.names(model), ["beta", "alpha", "delta"])
        self.assertEqual(model.cycle_sort(), "name")
        self.assertEqual(self.names(model), ["alpha", "beta", "delta"])

    def test_sort_by_location_breaks_ties_by_name(self):
        self.save("beta", install_to="~/same/beta")
        self.save("alpha", install_to="~/same/alpha")
        model = self.model(sort="location")
        self.assertEqual(self.names(model), ["alpha", "beta"])

    def test_ambiguous_name_needs_a_kind(self):
        self.save("same")
        self.stash_settings(name="same")
        model = self.model()
        with self.assertRaises(Refusal) as caught:
            model.find("same")
        self.assertIn("--kind", str(caught.exception))
        kind, record = model.find("same", "setting")
        self.assertEqual((kind, record["name"]), ("setting", "same"))


class RemoveTests(LibraryCase):
    def test_declined_default_keeps_everything(self):
        self.save("alpha")
        view = self.view()
        before = snapshot_tree(self.lib)
        view.handle("d")
        self.assertIsNotNone(view.dialog)
        self.assertEqual(view.dialog.options[view.dialog.cursor], "Cancel")
        view.handle("\n")
        self.assertIsNone(view.dialog)
        self.assertEqual(snapshot_tree(self.lib), before)
        self.assertEqual([item["name"] for item in self.catalog()["skills"]], ["alpha"])

    def test_confirmed_removes_files_and_catalog_entry(self):
        self.save("alpha")
        view = self.view()
        view.handle("d")
        view.handle("y")
        self.assertFalse((self.lib / "skills" / "alpha").exists())
        self.assertEqual(self.catalog()["skills"], [])
        self.assertIn("Removed skill 'alpha'", view.banner.message)

    def test_preset_refusal_lists_the_preset_then_force_removes(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        view = self.view()
        view.handle("d")
        view.handle("y")
        self.assertIsNotNone(view.dialog)
        self.assertIn("frontend", view.dialog.message[0])
        self.assertIn("used by preset(s)", view.dialog.message[0])
        self.assertTrue((self.lib / "skills" / "alpha").exists())
        self.assertEqual(view.dialog.options[view.dialog.cursor], "Cancel")
        view.handle("y")  # the first option is Force remove
        self.assertFalse((self.lib / "skills" / "alpha").exists())
        self.assertEqual(self.catalog()["presets"][0]["skills"], ["alpha"])
        self.assertTrue(any("still reference" in message for _, message in view.banner.entries))

    def test_files_gone_cleans_the_catalog(self):
        self.save("alpha")
        os.rename(self.lib / "skills" / "alpha", self.tmp / "moved")
        view = self.view()
        view.handle("d")
        view.handle("y")
        messages = [message for _, message in view.banner.entries]
        self.assertTrue(any("already gone" in message for message in messages))
        self.assertTrue(any("Removed skill 'alpha'" in message for message in messages))
        self.assertEqual(self.catalog()["skills"], [])
        self.assertTrue((self.tmp / "moved" / "SKILL.md").is_file())

    def test_symlink_refusal_matches_the_cli(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        self.lib.mkdir()
        (self.lib / "skills").mkdir()
        os.symlink(outside, self.lib / "skills" / "link")
        (self.lib / "catalog.json").write_text(json.dumps({
            "skills": [{"name": "link", "path": "skills/link"}], "assets": [], "presets": [],
        }))
        cli = self.library_cmd("remove", "link", "--yes", "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)
        self.assertIn("symlink", cli.err)

        view = self.view()
        view.handle("d")
        view.handle("y")
        self.assertIn("symlink", view.banner.message)
        self.assertTrue((outside / "keep.txt").is_file())

    def test_outside_library_refusal_matches_the_cli(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n")
        self.lib.mkdir()
        (self.lib / "catalog.json").write_text(json.dumps({
            "skills": [{"name": "evil", "path": "../outside"}], "assets": [], "presets": [],
        }))
        cli = self.library_cmd("remove", "evil", "--yes", "--library-dir", str(self.lib))
        self.assertEqual(cli.code, 1)
        self.assertIn("outside the library", cli.err)

        view = self.view()
        view.handle("d")
        view.handle("y")
        self.assertIn("outside the library", view.banner.message)
        self.assertTrue((outside / "keep.txt").is_file())


class InstallTests(LibraryCase):
    def test_preflight_lists_every_conflict_and_writes_nothing_until_forced(self):
        self.save("alpha", install_to="~/target/alpha")
        conflict = self.home / "target" / "alpha"
        conflict.mkdir(parents=True)
        (conflict / "old.txt").write_text("old\n")
        before = snapshot_tree(self.home / "target")

        with in_sandbox(self):
            view = self.view()
            view.handle("i")
            form = view.install
            self.assertEqual(form.destination, "~/target")
            view.handle("\n")  # preflight refuses
            self.assertIn("destination already exists", form.message)
            self.assertEqual(len(form.conflicts), 1)
            self.assertIn("alpha", form.conflicts[0])
            self.assertEqual(snapshot_tree(self.home / "target"), before)
            self.assertFalse((conflict / "SKILL.md").exists())

            view.handle("\t")  # focus the force checkbox
            view.handle(" ")
            view.handle("\n")  # preflight passes, then installs
            self.assertIsNone(view.install)
        self.assertTrue((conflict / "SKILL.md").is_file())
        self.assertFalse((conflict / "old.txt").exists())
        # A library-detail install records no preset ledger entry.
        self.assertEqual(self.catalog()["presets"], [])

    def test_settings_destination_is_the_recorded_live_path_and_read_only(self):
        live = self.stash_settings()
        with in_sandbox(self):
            view = self.view()
            view.handle("i")
            form = view.install
            self.assertTrue(form.readonly)
            self.assertEqual(form.destination, LIBRARY.common.tilde(live))
            self.assertEqual(form.focus, "force")
            view.handle("x")  # typing cannot change it
            self.assertEqual(form.destination, LIBRARY.common.tilde(live))

    def test_blank_destination_is_refused_and_writes_nothing(self):
        self.save("alpha")
        catalog_path = self.lib / "catalog.json"
        data = json.loads(catalog_path.read_text())
        data["skills"][0].pop("install_to", None)  # an old or hand-edited record
        catalog_path.write_text(json.dumps(data))
        with in_sandbox(self):
            view = self.view()
            view.handle("i")
            form = view.install
            self.assertEqual(form.destination, "")
            before = snapshot_tree(self.lib)
            view.handle("\n")
            self.assertIn("install target must not be empty", form.message)
            self.assertEqual(snapshot_tree(self.lib), before)
            self.assertFalse((self.lib / "skills" / "alpha" / "alpha").exists())


class MembershipTests(LibraryCase):
    def test_multi_select_adds_and_removes_members(self):
        self.save("alpha")
        self.stash_settings()
        self.add_preset("add", "frontend", "alpha")
        self.add_preset("add", "tools", "--settings", "claude-global")

        view = self.view()
        view.handle("p")
        editor = view.membership
        self.assertEqual(editor.presets, ["frontend", "tools"])
        self.assertEqual(editor.checked, [True, False])
        view.handle(" ")  # frontend: drop the member (and the empty preset)
        view.handle("j")
        view.handle(" ")  # tools: add the skill
        view.handle("\n")
        self.assertIsNone(view.membership)

        catalog = self.catalog()
        self.assertEqual([preset["name"] for preset in catalog["presets"]], ["tools"])
        self.assertEqual(catalog["presets"][0]["skills"], ["alpha"])
        self.assertIn("Updated preset membership", view.banner.message)


class RenderTests(LibraryCase):
    def app(self) -> App:
        app = App(self.lib, self.catalog(), theme=Theme(no_color=True))
        app.handle_key("\t")  # focus the pane
        return app

    def test_table_smoke_at_80x24(self):
        self.save("alpha")
        self.stash_settings()
        canvas = FakeCanvas(80, 24, Theme(no_color=True))
        self.app().render(canvas)
        text = canvas.text()
        for expected in (
            "NAME", "INSTALLED TO", "SOURCE",
            "Skills (1):", "Settings (1):",
            "alpha", "claude-global",
            "/ filter", "k kind", "o sort",
        ):
            self.assertIn(expected, text)

    def test_empty_library_shows_the_cli_line(self):
        canvas = FakeCanvas(80, 24, Theme(no_color=True))
        self.app().render(canvas)
        self.assertIn("No saved skills or settings yet.", canvas.text())

    def test_filter_is_live_and_esc_clears_it(self):
        self.save("alpha")
        self.save("beta")
        app = self.app()
        app.handle_key("/")
        app.handle_key("b")
        self.assertEqual(app.library_view.model.query, "b")
        app.handle_key("q")  # a text field owns q: this must not quit
        self.assertTrue(app.running)
        self.assertEqual(app.library_view.model.query, "bq")
        app.handle_key("\x1b")
        self.assertEqual(app.library_view.model.query, "")
        self.assertEqual(app.library_view.mode, "table")
        self.assertEqual(
            [row.cells[0] for row in app.library_view.table.rows if row.selectable],
            ["alpha", "beta"],
        )

    def test_filter_accepts_backspace_and_delete_keys(self):
        self.save("alpha")
        app = self.app()
        app.handle_key("/")
        app.handle_key("a")
        app.handle_key("b")
        app.handle_key(curses.KEY_BACKSPACE)
        self.assertEqual(app.library_view.model.query, "a")
        app.handle_key("b")
        app.handle_key(curses.KEY_DC)
        self.assertEqual(app.library_view.model.query, "a")

    def test_detail_leaves_on_escape_and_q_is_the_app_quit_key(self):
        self.save("alpha")
        app = self.app()
        app.handle_key("\n")
        detail = app.library_view.detail
        self.assertIsNotNone(detail)
        # q is handled by the app (quit), never by the detail view.
        self.assertIsNone(detail.handle("q"))
        self.assertEqual(detail.handle("\x1b"), "back")

    def test_membership_editor_captures_q_and_digits(self):
        self.save("alpha")
        self.add_preset("add", "frontend", "alpha")
        app = self.app()
        app.handle_key("p")
        self.assertIsNotNone(app.library_view.membership)
        app.handle_key("1")
        self.assertEqual(app.section, 0)
        app.handle_key("q")
        self.assertTrue(app.running)
        self.assertIsNotNone(app.library_view.membership)

    def test_detail_wraps_and_pages_long_lines(self):
        long_line = " ".join(["word"] * 80)
        body = "# Alpha\n" + long_line + "\n" + "\n".join(f"line {index}" for index in range(40)) + "\n"
        self.save("alpha", body=body)
        app = self.app()
        app.handle_key("\n")
        detail = app.library_view.detail
        self.assertIsNotNone(detail)
        canvas = FakeCanvas(80, 24, app.theme)
        app.render(canvas)
        text = canvas.text()
        self.assertIn("skill: alpha", text)
        self.assertIn("saved at:", text)
        self.assertIn("1/", text)
        pager = detail.pager
        self.assertTrue(all(len(line) <= 80 for line in pager.lines))
        self.assertGreater(len(pager.lines), pager.height)  # more than one page
        first = pager.offset
        app.handle_key(" ")
        self.assertGreater(pager.offset, first)
        canvas = FakeCanvas(80, 24, app.theme)
        app.render(canvas)
        self.assertIn(f"{pager.page_index()}/", canvas.text())


class CatalogIsolationTests(unittest.TestCase):
    def test_app_copies_the_caller_catalog(self):
        catalog = {"skills": [{"name": "alpha"}], "presets": [{"name": "p", "skills": ["alpha"]}]}
        app = App(Path("/srv/skill-library"), catalog, theme=Theme(no_color=True))
        # Normalizing adds the missing keys to the app's copy, not the caller's.
        self.assertEqual(list(catalog), ["skills", "presets"])
        app.catalog["skills"].append({"name": "beta"})
        app.catalog["presets"][0]["skills"].append("beta")
        self.assertEqual(catalog["skills"], [{"name": "alpha"}])
        self.assertEqual(catalog["presets"][0]["skills"], ["alpha"])

    def test_library_model_accepts_a_bare_catalog(self):
        model = LibraryModel(Path("/srv/skill-library"), {})
        self.assertTrue(model.empty)
        self.assertEqual(model.groups(), [])
        self.assertIn("No saved skills or settings yet.", model.message())


if __name__ == "__main__":
    unittest.main()
