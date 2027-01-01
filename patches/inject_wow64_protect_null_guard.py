#!/usr/bin/env python3
"""wow64: reject NULL out-pointers in wow64_NtProtectVirtualMemory.

Themida 加壳会以 lpflOldProtect = NULL 直接调 NtProtectVirtualMemory 探测内核行为。
原生 Windows 内核 ProbeForWrite 后返回 STATUS_ACCESS_VIOLATION，wine 的 unix 层
也有 `if (!old_prot) return STATUS_ACCESS_VIOLATION;`，但 dlls/wow64 的 32->64 封装
在调用前就解引用了 *addr32 / *size32 / *old_prot_ptr，造成宿主 ARM64 代码空指针
访问（wow64.dll 内），wine 的异常派送把该 AV 当成宿主 SEH 处理，展开又回到同一条
指令，形成无限 ACCESS_VIOLATION 死循环。这里补上同样的空指针检查。
"""
import re
import sys
from pathlib import Path

MARK = 'wow64: null out-pointer guard'
FUNC = 'wow64_NtProtectVirtualMemory'
DECL_RE = re.compile(r'^(\s*)ULONG \*(\w*old_prot\w*) = get_ptr\( &args \);\s*$')


def main():
    root = Path(sys.argv[1])
    path = root / 'dlls' / 'wow64' / 'virtual.c'
    if not path.exists():
        print('wow64/virtual.c not found, skipped')
        return
    text = path.read_text(encoding='utf-8', errors='surrogateescape')
    if MARK in text:
        print('wow64 protect null guard already present')
        return
    start = text.find(FUNC)
    if start < 0:
        print('wow64_NtProtectVirtualMemory not found, skipped')
        return
    end = text.find('\n}', start)
    lines = text[start:end].split('\n')
    for i, line in enumerate(lines):
        m = DECL_RE.match(line)
        if not m:
            continue
        indent, var = m.group(1), m.group(2)
        lines.insert(i + 1,
                     '%sif (!addr32 || !size32 || !%s) return STATUS_ACCESS_VIOLATION; /* %s */'
                     % (indent, var, MARK))
        text = text[:start] + '\n'.join(lines) + text[end:]
        path.write_text(text, encoding='utf-8', errors='surrogateescape')
        print('wow64 protect null guard injected (%s)' % var)
        return
    print('old_prot declaration not found, skipped')


if __name__ == '__main__':
    main()
