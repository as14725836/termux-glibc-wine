#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Load 32-bit native PE images at their preferred ImageBase.

Wine assigns a "dynamic base" (from the 0x60000000-0x7c000000 free range) to
any DLL that has DYNAMIC_BASE (0x40) in DllCharacteristics, ignoring the
ImageBase from the PE header.  Windows instead keeps the preferred base
whenever it is free.

Themida-packed 32-bit modules (e.g. lunarisfiliacn.dll, ImageBase=0x10000000,
dllchars=0x0140) resolve their own module by that header ImageBase.  Under
Wine the module is relocated to 0x7AD80000, so

    LdrGetDllFullName module 10000000  ->  GetModuleFileNameW ""

fails, the packer aborts its self-check and spins forever in
RtlGetExtendedContextLength2 until the stack overflows.

This injector makes map_image_view() try image_info->base (the preferred
base) before the server-assigned map_addr, for non-builtin i386 images only,
and relaxes the server-side consistency check so the view is accepted at the
preferred base.  When the preferred base is not available the original code
path runs unchanged, so existing behaviour is preserved.

Note: builtin 32-bit DLLs (wine's own syswow64 modules) keep their preferred
base only when it is >= 0x60000000; tzres.dll otherwise takes 0x10000000 and
steals the ImageBase that the packed application DLL asks for.
Set WINE_NO_PREFER_IMAGE_BASE=1 to disable the new behaviour at runtime.

Usage: python3 inject_prefer_image_base.py <wine-src-root>
Prints injected / already / skip as the last line.
"""
import os
import sys

MARKER = "wine_prefer_image_base_hack"
MARKER2 = "wine_builtin_low_base_hack"
REL_CLIENT = os.path.join("dlls", "ntdll", "unix", "virtual.c")
REL_SERVER = os.path.join("server", "mapping.c")

HELPER = r"""/* wine_prefer_image_base_hack: allow disabling at runtime */
static BOOL wine_prefer_image_base_disabled(void)
{
    const char *env = getenv( "WINE_NO_PREFER_IMAGE_BASE" );
    return env && env[0] && env[0] != '0';
}

"""

CLIENT_CALL = r"""    /* wine_prefer_image_base_hack: use the preferred ImageBase of 32-bit
     * native images (Themida packed DLLs look themselves up by it). */
    if (!image_info->wine_builtin && !image_info->wine_fakedll &&
        image_info->machine == IMAGE_FILE_MACHINE_I386 &&
        image_info->base && !(image_info->base >> 32) &&
        !wine_prefer_image_base_disabled())
    {
        base = wine_server_get_ptr( image_info->base );
        if ((ULONG_PTR)base == image_info->base)
        {
            status = map_view( view_ret, base, size, alloc_type, vprot, limit_low, limit_high, 0 );
            if (!status)
            {
                if (image_info->map_addr && image_info->map_addr != image_info->base)
                    WARN( "prefer-image-base: %p (preferred) instead of %p (dynamic)\n",
                          base, (void *)(ULONG_PTR)image_info->map_addr );
                image_info->map_addr = image_info->base;
                return status;
            }
        }
    }

"""

CLIENT_ANCHOR = "    /* first try the specified base */"
HELPER_ANCHOR = " *             map_image_view"
HELPER2 = r"""/* wine_builtin_low_base_hack: builtin 32-bit DLLs must not grab the low
 * ImageBase range that application DLLs ask for (e.g. tzres.dll at 0x10000000). */
static BOOL wine_builtin_low_base_hack( const struct pe_image_info *image_info )
{
    if (wine_prefer_image_base_disabled()) return FALSE;
    return image_info->wine_builtin && (image_info->image_charact & IMAGE_FILE_DLL) &&
           image_info->machine == IMAGE_FILE_MACHINE_I386 &&
           image_info->base && !(image_info->base >> 32) &&
           image_info->base < 0x60000000;
}
"""
CLIENT_ELSE_OLD = r"""    else
    {
        base = wine_server_get_ptr( image_info->base );
        if ((ULONG_PTR)base != image_info->base) base = NULL;
    }
"""
CLIENT_ELSE_NEW = r"""    else if (wine_builtin_low_base_hack( image_info ))
    {
        /* wine_builtin_low_base_hack: put builtin 32-bit DLLs into the dynamic
         * top-down range, keeping the low ImageBase range free. */
        base = NULL;
        top_down = TRUE;
    }
    else
    {
        base = wine_server_get_ptr( image_info->base );
        if ((ULONG_PTR)base != image_info->base) base = NULL;
    }
"""


SERVER_OLD = r"""        if (view->base != (mapping->image.map_addr ? mapping->image.map_addr : mapping->image.base) + req->offset)
            set_error( STATUS_IMAGE_NOT_AT_BASE );"""

SERVER_NEW = r"""        if (view->base != (mapping->image.map_addr ? mapping->image.map_addr : mapping->image.base) + req->offset)
        {
            /* wine_prefer_image_base_hack: the client mapped the image at its
             * preferred base; drop the dynamic base for this mapping. */
            if (view->base == mapping->image.base + req->offset)
                mapping->image.map_addr = 0;
            else
                set_error( STATUS_IMAGE_NOT_AT_BASE );
        }"""


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


SERVER_NEW = r"""        if (view->base != (mapping->image.map_addr ? mapping->image.map_addr : mapping->image.base) + req->offset)
        {
            /* wine_prefer_image_base_hack: the client mapped the image at its
             * preferred base; drop the dynamic base for this mapping. */
            if (view->base == mapping->image.base + req->offset)
                mapping->image.map_addr = 0;
            else if (mapping->image.wine_builtin && (mapping->image.image_charact & IMAGE_FILE_DLL) &&
                     mapping->image.machine == IMAGE_FILE_MACHINE_I386)
            {
                /* wine_builtin_low_base_hack: builtin 32-bit DLL mapped away from
                 * its preferred base to keep the low ImageBase range free. */
                mapping->image.base = view->base - req->offset;
                mapping->image.map_addr = 0;
            }
            else
                set_error( STATUS_IMAGE_NOT_AT_BASE );
        }"""

def main():
    if len(sys.argv) < 2:
        print("usage: inject_prefer_image_base.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    client = os.path.join(root, REL_CLIENT)
    server = os.path.join(root, REL_SERVER)
    missing = [p for p in (client, server) if not os.path.isfile(p)]
    if missing:
        for p in missing:
            print("not present, skip: %s" % os.path.relpath(p, root))
        print("skip")
        return 0
    ctext = read_text(client)
    stext = read_text(server)

    states = []
    # ---- part 1: native 32-bit images keep their preferred ImageBase ----
    if MARKER in ctext and MARKER in stext:
        states.append("already")
    else:
        if ctext.count(CLIENT_ANCHOR) != 1:
            print("virtual.c: map_image_view anchor not found (%d)" % ctext.count(CLIENT_ANCHOR))
            print("skip")
            return 0
        if SERVER_OLD not in stext:
            print("server/mapping.c: map_image_view check anchor not found")
            print("skip")
            return 0
        pos = ctext.find(CLIENT_ANCHOR)
        line_start = ctext.rfind(chr(10), 0, pos) + 1
        ctext = ctext[:line_start] + CLIENT_CALL + ctext[line_start:]
        hpos = ctext.find(HELPER_ANCHOR)
        assert hpos != -1
        hline = ctext.rfind("/*", 0, hpos)
        ctext = ctext[:hline] + HELPER + ctext[hline:]
        stext = stext.replace(SERVER_OLD, SERVER_NEW, 1)
        states.append("injected")

    # ---- part 2: builtin 32-bit DLLs must not occupy the low ImageBase range ----
    if MARKER2 in ctext and MARKER2 in stext:
        states.append("already")
    else:
        if CLIENT_ELSE_OLD not in ctext:
            print("virtual.c: map_image_view base selection anchor not found")
            print("skip")
            return 0
        hpos = ctext.find(HELPER_ANCHOR)
        hline = ctext.rfind("/*", 0, hpos)
        ctext = ctext[:hline] + HELPER2 + ctext[hline:]
        ctext = ctext.replace(CLIENT_ELSE_OLD, CLIENT_ELSE_NEW, 1)
        states.append("injected")

    if states == ["already", "already"]:
        print("prefer-image-base: already injected")
        print("already")
        return 0
    write_text(client, ctext)
    write_text(server, stext)
    print("prefer-image-base: part1=%s part2=%s (virtual.c + server/mapping.c)" % (states[0], states[1]))
    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
