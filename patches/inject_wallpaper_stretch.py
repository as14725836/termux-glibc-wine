#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Make Wine's PaintDesktop() stretch the wallpaper to fill the whole desktop.
Upstream Wine centers the wallpaper bitmap at its native pixel size with
BitBlt(), so a small wallpaper leaves a plain-color border on high-resolution
desktops. brunodev85/wine-10.10-custom fixed this by replacing that BitBlt()
with StretchBlt() over the desktop rect. This injector applies the same change
to any Wine branch, idempotently.
Usage:
    python3 inject_wallpaper_stretch.py <wine-source-root>
Final line: injected / already / skip / no-match / error
"""
import io
import os
import sys

REL = os.path.join("dlls", "user32", "desktop.c")
MARKER = "termux_wallpaper_stretch"

STRETCH_CORE = "deskSize.cx = rect.right - rect.left;"

OLD = """                x = (rect.left + rect.right - bitmapSize.cx) / 2;
                y = (rect.top + rect.bottom - bitmapSize.cy) / 2;
                if (x < 0) x = 0;
                if (y < 0) y = 0;
                BitBlt( hdc, x, y, bitmapSize.cx, bitmapSize.cy, hMemDC, 0, 0, SRCCOPY );"""

NEW = """                /* %s: stretch wallpaper to fill desktop (10.10-custom parity) */
                SIZE deskSize;
                deskSize.cx = rect.right - rect.left;
                deskSize.cy = rect.bottom - rect.top;
                StretchBlt( hdc, 0, 0, deskSize.cx, deskSize.cy, hMemDC, 0, 0, bitmapSize.cx, bitmapSize.cy, SRCCOPY );""" % MARKER


def main():
    if len(sys.argv) < 2:
        print("usage: inject_wallpaper_stretch.py <wine-source-root>")
        sys.exit(2)
    root = os.path.abspath(sys.argv[1])
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        print("skip")
        return
    with io.open(path, "r", encoding="utf-8", errors="surrogateescape") as f:
        src = f.read()
    if MARKER in src:
        print("already")
        return
    # 源码原生已带 10.10 定制版同款 StretchBlt 拉伸（如 wine-10.10-custom）
    if STRETCH_CORE in src and "StretchBlt" in src:
        print("already")
        return
    if OLD not in src:
        print("no-match")
        return
    out = src.replace(OLD, NEW, 1)
    if out == src:
        print("no-match")
        return
    with io.open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(out)
    print("injected")


if __name__ == "__main__":
    main()
