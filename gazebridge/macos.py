"""macOS glue: displays, accessibility lookup ("what is at this point"), screenshots,
synthetic mouse/scroll events.

Coordinates everywhere are global Quartz points: origin at the top-left of the main
display, y grows downward, other displays may have negative coordinates.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time

import Quartz
from AppKit import NSRunningApplication, NSWorkspace
from ApplicationServices import (
    AXIsProcessTrusted,
    AXUIElementCopyAttributeValue,
    AXUIElementCopyElementAtPosition,
    AXUIElementCopyParameterizedAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementCreateSystemWide,
    AXUIElementGetPid,
    AXUIElementSetAttributeValue,
    AXValueCreate,
    AXValueGetValue,
    kAXValueCFRangeType,
    kAXValueCGPointType,
    kAXValueCGSizeType,
)

INTERACTIVE_ROLES = {
    "AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuItem", "AXMenuButton",
    "AXPopUpButton", "AXTab", "AXDisclosureTriangle", "AXComboBox", "AXTextField",
    "AXTextArea", "AXSearchField", "AXSlider", "AXRow", "AXCell", "AXImage",
}
TEXT_INPUT_ROLES = {"AXTextArea", "AXTextField", "AXSearchField", "AXComboBox"}

_SYSTEM = AXUIElementCreateSystemWide()
_enabled_pids: set[int] = set()


# ---------------------------------------------------------------- displays
def displays() -> list[dict]:
    err, ids, n = Quartz.CGGetActiveDisplayList(16, None, None)
    main = Quartz.CGMainDisplayID()
    out = []
    for i in ids[:n]:
        b = Quartz.CGDisplayBounds(i)
        mm = Quartz.CGDisplayScreenSize(i).width          # 0 or nonsense on some TVs and virtual displays
        ppcm = b.size.width / (mm / 10) if mm > 0 else 40.0
        out.append(dict(id=int(i), main=i == main, x=b.origin.x, y=b.origin.y,
                        w=b.size.width, h=b.size.height, pt_per_cm=min(max(ppcm, 15.0), 70.0)))
    out.sort(key=lambda d: (not d["main"], d["x"]))
    return out


def display_at(x, y, ds=None) -> dict | None:
    for d in ds or displays():
        if d["x"] <= x < d["x"] + d["w"] and d["y"] <= y < d["y"] + d["h"]:
            return d
    return None


def clamp_to_displays(x, y, ds) -> tuple[float, float]:
    if display_at(x, y, ds):
        return x, y
    best, bd = (x, y), 1e18
    for d in ds:
        cx = min(max(x, d["x"]), d["x"] + d["w"] - 1)
        cy = min(max(y, d["y"]), d["y"] + d["h"] - 1)
        dist = (cx - x) ** 2 + (cy - y) ** 2
        if dist < bd:
            best, bd = (cx, cy), dist
    return best


# ---------------------------------------------------------------- accessibility
def ax_trusted() -> bool:
    return bool(AXIsProcessTrusted())


def _attr(el, name):
    err, v = AXUIElementCopyAttributeValue(el, name, None)
    return v if err == 0 else None


def _point(v):
    if v is None:
        return None
    ok, p = AXValueGetValue(v, kAXValueCGPointType, None)
    return (p.x, p.y) if ok else None


def _size(v):
    if v is None:
        return None
    ok, s = AXValueGetValue(v, kAXValueCGSizeType, None)
    return (s.width, s.height) if ok else None


def _frame(el):
    p, s = _point(_attr(el, "AXPosition")), _size(_attr(el, "AXSize"))
    return [round(p[0]), round(p[1]), round(s[0]), round(s[1])] if p and s else None


def _text(v, limit=400):
    if v is None:
        return None
    try:
        s = str(v).strip()
    except Exception:
        return None
    if not s or s.startswith("<AXValue") or s.startswith("<AXUIElement"):
        return None
    return s if len(s) <= limit else s[:limit] + "…"


def _enable_app_accessibility(pid: int):
    """Electron/Chromium apps (Claude, VS Code, Slack, Chrome) only expose their web
    content to accessibility clients after this flag is set."""
    if pid in _enabled_pids:
        return
    _enabled_pids.add(pid)
    app = AXUIElementCreateApplication(pid)
    AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)


def enable_all_apps():
    """Turn on web-content accessibility for every running GUI app up front, so the
    first glance at an Electron/Chromium app already returns real elements."""
    for a in NSWorkspace.sharedWorkspace().runningApplications():
        if a.activationPolicy() == 0:  # regular apps only
            _enable_app_accessibility(int(a.processIdentifier()))


def _descendant_text(el, limit=600, max_nodes=80):
    """Visible text inside a container (e.g. a whole chat message or card)."""
    out, queue, seen, total = [], [el], 0, 0
    while queue and seen < max_nodes and total < limit:
        node = queue.pop(0)
        seen += 1
        if _text(_attr(node, "AXRole")) == "AXStaticText":
            t = _text(_attr(node, "AXValue"), 300)
            if t:
                out.append(t)
                total += len(t)
        kids = _attr(node, "AXChildren")
        if kids:
            queue.extend(list(kids)[:40])
    s = " ".join(out)
    return s[:limit] + ("…" if len(s) > limit else "") if s else None


def _nearby_text(el, x, y, radius=160):
    """Text around the exact point, for text views and web content."""
    pt = AXValueCreate(kAXValueCGPointType, Quartz.CGPointMake(x, y))
    err, rng = AXUIElementCopyParameterizedAttributeValue(el, "AXRangeForPosition", pt, None)
    if err != 0 or rng is None:
        return None
    ok, r = AXValueGetValue(rng, kAXValueCFRangeType, None)
    if not ok:
        return None
    loc = r.location if hasattr(r, "location") else r[0]
    start = max(0, loc - radius)
    rng2 = AXValueCreate(kAXValueCFRangeType, (start, radius * 2))
    err, s = AXUIElementCopyParameterizedAttributeValue(el, "AXStringForRange", rng2, None)
    return _text(s, radius * 2 + 10) if err == 0 else None


def element_at(x: float, y: float, own_pid: int | None = None) -> dict:
    """Describe the UI element under a global point."""
    err, el = AXUIElementCopyElementAtPosition(_SYSTEM, x, y, None)
    if err != 0 or el is None:
        return {"error": f"no accessible element at point (AX error {err})"}
    err, pid = AXUIElementGetPid(el, None)
    if pid and pid != own_pid and pid not in _enabled_pids:
        _enable_app_accessibility(pid)
        err2, el2 = AXUIElementCopyElementAtPosition(_SYSTEM, x, y, None)
        if err2 == 0 and el2 is not None:
            el = el2

    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None
    info = dict(
        app=str(app.localizedName()) if app else None,
        bundle_id=str(app.bundleIdentifier()) if app and app.bundleIdentifier() else None,
        pid=int(pid) if pid else None,
        role=_text(_attr(el, "AXRole")),
        subrole=_text(_attr(el, "AXSubrole")),
        role_description=_text(_attr(el, "AXRoleDescription")),
        title=_text(_attr(el, "AXTitle")),
        value=_text(_attr(el, "AXValue")),
        description=_text(_attr(el, "AXDescription")),
        help=_text(_attr(el, "AXHelp")),
        placeholder=_text(_attr(el, "AXPlaceholderValue")),
        element_frame=_frame(el),
    )

    win = _attr(el, "AXWindow")
    if win is not None:
        info["window_title"] = _text(_attr(win, "AXTitle"))
        info["window_frame"] = _frame(win)

    try:
        info["nearby_text"] = _nearby_text(el, x, y)
    except Exception:
        info["nearby_text"] = None
    if not info["value"] and not info["nearby_text"]:
        f = info["element_frame"]
        if not f or f[2] * f[3] < 900 * 700:   # skip whole-window containers
            info["contained_text"] = _descendant_text(el)

    # Walk up: breadcrumb of meaningful ancestors, first labelled ancestor, page URL.
    crumbs, node, label = [], el, None
    for _ in range(12):
        node = _attr(node, "AXParent")
        if node is None:
            break
        role = _text(_attr(node, "AXRole"))
        name = _text(_attr(node, "AXTitle"), 80) or _text(_attr(node, "AXDescription"), 80)
        if role == "AXWebArea":
            url = _attr(node, "AXURL")
            if url is not None:
                info["url"] = str(url)
            info.setdefault("page_title", name)
        if name and role not in ("AXApplication", "AXWindow"):
            crumbs.append(f"{role}: {name}")
            if label is None and not (info["title"] or info["description"]):
                label = name
        if role == "AXWindow":
            break
    info["breadcrumb"] = list(reversed(crumbs))[-6:]
    if label:
        info["nearest_label"] = label
    return {k: v for k, v in info.items() if v not in (None, [], "")}


def is_own_or_ignored(info: dict, own_pid: int, ignore_bundles: set, composer_bundles: set) -> bool:
    if info.get("pid") == own_pid:
        return True
    b = info.get("bundle_id")
    if b in ignore_bundles:
        return True
    return b in composer_bundles and info.get("role") in TEXT_INPUT_ROLES


def frontmost_app() -> str | None:
    a = NSWorkspace.sharedWorkspace().frontmostApplication()
    return str(a.bundleIdentifier()) if a else None


# ---------------------------------------------------------------- screenshots
def capture_region(x, y, w, h, path: str, mark: tuple[float, float] | None = None,
                   max_width: int = 1200) -> str | None:
    """Screenshot a region (global points) to PNG, optionally drawing a ring at `mark`.
    None without Screen Recording: trying anyway would make macOS ask, over and over."""
    from . import permissions
    if not permissions.allowed("screen"):
        return None
    x, y, w, h = int(x), int(y), max(int(w), 1), max(int(h), 1)
    tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False).name
    r = subprocess.run(["screencapture", "-x", "-t", "jpg", "-R", f"{x},{y},{w},{h}", tmp],
                       capture_output=True, timeout=10)
    if r.returncode != 0 or not os.path.getsize(tmp):
        return None
    import cv2  # local import: only needed here
    img = cv2.imread(tmp)
    os.unlink(tmp)
    if img is None:
        return None
    scale = img.shape[1] / w
    if mark:
        cx, cy = int((mark[0] - x) * scale), int((mark[1] - y) * scale)
        rad = int(22 * scale)
        cv2.circle(img, (cx, cy), rad, (255, 255, 255), int(5 * scale))
        cv2.circle(img, (cx, cy), rad, (40, 40, 230), int(3 * scale))
    if img.shape[1] > max_width:
        f = max_width / img.shape[1]
        img = cv2.resize(img, (max_width, int(img.shape[0] * f)), interpolation=cv2.INTER_AREA)
    cv2.imwrite(path, img)
    return path


def crop_box(gx, gy, info: dict, ds) -> tuple[int, int, int, int]:
    """Choose what to screenshot around a gaze point: the element if it's a sensible
    size, plus some context, clamped to the display."""
    x0, y0, x1, y1 = gx - 300, gy - 190, gx + 300, gy + 190
    f = info.get("element_frame")
    if f and 30 < f[2] < 1400 and 14 < f[3] < 900:
        x0, y0 = min(x0, f[0] - 40), min(y0, f[1] - 40)
        x1, y1 = max(x1, f[0] + f[2] + 40), max(y1, f[1] + f[3] + 40)
    d = display_at(gx, gy, ds) or (ds[0] if ds else None)
    if d:
        x0, y0 = max(x0, d["x"]), max(y0, d["y"])
        x1, y1 = min(x1, d["x"] + d["w"]), min(y1, d["y"] + d["h"])
    return int(x0), int(y0), int(x1 - x0), int(y1 - y0)


# ---------------------------------------------------------------- input events
def move_mouse(x, y):
    ev = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), Quartz.kCGMouseButtonLeft)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def scroll(dy_px: int):
    """Positive = content moves up (scroll down the page)."""
    ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, -int(dy_px))
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def mouse_location() -> tuple[float, float]:
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return p.x, p.y


def left_button_down() -> bool:
    return bool(Quartz.CGEventSourceButtonState(Quartz.kCGEventSourceStateCombinedSessionState,
                                                Quartz.kCGMouseButtonLeft))


if __name__ == "__main__":
    # Quick manual check: describe whatever is under the mouse for 10 seconds.
    import json
    print("AX trusted:", ax_trusted(), "| displays:", displays())
    for _ in range(5):
        mx, my = mouse_location()
        print(json.dumps(element_at(mx, my, os.getpid()), indent=1, ensure_ascii=False))
        time.sleep(2)


# ---------------------------------------------------------------- acting on things
def find_element_at(x, y):
    err, el = AXUIElementCopyElementAtPosition(_SYSTEM, x, y, None)
    return el if err == 0 else None


def press_at(x, y) -> str:
    """Press the element under the point with the accessibility 'press' action
    (no mouse needed). Walks up to the nearest pressable ancestor."""
    from ApplicationServices import AXUIElementCopyActionNames, AXUIElementPerformAction
    el = find_element_at(x, y)
    for _ in range(6):
        if el is None:
            break
        err, actions = AXUIElementCopyActionNames(el, None)
        if err == 0 and actions and "AXPress" in actions:
            if AXUIElementPerformAction(el, "AXPress") == 0:
                return f"pressed {_text(_attr(el, 'AXRole'))} {_text(_attr(el, 'AXTitle')) or _text(_attr(el, 'AXDescription')) or ''}".strip()
        el = _attr(el, "AXParent")
    click(x, y)
    return "clicked with the mouse"


def raise_window_at(x, y) -> str:
    from ApplicationServices import AXUIElementPerformAction
    el = find_element_at(x, y)
    if el is None:
        return "nothing there"
    win = _attr(el, "AXWindow")
    err, pid = AXUIElementGetPid(el, None)
    if win is not None:
        AXUIElementPerformAction(win, "AXRaise")
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if app:
        app.activateWithOptions_(1 << 1)  # NSApplicationActivateIgnoringOtherApps
    return f"focused {app.localizedName() if app else '?'} — {_text(_attr(win, 'AXTitle')) if win is not None else ''}"


_batch = (None, [])     # the last window_elements(): (number, [(element, name, frame, role)])
PRESSABLE = {"AXButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXMenuButton", "AXPopUpButton", "AXTab",
             "AXDisclosureTriangle", "AXMenuItem"}


def window_elements(x, y, limit=120, max_nodes=2500, max_s=1.5) -> dict:
    """Buttons, links and text fields with a name, in the window at a point, so an AI can
    pick one by number. Password fields are left out, and no field contents are read."""
    global _batch
    el = find_element_at(x, y)
    if el is None:
        return {"error": "nothing there"}
    win = _attr(el, "AXWindow")
    out, nodes, t = [], [win if win is not None else el], time.time()
    i = 0
    while i < len(nodes) and i < max_nodes and len(out) < limit and time.time() - t < max_s:
        node = nodes[i]
        i += 1
        role = _text(_attr(node, "AXRole"))
        field = role in TEXT_INPUT_ROLES
        if (role in PRESSABLE or field) and _text(_attr(node, "AXSubrole")) != "AXSecureTextField":
            name, f = _label(node), _frame(node)
            if f and f[2] > 3 and f[3] > 3 and (name or field):
                out.append((node, name or "", f, role))
        nodes.extend(list(_attr(node, "AXChildren") or [])[:200])
    _batch = (time.time(), out)
    return {"batch": _batch[0], "elements": [{"n": n, "role": r[2:], "name": name, "frame": f}
                                             for n, (_, name, f, r) in enumerate(out, 1)]}


def _label(node):
    name = _text(_attr(node, "AXTitle"), 80) or _text(_attr(node, "AXDescription"), 80) \
        or _text(_attr(node, "AXPlaceholderValue"), 80)
    if not name and _text(_attr(node, "AXRole")) in ("AXLink", "AXButton"):
        name = _descendant_text(node, 80, 12)
    return name


def use_element(batch, n, how) -> str | None:
    """Press, double-click or focus an element the user just confirmed, if it's still the
    same thing in the same place."""
    if batch != _batch[0] or not 1 <= n <= len(_batch[1]):
        return None
    el, name, f, role = _batch[1][n - 1]
    if _frame(el) != f or (_label(el) or "") != name:
        return None
    err, pid = AXUIElementGetPid(el, None)
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    if how != "click" and app:
        app.activateWithOptions_(1 << 1)
        win = _attr(el, "AXWindow")
        if win is not None:
            from ApplicationServices import AXUIElementPerformAction
            AXUIElementPerformAction(win, "AXRaise")
        time.sleep(0.2)
    if how == "focus":
        return "focused" if AXUIElementSetAttributeValue(el, "AXFocused", True) == 0 else None
    x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
    if how == "click":
        from ApplicationServices import AXUIElementPerformAction
        if AXUIElementPerformAction(el, "AXPress") == 0:
            return "clicked"
    _, hit = AXUIElementCopyElementAtPosition(_SYSTEM, x, y, None)      # covered by another app?
    if hit is None or AXUIElementGetPid(hit, None)[1] != pid:
        return None
    click(x, y, double=how == "double_click")
    return "clicked"


CHAT_BOX = re.compile(r"chat|ask|message|prompt|composer|follow.?up|agent|plan, ", re.I)


def focus_composer(bundle_id: str, strict=False) -> bool:
    """Bring an app forward and put the keyboard focus in its message box: the lowest
    editable text area in its front window. strict (code editors): only a box whose label
    says it's the chat, never a file or the built-in terminal."""
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle_id)
    if not apps:
        return False
    app = apps[0]
    app.activateWithOptions_(1 << 1)
    pid = int(app.processIdentifier())
    _enable_app_accessibility(pid)
    ax_app = AXUIElementCreateApplication(pid)
    win = _attr(ax_app, "AXFocusedWindow") or _attr(ax_app, "AXMainWindow")
    if win is None:
        return False
    best, queue, seen = None, [win], 0
    while queue and seen < 4000:
        node = queue.pop()
        seen += 1
        role = _text(_attr(node, "AXRole"))
        if role in ("AXTextArea", "AXTextField"):
            f = _frame(node)
            name = " ".join(filter(None, (_text(_attr(node, a)) for a in
                                          ("AXDescription", "AXPlaceholderValue", "AXTitle")))) if strict else ""
            if strict and (not CHAT_BOX.search(name) or re.search("terminal|editor content", name, re.I)):
                f = None
            if f and f[2] > 200 and (best is None or f[1] > best[0][1]):
                best = (f, node)
        kids = _attr(node, "AXChildren")
        if kids:
            queue.extend(kids)
    if best is None:
        return False
    AXUIElementSetAttributeValue(best[1], "AXFocused", True)
    return True


