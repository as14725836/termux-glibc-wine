# -*- coding: utf-8 -*-
"""Default GDI glyph masks to grayscale, keep upstream hinting.

Equivalent to as14725836/wine@upgrade/dwproton-11.0-17
  win32u: default GDI glyph masks to grayscale

Rationale: several 2D engines (KiriKiri/NScripter style) ask Wine for a glyph
mask via GetGlyphOutline(), then apply their own color + outline.  Wine enables
LCD subpixel rendering by default on FreeType >= 2.8.1, so the returned bitmap
has per-channel coverage; an engine that reads it as a plain grayscale mask
then shows colored fringes and horizontal "毛边".  Forcing grayscale fixes that.

IMPORTANT: hinting is intentionally NOT touched.
  is_hinting_enabled() is left exactly as upstream (returns TRUE when FreeType
  uses the TrueType bytecode interpreter).  Disabling hinting makes stems land
  on fractional pixel positions, so every glyph gets spread over two columns at
  ~50% coverage: GDI text (wine's own menus / dialogs / virtual desktop) then
  looks noticeably paler and blurrier than a stock wine build.
  Grayscale without hinting is the worst of both worlds; grayscale + hinting
  keeps masks fringe-free AND keeps stems snapped to the pixel grid.
"""
import re
import sys
from pathlib import Path

SUBPIXEL_BODY = '''static BOOL is_subpixel_rendering_enabled( void )
{
    /* Keep GDI glyph masks in grayscale.  Many 2D engines treat the returned
     * bitmap as a plain alpha mask before adding their own outline/color; LCD
     * subpixel bitmaps then turn into colored fringes and horizontal fuzz.
     * Hinting is left untouched so glyph stems stay pixel-aligned. */
    return FALSE;
}'''


def _block_end(src, open_pos):
    """Return the position just after the matching closing brace."""
    depth = 0
    i = open_pos
    n = len(src)
    while i < n:
        c = src[i]
        if c == '/' and i + 1 < n and src[i + 1] == '/':
            nl = src.find('\n', i + 2)
            if nl < 0:
                return n
            i = nl + 1
            continue
        if c == '/' and i + 1 < n and src[i + 1] == '*':
            end = src.find('*/', i + 2)
            if end < 0:
                return n
            i = end + 2
            continue
        if c in ('"', "'"):
            quote = c
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _replace_function(src, name, replacement):
    pat = re.compile(
        r'static\s+BOOL\s+' + re.escape(name) + r'\s*\([^;{}]*\)\s*\{',
        re.MULTILINE,
    )
    m = pat.search(src)
    if not m:
        return src, 'missing'
    open_pos = src.find('{', m.start(), m.end())
    end = _block_end(src, open_pos)
    if open_pos < 0 or end is None:
        return src, 'missing'
    current = src[m.start():end]
    # Normalize whitespace for an idempotency check.
    norm = lambda s: re.sub(r'\s+', '', s)
    if norm(current) == norm(replacement):
        return src, 'already'
    return src[:m.start()] + replacement + src[end:], 'injected'


def inject(src):
    # Only the subpixel policy is overridden.  is_hinting_enabled() and
    # everything else in win32u/freetype.c stay byte-identical to upstream, so
    # GDI text keeps the same sharpness as a stock wine build.
    src, st = _replace_function(src, 'is_subpixel_rendering_enabled', SUBPIXEL_BODY)
    if st == 'missing':
        return src, 'no-match', ['is_subpixel_rendering_enabled']
    return src, ('injected' if st == 'injected' else 'already'), []


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    target = root / 'dlls' / 'win32u' / 'freetype.c'
    if not target.is_file():
        print('skip: %s not found' % target)
        print('skip')
        return 0
    data = target.read_text(encoding='utf-8', errors='surrogateescape')
    out, status, missing = inject(data)
    if status == 'injected':
        target.write_text(out, encoding='utf-8', errors='surrogateescape')
    if missing:
        print('missing: ' + ', '.join(missing))
    print('win32u font grayscale: %s' % status)
    print(status)
    return 0 if status in ('injected', 'already', 'skip') else 1


if __name__ == '__main__':
    sys.exit(main())
