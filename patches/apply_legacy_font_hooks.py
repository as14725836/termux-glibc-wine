#!/usr/bin/env python3
"""Apply DWProton b1b81898 and d96411cb for legacy i386 font hooks."""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]) / 'dlls'
spec = root / 'kernel32/kernel32.spec'
text = root / 'gdi32/text.c'
exports = spec.read_text()
fonts = text.read_text()

original = '@ stdcall -import VirtualProtect(ptr long long ptr)'
forward = '''# Keep VirtualProtect callable while an i386 client temporarily makes a
# kernel32 import thunk page writable and non-executable for patching.
@ stdcall -arch=i386 VirtualProtect(ptr long long ptr) kernelbase.VirtualProtect
@ stdcall -arch=!i386 -import VirtualProtect(ptr long long ptr)'''
entries = re.findall(r'^@.*?\bVirtualProtect\s*\(.*$', exports, re.M)
if entries == [original]:
    exports = exports.replace(original, forward, 1)
elif entries != forward.splitlines()[-2:]:
    sys.exit(f'{spec}: unexpected VirtualProtect exports: {entries}')

# Avoid splitting the i386 stack realignment instruction on a five-byte copy.
for name in ('CreateFontA', 'CreateFontW'):
    pattern = rf'^HFONT WINAPI (?:DECLSPEC_HOTPATCH )?{name}(?=\s*\()'
    fonts, count = re.subn(pattern, f'HFONT WINAPI DECLSPEC_HOTPATCH {name}', fonts, flags=re.M)
    if count != 1:
        sys.exit(f'{text}: expected one {name} definition, found {count}')

for path, result in ((spec, exports), (text, fonts)):
    if result != path.read_text():
        path.write_text(result)
        print(f'Patched {path}')
    else:
        print(f'Already patched: {path}')
