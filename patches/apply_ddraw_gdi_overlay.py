#!/usr/bin/env python3
"""Apply DWProton b94c928c + 945b19f2 after inject_ddraw_zink_gdi.py."""
import sys
from pathlib import Path

INLINE = r"""    /* Zink/Turnip (Android) silently drops presents; auto-detect via wined3d
     * and use the GDI frontbuffer path there. WINED3D_DDRAW_FORCE_GDI forces
     * it, WINED3D_DDRAW_FORCE_GDI_DISABLE disables it. */
    if (getenv("WINED3D_DDRAW_FORCE_GDI")
            || (!getenv("WINED3D_DDRAW_FORCE_GDI_DISABLE")
                && wined3d_adapter_is_broken_present(ddraw->wined3d_adapter)))
        goto gdi_path;
"""

HELPER = r"""static BOOL ddraw_uses_gdi_frontbuffer(struct ddraw *ddraw)
{
    /* Zink/Turnip (Android) silently drops presents; auto-detect via wined3d
     * and use the GDI frontbuffer path there. WINED3D_DDRAW_FORCE_GDI forces
     * it, WINED3D_DDRAW_FORCE_GDI_DISABLE disables it. */
    return getenv("WINED3D_DDRAW_FORCE_GDI")
            || (!getenv("WINED3D_DDRAW_FORCE_GDI_DISABLE")
                && wined3d_adapter_is_broken_present(ddraw->wined3d_adapter));
}

"""

FLIPPING = r"""    /* GDI only presents the primary surface. Let video renderers retry
     * without an overlay instead of flipping an invisible surface. */
    if ((desc->ddsCaps.dwCaps & (DDSCAPS_OVERLAY | DDSCAPS_FLIP)) == (DDSCAPS_OVERLAY | DDSCAPS_FLIP)
            && ddraw_uses_gdi_frontbuffer(ddraw))
    {
        TRACE("Declining flipping overlay on the GDI frontbuffer path.\n");
        free(texture);
        return DDERR_NOOVERLAYHW;
    }
"""

OVERLAY = r"""    /* GDI cannot composite overlays. Video renderers may retry without
     * back buffers before falling back to an offscreen surface. */
    if ((desc->ddsCaps.dwCaps & DDSCAPS_OVERLAY) && ddraw_uses_gdi_frontbuffer(ddraw))
    {
        TRACE("Declining overlay on the GDI frontbuffer path, caps %#lx.\n", desc->ddsCaps.dwCaps);
        free(texture);
        return DDERR_NOOVERLAYHW;
    }
"""

CALL = '    if (ddraw_uses_gdi_frontbuffer(ddraw))\n        goto gdi_path;\n'
FRONT = '/* This is slow, of course.'
CREATE = '        free(texture);\n        return DDERR_NOOVERLAYHW;\n    }\n\n'
NEXT = '    if (desc->ddsCaps.dwCaps2 & (DDSCAPS2_TEXTUREMANAGE | DDSCAPS2_D3DTEXTUREMANAGE))'


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected DDraw source near {old[:60]!r}')
    return text.replace(old, new, 1)


def apply(text):
    if 'static BOOL ddraw_uses_gdi_frontbuffer(' not in text:
        text = once(text, INLINE, CALL)
        text = once(text, FRONT, HELPER + FRONT)
    if HELPER not in text or CALL not in text or 'gdi_path:' not in text:
        raise ValueError('Incomplete DDraw GDI frontbuffer support')
    if FLIPPING in text:
        text = once(text, FLIPPING, OVERLAY)
    elif OVERLAY not in text:
        text = once(text, CREATE + NEXT, CREATE + OVERLAY + NEXT)
    if text.count(OVERLAY) != 1 or text.count('ddraw_uses_gdi_frontbuffer(ddraw)') != 2:
        raise ValueError('Unexpected DDraw overlay guard')
    return text


if __name__ == '__main__':
    path = Path(sys.argv[1]) / 'dlls/ddraw/surface.c'
    original = path.read_text(encoding='utf-8')
    result = apply(original)
    if original != result:
        path.write_text(result, encoding='utf-8')
    print('[b94c928c + 945b19f2] DDraw GDI overlay guard:',
          'applied' if original != result else 'already applied')
