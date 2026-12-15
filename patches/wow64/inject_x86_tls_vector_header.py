# -*- coding: utf-8 -*-
"""x86 TLS vector header compatibility (Proton + Wine WOW64).

Some 32-bit runtimes (e.g. the AdvHD OP player, JLXHP.dll) read the dword
eight bytes before TEB->ThreadLocalStoragePointer both as a sanity check and
as the number of slots to copy when they reallocate a thread TLS vector.

Two loader.c shapes exist:

  * Wine 11.23 (and older trees): the vector is allocated straight through
    RtlAllocateHeap(), so patches/wow64/wine-11.23-x86-tls-vector.patch is
    applied (alloc_tls_vector/free_tls_vector with two header slots, the
    first holding the slot count).
  * Proton / dwproton trees: TLS vectors already go through
    alloc_tls_memory(), which stores size / sizeof(void *) in ptr[-2]
    (== tls_module_count for vectors) and keeps ptr[-1] for the index
    allocation base. That is exactly the required header, so nothing to do;
    if a branch ever stores something else there, it is rewritten to the
    slot count.

Usage: inject_x86_tls_vector_header.py <wine-source-root>
Last line: injected | already | skip | error
"""
import io
import os
import re
import subprocess
import sys

PATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     'wine-11.23-x86-tls-vector.patch')

RE_ALLOC_VECTOR = re.compile(r'alloc_tls_vector\s*\(')
RE_ALLOC_MEMORY = re.compile(r'alloc_tls_memory\s*\(')
# alloc_tls_memory() storing the slot count in the 8-byte header slot.
RE_COUNT_HEADER = re.compile(
    r'ptr\s*\[\s*-2\s*\]\s*=\s*vector\s*\?\s*size\s*/\s*sizeof\s*\(\s*void\s*\*\s*\)')
# dwproton/11.0-18 writes the count with an if instead of a ternary:
#   if (vector) ptr[-2] = size / sizeof(void *);
#   else        ptr[-2] = ptr[-1] = 0;
RE_COUNT_HEADER_IF = re.compile(
    r'if\s*\(\s*vector\s*\)\s*ptr\s*\[\s*-2\s*\]\s*=\s*size\s*/\s*sizeof\s*\(\s*void\s*\*\s*\)\s*;')
# Any other assignment into ptr[-2] inside alloc_tls_memory().
RE_OTHER_HEADER = re.compile(r'(?m)^(\s*)ptr\s*\[\s*-2\s*\]\s*=.*;\s*$')


def apply_patch(src):
    if not os.path.isfile(PATCH):
        return 'error'
    dry = subprocess.run(['patch', '--dry-run', '--batch', '--fuzz=0', '-d', src, '-p1'],
                         stdin=io.open(PATCH, 'rb'), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    if dry.returncode != 0:
        sys.stderr.write(dry.stdout.decode('utf-8', 'replace'))
        return 'error'
    run = subprocess.run(['patch', '--batch', '--fuzz=0', '--no-backup-if-mismatch',
                          '-d', src, '-p1'],
                         stdin=io.open(PATCH, 'rb'), stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    if run.returncode != 0:
        sys.stderr.write(run.stdout.decode('utf-8', 'replace'))
        return 'error'
    return 'injected'


def inject(src):
    loader = os.path.join(src, 'dlls', 'ntdll', 'loader.c')
    if not os.path.isfile(loader):
        return 'skip'
    text = io.open(loader, encoding='utf-8', errors='surrogateescape').read()

    # Wine 11.23 style tree already carries the two-slot header helper.
    if RE_ALLOC_VECTOR.search(text):
        return 'already'

    if RE_ALLOC_MEMORY.search(text):
        if RE_COUNT_HEADER.search(text) or RE_COUNT_HEADER_IF.search(text):
            return 'already'
        m = RE_OTHER_HEADER.search(text)
        if not m:
            sys.stderr.write('error: no ptr[-2] header assignment found in '
                             'alloc_tls_memory()\n')
            return 'error'
        line = (m.group(1) + 'ptr[-2] = vector ? size / sizeof(void *) : 0;')
        new = text[:m.start()] + line + text[m.end():]
        io.open(loader, 'w', encoding='utf-8', errors='surrogateescape').write(new)
        return 'injected'

    return apply_patch(src)


def main():
    if len(sys.argv) != 2:
        print('usage: inject_x86_tls_vector_header.py <wine-source-root>')
        return 2
    try:
        res = inject(sys.argv[1])
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write('error: %s\n' % exc)
        res = 'error'
    print(res)
    return 0 if res in ('injected', 'already', 'skip') else 1


if __name__ == '__main__':
    sys.exit(main())
