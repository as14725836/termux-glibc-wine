#!/usr/bin/env python3
"""
源码级修复：box64/QEMU 下新式 wine loader 的 get_bindir() 路径推导错误。

症状
====
proton_11.0 使用新式 loader（tools/wine/wine.c, 2025 Alexandre Julliard），
其 main() 调用 get_bindir(argv[0]) -> get_libdir(bindir) 来定位 ntdll.so 和
builtin DLL 路径。

根因
====
tools/tools.h 的 get_bindir() 在 Linux 下无条件优先：
    dir = realpath( "/proc/self/exe", NULL );
在 box64 下 /proc/self/exe 指向 box64 模拟器自身，不是被模拟的 wine，
因此 bindir 变成 box64 所在目录，libdir 推导错误，找不到 builtin DLL
（kernel32.dll 等）-> prefix 初始化失败 -> c0000135。

workflow 里把 bin/* symlink 换成 shell wrapper 的 workaround 之所以无效，
正是因为 get_bindir() 根本不看 wrapper 传入的 argv0（/proc/self/exe 优先）。

修复
====
优先 realpath(argv0)（wrapper/loader 传入的是 wine 真实全路径），
仅当 argv0 不可用（如通过 PATH 调用、argv0 无路径）时才回退 /proc/self/exe。
该策略在原生 Linux 下同样正确：
  - 全路径调用 -> realpath(argv0) 成功 -> 正确
  - PATH 调用(argv0="wine") -> realpath 失败 -> 回退 /proc/self/exe -> 正确

幂等、带结构验证，不产生 .bak 备份。
"""
import os
import sys

MARKER = "/* [box64-bindir-fix] argv0-first executable resolution */"

OLD = '''#if defined(__linux__) || defined(__FreeBSD_kernel__) || defined(__NetBSD__) \\
        || defined(__CYGWIN__) || defined(__MSYS__)
    dir = realpath( "/proc/self/exe", NULL );
'''

NEW = '''#if defined(__linux__) || defined(__FreeBSD_kernel__) || defined(__NetBSD__) \\
        || defined(__CYGWIN__) || defined(__MSYS__)
''' + MARKER + '''
    /* On emulators (box64/qemu) /proc/self/exe points at the emulator, not
     * at wine, so resolve argv0 first and only fall back to /proc/self/exe.
     * argv0 carries the real wine path (wrapper/loader passes a full path). */
    if (argv0 && *argv0) dir = realpath( argv0, NULL );
    if (!dir) dir = realpath( "/proc/self/exe", NULL );
'''


def patch(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        src = f.read()

    if MARKER in src:
        print("  [skip] get_bindir box64 fix already present")
        return True

    if src.count(OLD) != 1:
        print("  [WARN] get_bindir /proc/self/exe anchor count=%d (expected 1)"
              % src.count(OLD))
        return False

    src = src.replace(OLD, NEW, 1)

    # 结构验证：确认 marker 与回退逻辑都已就位，且没有残留旧的单行覆盖
    if MARKER not in src or "if (!dir) dir = realpath( \"/proc/self/exe\", NULL );" not in src:
        print("  [WARN] post-patch verification failed")
        return False

    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(src)
    print("  [ok] patched tools/tools.h get_bindir() (argv0-first, box64-safe)")
    return True


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else "."
    target = os.path.join(root, "tools", "tools.h")
    if not os.path.isfile(target):
        print("  [WARN] %s not found" % target)
        return 1
    return 0 if patch(target) else 1


if __name__ == "__main__":
    sys.exit(main())
