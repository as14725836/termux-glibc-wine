"""Tests for patches/wow64/fix_evr_mf_mixer_cpu.py.

The MF EVR mixer fetches the source surface of every input sample through
IMFGetService(MR_BUFFER_SERVICE, IID_IDirect3DSurface9). A 2D memory buffer
(I420/YV12 that wined3d cannot create a surface for) answers E_NOTIMPL, so the
mixer gives up and the game stays black with audio only. The injector has to add
a CPU I420/YV12 -> RGB32 fallback, keep the hard failure path, and stay idempotent.
"""
import importlib.util
import subprocess
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

PATCH = Path(__file__).resolve().parents[1] / "wow64" / "fix_evr_mf_mixer_cpu.py"

SOURCE = textwrap.dedent(
    """\
    struct input_stream
    {
        unsigned int id;
        IMFAttributes *attributes;
        IMFMediaType *media_type;
        MFVideoNormalizedRect rect;
        unsigned int zorder;
        MFVideoArea aperture;
        IMFSample *sample;
        unsigned int sample_requested : 1;
    };

    static HRESULT video_mixer_get_sample_surface(IMFSample *sample, IDirect3DSurface9 **surface)
    {
        return S_OK;
    }

    static void video_mixer_clear_types(struct video_mixer *mixer)
    {
        unsigned int i;

        for (i = 0; i < mixer->input_count; ++i)
        {
            if (mixer->inputs[i].media_type)
                IMFMediaType_Release(mixer->inputs[i].media_type);
            mixer->inputs[i].media_type = NULL;
        }
    }

    static void video_mixer_render(struct video_mixer *mixer, IDirect3DSurface9 *rt)
    {
        for (i = 0; i < mixer->input_count; ++i)
        {
            DXVA2_VideoSample *sample = &samples[i];
            IDirect3DSurface9 *surface;

            stream = mixer->zorder[i];
            if (FAILED(hr = video_mixer_get_sample_surface(stream->sample, &surface)))
            {
                WARN("Failed to get source surface for stream %u, hr %#lx.\\n", i, hr);
                break;
            }
            sample->SrcSurface = surface;
        }
    }
    """
)


