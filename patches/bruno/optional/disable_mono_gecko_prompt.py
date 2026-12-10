#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Disable Wine's mono/gecko download prompt during prefix initialization.

Idempotent, cross-version. Locates install_addon() in
dlls/appwiz.cpl/addons.c and inserts a `return FALSE` at the top of its body.
Both prompt trigger paths (mshtml->install_gecko, mscoree->install_mono) funnel
through this function, so one edit suppresses both dialogs and any background
download attempt. Already-installed mono/gecko are unaffected.

Usage: disable_mono_gecko_prompt.py <wine-source-dir>
Exit code 0 (never blocks build).
"""
import sys, os, re

MARK = 'winlator-cn: skip mono/gecko download prompt on prefix init'
SIG = re.compile(r'^(BOOL install_addon\(addon_t addon_type\)\s*\n\{)', re.M)

def main():
    if len(sys.argv) < 2:
        print('MONO_GECKO: usage: <src-dir>'); return 0
    root = sys.argv[1]
    candidates = [
        os.path.join(root, 'dlls', 'appwiz.cpl', 'addons.c'),
        os.path.join(root, 'wine', 'dlls', 'appwiz.cpl', 'addons.c'),
    ]
    target = next((p for p in candidates if os.path.isfile(p)), None)
    if not target:
        print('MONO_GECKO: addons.c not found under', root); return 0
    with open(target, encoding='utf-8', errors='surrogateescape') as f:
        text = f.read()
    if MARK in text:
        print('MONO_GECKO: already disabled; no-op'); return 0
    m = SIG.search(text)
    if not m:
        print('MONO_GECKO: install_addon signature not found; skip'); return 0
    insert = ('\n    /* ' + MARK + ' */\n'
              '    return FALSE;')
    new = text[:m.end(1)] + insert + text[m.end(1):]
    with open(target, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(new)
    print('MONO_GECKO: disabled install_addon prompt in', os.path.relpath(target, root))
    return 0

if __name__ == '__main__':
    sys.exit(main())