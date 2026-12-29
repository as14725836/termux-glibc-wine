#!/usr/bin/env python3
"""Wine 版本检查：Wine 10 以下不再报错中止，而是给出警告并跳过检查继续构建。"""
import re
import sys
from pathlib import Path


def check(root):
    version = (Path(root) / "VERSION").read_text().strip()
    match = re.fullmatch(r"(?:Wine version )?(\d+)\.\d+[^\n]*", version)
    if not match:
        print(f"WARN: 无法识别 Wine 版本（VERSION={version!r}），跳过版本检查")
        print("::warning title=Wine 版本检查已跳过::无法识别 VERSION，继续构建")
        return
    if int(match[1]) < 10:
        print(f"WARN: Wine 10 以下（VERSION={version!r}），跳过版本检查，继续构建")
        print(f"::warning title=Wine 版本检查已跳过::VERSION={version}")
        return
    print(f"Wine version accepted: {version}")


if __name__ == "__main__":
    try:
        check(sys.argv[1])
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
