#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wow64: detect an endless guest exception loop and report/terminate.

Themida's anti-debug handlers can leave a 32-bit process spinning forever:
the same guest exception keeps being handed to the guest dispatcher and the
host keeps unwinding (thousands of identical RtlUnwindEx frames, no err/crash
in the log, the process just burns CPU until it is killed).

This injector adds a small counter to Wow64PassExceptionToGuest(): if the
same ExceptionCode/ExceptionAddress shows up again and again it logs the
repeat count on every power of two, and after 0x10000 repeats it terminates
the process with exit code 0xdead0001 so the run ends instead of hanging.

Usage: python3 inject_wow64_exception_loop_guard.py <wine-src-root>
Last line: injected / already / skip
"""
import os
import sys

REL = os.path.join("dlls", "wow64", "syscall.c")
MARKER = "wow64_exception_loop_guard"

HELPER = r"""
/* Wine hack: bail out of endless guest exception loops (%(marker)s). */
static void *wow64_exc_loop_addr;
static DWORD wow64_exc_loop_code;
static UINT  wow64_exc_loop_count;

static void wow64_check_exception_loop( EXCEPTION_POINTERS *ptrs )
{
    void *addr = ptrs->ExceptionRecord->ExceptionAddress;
    DWORD code = ptrs->ExceptionRecord->ExceptionCode;

    if (addr == wow64_exc_loop_addr && code == wow64_exc_loop_code)
    {
        wow64_exc_loop_count++;
        if (!(wow64_exc_loop_count & (wow64_exc_loop_count - 1)))  /* 1, 2, 4, 8, ... */
            FIXME( "guest exception %08lx at %p repeated %u times\n",
                   (unsigned long)code, addr, wow64_exc_loop_count );
        if (wow64_exc_loop_count >= 0x10000)
        {
            FIXME( "guest exception loop at %p, terminating process\n", addr );
            NtTerminateProcess( GetCurrentProcess(), 0xdead0001 );
            /* wow64.dll links with -nodefaultlibs (ntdll only), so no Sleep() */
            while (1)
            {
                LARGE_INTEGER timeout;
                timeout.QuadPart = -10000000;  /* 1 second */
                NtDelayExecution( TRUE, &timeout );
            }
        }
    }
    else
    {
        wow64_exc_loop_addr = addr;
        wow64_exc_loop_code = code;
        wow64_exc_loop_count = 1;
    }
}
"""

CALL = "    wow64_check_exception_loop( ptrs );\n"

FUNC_ANCHOR = "void WINAPI Wow64PassExceptionToGuest( EXCEPTION_POINTERS *ptrs )"
STMT_ANCHOR = "    exception_record_64to32( &rec32, ptrs->ExceptionRecord );"


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def main():
    if len(sys.argv) < 2:
        print("usage: inject_wow64_exception_loop_guard.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        print("wow64/syscall.c not present, skip")
        print("skip")
        return 0
    text = read_text(path)
    if MARKER in text:
        print("wow64 exception loop guard already present")
        print("already")
        return 0
    fidx = text.find(FUNC_ANCHOR)
    if fidx < 0:
        print("Wow64PassExceptionToGuest not found, skip")
        print("skip")
        return 0
    cstart = text.rfind("/****", 0, fidx)
    if cstart < 0:
        cstart = fidx
    text = text[:cstart] + HELPER.replace("%(marker)s", MARKER) + "\n" + text[cstart:]

    idx = text.find(FUNC_ANCHOR)
    sidx = text.find(STMT_ANCHOR, idx)
    if sidx < 0:
        print("exception_record_64to32 call not found, skip")
        print("skip")
        return 0
    text = text[:sidx] + CALL + text[sidx:]
    write_text(path, text)
    print("wow64 exception loop guard injected")
    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())