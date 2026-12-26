#!/usr/bin/env python3
"""Unit tests for tools/wine_source_choices.py.

These tests never touch the network: `discover` is patched with a fixed
catalogue so that the rewrite logic can be verified deterministically.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import wine_source_choices as choices  # noqa: E402


SAMPLE = """name: sample
on:
  workflow_dispatch:
    inputs:
      wine_branch:
        description: 'Wine 构建类型'
        type: choice
        options:
          - proton
      proton_branch:
        description: 'Proton Wine branch'
        required: false
        default: 'proton_11.0'
        type: string
      proton_commit:
        description: 'Proton commit'
        type: string
      gamenative_branch:
        description: 'GameNative branch'
        type: string
      valve_repo:
        description: 'Valve repo'
        type: string
      valve_branch:
        description: 'Valve branch'
        type: string
      staging_version:
        description: 'Staging'
        type: string
env:
  FOO: bar
"""


CATALOG = {
    "winnative": ["proton_11.0", "proton_10.0", "experimental_11.0"],
    "gamenative": ["proton_11.0-2", "proton_11.0-10", "proton_11.0-1"],
    "valve-wine": ["experimental_10.0", "proton_9.0", "master"],
    "valve-proton": ["proton_10.0", "proton_9.0", "experimental_11.0"],
    "wine-dwproton": ["dwproton/11.0-18", "dwproton/11.0-17", "_dw"],
    "dwproton": ["dwproton/11.0-18", "dwproton/10.0-26", "base"],
}


class SortBranchesTest(unittest.TestCase):
    def test_versions_sort_numerically_descending(self):
        names = ["proton_11.0-2", "proton_11.0-10", "proton_11.0-1"]
        self.assertEqual(
            choices.sort_branches(names),
            ["proton_11.0-10", "proton_11.0-2", "proton_11.0-1"],
        )

    def test_bare_version_after_suffixed(self):
        names = ["proton_10.0-rc", "proton_10.0", "proton_10.0-2"]
        self.assertEqual(
            choices.sort_branches(names),
            ["proton_10.0-2", "proton_10.0", "proton_10.0-rc"],
        )

    def test_branches_without_version_go_last(self):
        names = ["master", "proton_9.0", "_cachy", "proton_10.0"]
        self.assertEqual(
            choices.sort_branches(names),
            ["proton_10.0", "proton_9.0", "_cachy", "master"],
        )


class RenderInputTest(unittest.TestCase):
    def test_renders_choice_with_markers(self):
        block = choices.render_input(
            "proton_branch", "winnative", ["proton_11.0", "proton_10.0"], "proton_11.0"
        )
        text = "\n".join(block)
        self.assertIn("# BEGIN GENERATED: proton_branch", text)
        self.assertIn("# END GENERATED: proton_branch", text)
        self.assertIn("type: choice", text)
        self.assertIn("- 'proton_11.0'", text)
        self.assertIn("default: 'proton_11.0'", text)


class SyncTest(unittest.TestCase):
    def setUp(self):
        self._original = choices.discover
        choices.discover = lambda: CATALOG

    def tearDown(self):
        choices.discover = self._original

    def _run(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wine.yml"
            path.write_text(text)
            changed = choices.sync(path)
            return changed, path.read_text()

    def test_replaces_free_text_fields_and_drops_valve_branch(self):
        changed, text = self._run(SAMPLE)
        self.assertTrue(changed)
        self.assertNotIn("valve_branch:", text)
        self.assertIn("valve_wine_branch:", text)
        self.assertIn("valve_proton_branch:", text)
        # Untouched inputs must survive.
        self.assertIn("proton_commit:", text)
        self.assertIn("valve_repo:", text)
        self.assertIn("staging_version:", text)
        self.assertIn("env:\n  FOO: bar", text)

    def test_sync_is_idempotent(self):
        _, once = self._run(SAMPLE)
        changed, twice = self._run(once)
        self.assertFalse(changed)
        self.assertEqual(once, twice)

    def test_default_falls_back_to_first_branch(self):
        catalog = dict(CATALOG)
        catalog["winnative"] = ["proton_12.0", "proton_12.1"]
        choices.discover = lambda: catalog
        _, text = self._run(SAMPLE)
        section = text.split("proton_branch:")[1].split("type: choice")[0]
        self.assertIn("default: 'proton_12.1'", section)


if __name__ == "__main__":
    unittest.main()