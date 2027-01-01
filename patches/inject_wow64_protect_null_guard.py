#!/usr/bin/env python3
"""wow64: reject NULL out-pointers in wow64_NtProtectVirtualMemory.

Themida with lpflOldProtect = NULL.
See README notes in commit message.
"""
import re
import sys
from pathlib import Path

MARK = 'wow64: null out-pointer guard'
FUNC = 'wow64_NtProtectVirtualMemory'
DECL_RE = re.compile(r'^([ \t]*)ULONG \*(\w*old_prot\w*) = get_ptr\( &args \);\s*$', re.M)
BS = chr(92)


def guard_block(indent, var):
    return '\n'.join([
        indent + 'if (!addr32 || !size32 || !' + var + ')',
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
    m = DECL_RE.search(body)
    if not m:
        print('old_prot declaration not found, skipped')
        return
    indent, var = m.group(1), m.group(2)
    nl = body.find('\n', m.end())
    if nl < 0:
        nl = len(body)
    else:
        nl += 1
    newbody = body[:nl] + guard_block(indent, var) + body[nl:]
    path.write_text(text[:start] + newbody + text[end:], encoding='utf-8', errors='surrogateescape')
    print('wow64 protect null guard injected (%s)' % var)


if __name__ == '__main__':
    main()
