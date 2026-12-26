# -*- coding: utf-8 -*-
"""Tests for patches/wow64/inject_x86_tls_vector_header.py."""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, 'patches', 'wow64', 'inject_x86_tls_vector_header.py')
PATCH = os.path.join(ROOT, 'patches', 'wow64', 'wine-11.23-x86-tls-vector.patch')


def make_tree(loader_text):
    tmp = tempfile.mkdtemp(prefix='tls-vector-')
    ntdll = os.path.join(tmp, 'dlls', 'ntdll')
    os.makedirs(ntdll)
    with io.open(os.path.join(ntdll, 'loader.c'), 'w', encoding='utf-8') as f:
        f.write(loader_text)
    return tmp


def run(src):
    out = subprocess.run([sys.executable, SCRIPT, src], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    return out.stdout.decode('utf-8', 'replace').strip().splitlines()[-1]


def wine_11_23_before():
    """Reconstruct the pre-patch loader.c from the patch context."""
    hunks, cur = [], None
    with io.open(PATCH, encoding='utf-8') as fh:
        patch_lines = fh.read().splitlines()
    for line in patch_lines:
        if line.startswith('@@'):
            cur = []
            hunks.append(cur)
        elif line.startswith('---') or line.startswith('+++') or cur is None:
            continue
        elif line.startswith(' ') or line.startswith('-'):
            cur.append(line[1:])
        elif line == '':
            cur.append('')
    body = '\n\n'.join('\n'.join(h) for h in hunks)
    return body + '\n'


class TlsVectorHeaderTest(unittest.TestCase):
    def test_proton_dwproton_header_already_present(self):
        tree = make_tree(
            'static void *alloc_tls_memory( BOOL vector, SIZE_T size, ULONG characteristics )\n'
            '{\n'
            '    ptr[-2] = vector ? size / sizeof(void *) : 0;\n'
            '    ptr[-1] = vector ? 0 : (ULONG_PTR)base;\n'
            '}\n')
        try:
            self.assertEqual(run(tree), 'already')
        finally:
            shutil.rmtree(tree)

    def test_proton_header_with_wrong_value_is_fixed(self):
        tree = make_tree(
            'static void *alloc_tls_memory( BOOL vector, SIZE_T size, ULONG characteristics )\n'
            '{\n'
            '    ptr[-2] = teb->ClientId.UniqueThread;\n'
            '    ptr[-1] = vector ? 0 : (ULONG_PTR)base;\n'
            '}\n')
        try:
            self.assertEqual(run(tree), 'injected')
            with io.open(os.path.join(tree, 'dlls', 'ntdll', 'loader.c'), encoding='utf-8') as fh:
                text = fh.read()
            self.assertIn('ptr[-2] = vector ? size / sizeof(void *) : 0;', text)
            self.assertNotIn('UniqueThread', text)
            self.assertEqual(run(tree), 'already')
        finally:
            shutil.rmtree(tree)

    def test_proton_dwproton_11_0_18_if_form_already_present(self):
        tree = make_tree(
            'static void *alloc_tls_memory( BOOL vector, ULONG_PTR size )\n'
            '{\n'
            '    ULONG_PTR *ptr;\n'
            '\n'
            '    if (!(ptr = RtlAllocateHeap( GetProcessHeap(), vector ? HEAP_ZERO_MEMORY : 0, size + sizeof(void *) * 2 ))) return NULL;\n'
            '    ptr += 2;\n'
            '    if (vector) ptr[-2] = size / sizeof(void *);\n'
            '    else        ptr[-2] = ptr[-1] = 0;\n'
            '    return ptr;\n'
            '}\n')
        try:
            self.assertEqual(run(tree), 'already')
        finally:
            shutil.rmtree(tree)

    def test_wine_11_23_patch_path(self):
        tree = make_tree(wine_11_23_before())
        try:
            self.assertEqual(run(tree), 'injected')
            with io.open(os.path.join(tree, 'dlls', 'ntdll', 'loader.c'), encoding='utf-8') as fh:
                text = fh.read()
            self.assertIn('alloc_tls_vector', text)
            self.assertIn('((SIZE_T *)base)[0] = count;', text)
            self.assertEqual(run(tree), 'already')
        finally:
            shutil.rmtree(tree)

    def test_missing_loader_is_skipped(self):
        tmp = tempfile.mkdtemp(prefix='tls-vector-')
        try:
            self.assertEqual(run(tmp), 'skip')
        finally:
            shutil.rmtree(tmp)


if __name__ == '__main__':
    unittest.main()
