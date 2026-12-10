#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify the bruno semantic-injection patch set.

Two modes:
  1) No source dir: structural check — MANIFEST, engine, commit diffs are all
     present, well-formed, and free of conflict markers / build junk.
  2) With a wine source dir: run the semantic engine in scan mode and report
     per-commit applied/already/skip/failed counts (warning only, never fails).
Usage:
  verify_bruno_patches.py [wine-source-dir] [bruno-dir]
Exit code is 0 when all structural checks pass.
"""
import json, os, subprocess, sys, glob

HERE = os.path.dirname(os.path.abspath(__file__))
PDIR = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "bruno")
SRC = sys.argv[1] if len(sys.argv) > 1 else None
manifest_path = os.path.join(PDIR, "MANIFEST.json")
if not os.path.isfile(manifest_path):
    print("ERROR: missing MANIFEST.json in", PDIR); sys.exit(1)
manifest = json.load(open(manifest_path, encoding="utf-8"))
fail = 0

engine = os.path.join(PDIR, "semantic_apply.py")
commits = os.path.join(PDIR, "commits")
print("== structural check ==")
if not os.path.isfile(engine):
    print("  FAIL missing semantic engine", engine); fail += 1
else:
    r = subprocess.run([sys.executable, "-m", "py_compile", engine], capture_output=True, text=True)
    if r.returncode != 0:
        print("  FAIL engine syntax", r.stderr[:200]); fail += 1
    else:
        print("  OK   engine", os.path.basename(engine))
if not os.path.isdir(commits):
    print("  FAIL missing commits dir", commits); fail += 1
else:
    diffs = sorted(glob.glob(os.path.join(commits, "*.diff")))
    print("  OK   commit diffs:", len(diffs))
    if manifest.get("injected_commits") and len(diffs) < manifest["injected_commits"]:
        print("  FAIL expected >=%d commit diffs, got %d" % (manifest["injected_commits"], len(diffs))); fail += 1
    for fp in diffs:
        bn = os.path.basename(fp)
        # skip commits explicitly declared as excluded in MANIFEST (esync, binary icons)
        skipped = [k for k in manifest.get("skipped", {}) if bn.startswith(k)]
        if skipped:
            print("  SKIP  ", bn, "(manifest: %s)" % manifest["skipped"][skipped[0]][:40])
            continue
        data = open(fp, "rb").read()
        if b"diff --git a/" not in data:
            print("  FAIL not a git patch:", bn); fail += 1; continue
        if b"\n<<<<<<<" in data or b"\n>>>>>>>" in data:
            print("  FAIL conflict markers:", bn); fail += 1; continue
        if b"configure~" in data or b"autom4te.cache" in data:
            print("  FAIL build junk:", bn); fail += 1; continue
    if fail == 0:
        print("  OK   all commit diffs well-formed (no conflicts/junk)")

# check targeted per-branch patches if present
tdir = os.path.join(PDIR, "targeted")
if os.path.isdir(tdir):
    tman_path = os.path.join(tdir, "MANIFEST.json")
    if os.path.isfile(tman_path):
        tman = json.load(open(tman_path, encoding="utf-8"))
        print("== targeted patches check ==")
        for branch, info in tman.get("branches", {}).items():
            p = os.path.join(tdir, info["patch"])
            if not os.path.isfile(p):
                print("  FAIL", branch, "missing", info["patch"]); fail += 1; continue
            data = open(p, "rb").read()
            ok = b"diff --git a/" in data and b"\n<<<<<<<" not in data and b"autom4te.cache" not in data
            print("  %-20s %-22s %8dB %s" % (branch, info["patch"], len(data),
                  "OK" if ok else "FAIL",))
            if not ok: fail += 1
            elif info.get("apply_check") != "PASS":
                print("     WARN manifest apply_check =", info.get("apply_check"))

if SRC and os.path.isdir(SRC):
    if os.path.isfile(engine):
        print("== semantic scan against", SRC, "==")
        diffs = sorted(glob.glob(os.path.join(commits, "*.diff")))
        cmd = [sys.executable, engine, "scan", SRC, "/dev/null"] + diffs
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            try:
                rep = json.loads(r.stdout.strip().splitlines()[-1])
                tot = {k: sum(x.get(k,0) for x in rep.get("results",[]))
                       for k in ("total","applied","already","skip","failed")}
                print("  hunk totals:", tot)
                bad = [x["commit"] for x in rep.get("results",[]) if x.get("failed")]
                print("  commits with failed hunks (warnings only):", len(bad))
            except Exception as e:
                print("  WARN parse report:", str(e)[:120])
        else:
            print("  WARN engine scan produced no report:", r.stderr[:160])

print("structural failures:", fail)
sys.exit(1 if fail else 0)