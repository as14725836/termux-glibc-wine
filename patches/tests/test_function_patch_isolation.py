"""Keep existing Wine fixes when the optional winmm patch helper runs."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / 'apply_dwproton_functions.sh'


class FunctionPatchIsolationTest(unittest.TestCase):
    def test_prior_whitespace_and_failed_series(self):
        for fail in (False, True):
            with self.subTest(failed_series=fail), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = root / 'wine'
                src.mkdir()
                def git(*args):
                    return subprocess.run(['git', *args], cwd=src, check=True,
                                          capture_output=True, text=True).stdout
                git('init')
                git('config', 'user.email', 'test@example.invalid')
                git('config', 'user.name', 'test')
                (src / 'winmm.c').write_text('old\n')
                (src / 'wmp.c').write_text('original\n')
                git('add', '.')
                git('commit', '-m', 'baseline')
                # Reproduce the earlier WMP fix and unrelated EOF whitespace.
                prior = 'IWMPPlayer2 compatibility\n\n'
                (src / 'wmp.c').write_text(prior)
                (src / 'untracked').write_text('keep\n')
                patches = root / 'patches/dwproton-functions'
                patches.mkdir(parents=True)
                patch = '--- a/winmm.c\n+++ b/winmm.c\n@@ -1 +1 @@\n-old\n+new\n'
                names = ['one.patch', 'two.patch'] if fail else ['one.patch']
                # Both pass preflight; the second fails after the first applies.
                for name in names:
                    (patches / name).write_text(patch)
                (patches / 'series').write_text('\n'.join(names) + '\n')
                checked = names + ['series']
                (patches / 'SHA256SUMS').write_text(''.join(
                    hashlib.sha256((patches / n).read_bytes()).hexdigest() + '  ' + n + '\n'
                    for n in checked))
                result = subprocess.run(['bash', str(HELPER), str(src)],
                    env={**os.environ, 'GITHUB_WORKSPACE': str(root),
                         'GITHUB_ENV': str(root / 'env')}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual((src / 'wmp.c').read_text(), prior)
                self.assertEqual((src / 'untracked').read_text(), 'keep\n')
                self.assertEqual((src / 'winmm.c').read_text(), 'old\n' if fail else 'new\n')
                self.assertIn('回滚' if fail else 'APPLIED: 1', result.stdout)


if __name__ == '__main__':
    unittest.main()
