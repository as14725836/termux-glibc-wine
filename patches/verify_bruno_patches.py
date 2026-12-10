#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify the bruno per-branch patches.

Two modes:
  1) No argument: verify every patches/bruno/*.patch is well-formed and
     matches the MANIFEST.json entry (structure check).
  2) With a wine source dir: for each patch, report whether it applies
     cleanly (`git apply --check`) to that tree, so the whole patch set can
     be verified against every branch base in CI.

Usage:
  verify_bruno_patches.py [wine-source-dir] [patches-dir]

Exit code is 0 when all structural checks pass; source-dir apply results
are reported but do not fail (a patch is expected to match only its own
branch base).
"""
import json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "bruno")
SRC = sys.argv[1] if len(sys.argv) > 1 else None

manifest_path = os.path.join(PDIR, "MANIFEST.json")
if not os.path.isfile(manifest_path):
    print("ERROR: missing MANIFEST.json in", PDIR); sys.exit(1)
manifest = json.load(open(manifest_path, encoding="utf-8"))

fail = 0
seen = set()
print("== structural check ==")
for branch, info in manifest["branches"].items():
    p = info["patch"]
    seen.add(p)
    fp = os.path.join(PDIR, p)
    if not os.path.isfile(fp):
        print("  FAIL", branch, "missing", p); fail += 1; continue
    data = open(fp, "rb").read()
    if b"diff --git a/" not in data:
        print("  FAIL", branch, p, "not a git patch"); fail += 1; continue
    # 禁止冲突标记
    if b"\n<<<<<<<" in data or b"\n>>>>>>>" in data:
        print("  FAIL", branch, p, "contains conflict markers"); fail += 1; continue
    if b"configure~" in data or b"autom4te.cache" in data:
        print("  FAIL", branch, p, "contains build junk"); fail += 1; continue
    print("  OK  ", branch, p, "%d KB" % (len(data)//1024),
          "applied=%s skipped=%s" % (info.get("applied"), info.get("skipped")))

if SRC:
    if not os.path.isdir(os.path.join(SRC, ".git")):
        print("ERROR: not a git work tree:", SRC); sys.exit(1)
    print("== apply check against", SRC, "==")
    for p in sorted(seen):
        fp = os.path.join(PDIR, p)
        r = subprocess.run(["git", "-C", SRC, "apply", "--check", fp],
                           capture_output=True, text=True)
        result = "APPLIES" if r.returncode == 0 else "skip"
        print("  %-20s %s" % (p, result))

print("structural failures:", fail)
sys.exit(1 if fail else 0)