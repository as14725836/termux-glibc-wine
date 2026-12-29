#!/usr/bin/env python3
# ---- [Termux patch] x86 DIV/IDIV 64 位路径：目标寄存器与（已 kill 的）源寄存器别名安全 ----
#
# 背景（32 位游戏在 FEX 下崩在 0x14011DC3B 的根因）：
#   RegisterAllocationPass 会先把本指令被 kill 的源寄存器放回空闲池，再给目标寄存器
#   分配编号最小的空闲寄存器（countr_zero(Available)），所以 OutQuotient / OutRemainder
#   完全可能被分配到 Lower / Divisor 用的那同一个宿主寄存器。
#   JIT 里 64 位除法是两步：
#       udiv  Quotient, Lower, Divisor
#       msub  Remainder, Quotient, Divisor, Lower
#   一旦 Quotient 落了 Divisor 的寄存器，第二步的除数就已经被商覆盖，余数算成
#   r = Lower - q*q（q=1 时就是 key-1），查表索引偏移 -> 解引用垃圾指针崩溃。
#   这里改成先算到 scratch 寄存器（TMP1..TMP4）再搬回 Quotient/Remainder，
#   不再依赖“目标 != 源”的隐含前提。
import io
import os
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "/opt/fex-src"
PATH = "FEXCore/Source/Interface/Core/JIT/ALUOps.cpp"


def read(path):
    return io.open(os.path.join(ROOT, path), encoding="utf-8", errors="replace").read()


def write(path, text):
    io.open(os.path.join(ROOT, path), "w", encoding="utf-8", newline="").write(text)


def sub_once(text, old, new, desc):
    if new in text:
        print("  %s 已应用" % desc)
        return text
    if old not in text:
        print("::error::%s 找不到锚点" % desc)
        sys.exit(1)
    if text.count(old) != 1:
        print("::error::%s 锚点命中 %d 次（应为 1 次）" % (desc, text.count(old)))
        sys.exit(1)
    print("  %s 已应用" % desc)
    return text.replace(old, new, 1)


s = read(PATH)

# 1) Div / Upper == invalid（8/16 位会先把 Lower/Divisor 符号扩展进 TMP1/TMP2 -> 只能用 TMP3/TMP4）
s = sub_once(
    s,
    "    sdiv(EmitSize, Quotient, Lower, Divisor);\n"
    "    msub(EmitSize, Remainder, Quotient, Divisor, Lower);\n"
    "    return;\n",
    "    // Lower/Divisor may alias Quotient/Remainder (killed sources) or be\n"
    "    // TMP1/TMP2 from the sign extension above -> use TMP3/TMP4 as scratch.\n"
    "    sdiv(EmitSize, TMP3, Lower, Divisor);\n"
    "    msub(EmitSize, TMP4, TMP3, Divisor, Lower);\n"
    "    mov(EmitSize, Quotient, TMP3);\n"
    "    mov(EmitSize, Remainder, TMP4);\n"
    "    return;\n",
    "Div(Upper=invalid) 别名安全",
)

# 2) Div / i64 的 Only64Bit 分支
s = sub_once(
    s,
    "    (void)Bind(&Only64Bit);\n"
    "    // 64-Bit only\n"
    "    {\n"
    "      sdiv(EmitSize, Quotient, Lower, Divisor);\n"
    "      msub(EmitSize, Remainder, Quotient, Divisor, Lower);\n"
    "    }\n",
    "    (void)Bind(&Only64Bit);\n"
    "    // 64-Bit only\n"
    "    {\n"
    "      // Signed variant of the alias-safe 64-bit divide.\n"
    "      sdiv(EmitSize, TMP1, Lower, Divisor);\n"
    "      msub(EmitSize, TMP2, TMP1, Divisor, Lower);\n"
    "      mov(EmitSize, Quotient, TMP1);\n"
    "      mov(EmitSize, Remainder, TMP2);\n"
    "    }\n",
    "Div(i64 Only64Bit) 别名安全",
)

# 3) UDiv / Upper == invalid
s = sub_once(
    s,
    "    udiv(EmitSize, Quotient, Lower, Divisor);\n"
    "    msub(EmitSize, Remainder, Quotient, Divisor, Lower);\n"
    "    return;\n",
    "    // Quotient/Remainder may be assigned the same host registers as the\n"
    "    // killed Lower/Divisor sources -> compute into TMP3/TMP4 first.\n"
    "    udiv(EmitSize, TMP3, Lower, Divisor);\n"
    "    msub(EmitSize, TMP4, TMP3, Divisor, Lower);\n"
    "    mov(EmitSize, Quotient, TMP3);\n"
    "    mov(EmitSize, Remainder, TMP4);\n"
    "    return;\n",
    "UDiv(Upper=invalid) 别名安全",
)

# 4) UDiv / i64 的 Only64Bit 分支
s = sub_once(
    s,
    "    (void)Bind(&Only64Bit);\n"
    "    // 64-Bit only\n"
    "    {\n"
    "      udiv(EmitSize, Quotient, Lower, Divisor);\n"
    "      msub(EmitSize, Remainder, Quotient, Divisor, Lower);\n"
    "    }\n",
    "    (void)Bind(&Only64Bit);\n"
    "    // 64-Bit only\n"
    "    {\n"
    "      // Quotient/Remainder can alias the killed Lower/Divisor registers;\n"
    "      // divide in scratch registers so the msub still sees the originals.\n"
    "      udiv(EmitSize, TMP1, Lower, Divisor);\n"
    "      msub(EmitSize, TMP2, TMP1, Divisor, Lower);\n"
    "      mov(EmitSize, Quotient, TMP1);\n"
    "      mov(EmitSize, Remainder, TMP2);\n"
    "    }\n",
    "UDiv(i64 Only64Bit) 别名安全",
)

write(PATH, s)

t = read(PATH)
assert t.count("udiv(EmitSize, TMP1, Lower, Divisor);") == 1
assert t.count("udiv(EmitSize, TMP3, Lower, Divisor);") == 1
assert t.count("sdiv(EmitSize, TMP1, Lower, Divisor);") == 1
assert t.count("sdiv(EmitSize, TMP3, Lower, Divisor);") == 1
print("FEX DIV 别名安全补丁应用成功")
