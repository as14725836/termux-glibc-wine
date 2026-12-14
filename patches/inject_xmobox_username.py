#!/usr/bin/env python3
"""Use xmobox for both Windows username APIs in Wine and Proton."""
import re
import sys
from pathlib import Path


def patch(source, suffix, pointer, element, prefix):
    api = 'GetUserName' + suffix
    pattern = re.compile(
        rf'^BOOL\s+WINAPI\s+{api}\s*\(\s*{pointer}\s+name\s*,\s*LPDWORD\s+size\s*\)\s*'
        r'(?P<body>\{.*?^\})', re.M | re.S)
    matches = list(pattern.finditer(source))
    if len(matches) != 1:
        raise SystemExit(f'Expected one {api} definition, found {len(matches)}')
    match = matches[0]
    old = match['body']
    if not any(marker in old for marker in ('steamuser', 'WINEUSERNAME', '"xmobox"')):
        raise SystemExit(f'Unsupported {api} implementation')
    username = 'username' + suffix
    body = f"""{{
    static const {element} {username}[] = {prefix}"xmobox";
    if (*size < ARRAY_SIZE({username}))
    {{
        SetLastError( ERROR_INSUFFICIENT_BUFFER );
        *size = ARRAY_SIZE({username});
        return FALSE;
    }}
    memcpy( name, {username}, sizeof({username}) );
    *size = ARRAY_SIZE({username});
    return TRUE;
}}"""
    if re.sub(r'\s+', '', old) == re.sub(r'\s+', '', body):
        return source
    return source[:match.start('body')] + body + source[match.end('body'):]


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: inject_xmobox_username.py WINE_SOURCE_DIR')
    path = Path(sys.argv[1]) / 'dlls/advapi32/advapi.c'
    original = path.read_text(encoding='utf-8')
    source = patch(original, 'A', 'LPSTR', 'char', '')
    source = patch(source, 'W', 'LPWSTR', 'WCHAR', 'L')
    if source != original:
        path.write_text(source, encoding='utf-8')
    print(f'{path}: GetUserNameA/W use xmobox')


if __name__ == '__main__':
    main()
