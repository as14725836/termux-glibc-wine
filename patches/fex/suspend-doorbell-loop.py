#!/usr/bin/env python3
"""Bound FEX WOW64's suspend-doorbell NtContinue retry loop.

Older Wine ARM64 builds can leave SuspendDoorbell set after NtContinue returns
to the RtlCaptureContext call site in UnlockJITContext().  FEX then captures the
same native context and calls NtContinue again forever, which appears as a
thread that only logs NtContinue while the guest stops making progress.

Keep the normal cooperative-suspend hand-off intact.  Only after the same
thread has repeatedly returned to this helper without Wine consuming the
doorbell, clear the stale value so execution can continue.

The retry counter lives in FEX's per-thread FrontendThreadData.  Do not use a
C++ thread_local here: MinGW lowers it to TEB->ThreadLocalStoragePointer, which
can be null in Wine threads and caused an immediate null dereference at every
UnlockJITContext() call.

Usage: python3 suspend-doorbell-loop.py <fex-source-root>
"""
import io
import os
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "/opt/fex-src"
REL = "Source/Windows/WOW64/Module.cpp"
FUNCTION_MARKER = "FEX_STALE_SUSPEND_DOORBELL_GUARD"
FIELD_MARKER = "FEX_STALE_SUSPEND_DOORBELL_RETRIES"


def read(path):
    with io.open(os.path.join(ROOT, path), encoding="utf-8", errors="replace") as handle:
        return handle.read()


def write(path, text):
    with io.open(os.path.join(ROOT, path), "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


source = read(REL)

field_old = """struct FrontendThreadData {
  FEX::Windows::ScopedHandle ThreadHandle;
  EXCEPTION_RECORD TmpRecord {};
  bool InLockedRWXRead {};
  CHPE_V2_CPU_AREA_INFO CpuArea {};
"""

field_new = """struct FrontendThreadData {
  FEX::Windows::ScopedHandle ThreadHandle;
  EXCEPTION_RECORD TmpRecord {};
  bool InLockedRWXRead {};
  // FEX_STALE_SUSPEND_DOORBELL_RETRIES
  uint32_t SuspendDoorbellRetries {};
  CHPE_V2_CPU_AREA_INFO CpuArea {};
"""

if FIELD_MARKER not in source:
    if field_old not in source:
        print("::error::FrontendThreadData anchor not found in %s" % REL)
        sys.exit(1)
    source = source.replace(field_old, field_new, 1)
    print("  added per-thread suspend-doorbell retry counter to FrontendThreadData")

old = """void UnlockJITContext() {
  CHPE_V2_CPU_AREA_INFO* CpuArea = GetTLS().CpuArea();
  CpuArea->InSimulation = 0;
  if (*CpuArea->SuspendDoorbell) {
    CONTEXT ResumeContext;
    RtlCaptureContext(&ResumeContext);
    if (*CpuArea->SuspendDoorbell) {
      NtContinue(&ResumeContext, FALSE);
    }
  }
}
"""

new = """void UnlockJITContext() {
  CHPE_V2_CPU_AREA_INFO* CpuArea = GetTLS().CpuArea();
  CpuArea->InSimulation = 0;

  // FEX_STALE_SUSPEND_DOORBELL_GUARD
  // NtContinue normally consumes a pending cooperative suspend and does not
  // return here. Some Wine ARM64 builds can return to the captured context
  // without clearing the doorbell, causing an endless NtContinue loop at this
  // exact native PC. Preserve the normal hand-off, but bound the retries and
  // discard a stale doorbell so the guest can make progress.
  //
  // Keep this state in FEX's own FrontendThreadData. A native thread_local
  // would be lowered to TEB->ThreadLocalStoragePointer and can fault in Wine.
  auto* ThreadState = GetTLS().ThreadState();
  auto* FrontendData = GetFrontendThreadData(ThreadState);
  if (*CpuArea->SuspendDoorbell) {
    CONTEXT ResumeContext;
    RtlCaptureContext(&ResumeContext);
    if (*CpuArea->SuspendDoorbell) {
      if (++FrontendData->SuspendDoorbellRetries <= 3) {
        NtContinue(&ResumeContext, FALSE);
      }
      LogMan::Msg::EFmt("FEX: stale WOW64 suspend doorbell after {} NtContinue retries; clearing it",
                        FrontendData->SuspendDoorbellRetries);
      *CpuArea->SuspendDoorbell = 0;
      FrontendData->SuspendDoorbellRetries = 0;
    }
  } else {
    FrontendData->SuspendDoorbellRetries = 0;
  }
}
"""

if FUNCTION_MARKER in source:
    # Upgrade a previously patched source (idempotent for local iterations).
    start = source.index("void UnlockJITContext() {")
    end = source.index("\nbool HandleSuspendInterrupt", start)
    source = source[:start] + new + source[end:]
    print("  upgraded existing WOW64 suspend-doorbell guard to per-thread FEX state")
else:
    if old not in source:
        print("::error::UnlockJITContext anchor not found in %s" % REL)
        sys.exit(1)
    source = source.replace(old, new, 1)
    print("  WOW64 UnlockJITContext stale suspend-doorbell guard applied")

if FIELD_MARKER not in source or FUNCTION_MARKER not in source:
    print("::error::suspend-doorbell patch verification failed")
    sys.exit(1)
guard = source[source.index("void UnlockJITContext() {"):source.index("\nbool HandleSuspendInterrupt")]
if "static thread_local" in guard:
    print("::error::suspend-doorbell guard still contains thread_local")
    sys.exit(1)

write(REL, source)
print("FEX suspend-doorbell loop guard applied successfully")