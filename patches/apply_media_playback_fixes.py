#!/usr/bin/env python3
"""Apply MF playback and DWProton media fixes to Wine and Proton sources.

Edits are staged in memory; ambiguous or unsupported layouts fail atomically.
"""
import argparse
import json
from pathlib import Path
import re
import sys

DATA = Path(__file__).with_name('media-playback')


def pattern(text):
    return r'\s+'.join(re.escape(x) for x in text.split())


def replace(text, old, new):
    matches = list(re.finditer(pattern(old), text))
    if len(matches) != 1:
        raise ValueError(f'Expected one anchor ({len(matches)}): {old[:120]!r}')
    m = matches[0]
    start = m.start()
    prefix = text[text.rfind('\n', 0, start) + 1:start]
    new = new.strip('\n')
    if not prefix.strip():
        start -= len(prefix)
        # Minimal replacements are sometimes written without leading spaces.
        if new and not new[0].isspace():
            new = prefix + new
    return text[:start] + new + text[m.end():]


def update_function(text, name, callback):
    matches = list(re.finditer(r'^(?:static )?[^\n;{}]*\b' + name + r'\([^;]*?\n\{', text, re.M))
    if len(matches) != 1:
        raise ValueError(f'Missing/ambiguous function {name}')
    start = matches[0].start()
    end = text.index('\n}', matches[0].end()) + 2
    return text[:start] + callback(text[start:end]) + text[end:]


def minimal_hunk(before, after):
    a, b = before.splitlines(), after.splitlines()
    while len(a) > 1 and len(b) > 1 and a[0] == b[0]:
        a.pop(0)
        b.pop(0)
    while len(a) > 1 and len(b) > 1 and a[-1] == b[-1]:
        a.pop()
        b.pop()
    return '\n'.join(a), '\n'.join(b)




def change_once(text, old, new):
    """Require a unique complete replacement, including on subsequent runs."""
    found = list(re.finditer(pattern(new), text))
    if not found:
        return replace(text, old, new)
    if len(found) != 1 or re.search(pattern(old), text[:found[0].start()] + '\n' + text[found[0].end():]):
        raise ValueError(f'Ambiguous media fix: {old[:80]!r}')
    return text


SAR_REFILL = """    /* Refill the software queue while the audio client still has data to play.
     * Waiting for an empty queue leaves only the device padding to cover the
     * asynchronous sample request and decoding latency. */
    if (renderer->state == STREAM_STATE_RUNNING &&
            renderer->queued_frames < renderer->max_frames &&
            !(renderer->flags & SAR_SAMPLE_REQUESTED))
    {
        if (SUCCEEDED(IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue,
                MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL)))
            renderer->flags |= SAR_SAMPLE_REQUESTED;
    }"""


def refill_audio(text):
    state = 'renderer->clock_state == MFCLOCK_STATE_RUNNING'
    modern = state in text
    if not modern:
        state = 'renderer->state == STREAM_STATE_RUNNING'
    if state not in text or ('SAR_ADDING_SILENCE' in text) != modern:
        raise ValueError('Unknown audio renderer state or silence handling')
    old = """    if (list_empty(&renderer->queue))
    {
        if (!(renderer->flags & SAR_SAMPLE_REQUESTED))
        {
            IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue, MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL);
            renderer->flags |= SAR_SAMPLE_REQUESTED;
        }

        if (renderer->flags & SAR_ADDING_SILENCE)
            audio_renderer_render_silence(renderer);
    }"""
    new = SAR_REFILL.replace('renderer->state == STREAM_STATE_RUNNING', state)
    if modern:
        new += """

    if (list_empty(&renderer->queue) && (renderer->flags & SAR_ADDING_SILENCE))
        audio_renderer_render_silence(renderer);"""
    else:
        old = """    if (list_empty(&renderer->queue) && !(renderer->flags & SAR_SAMPLE_REQUESTED))
    {
        IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue, MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL);
        renderer->flags |= SAR_SAMPLE_REQUESTED;
    }"""
    return update_function(text, 'audio_renderer_render', lambda body: change_once(body, old, new))


