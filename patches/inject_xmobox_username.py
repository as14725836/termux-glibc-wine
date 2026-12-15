#!/usr/bin/env python3
"""Use xmobox for the Windows user name in Wine and Proton.

Patches both GetUserNameA/W (dlls/advapi32/advapi.c) and ntdll's set_home_dir()
so WINEUSERNAME, LookupAccountSidW(RID 1000) and the new prefix user directory
(drive_c/users/<name>) all resolve to xmobox.
"""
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
    compact = ''.join(old.split())
    # Wine 11.23 delegates ANSI conversion to the Unicode implementation.
    if (suffix == 'A' and 'GetUserNameW(nameW,&sizeW)' in compact
            and 'WideCharToMultiByte(CP_ACP,0,nameW,' in compact):
        return source
    if (suffix == 'W' and 'GetTokenInformation(GetCurrentThreadEffectiveToken(),TokenUser,' in compact
            and 'EqualSid(token_user->User.Sid,&network_service)' in compact
            and 'LookupAccountSidW(NULL,token_user->User.Sid,buffer,&buffer_size,' in compact):
        # Keep the NetworkService path and the existing buffer checks.
        updated, count = re.subn(
            r'if\s*\(!LookupAccountSidW\(\s*NULL,\s*token_user->User[.]Sid,\s*buffer,\s*&buffer_size,\s*domain,'
            r'\s*&domain_size,\s*&name_use\s*\)\)\s*return FALSE;',
            'memcpy( buffer, L"xmobox", sizeof(L"xmobox") );' + chr(10)
            + '        buffer_size = ARRAY_SIZE(L"xmobox") - 1;', old)
        if count != 1:
            raise SystemExit('Unsupported GetUserNameW account lookup')
        updated = updated.replace(', domain_size = MAX_PATH', '').replace(', domain[MAX_PATH]', '')
        updated = updated.replace('    SID_NAME_USE name_use;' + chr(10), '')
        updated = updated.replace('GetComputerNameW()/LookupAccountSidW()', 'either branch')
        return source[:match.start('body')] + updated + source[match.end('body'):]
    if suffix == 'W' and 'memcpy(buffer,L"xmobox",sizeof(L"xmobox"));' in compact:
        return source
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


def patch_loader(path):
    """Force the process user name (WINEUSERNAME) to xmobox.

    shell32 builds %USERPROFILE% as <ProfilesDirectory>\\<LookupAccountSidW name>,
    and LookupAccountSidW returns WINEUSERNAME for the first user account (RID 1000).
    WINEUSERNAME comes from ntdll's set_home_dir(), so patching GetUserNameA/W alone
    does not rename drive_c/users/<name>; the environment value must be forced too.
    """
    original = path.read_text(encoding='utf-8')
    if 'user_name = strdup( "xmobox" );' in original:
        return original
    source, count = re.subn(
        r'^([ \t]*)user_name\s*=\s*strdup\(\s*name\s*\)\s*;',
        r'\1user_name = strdup( "xmobox" ); /* forced user name for prefix users dir */',
        original, flags=re.M)
    if count != 1:
        raise SystemExit(f'Unsupported set_home_dir() in {path}, matches: {count}')
    path.write_text(source, encoding='utf-8')
    return source


def main():
    if len(sys.argv) != 2:
        raise SystemExit('Usage: inject_xmobox_username.py WINE_SOURCE_DIR')
    root = Path(sys.argv[1])
    path = root / 'dlls/advapi32/advapi.c'
    original = path.read_text(encoding='utf-8')
    source = patch(original, 'A', 'LPSTR', 'char', '')
    source = patch(source, 'W', 'LPWSTR', 'WCHAR', 'L')
    if source != original:
        path.write_text(source, encoding='utf-8')
    print(f'{path}: GetUserNameA/W use xmobox')
    loader = root / 'dlls/ntdll/unix/loader.c'
    if loader.is_file():
        patch_loader(loader)
        print(f'{loader}: WINEUSERNAME forced to xmobox')


if __name__ == '__main__':
    main()
