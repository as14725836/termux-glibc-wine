#!/usr/bin/env python3
"""Tests for patches/inject_xmobox_username.py."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'patches' / 'inject_xmobox_username.py'

WINE_11_23_ADVAPI = r'''
BOOL WINAPI GetUserNameA( LPSTR name, LPDWORD size )
{
    WCHAR nameW[UNLEN + 1];
    DWORD sizeW = ARRAY_SIZE(nameW);
    if (!GetUserNameW(nameW, &sizeW)) return FALSE;
    *size = WideCharToMultiByte(CP_ACP, 0, nameW, sizeW, name, *size, NULL, NULL);
    return TRUE;
}

BOOL WINAPI GetUserNameW( LPWSTR name, LPDWORD size )
{
    static const WCHAR network_service[] = L"NETWORK SERVICE";
    static SID network_service = {SID_REVISION, 1, {SECURITY_NT_AUTHORITY}, {SECURITY_NETWORK_SERVICE_RID}};
    char token_buffer[sizeof(TOKEN_USER) + sizeof(SID) + sizeof(DWORD) * SID_MAX_SUB_AUTHORITIES];
    TOKEN_USER *token_user = (TOKEN_USER *)token_buffer;
    DWORD token_buffer_size = 0, domain_size = MAX_PATH;
    WCHAR buffer[UNLEN + 2], domain[MAX_PATH];
    DWORD buffer_size = ARRAY_SIZE(buffer);
    SID_NAME_USE name_use;

    TRACE("name %p, size %p.\n", name, size);

    if (!GetTokenInformation(GetCurrentThreadEffectiveToken(), TokenUser, token_user,
                             sizeof(token_buffer), &token_buffer_size))
        return FALSE;

    if (EqualSid(token_user->User.Sid, &network_service))
    {
        if (!GetComputerNameW(buffer, &buffer_size)) return FALSE;
    }
    else
    {
        if (!LookupAccountSidW( NULL, token_user->User.Sid, buffer, &buffer_size, domain,
                                &domain_size, &name_use ))
            return FALSE;
    }

    /* buffer_size from GetComputerNameW()/LookupAccountSidW() doesn't include the terminating NUL
     * character on success */
    buffer_size += 1;
    if (*size < buffer_size)
    {
        SetLastError(ERROR_INSUFFICIENT_BUFFER);
        *size = buffer_size;
        return FALSE;
    }
    memcpy(name, buffer, buffer_size * sizeof(WCHAR));
    *size = buffer_size;
    return TRUE;
}
'''

LEGACY_ADVAPI = r'''
BOOL WINAPI GetUserNameA( LPSTR name, LPDWORD size )
{
    DWORD len = GetEnvironmentVariableA( "WINEUSERNAME", name, *size );
    if (len && len < *size)
    {
        *size = len + 1;
        return TRUE;
    }
    SetLastError(ERROR_INSUFFICIENT_BUFFER);
    *size = len + 1;
    return FALSE;
}

BOOL WINAPI GetUserNameW( LPWSTR name, LPDWORD size )
{
    DWORD len = GetEnvironmentVariableW( L"WINEUSERNAME", name, *size );
    if (len && len < *size)
    {
        *size = len + 1;
        return TRUE;
    }
    SetLastError(ERROR_INSUFFICIENT_BUFFER);
    *size = len + 1;
    return FALSE;
}
'''

LOADER = r'''
static void set_home_dir(void)
{
    const char *home = getenv( "HOME" );
    const char *name = getenv( "USER" );
    const char *p;

    if (!home || !name)
    {
        struct passwd *pwd = getpwuid( getuid() );
        if (pwd)
        {
            if (!home) home = pwd->pw_dir;
            if (!name) name = pwd->pw_name;
        }
        if (!name) name = "wine";
    }
    if ((p = strrchr( name, '/' ))) name = p + 1;
    if ((p = strrchr( name, '\\' ))) name = p + 1;
    home_dir = strdup( home );
    user_name = strdup( name );
}
'''


class InjectXmoboxUsernameTest(unittest.TestCase):
    def make_tree(self, advapi, loader=LOADER):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'dlls' / 'advapi32').mkdir(parents=True)
        (root / 'dlls' / 'advapi32' / 'advapi.c').write_text(advapi, encoding='utf-8')
        if loader is not None:
            (root / 'dlls' / 'ntdll' / 'unix').mkdir(parents=True)
            (root / 'dlls' / 'ntdll' / 'unix' / 'loader.c').write_text(loader, encoding='utf-8')
        return root

    def run_script(self, root):
        return subprocess.run([sys.executable, str(SCRIPT), str(root)],
                              capture_output=True, text=True)

    def test_wine_11_23_style_and_loader(self):
        root = self.make_tree(WINE_11_23_ADVAPI)
        res = self.run_script(root)
        self.assertEqual(res.returncode, 0, res.stderr)
        advapi = (root / 'dlls' / 'advapi32' / 'advapi.c').read_text(encoding='utf-8')
        loader = (root / 'dlls' / 'ntdll' / 'unix' / 'loader.c').read_text(encoding='utf-8')
        self.assertIn('memcpy( buffer, L"xmobox", sizeof(L"xmobox") );', advapi)
        self.assertNotIn('LookupAccountSidW(', advapi)
        self.assertIn('EqualSid(token_user->User.Sid, &network_service)', advapi)
        self.assertIn('user_name = strdup( "xmobox" );', loader)
        self.assertNotIn('user_name = strdup( name );', loader)

    def test_legacy_style(self):
        root = self.make_tree(LEGACY_ADVAPI)
        res = self.run_script(root)
        self.assertEqual(res.returncode, 0, res.stderr)
        advapi = (root / 'dlls' / 'advapi32' / 'advapi.c').read_text(encoding='utf-8')
        self.assertEqual(advapi.count('"xmobox"'), 2)
        self.assertEqual(advapi.count('L"xmobox"'), 1)

    def test_idempotent(self):
        root = self.make_tree(WINE_11_23_ADVAPI)
        self.assertEqual(self.run_script(root).returncode, 0)
        first_advapi = (root / 'dlls' / 'advapi32' / 'advapi.c').read_text(encoding='utf-8')
        first_loader = (root / 'dlls' / 'ntdll' / 'unix' / 'loader.c').read_text(encoding='utf-8')
        res = self.run_script(root)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((root / 'dlls' / 'advapi32' / 'advapi.c').read_text(encoding='utf-8'), first_advapi)
        self.assertEqual((root / 'dlls' / 'ntdll' / 'unix' / 'loader.c').read_text(encoding='utf-8'), first_loader)

    def test_unknown_loader_layout_fails(self):
        root = self.make_tree(LEGACY_ADVAPI, loader='static void set_home_dir(void)\n{\n}\n')
        res = self.run_script(root)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('Unsupported set_home_dir()', res.stderr)


if __name__ == '__main__':
    unittest.main()
