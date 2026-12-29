#!/usr/bin/env python3
"""Port two as14725836/wine-dwproton-11.0-17-private fixes to Termux WoW64.

660e939759f572b74e91f2b4bec1e7ca1a6ef577 (MacGameFix timer clamp)
6c3f2cff0c624638d767cb39eb027337fa93450d (system-memory decoder)
"""
from pathlib import Path
import re
import sys


CLAMP = '''    /* Avoid overflow when wineserver subtracts its monotonic clock from
     * a relative expiry. -2^62 ticks is still about 14,600 years. */
    if (expire < -((LONGLONG)1 << 62)) expire = -((LONGLONG)1 << 62);

'''


def timer(text):
    match = re.search(r'^NTSTATUS WINAPI NtSetTimer\(.*?^}', text, re.M | re.S)
    if not match:
        raise ValueError('NtSetTimer not found')
    body = match.group()
    decl = '    unsigned int ret = STATUS_SUCCESS;'
    request = '    SERVER_START_REQ( set_timer )'
    if (CLAMP.strip().splitlines()[-1] in body and 'LONGLONG expire = when->QuadPart;' in body
            and re.search(r'req->expire\s*=\s*expire;', body)):
        return text
    if body.count(decl) != 1 or body.count(request) != 1:
        raise ValueError('unexpected NtSetTimer layout')
    updated, count = re.subn(r'(req->expire\s*=\s*)when->QuadPart;', r'\g<1>expire;', body)
    if count != 1 or re.search(r'\bexpire\s*=', body.replace('req->expire', '')):
        raise ValueError('unexpected NtSetTimer expiry')
    updated = updated.replace(decl, decl + '\n    LONGLONG expire = when->QuadPart;')
    return text[:match.start()] + updated.replace(request, CLAMP + request) + text[match.end():]


# Proton uses either a single statement or a braced FIXME + setter. Match
# only this override, leaving other SteamGameId workarounds intact.
OVERRIDE = re.compile(
    r'^    \{\s+const char \*sgi;\s+if \(\(sgi = getenv\("SteamGameId"\)\) && '
    r'[()!\s|]*(?:strcmp\(sgi, "\d+"\)[()!\s|]*)+'
    r'(?:\{\s+FIXME\("HACK: setting MF_SA_D3D11_AWARE to FALSE\.\\n"\);\s+)?'
    r'IMFAttributes_SetUINT32\(decoder->attributes, &MF_SA_D3D11_AWARE, FALSE\);\n'
    r'(?:        }\n)?    }\n\n?', re.M)


def decoder(text):
    # Older Proton decoders expose no D3D attributes.
    if "MF_SA_D3D" not in text and "IMFTransform_iface" in text:
        return text
    text = OVERRIDE.sub('', text)
    for flag in ('MF_SA_D3D_AWARE', 'MF_SA_D3D11_AWARE'):
        setter = 'IMFAttributes_SetUINT32(decoder->attributes, &' + flag + ', '
        if text.count(setter) != 1:
            raise ValueError(f'unexpected decoder setter count for {flag}')
        text = text.replace(setter + 'TRUE)', setter + 'FALSE)')
        if setter + 'FALSE)' not in text:
            raise ValueError(f'unexpected decoder value for {flag}')
    return text


def main(root):
    changes = []
    for name, fix in [('dlls/ntdll/unix/sync.c', timer), ('dlls/winegstreamer/video_decoder.c', decoder)]:
        path = root / name
        if not path.exists():
            print(f'WARN: 源树缺少 {name}，跳过对应补丁', file=sys.stderr)
            continue
        original = path.read_text()
        try:
            result = fix(original)
        except ValueError as error:
            print(f'WARN: {name} 布局不匹配，跳过: {error}', file=sys.stderr)
            continue
        changes.append((path, original, result))
    for path, original, result in changes:
        if result != original:
            path.write_text(result)
        print(path, 'applied' if result != original else "already fixed or not applicable")


if __name__ == '__main__':
    main(Path(sys.argv[1]))
