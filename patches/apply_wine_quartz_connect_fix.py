#!/usr/bin/env python3
"""Propagate VFW_E_ALREADY_CONNECTED from IGraphBuilder::Connect().

Wine's autoplug() currently treats a direct connection failure with
VFW_E_ALREADY_CONNECTED like any other failure and keeps searching for
intermediate filters. Some games connect a source pin to a target pin in a
retry loop and treat VFW_E_ALREADY_CONNECTED as "this pin is already wired,
done". Because autoplug() turns that code into VFW_E_CANNOT_CONNECT, those
games retry forever and fill the log with registry filter scans.

Keep the autoplug behaviour for recursive connections, but return the native
VFW_E_ALREADY_CONNECTED code immediately for the top-level Connect() call.
"""
import argparse
from pathlib import Path
import re

SENTINEL = "Report an already connected pin without autoplugging"
CONDITION_RE = re.compile(
    r"^(?P<indent>[ \t]*)if\s*\(\s*SUCCEEDED\s*\(\s*hr\s*\)\s*\|\|\s*"
    r"hr\s*==\s*VFW_E_NOT_CONNECTED\s*\|\|\s*"
    r"hr\s*==\s*VFW_E_NO_AUDIO_HARDWARE\s*\)",
    re.MULTILINE,
)


def patch_text(text):
    if SENTINEL in text:
        return text, "already applied"
    matches = list(CONDITION_RE.finditer(text))
    if len(matches) != 1:
        raise RuntimeError(f"expected one autoplug direct-connect condition, found {len(matches)}")
    match = matches[0]
    indent = match.group("indent")
    replacement = (
        f"{indent}/* {SENTINEL}. Native Connect() returns VFW_E_ALREADY_CONNECTED\n"
        f"{indent} * when the requested pin is already connected; games rely on that\n"
        f"{indent} * code to stop their connection retry loop. */\n"
        f"{indent}if (SUCCEEDED(hr) || hr == VFW_E_NOT_CONNECTED || hr == VFW_E_NO_AUDIO_HARDWARE\n"
        f"{indent}        || (hr == VFW_E_ALREADY_CONNECTED && !recursion_depth))"
    )
    return text[:match.start()] + replacement + text[match.end():], "applied"


def apply_fix(source):
    source = Path(source).resolve()
    path = source / "dlls/quartz/filtergraph.c"
    if not path.is_file():
        return f"skip: {source} has no dlls/quartz/filtergraph.c"
    text = path.read_text(encoding="utf-8", errors="surrogateescape")
    patched, status = patch_text(text)
    if status == "applied":
        path.write_text(patched, encoding="utf-8", errors="surrogateescape")
    return f"{status}: quartz Connect already-connected propagation"


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    try:
        print(apply_fix(args.source))
    except (OSError, RuntimeError) as exc:
        parser.exit(1, f"Wine quartz Connect fix: {exc}\n")


if __name__ == "__main__":
    main()