def click(x, y, double=False):
    Q = Quartz
    move_mouse(x, y)
    for n in ((1, 2) if double else (1,)):
        down = Q.CGEventCreateMouseEvent(None, Q.kCGEventLeftMouseDown, (x, y), Q.kCGMouseButtonLeft)
        up = Q.CGEventCreateMouseEvent(None, Q.kCGEventLeftMouseUp, (x, y), Q.kCGMouseButtonLeft)
        for ev in (down, up):
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, n)
            Q.CGEventPost(Q.kCGHIDEventTap, ev)


def key(keycode: int, cmd=False, shift=False):
    Q = Quartz
    flags = (Q.kCGEventFlagMaskCommand if cmd else 0) | (Q.kCGEventFlagMaskShift if shift else 0)
    for down in (True, False):
        ev = Q.CGEventCreateKeyboardEvent(None, keycode, down)
        Q.CGEventSetFlags(ev, flags)
        Q.CGEventPost(Q.kCGHIDEventTap, ev)
        time.sleep(0.01)


KEY_V, KEY_RETURN = 9, 36


def wait_front(bundle_id: str, timeout=1.5) -> bool:
    """Wait until an app is in front."""
    t = time.time()
    while frontmost_app() != bundle_id:
        if time.time() - t > timeout:
            return False
        time.sleep(0.05)
    return True