def load_module():
    spec = importlib.util.spec_from_file_location("fix_evr_mf_mixer_cpu", PATCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "dlls" / "evr").mkdir(parents=True)
        self.target = self.root / "dlls" / "evr" / "mixer.c"
        self.target.write_text(SOURCE)

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self):
        return self.module.patch_mixer_c(str(self.root))

    def test_patch_applies(self):
        self.assertEqual(self.patch(), "patched")
        text = self.target.read_text()
        self.assertIn("termux_evr_mf_mixer_cpu", text)

    def test_struct_fields_added_once(self):
        self.patch()
        text = self.target.read_text()
        self.assertEqual(text.count("IDirect3DSurface9 *termux_cpu_surface;"), 1)
        self.assertEqual(text.count("UINT termux_cpu_width, termux_cpu_height;"), 1)
        self.assertIn("unsigned int sample_requested : 1;", text)

    def test_helper_inserted_before_render(self):
        self.patch()
        text = self.target.read_text()
        self.assertEqual(text.count("static HRESULT video_mixer_termux_cpu_surface("), 1)
        self.assertEqual(text.count("static void termux_mixer_yuv_to_rgb32("), 1)
        self.assertLess(text.index("video_mixer_termux_cpu_surface(IDirect3DSurface9 *rt"),
                        text.index("static void video_mixer_render("))

    def test_fallback_keeps_hard_failure(self):
        self.patch()
        text = self.target.read_text()
        self.assertIn("termux_hr = video_mixer_termux_cpu_surface(rt, stream, &surface);", text)
        self.assertIn("if (FAILED(termux_hr))", text)
        self.assertIn("break;", text)
        self.assertNotIn("IDirect3DDevice9_UpdateSurface(", text)
        # Pixels are written into system memory and uploaded with a single GPU blit; the
        # default pool surface must never be locked per frame (that is what wedges us).
        self.assertIn("D3DFMT_X8R8G8B8, D3DPOOL_SYSTEMMEM", text)
        self.assertIn("D3DFMT_X8R8G8B8, D3DPOOL_DEFAULT", text)
        self.assertIn("termux_upload_surface", text)
        self.assertIn("IDirect3DDevice9_StretchRect(device, stream->termux_cpu_surface", text)
        self.assertIn("blit upload failed", text)

    def test_cpu_surface_uses_default_pool_rgb32(self):
        self.patch()
        text = self.target.read_text()
        self.assertIn("IMF2DBuffer_Lock2D", text)
        self.assertIn("MAKEFOURCC('I','4','2','0')", text)
        self.assertIn("TERMUX_YUV_LUT_SIZE", text)
        self.assertIn("termux_yuv_pixel", text)
        self.assertIn("convert+upload", text)
        self.assertIn("WINE_EVR_NO_CPU_FALLBACK", text)
        self.assertIn("frame enter", text)
        self.assertIn("frame leave", text)
        self.assertNotIn("WINE_EVR_MAX_FPS", text)

    def test_clear_types_releases_surface(self):
        self.patch()
        text = self.target.read_text()
        self.assertIn("if (mixer->inputs[i].termux_cpu_surface)", text)
        self.assertIn("IDirect3DSurface9_Release(mixer->inputs[i].termux_cpu_surface);", text)
        self.assertNotIn("termux_gpu_surface", text)

    def test_no_unterminated_string_literal(self):
        """Regression: the injected WARN format strings must keep a real \n escape.

        A single backslash in the injector produced a raw newline inside the C
        string literal and broke the whole build with
        "missing terminating " character".
        """
        self.patch()
        for number, line in enumerate(self.target.read_text().splitlines(), 1):
            quotes = 0
            i = 0
            while i < len(line):
                char = line[i]
                if char == chr(92):
                    i += 2
                    continue
                if char == chr(34):
                    quotes += 1
                i += 1
            self.assertEqual(quotes % 2, 0, "line %u: %s" % (number, line))

    def test_idempotent(self):
        self.assertEqual(self.patch(), "patched")
        once = self.target.read_text()
        self.assertEqual(self.patch(), "already patched")
        self.assertEqual(self.target.read_text(), once)

    def test_brace_balance(self):
        self.patch()
        text = self.target.read_text()
        self.assertEqual(text.count("{"), text.count("}"))

    def test_anchor_miss_leaves_file_untouched(self):
        self.target.write_text("struct input_stream\n{\n    int x;\n};\n")
        result = self.patch()
        self.assertTrue(result.startswith("anchor-miss"))
        self.assertNotIn("termux_evr_mf_mixer_cpu", self.target.read_text())

    def test_upload_fallback_executes_one_conversion_after_failure(self):
        # Compile the actual injected decision block with counted D3D stubs.
        if not shutil.which("cc"):
            self.skipTest("C compiler unavailable")
        helper = self.module.HELPER
        begin = helper.index("    hr = E_FAIL;", helper.index("    convert_start = GetTickCount();"))
        end = helper.index("    convert_elapsed =", begin)
        block = helper[begin:end]
        prefix = r"""
#include <assert.h>
#define E_FAIL (-1)
#define S_OK 0
#define SUCCEEDED(x) ((x) >= 0)
typedef int HRESULT;
struct input_stream { int termux_upload_broken; int *termux_cpu_surface, *termux_upload_surface; };
static int cpu, gpu, cpu_writes, gpu_writes, uploads, refs, fail_cpu, fail_gpu;
static int video_mixer_termux_write(int *surface, void *data, int pitch, int w, int h, int fourcc)
{
    if (surface == &cpu) { ++cpu_writes; return fail_cpu ? E_FAIL : S_OK; }
    ++gpu_writes; return fail_gpu ? E_FAIL : S_OK;
}
static int video_mixer_termux_blit_upload(int device, struct input_stream *stream, int w, int h)
{
    ++uploads; stream->termux_upload_broken = 1; return E_FAIL;
}
#define IDirect3DSurface9_AddRef(surface) (++refs)
static int run(struct input_stream *stream)
{
    int device = 0, pitch = 0, width = 2, height = 2, fourcc = 0;
    void *data = 0; int *result = 0, **surface = &result; HRESULT hr;
"""
        suffix = r"""
    assert((hr == S_OK) == (result != 0));
    return hr;
}
int main(void)
{
    struct input_stream stream = {0, &cpu, &gpu};
    assert(run(&stream) == S_OK);
    assert(cpu_writes == 1 && gpu_writes == 1 && uploads == 1);
    assert(run(&stream) == S_OK);
    assert(cpu_writes == 1 && gpu_writes == 2 && uploads == 1);
    fail_gpu = 1;
    assert(run(&stream) == E_FAIL);
    assert(refs == 2);
    stream.termux_upload_surface = 0; stream.termux_upload_broken = 0;
    assert(run(&stream) == S_OK);
    fail_cpu = 1;
    assert(run(&stream) == E_FAIL);
    return 0;
}
"""
        source = self.root / "upload.c"
        source.write_text(prefix + block + suffix)
        exe = self.root / "upload-test"
        subprocess.run(["cc", "-Wall", "-Werror", str(source), "-o", str(exe)], check=True, capture_output=True)
        subprocess.run([str(exe)], check=True)

    def test_missing_file(self):
        self.target.unlink()
        self.assertEqual(self.patch(), "missing dlls/evr/mixer.c")

    def test_non_wine_root_is_noop(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        argv = self.module.sys.argv
        self.module.sys.argv = ["fix_evr_mf_mixer_cpu.py", str(empty)]
        try:
            self.assertEqual(self.module.main(), 0)
        finally:
            self.module.sys.argv = argv


if __name__ == "__main__":
    unittest.main()
