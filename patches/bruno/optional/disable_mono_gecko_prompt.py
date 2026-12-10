#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Disable Wine's mono/gecko download prompt during prefix initialization.

Idempotent, cross-version. Locates install_addon() in
dlls/appwiz.cpl/addons.c and replaces its whole body with `return FALSE`.
Both prompt trigger paths (mshtml->install_gecko, mscoree->install_mono) funnel
through this function, so one edit suppresses both dialogs and any background
download attempt. Already-installed mono/gecko are unaffected.

Usage: disable_mono_gecko_prompt.py <wine-source-dir>
Exit code 0 (never blocks build).
"""
import sys, os, re

MARK = 'winlator-cn: skip mono/gecko download prompt on prefix init'
SIG = re.compile(r'^BOOL install_addon\s*\(\s*addon_t\s+addon_type\s*\)\s*\n\{', re.M)


def _function_end(text, brace):
    """Return index just after the matching closing brace."""
    depth = 0
    i = brace
    in_str = in_char = in_line = in_block = False
    while i < len(text):
        c = text[i]
        n = text[i + 1] if i + 1 < len(text) else ''
        if in_line:
            if c == '\n':
                in_line = False
        elif in_block:
            if c == '*' and n == '/':
                in_block = False
                i += 1
        elif in_str:
            if c == '\\':
                i += 1
            elif c == '"':
                in_str = False
        elif in_char:
            if c == '\\':
                i += 1
            elif c == "'":
                in_char = False
        else:
            if c == '/' and n == '/':
                in_line = True
                i += 1
            elif c == '/' and n == '*':
                in_block = True
                i += 1
            elif c == '"':
                in_str = True
            elif c == "'":
                in_char = True
            elif c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return -1


def main():
    if len(sys.argv) < 2:
        print('MONO_GECKO: usage: <src-dir>')
        return 0
    root = sys.argv[1]
    candidates = [
        os.path.join(root, 'dlls', 'appwiz.cpl', 'addons.c'),
        os.path.join(root, 'wine', 'dlls', 'appwiz.cpl', 'addons.c'),
    ]
    target = next((p for p in candidates if os.path.isfile(p)), None)
    if not target:
        print('MONO_GECKO: addons.c not found under', root)
        return 0
    with open(target, encoding='utf-8', errors='surrogateescape') as f:
        text = f.read()
    if MARK in text:
        print('MONO_GECKO: already disabled; no-op')
        return 0
    m = SIG.search(text)
    if not m:
        print('MONO_GECKO: install_addon signature not found; skip')
        return 0
    brace = text.find('{', m.start())
    end = _function_end(text, brace)
    if end < 0:
        print('MONO_GECKO: install_addon function end not found; skip')
        return 0
    replacement = (
        'BOOL install_addon(addon_t addon_type)\n'
        '{\n'
        '    /* ' + MARK + ' */\n'
        '    return FALSE;\n'
        '}\n'
    )
    new = text[:m.start()] + replacement + text[end:]
    with open(target, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(new)
    print('MONO_GECKO: disabled install_addon prompt in', os.path.relpath(target, root))
    return 0


if __name__ == '__main__':
    sys.exit(main())
