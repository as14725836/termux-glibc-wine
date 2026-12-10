#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Make ntdll loader honour UNICODE_STRING.Length for DLL names.

Some 32-bit packers pass UNICODE_STRING values whose Buffer is not NUL
terminated at Length.  Wine's loader treated those buffers as C strings and
loaded a mangled name like "SiglusUniversalPatch.dll\\6050\\e89c", producing
STATUS_DLL_NOT_FOUND.  Windows respects Length.

This injector rewrites LdrLoadDll() and LdrGetDllHandleEx() so that, on entry,
the parameter is redirected to a bounded NUL-terminated stack copy when the
name is short enough (DLL names are).  Overlong names fall back to the original
behaviour.  It is idempotent and branch-agnostic.

Usage:
    python3 inject_ldrdll_unicode_length.py <wine-source-root>

Prints one of: injected / already / skip as the final line.
"""

import io
import os
import re
import sys

REL = os.path.join("dlls", "ntdll", "loader.c")
MARKER = "termux_ldrdll_unicode_string_length"

LOAD_RE = re.compile(
    r"(NTSTATUS\s+WINAPI(?:\s+DECLSPEC_HOTPATCH)?\s+LdrLoadDll\s*\([^;{]*?\)\s*\n\{\s*\n)",
    re.S,
)
GET_RE = re.compile(
    r"(NTSTATUS\s+WINAPI\s+LdrGetDllHandleEx\s*\([^;{]*?\)\s*\n\{\s*\n)",
    re.S,
)


def read_text(path):
    with io.open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        return f.read()


def write_text(path, text):
    with io.open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)


def _function_span(text, start):
    brace = text.find("{", start)
    if brace < 0:
        return -1
    depth = 0
    i = brace
    in_str = in_char = in_line = in_block = False
    while i < len(text):
        c = text[i]
        n = text[i + 1] if i + 1 < len(text) else ""
        if in_line:
            if c == "\n":
                in_line = False
        elif in_block:
            if c == "*" and n == "/":
                in_block = False
                i += 1
        elif in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif in_char:
            if c == "\\":
                i += 1
            elif c == "'":
                in_char = False
        else:
            if c == "/" and n == "/":
                in_line = True
                i += 1
            elif c == "/" and n == "*":
                in_block = True
                i += 1
            elif c == '"':
                in_str = True
            elif c == "'":
                in_char = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return -1


def _prologue(param):
    return (
        "    /* termux_ldrdll_unicode_string_length: UNICODE_STRING.Buffer is not\n"
        "     * guaranteed to be NUL-terminated at Length.  Redirect the loader\n"
        "     * to a bounded stack copy so names are not read past Length. */\n"
        "    WCHAR termux_buf[1024];\n"
        "    UNICODE_STRING termux_us;\n"
        f"    if ({param} && {param}->Buffer && {param}->Length &&\n"
        f"        {param}->Length <= (1023 * sizeof(WCHAR)))\n"
        "    {\n"
        f"        memcpy( termux_buf, {param}->Buffer, {param}->Length );\n"
        f"        termux_buf[{param}->Length / sizeof(WCHAR)] = 0;\n"
        f"        termux_us = *{param};\n"
        "        termux_us.Buffer = termux_buf;\n"
        f"        termux_us.MaximumLength = {param}->Length + sizeof(WCHAR);\n"
        f"        {param} = &termux_us;\n"
        "    }\n"
    )


def _insert(text, regex, param, label):
    m = regex.search(text)
    if not m:
        print(f"{label}: signature not found")
        return text, False
    body_start = m.end()
    body_end = _function_span(text, m.start())
    if body_end < 0:
        print(f"{label}: function end not found")
        return text, False
    body = text[body_start:body_end]
    if MARKER in body:
        print(f"{label}: already")
        return text, True
    if f"{param}->Buffer" not in body:
        print(f"{label}: no {param}->Buffer use, skip")
        return text, False
    return text[:body_start] + _prologue(param) + text[body_start:], True


def main():
    if len(sys.argv) != 2:
        print("usage: inject_ldrdll_unicode_length.py <wine-source-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        print(f"{REL}: not found, skip")
        print("skip")
        return 0
    text = read_text(path)
    if MARKER in text:
        print("already present")
        print("already")
        return 0

    text, ok1 = _insert(text, LOAD_RE, "libname", "LdrLoadDll")
    text, ok2 = _insert(text, GET_RE, "name", "LdrGetDllHandleEx")
    if not (ok1 or ok2):
        print("no supported loader pattern, skip")
        print("skip")
        return 0
    write_text(path, text)
    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())