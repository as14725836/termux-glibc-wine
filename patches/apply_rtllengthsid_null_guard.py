#!/usr/bin/env python3
# Universal, idempotent ntdll!RtlLengthSid NULL-guard applier.
#
# Guards RtlLengthSid() against a NULL SID pointer. On box64/wow64, the
# SiglusEngine OP playback path calls RtlLengthSid(NULL): the macro
# RtlSubAuthorityCountSid(NULL) dereferences (char*)NULL + 1 == 0x1 and
# page-faults. Proton's wine tree already carries the same guard; mainline
# wine 11.x does not. This backports it to any Wine tree with sec.c.
#
# Usage: apply_rtllengthsid_null_guard.py <wine-source-dir>
# Prints one of: applied | already | skip:<reason>
# Exit code is always 0 (a skip must never break a build).
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PATCH = os.path.join(HERE, "ntdll-rtllengthsid-null-guard.patch")
TARGET = "dlls/ntdll/sec.c"
ANCHOR = "RtlLengthSid(PSID pSid)"
GUARD = "if (!pSid)"

def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)

def main():
    if len(sys.argv) != 2:
        print("skip:usage")
        return
    src = os.path.abspath(sys.argv[1])
    f = os.path.join(src, TARGET)
    if not os.path.isfile(PATCH):
        print("skip:no-patch-file")
        return
    if not os.path.isfile(f):
        print("skip:missing-sec.c")
        return
    try:
        text = open(f, "r", errors="ignore").read()
    except OSError:
        print("skip:read-failed")
        return
    i = text.find(ANCHOR)
    if i < 0:
        print("skip:func-not-found")
        return
    # Already guarded (upstream Proton tree or a previous run)?
    if GUARD in text[i:i+400]:
        print("already")
        return
    if run(["git", "apply", "--reverse", "--check", PATCH], src).returncode == 0:
        print("already")
        return
    if run(["git", "apply", "--check", PATCH], src).returncode != 0:
        print("skip:incompatible")
        return
    if run(["git", "apply", PATCH], src).returncode != 0:
        print("skip:apply-failed")
        return
    print("applied")

if __name__ == "__main__":
    main()
