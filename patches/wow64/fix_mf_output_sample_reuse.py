#!/usr/bin/env python3
"""Retain unused MFT output samples to prevent allocator notification retry loops."""
from pathlib import Path
import sys

EDITS = [('struct transform_stream\n{\n',
  'struct transform_stream\n'
  '{\n'
  '    IMFSample *allocated_sample; /* termux_mf_output_sample_reuse */\n'),
 ('    while (SUCCEEDED(transform_stream_pop_event(stream, &event)))\n'
  '        IMFMediaEvent_Release(event);\n',
  '    if (stream->allocated_sample)\n'
  '    {\n'
  '        IMFSample_Release(stream->allocated_sample);\n'
  '        stream->allocated_sample = NULL;\n'
  '    }\n'
  '\n'
  '    while (SUCCEEDED(transform_stream_pop_event(stream, &event)))\n'
  '        IMFMediaEvent_Release(event);\n'),
 ('    if (!(topo_node = session_get_topo_node_output(session, transform, output, &input)))\n',
  '    if ((*sample = transform->u.transform.outputs[output].allocated_sample))\n'
  '    {\n'
  '        transform->u.transform.outputs[output].allocated_sample = NULL;\n'
  '        buffer_size = max(stream_info->cbSize, '
  'transform->u.transform.outputs[output].min_buffer_size);\n'
  '        if (termux_mf_output_sample_capacity(*sample) >= buffer_size)\n'
  '            return S_OK;\n'
  '        IMFSample_Release(*sample);\n'
  '        *sample = NULL;\n'
  '    }\n'
  '\n'
  '    if (!(topo_node = session_get_topo_node_output(session, transform, output, &input)))\n'),
 ('            if (FAILED(hr = transform_stream_push_sample(stream, buffers[i].pSample)))\n'
  '                WARN("Failed to queue output sample, hr %#lx\\n", hr);\n'
  '        }\n',
  '            if (FAILED(hr = transform_stream_push_sample(stream, buffers[i].pSample)))\n'
  '                WARN("Failed to queue output sample, hr %#lx\\n", hr);\n'
  '        }\n'
  '        else if (hr == MF_E_TRANSFORM_NEED_MORE_INPUT && !stream->allocated_sample)\n'
  '        {\n'
  '            stream->allocated_sample = buffers[i].pSample;\n'
  '            buffers[i].pSample = NULL;\n'
  '        }\n'),
 ('static HRESULT transform_get_external_output_sample(',
  '/* Unused output buffers may have zero current length. Check their capacity. */\n'
  'static UINT64 termux_mf_output_sample_capacity(IMFSample *sample)\n'
  '{\n'
  '    IMFMediaBuffer *buffer;\n'
  '    DWORD count, i, size;\n'
  '    UINT64 capacity = 0;\n'
  '\n'
  '    if (FAILED(IMFSample_GetBufferCount(sample, &count))) return 0;\n'
  '    for (i = 0; i < count; ++i)\n'
  '    {\n'
  '        if (FAILED(IMFSample_GetBufferByIndex(sample, i, &buffer))) return 0;\n'
  '        if (FAILED(IMFMediaBuffer_GetMaxLength(buffer, &size)))\n'
  '        {\n'
  '            IMFMediaBuffer_Release(buffer);\n'
  '            return 0;\n'
  '        }\n'
  '        capacity += size;\n'
  '        IMFMediaBuffer_Release(buffer);\n'
  '    }\n'
  '    return capacity;\n'
  '}\n'
  '\n'
  'static HRESULT transform_get_external_output_sample(')]

def patch(root):
    path = Path(root) / 'dlls/mf/session.c'
    if not path.exists():
        return 'not applicable (no mf/session.c)'
    text = path.read_text()
    if 'termux_mf_output_sample_reuse' in text:
        return 'already patched'
    if 'static UINT64 termux_mf_output_sample_capacity(' in text:
        return 'already patched upstream cache capacity'
    if 'stream->allocated_sample' in text:
        old_check = 'SUCCEEDED(IMFSample_GetTotalLength(*sample, &sample_size)) && sample_size >= buffer_size'
        if old_check not in text:
            return 'upstream sample cache present'
        # Match the declaration too, avoiding an unused variable after replacement.
        upstream_edits = [
            ('    DWORD buffer_size, sample_size, input;\n',
             '    DWORD buffer_size, input;\n'),
            (old_check, 'termux_mf_output_sample_capacity(*sample) >= buffer_size'),
            EDITS[4],
        ]
        for old, new in upstream_edits:
            if text.count(old) != 1:
                raise RuntimeError('unsupported upstream cache anchor: ' + old.splitlines()[0])
            text = text.replace(old, new, 1)
        path.write_text(text)
        return 'patched upstream cache capacity'
    for old, new in EDITS:
        if text.count(old) != 1:
            raise RuntimeError('unsupported anchor: ' + old.splitlines()[0])
        text = text.replace(old, new, 1)
    path.write_text(text)
    return 'patched'

if __name__ == '__main__':
    try:
        print('[mf-output-sample-reuse] ' + patch(sys.argv[1] if len(sys.argv) > 1 else '.'))
    except (OSError, RuntimeError) as error:
        sys.exit('[mf-output-sample-reuse] ERROR: ' + str(error))
