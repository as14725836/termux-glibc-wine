# -*- coding: utf-8 -*-
import io, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from inject_imopara2 import _align_one, ALIGN_MARK, ALIGN_OLD, ALIGN_NEW, MMAP_MARK, MMAP_OLD, MMAP_NEW

def main():
    if len(sys.argv) < 2:
        print("usage: inject_virtual_align.py <wine-source-root>"); sys.exit(2)
    root = os.path.abspath(sys.argv[1])
    vp = os.path.join(root, "dlls", "ntdll", "unix", "virtual.c")
    if not os.path.isfile(vp):
        print("skip"); return
    src = io.open(vp, encoding="utf-8", errors="surrogateescape").read()
    if ALIGN_MARK in src and MMAP_MARK in src:
        print("already"); return
    if ALIGN_MARK in src or MMAP_MARK in src:
        print("already"); return
    out, ast = _align_one(src, ALIGN_MARK, ALIGN_OLD, ALIGN_NEW)
    out, mst = _align_one(out, MMAP_MARK, MMAP_OLD, MMAP_NEW)
    if ast == "injected" or mst == "injected":
        io.open(vp, "w", encoding="utf-8", errors="surrogateescape").write(out)
        print("injected")
    else:
        print("no-match")

if __name__ == "__main__":
    main()
