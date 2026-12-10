#!/usr/bin/env python3
"""Version-adaptive, idempotent SiglusEngine WMP video patch applier.

The patch is kept as a set of per-version variants next to this script:

  wmp-siglus-video.patch            wine 9.0 .. 11.20
      Legacy dlls/wmp/oleobj.c windowless block:
          ...CanWindowlessActivate(...);
          IOleInPlaceSiteWindowless_Release(ipsite_windowless);   <- removed
          ipsiteex = (IOleInPlaceSiteEx*)ipsite_windowless;       <- raw cast

  wmp-siglus-video-11.21plus.patch  wine 11.21 and newer
      Upstream rewrote that block (QueryInterface for IOleInPlaceSiteEx and
      Release *after* use), so the hunk that deleted the early Release no
      longer applies and is obsolete. Only that one hunk is dropped; every
      other hunk is byte-identical to the legacy patch.

Selection is fingerprint based, never version-string based, so it works for
every branch we build (wine upstream, wine-staging, WinNative-Emu/proton-wine,
GameNative/proton-wine, ValveSoftware/wine, ...) whose version naming differs:

  1. legacy fingerprint present  -> legacy patch first
  2. otherwise                   -> 11.21plus patch first
  3. whichever passes `git apply --check` is used (both are tried)
  4. if no whole-patch variant fits, fall back to hunk-by-hunk application so
     a partially diverged tree still gets every hunk that does apply

Idempotence: a reverse-check of any variant that succeeds means the tree is
already patched, so repeated runs report "already".

Usage: apply_wmp_siglus.py <wine-source-dir>

Prints diagnostics, then exactly one result token as the LAST line:

  applied              patch fully applied by this run
  already              tree was already patched (no-op)
  partial:<n>/<m>      <n> of <m> hunks applied; the rest could not be placed
  skip:<reason>        nothing applied (missing files, no patch file, ...)

The exit code is always 0: a skip must never break a build. Every result
other than "applied"/"already" also emits a GitHub ::warning:: annotation so
the skip shows up yellow in the Actions UI instead of being silently lost.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LEGACY = "wmp-siglus-video.patch"
MODERN = "wmp-siglus-video-11.21plus.patch"

# Files the patch touches; all of them must exist for any hunk to make sense.
REQUIRED = [
    "dlls/wmp/player.c",
    "dlls/wmp/oleobj.c",
    "dlls/wmp/wmp_private.h",
    "include/wmp.idl",
]

# Source fingerprints telling us which shape dlls/wmp/oleobj.c has.
LEGACY_FINGERPRINTS = [
    "ipsiteex = (IOleInPlaceSiteEx*)ipsite_windowless;",
    "ipsiteex = (IOleInPlaceSiteEx *)ipsite_windowless;",
]


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)


def warn(msg):
    print("::warning::Siglus WMP patch: %s" % msg)


def split_files(patch_text):
    """Split a unified diff into [(path, file_block_text)]."""
    blocks = []
    for part in re.split(r"(?m)^(?=--- a/)", patch_text):
        m = re.match(r"--- a/(\S+)\n", part)
        if not m:
            continue
        blocks.append((m.group(1), part))
    return blocks


def split_hunks(file_block):
    """Split a single file block into (header, [hunk, ...])."""
    m = re.search(r"(?m)^\+\+\+ b/\S+\n", file_block)
    if not m:
        return file_block, []
    header = file_block[:m.end()]
    body = file_block[m.end():]
    return header, [h for h in re.split(r"(?m)^(?=@@ )", body) if h.strip()]


def apply_hunks_individually(src, patch_path):
    """Last-resort: place every hunk that still fits, skip the rest.

    Hunks that a previous run already placed are recognised by a reverse
    check, so re-running on a partially patched tree stays stable instead of
    reporting bogus conflicts.
    """
    text = open(patch_path, encoding="utf-8", errors="replace").read()
    tmp = os.path.join(src, ".wmp_hunk.tmp")
    applied = satisfied = total = 0
    skipped = []
    try:
        for path, block in split_files(text):
            header, hunks = split_hunks(block)
            total += len(hunks)
            for i, hunk in enumerate(hunks, 1):
                open(tmp, "w", encoding="utf-8").write(header + hunk)
                if run(["git", "apply", "--reverse", "--check", tmp], src).returncode == 0:
                    satisfied += 1          # already in place from an earlier run
                    continue
                if run(["git", "apply", "--check", tmp], src).returncode == 0:
                    if run(["git", "apply", tmp], src).returncode == 0:
                        applied += 1
                        satisfied += 1
                        continue
                skipped.append("%s#%d %s" % (path, i, hunk.splitlines()[0]))
    finally:
        if os.path.isfile(tmp):
            os.unlink(tmp)
    return applied, satisfied, total, skipped


def main():
    if len(sys.argv) != 2:
        print("skip:usage")
        return

    src = os.path.abspath(sys.argv[1])
    if not os.path.isdir(src):
        print("skip:no-source-dir")
        return

    variants = []
    for name in (LEGACY, MODERN):
        path = os.path.join(HERE, name)
        if os.path.isfile(path):
            variants.append((name, path))
    if not variants:
        print("skip:no-patch-file")
        return

    missing = [f for f in REQUIRED if not os.path.isfile(os.path.join(src, f))]
    if missing:
        print("skip:missing-wmp-files (%s)" % ", ".join(missing))
        return

    # 1) fingerprint: which shape is this tree?
    try:
        oleobj = open(os.path.join(src, "dlls/wmp/oleobj.c"),
                      encoding="utf-8", errors="replace").read()
    except OSError:
        print("skip:unreadable-oleobj")
        return
    legacy_tree = any(fp in oleobj for fp in LEGACY_FINGERPRINTS)
    print("windowless block shape: %s" % ("legacy (<= 11.20)" if legacy_tree
                                          else "rewritten (>= 11.21)"))

    order = [v for v in variants if v[0] == (LEGACY if legacy_tree else MODERN)]
    order += [v for v in variants if v not in order]

    # 2) idempotence: already patched by any variant?
    for name, path in order:
        if run(["git", "apply", "--reverse", "--check", path], src).returncode == 0:
            print("already patched (reverse-check ok: %s)" % name)
            print("already")
            return

    # 3) whole-patch variants
    for name, path in order:
        res = run(["git", "apply", "--check", path], src)
        if res.returncode == 0:
            if run(["git", "apply", path], src).returncode == 0:
                print("applied via %s" % name)
                print("applied")
                return
            warn("%s passed --check but failed to apply" % name)
        else:
            first = (res.stdout.strip().splitlines() or ["?"])[0]
            print("variant %s not applicable: %s" % (name, first))

    # 4) hunk-by-hunk fallback
    for name, path in order:
        applied, satisfied, total, skipped = apply_hunks_individually(src, path)
        if satisfied == 0:
            print("hunk fallback via %s: nothing applied" % name)
            continue
        print("hunk fallback via %s: %d/%d hunks in place (%d placed now)"
              % (name, satisfied, total, applied))
        for s in skipped:
            print("  skipped: %s" % s)
        if satisfied == total:
            print("applied" if applied else "already")
        else:
            warn("%s: only %d/%d hunks in place; skipped: %s"
                 % (name, satisfied, total, "; ".join(skipped)))
            print("partial:%d/%d" % (satisfied, total))
        return

    warn("no variant applied (tree diverged from all known shapes)")
    print("skip:incompatible")


if __name__ == "__main__":
    main()
