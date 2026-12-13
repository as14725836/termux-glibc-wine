"""Offline tests for the Proton desktop policy and injector failure reporting."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'patches'))
import inject_winex11_virtual_desktop as vd

DESKTOP = 'BOOL is_desktop_fullscreen( void )\n{ return TRUE; }\n'
WINDOW = '''static void set_mwm_hints( void )
{
    if (data->hwnd == NtUserGetDesktopWindow())
    {
        mwm_hints.functions = MWM_FUNC_MOVE | MWM_FUNC_MINIMIZE | MWM_FUNC_CLOSE;
        if (is_desktop_fullscreen())
        {
            mwm_hints.decorations = 0;
            mwm_hints.functions |= MWM_FUNC_RESIZE;
        }
        else mwm_hints.decorations = MWM_DECOR_TITLE;
    }
    else ordinary_game_window();
}
'''


class VirtualDesktopTest(unittest.TestCase):
    def test_upgrade_and_reapply(self):
        legacy, status = vd.patch_desktop(DESKTOP)
        self.assertEqual(status, 'injected')
        guard = 'if (is_virtual_desktop()) return FALSE;'
        self.assertNotIn(guard, legacy)
        for source in (DESKTOP, legacy, DESKTOP.replace('TRUE', 'host_primary_rect.right')):
            result, status = vd.patch_desktop(source, proton=True)
            self.assertEqual(status, 'injected')
            self.assertEqual(result.strip(), vd.WINDOWED)
            self.assertEqual(vd.patch_desktop(result, proton=True), (result, 'already'))

    def test_dwproton_primary_monitor(self):
        source = vd.MONITOR_DECL + '\nvoid X11DRV_init_desktop(void)\n{\n' + vd.MONITOR_INIT + '\n}\n' + DESKTOP
        result, status = vd.patch_desktop(source, True, True)
        self.assertEqual(status, 'injected')
        self.assertNotIn('host_monitor_rects', result)
        self.assertIn('host_primary_rect = get_host_primary_monitor_rect();', result)
        self.assertIn('NtUserGetPrimaryMonitorRect()', result)
        self.assertEqual(vd.patch_desktop(result, True), (result, 'already'))
        old = result.replace(vd.PRIMARY_FULLSCREEN, vd.WINDOWED)
        self.assertEqual(vd.patch_desktop(old, True), (result, 'injected'))
        self.assertIn(vd.MONITOR_DECL, vd.patch_desktop(source, True, False)[0])

    def test_decorations_are_scoped_to_desktop(self):
        other = '/* MWM_FUNC_MINIMIZE | MWM_FUNC_MAXIMIZE | MWM_FUNC_CLOSE */\n'
        result, status = vd.patch_mwm_hints(other + WINDOW)
        self.assertEqual(status, 'injected')
        self.assertIn('MWM_DECOR_MAXIMIZE | MWM_DECOR_RESIZEH', result)
        self.assertIn('else ordinary_game_window();', result)
        self.assertEqual(vd.patch_mwm_hints(result), (result, 'already'))
        reformatted = result.replace(' | ', '|').replace('termux_winex11_vd', 'downstream')
        self.assertEqual(vd.patch_mwm_hints(reformatted), (reformatted, 'already'))

    def test_missing_decoration_cannot_report_success(self):
        for desktop, window in [('', WINDOW), (DESKTOP, ''), (DESKTOP, WINDOW + 'steam_proton')]:
            with self.subTest(desktop=bool(desktop), window=bool(window)), tempfile.TemporaryDirectory() as root:
                path = Path(root) / 'dlls/winex11.drv'
                path.mkdir(parents=True)
                (path / 'desktop.c').write_text(desktop)
                (path / 'window.c').write_text(window)
                run = subprocess.run([sys.executable, vd.__file__, '--proton', root],
                                     text=True, capture_output=True)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn('missing Proton desktop fixes', run.stderr)
