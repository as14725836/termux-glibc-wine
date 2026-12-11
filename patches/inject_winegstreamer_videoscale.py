#!/usr/bin/env python3
"""Apply as14725836/wine@9c3f05cd80004527b3d633cbdf72caa18ecc7445.

Add videoscale after the software videoflip and before the final converter.
Supports whitespace changes in Wine/Proton trees. Never touches the GL path.
Final line: injected | already | not-applicable | failed. No backup files.
"""
import re
import sys
from pathlib import Path

FLIP = re.compile(
    r'(?P<indent>^[ \t]*)if\s*\(\s*!\(element\s*=\s*create_element\('
    r'\s*"videoflip"\s*,\s*"good"\s*\)\)\s*'
    r'\|\|\s*!append_element\(parser->container,\s*element,\s*&first,\s*&last\)\)'
    r'\s*(?P<failure>return false;|goto out;)\s*stream->flip\s*=\s*element;[^\S\n]*\n', re.M)
SCALE = re.compile(
    r'if\s*\(\s*!\(element\s*=\s*create_element\(\s*"videoscale"\s*,\s*"base"\s*\)\)'
    r'\s*\|\|\s*!append_element\(parser->container,\s*element,\s*&first,\s*&last\)\)'
    r'\s*(?:return false;|goto out;)\s*gst_util_set_object_arg\(G_OBJECT\(element\),\s*"add-borders",\s*"false"\);')
CONVERT = re.compile(r'if\s*\(\s*!\(element\s*=\s*create_element\(\s*"videoconvert"\s*,\s*"base"\s*\)')


def inject_legacy(path, text):
    """Wine 7/8 explicitly add and link each element instead of append_element."""
    if 'termux_videoscale_9c3f05c' in text:
        required = ('gst_element_link(flip, scale);', 'gst_element_link(scale, vconv2);',
                    'gst_util_set_object_arg(G_OBJECT(scale), "add-borders", "false");',
                    'gst_bin_add(GST_BIN(parser->container), scale);')
        return 'already' if all(s in text for s in required) else 'failed'
    sites = [
        ('GstElement *deinterlace, *vconv, *flip, *vconv2;',
         'GstElement *deinterlace, *vconv, *flip, *scale, *vconv2;'),
        ('        /* videoflip does not support 15 and 16-bit RGB so add a second videoconvert',
         '        /* termux_videoscale_9c3f05c: scale dynamically requested output sizes. */\n'
         '        if (!(scale = create_element("videoscale", "base")))\n'
         '            goto out;\n'
         '        gst_util_set_object_arg(G_OBJECT(scale), "add-borders", "false");\n\n'
         '        /* videoflip does not support 15 and 16-bit RGB so add a second videoconvert'),
        ('        gst_bin_add(GST_BIN(parser->container), vconv2);',
         '        gst_bin_add(GST_BIN(parser->container), scale);\n'
         '        gst_element_sync_state_with_parent(scale);\n'
         '        gst_bin_add(GST_BIN(parser->container), vconv2);'),
        ('        gst_element_link(flip, vconv2);',
         '        gst_element_link(flip, scale);\n'
         '        gst_element_link(scale, vconv2);'),
    ]
    if any(text.count(anchor) != 1 for anchor, _ in sites):
        print('failed: legacy video chain anchors are missing or ambiguous')
        return 'failed'
    for anchor, replacement in sites:
        text = text.replace(anchor, replacement, 1)
    path.write_text(text, encoding='utf-8', errors='surrogateescape')
    return 'injected'


def inject(root):
    path = Path(root) / 'dlls/winegstreamer/wg_parser.c'
    if not path.is_file():
        print('not-applicable: source has no winegstreamer/wg_parser.c processing chain')
        return 'not-applicable'
    text = path.read_text(encoding='utf-8', errors='surrogateescape')
    matches = list(FLIP.finditer(text))
    if not matches and ('GstElement *deinterlace, *vconv, *flip, *vconv2;' in text
                        or 'termux_videoscale_9c3f05c' in text):
        return inject_legacy(path, text)
    if len(matches) != 1:
        print('failed: expected one software videoflip chain, found %d' % len(matches))
        return 'failed'
    match = matches[0]
    # Restrict recognition to this chain, before its first link/return/branch end.
    tail = text[match.end():]
    boundary = re.search(r'link_src_to_element|^    }', tail, re.M)
    chain = tail[:boundary.start()] if boundary else ''
    converters = list(CONVERT.finditer(chain))
    if len(converters) != 1:
        print('failed: final software videoconvert anchor is missing or ambiguous')
        return 'failed'
    prefix = chain[:converters[0].start()]
    if SCALE.search(prefix):
        return 'already'
    if '"videoscale"' in chain:
        print('failed: existing videoscale differs from requested patch; refusing to duplicate')
        return 'failed'
    indent = match.group('indent')
    lines = [
        '',
        '/* Downstream filters may request a different frame size during dynamic',
        ' * format changes. videoconvert cannot resize the decoded frames. */',
        'if (!(element = create_element("videoscale", "base"))',
        '        || !append_element(parser->container, element, &first, &last))',
        '    ' + match.group('failure'),
        'gst_util_set_object_arg(G_OBJECT(element), "add-borders", "false");',
    ]
    code = '\n'.join(indent + line if line else '' for line in lines) + '\n'
    result = text[:match.end()] + code + text[match.end():]
    path.write_text(result, encoding='utf-8', errors='surrogateescape')
    return 'injected'


def main():
    if len(sys.argv) != 2:
        print('usage: inject_winegstreamer_videoscale.py <wine-source-dir>', file=sys.stderr)
        print('failed')
        return 1
    try:
        status = inject(sys.argv[1])
    except OSError as exc:
        print('failed: %s' % exc)
        status = 'failed'
    print(status)
    return 1 if status == 'failed' else 0


if __name__ == '__main__':
    sys.exit(main())