SAR_WINDOW = '''/* Called under renderer->cs. Count only requests accepted by the queue. */
static void audio_renderer_request_ahead(struct audio_renderer *renderer, unsigned int limit)
{
    while (!(renderer->flags & SAR_SHUT_DOWN) && renderer->pending_samples < limit)
    {
        if (FAILED(IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue,
                MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL)))
            break;
        ++renderer->pending_samples;
    }
}

static void audio_renderer_refill_window(struct audio_renderer *renderer)
{
    /* Allow several audio packets per video callback, with less read-ahead near capacity. */
    if (renderer->state == STREAM_STATE_RUNNING && renderer->queued_frames < renderer->max_frames)
        audio_renderer_request_ahead(renderer, renderer->queued_frames < renderer->max_frames / 2 ? 4 : 1);
}
'''


SAR_RUNNING = 'renderer->state == STREAM_STATE_RUNNING'
SAR_CLOCK_RUNNING = 'renderer->clock_state == MFCLOCK_STATE_RUNNING'
SAR_CLOCK_WINDOW = SAR_WINDOW.replace(SAR_RUNNING, SAR_CLOCK_RUNNING + ' && renderer->rate != 0.0f')


def pipeline_audio(text):
    """Bound outstanding sample requests for both stream and clock based SAR."""
    modern = SAR_CLOCK_RUNNING in text
    running = SAR_CLOCK_RUNNING if modern else SAR_RUNNING
    window = SAR_CLOCK_WINDOW if modern else SAR_WINDOW
    if 'audio_renderer_request_ahead(' in text:
        if window not in text or text.count('audio_renderer_refill_window(renderer);') != 2:
            raise ValueError('Partial SAR request window')
        return text
    text = refill_audio(text)
    if 'static void audio_renderer_preroll(' not in text:
        return text
    preroll = '''static void audio_renderer_preroll(struct audio_renderer *renderer)
{
    unsigned int i;
    if (renderer->flags & SAR_PREROLLED)
        return;
    for (i = 0; i < 2; ++i)
        IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue, MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL);
    renderer->flags |= SAR_PREROLLED;
}'''
    if modern:
        preroll = preroll.replace('SAR_PREROLLED)', 'SAR_PREROLLED || renderer->rate == 0.0f)')
    if not re.search(pattern(preroll), text):
        return text
    new_preroll = '''
static void audio_renderer_preroll(struct audio_renderer *renderer)
{
    EnterCriticalSection(&renderer->cs);
    if (!(renderer->flags & (SAR_PREROLLED | SAR_SHUT_DOWN)))
    {
        audio_renderer_request_ahead(renderer, 2);
        renderer->flags |= SAR_PREROLLED;
    }
    LeaveCriticalSection(&renderer->cs);
}'''
    if modern:
        new_preroll = new_preroll.replace('SAR_SHUT_DOWN)))', 'SAR_SHUT_DOWN)) && renderer->rate != 0.0f)')
    text = replace(text, preroll, window + new_preroll)
    text = replace(text, 'unsigned int queued_frames;', 'unsigned int queued_frames;\n    unsigned int pending_samples;')
    text = replace(text, '''renderer->flags &= ~SAR_SAMPLE_REQUESTED;
        if (renderer->queued_frames < renderer->max_frames && renderer->state == STREAM_STATE_RUNNING)
        {
            IMFMediaEventQueue_QueueEventParamVar(renderer->stream_event_queue, MEStreamSinkRequestSample,
                    &GUID_NULL, S_OK, NULL);
            renderer->flags |= SAR_SAMPLE_REQUESTED;
        }'''.replace(SAR_RUNNING, running), '''if (renderer->pending_samples)
            --renderer->pending_samples;
        if (SUCCEEDED(hr))
            audio_renderer_refill_window(renderer);''')
    text = replace(text, SAR_REFILL.replace(SAR_RUNNING, running), '    audio_renderer_refill_window(renderer);')
    text = update_function(text, 'audio_renderer_stream_Flush', lambda body: replace(body,
            'renderer->queued_frames = 0;', 'renderer->queued_frames = 0;\n    renderer->pending_samples = 0;'))
    text, count = re.subn(r'^( +)renderer->flags &= ~SAR_PREROLLED;',
            r'\1renderer->pending_samples = 0;\n\1renderer->flags &= ~SAR_PREROLLED;', text, flags=re.M)
    if count != 2 or 'renderer->flags & SAR_SAMPLE_REQUESTED' in text:
        raise ValueError('Unexpected SAR request lifetime')
    return text


