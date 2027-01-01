#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kernel32/toolhelp: implement TH32CS_SNAPHEAPLIST snapshots.

Themida calls CreateToolhelp32Snapshot(TH32CS_SNAPHEAPLIST|...) while it
initialises; Wine only prints  fixme:toolhelp:CreateToolhelp32Snapshot
Unimplemented: heap list snapshot  and hands back an empty snapshot, and
Heap32ListFirst/Next/Heap32First/Heap32Next are plain stubs.  A packer that
enumerates heaps to look for debugger artifacts may treat that as failure.

This injector fills the snapshot with the real process heaps (GetProcessHeaps)
and implements the four heap32 functions on top of the undocumented
RtlWalkHeap from ntdll (the same entry layout the ntdll and kernel32 heap
tests use).

Usage: python3 inject_toolhelp_heap_snapshot.py <wine-src-root>
Last line: injected / already / skip
"""
import os
import re
import sys

MARKER = "toolhelp_heap_snapshot"

CANDIDATES = [
    os.path.join("dlls", "kernel32", "toolhelp.c"),
    os.path.join("dlls", "toolhelp", "toolhelp.c"),
]

HELPERS = r"""
/* Wine hack: TH32CS_SNAPHEAPLIST support (%(marker)s). */
struct toolhelp_heap_walk
{
    HANDLE  heap;
    void   *entry;
};

#define TOOLHELP_MAX_HEAPS 32
static struct toolhelp_heap_walk toolhelp_walks[TOOLHELP_MAX_HEAPS];

/* same layout as the internal ntdll rtl_heap_entry */
struct toolhelp_rtl_heap_entry
{
    LPVOID lpData;
    SIZE_T cbData;
    BYTE   cbOverhead;
    BYTE   iRegionIndex;
    WORD   wFlags;
    union
    {
        struct
        {
            HANDLE hMem;
            DWORD  dwReserved[3];
        } Block;
        struct
        {
            DWORD  dwCommittedSize;
            DWORD  dwUnCommittedSize;
            LPVOID lpFirstBlock;
            LPVOID lpLastBlock;
        } Region;
    };
};

static ULONG toolhelp_heap_count( DWORD process )
{
    if (process && process != GetCurrentProcessId()) return 0;
    return GetProcessHeaps( 0, NULL );
}

static void fill_heap( struct snapshot *snap, ULONG *offset, ULONG num )
{
    HEAPLIST32 *hl;
    HANDLE *heaps;
    ULONG i;

    snap->heap_count = num;
    snap->heap_pos = 0;
    if (!num) return;
    if (!(heaps = HeapAlloc( GetProcessHeap(), 0, num * sizeof(HANDLE) )) ||
        !GetProcessHeaps( num, heaps ))
    {
        HeapFree( GetProcessHeap(), 0, heaps );
        snap->heap_count = 0;
        return;
    }
    snap->heap_offset = *offset;
    hl = (HEAPLIST32 *)&snap->data[*offset];
    for (i = 0; i < num; i++)
    {
        hl[i].dwSize = sizeof(HEAPLIST32);
        hl[i].th32ProcessID = GetCurrentProcessId();
        hl[i].th32HeapID = (ULONG_PTR)heaps[i];
        hl[i].dwFlags = (heaps[i] == GetProcessHeap()) ? HF32_DEFAULT : 0;
    }
    HeapFree( GetProcessHeap(), 0, heaps );
    *offset += num * sizeof(HEAPLIST32);
}

static BOOL next_heap( HANDLE hSnapShot, LPHEAPLIST32 lphl, BOOL first )
{
    struct snapshot *snap;
    BOOL ret = FALSE;

    if (lphl->dwSize < sizeof(HEAPLIST32))
    {
        SetLastError( ERROR_INSUFFICIENT_BUFFER );
        WARN( "Result buffer too small (%ld)\n", (long)lphl->dwSize );
        return FALSE;
    }
    if ((snap = MapViewOfFile( hSnapShot, FILE_MAP_ALL_ACCESS, 0, 0, 0 )))
    {
        if (first) snap->heap_pos = 0;
        if (snap->heap_pos < snap->heap_count)
        {
            LPHEAPLIST32 hl = (LPHEAPLIST32)&snap->data[snap->heap_offset];
            *lphl = hl[snap->heap_pos++];
            ret = TRUE;
        }
        else SetLastError( ERROR_NO_MORE_FILES );
        UnmapViewOfFile( snap );
    }
    return ret;
}
"""

HEAP32 = r"""
static struct toolhelp_heap_walk *heap_walk_state( ULONG_PTR heap_id, BOOL reset )
{
    struct toolhelp_heap_walk *slot = NULL, *empty = NULL;
    unsigned int i;

