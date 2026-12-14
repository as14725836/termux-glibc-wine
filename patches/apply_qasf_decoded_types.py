#!/usr/bin/env python3
"""Apply DWProton 29117061 after either version of the 0061 QASF patch."""
from pathlib import Path
import sys

INIT = 'static HRESULT asf_stream_init_compressed_type(struct asf_stream *stream)'
HELPER = """static BOOL asf_is_decoded_type(const WM_MEDIA_TYPE *mt)
{
    if (IsEqualGUID(&mt->majortype, &MEDIATYPE_Audio))
        return IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_PCM)
                || IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_IEEE_FLOAT);

    return IsEqualGUID(&mt->majortype, &MEDIATYPE_Video)
            && (IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_RGB24)
            || IsEqualGUID(&mt->subtype, &MEDIASUBTYPE_RGB32));
}

"""
OLD = """            if (SUCCEEDED(hr = IWMMediaProps_GetMediaType(props, mt, &size)))
                hr = CopyMediaType(&stream->compressed_mt, (AM_MEDIA_TYPE *)mt);
"""
GUARDED = """            /* The profile can report the decoded output type. Caching it as
             * compressed would request encoded packets for a raw output pin. */
            if (SUCCEEDED(hr = IWMMediaProps_GetMediaType(props, mt, &size))
                    && !asf_is_decoded_type(mt))
                hr = CopyMediaType(&stream->compressed_mt, (AM_MEDIA_TYPE *)mt);
"""


def main(root):
    path = root / 'dlls/qasf/asfreader.c'
    text = path.read_text(encoding='utf-8') if path.is_file() else ''
    if 'asf_stream_init_compressed_type' not in text and 'compressed_mt' not in text:
        print('[29117061] SKIP: no QASF compressed delivery support')
        return
    if HELPER in text and GUARDED in text:
        print('[29117061] QASF decoded type guard already applied')
        return
    if text.count(INIT) != 1 or text.count(OLD) != 1 or 'asf_is_decoded_type' in text:
        raise ValueError('Unexpected QASF compressed type initialization')
    result = text.replace(INIT, HELPER + INIT).replace(OLD, GUARDED)
    path.write_text(result, encoding='utf-8')
    print('[29117061] QASF decoded type guard applied')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
