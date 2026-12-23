#!/usr/bin/env python3
"""Fail before packaging if the Siglus WMP implementation was discarded."""
import argparse
from pathlib import Path
import re
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--build', type=Path)
    args = parser.parse_args()
    required = {
        'include/wmp.idl': ('interface IWMPPlayer2',),
        'dlls/wmp/wmp_private.h': ('IWMPPlayer2_iface',),
        'dlls/wmp/player.c': ('WMPPlayer2_put_URL', 'WMPPlayer2Vtbl'),
        'dlls/wmp/oleobj.c': ('IID_IWMPPlayer2', 'IID_IDispatch'),
    }
    for filename, markers in required.items():
        text = (args.source / filename).read_text()
        for marker in markers:
            if marker not in text:
                raise SystemExit(f'ERROR: WMP compatibility missing: {filename}: {marker}')
    print('WMP source compatibility verified:', args.source.resolve())
    if args.build:
        # Check unstripped build outputs, before installation/package slimming.
        verified = 0
        for arch, tool in [('i386', 'i686-w64-mingw32-nm'),
                           ('x86_64', 'x86_64-w64-mingw32-nm')]:
            dll = args.build / f'dlls/wmp/{arch}-windows/wmp.dll'
            if not dll.is_file():
                # WoW64 cross builds may only emit one PE arch for wmp.
                print('WMP build output not built for this arch:', dll)
                continue
            symbols = subprocess.check_output([tool, str(dll)], text=True)
            if not re.search(r'\b_?WMPPlayer2_put_URL(?:@\d+)?$', symbols, re.M):
                raise SystemExit(f'ERROR: WMP implementation absent from {dll}')
            print('WMP compiled implementation verified:', dll)
            verified += 1
        if not verified:
            raise SystemExit('ERROR: no WMP build output found under ' + str(args.build))


if __name__ == '__main__':
    main()
