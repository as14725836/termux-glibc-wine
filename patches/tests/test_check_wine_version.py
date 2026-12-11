import importlib.util
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'check_wine_version.py'
spec = importlib.util.spec_from_file_location('version_gate', SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


class WineVersionTest(unittest.TestCase):
    def test_minimum_and_invalid_versions(self):
        with tempfile.TemporaryDirectory() as td:
            version = Path(td) / 'VERSION'
            for text in ('Wine version 8.0', 'Wine version 9.22', 'unknown', ''):
                version.write_text(text)
                with self.subTest(version=text), self.assertRaises(ValueError):
                    gate.check(td)
            for text in ('Wine version 10.0', 'Wine version 10.0-rc1', 'Wine version 11.0', '10.1'):
                version.write_text(text)
                gate.check(td)

    def test_missing_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as td, self.assertRaises(OSError):
            gate.check(td)
