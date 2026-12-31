#!/usr/bin/env python3
"""kernelbase: 把 arm64ec 下的 FlushInstructionCache naked 汇编包装换成纯 C 转发（幂等）。

问题
----
dwproton/11.0-14 的 dlls/kernelbase/memory.c 里有一段专门为 arm64ec 写的
naked 函数：

    #ifdef __arm64ec__
    /* Wrapper that preserves RDX/X0 */
    BOOL WINAPI __attribute__((naked)) FlushInstructionCache(...)
    {
        asm( ".seh_proc \"#FlushInstructionCache\"\n\t" ... ".seh_endproc" );
    }
    #else
    ...

用 llvm-mingw 的 arm64ec-windows clang 编译会硬报错：

  error: Incorrect size for #FlushInstructionCache prologue:
         8 bytes of instructions in range, but .seh directives corresponding to 4 bytes

即手写 .seh 描述与 naked 函数前序字节数不被当前 clang 接受。

处理
----
1) 外层条件 `#if defined(__i386__) || defined(__x86_64__)` 加上
   `&& !defined(__arm64ec__)`：arm64ec 也不应该走“x86 缓存一致，直接 return TRUE”
   的分支（arm64 的指令缓存需要显式刷新）。
2) 把 `#ifdef __arm64ec__ ... #else` 之间的 naked asm 包装换成等价纯 C 函数，
   直接转发到原本就在文件里的 flush_instruction_cache()，让编译器自己生成
   arm64ec 前序与 SEH。

两者都幂等；只在文件里确实存在这段 arm64ec 包装时才动外层条件。
"""
import sys
from pathlib import Path

SIGNATURE = '/* Wrapper that preserves RDX/X0 */'
NEW_INNER = '''#ifdef __arm64ec__
/* arm64ec: 纯 C 转发（不写 naked asm）。上游的 naked + 手写 .seh 会被 clang 的
 * arm64ec SEH 校验拒绝（Incorrect size for #FlushInstructionCache prologue）。
 * 语义与上游等价：转发到 flush_instruction_cache()，SEH 由编译器生成。 */
BOOL WINAPI FlushInstructionCache( HANDLE process, LPCVOID addr, SIZE_T size )
{
    return flush_instruction_cache( process, addr, size );
}
#else
'''
NEW_GUARD = '#if (defined(__i386__) || defined(__x86_64__)) && !defined(__arm64ec__)'
OLD_GUARD = '#if defined(__i386__) || defined(__x86_64__)'
ALREADY_TAG = '/* arm64ec: 纯 C 转发'


def patch_memory_c(path):
    text = path.read_text(errors='surrogateescape')
    changed = False

    # 1) naked 包装 → 纯 C 转发
    if ALREADY_TAG not in text:
        idx = text.find(SIGNATURE)
        if idx < 0:
            return 'skip'
        start = text.rfind('#ifdef __arm64ec__', 0, idx)
        if start < 0:
            return 'skip'
        end = text.find('#else', idx)
        if end < 0:
            return 'skip'
        end += len('#else')
        text = text[:start] + NEW_INNER.rstrip('\n') + text[end:]
        changed = True

    # 2) 外层条件排除 arm64ec
    if OLD_GUARD in text:
        text = text.replace(OLD_GUARD, NEW_GUARD, 1)
        changed = True

    if changed:
        path.write_text(text, errors='surrogateescape')
        return 'injected'
    return 'already'


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    p = root / 'dlls' / 'kernelbase' / 'memory.c'
    if not p.is_file():
        print('arm64ec icache forwarder: %s missing' % p)
        print('skip')
        return 0
    st = patch_memory_c(p)
    print('arm64ec icache forwarder: memory.c:%s' % st)
    print(st)
    return 0


if __name__ == '__main__':
    sys.exit(main())
