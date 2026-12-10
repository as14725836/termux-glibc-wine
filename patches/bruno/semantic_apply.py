#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bruno semantic patch engine.

Applies the 47 brunodev85 commits to arbitrary Wine trees by locating each
unified-diff hunk via fuzzy context matching (instead of git's strict
line-number/fuzz matching).  Handles line-number drift, small upstream
rewrites, and is idempotent.

Usage:
  semantic_apply.py scan  <src-dir> <patch-file...>     # report, no write
  semantic_apply.py apply <src-dir> <patch-file...>     # write changes
  semantic_apply.py emit  <src-dir> <out.patch> <patch-file...>
                                                       # write + emit unified diff

Prints one JSON line to stdout with per-commit results:
  {"commit":"...", "total":N, "applied":N, "already":N, "skip":N, "failed":N}
Exit code is always 0 (never blocks the build); failures are only warnings.
"""
import sys, os, re, json, difflib
SIM_MIN = 0.62       # min per-line similarity to accept a fuzzy match
CTX_MIN = 2          # min number of old-side context lines to attempt fuzzy match

# Commits deliberately not injected: esync is already built into upstream
# Wine/Proton; injecting it on modern trees would be both redundant and unsafe.
SKIP_COMMITS = ('00_',)

# SEMANTIC_RULES: multi-version stable one-line fixes applied after diff hunks.
# Rule tuple: (path_regex, line_regex, replacement_lines, guard_substring).
# Insert a `return FALSE` at the very top of install_addon() to disable the
# mono/gecko download prompt shown during prefix initialization. Matches all
# branches (vanilla/staging/ge/tkg/p90).
SEMANTIC_RULES = [
    (
        r'dlls/appwiz\.cpl/addons\.c$',
        r'^BOOL install_addon\(addon_t addon_type\)$',
        'BOOL install_addon(addon_t addon_type)\n{\n'
        '    /* winlator-cn: skip mono/gecko download prompt on prefix init */\n'
        '    return FALSE;',
        'winlator-cn: skip mono/gecko',
    ),
]


# ---------- diff parsing ----------
def parse_diff(text):
    """Return list of (path, [(old_start, old_lines, new_lines), ...])."""
    lines = text.split('\n')
    files = []
    cur_path = None
    cur_hunks = []
    i = 0
    hunk_re = re.compile(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')
    while i < len(lines):
        ln = lines[i]
        if ln.startswith('diff --git '):
            m = re.match(r'diff --git a/(.+?) b/(.+)', ln)
            if m:
                if cur_path is not None:
                    files.append((cur_path, cur_hunks))
                cur_path = m.group(2)
                cur_hunks = []
            i += 1
            continue
        m = hunk_re.match(ln)
        if m and cur_path is not None:
            old_start = int(m.group(1))
            old_cnt = int(m.group(2) if m.group(2) is not None else '1')
            new_cnt = int(m.group(4) if m.group(4) is not None else '1')
            old = []; new = []; removed = []
            i += 1
            oc = nc = 0
            while i < len(lines) and (oc < old_cnt or nc < new_cnt):
                l = lines[i]
                if l.startswith('\\ No newline'):
                    i += 1; continue
                if l.startswith(' '):
                    old.append(l[1:]); new.append(l[1:]); oc += 1; nc += 1
                elif l.startswith('-'):
                    old.append(l[1:]); removed.append(l[1:]); oc += 1
                elif l.startswith('+'):
                    new.append(l[1:]); nc += 1
                elif l == '' and (oc < old_cnt or nc < new_cnt):
                    old.append(''); new.append(''); oc += 1; nc += 1
                else:
                    break
                i += 1
            cur_hunks.append((old_start, old, new, removed))
            continue
        i += 1
    if cur_path is not None:
        files.append((cur_path, cur_hunks))
    return files

# ---------- matching ----------
def sim(a, b):
    if a == b:
        return 1.0
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()

def score_window(cur, pos, old):
    """Average similarity of old[k] vs cur[pos+k]; return avg."""
    if pos < 0 or pos + len(old) > len(cur):
        return 0.0
    ss = []
    for k in range(len(old)):
        a, b = old[k], cur[pos+k]
        if not a.strip() and not b.strip():
            ss.append(1.0)
        elif not a.strip() or not b.strip():
            ss.append(0.35)
        else:
            ss.append(sim(a, b))
    return sum(ss)/len(ss)

def find_location(cur, old_full, old_start_hint, removed=None):
    """Locate a hunk. `old_full` = old side incl context, `removed` = only '-' lines.
    Deleted/added-only hunks (no removed lines) anchor at the first context line.
    """
    old = old_full
    if not old:
        return None, 0.0
    n = len(old)
    maxpos = len(cur) - n
    if maxpos < 0:
        return None, 0.0
    hint = old_start_hint - 1
    removed = removed if removed is not None else [l for l in old if l.strip()]
    # Locate by the longest removed line (most distinctive anchor)
    cand = set()
    anchors = sorted([l.strip() for l in removed if len(l.strip()) >= 4], key=len, reverse=True)[:3]
    for astrip in anchors:
        for p in range(0, len(cur)):
            if astrip and astrip in cur[p]:
                q = p - old.index(next(l for l in old if l.strip() == astrip)) if any(l.strip()==astrip for l in old) else p
                if 0 <= q <= maxpos:
                    cand.add(q)
    for q in range(max(0,hint-60), min(maxpos,hint+60)+1):
        cand.add(q)
    # exact full-window match first
    exact = [q for q in cand if all(cur[q+k]==old[k] for k in range(n))]
    if exact:
        return min(exact, key=lambda p: abs(p-hint)), 1.0
    # prefer a window whose first non-blank removed line aligns exactly
    if removed:
        first_rm = next(((i,r) for i,r in enumerate(removed) if r.strip()), None)
        if first_rm:
            off, first_rm_line = first_rm
            fs = first_rm_line.strip()
            aligned = [q for q in cand if q+off < len(cur) and fs in cur[q+off]]
            if aligned and not exact:
                best_aligned = max(aligned, key=lambda q: score_window(cur,q,old)-0.00002*abs(q-hint))
                if score_window(cur,best_aligned,old) >= 0.28:
                    return best_aligned, 0.75
    # score using removed-line match ratio (dominant) + context similarity (secondary)
    best = (None, 0.0)
    rm_lines = set(removed) if removed else set()
    for pos in cand:
        window = cur[pos:pos+n]
        # how many removed lines are found in window
        rm_hits = 0
        for rl in removed:
            rs = rl.strip()
            if not rs: rm_hits += 1; continue
            if any(rs in wl for wl in window): rm_hits += 1
        rm_ratio = rm_hits / max(1,len(removed)) if removed else 1.0
        ctx_sims = []
        for k,(a,b) in enumerate(zip(old, window)):
            if removed and a in rm_lines:
                continue  # removed line, already counted
            if not a.strip() and not b.strip(): ctx_sims.append(1.0)
            elif not a.strip() or not b.strip(): ctx_sims.append(0.4)
            else: ctx_sims.append(sim(a,b))
        ctx_avg = sum(ctx_sims)/len(ctx_sims) if ctx_sims else 0.5
        s = (0.65*rm_ratio + 0.35*ctx_avg) if removed else ctx_avg
        s -= 0.00002*abs(pos-hint)
        if s > best[1]:
            best = (pos, s)
    return best if best[0] is not None and best[1] >= 0.38 else (None, 0.0)

# ---------- application ----------
def apply_hunks(cur, hunks):
    """Apply hunks to cur (list of lines w/o newline). Return (new_lines, counts)."""
    lines = list(cur)
    counts = dict(applied=0, already=0, skip=0, failed=0)
    # process in reverse document order so positions stay valid
    ordered = sorted(enumerate(hunks), key=lambda x: x[1][0], reverse=True)
    for _idx, hunk in ordered:
        hint, old, new = hunk[0], hunk[1], hunk[2]
        removed = hunk[3] if len(hunk) > 3 else None
        if not old and not new:
            counts['skip'] += 1; continue
        # idempotence: if new-side already present exactly, treat as already
        if new and any(all(lines[p+k]==new[k] for k in range(len(new)))
                       for p in range(0, max(0,len(lines)-len(new)+1))):
            counts['already'] += 1; continue
        pos, q = find_location(lines, old, hint, removed)
        if pos is None:
            counts['failed'] += 1; continue
        lines[pos:pos+len(old)] = new
        counts['applied'] += 1
    return lines, counts

def read_lines(path):
    with open(path, 'r', encoding='utf-8', errors='surrogateescape') as f:
        return f.read().split('\n')

def write_lines(path, lines):
    with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write('\n'.join(lines))

def apply_semantic_rules(root, mem):
    """Apply single-line semantic fixes that hunk matching cannot handle.
    Returns list of applied rule descriptions."""
    applied = []
    for path_re, old_re, new_t, guard in SEMANTIC_RULES:
        for path in list(mem.keys()):
            if not re.search(path_re, path):
                continue
            lines = mem[path]
            joined = '\n'.join(lines)
            if guard in joined:
                continue
            rx = re.compile(old_re)
            for i, line in enumerate(lines):
                m = rx.match(line)
                if not m:
                    continue
                indent = m.group(1) if m.groups() else ''
                repl = new_t.replace('\\1', indent)
                new_lines = repl.split('\n')
                end = i + 1
                # If the replacement reproduces the original next line (e.g. the opening
                # brace of a function), consume that original line to avoid dupes.
                if (end < len(lines) and lines[end].strip() == '{'
                        and any(nl.strip() == '{' for nl in new_lines)):
                    end += 1
                mem[path] = lines[:i] + new_lines + lines[end:]
                applied.append(path + ': ' + guard)
                break
    return applied

def main():
    if len(sys.argv) < 4:
        print(json.dumps({'error':'usage'}))
        return 0
    mode, root, out = sys.argv[1], sys.argv[2], sys.argv[3]
    patches = sys.argv[4:]
    report = []
    before = {}
    if mode in ('apply', 'emit'):
        for p in patches:
            text = open(p, encoding='utf-8', errors='surrogateescape').read()
            for path, hunks in parse_diff(text):
                full = os.path.join(root, path)
                if path not in before and os.path.isfile(full):
                    before[path] = read_lines(full)
    # in-memory view of file contents as patches are applied in sequence
    mem = {}
    for p in patches:
        if os.path.basename(p).startswith(SKIP_COMMITS):
            report.append(dict(commit=os.path.basename(p), total=0, applied=0, already=0, skip=1, failed=0, files=[], note='skipped: upstream-provided'))
            continue
        c = dict(commit=os.path.basename(p), total=0, applied=0, already=0, skip=0, failed=0, files=[])
        text = open(p, encoding='utf-8', errors='surrogateescape').read()
        for path, hunks in parse_diff(text):
            # skip build artifacts / generated files that must not be injected
            if path == 'configure' or path.endswith('~') or 'autom4te.cache' in path or path in ('configure.ac',):
                continue
            full = os.path.join(root, path)
            if path in mem:
                cur = list(mem[path])
            elif os.path.isfile(full):
                cur = read_lines(full)
            else:
                c['total'] += len(hunks); c['skip'] += len(hunks); continue
            new, cnt = apply_hunks(cur, hunks)
            mem[path] = new
            for k in ('applied','already','skip','failed'):
                c[k] += cnt[k]
            c['total'] += len(hunks)
            if cnt['applied'] or cnt['failed']:
                c['files'].append({'path':path, **cnt})
        report.append(c)
    # load semantic-rule target files that have not been touched by any patch
    for path_re, _old_re, _new_t, _guard in SEMANTIC_RULES:
        for dirpath, _dirs, files in os.walk(root):
            for fn in files:
                rel = os.path.relpath(os.path.join(dirpath, fn), root)
                if re.search(path_re, rel) and rel not in mem:
                    mem[rel] = read_lines(os.path.join(root, rel))
    sem_applied = apply_semantic_rules(root, mem)
    # in apply/emit mode, flush all accumulated in-memory changes to disk
    if mode in ('apply', 'emit'):
        for path, lines in mem.items():
            full = os.path.join(root, path)
            write_lines(full, lines)
    if mode == 'emit':
        # emit unified diff of all changes made
        import subprocess
        r = subprocess.run(['git','-C',root,'diff','--binary'],capture_output=True)
        open(out,'wb').write(r.stdout)
    print(json.dumps({'mode':mode,'semantic_rules':sem_applied,'results':report}, ensure_ascii=False))
    return 0

if __name__ == '__main__':
    sys.exit(main())
