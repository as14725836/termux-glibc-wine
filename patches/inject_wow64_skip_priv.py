#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wow64: deliver EXCEPTION_PRIV_INSTRUCTION to the 32-bit guest SEH handler
first, and only step over the faulting instruction when the very same fault
keeps repeating without making any progress.

Background
----------
Some packers (Themida) execute privileged instructions (cli/sti/hlt/in/out/
mov crX,drX) from 32-bit ring3 and rely on their own SEH handler to step over
them.  Under Wine's experimental wow64 the GPF (code 0x0d) is converted to
EXCEPTION_PRIV_INSTRUCTION, dispatched to 32-bit SEH, but in some cases the
adjusted context is not written back -> the same instruction faults again ->
infinite loop (wow64cpu.dll + 0x1110 repeating).

The previous version of this injector skipped *every* privileged instruction
without ever calling the guest exception dispatcher.  Protectors that expect
the exception (e.g. the Azure / kDays loader: it executes dozens of distinct
privileged instructions and inspects the SEH result) then take the "no
exception = debugger/VM" path and abort with an error dialog.

What this injector does now
---------------------------
Wow64PassExceptionToGuest() still dispatches EXCEPTION_PRIV_INSTRUCTION to the
32-bit guest as Windows does.  A tiny per-thread tracker remembers the last
faulting instruction (Eip + integer registers); only when that exact state
faults more than WOW64_PRIV_SKIP_LIMIT times in a row (i.e. the handler made
no progress) is the instruction stepped over and execution resumed.

Usage: python3 inject_wow64_skip_priv.py <wine-src-root>
Prints injected / already / skip as the last line.
"""

import os
import sys

REL = os.path.join("dlls", "wow64", "syscall.c")
MARKER = "wow64_priv_should_skip"
OLD_MARKER = "wow64_skip_priv_instruction"

HELPER = r"""
/* Wine hack: deliver ring3 privileged-instruction faults to the guest SEH
 * handler, stepping over the instruction only when it keeps re-faulting at the
 * very same address with unchanged registers (packers like Themida). */
#define WOW64_PRIV_SKIP_SLOTS 8
#define WOW64_PRIV_SKIP_LIMIT 4

struct wow64_priv_skip_state
{
    DWORD        tid;
    DWORD        eip;
    DWORD        regs[8];
    unsigned int count;
};

static struct wow64_priv_skip_state wow64_priv_skip_states[WOW64_PRIV_SKIP_SLOTS];
static LONG wow64_priv_skip_lock;

static void wow64_priv_skip_lock_acquire(void)
{
    while (InterlockedCompareExchange( &wow64_priv_skip_lock, 1, 0 )) NtYieldExecution();
}

static void wow64_priv_skip_lock_release(void)
{
    InterlockedExchange( &wow64_priv_skip_lock, 0 );
}

static DWORD wow64_priv_instruction_length( const BYTE *instr, SIZE_T read )
{
    switch (instr[0])
    {
    case 0xfa: /* cli */
    case 0xfb: /* sti */
    case 0xf4: /* hlt */
    case 0x6c: case 0x6d: case 0x6e: case 0x6f: /* ins/outs */
    case 0xec: case 0xed: case 0xee: case 0xef: /* in/out dx */
        return 1;
    case 0xe4: case 0xe5: case 0xe6: case 0xe7: /* in/out imm */
        return 2;
    case 0x0f:
        if (read >= 2 && instr[1] >= 0x20 && instr[1] <= 0x23) return 3; /* mov crX/drX */
        break;
    }
    return 0;
}

