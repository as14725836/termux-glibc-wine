#!/usr/bin/env python3
"""Install Common-Controls v6 using this build's embedded Wine manifest."""
import argparse
from pathlib import Path
import re
import shutil
import struct
import xml.etree.ElementTree as ET


def wine_manifests(path):
    data = Path(path).read_bytes()
    def u16(offset):
        return struct.unpack_from('<H', data, offset)[0]
    def u32(offset):
        return struct.unpack_from('<I', data, offset)[0]
    pe = u32(0x3c)
    if data[:2] != b'MZ' or data[pe:pe + 4] != b'PE\0\0':
        raise ValueError('invalid PE: ' + str(path))
    optional = pe + 24
    magic = u16(optional)
    if magic not in (0x10b, 0x20b):
        raise ValueError('unsupported PE optional header')
    directories = optional + (112 if magic == 0x20b else 96)
    resource_rva = u32(directories + 16)
    sections = optional + u16(pe + 20)
    def offset(rva):
        for index in range(u16(pe + 6)):
            section = sections + index * 40
            size, address, raw_size, raw = struct.unpack_from('<IIII', data, section + 8)
            if address <= rva < address + max(size, raw_size):
                return raw + rva - address
        raise ValueError('unmapped PE resource RVA')
    root = offset(resource_rva)
    def entries(relative):
        directory = root + relative
        count = u16(directory + 12) + u16(directory + 14)
        for index in range(count):
            name, target = struct.unpack_from('<II', data, directory + 16 + index * 8)
            if name & 0x80000000:
                pos = root + (name & 0x7fffffff)
                name = data[pos + 2:pos + 2 + u16(pos) * 2].decode('utf-16le')
            yield name, target
    for kind, names in entries(0):
        if kind != 24 or not names & 0x80000000:
            continue
        for name, languages in entries(names & 0x7fffffff):
            if not isinstance(name, str) or not name.startswith('WINE_MANIFEST'):
                continue
            for language, entry in entries(languages & 0x7fffffff):
                rva, size = struct.unpack_from('<II', data, root + entry)
                start = offset(rva)
                manifest = data[start:start + size]
                if len(manifest) != size:
                    raise ValueError('truncated PE manifest')
                yield manifest.rstrip(b'\0').decode('utf-8')


def populate(install, prefix):
    install, prefix = Path(install), Path(prefix)
    plans = []
    ns = '{urn:schemas-microsoft-com:asm.v1}'
    for directory, arch in (('x86_64-windows', 'amd64'), ('i386-windows', 'x86')):
        dll = next((install / lib / 'wine' / directory / 'comctl32_v6.dll'
                    for lib in ('lib', 'lib64')
                    if (install / lib / 'wine' / directory / 'comctl32_v6.dll').is_file()), None)
        if dll is None:
            raise ValueError('missing Common-Controls v6 DLL: ' + directory)
        found = False
        for manifest in wine_manifests(dll):
            document = ET.fromstring(manifest)
            identity = document.find(ns + 'assemblyIdentity')
            if identity is None or identity.get('name') != 'Microsoft.Windows.Common-Controls':
                continue
            embedded_arch = identity.get('processorArchitecture', '')
            if embedded_arch and embedded_arch != arch:
                raise ValueError('Common-Controls manifest architecture mismatch')
            # Match setupapi/fakedll.c: register_manifest fixes an empty arch.
            if not embedded_arch:
                manifest = manifest.replace('processorArchitecture=""',
                                            'processorArchitecture="' + arch + '"', 1)
            version = identity.attrib['version']
            key = identity.attrib['publicKeyToken']
            if not re.fullmatch(r'[0-9.]+', version) or not re.fullmatch(r'[0-9a-fA-F]+', key):
                raise ValueError('invalid Common-Controls assembly identity')
            files = document.findall(ns + 'file')
            if len(files) != 1 or files[0].get('name') != 'comctl32.dll':
                raise ValueError('unexpected Common-Controls assembly files')
            stem = arch + '_microsoft.windows.common-controls_' + key + '_' + version + '_none_deadbeef'
            plans.append((dll, stem, manifest))
            found = True
        if not found:
            raise ValueError('missing embedded Common-Controls Wine manifest: ' + str(dll))
    sxs = prefix / 'drive_c' / 'windows' / 'winsxs'
    for dll, stem, manifest in plans:
        destination = sxs / stem / 'comctl32.dll'
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_symlink():
            destination.unlink()
        shutil.copyfile(dll, destination)
        target = sxs / 'manifests' / (stem + '.manifest')
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            target.unlink()
        target.write_text(manifest, encoding='utf-8')
        print('populated WinSxS:', stem)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('install')
    parser.add_argument('prefix')
    args = parser.parse_args()
    populate(args.install, args.prefix)


if __name__ == '__main__':
    main()
