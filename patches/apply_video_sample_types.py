#!/usr/bin/env python3
"""Port DWProton e0eb7ad and 67c5b5d after apply_qasf_reader_fixes.py."""
from pathlib import Path
import sys


def update(path, anchor, edits, last=None):
    if not path.is_file():
        print(f'[video-types] SKIP: missing {path}')
        return
    text = path.read_text(encoding='utf-8')
    if anchor not in text:
        print(f'[video-types] SKIP: {path} lacks {anchor}')
        return
    start = text.index(anchor) if not last else text.rindex("/*", 0, text.index(anchor))
    end = text.index('\n}', text.index(last, start) if last else start)
    block = text[start:end]
    if all(block.count(new) == 1 for old, new in edits):
        print(f'[video-types] already applied: {path}')
        return
    for old, new in edits:
        if block.count(old) != 1 or new in block:
            raise ValueError(f'{path}: unexpected or partial patch near {old.splitlines()[0]}')
        block = block.replace(old, new, 1)
    path.write_text(text[:start] + block + text[end:], encoding='utf-8')
    print(f'[video-types] applied: {path}')


def main(root):
    image_size = '    video_format->bmiHeader.biSizeImage = wg_format_get_max_size(format);'
    update(root / 'dlls/winegstreamer/quartz_parser.c', 'amt_from_wg_format_video(', [
        ('''    if (wm)
        mt->bFixedSizeSamples = TRUE;
    else
        mt->bTemporalCompression = TRUE;
    mt->lSampleSize = 1;''', '''    mt->bFixedSizeSamples = TRUE;
    mt->bTemporalCompression = FALSE;'''),
        (image_size, image_size + '\n    mt->lSampleSize = video_format->bmiHeader.biSizeImage;'),
    ])
    reader = root / 'dlls/qasf/asfreader.c'
    update(reader, 'static BOOL asf_can_offer_top_down(', [
        ("""/* Prefer top-down RGB32 for renderers that copy scanlines directly. Offer
 * the original bottom-up DIB immediately afterwards as a fallback. */""",
         """/* Some texture renderers accept both RGB32 orientations but assume bottom-up
 * pixels. Offer the reader's original DIB first and keep top-down as a fallback. */"""),
        ('stream->top_down_index = i;', 'stream->top_down_index = i + 1;'),
        ('asf_stream_get_reader_type(iface, index > extra ? index - 1 : index, mt);',
         'asf_stream_get_reader_type(iface,\n            extra != MAXDWORD && index >= extra ? index - 1 : index, mt);'),
    ], last='static HRESULT asf_stream_get_media_type(')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
