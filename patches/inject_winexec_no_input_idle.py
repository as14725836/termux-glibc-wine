#!/usr/bin/env python3
"""Remove the WaitForInputIdle() call that Wine adds to WinExec().

Windows' WinExec() returns as soon as the process has been created.  Wine
instead waits for the new process to create its first window and go idle,
which deadlocks launchers that talk to the child right after WinExec()
returns (the child waits for a reply in a short polling loop while the
parent is still stuck inside WinExec).

Usage: inject_winexec_no_input_idle.py <wine-source-dir>
Prints exactly one of: injected | already | skip | failed
Idempotent: safe to run on every build.
"""

import os
import re
import sys

CANDIDATES = (
    "dlls/kernel32/process.c",
    "dlls/kernelbase/process.c",
)

FUNC_RE = re.compile(r"\b\w+\s+WINAPI\s+(?:DECLSPEC_HOTPATCH\s+)?WinExec\s*\(")


def function_span(text, regex):
    """Return (body_start, body_end) of the first function matching regex."""
    match = regex.search(text)
    if not match:
        return None
    try:
        brace = text.index("{", match.end())
    except ValueError:
        return None
    depth = 0
    for pos in range(brace, len(text)):
        char = text[pos]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return brace + 1, pos
    return None


def strip_call(lines, idx):
    """Delete the wait_input_idle statement at lines[idx] plus its body."""
    indent = len(lines[idx]) - len(lines[idx].lstrip())
    start = idx
    if idx > 0 and "Give 30 seconds" in lines[idx - 1]:
        start = idx - 1
    end = idx + 1
    while end < len(lines):
        stripped = lines[end]
        if not stripped.strip():
            break
        if len(stripped) - len(stripped.lstrip()) > indent:
            end += 1
        else:
            break
    del lines[start:end]
    return lines


def patch_file(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as handle:
        text = handle.read()

    span = function_span(text, FUNC_RE)
    if span is None:
        return "skip"

    head, body, tail = text[:span[0]], text[span[0]:span[1]], text[span[1]:]
    if "wait_input_idle" not in body:
        return "already"

    lines = body.splitlines(keepends=True)
    changed = False
    for _ in range(8):
        hit = next((i for i, line in enumerate(lines) if "wait_input_idle" in line), None)
        if hit is None:
            break
        lines = strip_call(lines, hit)
        changed = True

    body = "".join(lines)
    if "wait_input_idle" in body:
        return "failed"
    if not changed:
        return "already"

    with open(path, "w", encoding="utf-8", errors="surrogateescape") as handle:
        handle.write(head + body + tail)
    return "injected"


def main():
    if len(sys.argv) < 2:
        print("failed")
        return 1

    root = sys.argv[1]
    result = "skip"
    for relative in CANDIDATES:
        target = os.path.join(root, relative)
        if not os.path.isfile(target):
            continue
        status = patch_file(target)
        print("%s: %s" % (relative, status))
        if status == "failed":
            print("failed")
            return 1
        if status in ("injected", "already"):
            result = status if result != "injected" else "injected"

    print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