    for (i = 0; i < TOOLHELP_MAX_HEAPS; i++)
    {
        if (toolhelp_walks[i].heap == (HANDLE)heap_id) { slot = &toolhelp_walks[i]; break; }
        if (!toolhelp_walks[i].heap && !empty) empty = &toolhelp_walks[i];
    }
    if (!slot) slot = empty;
    if (!slot) return NULL;
    if (!slot->entry &&
        !(slot->entry = HeapAlloc( GetProcessHeap(), 0, sizeof(struct toolhelp_rtl_heap_entry) )))
        return NULL;
    slot->heap = (HANDLE)heap_id;
    if (reset) memset( slot->entry, 0, sizeof(struct toolhelp_rtl_heap_entry) );
    return slot;
}

static BOOL next_heap_entry( LPHEAPENTRY32 lphe, ULONG_PTR heap_id, BOOL first )
{
    struct toolhelp_heap_walk *slot;
    struct toolhelp_rtl_heap_entry *entry;

    if (lphe->dwSize < sizeof(HEAPENTRY32))
    {
        SetLastError( ERROR_INSUFFICIENT_BUFFER );
        WARN( "Result buffer too small (%ld)\n", (long)lphe->dwSize );
        return FALSE;
    }
    if (!(slot = heap_walk_state( heap_id, first ))) return FALSE;
    entry = slot->entry;
    for (;;)
    {
        if (RtlWalkHeap( slot->heap, entry )) break;
        if ((entry->wFlags & 0x0002) || !(entry->wFlags & 0x0010)) continue;
        if (!entry->lpData) continue;
        lphe->dwSize = sizeof(HEAPENTRY32);
        lphe->hHandle = NULL;
        lphe->dwAddress = (ULONG_PTR)entry->lpData;
        lphe->dwBlockSize = entry->cbData;
        lphe->dwFlags = (entry->wFlags & 0x0001) ? 1 /* LF32_FIXED */ : 2 /* LF32_FREE */;
        lphe->dwLockCount = 0;
        lphe->dwResvd = 0;
        lphe->th32ProcessID = GetCurrentProcessId();
        lphe->th32HeapID = heap_id;
        return TRUE;
    }
    SetLastError( ERROR_NO_MORE_FILES );
    return FALSE;
}

BOOL WINAPI Heap32ListFirst( HANDLE hSnapshot, LPHEAPLIST32 lphl )
{
    return next_heap( hSnapshot, lphl, TRUE );
}

BOOL WINAPI Heap32ListNext( HANDLE hSnapshot, LPHEAPLIST32 lphl )
{
    return next_heap( hSnapshot, lphl, FALSE );
}

BOOL WINAPI Heap32First( LPHEAPENTRY32 lphe, DWORD pid, ULONG_PTR heap_id )
{
    if (pid && pid != GetCurrentProcessId())
    {
        SetLastError( ERROR_INVALID_PARAMETER );
        return FALSE;
    }
    return next_heap_entry( lphe, heap_id, TRUE );
}

