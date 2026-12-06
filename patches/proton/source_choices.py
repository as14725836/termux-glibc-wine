#!/usr/bin/env python3
"""Synchronize Proton source choices and resolve a selection without shell evaluation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys

REPOSITORIES = {
    "WinNative-Emu/proton-wine": "https://github.com/WinNative-Emu/proton-wine.git",
    "Pipetto-crypto/wine": "https://github.com/Pipetto-crypto/wine.git",
    "GameNative/proton-wine": "https://github.com/GameNative/proton-wine.git",
    "dawn.wine/dawn-winery/wine-dwproton": "https://dawn.wine/dawn-winery/wine-dwproton.git",
    "ValveSoftware/Proton": "https://github.com/ValveSoftware/Proton.git",
}
SEPARATOR = " · "
DEFAULT_SOURCE = "WinNative-Emu/proton-wine · proton_11.0"
BEGIN = "      # BEGIN GENERATED PROTON SOURCES\n"
END = "      # END GENERATED PROTON SOURCES\n"
ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/termux-glibc-wine.yml"


def branches(repository):
    result = subprocess.run(
        ["git", "ls-remote", "--heads", REPOSITORIES[repository]],
        check=True, capture_output=True, text=True, timeout=120,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    names = sorted({line.split("\t", 1)[1][len("refs/heads/"):]
                    for line in result.stdout.splitlines()
                    if "\trefs/heads/" in line})
    if not names:
        raise ValueError(f"No branches returned for {repository}; keeping existing choices")
    return names


def discover():
    # Fetch every repository before touching the workflow. A failed remote must
    # never silently remove that repository's choices.
    with ThreadPoolExecutor(max_workers=len(REPOSITORIES)) as pool:
        return dict(zip(REPOSITORIES, pool.map(branches, REPOSITORIES)))


def render(catalog, default):
    choices = [repo + SEPARATOR + branch
               for repo in REPOSITORIES for branch in catalog[repo]]
    if default not in choices:
        # If an upstream deletes the default branch, choose a deterministic
        # existing branch rather than leaving an invalid dispatch default.
        default = choices[0]
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    lines = [BEGIN.rstrip(), "      proton_source:",
             "        description: 'Proton 源码：仓库 · 分支（全部远端分支，自动同步）'",
             "        required: false", f"        default: {quote(default)}",
             "        type: choice", "        options:"]
    lines.extend("          - " + quote(choice) for choice in choices)
    lines.append(END.rstrip())
    return "\n".join(lines) + "\n"


def sync(path=WORKFLOW):
    source = path.read_text()
    if source.count(BEGIN) != 1 or source.count(END) != 1:
        raise ValueError("Expected exactly one generated source block")
    start = source.index(BEGIN)
    stop = source.index(END, start) + len(END)
    old = source[start:stop]
    match = re.search(r'^        default: (".*")$', old, re.MULTILINE)
    default = json.loads(match[1]) if match else DEFAULT_SOURCE
    catalog = discover()
    new = source[:start] + render(catalog, default) + source[stop:]
    if new != source:
        path.write_text(new)
    for repo, names in catalog.items():
        print(f"{repo}: {len(names)} branches")
    print("Updated source choices" if new != source else "Source choices unchanged")


def resolve(selection, github_env=None):
    if selection.count(SEPARATOR) != 1:
        raise ValueError("Select a repository · branch combination from proton_source")
    repo, branch = selection.split(SEPARATOR, 1)
    if repo not in REPOSITORIES:
        raise ValueError(f"Unsupported repository: {repo}")
    # Prevent environment-file injection and require a branch, never a tag/SHA.
    if not branch or any(ord(c) < 32 or ord(c) == 127 for c in branch):
        raise ValueError("Invalid branch name")
    subprocess.run(["git", "check-ref-format", "--branch", branch],
                   check=True, capture_output=True, text=True)
    if branch not in branches(repo):
        raise ValueError(f"Branch {branch!r} no longer exists in {repo}; refresh source choices")
    values = {"PROTON_REPO": repo, "PROTON_BRANCH": branch,
              "PROTON_CLONE_URL": REPOSITORIES[repo]}
    if github_env:
        with open(github_env, "a") as stream:
            for name, value in values.items():
                stream.write(f"{name}={value}\n")
    print(f"Proton source: {repo}{SEPARATOR}{branch}")
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["sync", "resolve"])
    parser.add_argument("--workflow", type=Path, default=WORKFLOW)
    args = parser.parse_args()
    try:
        if args.command == "sync":
            sync(args.workflow)
        else:
            resolve(os.environ.get("PROTON_SOURCE") or DEFAULT_SOURCE,
                    os.environ.get("GITHUB_ENV"))
    except (ValueError, subprocess.SubprocessError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
