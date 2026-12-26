#!/usr/bin/env python3
"""Synchronize Wine/Proton source branch choices in .github/workflows/wine.yml.

The manual-dispatch form of wine.yml used to require typing a branch name by
hand, so any typo or stale branch produced a failed build minutes later. This
script keeps one `type: choice` dropdown per source repository, filled with all
remote heads sorted by version (newest first), and rewrites the workflow in
place. Run `sync` after changing the repository list.

Usage:
    python3 tools/wine_source_choices.py sync
    python3 tools/wine_source_choices.py list
"""

from __future__ import annotations

import argparse
import concurrent.futures
import re
import subprocess
import sys
from pathlib import Path

WORKFLOW = Path(".github/workflows/wine.yml")

# Source repository -> clone URL. Only repositories that the build can actually
# check out a branch from belong here.
REPOSITORIES = {
    "winnative": "https://github.com/WinNative-Emu/proton-wine.git",
    "gamenative": "https://github.com/GameNative/proton-wine.git",
    "valve-wine": "https://github.com/ValveSoftware/wine.git",
    "valve-proton": "https://github.com/ValveSoftware/Proton.git",
    "wine-dwproton": "https://dawn.wine/dawn-winery/wine-dwproton.git",
    "dwproton": "https://dawn.wine/dawn-winery/dwproton.git",
}

# (input name, repository key, anchor line used only for the very first insert)
INPUTS = [
    ("proton_branch", "winnative", "      proton_commit:"),
    ("gamenative_branch", "gamenative", "      valve_repo:"),
    ("valve_wine_branch", "valve-wine", "      staging_version:"),
    ("valve_proton_branch", "valve-proton", "      staging_version:"),
    ("wine_dwproton_branch", "wine-dwproton", "      staging_version:"),
    ("dwproton_branch", "dwproton", "      staging_version:"),
]

DEFAULTS = {
    "winnative": "proton_11.0",
    "gamenative": "proton_11.0-2",
    "valve-wine": "experimental_10.0",
    "valve-proton": "proton_9.0",
    "wine-dwproton": "dwproton/11.0-18",
    "dwproton": "dwproton/11.0-18",
}

LABELS = {
    "winnative": "WinNative-Emu/proton-wine",
    "gamenative": "GameNative/proton-wine",
    "valve-wine": "ValveSoftware/wine",
    "valve-proton": "ValveSoftware/Proton",
    "wine-dwproton": "dawn.wine/dawn-winery/wine-dwproton",
    "dwproton": "dawn.wine/dawn-winery/dwproton",
}

# Which wine_branch value consumes each dropdown.
SCOPES = {
    "proton_branch": "wine_branch=proton",
    "gamenative_branch": "wine_branch=proton-gamenative",
    "valve_wine_branch": "wine_branch=valve-wine",
    "valve_proton_branch": "wine_branch=valve-proton",
    "wine_dwproton_branch": "wine_branch=wine-dwproton",
    "dwproton_branch": "wine_branch=dwproton",
}

VERSION_RE = re.compile(r"(?<!\d)\d+\.\d+(?:[._-]\d+)*")
INDENT = " " * 6


def natural(text):
    """Split text so that embedded numbers compare by value, not by ASCII."""
    parts = re.split(r"(\d+)", text)
    return tuple(int(p) if p.isdigit() else p.lower() for p in parts)


def sort_branches(names):
    """Sort branch names by dotted version, newest first, then naturally."""
    def key(name):
        match = VERSION_RE.search(name)
        if match:
            version = tuple(-int(x) for x in re.split(r"[._-]", match.group(0)))
            # A bare `11.0` must sort after `11.0-1`, so pad it with +inf:
            # the tuple is negated for descending order, so +inf lands last.
            return (0, version + (float("inf"),), natural(name), name)
        return (1, (), natural(name), name)
    return sorted(names, key=key)


