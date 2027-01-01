#!/usr/bin/env python3
"""wow64: reject NULL out-pointers in wow64_NtProtectVirtualMemory.

32-bit process (Themida packer) probes the kernel by calling NtProtectVirtualMemory
with lpflOldProtect = NULL.  Native Windows returns STATUS_ACCESS_VIOLATION, and
Wine unix layer has the same `if (!old_prot) return STATUS_ACCESS_VIOLATION;` check,
but the 32->64 wrapper in dlls/wow64 dereferences *old_prot_ptr before the call,
so the ARM64 host takes a real access violation, which Wine's dispatcher turns into
an endless RtlUnwindEx loop.  Add the same NULL check in the wrapper.
"""
import re
import sys
from pathlib import Path

MARK = 'wow64: null out-pointer guard'
FUNC = 'wow64_NtProtectVirtualMemory'
GETPTR_RE = re.compile(r'(\w+)\s*=\s*get_ptr\(\s*&args\s*\)\s*;')
BS = chr(92)


def guard_block(indent, addr, size, old_prot):
    return '\n'.join([
        indent + 'if (!' + addr + ' || !' + size + ' || !' + old_prot + ')',
        indent + '{',
        indent + '    static int null_guard_warned;',
        indent + '    if (!null_guard_warned++)',
        indent + '        FIXME( "NtProtectVirtualMemory NULL out-pointer, returning STATUS_ACCESS_VIOLATION' + BS + 'n" );',
        indent + '    return STATUS_ACCESS_VIOLATION; /* ' + MARK + ' */',
        indent + '}',
    ]) + '\n'


def main():
    root = Path(sys.argv[1])
    path = root / 'dlls' / 'wow64' / 'virtual.c'
    if not path.exists():
        print('wow64/virtual.c not found, skipped')
        return
    text = path.read_text(encoding='utf-8', errors='surrogateescape')
    start = text.find(FUNC)
    if start < 0:
        print('wow64_NtProtectVirtualMemory not found, skipped')
        return
    end = text.find('\n}', start)
    body = text[start:end]
    if MARK in body:
        print('wow64 protect null guard already present')
        return
    names = GETPTR_RE.findall(body)
    if len(names) < 3:
        print('get_ptr args not found (%d), skipped' % len(names))
        return
    addr, size, old_prot = names[0], names[1], names[-1]
    decl = None
    for m in GETPTR_RE.finditer(body):
        if m.group(1) == old_prot:
            decl = m
    line_start = body.rfind('\n', 0, decl.start()) + 1
    line_end = body.find('\n', decl.end())
    if line_end < 0:
        line_end = len(body)
    indent = body[line_start:decl.start()]
    indent = indent[:len(indent) - len(indent.lstrip())]
    newbody = body[:line_end + 1] + guard_block(indent, addr, size, old_prot) + body[line_end + 1:]
    path.write_text(text[:start] + newbody + text[end:], encoding='utf-8', errors='surrogateescape')
    print('wow64 protect null guard injected (%s/%s/%s)' % (addr, size, old_prot))


if __name__ == '__main__':
    main()
