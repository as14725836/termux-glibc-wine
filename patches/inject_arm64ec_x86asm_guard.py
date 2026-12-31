#!/usr/bin/env python3
"""arm64ec 构建时屏蔽仅适用于 x86-64 的汇编块（幂等）。

Clang 的 arm64ec-windows 目标同样会定义 __x86_64__，因此 Wine 源码里
`#ifdef __x86_64__` 包裹的 x86-64 汇编（__ASM_GLOBAL_FUNC / 内联 __asm__）
也会被 arm64ec 编译，产生：

  <inline asm>:10:13: error: unknown token in expression
      subq $0x28,%rsp
  error: Incorrect size for PsGetContextThread prologue: 0 bytes of instructions
    in range, but .seh directives corresponding to 4 bytes

本脚本把这类块的条件改写为

  #if defined(__x86_64__) && !defined(__arm64ec__)

使 arm64ec 走源码里的 #else 纯 C 实现。只改真正含汇编的条件块，
不触碰普通 __x86_64__ 语义分支；对其他目标（x86_64 / aarch64…）无影响。
"""
import re
import sys
from pathlib import Path

COND = re.compile(r'^[ \t]*#[ \t]*(if|ifdef|ifndef)\b(.*)$')
ELSE = re.compile(r'^[ \t]*#[ \t]*(else|elif)\b')
ENDIF = re.compile(r'^[ \t]*#[ \t]*endif\b')
ASM_KW = re.compile(r'\b(?:__asm__|__asm|asm)\b')

# x86-64 汇编特征：寄存器、立即数、指令助记符、SEH 指令、wine 的汇编函数宏
X86ASM = re.compile(
    r'__ASM_GLOBAL_FUNC'
    r'|__ASM_NAME'
    r'|%r(?:sp|ax|bx|cx|dx|si|di|bp|8|9|1[0-5])\b'
    r'|%e(?:ax|bx|cx|dx|si|di|sp|bp)\b'
    r'|%xmm\d'
    r'|\$0x[0-9a-fA-F]+\b'
    r'|\b(?:movq|movl|movz|subq|addq|pushq|popq|leaq|callq|jmpq|retq|xorq|cmpq)\b'
    r'|\.seh_(?:stackalloc|endprologue|save_reg|save_xmm|setframe)'
)

SKIP_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.ico', '.tar', '.gz', '.xz', '.zip', '.o', '.a', '.so'}


def _rewrite_guard(line):
    """把形如 #ifdef __x86_64__ / #if defined(__x86_64__) 的条件改成带 arm64ec 排除。"""
    m = COND.match(line)
    if not m:
        return None
    kind, rest = m.group(1), m.group(2)
    indent = line[:len(line) - len(line.lstrip())]
    body = rest.split('/*')[0].split('//')[0].strip()
    if kind == 'ifdef' and body == '__x86_64__':
        return '%s#if defined(__x86_64__) && !defined(__arm64ec__)\n' % indent
    if kind == 'ifdef' and body:
        cond = 'defined(%s)' % body
    elif kind == 'if' and body:
        cond = body
    else:
        return None
    return '%s#if (%s) && !defined(__arm64ec__)\n' % (indent, cond)


def patch_file(path):
    try:
        text = path.read_text(errors='surrogateescape')
    except OSError:
        return None
    lines = text.splitlines(keepends=True)
    changed = 0
    i = 0
    n = len(lines)
    while i < n:
        m = COND.match(lines[i])
        if m and '__x86_64__' in m.group(2) and '__arm64ec__' not in m.group(2) \
                and '__aarch64__' not in m.group(2) and '__arm64__' not in m.group(2):
            depth = 1
            j = i + 1
            while j < n:
                if COND.match(lines[j]):
                    depth += 1
                elif ELSE.match(lines[j]) and depth == 1:
                    # 只看 x86 分支本身：后面的 #else/#elif 分支（arm64/arm64ec 等）不算
                    break
                elif ENDIF.match(lines[j]):
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            block = ''.join(lines[i + 1:j])
            # 必须真的是汇编块：__ASM_GLOBAL_FUNC 宏，或 asm 关键字 + x86 汇编特征
            asm_here = ('__ASM_GLOBAL_FUNC' in block
                        or (ASM_KW.search(block) and X86ASM.search(block)))
            if asm_here:
                new = _rewrite_guard(lines[i])
                if new:
                    lines[i] = new
                    changed += 1
            i = j + 1
        else:
            i += 1
    if changed:
        path.write_text(''.join(lines), errors='surrogateescape')
    return changed


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    if not root.is_dir():
        print('arm64ec x86asm guard: %s not a directory' % root)
        print('skip')
        return 0
    files_changed = []
    for p in root.rglob('*'):
        if '.git' in p.parts or not p.is_file():
            continue
        if p.suffix.lower() in SKIP_EXT:
            continue
        c = patch_file(p)
        if c:
            files_changed.append('%s(%d)' % (p.relative_to(root), c))
    total = sum(int(s.split('(')[-1].rstrip(')')) for s in files_changed)
    print('arm64ec x86asm guard: %d guards rewritten' % total)
    for s in sorted(files_changed):
        print('  - %s' % s)
    print('injected' if total else 'already')
    return 0


if __name__ == '__main__':
    sys.exit(main())
