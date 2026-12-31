#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wow64: skip ring3 privileged instructions (Themida anti-debug) instead of
endlessly raising EXCEPTION_PRIV_INSTRUCTION.

Some packers (Themida) execute privileged instructions (cli/sti/hlt/in/out/
mov crX,drX/lgdt/invlpg/wrmsr...) from 32-bit ring3 and rely on their own SEH
handler to step over them.  Under Wine's experimental wow64 the fault is
converted to EXCEPTION_PRIV_INSTRUCTION and dispatched to the 32-bit SEH
handler; if the adjusted context is not written back the same instruction
faults again -> endless loop.

This injector adds helpers to dlls/wow64/syscall.c that

  1. dump the first bytes of the faulting 32-bit instruction for both
     EXCEPTION_PRIV_INSTRUCTION and EXCEPTION_ILLEGAL_INSTRUCTION (so we can
     see what the packer actually executes), and
  2. step over unambiguous privileged opcodes (with a small x86 length
     decoder covering prefixes + modrm/sib/disp) and return without raising
     the exception.

It is a no-op on trees that already contain it.

Usage: python3 inject_wow64_skip_priv.py <wine-src-root>
Prints injected / already / skip as the last line.
"""

import os
import sys

REL = os.path.join("dlls", "wow64", "syscall.c")
MARKER = "wow64_skip_priv_instruction"

HELPER = r"""
/* Wine hack: step over ring3 privileged instructions used by packers. */
static BOOL wow64_x86_prefix( BYTE b )
{
    switch (b)
    {
    case 0x66: case 0x67: case 0xf0: case 0xf2: case 0xf3:
    case 0x26: case 0x2e: case 0x36: case 0x3e: case 0x64: case 0x65:
        return TRUE;
    default:
        return FALSE;
    }
}

static UINT wow64_modrm_len32( const BYTE *p, SIZE_T n )
{
    UINT mod, rm, len = 1;

    if (!n) return 0;
    mod = p[0] >> 6;
    rm = p[0] & 7;
    if (mod == 3) return 1;
    if (rm == 4)
    {
        if (n < 2) return 0;
        len++;
        if (mod == 0 && (p[1] & 7) == 5) len += 4;
    }
    else if (mod == 0 && rm == 5) len += 4;
    if (mod == 1) len += 1;
    else if (mod == 2) len += 4;
    return len;
}

/* returns total length of a privileged 32-bit instruction, 0 if unknown */
static UINT wow64_insn_len32( const BYTE *p, SIZE_T n )
{
    UINT i = 0, modrm;

    while (i < n && wow64_x86_prefix( p[i] )) i++;
    if (i >= n) return 0;

    switch (p[i])
    {
    case 0xf4: case 0xf1: case 0xfa: case 0xfb: /* hlt / icebp / cli / sti */
    case 0x6c: case 0x6d: case 0x6e: case 0x6f: /* ins / outs */
    case 0xec: case 0xed: case 0xee: case 0xef: /* in / out dx */
        return i + 1;
    case 0xe4: case 0xe5: case 0xe6: case 0xe7: /* in / out imm8 */
        if (i + 2 > n) return 0;
        return i + 2;
    case 0x0f:
        if (i + 2 > n) return 0;
        switch (p[i + 1])
        {
        case 0x06: case 0x08: case 0x09: /* clts / invd / wbinvd */
        case 0x30: case 0x32:             /* wrmsr / rdmsr */
        case 0x34: case 0x35:             /* sysenter / sysexit */
            return i + 2;
        case 0x00:                        /* sldt / str */
        case 0x01:                        /* lgdt / lidt / lmsw / invlpg / vm* */
            modrm = wow64_modrm_len32( p + i + 2, n - i - 2 );
            return modrm ? i + 2 + modrm : 0;
        case 0x20: case 0x21: case 0x22: case 0x23: /* mov crX / drX */
            return i + 3;
        default:
            return 0;
        }
    default:
        return 0;
    }
}

static BOOL wow64_skip_priv_instruction( I386_CONTEXT *ctx )
{
    BYTE instr[16];
    SIZE_T read = 0;
    UINT len;

    if (NtReadVirtualMemory( GetCurrentProcess(), (void *)(ULONG_PTR)ctx->Eip,
                             instr, sizeof(instr), &read ) || read == 0)
        return FALSE;
    len = wow64_insn_len32( instr, read );
    if (!len) return FALSE;
    ctx->Eip += len;
    return TRUE;
}

"""

CALL = r"""
    if (current_machine == IMAGE_FILE_MACHINE_I386 &&
        (ptrs->ExceptionRecord->ExceptionCode == EXCEPTION_PRIV_INSTRUCTION ||
         ptrs->ExceptionRecord->ExceptionCode == EXCEPTION_ILLEGAL_INSTRUCTION))
    {
        I386_CONTEXT priv_ctx = { 0 };
        BYTE priv_code[16];
        SIZE_T priv_read = 0;
        UINT priv_len;

        priv_ctx.ContextFlags = CONTEXT_I386_ALL;
        pBTCpuGetContext( GetCurrentThread(), GetCurrentProcess(), NULL, &priv_ctx );
        memset( priv_code, 0, sizeof(priv_code) );
        if (NtReadVirtualMemory( GetCurrentProcess(), (void *)(ULONG_PTR)priv_ctx.Eip,
                                 priv_code, sizeof(priv_code), &priv_read ))
            priv_read = 0;
        priv_len = wow64_insn_len32( priv_code, priv_read );
        FIXME( "guest exception %08lx at %08lx eip %08lx bytes %02x %02x %02x %02x %02x %02x %02x %02x (read %lu, len %u)\n",
               (unsigned long)ptrs->ExceptionRecord->ExceptionCode,
               (unsigned long)ptrs->ExceptionRecord->ExceptionAddress,
               priv_ctx.Eip,
               priv_code[0], priv_code[1], priv_code[2], priv_code[3],
               priv_code[4], priv_code[5], priv_code[6], priv_code[7],
               (unsigned long)priv_read, priv_len );
        if (ptrs->ExceptionRecord->ExceptionCode == EXCEPTION_PRIV_INSTRUCTION && priv_len)
        {
            priv_ctx.Eip += priv_len;
            pBTCpuSetContext( GetCurrentThread(), GetCurrentProcess(), NULL, &priv_ctx );
            return;
        }
    }
"""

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
        log("wow64/syscall.c: skip-priv helper already present")
        print("already")
        return 0
    if FUNC_ANCHOR not in text or IF_ANCHOR not in text:
        log("wow64/syscall.c: anchors not found, skip")
        print("skip")
        return 0

    text = text.replace(FUNC_ANCHOR, HELPER + FUNC_ANCHOR, 1)
    # insert CALL just before dispatching to the 32-bit SEH handler
    anchor_pos = text.find(IF_ANCHOR)
    text = text[:anchor_pos] + CALL + text[anchor_pos:]
    write_text(path, text)
    log("wow64/syscall.c: injected privileged-instruction skip helper")
    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())