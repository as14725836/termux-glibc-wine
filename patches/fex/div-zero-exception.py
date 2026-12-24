#!/usr/bin/env python3
import io
import os
import re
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
else:
    print("::error::JIT Break 不是预期的通用信号路由（%s）" % p)
    sys.exit(1)

# 4) Declare the division fault helper.
p = "FEXCore/Source/Interface/Core/OpcodeDispatcher.h"
patch_once(
    p,
    """  void DIVOp(OpcodeArgs);
  void IDIVOp(OpcodeArgs);""",
    """  void DIVOp(OpcodeArgs);
  void IDIVOp(OpcodeArgs);
  void CheckDivisionFault(OpcodeArgs, Ref Divisor, OpSize Size, bool Signed);""",
    "OpcodeDispatcher.h 声明 CheckDivisionFault",
)
# 5) Emit conditional #DE fault blocks before unsigned/signed division.
#    x86 raises #DE for a zero divisor and for a quotient that is too large.
#    ARM64 udiv/sdiv does not trap, so both cases are checked explicitly.
p = "FEXCore/Source/Interface/Core/OpcodeDispatcher.cpp"
helper = r"""void OpDispatchBuilder::CheckDivisionFault(OpcodeArgs, Ref Divisor, OpSize Size, bool Signed) {
  // Materialize deferred flags before the CFG split, DIV/IDIV must preserve them.
  CalculateDeferredFlags();

  auto Flag = [this](CondClass Cond, Ref LHS, Ref RHS) {
    return _Select(OpSize::i64Bit, OpSize::i64Bit, Cond, LHS, RHS, Constant(1), Constant(0));
  };

  Ref DivMasked = Divisor;
  switch (Size) {
  case OpSize::i8Bit: DivMasked = _Bfe(OpSize::i64Bit, 8, 0, Divisor); break;
  case OpSize::i16Bit: DivMasked = _Bfe(OpSize::i64Bit, 16, 0, Divisor); break;
  case OpSize::i32Bit: DivMasked = _Bfe(OpSize::i64Bit, 32, 0, Divisor); break;
  default: break;
  }

  // x86 #DE is raised for a zero divisor, and for a quotient that does not fit
  // into the destination width. ARM64 division only produces the low bits of
  // the quotient, so both conditions need to be checked before the division.
  Ref Fault = Flag(CondClass::EQ, DivMasked, Constant(0));

  if (!Signed) {
    // For unsigned DIV the quotient overflows iff the high half of the dividend
    // is greater than or equal to the divisor.
    Ref Upper = Constant(0);
    switch (Size) {
    case OpSize::i8Bit:
      // AX is the 16-bit dividend, AH is the high half.
      Upper = _Bfe(OpSize::i64Bit, 8, 8, LoadGPRRegister(X86State::REG_RAX));
      break;
    case OpSize::i16Bit:
      Upper = _Bfe(OpSize::i64Bit, 16, 0, LoadGPRRegister(X86State::REG_RDX));
      break;
    case OpSize::i32Bit:
      Upper = _Bfe(OpSize::i64Bit, 32, 0, LoadGPRRegister(X86State::REG_RDX));
      break;
    case OpSize::i64Bit:
      Upper = LoadGPRRegister(X86State::REG_RDX);
      break;
    default: break;
    }

    Fault = _Or(OpSize::i64Bit, Fault, Flag(CondClass::UGE, Upper, DivMasked));
  } else {
    // For signed IDIV, compute |dividend| and |divisor| without overflowing.
    // A positive quotient overflows at 2^(N-1) * |divisor|, a negative
    // quotient at (2^(N-1) + 1) * |divisor|.
    if (Size == OpSize::i64Bit) {
      // 64-bit IDIV has a 128-bit RDX:RAX dividend. Compare the 128-bit
      // magnitudes directly instead of attempting a 64-bit multiplication.
      Ref Low = LoadGPRRegister(X86State::REG_RAX);
      Ref High = LoadGPRRegister(X86State::REG_RDX);
      Ref SignD = _Ashr(OpSize::i64Bit, High, Constant(63));

      Ref NegLow = _Sub(OpSize::i64Bit, Constant(0), Low);
      Ref NegHigh = _Sub(OpSize::i64Bit, Constant(0), High);
      Ref LowNonZero = Flag(CondClass::NEQ, Low, Constant(0));
      Ref Borrow = _And(OpSize::i64Bit, LowNonZero, SignD);
      Ref AbsLow = _Select(OpSize::i64Bit, OpSize::i64Bit, CondClass::EQ, SignD, Constant(0), Low, NegLow);
      Ref HighBase = _Select(OpSize::i64Bit, OpSize::i64Bit, CondClass::EQ, SignD, Constant(0), High, NegHigh);
      Ref AbsHigh = _Sub(OpSize::i64Bit, HighBase, Borrow);

      Ref SignDiv = _Ashr(OpSize::i64Bit, DivMasked, Constant(63));
      Ref AbsDiv = _Sub(OpSize::i64Bit, _Xor(OpSize::i64Bit, DivMasked, SignDiv), SignDiv);
      Ref DifferentSign = _Xor(OpSize::i64Bit, SignD, SignDiv);

      // Threshold = (2^63 + (different signs ? 1 : 0)) * |divisor|
      // represented as a 128-bit value. 2^63 * |divisor| is |divisor| << 63.
      Ref ThresholdHigh = _Lshr(OpSize::i64Bit, AbsDiv, Constant(1));
      Ref ThresholdLowBase = _Lshl(OpSize::i64Bit, AbsDiv, Constant(63));
      Ref Extra = _And(OpSize::i64Bit, AbsDiv, DifferentSign);
      Ref ThresholdLow = _Add(OpSize::i64Bit, ThresholdLowBase, Extra);
      Ref Carry = Flag(CondClass::ULT, ThresholdLow, ThresholdLowBase);
      ThresholdHigh = _Add(OpSize::i64Bit, ThresholdHigh, Carry);

      Ref HighGT = Flag(CondClass::UGT, AbsHigh, ThresholdHigh);
      Ref HighEQ = Flag(CondClass::EQ, AbsHigh, ThresholdHigh);
      Ref LowGE = Flag(CondClass::UGE, AbsLow, ThresholdLow);
      Ref Overflows = _Or(OpSize::i64Bit, HighGT, _And(OpSize::i64Bit, HighEQ, LowGE));
      Fault = _Or(OpSize::i64Bit, Fault, Overflows);
    } else {
      unsigned Bits = 0;
      Ref Dividend = Constant(0);
      switch (Size) {
      case OpSize::i8Bit: {
        Bits = 8;
        // AX is the 16-bit dividend; sign extend it to 64 bits.
        Dividend = _Sbfe(OpSize::i64Bit, 16, 0, LoadGPRRegister(X86State::REG_RAX));
        break;
      }
      case OpSize::i16Bit: {
        Bits = 16;
        Ref Low = _Bfe(OpSize::i64Bit, 16, 0, LoadGPRRegister(X86State::REG_RAX));
        Ref High = _Bfe(OpSize::i64Bit, 16, 0, LoadGPRRegister(X86State::REG_RDX));
        Ref Combined = _Or(OpSize::i64Bit, Low, _Lshl(OpSize::i64Bit, High, Constant(16)));
        Dividend = _Sbfe(OpSize::i64Bit, 32, 0, Combined);
        break;
      }
      case OpSize::i32Bit: {
        Bits = 32;
        Ref Low = _Bfe(OpSize::i64Bit, 32, 0, LoadGPRRegister(X86State::REG_RAX));
        Ref High = _Bfe(OpSize::i64Bit, 32, 0, LoadGPRRegister(X86State::REG_RDX));
        Dividend = _Or(OpSize::i64Bit, Low, _Lshl(OpSize::i64Bit, High, Constant(32)));
        break;
      }
      default: break;
      }

      Ref DivSigned = _Sbfe(OpSize::i64Bit, Bits, 0, DivMasked);
      Ref SignD = _Ashr(OpSize::i64Bit, Dividend, Constant(63));
      Ref SignDiv = _Ashr(OpSize::i64Bit, DivSigned, Constant(63));
      Ref AbsD = _Sub(OpSize::i64Bit, _Xor(OpSize::i64Bit, Dividend, SignD), SignD);
      Ref AbsDiv = _Sub(OpSize::i64Bit, _Xor(OpSize::i64Bit, DivSigned, SignDiv), SignDiv);
      Ref DifferentSign = _Xor(OpSize::i64Bit, SignD, SignDiv);

      Ref ThresholdBase = _UMul(OpSize::i64Bit, AbsDiv, Constant(1ULL << (Bits - 1)));
      Ref Extra = _And(OpSize::i64Bit, AbsDiv, DifferentSign);
      Ref Threshold = _Add(OpSize::i64Bit, ThresholdBase, Extra);
      Fault = _Or(OpSize::i64Bit, Fault, Flag(CondClass::UGE, AbsD, Threshold));
    }
  }

  auto CurrentBlock = GetCurrentBlock();
  auto CondJump_ = CondJump(Fault, CondClass::NEQ);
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
if "void OpDispatchBuilder::CheckDivisionFault(OpcodeArgs, Ref Divisor, OpSize Size, bool Signed) {" not in read(p):
    s = read(p)
    anchor = "void OpDispatchBuilder::DIVOp(OpcodeArgs) {"
    if anchor not in s:
        print("::error::OpcodeDispatcher.cpp 找不到 DIVOp 锚点")
        sys.exit(1)
    s = s.replace(anchor, helper + anchor, 1)
    write(p, s)
    print("  OpcodeDispatcher.cpp 增加 CheckDivisionFault 实现")
else:
    print("  CheckDivisionFault 实现已存在")
s = read(p)
def insert_call_after_mode_check(func_name, call_line):
    global s
    func_anchor = "void OpDispatchBuilder::%s(OpcodeArgs) {" % func_name
    start = s.find(func_anchor)
    if start < 0:
        print("::error::OpcodeDispatcher.cpp 找不到 %s" % func_name)
        sys.exit(1)
    next_func = s.find("\nvoid OpDispatchBuilder::", start + 1)
    if next_func < 0:
        next_func = len(s)
    body = s[start:next_func]
    if call_line in body:
        print("  %s %s 调用已存在" % (func_name, call_line.split('(')[0].strip()))
        return
    pat = re.compile(r"(if \(Size == OpSize::i64Bit && !Is64BitMode\) \{.*?\n  \}\n)", re.S)
    m = pat.search(body)
    if not m:
        print("::error::OpcodeDispatcher.cpp %s 64-bit mode check 锚点不存在" % func_name)
        sys.exit(1)
    insert_pos = start + m.end()
    s = s[:insert_pos] + "\n  %s\n" % call_line + s[insert_pos:]
    print("  %s 插入 %s" % (func_name, call_line.split('(')[0].strip()))
insert_call_after_mode_check("DIVOp", "CheckDivisionFault(Op, Divisor, Size, false);")
insert_call_after_mode_check("IDIVOp", "CheckDivisionFault(Op, Divisor, Size, true);")
write(p, s)
# Validate all edits are present.
assert "FAULT_SIGFPE" in read("FEXCore/include/FEXCore/Core/SignalDelegator.h")
assert "FAULT_SIGFPE" in read("Source/Windows/Common/Exception.h")
assert ".Signal = Op->Reason.Signal" in read("FEXCore/Source/Interface/Core/JIT/MiscOps.cpp")
assert "CheckDivisionFault(Op, Divisor, Size, false);" in read(p)
assert "CheckDivisionFault(Op, Divisor, Size, true);" in read(p)
print("FEX DIV/IDIV -> #DE（除零 + 商溢出）补丁应用成功")
