import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "proton/source_choices.py"
spec = importlib.util.spec_from_file_location("source_choices", SCRIPT)
choices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(choices)


class SourceChoicesTest(unittest.TestCase):
    def catalog(self):
        return {repo: ["main", "topic/with-slashes"] for repo in choices.REPOSITORIES}

    def test_all_repositories_and_branches_are_rendered(self):
        block = choices.render(self.catalog(), choices.DEFAULT_SOURCE)
        for repo in choices.REPOSITORIES:
            for branch in self.catalog()[repo]:
                self.assertIn(repo + choices.SEPARATOR + branch, block)
        self.assertEqual(block.count("          - "), 10)
        self.assertIn('default: "WinNative-Emu/proton-wine · main"', block)

    def test_remote_heads_only_without_truncation(self):
        output = "\n".join(f"abc\trefs/heads/branch/{i:03d}" for i in range(250))
        output += "\nabc\trefs/tags/v1\n"
        with patch.object(choices.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output)):
            names = choices.branches(next(iter(choices.REPOSITORIES)))
        self.assertEqual(len(names), 250)
        self.assertIn("branch/249", names)

    def test_sync_preserves_other_content_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workflow.yml"
            path.write_text("prefix\n" + choices.BEGIN + choices.END + "suffix\n")
            with patch.object(choices, "discover", return_value=self.catalog()):
                choices.sync(path)
                first = path.read_text()
                choices.sync(path)
            self.assertEqual(first, path.read_text())
            self.assertTrue(first.startswith("prefix\n"))
            self.assertTrue(first.endswith("suffix\n"))

    def test_network_failure_does_not_change_workflow(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workflow.yml"
            original = choices.BEGIN + choices.END
            path.write_text(original)
            with patch.object(choices, "discover", side_effect=subprocess.TimeoutExpired("git", 120)):
                with self.assertRaises(subprocess.TimeoutExpired):
                    choices.sync(path)
            self.assertEqual(path.read_text(), original)

    def test_exact_repository_and_branch_export(self):
        repo = "dawn.wine/dawn-winery/wine-dwproton"
        branch = "dwproton/11.0-18"
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / "env"
            with patch.object(choices, "branches", return_value=[branch]):
                values = choices.resolve(repo + choices.SEPARATOR + branch, env)
            self.assertEqual(values["PROTON_REPO"], repo)
            self.assertEqual(values["PROTON_BRANCH"], branch)
            self.assertIn("PROTON_CLONE_URL=https://dawn.wine/", env.read_text())

    def test_deleted_branch_fails_without_export(self):
        with patch.object(choices, "branches", return_value=["main"]):
            with self.assertRaisesRegex(ValueError, "no longer exists"):
                choices.resolve("WinNative-Emu/proton-wine · removed")

    def test_invalid_selection_and_environment_injection(self):
        for selection in ["main", "unknown/repo · main", "WinNative-Emu/proton-wine · main\nBAD=yes",
                          "WinNative-Emu/proton-wine · --help", "WinNative-Emu/proton-wine · "]:
            with self.subTest(selection=selection):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    choices.resolve(selection)


if __name__ == "__main__":
    unittest.main()
