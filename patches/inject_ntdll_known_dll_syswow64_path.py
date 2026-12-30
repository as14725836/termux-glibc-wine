#!/usr/bin/env python3
"""让 32 位 wow64 进程的 KnownDlls 模块路径使用 syswow64。

背景：Wine 的 32 位 wow64 进程加载 kernel32 等已知 DLL 时走 \\KnownDlls32，
open_known_dll() -> build_sysdir_nt_name() 用硬编码的 system_dir
(C:\\windows\\system32\\) 生成模块 FullDllName，于是 GetModuleFileNameA(kernel32)
返回 C:\\windows\\system32\\kernel32.dll，而 GetSystemWow64DirectoryA 返回
C:\\windows\\syswow64。真 Windows 的 32 位进程两者一致（都是 syswow64）。
KiriKiri 的 mecha_con.tpm 之类插件会用 lstrcmpiA 比较这两个路径，不一致即报
"Authentication failed : unrecognized kernel32 module. / NM"。

本脚本在 dlls/ntdll/loader.c 中：
  1) 在 system_dir 旁边声明 syswow64_dir / sysarm32_dir；
  2) build_sysdir_nt_name() 按 NtCurrentTeb()->WowTebOffset 选择目录。

幂等：已注入返回 already；找不到锚点返回 skip:...（不阻断构建）。
"""

import os
import re
import sys


def find_loader(src):
    if os.path.isfile(src):
        return src
    cand = os.path.join(src, "dlls", "ntdll", "loader.c")
    if os.path.isfile(cand):
        return cand
    return None


def find_matching_brace(text, open_idx):
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def main():
    if len(sys.argv) < 2:
        print("usage: inject_ntdll_known_dll_syswow64_path.py <wine-src>")
        return 2

    path = find_loader(sys.argv[1])
    if not path:
        print("skip:dlls/ntdll/loader.c not found")
        return 0

    with open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        text = f.read()

    if "syswow64_dir" in text:
        print("already")
        return 0

    decl = re.search(
        r'^static const WCHAR system_dir\[\]\s*=\s*L"[^"]*";[ \t]*$', text, re.M
    )
    if not decl:
        print("skip:system_dir declaration not found")
        return 0

    extra = (
        '\nstatic const WCHAR syswow64_dir[] = L"C:\\\\windows\\\\syswow64\\\\";'
        '\nstatic const WCHAR sysarm32_dir[] = L"C:\\\\windows\\\\sysarm32\\\\";'
    )
    text = text[: decl.end()] + extra + text[decl.end() :]

    fn = re.search(r"static void build_sysdir_nt_name\s*\([^)]*\)\s*\{", text)
    if not fn:
        print("skip:build_sysdir_nt_name not found")
        return 0

    open_idx = fn.end() - 1
    close_idx = find_matching_brace(text, open_idx)
    if close_idx < 0:
        print("skip:build_sysdir_nt_name body not closed")
        return 0

    body = text[open_idx + 1 : close_idx]
    if "system_dir" not in body:
        print("skip:build_sysdir_nt_name does not use system_dir")
        return 0

    prologue = (
        "\n    const WCHAR *dir = system_dir;\n"
        "\n"
        "    if (NtCurrentTeb()->WowTebOffset)\n"
        "        dir = (current_machine == IMAGE_FILE_MACHINE_ARMNT) ? sysarm32_dir : syswow64_dir;\n"
    )
    new_body = prologue + body.replace("system_dir", "dir")
    text = text[: open_idx + 1] + new_body + text[close_idx:]

    with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)

    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
