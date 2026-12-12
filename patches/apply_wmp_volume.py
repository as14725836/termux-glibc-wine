#!/usr/bin/env python3
"""Apply WMP volume fix 37dbc7824ec6141a062df0bc770b76f211c548dd."""
import argparse
from pathlib import Path
import re

FORMULA = "v = v <= 0 ? -10000 : v >= 100 ? 0 : (LONG)(2000.0 * log10(v / 100.0));"
OLD = r"v\s*=\s*10000\s*\*\s*v\s*/\s*100\s*-\s*10000\s*;"
HELPER = r"static LONG get_effective_volume\(LONG volume\)\s*\{\s*if \(volume == DSBVOLUME_MIN\)\s*return volume;\s*return min\(volume \+ 5000, DSBVOLUME_MAX\);\s*\}"
COMMENT = ("/* Apply the distribution's default DirectShow audio compensation. Preserve\n"
           " * explicit mute and keep IBasicAudio reporting the requested volume. */\n")

def transform(player, quartz):
    match = re.search(r"static HRESULT WINAPI WMPSettings_put_volume\([^)]*\)\s*\{.*?^\}", player, re.M | re.S)
    if not match:
        raise ValueError("unrecognized WMPSettings_put_volume implementation")
    body = match.group()
    if FORMULA not in body:
        body, count = re.subn(OLD, FORMULA, body)
        if count != 1:
            raise ValueError("unrecognized WMP volume conversion; refusing to skip")
        player = player[:match.start()] + body + player[match.end():]
    if not re.search(r"^#include\s*<math.h>", player, re.M):
        anchor = '#include "wmp_private.h"'
        if player.count(anchor) != 1:
            raise ValueError("missing WMP include anchor")
        player = player.replace(anchor, anchor + "\n#include <math.h>", 1)
    if "get_effective_volume" in quartz:
        quartz, count = re.subn(HELPER, "", quartz)
        if count != 1:
            raise ValueError("unrecognized quartz compensation helper")
        quartz = quartz.replace(COMMENT, "")
        quartz = quartz.replace("get_effective_volume(filter->volume)", "filter->volume")
        quartz = quartz.replace("get_effective_volume(volume)", "volume")
        if "get_effective_volume" in quartz:
            raise ValueError("unrecognized quartz compensation caller")
    return player, quartz

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    paths = [args.source / "dlls/wmp/player.c", args.source / "dlls/quartz/dsoundrender.c"]
    original = [p.read_text() for p in paths]
    updated = transform(*original)
    if args.check and tuple(original) != updated:
        raise SystemExit("ERROR: WMP logarithmic volume fix missing or overwritten")
    for path, old, new in zip(paths, original, updated):
        if old != new:
            path.write_text(new)
    print("WMP logarithmic volume: verified" if args.check else "WMP logarithmic volume: applied/verified (no quartz gain)")

if __name__ == "__main__":
    main()
