"""Regression checks for the Zink/Turnip DDraw GDI injector."""
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PATCHES = Path(__file__).resolve().parents[1]
SCRIPT = PATCHES / "inject_ddraw_zink_gdi.py"
SPEC = importlib.util.spec_from_file_location("ddraw_injector", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


def fixture_files():
    files = {}
    for rel, _name, _markers, anchor, _code, _where in MOD.SITES:
        candidates = anchor if isinstance(anchor, list) else [anchor]
        files.setdefault(rel, []).append(candidates[0])
    return {rel: "\n".join(parts) for rel, parts in files.items()}


class DDrawZinkGdiInjectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.initial = fixture_files()
        for rel, text in self.initial.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def run_injector(self):
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(self.root)],
            text=True, capture_output=True,
        )

    def snapshot(self):
        return {
            str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.root.rglob("*") if path.is_file()
        }

    def test_injection_covers_every_site_and_is_idempotent(self):
        result = self.run_injector()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], "injected")

        for rel, _name, _markers, _anchor, code, _where in MOD.SITES:
            self.assertIn(code, (self.root / rel).read_text(), rel)

        first = self.snapshot()
        second = self.run_injector()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(second.stdout.strip().splitlines()[-1], "already")
        self.assertEqual(first, self.snapshot())

    def test_incompatible_anchor_skips_without_partial_writes(self):
        target = self.root / "include/wine/wined3d.h"
        target.write_text(target.read_text().replace(
            "HRESULT __cdecl wined3d_adapter_get_identifier(",
            "HRESULT __cdecl unrelated_identifier(",
        ))
        before = self.snapshot()
        result = self.run_injector()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], "skip")
        self.assertEqual(before, self.snapshot())

    def test_missing_source_file_skips_without_writes(self):
        (self.root / "dlls/wined3d/wined3d.spec").unlink()
        before = self.snapshot()
        result = self.run_injector()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], "skip")
        self.assertEqual(before, self.snapshot())


if __name__ == "__main__":
    unittest.main()
