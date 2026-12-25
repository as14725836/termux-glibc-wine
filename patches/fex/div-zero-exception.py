#!/usr/bin/env python3
import io
import os
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "/opt/fex-src"


def read(path):
    return io.open(os.path.join(ROOT, path), encoding="utf-8", errors="replace").read()


def write(path, text):
    io.open(os.path.join(ROOT, path), "w", encoding="utf-8", newline="").write(text)


def patch_once(path, old, new, desc):
    s = read(path)
    if new in s:
        print("  %s 已应用" % desc)
        return
    if old not in s:
        print("::error::%s 找不到锚点（%s）" % (desc, path))
        sys.exit(1)
    write(path, s.replace(old, new, 1))
    print("  %s 已应用（%s）" % (desc, path))


# 1) Add FAULT_SIGFPE to FEXCore::Core::SignalNumber.
p = "FEXCore/include/FEXCore/Core/SignalDelegator.h"
s = read(p)
if "FAULT_SIGFPE" in s:
    print("  FAULT_SIGFPE 已存在")
else:
    old = """    FAULT_SIGSEGV = SIGSEGV,
    FAULT_SIGTRAP = SIGTRAP,
    FAULT_SIGILL = SIGILL,
#else
    FAULT_SIGSEGV = 11,
    FAULT_SIGTRAP = 5,
    FAULT_SIGILL = 4,
#endif"""
    new = """    FAULT_SIGSEGV = SIGSEGV,
    FAULT_SIGTRAP = SIGTRAP,
    FAULT_SIGILL = SIGILL,
    FAULT_SIGFPE = SIGFPE,
#else
    FAULT_SIGSEGV = 11,
    FAULT_SIGTRAP = 5,
    FAULT_SIGILL = 4,
    FAULT_SIGFPE = 8,
#endif"""
    if old not in s:
        print("::error::SignalDelegator.h FAULT_SIG 锚点不存在")
        sys.exit(1)
    write(p, s.replace(old, new, 1))
    print("  SignalDelegator.h 增加 FAULT_SIGFPE")

# 2) Map FAULT_SIGFPE to EXCEPTION_INT_DIVIDE_BY_ZERO on Windows.
#    Both the synchronous-fault reconstruction path and the guest-exception path
#    must understand FAULT_SIGFPE.
p = "Source/Windows/Common/Exception.h"
if "ReconstructExceptionRecordFromSynchronousFault" in read(p):
    patch_once(
        p,
        """  switch (Fault.Signal) {
  case FEXCore::Core::FAULT_SIGILL: Record.ExceptionCode = EXCEPTION_ILLEGAL_INSTRUCTION; break;""",
        """  switch (Fault.Signal) {
  case FEXCore::Core::FAULT_SIGFPE: Record.ExceptionCode = EXCEPTION_INT_DIVIDE_BY_ZERO; break;
  case FEXCore::Core::FAULT_SIGILL: Record.ExceptionCode = EXCEPTION_ILLEGAL_INSTRUCTION; break;""",
        "Windows ReconstructExceptionRecordFromSynchronousFault 映射 FAULT_SIGFPE",
    )
patch_once(
    p,
    """  switch (Fault.Signal) {
  case FEXCore::Core::FAULT_SIGILL: Dst.ExceptionCode = EXCEPTION_ILLEGAL_INSTRUCTION; return Dst;""",
    """  switch (Fault.Signal) {
  case FEXCore::Core::FAULT_SIGFPE: Dst.ExceptionCode = EXCEPTION_INT_DIVIDE_BY_ZERO; return Dst;
  case FEXCore::Core::FAULT_SIGILL: Dst.ExceptionCode = EXCEPTION_ILLEGAL_INSTRUCTION; return Dst;""",
    "Windows HandleGuestException 映射 FAULT_SIGFPE",
)

