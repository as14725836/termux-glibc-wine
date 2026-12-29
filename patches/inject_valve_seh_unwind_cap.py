# -*- coding: utf-8 -*-
"""Cap Valve/WoW64 SEH unwind loops (v6, anchor-tolerant).
v6: the various Proton / arm64ec trees (GameNative, Pipetto, GE, ...) differ in
the exact local variable block and in what they put inside the unwind loop, so
the patch no longer rewrites the loop by matching its text.  It only inserts:
  * the unwind-cap state variables right after the function's opening brace,
  * the cap/stall checks right after the loop's opening brace,
  * the call_teb_handlers: label in front of the LanguageHandler dispatch.
Behaviour is the same as v5: hand stalled guard-page unwinds to the TEB handler
chain, resume a guard page once, abort otherwise; only treat both PC and SP as
a stall.
"""
import re
import sys
from pathlib import Path

MARK = 'WINE_SEH_UNWIND_LOOP_CAP_V6'
OLD_MARKS = ('WINE_SEH_UNWIND_LOOP_CAP_V5', MARK)
CAP = 4096
STUCK_LIMIT = 3

STALL = """\
            if (rec->ExceptionCode == STATUS_GUARD_PAGE_VIOLATION)
            {
                if (!teb_tried)
                {
                    teb_tried = TRUE;
                    dispatch.LanguageHandler = NULL;
                    WARN( "seh unwind loop: guard page, trying TEB handlers at %p\\n",
                          (void *)(ULONG_PTR)rec->ExceptionAddress );
                    goto call_teb_handlers;
                }
                WARN( "seh unwind loop: guard page, resuming at %p\\n",
                      (void *)(ULONG_PTR)rec->ExceptionAddress );
                return STATUS_SUCCESS;
            }
            break;
"""

LOOP_BLOCK = """\
        /* @MARK@ */
        if (have_state && @PC@ == last_pc && @SP@ == last_sp)
        {
            if (++stuck_state > @STUCK@)
            {
                WARN( "seh unwind loop: pc/sp not advancing at %p sp %I64x (%u frames)\\n",
                      (void *)(ULONG_PTR)@PC@, (ULONG64)@SP@, unwind_count );
@STALL@            }
        }
        else
        {
            stuck_state = 0;
        }
        last_pc = @PC@;
        last_sp = (ULONG64)@SP@;
        have_state = TRUE;
        if (++unwind_count > @CAP@)
        {
            ERR( "seh unwind loop: too many frames, aborting\\n" );
@STALL@        }
"""

VARS = """\
    ULONG64 last_sp = 0; /* @MARK@ */
    ULONG_PTR last_pc = 0;
    unsigned int unwind_count = 0, stuck_state = 0;
    BOOL have_state = FALSE, teb_tried = FALSE;
"""


def vars_for(kind):
    if kind in ('arm64ec', 'arm64'):
        return 'context.Pc', 'context.Sp'
    return 'context.Rip', 'context.Rsp'


def sub(text, pc, sp):
    return (text.replace('@MARK@', MARK).replace('@PC@', pc).replace('@SP@', sp)
            .replace('@STUCK@', str(STUCK_LIMIT)).replace('@CAP@', str(CAP))
            .replace('@STALL@', STALL))


def cap_file(path, kind):
    src = path.read_text(errors='surrogateescape')
    if any(m in src for m in OLD_MARKS):
        return 'already'

    marker = 'NTSTATUS call_seh_handlers( EXCEPTION_RECORD *rec, CONTEXT *orig_context )'
    i = src.find(marker)
    if i < 0:
        return 'no-match:func'

    brace = src.find('{', i)
    if brace < 0 or brace > i + 400:
        return 'no-match:brace'
    nl = src.find('\n', brace)
    if nl < 0:
        return 'no-match:brace'
    src = src[:nl + 1] + VARS.replace('@MARK@', MARK) + src[nl + 1:]

    loop = src.find('for (;;)', i)
    if loop < 0:
        return 'no-match:loop'
    loop_brace = src.find('{', loop)
    if loop_brace < 0 or loop_brace > loop + 60:
        return 'no-match:loop'
    nl = src.find('\n', loop_brace)
    if nl < 0:
        return 'no-match:loop'
    pc, sp = vars_for(kind)
    src = src[:nl + 1] + sub(LOOP_BLOCK, pc, sp) + src[nl + 1:]

    m = re.search(r'\n([ \t]*)if \(dispatch\.LanguageHandler\)', src[i:])
    if not m:
        return 'no-match:lh'
    pos = i + m.start() + 1
    src = src[:pos] + '    call_teb_handlers:\n' + src[pos:]

    path.write_text(src, errors='surrogateescape')
    return 'injected'


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    statuses = []
    for name, kind in (('signal_arm64.c', 'arm64'), ('signal_arm64ec.c', 'arm64ec'),
                       ('signal_x86_64.c', 'x86_64')):
        p = root / 'dlls' / 'ntdll' / name
        if not p.is_file():
            statuses.append('%s:skip' % name)
            continue
        statuses.append('%s:%s' % (name, cap_file(p, kind)))
    print('valve seh unwind loop cap: ' + ' '.join(statuses))
    print(' '.join(s.split(':', 1)[1] for s in statuses))
    ok = all(s.endswith((':injected', ':already', ':skip')) for s in statuses)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())