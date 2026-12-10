# -*- coding: utf-8 -*-
"""Render fonts at a virtual DPI (default 120) while Wine's system DPI stays 96.

Wine rasterises glyphs from a ppem that calc_ppem_for_height() derives purely
from lfHeight; it never consults GetDeviceCaps(LOGPIXELSX) for font sizing.
Scaling font->ppem by FONT_DPI/96 in the scalable-font path therefore makes
glyph outlines, advances and text metrics render as if the font were set at
FONT_DPI, while GetDeviceCaps(LOGPIXELSX)/system DPI remain 96.

Injected code (into dlls/win32u/freetype.c, scalable branch):
    /* winlator-cn: font-only DPI 120 (system DPI unchanged) */
    font->ppem = (font->ppem * 120 + 48) / 96;
    TRACE( "height %d => ppem %d (font-only DPI 120)\\n", font->lf.lfHeight, font->ppem );

Idempotent: re-running with the same DPI reports 'already'; with a different
DPI it updates the injected block in place.  Only the scalable branch is
touched; bitmap fonts (system.fon etc.) are left byte-identical to upstream.
"""
import re
import sys
from pathlib import Path

MARK = "winlator-cn: font-only DPI"


def _existing_dpi(src):
    m = re.search(re.escape(MARK) + r"\s*\(?(\d+)\)?", src)
    return int(m.group(1)) if m else None


def _build_block(indent, dpi):
    # 120/96 == 1.25; "+48" is half of 96 so the integer division rounds.
    return (
        f"{indent}/* {MARK} {dpi} (system DPI unchanged) */\n"
        f"{indent}font->ppem = (font->ppem * {dpi} + 48) / 96;\n"
        f'{indent}TRACE( "height %d => ppem %d (font-only DPI {dpi})\\n", '
        f"font->lf.lfHeight, font->ppem );\n"
    )


def inject(src, dpi):
    if not 48 <= dpi <= 480:
        return src, "bad-dpi", [f"dpi out of range: {dpi}"]

    existing = _existing_dpi(src)
    block_re = re.compile(
        r"[ \t]*/\* " + re.escape(MARK) + r"[^\n]*\*/\n"
        r"[ \t]*font->ppem = \(font->ppem \* \d+ \+ \d+\) / \d+;\n"
        r'[ \t]*TRACE\( "height %d => ppem %d[^\n]*\n'
    )

    if existing is not None:
        m = block_re.search(src)
        if not m:
            return src, "no-match", ["existing marker but block not found"]
        line_start = src.rfind("\n", 0, m.start()) + 1
        indent = re.match(r"[ \t]*", src[line_start:]).group(0)
        if existing == dpi:
            return src, "already", []
        return (
            src[: m.start()] + _build_block(indent, dpi) + src[m.end() :],
            "injected",
            [],
        )

    anchor = re.compile(r"([ \t]*)height = font->ppem;")
    m = anchor.search(src)
    if not m:
        return src, "no-match", ["height = font->ppem;"]
    indent = m.group(1)
    return (
        src[: m.start()] + _build_block(indent, dpi) + src[m.start() :],
        "injected",
        [],
    )


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    dpi = 120
    if len(sys.argv) > 2:
        try:
            dpi = int(sys.argv[2])
        except ValueError:
            print("bad-dpi")
            return 1
    target = root / "dlls" / "win32u" / "freetype.c"
    if not target.is_file():
        print("skip: %s not found" % target)
        print("skip")
        return 0
    data = target.read_text(encoding="utf-8", errors="surrogateescape")
    out, status, missing = inject(data, dpi)
    if status == "injected":
        target.write_text(out, encoding="utf-8", errors="surrogateescape")
    if missing:
        print("missing: " + ", ".join(missing))
    print("win32u font-only DPI: %s" % status)
    print(status)
    return 0 if status in ("injected", "already", "skip") else 1


if __name__ == "__main__":
    sys.exit(main())