def gate_allocator(text):
    def edit(name, old, new):
        nonlocal text
        text = update_function(text, name, lambda body: change_once(body, old, new))

    notify = 'IMFVideoSampleAllocatorNotify notify_cb;'
    text = change_once(text, notify, 'BOOL waiting_for_allocator;\n            ' + notify)
    allocate = 'hr = IMFVideoSampleAllocator_AllocateSample(topo_node->u.sink.allocator, sample);'
    edit('transform_get_external_output_sample', allocate, allocate + '''
        topo_node->u.sink.waiting_for_allocator = hr == MF_E_SAMPLEALLOCATOR_EMPTY;''')
    edit('session_sa_ready_callback_Invoke', 'else session_deliver_pending_samples(session, up_node);',
         """        else if (topo_node->u.sink.waiting_for_allocator)
        {
            /* ProcessOutput also returns the sample when it needs more input.
             * Consume a real allocator stall only once, under the session lock. */
            topo_node->u.sink.waiting_for_allocator = FALSE;
            session_deliver_pending_samples(session, up_node);
        }""")
    # Wine 10.0 only has session_flush_nodes().
    if 'session_flush_sinks(' in text:
        edit('session_flush_sinks', 'if (node->u.sink.requests)',
             'node->u.sink.waiting_for_allocator = FALSE;\n            if (node->u.sink.requests)')
    edit('session_flush_nodes', 'if (node->type == MF_TOPOLOGY_OUTPUT_NODE) IMFStreamSink_Flush(node->object.sink_stream);',
         """        if (node->type == MF_TOPOLOGY_OUTPUT_NODE)
        {
            node->u.sink.waiting_for_allocator = FALSE;
            IMFStreamSink_Flush(node->object.sink_stream);
        }""")
    reset = 'if (SUCCEEDED(hr = IMFVideoSampleAllocator_UninitializeSampleAllocator(topo_node->u.sink.allocator)))'
    indent = 16 if 'if (SUCCEEDED(hr) && topo_node->u.sink.allocator)' in text else 12
    edit('session_handle_format_change', reset,
         'topo_node->u.sink.waiting_for_allocator = FALSE;\n' + ' ' * indent + reset)
    return text


EVR_HELPER = r"""/* Catch up before the synchronous mixer performs CPU conversion and upload.
 * Bound consecutive skips so a clock discontinuity cannot blank the stream. */
static BOOL video_stream_skip_late_sample(struct video_stream *stream, IMFSample *sample, LONGLONG timestamp)
{
    LONGLONG now, duration;

    if (!stream->id && stream->parent->stream_count == 1 && (stream->flags & EVR_STREAM_STARTED)
            && !(stream->flags & EVR_STREAM_PREROLLING) && stream->parent->state == EVR_STATE_RUNNING
            && stream->late_skips < 4 && timestamp >= 0
            && SUCCEEDED(IMFSample_GetSampleDuration(sample, &duration)) && duration > 0
            && duration <= MFCLOCK_FREQUENCY_HNS / 10
            && SUCCEEDED(IMFPresentationClock_GetTime(stream->parent->clock, &now))
            && now > timestamp && now - timestamp > max(2 * duration, MFCLOCK_FREQUENCY_HNS / 20)
            && SUCCEEDED(IMFMediaEventQueue_QueueEventParamVar(stream->event_queue,
                    MEStreamSinkRequestSample, &GUID_NULL, S_OK, NULL)))
    {
        if (!stream->late_skips) TRACE("Skipping late EVR sample at %s.\n", debugstr_time(timestamp));
        ++stream->late_skips;
        return TRUE;
    }
    stream->late_skips = 0;
    return FALSE;
}"""


