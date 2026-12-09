#!/usr/bin/env python3
"""Universal, idempotent SiglusEngine WMP video patch applier.

Applies the embedded-WMP / IWMPPlayer2 playback fix (originally for Wine 11.8)
to any Wine tree that has the four WMP source files. Verified compatible with
Wine 9.0 through 11.8 because those files are byte-identical across versions;
git apply's fuzzy line-offset handles small divergences.

Usage: apply_wmp_siglus.py <wine-source-dir>
Prints one of: applied | already | skip:<reason>
Exit code is always 0 (a skip must never break a build).
"""
import os, subprocess, sys

PATCH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "wmp-siglus-video.patch")
REQUIRED = ["dlls/wmp/player.c", "dlls/wmp/oleobj.c",
            "dlls/wmp/wmp_private.h", "include/wmp.idl"]

def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)

def main():
    if len(sys.argv) != 2:
        print("skip:usage"); return
    src = os.path.abspath(sys.argv[1])
    if not os.path.isfile(PATCH):
        print("skip:no-patch-file"); return
    if not all(os.path.isfile(os.path.join(src, f)) for f in REQUIRED):
        print("skip:missing-wmp-files"); return
    # Idempotence: reverse-check succeeds only if the patch is already applied.
    if run(["git", "apply", "--reverse", "--check", PATCH], src).returncode == 0:
        print("already"); return
    # Whole-patch preflight; never leave partial/rejected hunks.
    if run(["git", "apply", "--check", PATCH], src).returncode != 0:
        print("skip:incompatible"); return
    if run(["git", "apply", PATCH], src).returncode != 0:
        print("skip:apply-failed"); return
    print("applied")

if __name__ == "__main__":
    main()
