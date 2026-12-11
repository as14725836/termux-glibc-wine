#!/usr/bin/env python3
"""Inject the DDraw Zink/Turnip -> GDI frontbuffer playback fix.

Net effect of as14725836/wine commits dab1f5a, 8017270, 1e6ba58:
  * wined3d adapter gains broken_swapchain_present, set from GL_RENDERER on
    Zink / Turnip, exposed via wined3d_adapter_is_broken_present().
  * DDraw frontbuffer update consults that flag (plus FORCE_GDI env overrides)
    and jumps to the GDI path instead of the broken swapchain present path.

All edit sites are all-or-nothing (cross-DLL export): a partial application
would not build. The script validates every site (already-applied or a unique
anchor) before writing any file. Idempotent. Leaves no backup files.

Usage: inject_ddraw_zink_gdi.py <wine-source-dir>
Final line: injected | already | skip | failed
"""

import os
import sys

MARK = "wined3d_adapter_is_broken_present"

# (relpath, name, markers meaning already, anchor, code, where)
# where="after"  -> insert code right after the anchor line
# where="before" -> insert code right before the anchor line
SITES = [
    ("dlls/wined3d/wined3d_private.h", "adapter field",
     ("broken_swapchain_present",),
     "    SIZE_T output_count, outputs_size;\n",
     "    BOOL broken_swapchain_present; /* Zink/Turnip: present succeeds but never reaches the X window. */\n",
     "after"),

    ("include/wine/wined3d.h", "public decl",
     (MARK,),
     "HRESULT __cdecl wined3d_adapter_get_identifier(const struct wined3d_adapter *adapter,\n",
     "BOOL __cdecl wined3d_adapter_is_broken_present(const struct wined3d_adapter *adapter);\n",
     "before"),

    ("dlls/wined3d/wined3d.spec", "spec export",
     (MARK,),
     "@ cdecl wined3d_get_adapter_count(ptr)\n",
     "@ cdecl wined3d_adapter_is_broken_present(ptr)\n",
     "after"),

    ("dlls/wined3d/directx.c", "accessor impl",
     (MARK,),
     "struct wined3d_output * CDECL wined3d_adapter_get_output(const struct wined3d_adapter *adapter,\n",
     "BOOL CDECL wined3d_adapter_is_broken_present(const struct wined3d_adapter *adapter)\n"
     "{\n"
     '    TRACE("adapter %p, broken %d.\\n", adapter, adapter->broken_swapchain_present);\n'
     "    return adapter->broken_swapchain_present;\n"
     "}\n\n",
     "before"),

    ("dlls/wined3d/adapter_gl.c", "renderer detection",
     ("broken_swapchain_present",),
     "    gl_vendor_str = (const char *)gl_info->gl_ops.gl.p_glGetString(GL_VENDOR);\n",
     "    /* Zink (Mesa OpenGL-over-Vulkan), notably with Turnip on Android, silently\n"
     "     * drops presents: the call succeeds but nothing reaches the X window.\n"
     "     * Detect from GL_RENDERER so DDraw can pick the GDI frontbuffer path. */\n"
     "    if (strstr(gl_renderer_str, \"zink\") || strstr(gl_renderer_str, \"Zink\")\n"
     "            || strstr(gl_renderer_str, \"turnip\") || strstr(gl_renderer_str, \"TURNIP\"))\n"
     "    {\n"
     "        adapter->broken_swapchain_present = TRUE;\n"
     '        WARN("Detected broken swapchain present renderer (%s); DDraw uses GDI frontbuffer path.\\n",\n'
     "                debugstr_a(gl_renderer_str));\n"
     "    }\n\n",
     "before"),

    ("dlls/ddraw/surface.c", "force-gdi check",
     ("WINED3D_DDRAW_FORCE_GDI",),
     "    if (ddraw->swapchain_window && (!(ddraw->cooperative_level & DDSCL_EXCLUSIVE)\n",
     "    /* Zink/Turnip (Android) silently drops presents; auto-detect via wined3d\n"
     "     * and use the GDI frontbuffer path there. WINED3D_DDRAW_FORCE_GDI forces\n"
     "     * it, WINED3D_DDRAW_FORCE_GDI_DISABLE disables it. */\n"
     "    if (getenv(\"WINED3D_DDRAW_FORCE_GDI\")\n"
     "            || (!getenv(\"WINED3D_DDRAW_FORCE_GDI_DISABLE\")\n"
     "                && wined3d_adapter_is_broken_present(ddraw->wined3d_adapter)))\n"
     "        goto gdi_path;\n",
     "before"),

     ("dlls/ddraw/surface.c", "gdi_path label",
      ("gdi_path:",),
      ['    TRACE("frontbuffer path=gdi surface %p caps %#lx coop %#lx swapchain_window %p foreground %p gdi_front %d rect %s read %d swap_interval %u.\\n",\n',
       "    wined3d_texture = ddraw_surface_get_default_texture(surface, read ? (rect ? DDRAW_SURFACE_RW : DDRAW_SURFACE_WRITE)\n"],
      "gdi_path:\n",
      "before"),
]


def read_text(path):
    with open(path, "r", encoding="utf-8", errors="surrogateescape") as fh:
        return fh.read()


def write_text(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(text)


def main():
    if len(sys.argv) < 2:
        print("failed")
        return 1
    root = sys.argv[1]

    order, groups = [], {}
    for rel, name, markers, anchor, code, where in SITES:
        if rel not in groups:
            groups[rel] = []
            order.append(rel)
        groups[rel].append((name, markers, anchor, code, where))

    texts = {}
    for rel in order:
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            print("skip: missing %s" % rel)
            print("skip")
            return 0
        try:
            texts[rel] = read_text(path)
        except OSError as exc:
            print("failed: cannot read %s: %s" % (rel, exc))
            print("failed")
            return 1

    any_injected = False
    for rel in order:
        for name, markers, anchor, code, where in groups[rel]:
            text = texts[rel]
            if any(m in text for m in markers):
                print("already: %s (%s)" % (rel, name))
                continue
            # anchor may be a single string or a list of fallback candidates.
            candidates = anchor if isinstance(anchor, list) else [anchor]
            chosen = None
            for cand in candidates:
                if text.count(cand) == 1:
                    chosen = cand
                    break
            if chosen is None:
                counts = ",".join(str(text.count(c)) for c in candidates)
                print("skip: %s (%s) anchor counts=[%s] (expected one ==1)" % (rel, name, counts))
                print("skip")
                return 0
            replacement = (chosen + code) if where == "after" else (code + chosen)
            texts[rel] = text.replace(chosen, replacement, 1)
            any_injected = True
            print("injected(plan): %s (%s)" % (rel, name))

    for rel in order:
        try:
            write_text(os.path.join(root, rel), texts[rel])
        except OSError as exc:
            print("failed: cannot write %s: %s" % (rel, exc))
            print("failed")
            return 1

    print("injected" if any_injected else "already")
    return 0


if __name__ == "__main__":
    sys.exit(main())