def paste_items(items: list, restore=True, only_in: str | None = None) -> bool:
    """Paste a sequence of things into the focused field via the clipboard:
    ('image', path) or ('text', str). The previous clipboard text is restored.
    only_in: stop (and return False) as soon as that app isn't in front."""
    from AppKit import NSImage, NSPasteboard, NSPasteboardTypeString
    pb = NSPasteboard.generalPasteboard()
    old = pb.stringForType_(NSPasteboardTypeString)
    done = True
    for kind, value in items:
        if only_in and frontmost_app() != only_in:
            done = False
            break
        pb.clearContents()
        if kind == "image":
            img = NSImage.alloc().initWithContentsOfFile_(value)
            if img is None:
                continue
            pb.writeObjects_([img])
        else:
            pb.setString_forType_(value, NSPasteboardTypeString)
        time.sleep(0.05)
        key(KEY_V, cmd=True)
        time.sleep(0.35 if kind == "image" else 0.15)
    if restore and old is not None:
        time.sleep(0.2)
        pb.clearContents()
        pb.setString_forType_(old, NSPasteboardTypeString)
    return done


def capture_display(d: dict, path: str, mark=None, max_width=1600):
    return capture_region(d["x"], d["y"], d["w"], d["h"], path, mark=mark, max_width=max_width)
