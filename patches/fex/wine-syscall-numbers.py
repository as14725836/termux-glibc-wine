#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Wine: skip non-syscall Nt* exports when FEX derives syscall IDs by RVA order.

Symptom
-------
FEX's ARM64EC module derives the wine syscall IDs it needs for the *Native
syscall helpers (NtAllocateVirtualMemoryNative, NtProtectVirtualMemoryNative,
NtContinueNative, NtRaiseException) by sorting the Nt* exports of wine's ntdll
by RVA and using the sorted index as the syscall id.

That is invalid on Wine, because wine's ntdll also exports 4 winebuild-generated
window proc stubs whose names start with "Nt" but which are *not* syscalls:

    NtdllDefWindowProc_A / NtdllDefWindowProc_W
    NtdllDialogWndProc_A / NtdllDialogWndProc_W

Their RVAs come before every real syscall stub (wine 11.0
aarch64-windows/ntdll.dll: 0x5a8e8 / 0x5a8f4 / 0x5a960 / 0x5a96c, while the
first real syscall NtAccessCheck sits at 0x659f0). FEX only filtered out
NtGetTickCount, so these 4 stubs occupy sorted ranks 0..3 and every real
syscall id is shifted by +4.

Measured against that dll (stub immediate `mov x8, #imm` is the real wine id):

    NtAllocateVirtualMemory  real 0x18  FEX uses 0x1c -> wine runs NtSetInformationProcess
    NtContinue               real 0x43  FEX uses 0x47 -> wine runs NtAddAtom
    NtProtectVirtualMemory   real 0x50  FEX uses 0x54 -> wine runs NtReadRequestData
    NtRaiseException         real 0xcf  FEX uses 0xd3 -> wine runs NtRemoveIoCompletionEx

wine's own test (dlls/ntdll/tests/virtual.c:test_syscall_numbers) skips exactly
those names; this patch applies the same skip list.

Idempotent, applied to Source/Windows/ARM64EC/Module.cpp.
"""
import io
import os
import sys

MARKER = "TermuxIsNonSyscallNtExport"

HELPER = r'''
// [termux-align] ------------------------------------------------------------
// wine 的 ntdll 多导出了几个以 Nt 开头、但不是 syscall 的符号：
//   NtdllDefWindowProc_A / NtdllDefWindowProc_W
//   NtdllDialogWndProc_A / NtdllDialogWndProc_W
// 它们是 winebuild 生成的窗口过程桩，RVA 排在所有真正的 syscall 桩之前
// （wine 11.0 aarch64-windows/ntdll.dll: 0x5a8e8..0x5a96c，而第一个真
//  syscall NtAccessCheck 在 0x659f0）。下面的 ParseWineSyscallNumbers()
// 靠“按 RVA 排序后的下标 = syscall id”来推算编号，只排除了 NtGetTickCount，
// 于是这 4 个桩占掉 rank 0..3，其后所有 syscall 的编号整体 +4
// （实测 NtAllocateVirtualMemory 0x18->0x1c、NtContinue 0x43->0x47、
//  NtProtectVirtualMemory 0x50->0x54、NtRaiseException 0xcf->0xd3），
// 送到 wine 的 __wine_syscall_dispatcher 时会落到完全不相干的服务上。
// wine 自己的测试（dlls/ntdll/tests/virtual.c test_syscall_numbers）同样跳过
// 这几个名字，这里照抄同一份名单。
static bool TermuxIsNonSyscallNtExport(const char* Name) {
  static const char* const Skipped[] = {
    "NtGetTickCount",
    "NtCurrentTeb",
    "NtdllDefWindowProc_A",
    "NtdllDefWindowProc_W",
    "NtdllDialogWndProc_A",
    "NtdllDialogWndProc_W",
  };
  for (const char* S : Skipped) {
    if (strcmp(Name, S) == 0) {
      return true;
    }
  }
  return false;
}
// ---------------------------------------------------------------------------
'''

ANCHOR = ("// Fills in the syscall numbers necessary to call *Native variants of syscalls from FEX under wine.\n"
          "void ParseWineSyscallNumbers(HMODULE NtDll) {")

OLD = "    if (Name[0] == 'N' && Name[1] == 't' && strcmp(Name, \"NtGetTickCount\") != 0) {"
NEW = "    if (Name[0] == 'N' && Name[1] == 't' && !TermuxIsNonSyscallNtExport(Name)) {"


def main(root):
    f = os.path.join(root, "Source/Windows/ARM64EC/Module.cpp")
    if not os.path.exists(f):
        print("SKIP: %s 不存在" % f)
        return 0
    src = io.open(f, encoding="utf-8", errors="replace").read()
    if MARKER in src:
        print("SKIP: wine syscall-id filter already applied")
        return 0
    if src.count(OLD) != 1:
        print("FAIL: 找不到 ParseWineSyscallNumbers 的过滤条件（命中 %d 次）" % src.count(OLD))
        return 1
    if src.count(ANCHOR) != 1:
        print("FAIL: 找不到 ParseWineSyscallNumbers 函数头（命中 %d 次）" % src.count(ANCHOR))
        return 1
    src = src.replace(ANCHOR, HELPER + "\n" + ANCHOR)
    src = src.replace(OLD, NEW)
    io.open(f, "w", encoding="utf-8", newline="").write(src)
    print("OK: wine syscall-id filter patched (skip Ntdll*WindowProc_*/NtCurrentTeb)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
