#!/usr/bin/env python3
"""Populate a relocatable Winlator prefix from this build's PE files."""
import argparse
from pathlib import Path
import shutil


def populate(install, prefix):
    install, prefix = Path(install), Path(prefix)
    plans = []
    for arch, target in (("x86_64-windows", "system32"), ("i386-windows", "syswow64")):
        candidates = [install / lib / "wine" / arch for lib in ("lib", "lib64")]
        source = next((p for p in candidates if p.is_dir()), None)
        if source is None:
            raise ValueError("missing PE directory: " + arch)
        required = ("ntdll.dll", "kernel32.dll", "kernelbase.dll")
        if arch == "x86_64-windows":
            required += ("wineboot.exe", "start.exe")
        for name in required:
            p = source / name
            if not p.is_file() or p.stat().st_size == 0:
                raise ValueError("missing required PE file: " + str(p))
        plans.append((source, prefix / "drive_c" / "windows" / target))
    for source, destination in plans:
        destination.mkdir(parents=True, exist_ok=True)
        count = 0
        for item in sorted(source.iterdir()):
            if not item.is_file():
                continue
            dest = destination / item.name
            if dest.is_symlink():
                dest.unlink()
            shutil.copyfile(item, dest)
            count += 1
        print("populated %s: %d PE files" % (destination.name, count))
    # Wine expects explorer.exe in the Windows directory as well.
    explorer = plans[0][0] / "explorer.exe"
    if explorer.is_file():
        dest = prefix / "drive_c" / "windows" / "explorer.exe"
        if dest.is_symlink():
            dest.unlink()
        shutil.copyfile(explorer, dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("install")
    parser.add_argument("prefix")
    args = parser.parse_args()
    populate(args.install, args.prefix)


if __name__ == "__main__":
    main()
