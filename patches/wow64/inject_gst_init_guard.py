#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""winegstreamer: GStreamer 初始化加固 + 崩溃定位打点

背景
----
ARM64EC WoW64 (wine.yml) 上 wmvcore -> winegstreamer 的
`unix_wg_init_gstreamer` 返回 STATUS_ACCESS_VIOLATION(0xC0000005)：

    trace:seh:handle_syscall_fault code=c0000005 flags=0 addr=(nil) pc=0x7da7481338
    trace:seh:handle_syscall_fault   x8=0000007da74812f0 ...
    err:quartz:init_gstreamer_proc unix_wg_init_gstreamer FAILED rc=0xc0000005

即在 wg_init_gstreamer() 内部（Unix 侧 aarch64）解引用了空指针。
宿主 GStreamer 库/插件是齐的（1.29.x），所以不是缺库。

本补丁做两件事：

  1) 加固（可能就是修复本身）：
     GStreamer 的 registry 路径来自 glib 的 user cache dir（XDG_CACHE_HOME
     或 $HOME/.cache）。如果这两个环境变量在 Wine 进程里为空/不可写，
     gst_init_check() 里拼 registry 路径就会出现 NULL 参与运算，
     表现为 addr=(nil) 的空指针访问。
     这里在 gst_init_check() 之前：挑一个可写目录，必要时
     setenv("XDG_CACHE_HOME") 与 setenv("GST_REGISTRY_1_0")（后者已由
     Wine 的 WINE_GST_REGISTRY_DIR 机制支持，语义一致）。

  2) 定位：
     打印每一步进度（segtrap / gst_init_check）、dl_iterate_phdr 全量
     映射表、以及 gst 关键符号的绝对地址与所在 .so+偏移。
     这样即使仍然崩溃，下一次日志可直接把 pc 映射到「哪个 .so 的哪个符号」。

