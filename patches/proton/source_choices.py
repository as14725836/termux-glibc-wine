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

# WinNative-Emu/proton-wine was removed: the repository now answers 404, so
# `git ls-remote` failed and every dispatch using the default selection aborted
# at the resolve step before anything was built. The first entry is the default
# proton_repo, so keep the actively built source (dwproton) on top.
REPOSITORIES = {
    "dawn.wine/dawn-winery/wine-dwproton": "https://dawn.wine/dawn-winery/wine-dwproton.git",
    "dawn.wine/dawn-winery/dwproton": "https://dawn.wine/dawn-winery/dwproton.git",
    "Pipetto-crypto/wine": "https://github.com/Pipetto-crypto/wine.git",
    "GameNative/proton-wine": "https://github.com/GameNative/proton-wine.git",
    "ValveSoftware/Proton": "https://github.com/ValveSoftware/Proton.git",
}
BRANCH_INPUTS = {
    "dawn.wine/dawn-winery/wine-dwproton": "proton_branch_dwproton",
    "dawn.wine/dawn-winery/dwproton": "proton_branch_dwproton_main",
    "Pipetto-crypto/wine": "proton_branch_pipetto",
    "GameNative/proton-wine": "proton_branch_gamenative",
    "ValveSoftware/Proton": "proton_branch_valve",
}
PREFERRED_BRANCHES = {
    "dawn.wine/dawn-winery/wine-dwproton": "dwproton/11.0-18",
    "dawn.wine/dawn-winery/dwproton": "dwproton/11.0-18",
    "Pipetto-crypto/wine": "arm64ec",
    "GameNative/proton-wine": "proton_11.0-2",
    "ValveSoftware/Proton": "proton_11.0",
}
SEPARATOR = " · "
DEFAULT_SOURCE = "dawn.wine/dawn-winery/wine-dwproton · dwproton/11.0-18"
BEGIN = "      # BEGIN GENERATED PROTON SOURCES\n"
END = "      # END GENERATED PROTON SOURCES\n"
ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/termux-glibc-wine.yml"


def supported_branch(name):
    # Aliases are verified against the actual source VERSION after checkout.
    match = re.search(r'(?:proton|experimental|wine)[_/-]?(\d+)\.', name, re.I)
    return not match or int(match[1]) >= 10

def sort_branches(names):
    """Dotted versions descending, then other names in natural A-Z order."""
    def natural(name):
        return tuple((1, int(part)) if part.isdigit() else (0, part.casefold())
                     for part in re.split(r'(\d+)', name))

    def key(name):
        # Start at a dotted version, so arm64/x86 prefixes cannot outweigh it.
        match = re.search(r'(?<!\d)\d+\.\d+(?:[._-]\d+)*', name)
        version = tuple(-int(part) for part in re.findall(r'\d+', match[0])) if match else ()
        return (0 if match else 1, version + (float('inf'),), natural(name), name)

    return sorted(names, key=key)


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


def render(catalog, defaults=None):
    defaults = defaults if isinstance(defaults, dict) else {}
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    repo_default = defaults.get("proton_repo", next(iter(REPOSITORIES)))
    if repo_default not in REPOSITORIES:
        repo_default = next(iter(REPOSITORIES))
    lines = [BEGIN.rstrip(), "      proton_repo:",
             "        description: 'Proton 源码仓库（只需选择该仓库对应的分支，其余分支框忽略）'",
             "        required: false", f"        default: {quote(repo_default)}",
             "        type: choice", "        options:"]
    lines.extend("          - " + quote(repo) for repo in REPOSITORIES)
    for repo, input_name in BRANCH_INPUTS.items():
        names = sort_branches([n for n in catalog[repo] if supported_branch(n)])
        if not names:
            raise ValueError(f"No Wine 10+ branch choices for {repo}")
        default = defaults.get(input_name, PREFERRED_BRANCHES[repo])
        if default not in names:
            default = names[0]
        lines.extend(["", f"      {input_name}:",
                      f"        description: {quote(repo + ' 分支（仅选中此仓库时生效）')}",
                      "        required: false", f"        default: {quote(default)}",
                      "        type: choice", "        options:"])
        lines.extend("          - " + quote(branch) for branch in names)
    lines.append(END.rstrip())
    return "\n".join(lines) + "\n"


def sync(path=WORKFLOW):
    source = path.read_text()
    if source.count(BEGIN) != 1 or source.count(END) != 1:
        raise ValueError("Expected exactly one generated source block")
    start = source.index(BEGIN)
    stop = source.index(END, start) + len(END)
    old = source[start:stop]
    defaults = {}
    for match in re.finditer(r'^      (proton_[a-z_]+):\n(.*?)(?=^      [a-z_]+:|\Z)', old, re.MULTILINE | re.DOTALL):
        value = re.search(r'^        default: (".*")$', match[2], re.MULTILINE)
        if value:
            defaults[match[1]] = json.loads(value[1])
    catalog = discover()
    new = source[:start] + render(catalog, defaults) + source[stop:]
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
    if not supported_branch(branch):
        raise ValueError("Only Wine 10 and newer are supported")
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


def selection_from_inputs(environ):
    # Legacy combined callers remain supported; the dispatch form uses groups.
    if environ.get("PROTON_SOURCE"):
        return environ["PROTON_SOURCE"]
    repo = environ.get("PROTON_REPO") or next(iter(REPOSITORIES))
    if repo not in BRANCH_INPUTS:
        raise ValueError(f"Unsupported repository: {repo}")
    branch = environ.get(BRANCH_INPUTS[repo].upper())
    if not branch:
        # Schedules have no inputs. Read the synchronized per-repository default.
        text = WORKFLOW.read_text()
        block = text.split(f"      {BRANCH_INPUTS[repo]}:\n", 1)[1]
        match = re.search(r'^        default: (".*")$', block, re.MULTILINE)
        if not match:
            raise ValueError(f"Missing default branch for {repo}")
        branch = json.loads(match[1])
    return repo + SEPARATOR + branch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["sync", "resolve"])
    parser.add_argument("--workflow", type=Path, default=WORKFLOW)
    args = parser.parse_args()
    try:
        if args.command == "sync":
            sync(args.workflow)
        else:
            resolve(selection_from_inputs(os.environ),
                    os.environ.get("GITHUB_ENV"))
    except (ValueError, subprocess.SubprocessError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
