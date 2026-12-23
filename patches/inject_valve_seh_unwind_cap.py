# -*- coding: utf-8 -*-
"""Cap Valve/WoW64 SEH unwind loops.

GCR.exe under the FEX WoW64 build raises EXCEPTION_GUARD_PAGE, then Wine's
virtual_unwind() keeps re-unwinding the same unknown-PC frame without the
control PC ever moving, producing millions of "virtual_unwind backtrace ...
unknown module" warnings and freezing startup.

The ARM64X ntdll ships three copies of this loop (signal_arm64.c,
signal_arm64ec.c, signal_x86_64.c); FEX WoW64 runs the ARM64 one, so all three
are patched.

v4: when the unwind stalls, first hand the exception to the TEB handler chain
(that is where the guest/FEX handlers live) instead of silently resuming, so
the protected game's own exception logic still runs. Only if nobody handles it
do we resume the faulting instruction for guard pages (Wine clears VPROT_GUARD
before raising STATUS_GUARD_PAGE_VIOLATION, so a retry is the correct one-shot
guard-page semantics), and abort otherwise.
v5: do not treat a repeated EstablisherFrame as a stall.  For a frameless
x86_64 function Wine reports the current RSP as EstablisherFrame, which is
legitimately equal to the caller SP returned by the previous unwinder step;
the v4 check aborted the unwind of an ordinary C++ exception (e06d7363) from
the protected executable.  Detect only when both PC and SP fail to advance.
"""
import sys
from pathlib import Path

MARK = 'WINE_SEH_UNWIND_LOOP_CAP_V5'
CAP = 4096
STUCK_LIMIT = 3
STALL = (
    '        if (rec->ExceptionCode == STATUS_GUARD_PAGE_VIOLATION)\n'
    '        {\n'
    '            if (!teb_tried)\n'
    '            {\n'
    '                teb_tried = TRUE;\n'
    '                dispatch.LanguageHandler = NULL;\n'
    '                WARN( "seh unwind loop: guard page, trying TEB handlers at %p\\n",\n'
    '                      (void *)(ULONG_PTR)rec->ExceptionAddress );\n'
    '                goto call_teb_handlers;\n'
    '            }\n'
    '            WARN( "seh unwind loop: guard page, resuming at %p\\n",\n'
    '                  (void *)(ULONG_PTR)rec->ExceptionAddress );\n'
    '            return STATUS_SUCCESS;\n'
    '        }\n'
    '        break;\n'
)
def build_loop_new(pc, sp):
    return (
        '    for (;;)\n'
        '    {\n'
        '        if (++unwind_count > ' + str(CAP) + ')\n'
        '        {\n'
        '            ERR( "seh unwind loop: too many frames, aborting\\n" );\n'
        + STALL +
        '        }\n'
        '        /* EstablisherFrame is the current frame base, not the caller SP:\n'
        '           a frameless x86_64 frame legitimately returns the same value\n'
        '           as the previous frame unwound SP.  Detect a loop only when\n'
        '           the complete unwinder state (PC and SP) fails to advance. */\n'
        '        if (have_state && ' + pc + ' == last_pc && ' + sp + ' == last_sp)\n'
        '        {\n'
        '            if (++stuck_state > ' + str(STUCK_LIMIT) + ')\n'
        '            {\n'
        '                WARN( "seh unwind loop: pc/sp not advancing at %p sp %I64x (%u frames)\\n",\n'
        '                      (void *)' + pc + ', (ULONG64)' + sp + ', unwind_count );\n'
        + STALL +
        '            }\n'
        '        }\n'
        '        else\n'
        '        {\n'
        '            stuck_state = 0;\n'
        '        }\n'
        '        last_pc = ' + pc + ';\n'
        '        last_sp = (ULONG64)' + sp + ';\n'
        '        have_state = TRUE;\n'
        '        if (unwind_count == 64)\n'
        '            WARN( "seh unwind cap active: %u frames at pc %p\\n", unwind_count,\n'
        '                  (void *)' + pc + ' );\n'
        '        status = virtual_unwind( UNW_FLAG_EHANDLER,'
    )
def build_done_new(sp):
    return (
        '    unwind_done:\n'
        '        if (!dispatch.EstablisherFrame) break;\n'
    )
def vars_for(kind):
    follow = (
        '    ULONG64 last_sp = 0; /* ' + MARK + ' */\n'
        '    ULONG_PTR last_pc = 0;\n'
        '    unsigned int unwind_count = 0, stuck_state = 0;\n'
        '    BOOL have_state = FALSE, teb_tried = FALSE;\n'
    )
    if kind in ('arm64ec', 'arm64'):
        return follow, 'context.Pc', 'context.Sp'
    return follow, 'context.Rip', 'context.Rsp'


def cap_file(path, kind):
    src = path.read_text(errors='surrogateescape')
    if MARK in src:
        return 'already'
    marker = 'NTSTATUS call_seh_handlers( EXCEPTION_RECORD *rec, CONTEXT *orig_context )'
    if kind in ('arm64ec', 'arm64'):
        var_old = '    NTSTATUS status;\n    ULONG_PTR frame;\n    DWORD res;\n'
    else:
        var_old = '    NTSTATUS status;\n    ULONG_PTR frame, nested_frame;\n    DWORD res;\n'
    follow, pc, sp = vars_for(kind)
    i = src.find(marker)
    if i < 0:
        return 'no-match:func'
    j = src.find(var_old, i)
    if j < 0 or j > i + 1500:
        return 'no-match:vars'
    src = src[:j] + var_old + follow + src[j + len(var_old):]
    loop_old = '    for (;;)\n    {\n        status = virtual_unwind( UNW_FLAG_EHANDLER,'
    if loop_old not in src:
        return 'no-match:loop'
    src = src.replace(loop_old, build_loop_new(pc, sp), 1)
    done_old = '    unwind_done:\n        if (!dispatch.EstablisherFrame) break;\n'
    if done_old not in src:
        return 'no-match:done'
    src = src.replace(done_old, build_done_new(sp), 1)
    k = src.find('if (dispatch.LanguageHandler)', j)
    if k < 0:
        return 'no-match:lh'
    k = src.rfind('\n', 0, k) + 1
    src = src[:k] + '    call_teb_handlers:\n' + src[k:]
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