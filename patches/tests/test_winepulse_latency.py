"""Coverage and idempotency for the widened winepulse device padding.

The injector must widen only attr.tlength (the padding PulseAudio keeps ahead of
the playback position), keep minreq/fragsize at the requested period, clamp the
result against attr.maxlength, and assign maxlength before tlength.  The probe
stream in pulse_context_create() also sets attr.tlength and must stay untouched.
"""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "inject_winepulse_latency", ROOT / "inject_winepulse_latency.py"
)
PULSE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PULSE)

WINE10 = '''    /* PulseAudio will fill in correct values */
    attr.tlength = -1;
    attr.maxlength = -1;
    attr.minreq = attr.fragsize = (UINT32)-1;
    attr.prebuf = 0;
    dump_attr(&attr);
    if (stream->dataflow == eRender)
        ret = pa_stream_connect_playback(stream->stream, NULL, &attr, flags, NULL, NULL);
    return S_OK;
}
static HRESULT pulse_stream_connect(struct pulse_stream *stream, const char *pulse_name, UINT32 period_bytes)
{
    pa_buffer_attr attr;
    /* PulseAudio will fill in correct values */
    attr.minreq = attr.fragsize = period_bytes;
    attr.tlength = period_bytes * 3;
    attr.maxlength = stream->bufsize_frames * pa_frame_size(&stream->ss);
    attr.prebuf = pa_frame_size(&stream->ss);
    dump_attr(&attr);
    return S_OK;
}
'''


class WinepulseLatencyTest(unittest.TestCase):
    def _inject(self, text, *args):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "dlls" / "winepulse.drv"
            target.mkdir(parents=True)
            (target / "pulse.c").write_text(text)
            r = subprocess.run(
                [sys.executable, str(ROOT / "inject_winepulse_latency.py"), str(root), *args],
                text=True, capture_output=True,
            )
            return (target / "pulse.c").read_text(), r

    def test_inject_and_idempotent(self):
        out, r = self._inject(WINE10)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("injected", r.stdout)
        self.assertIn("attr.tlength = period_bytes * 8;", out)
        self.assertIn("if (attr.tlength > attr.maxlength)", out)
        self.assertIn("attr.tlength = attr.maxlength;", out)
        # the requested period stays untouched
        self.assertIn("attr.minreq = attr.fragsize = period_bytes;", out)
        self.assertIn("attr.prebuf = pa_frame_size(&stream->ss);", out)
        # maxlength must be assigned before the clamp reads it
        self.assertLess(out.index("attr.maxlength = stream->bufsize_frames"),
                        out.index("attr.tlength = period_bytes * 8;"))
        out2, r2 = self._inject(out)
        self.assertEqual(out2, out)
        self.assertIn("already", r2.stdout)

    def test_probe_stream_untouched(self):
        out, r = self._inject(WINE10)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("    attr.tlength = -1;\n    attr.maxlength = -1;", out)
        self.assertEqual(out.count("attr.tlength = period_bytes *"), 1)

    def test_period_override(self):
        out, r = self._inject(WINE10, "12")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("attr.tlength = period_bytes * 12;", out)
        out2, r2 = self._inject(out, "6")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("attr.tlength = period_bytes * 6;", out2)
        self.assertNotIn("period_bytes * 12", out2)
        self.assertEqual(out2.count("android: keep device padding"), 1)

    def test_bad_period_rejected(self):
        _, r = self._inject(WINE10, "1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bad-periods", r.stdout)

    def test_unknown_layout_is_not_applicable(self):
        out, r = self._inject("static void unrelated(void) {}\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("not-applicable", r.stdout)
        self.assertEqual(out, "static void unrelated(void) {}\n")

    def test_missing_maxlength_fails_cleanly(self):
        text = WINE10.replace(
            "    attr.maxlength = stream->bufsize_frames * pa_frame_size(&stream->ss);\n", ""
        )
        out, r = self._inject(text)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no-match", r.stdout)
        self.assertEqual(out, text)


if __name__ == "__main__":
    unittest.main()