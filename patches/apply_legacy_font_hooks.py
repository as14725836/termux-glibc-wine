#!/usr/bin/env python3
"""Apply DWProton b1b81898, d96411cb and 2c104102 for legacy i386 font hooks."""
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]) / 'dlls'
spec = root / 'kernel32/kernel32.spec'
virtual = root / 'kernel32/virtual.c'
text = root / 'gdi32/text.c'
exports = spec.read_text()
virtual_c = virtual.read_text()
fonts = text.read_text()

original = '@ stdcall -import VirtualProtect(ptr long long ptr)'
forward_block = '''# Keep VirtualProtect callable while an i386 client temporarily makes a
# kernel32 import thunk page writable and non-executable for patching.
@ stdcall -arch=i386 VirtualProtect(ptr long long ptr) kernelbase.VirtualProtect
@ stdcall -arch=!i386 -import VirtualProtect(ptr long long ptr)'''
i386_block = '''# Keep VirtualProtect a real kernel32 code address on i386: some clients walk
# the kernel32 export table themselves and call the EAT value directly, which
# cannot work for a forwarded export (the EAT points at a string in .edata).
# The implementation lives in a page of its own so that a client which
# temporarily makes an import thunk page writable and non-executable can still
# call VirtualProtect to restore the protection.
@ stdcall -arch=i386 VirtualProtect(ptr long long ptr) VirtualProtect_i386
@ stdcall -arch=!i386 -import VirtualProtect(ptr long long ptr)'''
entries = re.findall(r'^@.*?\bVirtualProtect\s*\(.*$', exports, re.M)
if 'VirtualProtect_i386' in exports:
    pass
elif entries == [original]:
    exports = exports.replace(original, i386_block, 1)
elif entries == forward_block.splitlines()[-2:]:
    exports = exports.replace(forward_block, i386_block, 1)
else:
    sys.exit(f'{spec}: unexpected VirtualProtect exports: {entries}')

# The i386 entry point has to be real code in kernel32 (packers walk the export
# table and call the EAT value directly), placed on a page of its own so it
# stays callable while an import thunk page is temporarily writable/non-exec.
i386_impl = '''
#ifdef __i386__
/***********************************************************************
 *           VirtualProtect_i386   (KERNEL32.@)
 *
 * i386 entry point for VirtualProtect. The export has to stay a real code
 * address in kernel32 (clients that walk the export table themselves call
 * the EAT value directly and cannot follow a forwarder), and the code is
 * placed in a page of its own so that a client which temporarily makes an
 * import thunk page writable and non-executable can still call it.
 */
__attribute__((aligned(4096)))
BOOL WINAPI DECLSPEC_HOTPATCH VirtualProtect_i386( void *addr, SIZE_T size, DWORD new_prot,
                                                   DWORD *old_prot )
{
    NTSTATUS status = NtProtectVirtualMemory( GetCurrentProcess(), &addr, &size, new_prot,
                                              (ULONG *)old_prot );
    if (status) SetLastError( RtlNtStatusToDosError( status ) );
    return !status;
}
#endif
'''
if 'VirtualProtect_i386' not in virtual_c:
    if not virtual_c.endswith('\n'):
        virtual_c += '\n'
    virtual_c += i386_impl

# Avoid splitting the i386 stack realignment instruction on a five-byte copy.
for name in ('CreateFontA', 'CreateFontW'):
    pattern = rf'^HFONT WINAPI (?:DECLSPEC_HOTPATCH )?{name}(?=\s*\()'
    fonts, count = re.subn(pattern, f'HFONT WINAPI DECLSPEC_HOTPATCH {name}', fonts, flags=re.M)
    if count != 1:
        sys.exit(f'{text}: expected one {name} definition, found {count}')

for path, result in ((spec, exports), (virtual, virtual_c), (text, fonts)):
    if result != path.read_text():
        path.write_text(result)
        print(f'Patched {path}')
    else:
        print(f'Already patched: {path}')
