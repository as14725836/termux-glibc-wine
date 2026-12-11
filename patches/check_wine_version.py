#!/usr/bin/env python3
"""Reject Wine sources older than version 10 before patching or compiling."""
import re
import sys
from pathlib import Path


def check(root):
    version = (Path(root) / "VERSION").read_text().strip()
    match = re.fullmatch(r"(?:Wine version )?(\d+)\.\d+[^\n]*", version)
    if not match or int(match[1]) < 10:
        raise ValueError(f"Only Wine 10 and newer are supported; VERSION={version!r}")
    print(f"Wine version accepted: {version}")


if __name__ == "__main__":
    try:
        check(sys.argv[1])
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
