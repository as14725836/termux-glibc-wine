# -*- coding: utf-8 -*-
"""Widen the winepulse device padding so Android scheduling jitter cannot starve it.

Wine's winepulse driver asks PulseAudio for a three-period buffer:

    attr.minreq = attr.fragsize = period_bytes;
    attr.tlength = period_bytes * 3;

With mmdevapi's 10 ms minimum device period that is a 30 ms device buffer.  The
Media Foundation audio renderer only refills it from an async work item, so a
single late work item, a delayed timer thread or a busy decoder is enough to
drain the buffer completely.  On Android that shows up as a stream of

    pulse:pulse_underflow_callback ...: Underflow

and audible stuttering during decoded video, while the same title plays fine on
desktop Wine.  Observed sample arrival gaps reach 80-90 ms under load, i.e. far
beyond the 30 ms the driver reserved.

The fix keeps the requested period (minreq/fragsize) untouched and only widens
the padding that PulseAudio holds ahead of the playback position, clamped to the
buffer length the audio client already negotiated (attr.maxlength), so no
application gets a buffer larger than it asked for.  attr.maxlength has to be
assigned before tlength because tlength is now clamped against it.

Idempotent: re-running reports 'already'; an existing injected block is updated
in place when a different period count is requested.
"""
import re
import sys
from pathlib import Path

MARK = "android: keep device padding"
DEFAULT_PERIODS = 8

TLENGTH_RE = re.compile(r"(?P<indent>[ \t]*)attr\.tlength = period_bytes \* (?P<n>\d+);\n")
MARKER_RE = re.compile(re.escape(MARK) + r"[\s\S]{0,400}?[ \t]*attr\.tlength = period_bytes \* (?P<n>\d+);\n")
MAXLEN_RE = re.compile(r"(?P<indent>[ \t]*)attr\.maxlength = [^\n]*;\n")


def _block(indent, periods):
    return (
        f"{indent}/* {MARK} ahead of the playback position: three periods\n"
        f"{indent} * leave no headroom for a late refill on Android. Clamped to the\n"
        f"{indent} * buffer length negotiated by the audio client. */\n"
        f"{indent}attr.tlength = period_bytes * {periods};\n"
        f"{indent}if (attr.tlength > attr.maxlength)\n"
        f"{indent}    attr.tlength = attr.maxlength;\n"
    )


def inject(src, periods=DEFAULT_PERIODS):
    if periods < 3 or periods > 32:
        return src, "bad-periods", [f"periods out of range: {periods}"]

    if MARK in src:
        m = MARKER_RE.search(src)
        if not m:
            return src, "no-match", ["existing marker but block not found"]
        if int(m.group("n")) == periods:
            return src, "already", []
        line_start = src.rfind("\n", 0, m.start()) + 1
        indent = re.match(r"[ \t]*", src[line_start:]).group(0)
        return src[: m.start()] + _block(indent, periods) + src[m.end() :], "injected", []

    m = TLENGTH_RE.search(src)
    if not m:
        return src, "not-applicable", ["attr.tlength = period_bytes * N;"]
    indent = m.group("indent")

    body = src
    # tlength is clamped against maxlength, so maxlength must be assigned first.
    maxlen = MAXLEN_RE.search(body, m.end())
    if not maxlen:
        return src, "no-match", ["attr.maxlength = ...; after tlength"]
    body = body[: maxlen.start()] + body[maxlen.end() :]
    at = TLENGTH_RE.search(body)
    body = body[: at.start()] + maxlen.group(0) + body[at.start() :]

    at = TLENGTH_RE.search(body)
    return body[: at.start()] + _block(indent, periods) + body[at.end() :], "injected", []


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    periods = DEFAULT_PERIODS
    if len(sys.argv) > 2:
        try:
            periods = int(sys.argv[2])
        except ValueError:
            print("bad-periods")
            return 1
    target = root / "dlls" / "winepulse.drv" / "pulse.c"
    if not target.is_file():
        print("skip: %s not found" % target)
        print("not-applicable")
        return 0
    data = target.read_text(encoding="utf-8", errors="surrogateescape")
    out, status, missing = inject(data, periods)
    if status == "injected":
        target.write_text(out, encoding="utf-8", errors="surrogateescape")
    if missing:
        print("missing: " + ", ".join(missing))
    print("winepulse device padding: %s (%d periods)" % (status, periods))
    print(status)
    return 0 if status in ("injected", "already", "not-applicable") else 1


if __name__ == "__main__":
    sys.exit(main())
