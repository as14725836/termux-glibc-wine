# -*- coding: utf-8 -*-
"""Direct text injector for ntdll SID NULL guards.

Guards both:
  * RtlLengthSid(NULL) -> 0
  * RtlCopySid(NULL source) -> STATUS_BUFFER_TOO_SMALL

Runs AFTER wine-staging gitapply.sh (which resets tracked files and would
discard a git-applied patch). Idempotent.
Usage: inject_rtllengthsid_null.py <path-to-dlls/ntdll/sec.c>
Last line: injected | already | no-match | skip
"""
import io, os, re, sys

MARK_LEN  = 'termux_rtllengthsid_null_guard'
MARK_COPY = 'termux_rtlcopysid_null_guard'

OLD_LEN = re.compile(
    r'(DWORD\s+WINAPI\s+RtlLengthSid\s*\(\s*PSID\s+pSid\s*\)\s*\{\s*\n)'
    r'(\s*)(return\s+RtlLengthRequiredSid\s*\(\s*\*\s*RtlSubAuthorityCountSid\s*\(\s*pSid\s*\)\s*\)\s*;)',
    re.MULTILINE)
OLD_COPY = re.compile(
    r'(NTSTATUS\s+WINAPI\s+RtlCopySid\s*\([^)]*\)\s*\{\s*\n)'
    r'(\s*)(DWORD\s+len\s*=\s*RtlLengthSid\s*\(\s*source\s*\)\s*;)',
    re.MULTILINE)
# Guarded detection is anchored to the function DEFINITION (WINAPI ...),
# not to a call site, and accepts the common source parameter names.
RE_LEN_GUARDED = re.compile(
    r'\bDWORD\s+WINAPI\s+RtlLengthSid\s*\(\s*PSID\s+pSid\s*\)'
    r'.{0,260}?if\s*\(\s*!\s*pSid\b', re.S)
RE_COPY_GUARDED = re.compile(
    r'\b(?:NTSTATUS|BOOLEAN)\s+WINAPI\s+RtlCopySid\s*\([^)]*\)'
    r'.{0,260}?if\s*\(\s*!\s*(?:source|pSourceSid)\b', re.S)

def inject(p):
    if not os.path.isfile(p):
        return 'skip'
    s0 = io.open(p, encoding='utf-8', errors='surrogateescape').read()
    s = s0

    # RtlLengthSid
    if MARK_LEN in s or RE_LEN_GUARDED.search(s):
        pass
    else:
        m = OLD_LEN.search(s)
        if m:
            ind = m.group(2)
            ins = (ind + '/* ' + MARK_LEN + ': box64/wow64 can call RtlLengthSid(NULL); */\n'
                   + ind + 'if (!pSid) return 0;\n')
            s = s[:m.start(2)] + ins + s[m.start(2):]

    # RtlCopySid
    if MARK_COPY in s or RE_COPY_GUARDED.search(s):
        pass
    else:
        m = OLD_COPY.search(s)
        if m:
            ind = m.group(2)
            ins = (ind + '/* ' + MARK_COPY + ': box64/wow64 can call RtlCopySid(NULL source); */\n'
                   + ind + 'if (!source) return STATUS_BUFFER_TOO_SMALL;\n')
            s = s[:m.start(2)] + ins + s[m.start(2):]

    if s != s0:
        io.open(p, 'w', encoding='utf-8', errors='surrogateescape').write(s)

    ok_len  = MARK_LEN  in s or bool(RE_LEN_GUARDED.search(s))
    ok_copy = MARK_COPY in s or bool(RE_COPY_GUARDED.search(s))
    if not (ok_len and ok_copy):
        return 'no-match'
    return 'injected' if s != s0 else 'already'

if __name__ == '__main__':
    if len(sys.argv) == 2:
        print(inject(os.path.abspath(sys.argv[1])))
    else:
        print('skip')
