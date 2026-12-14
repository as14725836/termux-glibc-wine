#!/usr/bin/env python3
"""Register quartz VMR ImageSync for native and WoW64 installs (DWProton 23aeeb52)."""
import re
import sys
from pathlib import Path

REGISTRATION = r"""[VMRImageSync]
HKCR,CLSID\{7D8AA343-6E63-4663-BE90-6B80F66540A3},,2,"VMR ImageSync"
HKCR,CLSID\{7D8AA343-6E63-4663-BE90-6B80F66540A3}\InprocServer32,,2,"%11%\quartz.dll"
HKCR,CLSID\{7D8AA343-6E63-4663-BE90-6B80F66540A3}\InprocServer32,"ThreadingModel",2,"Both"

"""


def apply(text):
    lines = text.splitlines(keepends=True)
    for base, prefix in [('BaseInstall', 'DefaultInstall'), ('BaseWow64Install', 'Wow64Install')]:
        # Older Wine versions list AddReg separately for each architecture.
        sections = [line.strip()[1:-1] for line in lines if line.startswith('[')]
        targets = [base] if base in sections else [
            name for name in sections if re.fullmatch(prefix + r'(?:\.nt\w*)?', name, re.I)]
        if not targets:
            raise ValueError(f'Missing {prefix} sections')
        for name in targets:
            start = lines.index(f'[{name}]\n') + 1
            end = next((i for i in range(start, len(lines)) if lines[i].startswith('[')), len(lines))
            first, = [i for i in range(start, end) if lines[i].startswith('AddReg=')]
            last = first
            while lines[last].rstrip().endswith('\\'):
                last += 1
                if last >= end:
                    raise ValueError(f'Incomplete AddReg in {name}')
            if any('VMRImageSync' in line for line in lines[first:last + 1]):
                continue
            if lines[last].strip() == 'VersionInfo':
                lines.insert(last, '    VMRImageSync,\\\n')
            else:
                lines[last] = lines[last].rstrip() + ',\\\n    VMRImageSync\n'

    result = ''.join(lines)
    if REGISTRATION.rstrip() not in result:
        if '[VMRImageSync]' in result or result.count('[ContentIndex]') != 1:
            raise ValueError('Unexpected VMRImageSync or ContentIndex section')
        result = result.replace('[ContentIndex]', REGISTRATION + '[ContentIndex]')
    return result


if __name__ == '__main__':
    path = Path(sys.argv[1]) / 'loader/wine.inf.in'
    original = path.read_text(encoding='utf-8')
    result = apply(original)
    if original != result:
        path.write_text(result, encoding='utf-8')
    print('[23aeeb52] VMR ImageSync:', 'applied' if original != result else 'already applied')
