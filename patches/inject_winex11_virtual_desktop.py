#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Apply the winex11 virtual desktop fixes to any Proton/Wine source tree.

Ported from as14725836/wine:

1. 7cc6cb88 "winex11: restore decorated virtual desktop window"
   - --proton follows DWProton ffbff07c on trees with primary monitor support.
     Other layouts keep the virtual desktop windowed.
   - the desktop window asks the window manager for maximize/resize functions
     and for the matching decorations.
   - the desktop window keeps a neutral WM_CLASS instead of the Steam Proton
     class, which some WMs use to force game windows borderless.

2. 245b18a "winex11: keep pointer grabs inside the virtual desktop"
   - grab_clipping_window() does not grab when the clip rectangle covers the
     whole desktop: the active grab would swallow pointer and touch events for
     everything outside the Wine window.
   - X11DRV_SetCapture() never grabs the desktop window itself and always calls
     XUngrabPointer() on release, so a leaked grab cannot freeze the screen.
   - destroy_whole_window() drops a grab held by a window destroyed in the
     middle of a move/resize loop.
   - WINE_X11_RAW_TOUCH=0 disables the desktop thread raw touch selection.

Both the Proton 9 layout (X11DRV_init_desktop(win), no xinput2_rawinput) and the
Proton 10/11 layout are supported.  The script is anchor based and idempotent:
Proton builds upgrade earlier geometry-only desktop patches in place.
"""
import argparse
import io
import os
import re
import sys

MARK = "termux_winex11_vd"

FULLSCREEN_NEW = """BOOL is_desktop_fullscreen(void)
{
    /* termux_winex11_vd: compare against the host screen for native desktops. */
    Display *display = thread_display();
    Window root;
    int x, y, rx, ry;
    unsigned int width, height, border, depth, root_width, root_height, root_border, root_depth;

    if (!display) return FALSE;
%s    if (!XGetGeometry( display, root_window, &root, &x, &y, &width, &height, &border, &depth ))
        return FALSE;
    if (!XGetGeometry( display, DefaultRootWindow( display ), &root, &rx, &ry,
                       &root_width, &root_height, &root_border, &root_depth ))
        return FALSE;

    return width == root_width && height == root_height;
}"""
PRIMARY_FULLSCREEN = """BOOL is_desktop_fullscreen(void)
{
    RECT primary_rect = NtUserGetPrimaryMonitorRect();
    return (primary_rect.right - primary_rect.left == host_primary_rect.right - host_primary_rect.left &&
            primary_rect.bottom - primary_rect.top == host_primary_rect.bottom - host_primary_rect.top);
}"""
MONITOR_DECL = """static RECT *host_monitor_rects;
static int host_monitor_rect_count;"""
MONITOR_INIT = r"""    if (host_monitor_rects) free( host_monitor_rects );
    if (!get_host_monitor_rects( &host_monitor_rects, &host_monitor_rect_count ))
        ERR("Failed to get host monitor rectangle.\n");"""
PRIMARY_DECL = "static RECT host_primary_rect;"
PRIMARY_INIT = "    host_primary_rect = get_host_primary_monitor_rect();"
WINDOWED = """BOOL is_desktop_fullscreen(void)
{
    /* termux_winex11_vd: fallback for trees without primary monitor support. */
    return FALSE;
}"""
MWM_RE = re.compile(
    r"mwm_hints\.functions[ \t]*=[ \t]*MWM_FUNC_MOVE \| MWM_FUNC_MINIMIZE \| MWM_FUNC_CLOSE;\n"
    r"[ \t]*if \(is_desktop_fullscreen\(\)\)\n"
    r"[ \t]*\{\n"
    r"[ \t]*mwm_hints\.decorations = 0;\n"
    r"[^\n]*\n"
    r"[ \t]*\}\n"
    r"[ \t]*else mwm_hints\.decorations = [^\n]*\n"
)

MWM_NEW = """mwm_hints.functions        = MWM_FUNC_MOVE | MWM_FUNC_MINIMIZE | MWM_FUNC_MAXIMIZE | MWM_FUNC_CLOSE;
        if (is_desktop_fullscreen())
        {
            mwm_hints.decorations = 0;
            mwm_hints.functions |= MWM_FUNC_RESIZE;  /* some WMs need this to make it fullscreen */
        }
        else
        {
            /* termux_winex11_vd: ask for the full decoration set so the virtual desktop keeps
             * its title bar and the minimize/maximize/close buttons under a real WM */
            mwm_hints.decorations = MWM_DECOR_TITLE | MWM_DECOR_BORDER | MWM_DECOR_MENU |
                                    MWM_DECOR_MINIMIZE | MWM_DECOR_MAXIMIZE | MWM_DECOR_RESIZEH;
            mwm_hints.functions |= MWM_FUNC_RESIZE;
        }
