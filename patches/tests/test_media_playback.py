import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'apply_media_playback_fixes.py'
spec = importlib.util.spec_from_file_location('playback', SCRIPT)
media = importlib.util.module_from_spec(spec)
spec.loader.exec_module(media)


class PlaybackTest(unittest.TestCase):
    def test_sar_request_window(self):
        self.check_request_window(media.SAR_WINDOW)

    def test_clock_sar_request_window(self):
        self.check_request_window(media.SAR_CLOCK_WINDOW)

    def check_request_window(self, window):
        import shutil
        import subprocess
        import tempfile
        if not shutil.which('cc'):
            self.skipTest('requires cc')
        source = """
#include <assert.h>
#define SAR_SHUT_DOWN 1
#define STREAM_STATE_RUNNING 1
#define MFCLOCK_STATE_RUNNING 2
#define FAILED(x) ((x) < 0)
static int calls, fail;
#define IMFMediaEventQueue_QueueEventParamVar(...) (++calls == fail ? -1 : 0)
struct audio_renderer { unsigned flags, pending_samples, state, clock_state, queued_frames, max_frames; float rate; };
""" + window + """
int main(void)
{
    struct audio_renderer r = {.max_frames = 4800};
    audio_renderer_refill_window(&r);
    assert(!calls);
    r.clock_state = MFCLOCK_STATE_RUNNING;
    audio_renderer_refill_window(&r);
    assert(!calls);
    r.rate = 1.0f;
    r.state = STREAM_STATE_RUNNING;
    fail = 2;
    audio_renderer_refill_window(&r);
    assert(calls == 2 && r.pending_samples == 1);
    audio_renderer_refill_window(&r);
    audio_renderer_refill_window(&r);
    assert(calls == 5 && r.pending_samples == 4);
    r.queued_frames = 3072;
    r.pending_samples = 0;
    audio_renderer_refill_window(&r);
    assert(r.pending_samples == 1);
    r.queued_frames = r.max_frames;
    r.pending_samples = 0;
    audio_renderer_refill_window(&r);
    r.flags = SAR_SHUT_DOWN;
    r.queued_frames = 0;
    audio_renderer_refill_window(&r);
    assert(calls == 6 && !r.pending_samples);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = str(Path(tmp) / 'window')
            subprocess.run(['cc', '-std=c99', '-Wall', '-Werror', '-x', 'c', '-', '-o', exe],
                           input=source, text=True, check=True)
            subprocess.run([exe], timeout=5, check=True)

    def test_wine10_refill(self):
        source = """static void audio_renderer_render(void)
{
    if (list_empty(&renderer->queue) && !(renderer->flags & SAR_SAMPLE_REQUESTED))
    {
        IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue, MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL);
        renderer->flags |= SAR_SAMPLE_REQUESTED;
    }
}
static int running(void) { return renderer->state == STREAM_STATE_RUNNING; }
"""
        result = media.refill_audio(source)
        self.assertEqual(result, media.refill_audio(result))
        self.assertIn('if (renderer->state == STREAM_STATE_RUNNING &&', result)
        self.assertIn('renderer->queued_frames < renderer->max_frames', result)
        self.assertIn('SUCCEEDED(IMFMediaEventQueue_QueueEventParamVar', result)
        self.assertNotIn('clock_state', result)
        self.assertNotIn('SAR_ADDING_SILENCE', result)
        with self.assertRaises(ValueError):
            media.refill_audio(source.replace('STREAM_STATE_RUNNING', 'UNKNOWN'))

    def test_duplicate_or_missing_anchor(self):
        for text in ('', 'old old', 'new new', 'new old'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                media.change_once(text, 'old', 'new')

    def test_wine_1123_refill(self):
        diff = (media.DATA / 'wine-11.23-mf-playback.patch').read_text()
        section = diff.split('--- a/dlls/mf/session.c', 1)[0].splitlines()[3:]
        def render(exclude):
            lines = ['static void audio_renderer_render(void)', '{', '    while (running)', '    {']
            lines.extend(line[1:] for line in section if not line.startswith(exclude))
            lines.extend(['}', 'static int running(void) { return renderer->clock_state == MFCLOCK_STATE_RUNNING; }'])
            return chr(10).join(lines)

        result = media.refill_audio(render('+'))
        self.assertEqual(result.split(), render('-').split())
        self.assertEqual(media.refill_audio(result), result)

    def test_allocator_without_separate_sink_flush(self):
        source = """IMFVideoSampleAllocatorNotify notify_cb;
static void session_flush_nodes(void)
{
    if (node->type == MF_TOPOLOGY_OUTPUT_NODE)
        IMFStreamSink_Flush(node->object.sink_stream);
}
static void session_handle_format_change(void)
{
    if (SUCCEEDED(hr = IMFVideoSampleAllocator_UninitializeSampleAllocator(topo_node->u.sink.allocator)))
        return;
}
static void transform_get_external_output_sample(void)
{
    hr = IMFVideoSampleAllocator_AllocateSample(topo_node->u.sink.allocator, sample);
}
static void session_sa_ready_callback_Invoke(void)
{
    if (!up_node) return;
    else session_deliver_pending_samples(session, up_node);
}
"""
        out = media.gate_allocator(source)
        self.assertEqual(out, media.gate_allocator(out))
        self.assertEqual(out.count('waiting_for_allocator = FALSE;'), 3)
        self.assertIn('waiting_for_allocator = hr == MF_E_SAMPLEALLOCATOR_EMPTY;', out)
        self.assertIn('else if (topo_node->u.sink.waiting_for_allocator)', out)

    def test_evr_guards_and_resets(self):
        source = """struct video_renderer *parent;
static HRESULT WINAPI video_stream_sink_ProcessSample(IMFStreamSink *iface, IMFSample *sample)
{
    if (!stream->parent->clock) return MF_E_NO_CLOCK;
    if (FAILED(IMFSample_GetSampleTime(sample, &timestamp))) return E_FAIL;
    if (stream->parent->state == EVR_STATE_RUNNING || stream->flags & EVR_STREAM_PREROLLING)
    {
        if (!(stream->flags & EVR_STREAM_STARTED)) return S_OK;
    }
}
static void video_stream_end_of_stream(void)
{
    stream->flags &= ~EVR_STREAM_STARTED;
}
static void video_stream_sink_Flush(void)
{
    EnterCriticalSection(&stream->cs);
}
"""
        out = media.catch_up_video(source)
        self.assertEqual(out, media.catch_up_video(out))
        self.assertEqual(out.count('stream->late_skips = 0;'), 3)
        self.assertIn('stream->late_skips < 4', out)
        self.assertIn('if (video_stream_skip_late_sample(stream, sample, timestamp))', out)
        with self.assertRaises(ValueError):
            media.catch_up_video(source.replace('IMFSample_GetSampleTime', 'unknown'))

    def test_workflow_coverage(self):
        workflows = SCRIPT.parents[1] / '.github/workflows'
        for filename, count in [('termux-glibc-wine.yml', 2), ('winlator-cn-wine.yml', 2), ('wine.yml', 1)]:
            text = (workflows / filename).read_text()
            self.assertEqual(text.count('apply_media_playback_fixes.py'), count, filename)
            self.assertNotIn('wine-11.23-mf-playback.patch', text)
