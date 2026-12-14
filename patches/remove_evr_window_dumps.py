#!/usr/bin/env python3
"""Remove the synchronous EVR diagnostics deleted in e5ebf5cb95bb."""
import re
import sys
from pathlib import Path


TARGETS = {'dlls/evr/presenter.c': 'dump_present_windows_cb',
           'dlls/mf/evr.c': 'dump_window_cb'}


def clean(text, callback):
    if callback not in text:
        return text
    signature = rf'^static BOOL CALLBACK {callback}\(HWND hwnd, LPARAM lparam\)'
    text = re.sub(signature + r';\n\n?', '', text, flags=re.M)
    text = re.sub(signature + r'\n\{\n(?:[ \t].*\n|\n)*^\}\n\n?', '', text, flags=re.M)
    call = rf'EnumWindows\({callback}, 0\);'
    once = (r'^    \{\s+static BOOL dumped;\s+if \(!dumped\)\s+\{\s+dumped = TRUE;\s+'
            r'WARN\([^;\n]+\);\s+' + call + r'\s+\}\s+\}\n\n?')
    text = re.sub(once, '', text, flags=re.M)
    if callback == 'dump_window_cb':
        delayed = (r'^ +(?:/\* Dump the process windows(?:(?!\*/)[\s\S])*\*/\s+)?'
                   r'if \(\+\+diag_count == 200\)\s+\{\s+WARN\([^;\n]+\);\s+'
                   + call + r'\s+\}\n\n?')
        text, count = re.subn(delayed, '', text, flags=re.M)
        if count and text.count('diag_count') == 1:
            text = re.sub(r'^ +static unsigned int diag_count;\n', '', text, flags=re.M)
    if callback in text:
        raise ValueError(f'Unexpected EVR diagnostic layout for {callback}')
    return text


def main(root):
    if not (root / 'dlls/mf').is_dir():
        raise SystemExit(f'Invalid Wine source directory {root}')
    edits = {}
    for name, callback in TARGETS.items():
        path = root / name
        if path.is_file():
            original = path.read_text(encoding='utf-8')
            result = clean(original, callback)
            if result != original:
                edits[path] = result
    for path, result in edits.items():
        path.write_text(result, encoding='utf-8')
        print(f'[e5ebf5c] applied {path}')
    if not edits:
        print('[e5ebf5c] skipped, no synchronous EVR window dumps')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
