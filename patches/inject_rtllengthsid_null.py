# -*- coding: utf-8 -*-
"""Direct text injector for ntdll!RtlLengthSid NULL guard.

Edits sec.c in place so it can run AFTER wine-staging gitapply.sh (which
resets tracked files and would discard a git-applied patch). Idempotent.
Usage: inject_rtllengthsid_null.py <wine-source-root>
Last line: injected | already | no-match | skip
"""
import io, os, re, sys
MARK = 'termux_rtllengthsid_null_guard'
OLD = re.compile(
    r'(DWORD WINAPI RtlLengthSid\(PSID pSid\)\s*\{\s*\n)'
    r'(\s*)(return RtlLengthRequiredSid\(\*RtlSubAuthorityCountSid\(pSid\)\);)',
    re.MULTILINE)
def inject(p):
    if not os.path.isfile(p):
        return 'skip'
    s = io.open(p, encoding='utf-8', errors='surrogateescape').read()
    if MARK in s or re.search(r'RtlLengthSid\(PSID pSid\).{0,200}if\s*\(\s*!\s*pSid\s*\)', s, re.S):
        return 'already'
    m = OLD.search(s)
    if not m:
        return 'no-match'
    ind = m.group(2)
    ins = (ind + '/* ' + MARK + ': box64/wow64 can call RtlLengthSid(NULL); */\n'
           + ind + 'if (!pSid) return 0;\n')
    out = s[:m.start(2)] + ins + s[m.start(2):]
    io.open(p, 'w', encoding='utf-8', errors='surrogateescape').write(out)
    return 'injected'
if __name__ == '__main__':
    if len(sys.argv)==2:
        print(inject(os.path.abspath(sys.argv[1])))
    else:
        print('skip')
