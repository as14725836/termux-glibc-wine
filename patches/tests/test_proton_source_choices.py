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
        block = choices.render(self.catalog())
        self.assertIn('      proton_repo:', block)
        self.assertNotIn('      proton_source:', block)
        for repo, input_name in choices.BRANCH_INPUTS.items():
            self.assertIn(repo, block)
            section = block.split(f'      {input_name}:', 1)[1].split('\n      proton_', 1)[0]
            for branch in self.catalog()[repo]:
                self.assertIn('          - "' + branch + '"', section)
            self.assertNotIn(' · ', section)
        self.assertEqual(block.count("          - "), len(choices.REPOSITORIES) * 3)
        self.assertEqual(block.count('default: "main"'), len(choices.REPOSITORIES))

    def test_versions_sort_numerically_descending(self):
        expected = ['dwproton/11.0-18', 'dwproton/11.0-10', 'dwproton/11.0-9',
                    'dwproton/11.0', 'dwproton/10.0-26', 'dwproton/9.0-99']
        self.assertEqual(choices.sort_branches(list(reversed(expected))), expected)

    def test_versions_ignore_prefix_and_unversioned_names_follow(self):
        names = ['master', 'proton_9.0', 'arm64ec-proton_10.0',
                 'experimental_11.0', 'main', 'topic10', 'topic2']
        self.assertEqual(choices.sort_branches(names),
                         ['experimental_11.0', 'arm64ec-proton_10.0', 'proton_9.0',
                          'main', 'master', 'topic2', 'topic10'])
        self.assertEqual(choices.sort_branches(names), choices.sort_branches(reversed(names)))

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

    def test_only_selected_repository_branch_is_used(self):
        for repo, field in choices.BRANCH_INPUTS.items():
            environ = {name.upper(): 'ignored-branch' for name in choices.BRANCH_INPUTS.values()}
            environ['PROTON_REPO'] = repo
            environ[field.upper()] = 'selected/branch'
            self.assertEqual(choices.selection_from_inputs(environ), repo + choices.SEPARATOR + 'selected/branch')

    def test_schedule_and_empty_branch_use_synchronized_defaults(self):
        block = choices.render(self.catalog())
        with patch.object(choices.Path, 'read_text', return_value=block):
            self.assertEqual(choices.selection_from_inputs({}),
                             next(iter(choices.REPOSITORIES)) + choices.SEPARATOR + 'main')
            self.assertEqual(choices.selection_from_inputs({'PROTON_REPO': 'ValveSoftware/Proton'}), 'ValveSoftware/Proton · main')

    def test_sync_preserves_per_repository_defaults(self):
        catalog = self.catalog()
        defaults = {'proton_repo': 'ValveSoftware/Proton', 'proton_branch_valve': 'topic/with-slashes'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'workflow.yml'
            original = choices.render(catalog, defaults)
            path.write_text(original)
            with patch.object(choices, 'discover', return_value=catalog):
                choices.sync(path)
            self.assertEqual(path.read_text(), original)

    def test_legacy_selection_remains_supported(self):
        value = 'ValveSoftware/Proton · proton_11.0'
        self.assertEqual(choices.selection_from_inputs({'PROTON_SOURCE': value}), value)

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
                choices.resolve("ValveSoftware/Proton · removed")

    def test_dead_winnative_repository_is_not_offered(self):
        # The repository answers 404, so it must not stay in the dispatch menu:
        # git ls-remote fails there and aborts before any build starts.
        self.assertNotIn("WinNative-Emu/proton-wine", choices.REPOSITORIES)
        self.assertNotIn("WinNative-Emu/proton-wine", choices.BRANCH_INPUTS)
        self.assertNotIn("WinNative-Emu/proton-wine", choices.PREFERRED_BRANCHES)
        self.assertNotIn("WinNative", choices.render(self.catalog()))
        self.assertFalse(choices.DEFAULT_SOURCE.startswith("WinNative"))

    def test_default_sources_are_reachable_entries(self):
        repo, branch = choices.DEFAULT_SOURCE.split(choices.SEPARATOR, 1)
        self.assertIn(repo, choices.REPOSITORIES)
        self.assertIn(repo, choices.BRANCH_INPUTS)
        self.assertEqual(branch, choices.PREFERRED_BRANCHES[repo])
        self.assertEqual(choices.render(self.catalog()).split('      proton_repo:', 1)[1]
                         .split('        type: choice', 1)[0].split('        default: ')[1]
                         .strip(), repr(repo).replace("'", '"'))

    def test_invalid_selection_and_environment_injection(self):
        for selection in ["main", "unknown/repo · main", "ValveSoftware/Proton · main\nBAD=yes",
                          "ValveSoftware/Proton · --help", "ValveSoftware/Proton · "]:
            with self.subTest(selection=selection):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    choices.resolve(selection)


if __name__ == "__main__":
    unittest.main()
