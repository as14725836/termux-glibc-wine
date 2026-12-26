#!/usr/bin/env python3
"""[Termux patch] 让 FEX 对每条 x86 指令都发出 _GuestOpcode RIP 表项。

SEH 异常处理里 guest RIP 只能靠 RestoreRIPFromHostPC() 用 block 内的
RIP 表回推；而 Core.cpp 里的 RIP 表项只在
`ExtendedDebugInfo || CanHaveSideEffects(...)` 时才发出，
ExtendedDebugInfo 来自 Config.GDBSymbols()。GDBSymbols 需要
ENABLE_GDB_SYMBOLS 编译开关（GDBJIT.cpp 里未编入会 ERROR_AND_DIE），
所以实际构建里基本拿不到精确 RIP。

这里把 GenerateIR 的 ExtendedDebugInfo 参数固定为 true，
使每条指令都有一条 RIP 表项，异常里看到的 RIP 才是真正出错的那条指令。
"""
import re
import sys
import pathlib

root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/opt/fex-src")
core = root / "FEXCore/Source/Interface/Core/Core.cpp"
if not core.is_file():
    print(f"ERROR: not found: {core}")
    sys.exit(1)

src = core.read_text()
MARK = "/* termux-precise-rip */"
if MARK in src:
    print("precise-fault-rip patch already applied")
    sys.exit(0)

pat = re.compile(
    r"(GenerateIR\(\s*Thread\s*,\s*GuestRIP\s*,\s*)Config\.GDBSymbols\(\)(\s*,\s*MaxInst\s*\)\s*;)"
)
new_src, n = pat.subn(r"\1true\2 " + MARK, src)
if n != 1:
    print(f"ERROR: expected exactly 1 GenerateIR(Thread, GuestRIP, ...) match, got {n}")
    sys.exit(1)

core.write_text(new_src)
print("Applied termux precise-fault-rip patch: ExtendedDebugInfo -> true")
