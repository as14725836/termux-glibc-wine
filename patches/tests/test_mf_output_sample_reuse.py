import importlib.util
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / 'wow64/fix_mf_output_sample_reuse.py'
spec = importlib.util.spec_from_file_location('mf_reuse', SCRIPT)
fix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fix)

class ReuseTests(unittest.TestCase):
    def test_atomic_anchor_failure(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'dlls/mf/session.c'
            path.parent.mkdir(parents=True)
            path.write_text('unsupported source')
            with self.assertRaises(RuntimeError):
                fix.patch(root)
            self.assertEqual(path.read_text(), 'unsupported source')

    def test_existing_cache(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'dlls/mf/session.c'
            path.parent.mkdir(parents=True)
            path.write_text('stream->allocated_sample')
            self.assertIn('upstream', fix.patch(root))
            self.assertEqual(path.read_text(), 'stream->allocated_sample')

    def test_upstream_cache_capacity(self):
        original = ("stream->allocated_sample\n"
                    "    DWORD buffer_size, sample_size, input;\n"
                    "if (SUCCEEDED(IMFSample_GetTotalLength(*sample, &sample_size)) && sample_size >= buffer_size)\n"
                    "static HRESULT transform_get_external_output_sample(")
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'dlls/mf/session.c'
            path.parent.mkdir(parents=True)
            path.write_text(original)
            self.assertEqual(fix.patch(root), 'patched upstream cache capacity')
            result = path.read_text()
            self.assertNotIn('sample_size', result)
            self.assertIn('termux_mf_output_sample_capacity(*sample) >= buffer_size', result)
            self.assertEqual(fix.patch(root), 'already patched upstream cache capacity')
            self.assertEqual(path.read_text(), result)
            path.write_text(original.replace('buffer_size, sample_size, input', 'different_declaration'))
            before = path.read_text()
            with self.assertRaises(RuntimeError):
                fix.patch(root)
            self.assertEqual(path.read_text(), before)

    def test_compiled_sample_lifecycle(self):
        release = fix.EDITS[1][1].split('    while (')[0]
        reuse = fix.EDITS[2][1].split('    if (!(topo_node')[0]
        cache = fix.EDITS[3][1].split('        else if (', 1)[1]
        helper = fix.EDITS[4][1].split('static HRESULT transform_get_external_output_sample(')[0]
        source = r"""
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
typedef unsigned int DWORD;
typedef uint64_t UINT64;
#define S_OK 0
#define MF_E_TRANSFORM_NEED_MORE_INPUT -1
#define SUCCEEDED(x) ((x) >= 0)
#define FAILED(x) ((x) < 0)
#define max(a,b) ((a) > (b) ? (a) : (b))
typedef struct { DWORD capacity; int refs; } IMFMediaBuffer;
typedef struct { IMFMediaBuffer buffer; int refs; int notifications; } IMFSample;
static int IMFSample_GetBufferCount(IMFSample *s, DWORD *n) { (void)s; *n=1; return 0; }
static int IMFSample_GetBufferByIndex(IMFSample *s, DWORD i, IMFMediaBuffer **b)
{ assert(i==0); *b=&s->buffer; (*b)->refs++; return 0; }
static int IMFMediaBuffer_GetMaxLength(IMFMediaBuffer *b, DWORD *n) { *n=b->capacity; return 0; }
static void IMFMediaBuffer_Release(IMFMediaBuffer *b) { b->refs--; }
static void IMFSample_Release(IMFSample *s) { if (!--s->refs) s->notifications++; }
struct transform_stream { IMFSample *allocated_sample; DWORD min_buffer_size; };
struct transform { struct { struct { struct transform_stream outputs[1]; } transform; } u; };
struct info { DWORD cbSize; };
struct output { IMFSample *pSample; };
""" + helper + r"""
static int take(struct transform *transform, struct info *stream_info, IMFSample **sample)
{
    DWORD output=0, buffer_size;
""" + reuse + r"""
    return -2;
}
static void need_input(struct transform_stream *stream, struct output *buffers, int hr)
{
    int i=0;
    if (0) {} else if (""" + cache + r"""
}
static void flush(struct transform_stream *stream)
{
""" + release + r"""
}
int main(void)
{
    IMFSample sample = {{4096, 0}, 1, 0}, *out = NULL;
    struct transform transform = {0};
    struct transform_stream *stream=&transform.u.transform.outputs[0];
    struct info info={4096};
    struct output buffers={&sample};
    need_input(stream, &buffers, MF_E_TRANSFORM_NEED_MORE_INPUT);
    assert(!buffers.pSample && stream->allocated_sample==&sample);
    assert(sample.refs==1 && sample.notifications==0);
    assert(take(&transform,&info,&out)==S_OK && out==&sample);
    assert(!stream->allocated_sample && sample.buffer.refs==0);
    buffers.pSample=out;
    need_input(stream,&buffers,MF_E_TRANSFORM_NEED_MORE_INPUT);
    flush(stream);
    assert(!stream->allocated_sample && sample.notifications==1);
    sample.refs=1; stream->allocated_sample=&sample; info.cbSize=8192;
    assert(take(&transform,&info,&out)==-2 && !out);
    assert(sample.notifications==2 && sample.buffer.refs==0);
    flush(stream);
    assert(sample.notifications==2);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as root:
            path=pathlib.Path(root)/'test.c'
            path.write_text(source)
            binary=pathlib.Path(root)/'test'
            subprocess.run(['cc','-std=c99','-Wall','-Wextra','-Werror',str(path),'-o',str(binary)], check=True)
            subprocess.run([str(binary)],check=True)

if __name__ == '__main__':
    unittest.main()