"""

RAW_RE = re.compile(
    r"(?P<ind>[ ]+)data->xinput2_rawinput = TRUE;\n"
    r"[ ]+x11drv_xinput2_enable\( data->display, DefaultRootWindow\( data->display \) \);\n"
)


def block_span(text, header):
    """Return (start, end) of the function starting at header, or None."""
    i = text.find(header)
    if i < 0:
        return None
    b = text.find("{", i)
    if b < 0:
        return None
    depth = 0
    for k in range(b, len(text)):
        c = text[k]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i, k + 1
    return None


def braces_ok(text):
    return text.count("{") == text.count("}") and text.count("(") == text.count(")")


def patch_desktop(text, proton=False, primary_available=False):
    """Upgrade earlier geometry-only patches, including prepatched Proton trees."""
    matches = list(re.finditer(r"(?m)^BOOL\s+is_desktop_fullscreen\s*\(\s*(?:void)?\s*\)\s*\{", text))
    if len(matches) != 1:
        return text, "no-match"
    match = matches[0]
    span = block_span(text[match.start():], match.group())
    if span is None:
        return text, "no-match"
    start, end = match.start(), match.start() + span[1]
    body = text[start:end]
    if not proton and (MARK in body or "host_primary_rect" in body):
        return text, "already"
    replacement = FULLSCREEN_NEW % ""
    if proton:
        replacement = WINDOWED
        if PRIMARY_DECL in text and PRIMARY_INIT.strip() in text:
            replacement = PRIMARY_FULLSCREEN
        elif primary_available and text.count(MONITOR_DECL) == text.count(MONITOR_INIT) == 1:
            # Only remove the array when all remaining uses belong to this function.
            candidate = text[:start] + PRIMARY_FULLSCREEN + text[end:]
            candidate = candidate.replace(MONITOR_DECL, PRIMARY_DECL).replace(MONITOR_INIT, PRIMARY_INIT)
            if not re.search(r"\bhost_monitor_rect(?:s|_count)\b", candidate):
                return candidate, "injected"
    if body == replacement:
        return text, "already"
    return text[:start] + replacement + text[end:], "injected"


def patch_mwm_hints(text):
    """Check the desktop branch only. Other windows can have identical flags."""
    span = block_span(text, "static void set_mwm_hints(")
    if not span:
        return text, "no-match"
    start, end = span
    func = text[start:end]
    desktop = block_span(func, "if (data->hwnd == NtUserGetDesktopWindow())")
    if not desktop:
        return text, "no-match"
    left, right = desktop
    body = func[left:right]
    # Accept existing copies even when a downstream tree reformatted the code.
    def compact(source):
        return re.sub(r"/\*.*?\*/|//[^\n]*|\s+", "", source, flags=re.S)

    if compact(MWM_NEW) in compact(body):
        return text, "already"
    new, count = MWM_RE.subn(lambda m: MWM_NEW, body, count=1)
    if not count:
        return text, "no-match"
    return text[:start + left] + new + text[start + right:], "injected"


def patch_class_hints(text):
    """7cc6cb88 part 3: neutral WM_CLASS for the desktop window."""
    if "steam_proton" not in text:
        # trees that keep the plain process_name WM_CLASS never hit the Proton WM
        # rules that force game windows borderless, nothing to do here
        return text, "skip"
    i = text.find("XAllocClassHint()")
    if i < 0:
        return text, "no-match"
    j = text.find("XSetClassHint( display, window, class_hints );", i)
    if j < 0:
        return text, "no-match"
    existing = block_span(text[i:j], "if (window == root_window)")
    if existing:
        branch = text[i:j][slice(*existing)]
        if '"wine"' in branch and '"Wine"' in branch:
            return text, "already"
    line_start = text.rfind("\n", 0, j) + 1
    prefix = text[line_start:j]
    indent = prefix[: len(prefix) - len(prefix.lstrip(" "))]
    block = (
        indent + "if (window == root_window)\n"
        + indent + "{\n"
        + indent + "    /* termux_winex11_vd: keep a neutral WM_CLASS for the virtual desktop window so\n"
        + indent + "     * WM rules for game windows (steam_proton) can't force it borderless */\n"
        + indent + '    class_hints->res_name = (char *)"wine";\n'
        + indent + '    class_hints->res_class = (char *)"Wine";\n'
        + indent + "}\n"
    )
    return text[:line_start] + block + text[line_start:], "injected"


def patch_set_capture(text):
    """245b18a part 2: never grab the desktop window, always release."""
    header = "void X11DRV_SetCapture("
    span = block_span(text, header)
    if span is None:
        return text, "no-match"
    start, end = span
    body = text[start:end]
    if "keep the pointer grab inside the virtual desktop" in body:
        return text, "already"
    if "refusing to grab the desktop window" in body:
        # the wine tree already carries the 245b18a hunk
        return text, "already"
    if "thread_data->grab_hwnd" not in body:
        # upstream layout releases through the 'previous' parameter; leave it alone
        return text, "no-match"

    a_old = "        if (data->whole_window)\n"
    a_new = "        if (data->whole_window && data->whole_window != root_window)\n"
    if a_old not in body:
        return text, "no-match"
    body = body.replace(a_old, a_new, 1)

    b_old = "            thread_data->grab_hwnd = data->hwnd;\n        }\n"
    b_new = (
        "            thread_data->grab_hwnd = data->hwnd;\n"
        "        }\n"
        "        else if (data->whole_window)\n"
        "        {\n"
        "            /* termux_winex11_vd: keep the pointer grab inside the virtual desktop.  The\n"
        "             * desktop window covers the whole X screen, an active grab on it would swallow\n"
        "             * every pointer and touch event outside the Wine window. */\n"
        '            WARN( "refusing to grab the desktop window %p\\n", data->hwnd );\n'
        "            thread_data->grab_hwnd = NULL;\n"
        "        }\n"
    )
    if b_old not in body:
        return text, "no-match"
    body = body.replace(b_old, b_new, 1)

    c_old = "        if (!(data = get_win_data( thread_data->grab_hwnd ))) return;\n"
    c_new = (
        "        /* termux_winex11_vd: always release, a leaked active grab keeps delivering every\n"
        "         * pointer and touch event to Wine and leaves the rest of the screen dead */\n"
        "        if (!thread_data->grab_hwnd)\n"
        "        {\n"
        "            if (thread_display())\n"
        "            {\n"
        "                XUngrabPointer( thread_display(), CurrentTime );\n"
        "                XFlush( thread_display() );\n"
        "            }\n"
        "            return;\n"
        "        }\n"
        "        if (!(data = get_win_data( thread_data->grab_hwnd )))\n"
        "        {\n"
        "            if (thread_display()) XUngrabPointer( thread_display(), CurrentTime );\n"
        "            thread_data->grab_hwnd = NULL;\n"
        "            return;\n"
        "        }\n"
    )
    if c_old not in body:
        return text, "no-match"
    body = body.replace(c_old, c_new, 1)

    out = text[:start] + body + text[end:]
    if not braces_ok(out):
        return text, "no-match"
    return out, "injected"


def patch_destroy_window(text):
    """245b18a part 3: drop a grab held by a destroyed window."""
    header = ("static void destroy_whole_window( struct x11drv_win_data *data, "
              "BOOL already_destroyed )")
    span = block_span(text, header)
    if span is None:
        return text, "no-match"
    start, end = span
    body = text[start:end]
    if "must not keep the X pointer" in body:
        return text, "already"
    if "grab_hwnd" not in text:
        return text, "no-match"
    brace = text.find("{", start)
    insert = (
        "\n    struct x11drv_thread_data *thread_data = x11drv_thread_data();\n"
        "\n"
        "    /* termux_winex11_vd: a destroyed window must not keep the X pointer */\n"
        "    if (thread_data && thread_data->grab_hwnd == data->hwnd)\n"
        "    {\n"
        "        if (data->display) XUngrabPointer( data->display, CurrentTime );\n"
        "        thread_data->grab_hwnd = NULL;\n"
        "    }\n"
    )
    out = text[: brace + 1] + insert + text[brace + 1:]
    if not braces_ok(out):
        return text, "no-match"
    return out, "injected"


def patch_raw_touch(text):
    """245b18a part 4: WINE_X11_RAW_TOUCH=0 escape hatch (Proton 10/11 only)."""
    if "WINE_X11_RAW_TOUCH" in text:
        return text, "already"
    m = RAW_RE.search(text)
    if not m:
        return text, "skip"
    ind = m.group("ind")
    repl = (
        ind + '/* termux_winex11_vd: allow disabling the desktop thread raw touch selection */\n'
        + ind + 'if (!getenv( "WINE_X11_RAW_TOUCH" ) || strcmp( getenv( "WINE_X11_RAW_TOUCH" ), "0" ))\n'
        + ind + "{\n"
        + ind + "    data->xinput2_rawinput = TRUE;\n"
        + ind + "    x11drv_xinput2_enable( data->display, DefaultRootWindow( data->display ) );\n"
        + ind + "}\n"
        + ind + 'else TRACE( "raw touch input disabled by WINE_X11_RAW_TOUCH=0\\n" );\n'
    )
    return text[: m.start()] + repl + text[m.end():], "injected"


def patch_window(text):
    statuses = []
    out = text
    for func, name in (
        (patch_mwm_hints, "mwm"),
        (patch_class_hints, "class"),
        (patch_set_capture, "capture"),
        (patch_destroy_window, "destroy"),
        (patch_raw_touch, "rawtouch"),
    ):
        out, st = func(out)
        statuses.append(name + ":" + st)
    if any(s.endswith(":no-match") for s in statuses):
        return out, "partial", statuses
    if any(s.endswith(":injected") for s in statuses):
        return out, "injected", statuses
    return out, "already", statuses


def patch_mouse(text):
    header = "static BOOL grab_clipping_window( const RECT *clip )"
    span = block_span(text, header)
    if span is None:
        return text, "no-match"
    start, end = span
    body = text[start:end]
    if "skipping pointer clip to the whole virtual desktop" in body:
        return text, "already"
    anchor = "    if (!data) return FALSE;\n"
    if anchor not in body:
        return text, "no-match"
    insert = (
        anchor
        + "\n"
        + "    /* termux_winex11_vd: in virtual desktop mode a clip rectangle that covers the\n"
        + "     * whole desktop needs no confinement, but the active pointer grab it installs\n"
        + "     * would redirect every pointer and touch event of the X screen to Wine and\n"
        + "     * leave the area outside the desktop window unresponsive. */\n"
        + "    if (is_virtual_desktop())\n"
        + "    {\n"
        + "        Window root;\n"
        + "        int x, y;\n"
        + "        unsigned int width, height, border, depth;\n"
        + "\n"
        + "        if (XGetGeometry( data->display, root_window, &root, &x, &y, &width, &height,\n"
        + "                          &border, &depth ) &&\n"
        + "            clip->left <= 0 && clip->top <= 0 &&\n"
        + "            clip->right >= (int)width && clip->bottom >= (int)height)\n"
        + "        {\n"
        + '            WARN( "skipping pointer clip to the whole virtual desktop %s\\n",\n'
        + "                  wine_dbgstr_rect( clip ) );\n"
        + "            return FALSE;\n"
        + "        }\n"
        + "    }\n"
    )
    out = text[:start] + body.replace(anchor, insert, 1) + text[end:]
    if not braces_ok(out):
        return text, "no-match"
    return out, "injected"


def read(path):
    return io.open(path, encoding="utf-8", errors="surrogateescape").read()


def write(path, text):
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(text)


def run(root, rel, func):
    path = os.path.join(root, rel)
    if not os.path.isfile(path):
        return "skip", [], path
    text = read(path)
    res = func(text)
    if len(res) == 2:
        out, status = res
        details = []
    else:
        out, status, details = res
    if status in ("injected", "partial") and out != text:
        write(path, out)
    return status, details, path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=os.getcwd())
    parser.add_argument("--proton", action="store_true", help="Apply Proton virtual desktop policy")
    args = parser.parse_args()
    root = args.root
    header = os.path.join(root, "dlls", "winex11.drv", "x11drv.h")
    primary_available = os.path.isfile(header) and "get_host_primary_monitor_rect(" in read(header)
    decoration_errors = []
    results = []
    for rel, func, label in (
        (os.path.join("dlls", "winex11.drv", "desktop.c"), lambda text: patch_desktop(text, args.proton, primary_available), "desktop"),
        (os.path.join("dlls", "winex11.drv", "window.c"), patch_window, "window"),
        (os.path.join("dlls", "winex11.drv", "mouse.c"), patch_mouse, "mouse"),
    ):
        status, details, path = run(root, rel, func)
        if label == "desktop" and status not in ("injected", "already"):
            decoration_errors.append("desktop fullscreen policy")
        if label == "window" and (not details or "mwm:no-match" in details or "class:no-match" in details):
            decoration_errors.append("desktop MWM hints or WM_CLASS")
        results.append(status)
        line = "%s: %s" % (label, status)
        if details:
            line += " (" + ", ".join(details) + ")"
        print(line)

    if args.proton and decoration_errors:
        print("ERROR: missing Proton desktop fixes: " + ", ".join(decoration_errors), file=sys.stderr)
        return 1
    if args.proton:
        print("Proton X11: virtual desktop policy and decorations checked")
    if all(s in ("skip", "no-match") for s in results):
        print("no-match")
        return 2
    if any(s in ("partial", "no-match", "skip") for s in results):
        print("partial")
    else:
        print("injected" if "injected" in results else "already")
    return 0


if __name__ == "__main__":
    sys.exit(main())