/* returns TRUE if the faulting instruction must be stepped over */
static BOOL wow64_priv_should_skip( I386_CONTEXT *ctx )
{
    DWORD regs[8] = { ctx->Eax, ctx->Ebx, ctx->Ecx, ctx->Edx,
                      ctx->Esi, ctx->Edi, ctx->Ebp, ctx->Esp };
    BYTE instr[8];
    SIZE_T read = 0;
    DWORD len, tid;
    unsigned int i, slot;
    BOOL repeat, skip = FALSE;

    if (NtReadVirtualMemory( GetCurrentProcess(), (void *)(ULONG_PTR)ctx->Eip,
                             instr, sizeof(instr), &read ) || read == 0)
        return FALSE;
    if (!(len = wow64_priv_instruction_length( instr, read ))) return FALSE;

    tid = (DWORD)(ULONG_PTR)NtCurrentTeb();

    wow64_priv_skip_lock_acquire();
    for (slot = WOW64_PRIV_SKIP_SLOTS, i = 0; i < WOW64_PRIV_SKIP_SLOTS; i++)
    {
        if (wow64_priv_skip_states[i].tid == tid) { slot = i; break; }
        if (!wow64_priv_skip_states[i].tid && slot == WOW64_PRIV_SKIP_SLOTS) slot = i;
    }
    if (slot == WOW64_PRIV_SKIP_SLOTS) slot = 0;  /* recycle slot 0 */

    repeat = wow64_priv_skip_states[slot].tid == tid &&
             wow64_priv_skip_states[slot].eip == ctx->Eip &&
             !memcmp( wow64_priv_skip_states[slot].regs, regs, sizeof(regs) );

    if (repeat) wow64_priv_skip_states[slot].count++;
    else
    {
        wow64_priv_skip_states[slot].tid = tid;
        wow64_priv_skip_states[slot].eip = ctx->Eip;
        memcpy( wow64_priv_skip_states[slot].regs, regs, sizeof(regs) );
        wow64_priv_skip_states[slot].count = 1;
    }

    if (wow64_priv_skip_states[slot].count > WOW64_PRIV_SKIP_LIMIT)
    {
        ctx->Eip += len;
        wow64_priv_skip_states[slot].count = 0;
        wow64_priv_skip_states[slot].eip = 0;
        skip = TRUE;
    }
    wow64_priv_skip_lock_release();
    return skip;
}

"""

CALL = r"""
    if (ptrs->ExceptionRecord->ExceptionCode == EXCEPTION_PRIV_INSTRUCTION &&
        current_machine == IMAGE_FILE_MACHINE_I386)
    {
        I386_CONTEXT priv_ctx = { 0 };
        DWORD priv_eip;
        priv_ctx.ContextFlags = CONTEXT_I386_ALL;
        pBTCpuGetContext( GetCurrentThread(), GetCurrentProcess(), NULL, &priv_ctx );
        priv_eip = priv_ctx.Eip;
        if (wow64_priv_should_skip( &priv_ctx ))
        {
            FIXME( "wow64: privileged instr at %08lx keeps faulting, stepping over it\n", priv_eip );
            pBTCpuSetContext( GetCurrentThread(), GetCurrentProcess(), NULL, &priv_ctx );
            return;
        }
    }
"""

# the previous (unconditional skip) version of this injector, upgraded in place
OLD_HELPER_START = "/* Wine hack: step over ring3 privileged instructions used by packers. */"
OLD_HELPER_END = "    ctx->Eip += len;\n    return TRUE;\n}\n\n"
OLD_CALL_START = "    if (ptrs->ExceptionRecord->ExceptionCode == EXCEPTION_PRIV_INSTRUCTION &&"
OLD_CALL_END = "            return;\n        }\n    }\n"

FUNC_ANCHOR = "void WINAPI Wow64PassExceptionToGuest( EXCEPTION_POINTERS *ptrs )"
IF_ANCHOR = "    call_user_exception_dispatcher( &rec32, NULL, ptrs->ContextRecord );"


def log(msg):
    print(msg)


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def _drop_blank_line(text, pos):
    """collapse one duplicated empty line left behind at pos"""
    if pos >= 2 and text[pos - 2:pos] == "\n\n":
        text = text[:pos - 1] + text[pos:]
    return text


def strip_old_injection(text):
    """remove the unconditional-skip helper/call from the previous version"""
    start = text.find(OLD_HELPER_START)
    if start >= 0:
        end = text.find(OLD_HELPER_END, start)
        if end >= 0:
            text = text[:start] + text[end + len(OLD_HELPER_END):]
            text = _drop_blank_line(text, start)
    start = text.find(OLD_CALL_START)
    if start >= 0:
        end = text.find(OLD_CALL_END, start)
        if end >= 0:
            text = text[:start] + text[end + len(OLD_CALL_END):]
            text = _drop_blank_line(text, start)
    return text


def main():
    if len(sys.argv) < 2:
        print("usage: inject_wow64_skip_priv.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        log("wow64/syscall.c: not present, skip")
        print("skip")
        return 0
    text = read_text(path)
    if MARKER in text:
        log("wow64/syscall.c: privileged-instruction helper already present")
        print("already")
        return 0
    if OLD_MARKER in text:
        text = strip_old_injection(text)
    if FUNC_ANCHOR not in text or IF_ANCHOR not in text:
        log("wow64/syscall.c: anchors not found, skip")
        print("skip")
        return 0

    text = text.replace(FUNC_ANCHOR, HELPER + FUNC_ANCHOR, 1)
    # insert CALL just before dispatching to the 32-bit SEH handler
    anchor_pos = text.find(IF_ANCHOR)
    text = text[:anchor_pos] + CALL + text[anchor_pos:]
    write_text(path, text)
    log("wow64/syscall.c: injected privileged-instruction dispatch helper")
    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())