用法: inject_gst_init_guard.py <wine-source-dir>
"""
import io
import os
import sys

DIR = "dlls/winegstreamer"
MARK = "winegstreamer-diag:"
FILE_UNIXLIB = os.path.join(DIR, "unixlib.c")

INCLUDES = (
    "#include <dlfcn.h>",
    "#include <errno.h>",
    "#include <link.h>",
    "#include <limits.h>",
    "#include <stdlib.h>",
    "#include <string.h>",
    "#include <sys/stat.h>",
    "#include <unistd.h>",
)
# 头文件插入锚点：按优先级尝试，全部缺失才报错
INCLUDE_ANCHORS = (
    "#include <dlfcn.h>",
    "#include <stdio.h>",
    "#include \"config.h\"",
    "#include <gst/gst.h>",
)

HELPERS = r'''
/* ---- termux winegstreamer gst init guard / diag ---- */
NTSTATUS wg_init_gstreamer(void *arg);
#if defined(__x86_64__)
#define WG_DIAG_ARCH "x86_64"
#elif defined(__i386__)
#define WG_DIAG_ARCH "i386"
#elif defined(__aarch64__)
#define WG_DIAG_ARCH "aarch64"
#else
#define WG_DIAG_ARCH "unknown"
#endif

static int wg_diag_phdr_cb(struct dl_phdr_info *info, size_t size, void *data)
{
    unsigned long base = (unsigned long)info->dlpi_addr, end = base;
    int i;

    (void)size;
    (void)data;
    for (i = 0; i < info->dlpi_phnum; i++)
    {
        unsigned long segend = base + (unsigned long)info->dlpi_phdr[i].p_vaddr + (unsigned long)info->dlpi_phdr[i].p_memsz;
        if (segend > end) end = segend;
    }
    fprintf(stderr, "winegstreamer-diag: map %016lx-%016lx %s\n", base, end,
            info->dlpi_name && info->dlpi_name[0] ? info->dlpi_name : "(main)");
    return 0;
}

static void wg_diag_sym(const char *name, void *addr)
{
    Dl_info di;

    if (dladdr(addr, &di) && di.dli_fbase)
        fprintf(stderr, "winegstreamer-diag: sym %s = %p base = %p offset = %#lx file = %s\n",
                name, addr, di.dli_fbase,
                (unsigned long)((char *)addr - (char *)di.dli_fbase),
                di.dli_fname ? di.dli_fname : "?");
    else
        fprintf(stderr, "winegstreamer-diag: sym %s = %p (dladdr failed)\n", name, addr);
    fflush(stderr);
}

static int wg_diag_writable(const char *path)
{
    return path && *path && !access(path, W_OK);
}

/* GStreamer registry / cache 目录可用性守卫。返回选定的 cache 基准目录。 */
static const char *wg_diag_guard_env(void)
{
    const char *home = getenv("HOME");
    const char *cache = getenv("XDG_CACHE_HOME");
    const char *reg = getenv("GST_REGISTRY_1_0");
    const char *base;
    char path[PATH_MAX];
    size_t len;

    if (!wg_diag_writable(cache))
    {
        if (wg_diag_writable(home) && strlen(home) + 8 < sizeof(path))
        {
            snprintf(path, sizeof(path), "%s/.cache", home);
            mkdir(path, 0700);
            if (wg_diag_writable(path))
            {
                setenv("XDG_CACHE_HOME", path, 1);
                fprintf(stderr, "winegstreamer-diag: XDG_CACHE_HOME -> %s\n", path);
            }
        }
        else if (!wg_diag_writable("/tmp"))
        {
            fprintf(stderr, "winegstreamer-diag: WARN: HOME/XDG_CACHE_HOME/tmp 均不可写\n");
        }
        else
        {
            setenv("XDG_CACHE_HOME", "/tmp", 1);
            fprintf(stderr, "winegstreamer-diag: XDG_CACHE_HOME -> /tmp\n");
        }
    }
    fflush(stderr);

    base = getenv("XDG_CACHE_HOME");
    if (!wg_diag_writable(base)) base = "/tmp";

    if (!reg || !*reg)
    {
        len = strlen(base);
        if (len + 96 < sizeof(path))
        {
            snprintf(path, sizeof(path), "%s/gstreamer-1.0-wine", base);
            if (mkdir(path, 0700) && errno != EEXIST)
                fprintf(stderr, "winegstreamer-diag: WARN: mkdir %s failed errno=%d\n", path, errno);
            snprintf(path, sizeof(path), "%s/gstreamer-1.0-wine/registry.%s.bin", base, WG_DIAG_ARCH);
            setenv("GST_REGISTRY_1_0", path, 1);
            fprintf(stderr, "winegstreamer-diag: GST_REGISTRY_1_0 -> %s\n", path);
            fflush(stderr);
        }
    }
    else fprintf(stderr, "winegstreamer-diag: GST_REGISTRY_1_0 (caller) = %s\n", reg);
    fflush(stderr);
    return base;
}

static void wg_diag_init(void)
{
    static int done;

    if (done) return;
    done = 1;
    fprintf(stderr, "winegstreamer-diag: ==== wg_init_gstreamer enter ====\n");
    fprintf(stderr, "winegstreamer-diag: env HOME=%s XDG_CACHE_HOME=%s GST_DEBUG=%s build-gst=%d.%d.%d\n",
            getenv("HOME") ? getenv("HOME") : "(null)",
            getenv("XDG_CACHE_HOME") ? getenv("XDG_CACHE_HOME") : "(null)",
            getenv("GST_DEBUG") ? getenv("GST_DEBUG") : "(null)",
            GST_VERSION_MAJOR, GST_VERSION_MINOR, GST_VERSION_MICRO);
    fflush(stderr);
    wg_diag_guard_env();
    dl_iterate_phdr(wg_diag_phdr_cb, NULL);
    wg_diag_sym("gst_version_string", (void *)gst_version_string);
    wg_diag_sym("gst_segtrap_set_enabled", (void *)gst_segtrap_set_enabled);
    wg_diag_sym("gst_init_check", (void *)gst_init_check);
    wg_diag_sym("wine_entry_wg_init", (void *)wg_init_gstreamer);
}
/* ---- end termux winegstreamer gst init guard / diag ---- */
'''


def rd(path):
    return io.open(path, encoding="utf-8", errors="surrogateescape").read()


def wr(path, s):
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(s)


def inject(root):
    path = os.path.join(root, FILE_UNIXLIB)
    if not os.path.isfile(path):
        print("[gst-init-guard] SKIP: %s missing" % FILE_UNIXLIB)
        return 0

    src = rd(path)
    if MARK in src:
        print("[gst-init-guard] SKIP: already present")
        return 0

    # ---- 0) 头文件（缺的补到第一个可用锚点之后） ----
    inc_anchor = next((a for a in INCLUDE_ANCHORS if a in src), None)
    if inc_anchor is None:
        print("[gst-init-guard] ERROR: no include anchor found in %s" % FILE_UNIXLIB)
        return 1
    missing = [i for i in INCLUDES if i not in src]
    if missing:
        src = src.replace(inc_anchor, inc_anchor + "\n" + "\n".join(missing), 1)
        print("[gst-init-guard] includes added after %r: %s" % (inc_anchor, ", ".join(missing)))

    # ---- 1) 在 wg_init_gstreamer 之前插入 helper ----
    anchor_fn = "NTSTATUS wg_init_gstreamer(void *arg)"
    if anchor_fn not in src:
        anchor_fn = "NTSTATUS wg_init_gstreamer( void *args )"
    if anchor_fn not in src:
        print("[gst-init-guard] SKIP: wg_init_gstreamer anchor not found")
        return 0
    src = src.replace(anchor_fn, HELPERS.strip("\n") + "\n\n" + anchor_fn, 1)

    # ---- 2) 函数体内：入口打点（放在声明之后，避免 C89 声明顺序问题） ----
    body_anchor = "    DWORD_PTR process_mask;\n"
    if body_anchor in src:
        src = src.replace(body_anchor, body_anchor + "    wg_diag_init();\n", 1)
    else:
        print("[gst-init-guard] WARN: body anchor (DWORD_PTR process_mask;) missing, try segtrap fallback")

    # ---- 3) segtrap 前后打点 ----
    segtrap = "    gst_segtrap_set_enabled(false);\n"
    if segtrap in src:
        entry = "" if "    wg_diag_init();\n" in src else "    wg_diag_init();\n"
        src = src.replace(
            segtrap,
            entry
            + '    fprintf(stderr, "winegstreamer-diag: step segtrap_set_enabled\\n"); fflush(stderr);\n'
            + segtrap
            + '    fprintf(stderr, "winegstreamer-diag: step segtrap_set_enabled ok\\n"); fflush(stderr);\n',
            1,
        )
    else:
        print("[gst-init-guard] WARN: anchor gst_segtrap_set_enabled(false) missing")

    # ---- 4) gst_init_check 前打点 ----
    init_call = "    if (!gst_init_check(&argc, &argv, &err))\n"
    if init_call in src:
        src = src.replace(
            init_call,
            '    fprintf(stderr, "winegstreamer-diag: step gst_init_check argc=%d argv0=%s\\n", argc, argv[0]); fflush(stderr);\n'
            + init_call,
            1,
        )
    else:
        print("[gst-init-guard] WARN: anchor gst_init_check missing")

    wr(path, src)
    print("[gst-init-guard] OK: guard + diag injected")
    return 0


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: %s <wine-source-dir>" % sys.argv[0])
    return inject(sys.argv[1].rstrip("/"))


if __name__ == "__main__":
    sys.exit(main())