def catch_up_video(text):
    parent = 'struct video_renderer *parent;'
    text = change_once(text, parent, 'unsigned int late_skips;\n    ' + parent)
    signature = 'static HRESULT WINAPI video_stream_sink_ProcessSample(IMFStreamSink *iface, IMFSample *sample)'
    text = change_once(text, signature, EVR_HELPER + '\n\n' + signature)

    def process(body):
        for guard in ('!stream->parent->clock', 'IMFSample_GetSampleTime(sample, &timestamp)',
                      'stream->parent->state == EVR_STATE_RUNNING || stream->flags & EVR_STREAM_PREROLLING'):
            if not re.search(pattern(guard), body):
                raise ValueError(f'Unknown EVR clock or stream state: {guard}')
        start = 'if (!(stream->flags & EVR_STREAM_STARTED))'
        return change_once(body, start, """        if (video_stream_skip_late_sample(stream, sample, timestamp))
        {
            LeaveCriticalSection(&stream->cs);
            return S_OK;
        }

        """ + start)

    text = update_function(text, 'video_stream_sink_ProcessSample', process)
    end = 'stream->flags &= ~EVR_STREAM_STARTED;'
    text = update_function(text, 'video_stream_end_of_stream', lambda body: change_once(
        body, end, 'stream->late_skips = 0;\n    ' + end))
    lock = 'EnterCriticalSection(&stream->cs);'
    return update_function(text, 'video_stream_sink_Flush', lambda body: change_once(
        body, lock, lock + '\n    stream->late_skips = 0;'))


MF_FIXES = (
    ('7f94b48 refill', 'dlls/mf/sar.c', pipeline_audio),
    ('allocator retry', 'dlls/mf/session.c', gate_allocator),
    ('late EVR frames', 'dlls/mf/evr.c', catch_up_video),
)