def branches(repository):
    """Return every remote head of a repository; branches only, never tags."""
    url = REPOSITORIES[repository]
    result = subprocess.run(
        ["git", "ls-remote", "--heads", url],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode != 0:
        raise RuntimeError(f"{repository}: {result.stderr.strip()}")
    names = []
    for line in result.stdout.splitlines():
        marker = "\trefs/heads/"
        if marker in line:
            name = line.split(marker, 1)[1].strip()
            if name and not any(ord(c) < 32 for c in name):
                names.append(name)
    if not names:
        raise RuntimeError(f"{repository}: no branches returned")
    return names


def discover():
    """Fetch all repositories concurrently and return a sorted catalogue."""
    catalog = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(REPOSITORIES)) as pool:
        futures = {pool.submit(branches, key): key for key in REPOSITORIES}
        for future in futures:
            key = futures[future]
            catalog[key] = sort_branches(future.result())
    return catalog


def render_input(name, repository, names, default):
    """Render one workflow_dispatch choice input plus its sync markers."""
    label = LABELS[repository]
    scope = SCOPES[name]
    description = (
        f"{label} 分支（共 {len(names)} 个，按版本降序；{scope} 时生效）"
    )
    lines = [
        f"{INDENT}# BEGIN GENERATED: {name}",
        f"{INDENT}{name}:",
        f"{INDENT}  description: '{description}'",
        f"{INDENT}  required: false",
        f"{INDENT}  default: '{default}'",
        f"{INDENT}  type: choice",
        f"{INDENT}  options:",
    ]
    lines += [f"{INDENT}    - '{branch}'" for branch in names]
    lines.append(f"{INDENT}# END GENERATED: {name}")
    return lines


def _block_span(lines, name):
    begin = f"{INDENT}# BEGIN GENERATED: {name}"
    end = f"{INDENT}# END GENERATED: {name}"
    try:
        start = lines.index(begin)
    except ValueError:
        return None
    for index in range(start + 1, len(lines)):
        if lines[index] == end:
            return start, index
    return None


def _field_span(lines, name):
    prefix = f"{INDENT}{name}:"
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            end = index + 1
            while end < len(lines):
                candidate = lines[end]
                if not candidate.strip():
                    break
                if len(candidate) - len(candidate.lstrip()) <= len(INDENT):
                    break
                end += 1
            return index, end
    return None


def _swallow_blank(lines, end):
    while end < len(lines) and not lines[end].strip():
        end += 1
    return end


def sync(path=WORKFLOW):
    """Rewrite the workflow dropdowns; return True when the file changed."""
    catalog = discover()
    text = path.read_text()
    lines = text.splitlines()

    # The legacy free-text valve_branch input is replaced by the two typed
    # dropdowns below. Drop it only when it is not a generated block.
    if _block_span(lines, "valve_branch") is None:
        span = _field_span(lines, "valve_branch")
        if span:
            start, end = span
            end = _swallow_blank(lines, end)
            del lines[start:end]

    for name, repository, anchor in INPUTS:
        names = sort_branches(catalog[repository])
        default = DEFAULTS[repository]
        if default not in names:
            default = names[0]
        block = render_input(name, repository, names, default)

        span = _block_span(lines, name)
        if span:
            start, end = span
            lines[start:end + 1] = block
            continue

        span = _field_span(lines, name)
        if span:
            start, end = span
            end = _swallow_blank(lines, end)
            lines[start:end] = block + [""]
            continue

        for index, line in enumerate(lines):
            if line.rstrip() == anchor.rstrip():
                lines[index:index] = block + [""]
                break
        else:
            raise SystemExit(f"anchor not found while inserting {name}: {anchor!r}")

    new_text = "\n".join(lines) + "\n"
    if new_text != text:
        path.write_text(new_text)
        return True
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("sync", "list"),
        help="sync rewrites the workflow, list only prints the catalogue",
    )
    parser.add_argument("--workflow", default=str(WORKFLOW))
    args = parser.parse_args(argv)

    if args.command == "list":
        catalog = discover()
        for repository, names in catalog.items():
            print(f"{LABELS[repository]}: {len(names)} branches")
            for name in names:
                print(f"  {name}")
        return 0

    changed = sync(Path(args.workflow))
    catalog = discover()
    for repository, names in catalog.items():
        print(f"{LABELS[repository]}: {len(names)} branches")
    print("workflow updated" if changed else "workflow already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
