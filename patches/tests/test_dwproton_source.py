"""Exercise the real DWProton helper against local superproject fixtures."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / 'proton/prepare_dwproton_wine.sh'


class DWProtonSourceTest(unittest.TestCase):
    def run_git(self, *args, cwd=None):
        return subprocess.check_output(['git', *args], cwd=cwd, env=self.env,
                                       text=True, stderr=subprocess.PIPE).strip()

    def init_repo(self, path):
        path.mkdir()
        self.run_git('init', '-b', 'main', str(path))
        self.run_git('config', 'user.name', 'test', cwd=path)
        self.run_git('config', 'user.email', 'test@example.invalid', cwd=path)

    def commit(self, path):
        self.run_git('add', '.', cwd=path)
        self.run_git('commit', '-m', 'fixture', cwd=path)
        return self.run_git('rev-parse', 'HEAD', cwd=path)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0',
                    'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'protocol.file.allow',
                    'GIT_CONFIG_VALUE_0': 'always'}
        self.wines = []
        self.pins = []
        for name in ['wine10', 'wine11']:
            repo = self.root / name
            self.init_repo(repo)
            (repo / 'server').mkdir()
            (repo / 'server/Makefile.in').write_text('fixture')
            (repo / 'configure.ac').write_text('fixture')
            (repo / 'autogen.sh').write_text('#!/bin/sh\nexit 0\n')
            (repo / 'autogen.sh').chmod(0o755)
            self.pins.append(self.commit(repo))
            # Moving branch advances after the commit pinned by DWProton.
            (repo / 'moving-head').write_text('must not be checked out')
            self.commit(repo)
            self.wines.append(repo)
        self.superproject = self.root / 'dwproton'
        self.init_repo(self.superproject)
        (self.superproject / 'README').write_text('fixture')
        self.commit(self.superproject)
        self.run_git('branch', 'missing-wine', cwd=self.superproject)
        self.run_git('submodule', 'add', str(self.wines[0]), 'wine', cwd=self.superproject)
        self.run_git('checkout', self.pins[0], cwd=self.superproject / 'wine')
        self.commit(self.superproject)
        self.run_git('branch', 'dwproton/10.0-26', cwd=self.superproject)
        self.run_git('config', '-f', '.gitmodules', 'submodule.wine.url', str(self.wines[1]), cwd=self.superproject)
        self.run_git('submodule', 'sync', '--', 'wine', cwd=self.superproject)
        self.run_git('fetch', 'origin', cwd=self.superproject / 'wine')
        self.run_git('checkout', self.pins[1], cwd=self.superproject / 'wine')
        self.commit(self.superproject)
        self.run_git('branch', 'dwproton/11.0-13', cwd=self.superproject)
        # Rewrite the production URL only in this test process and its children.
        self.env.update({'GIT_CONFIG_COUNT': '2',
                         'GIT_CONFIG_KEY_1': f'url.file://{self.superproject}.insteadOf',
                         'GIT_CONFIG_VALUE_1': 'https://dawn.wine/dawn-winery/dwproton.git'})

    def helper(self, branch, destination):
        return subprocess.run(['bash', str(HELPER), branch, str(destination)],
                              capture_output=True, text=True, env=self.env, timeout=30)

    def test_pins_both_generations_with_different_wine_urls(self):
        for index, branch in enumerate(['dwproton/10.0-26', 'dwproton/11.0-13']):
            with self.subTest(branch=branch):
                destination = self.root / f'checkout{index}'
                result = self.helper(branch, destination)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.run_git('rev-parse', 'HEAD', cwd=destination / 'wine'), self.pins[index])
                self.assertFalse((destination / 'wine/moving-head').exists())
                self.assertEqual(self.run_git('rev-parse', 'HEAD:wine', cwd=destination), self.pins[index])

    def test_branch_without_wine_fails_clearly(self):
        result = self.helper('missing-wine', self.root / 'missing')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no pinned wine submodule', result.stderr)

    def test_invalid_branch_and_existing_directory_rejected(self):
        self.assertNotEqual(self.helper('--help', self.root / 'bad').returncode, 0)
        self.assertNotEqual(self.helper('main', self.root).returncode, 0)


if __name__ == '__main__':
    unittest.main()