def apply(root, mf_only=False):
    hunks = json.loads((DATA / 'hunks.json').read_text())
    if mf_only:
        # Queue a refcounted topology node before gating the release callback.
        hunks = [h for h in hunks if h['commit'] == '911cd90']
    fixes = MF_FIXES
    paths = {h['file'] for h in hunks} | {f for _, f, _ in fixes}
    missing = sorted(f for f in paths if not (root / f).is_file())
    if missing:
        print('WARN: 源树缺少文件，跳过对应媒体补丁: ' + ', '.join(missing))
        hunks = [h for h in hunks if h['file'] not in missing]
        fixes = tuple(item for item in fixes if item[1] not in missing)
        paths -= set(missing)
    texts = {f: (root / f).read_text() for f in paths}
    original = dict(texts)
    reports = []
    for h in hunks:
        try:
            c, f = h['commit'], h['file']
            text = texts[f]
            old, new = h['before'], h['after']
            if c == 'dac50ab' and f.endswith('/wg_sample.c'):
                before, after = minimal_hunk(old, new)
                state = 'not-applicable: no MF video sample size parameter'

                def video_probe(body):
                    nonlocal state
                    signature = body.split('\n{', 1)[0]
                    present = bool(re.search(pattern(after), body))
                    if not re.search(r'\bDWORD\s+mf_sample_size\s*,', signature):
                        return replace(body, after, before) if present else body
                    state = 'already' if present else 'applied'
                    return body if present else replace(body, before, after)

                texts[f] = update_function(text, 'wg_transform_read_mf', video_probe)
                reports.append((c, f, state))
                continue
            # The pending-sample switch is identical on synchronous-only trees.
            # Resolve this before the generic full-context match can add .async.
            if c == '977ee5d' and not re.search(r'\bBOOL\s+async\s*;', text):
                pending = 'switch (topo_node->type)' in old
                name = 'session_deliver_pending_samples' if pending else 'session_deliver_sample_to_node'
                def sync_demand(body):
                    pull = 'transform_node_pull_samples(session, topo_node);'
                    guarded = 'if (topo_node->u.transform.async) ' + pull
                    marker = '/* Output is pulled by downstream demand in the delivery loop. */'
                    if marker in body and pull not in body:
                        return body
                    return replace(body, guarded if re.search(pattern(guarded), body) else pull, marker)
                texts[f] = update_function(text, name, sync_demand)
                reports.append((c, f, 'already' if texts[f] == text else 'applied'))
                continue
            if re.search(pattern(new), text):
                reports.append((c, f, 'already'))
                continue
            if len(list(re.finditer(pattern(old), text))) == 1:
                texts[f] = replace(text, old, new)
                reports.append((c, f, 'applied'))
                continue
            old, new = minimal_hunk(old, new)
            if re.search(pattern(new), text):
                reports.append((c, f, 'already'))
                continue
            if c == '68ff9ef' and 'allocated_sample' not in text:
                reports.append((c, f, 'not-applicable: no output sample cache'))
                continue
            if c == '27dea18' and 'UINT input, IMFSample *sample)' in old:
                def ordered(body):
                    if 'BOOL queued)' in body and 'transform_stream_queue_sample(stream, sample, queued)' in body:
                        return body
                    body = replace(body, 'UINT input, IMFSample *sample)', 'UINT input, IMFSample *sample, BOOL queued)')
                    body = replace(body, 'HRESULT hr;', '''HRESULT hr;

        /* New input and EOS must not bypass queued input events. */
        if (!queued && !list_empty(&stream->samples))
            return transform_stream_push_sample(stream, sample);''')
                    return replace(body, 'hr = transform_stream_push_sample(stream, sample);',
                        'hr = transform_stream_queue_sample(stream, sample, queued);')
                text = update_function(text, 'transform_node_push_sample', ordered)
            elif c == '4d03679':
                text = update_function(text, 'audio_renderer_render_callback_GetParameters',
                    lambda body: replace(body, old, new))
            elif c == '7d89d90' and 'MFUnlockWorkQueue' in new:
                text = update_function(text, 'media_source_Shutdown',
                    lambda body: replace(body, old, new))
            elif c == 'f04a00a':
                def format_change(body):
                    if 'MFT_OUTPUT_DATA_BUFFER_NO_SAMPLE;\n        /* Deliver format' in body:
                        return body
                    anchor = '''if (FAILED(hr = allocate_output_samples(session, node, buffers)))
                goto done;
            hr = IMFTransform_ProcessOutput(node->object.transform, 0, node->u.transform.output_count, buffers, &status);'''
                    if 'while (hr == S_OK' in body:
                        raise ValueError('Unrecognized looping format-change layout')
                    return replace(body, anchor, '''for (i = 0; i < node->u.transform.output_count; ++i)
                buffers[i].dwStatus = MFT_OUTPUT_DATA_BUFFER_NO_SAMPLE;
            /* Deliver format events before reallocating downstream samples. */''')
                text = update_function(text, 'transform_node_pull_samples', format_change)
            elif c == '7d89d90' and 'async_request_thin_iface' in old:
                if 'async_request_thin_iface' in text:
                    raise ValueError('Unrecognized thin request layout')
                text = text if 'MFPutWorkItem(source->work_queue, &stream->async_request_iface, token)' in text else replace(text,
                    'MFPutWorkItem(MFASYNC_CALLBACK_QUEUE_STANDARD, &stream->async_request_iface, token)',
                    'MFPutWorkItem(source->work_queue, &stream->async_request_iface, token)')
            elif c == '7d89d90' and 'async_set_rate_iface' in old and 'async_set_rate_iface' not in text:
                reports.append((c, f, 'not-applicable: no asynchronous rate operation'))
                continue
            elif c == '977ee5d':
                pending = 'switch (topo_node->type)' in h['before']
                name = 'session_deliver_pending_samples' if pending else 'session_deliver_sample_to_node'
                def demand(body):
                    if '/* Synchronous output is pulled by downstream demand. */' in body:
                        return body
                    if '/* Output is pulled by downstream demand in the delivery loop. */' in body:
                        return body
                    if pending:
                        if 'u.transform.async' in text:
                            return replace(body, 'transform_node_pull_samples(session, topo_node);',
                                'if (topo_node->u.transform.async)\n                transform_node_pull_samples(session, topo_node);')
                        return replace(body, 'transform_node_pull_samples(session, topo_node);',
                            '/* Synchronous output is pulled by downstream demand. */')
                    if 'u.transform.async' in text:
                        return replace(body, '''{
                    transform_node_pull_samples(session, topo_node);
                    transform_node_deliver_samples(session, topo_node);
                }''', 'transform_node_deliver_samples(session, topo_node);')
                    return replace(body, 'transform_node_pull_samples(session, topo_node);',
                        '/* Output is pulled by downstream demand in the delivery loop. */')
                text = update_function(text, name, demand)
            elif c == 'dac50ab' and f.endswith('wg_transform.c'):
                if '/* Probe pending work before mapping' not in text:
                    check = 'transform->output_sample || gst_atomic_queue_length(transform->output_queue)\n                || gst_atomic_queue_length(transform->input_queue) || transform->draining'
                    if 'WgStepper *stepper;' in text:
                        check += '\n                || (transform->stepper && gst_atomic_queue_length(transform->stepper->fifo))'
                    probe = '''
        /* Probe pending work before mapping the caller's video surface. */
        if (!sample)
        {
            params->result = ''' + check + '''
                    ? S_OK : MF_E_TRANSFORM_NEED_MORE_INPUT;
            return STATUS_SUCCESS;
        }
    '''
                    def add_probe(body):
                        m = re.search(r'\n    if \(', body)
                        if not m:
                            raise ValueError('Missing transform read body')
                        return body[:m.start()] + probe + body[m.start():]
                    text = update_function(text, 'wg_transform_read_data', add_probe)
            else:
                text = replace(text, old, new)
            texts[f] = text
            reports.append((c, f, 'applied' if text != original[f] else 'already'))
        except ValueError as error:
            reports.append((h['commit'], h['file'], f'skipped: {error}'))
    session = texts.get('dlls/mf/session.c', '')
    if 'u.transform.async' in session and not re.search(r'\bBOOL\s+async\s*;', session):
        print('WARN: transform async 字段缺失，跳过 async 一致性检查', file=sys.stderr)
    for label, f, fix in fixes:
        before = texts[f]
        try:
            texts[f] = fix(before)
            if fix(texts[f]) != texts[f]:
                raise ValueError(f'Incomplete {label} fix in {f}')
        except ValueError as error:
            texts[f] = before
            reports.append((label, f, f'skipped: {error}'))
            continue
        reports.append((label, f, 'already' if texts[f] == before else 'applied'))
    # Normalize 4-arg calls after the 27dea18 signature gained BOOL queued.
    _sess = texts.get('dlls/mf/session.c')
    if _sess and re.search(r'session_deliver_sample_to_node\([^;{]*?IMFSample\s*\*\s*sample\s*,\s*BOOL\s+queued\)', _sess):
        def _norm_call(m):
            parts = m.group(1).split(',')
            if len(parts) == 4 and parts[0].strip() == 'session':
                return 'session_deliver_sample_to_node(%s, FALSE)' % ', '.join(p.strip() for p in parts)
            return m.group(0)
        _fixed = re.sub(r'\bsession_deliver_sample_to_node\s*\(([^()]*)\)', _norm_call, _sess)
        if _fixed != _sess:
            texts['dlls/mf/session.c'] = _fixed
            reports.append(('normalize', 'dlls/mf/session.c', 'applied: 4-arg calls -> queued=FALSE'))
    for f, text in texts.items():
        if text != original[f]:
            (root / f).write_text(text)
    for c, f, state in reports:
        print(f'{c} {f}: {state}')
    print('applied' if texts != original else 'already')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--mf-only', action='store_true', help='Only apply playback fixes and allocator notification lifetime protection')
    args = parser.parse_args()
    try:
        apply(args.source.resolve(), mf_only=args.mf_only)
    except (OSError, ValueError) as error:
        print(f'ERROR: media playback patch set: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