# 3) Validate that JIT Break routes Op->Reason.Signal generically.
#    (Newer FEX arm64ec branches no longer have the per-signal SIGILL switch.)
p = "FEXCore/Source/Interface/Core/JIT/MiscOps.cpp"
s = read(p)
if ".Signal = Op->Reason.Signal" in s and "Pointers.GuestSignal_SynchronousFault" in s:
    print("  JIT Break 已通用路由 Signal（无需补丁）")
elif ".Signal = Op->Reason.Signal" in s and "switch (Op->Reason.Signal)" in s:
    # Legacy Windows: use the SIGILL host stub; Fault.Signal retains SIGFPE.
    patch_once(
        p,
        """  switch (Op->Reason.Signal) {
  case Core::FAULT_SIGILL:
    ldr(TMP1, STATE, offsetof(FEXCore::Core::CpuStateFrame, Pointers.GuestSignal_SIGILL));""",
        """  switch (Op->Reason.Signal) {
  case Core::FAULT_SIGFPE:
  case Core::FAULT_SIGILL:
    ldr(TMP1, STATE, offsetof(FEXCore::Core::CpuStateFrame, Pointers.GuestSignal_SIGILL));""",
        "JIT Break 路由 FAULT_SIGFPE",
    )

else:
    print("::error::JIT Break 不是预期的通用信号路由（%s）" % p)
    sys.exit(1)

# 4) Declare the divisor-zero helper.
p = "FEXCore/Source/Interface/Core/OpcodeDispatcher.h"
patch_once(
    p,
    """  void DIVOp(OpcodeArgs);
  void IDIVOp(OpcodeArgs);""",
    """  void DIVOp(OpcodeArgs);
  void IDIVOp(OpcodeArgs);
  void CheckDivisorZero(OpcodeArgs, Ref Divisor, OpSize Size);""",
    "OpcodeDispatcher.h 声明 CheckDivisorZero",
)

# 5) Emit a conditional fault block before unsigned/signed division.
p = "FEXCore/Source/Interface/Core/OpcodeDispatcher.cpp"
helper = """void OpDispatchBuilder::CheckDivisorZero(OpcodeArgs, Ref Divisor, OpSize Size) {
  Ref Check = Divisor;
  switch (Size) {
  case OpSize::i8Bit: Check = _Bfe(OpSize::i32Bit, 8, 0, Divisor); break;
  case OpSize::i16Bit: Check = _Bfe(OpSize::i32Bit, 16, 0, Divisor); break;
  case OpSize::i32Bit: Check = _Bfe(OpSize::i32Bit, 32, 0, Divisor); break;
  default: break;
  }

  // Materialize deferred flags before the CFG split, DIV/IDIV must preserve them.
  CalculateDeferredFlags();

  auto CurrentBlock = GetCurrentBlock();
  auto CondJump_ = CondJump(Check, CondClass::EQ);
  auto FaultBlock = CreateNewCodeBlockAtEnd();
  SetTrueJumpTarget(CondJump_, FaultBlock);
  auto ContinueBlock = CreateNewCodeBlockAfter(CurrentBlock);
  SetFalseJumpTarget(CondJump_, ContinueBlock);

  SetCurrentCodeBlock(FaultBlock);
  StartNewBlock();
  const auto GPRSize = GetGPROpSize();
  _StoreContextGPR(GPRSize, GetRelocatedPC(Op, -Op->InstSize), offsetof(FEXCore::Core::CPUState, rip));
  Break(FEXCore::IR::BreakDefinition {
    .ErrorRegister = 0,
    .Signal = SIGFPE,
    .TrapNumber = X86State::X86_TRAPNO_DE,
    .si_code = 1, // FPE_INTDIV
  }, GetRelocatedPC(Op, -Op->InstSize));

  SetCurrentCodeBlock(ContinueBlock);
  StartNewBlock();
}

"""

# Older IR Break takes only the fault descriptor, with RIP stored above.
if "Break(BreakDefinition);" in read(p):
    helper = helper.replace("}, GetRelocatedPC(Op, -Op->InstSize));", "});")