BOOL WINAPI Heap32Next( LPHEAPENTRY32 lphe )
{
    return next_heap_entry( lphe, lphe->th32HeapID, FALSE );
}
"""


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def patch_source(path):
    text = read_text(path)
    if MARKER in text:
        print("toolhelp heap snapshot already present")
        return "already"
    changed = False

    # 1. snapshot struct: heap bookkeeping fields
    m = re.search(r"^([ \t]*)int[ \t]+module_offset;[ \t]*$", text, re.M)
    if not m:
        print("snapshot struct anchor not found, skip")
        return "skip"
    ind = m.group(1)
    extra = "".join("\n%sint         %s;" % (ind, f) for f in ("heap_count", "heap_pos", "heap_offset"))
    text = text[:m.end()] + extra + text[m.end():]
    changed = True

    # 2. helpers before CreateToolhelp32Snapshot
    idx = text.find("HANDLE WINAPI CreateToolhelp32Snapshot(")
    if idx < 0:
        print("CreateToolhelp32Snapshot not found, skip")
        return "skip"
    cstart = text.rfind("/****", 0, idx)
    if cstart < 0:
        cstart = idx
    text = text[:cstart] + HELPERS.replace("%(marker)s", MARKER) + "\n" + text[cstart:]

    # 3. extra local variables
    m = re.search(r"^([ \t]*)ULONG[ \t]+num_pcs,[ \t]*num_thd,[ \t]*num_mod;[^\n]*$", text, re.M)
    if not m:
        print("num_pcs anchor not found, skip")
        return "skip"
    text = text[:m.end()] + "\n%sULONG               num_heaps = 0;" % m.group(1) + text[m.end():]

    # 4. accept TH32CS_SNAPHEAPLIST in the flags mask
    m = re.search(r"^(.*if \(!\(flags & \(.*TH32CS_SNAPPROCESS.*\)\)\)[ \t]*)$", text, re.M)
    if m:
        line = m.group(1)
        newline = line.replace("TH32CS_SNAPPROCESS", "TH32CS_SNAPHEAPLIST|TH32CS_SNAPPROCESS", 1)
        text = text[:m.start()] + newline + text[m.end():]
    else:
        print("flags mask line not recognised (continuing)")

    # 5. drop the old fixme, size the section, fill it
    m = re.search(r"^[ \t]*if \(flags & TH32CS_SNAPHEAPLIST\)[ \t]*FIXME\([^\n]*\n", text, re.M)
    if not m:
        print("SNAPHEAPLIST fixme line not found, skip")
        return "skip"
    text = text[:m.start()] + text[m.end():]

    m = re.search(r"^([ \t]*if \(flags & TH32CS_SNAPTHREAD\)[ \t]*sect_size \+= num_thd \* sizeof\(THREADENTRY32\);)[ \t]*$", text, re.M)
    if not m:
        print("sect_size anchor not found, skip")
        return "skip"
    ind = re.match(r"[ \t]*", m.group(1)).group(0)
    text = text[:m.end()] + "\n%sif (flags & TH32CS_SNAPHEAPLIST)  sect_size += num_heaps * sizeof(HEAPLIST32);" % ind + text[m.end():]

    m = re.search(r"^([ \t]*)fill_thread\( snap, &offset, spi, num_thd \);[ \t]*$", text, re.M)
    if not m:
        print("fill_thread anchor not found, skip")
        return "skip"
    text = text[:m.end()] + "\n%sif (flags & TH32CS_SNAPHEAPLIST) fill_heap( snap, &offset, num_heaps );" % m.group(1) + text[m.end():]

    m = re.search(r"^([ \t]*)TRACE\(\"%lx,%lx\\n\", flags, process \);[ \t]*$", text, re.M)
    if m:
        ind = m.group(1)
        text = text[:m.start()] + ind + "if (flags & TH32CS_SNAPHEAPLIST) num_heaps = toolhelp_heap_count( process );\n" + text[m.start():]

    # 6. real Heap32* implementations
    idx = text.find("BOOL WINAPI Heap32ListFirst(")
    if idx < 0:
        print("Heap32ListFirst not found, skip")
        return "skip"
    body_start = text.find("{", idx)
    body_end = text.find("\n}", body_start) + 2
    text = text[:idx] + HEAP32.strip() + text[body_end:]
    changed = True

    write_text(path, text)
    print("toolhelp heap snapshot injected into %s" % path)
    return "injected" if changed else "skip"


def patch_spec(path):
    text = read_text(path)
    if "Heap32First(" in text:
        print("kernel32.spec already updated")
        return
    pairs = [
        (r"^@ stub Heap32First[ \t]*$", "@ stdcall Heap32First(ptr long long)"),
        (r"^@ stub Heap32ListNext[ \t]*$", "@ stdcall Heap32ListNext(long ptr)"),
        (r"^@ stub Heap32Next[ \t]*$", "@ stdcall Heap32Next(ptr)"),
    ]
    for pat, rep in pairs:
        m = re.search(pat, text, re.M)
        if not m:
            print("spec: %r not found (continuing)" % pat)
            continue
        text = text[:m.start()] + rep + text[m.end():]
    m = re.search(r"^@ stdcall Heap32ListFirst\([^)]*\)[ \t]*$", text, re.M)
    if m:
        text = text[:m.start()] + "@ stdcall Heap32ListFirst(long ptr)" + text[m.end():]
    write_text(path, text)
    print("kernel32.spec updated")


def main():
    if len(sys.argv) < 2:
        print("usage: inject_toolhelp_heap_snapshot.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    for rel in CANDIDATES:
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            continue
        status = patch_source(path)
        if status == "injected":
            spec = os.path.join(root, "dlls", "kernel32", "kernel32.spec")
            if os.path.isfile(spec):
                patch_spec(spec)
        print(status)
        return 0
    print("toolhelp.c not found, skip")
    print("skip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
