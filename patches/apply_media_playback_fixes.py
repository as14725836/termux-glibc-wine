#!/usr/bin/env python3
"""Apply the eight media fixes f04a00a through dac50ab, inclusive.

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


def apply(root):
    hunks = json.loads((DATA / 'hunks.json').read_text())
    paths = {h['file'] for h in hunks}
    texts = {f: (root / f).read_text() for f in paths}
    original = dict(texts)
    reports = []
    for h in hunks:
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
    session = texts['dlls/mf/session.c']
    if 'u.transform.async' in session and not re.search(r'\bBOOL\s+async\s*;', session):
        raise ValueError('Transform async access without a field declaration')
    for f, text in texts.items():
        if text != original[f]:
            (root / f).write_text(text)
    for c, f, state in reports:
        print(f'{c} {f}: {state}')
    print('applied' if texts != original else 'already')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    args = parser.parse_args()
    try:
        apply(args.source.resolve())
    except (OSError, ValueError) as error:
        print(f'ERROR: media playback patch set: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