if "CheckDivisorZero(OpcodeArgs, Ref Divisor, OpSize Size) {" not in read(p):
    s = read(p)
    anchor = "void OpDispatchBuilder::DIVOp(OpcodeArgs) {"
    if anchor not in s:
        print("::error::OpcodeDispatcher.cpp 找不到 DIVOp 锚点")
        sys.exit(1)
    s = s.replace(anchor, helper + anchor, 1)
    write(p, s)
    print("  OpcodeDispatcher.cpp 增加 CheckDivisorZero 实现")
else:
    print("  CheckDivisorZero 实现已存在")

s = read(p)
# Insert call in DIVOp after the 64-bit mode check.
old_div = """  if (Size == OpSize::i64Bit && !Is64BitMode) {
    LogMan::Msg::EFmt("Doesn't exist in 32bit mode");
    DecodeFailure = true;
    return;
  }

  Ref Quotient = _AllocateGPR(true);
  Ref Remainder = _AllocateGPR(true);

  if (Size == OpSize::i8Bit) {
    Ref Src1 = LoadGPRRegister(X86State::REG_RAX, OpSize::i16Bit);"""
new_div = """  if (Size == OpSize::i64Bit && !Is64BitMode) {
    LogMan::Msg::EFmt("Doesn't exist in 32bit mode");
    DecodeFailure = true;
    return;
  }

  CheckDivisorZero(Op, Divisor, Size);

  Ref Quotient = _AllocateGPR(true);
  Ref Remainder = _AllocateGPR(true);

  if (Size == OpSize::i8Bit) {
    Ref Src1 = LoadGPRRegister(X86State::REG_RAX, OpSize::i16Bit);"""
if new_div not in s:
    if old_div not in s:
        print("::error::OpcodeDispatcher.cpp DIVOp 调用锚点不存在")
        sys.exit(1)
    s = s.replace(old_div, new_div, 1)
    print("  DIVOp 插入 CheckDivisorZero 调用")
else:
    print("  DIVOp CheckDivisorZero 调用已存在")

# Insert call in IDIVOp after the 64-bit mode check.
old_idiv = """  if (Size == OpSize::i64Bit && !Is64BitMode) {
    LogMan::Msg::EFmt("Doesn't exist in 32bit mode");
    DecodeFailure = true;
    return;
  }

  Ref Quotient = _AllocateGPR(true);
  Ref Remainder = _AllocateGPR(true);

  if (Size == OpSize::i8Bit) {
    Ref Src1 = LoadGPRRegister(X86State::REG_RAX);
    Src1 = _Sbfe(OpSize::i64Bit, 16, 0, Src1);"""
new_idiv = """  if (Size == OpSize::i64Bit && !Is64BitMode) {
    LogMan::Msg::EFmt("Doesn't exist in 32bit mode");
    DecodeFailure = true;
    return;
  }

  CheckDivisorZero(Op, Divisor, Size);

  Ref Quotient = _AllocateGPR(true);
  Ref Remainder = _AllocateGPR(true);

  if (Size == OpSize::i8Bit) {
    Ref Src1 = LoadGPRRegister(X86State::REG_RAX);
    Src1 = _Sbfe(OpSize::i64Bit, 16, 0, Src1);"""
if new_idiv not in s:
    if old_idiv not in s:
        print("::error::OpcodeDispatcher.cpp IDIVOp 调用锚点不存在")
        sys.exit(1)
    s = s.replace(old_idiv, new_idiv, 1)
    print("  IDIVOp 插入 CheckDivisorZero 调用")
else:
    print("  IDIVOp CheckDivisorZero 调用已存在")

write(p, s)

# Validate all edits are present.
assert "FAULT_SIGFPE" in read("FEXCore/include/FEXCore/Core/SignalDelegator.h")
assert "FAULT_SIGFPE" in read("Source/Windows/Common/Exception.h")
assert ".Signal = Op->Reason.Signal" in read("FEXCore/Source/Interface/Core/JIT/MiscOps.cpp")
assert read(p).count("CheckDivisorZero(Op, Divisor, Size);") == 2
print("FEX DIV0->#DE 补丁应用成功")
