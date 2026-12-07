"""Form controls, in apps and in web pages alike: what the wand is holding, the options of
an open menu, choosing one, switches and sliders, and the next field of a form.

Runs in the accessibility helper (axhelper.py). Never reads a password field."""
from __future__ import annotations

import re
import time

import Quartz
from ApplicationServices import (AXUIElementCopyActionNames, AXUIElementCopyElementAtPosition, AXUIElementGetPid,
                                 AXUIElementPerformAction, AXUIElementSetAttributeValue, AXUIElementSetMessagingTimeout)

from . import macos
from .macos import PRESSED, TEXT_INPUT_ROLES, _attr, _frame, _label, _text

MENUS = {"AXPopUpButton": "choice", "AXMenuButton": "menu", "AXMenuBarItem": "menu"}
MENU_LEVEL = 101                       # the window level of every open menu
_held = None                           # (number, element, kind)
_options = (None, [], None)            # (number, [(element, name)], the menu or None)


def _role(el):
    return _text(_attr(el, "AXRole"))


def _bundle(el):
    _, pid = AXUIElementGetPid(el, None)
    app = macos.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if pid else None
    return str(app.bundleIdentifier()) if app and app.bundleIdentifier() else None


def _name(el):
    name = _label(el)
    if not name:
        t = _attr(el, "AXTitleUIElement")
        name = _text(_attr(t, "AXValue"), 80) if t is not None else None
    return name or ""


def at(x, y) -> dict:
    """The control under a point: {kind: text | choice | menu | radio | switch | slider, ...},
    or {} when it's something else."""
    el = macos.find_element_at(x, y)
    return _describe(el) or (_describe(_deeper(el, x, y)) if el is not None and _role(el) in ("AXGroup", "AXWebArea") else {})


def _deeper(el, x, y, max_nodes=400):
    """Chrome often names only the box around a control: look inside it."""
    todo, seen = [el], 0
    while todo and seen < max_nodes:
        node = todo.pop()
        seen += 1
        f = _frame(node)
        if seen > 1 and f and f[2] and f[3] and not (f[0] <= x <= f[0] + f[2] and f[1] <= y <= f[1] + f[3]):
            continue
        if _role(node) in FIELDS or _role(node) in MENUS:
            return node
        todo.extend(_attr(node, "AXChildren") or [])
    return None


def _describe(el) -> dict:
    global _held
    for _ in range(4):
        if el is None:
            return {}
        role = _role(el)
        if role in TEXT_INPUT_ROLES:
            kind = None if _text(_attr(el, "AXSubrole")) == "AXSecureTextField" else "text"
        else:
            kind = MENUS.get(role) or {"AXCheckBox": "switch", "AXSwitch": "switch", "AXRadioButton": "radio",
                                       "AXSlider": "slider", "AXIncrementor": "slider"}.get(role)
            if kind is None and role not in ("AXStaticText", "AXImage", "AXGroup", "AXValueIndicator", "AXCell", "AXMenuItem", "AXUnknown"):
                return {}
        if kind or role in TEXT_INPUT_ROLES:
            break
        el = _attr(el, "AXParent")
    else:
        return {}
    f = _frame(el)
    if kind is None or not f or _attr(el, "AXEnabled") is False:
        return {}
    out = dict(kind=kind, frame=f, name=_name(el), bundle_id=_bundle(el), pid=AXUIElementGetPid(el, None)[1])
    if kind == "slider":
        try:
            out.update(value=float(_attr(el, "AXValue")), lo=float(_attr(el, "AXMinValue")), hi=float(_attr(el, "AXMaxValue")))
        except (TypeError, ValueError):
            return {}
        if out["hi"] <= out["lo"]:
            return {}
    elif kind == "switch":
        out["on"] = _attr(el, "AXValue") in (1, True, "1")
    _held = (time.time(), el, kind)
    return dict(out, id=_held[0])


def _list(menu, items) -> dict:
    """Remember these as the options on screen."""
    global _options
    found, out = [], []
    for el in items:
        name = _name(el) or macos._descendant_text(el, 80, 12) or _text(_attr(el, "AXValue"), 80)
        if not name or _attr(el, "AXEnabled") is False:
            continue
        found.append((el, name))
        kids = _attr(el, "AXChildren") or []
        out.append(dict(name=name, more=any(_role(k) == "AXMenu" for k in kids),
                        on=bool(_attr(el, "AXMenuItemMarkChar"))
                        or _role(el) == "AXRadioButton" and _attr(el, "AXValue") in (1, True, "1")))
    _options = (time.time(), found, menu)
    return dict(id=_options[0], options=out, box=_frame(menu) if menu is not None else None) if found else {}


def _menu_open(pid):
    """The bounds of the menu this app has open, or None."""
    return next((w["kCGWindowBounds"] for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []
                 if w.get("kCGWindowLayer") == MENU_LEVEL and w.get("kCGWindowOwnerPID") == pid), None)


def _find_menu(el):
    """The menu a control just opened: what's on screen, or its own, or one made by a web page."""
    b = _menu_open(AXUIElementGetPid(el, None)[1])
    if b is not None:
        for y in (12, b["Height"] / 2, b["Height"] - 12):
            err, hit = AXUIElementCopyElementAtPosition(macos._SYSTEM, b["X"] + b["Width"] / 2, b["Y"] + y, None)
            while err == 0 and hit is not None and _role(hit) == "AXMenuItem":
                hit = _attr(hit, "AXParent")
            if err == 0 and hit is not None and _role(hit) == "AXMenu":
                return hit
    for k in _attr(el, "AXChildren") or []:
        if _role(k) == "AXMenu" and _attr(k, "AXChildren"):
            return k
    f = _frame(el)
    return _web_list(el, f) if f else None


def _web_list(el, f, max_nodes=2500, max_s=0.5):
    """A drop-down made by the page itself: a list of things to press, right at the control."""
    page = el
    while page is not None and _role(page) != "AXWebArea":
        page = _attr(page, "AXParent")
    todo, seen, t = [page] if page is not None else [], 0, time.time()
    while todo and seen < max_nodes and time.time() - t < max_s:
        node = todo.pop()
        seen += 1
        if _role(node) in ("AXMenu", "AXList") and _text(_attr(node, "AXSubrole")) is None:
            g, kids = _frame(node), _attr(node, "AXChildren")
            if g and kids and g[3] > 8 and g[0] < f[0] + f[2] and g[0] + g[2] > f[0] \
                    and g[1] < f[1] + f[3] + 40 and g[1] + g[3] > f[1] - 40 \
                    and "AXPress" in (AXUIElementCopyActionNames(kids[0], None)[1] or ()):
                return node
            continue
        todo.extend(_attr(node, "AXChildren") or [])       # last first: pop-ups are often at the end of a page
    return None


def options(n, wait=1.2) -> dict:
    """The options of the control that is held: of the menu it just opened, or the radio
    buttons (or tabs) beside it."""
    if _held is None or _held[0] != n:
        return {}
    el, kind = _held[1:]
    if kind == "radio":
        box = _attr(el, "AXParent")
        kin = [k for k in _attr(box, "AXChildren") or [] if _role(k) == "AXRadioButton"] if box is not None else []
        return _list(None, kin) if len(kin) > 1 else {}
    _, pid = AXUIElementGetPid(el, None)
    end = time.time() + wait
    while True:
        # a menu bar's menus are always there to read: wait until it's really open
        menu = _find_menu(el) if _role(el) != "AXMenuBarItem" or _menu_open(pid) else None
        if menu is not None:
            got = _list(menu, _attr(menu, "AXChildren") or [])
            if got:
                return got
        if time.time() > end:
            return {}
        time.sleep(0.08)


def still_open(n) -> bool:
    if _options[0] != n or not _options[1]:
        return False
    if _options[2] is None:
        return _role(_options[1][0][0]) is not None
    if _role(_options[2]) == "AXList":
        return _frame(_options[2]) is not None
    # its window takes a moment to appear
    return time.time() - n < 0.6 or _menu_open(AXUIElementGetPid(_options[1][0][0], None)[1]) is not None


def choose(n, i, name) -> dict:
    """Press an option, if it's still there and still the same. One that opens a further
    menu gives its options instead."""
    if _options[0] != n or not 0 <= i < len(_options[1]):
        return {}
    el, was = _options[1][i]
    if was != name or not still_open(n):
        return {}
    sub = next((k for k in _attr(el, "AXChildren") or [] if _role(k) == "AXMenu"), None)
    if sub is not None:
        return _list(_options[2], _attr(sub, "AXChildren") or [])
    AXUIElementSetMessagingTimeout(el, 1.0)
    _, acts = AXUIElementCopyActionNames(el, None)
    if acts and "AXPress" in acts:
        done = AXUIElementPerformAction(el, "AXPress") in PRESSED
        pid = AXUIElementGetPid(el, None)[1]
        if done and _options[2] is not None and _role(_options[2]) != "AXList":
            time.sleep(0.25)
            front = macos.NSWorkspace.sharedWorkspace().frontmostApplication()
            if _menu_open(pid) is not None and front and front.processIdentifier() == pid:
                macos.key(53)          # Chrome takes the choice but leaves its menu up: Esc
        return dict(done=done)
    f = _frame(el)                     # an option of a web list: a real click, if it's in view
    if not f or f[3] < 4:
        return {}
    x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
    err, hit = AXUIElementCopyElementAtPosition(macos._SYSTEM, x, y, None)
    for _ in range(4):
        if err != 0 or hit is None:
            return {}
        if hit == el:
            macos.click(x, y)
            return dict(done=True)
        hit = _attr(hit, "AXParent")
    return {}


def close(n):
    """Close the menu without choosing."""
    if _options[0] == n and _options[2] is not None and still_open(n) and _role(_options[2]) == "AXMenu":
        AXUIElementPerformAction(_options[2], "AXCancel")


def set_value(n, value) -> bool:
    """Turn the held switch on or off, or move the held slider."""
    if _held is None or _held[0] != n:
        return False
    el, kind = _held[1:]
    if kind == "switch":
        on = _attr(el, "AXValue") in (1, True, "1")
        return on == bool(value) or AXUIElementPerformAction(el, "AXPress") in PRESSED
    before = _attr(el, "AXValue")
    AXUIElementSetAttributeValue(el, "AXValue", float(value))
    time.sleep(0.1)
    now = _attr(el, "AXValue")
    try:
        lo, hi = float(_attr(el, "AXMinValue")), float(_attr(el, "AXMaxValue"))
        if abs(float(now) - value) <= (hi - lo) * 0.02:
            return True
        # web sliders only move in steps: take one to see how big it is, then the rest
        way = "AXIncrement" if value > float(now) else "AXDecrement"
        AXUIElementPerformAction(el, way)
        time.sleep(0.12)
        one = float(_attr(el, "AXValue"))
        step = abs(one - float(now))
        left = value - one if way == "AXIncrement" else one - value
        for _ in range(min(400, round(left / step)) if step and left > 0 else 0):
            AXUIElementPerformAction(el, way)
        time.sleep(0.15)
        return _attr(el, "AXValue") != before
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------- forms
FIELDS = TEXT_INPUT_ROLES | {"AXPopUpButton", "AXCheckBox", "AXSwitch", "AXRadioButton", "AXSlider", "AXIncrementor",
                             "AXDateTimeArea", "AXDateField"}
SUBMIT = re.compile(r"^(submit|send|save|continue|next|done|ok|sign up|sign in|log in|register|create( account)?|apply|"
                    r"enviar|guardar|gravar|continuar|seguinte|concluir|entrar|iniciar sessao|iniciar sessão|registar|"
                    r"criar( conta)?|aplicar)$", re.I)
EDGES = {"AXWebArea", "AXWindow", "AXSheet", "AXApplication"}
NEAR = 320                             # pt: a field further down than this is another part of the page


def next_field() -> dict:
    """Move on in a form: {moved: frame, name} to the next field, {last: True} on the last one
    ({pressed: name} when its button was pressed), or {} when this isn't a form."""
    app = macos.NSWorkspace.sharedWorkspace().frontmostApplication()
    el = _attr(macos.AXUIElementCreateApplication(app.processIdentifier()), "AXFocusedUIElement") if app else None
    role = _role(el) if el is not None else None
    if role not in FIELDS or role == "AXSearchField" or _text(_attr(el, "AXSubrole")) == "AXSearchField":
        return {}
    if macos.CHAT_BOX.search(_name(el)) and role == "AXTextArea":
        return {}
    # the smallest part of the page around this field that has other fields too, then one
    # level more at a time while the fields stay close together
    box, fields, buttons, t = el, [], [], time.time()
    for _ in range(14):
        if time.time() - t > 1.2:
            break
        up = _attr(box, "AXParent")
        if up is None or _role(up) == "AXApplication":
            break
        got, btn = _inside(up)
        if len(got) > len(fields) and el in got:
            fields, buttons = got, btn
        box = up
        sub = _text(_attr(up, "AXSubrole")) or ""
        if _role(up) in EDGES or sub.startswith("AXLandmark") or sub == "AXForm":
            break
    if len(fields) < 2 or el not in fields:
        return {}
    i, f = fields.index(el), _frame(el)
    group = _attr(el, "AXParent") if role == "AXRadioButton" else None
    for nxt in fields[i + 1:]:
        g = _frame(nxt)
        if group is not None and _role(nxt) == "AXRadioButton" and _attr(nxt, "AXParent") == group:
            continue                   # one question, several buttons
        if not g or not f or g[1] - f[1] - f[3] > NEAR or g[1] + g[3] < f[1]:
            break
        AXUIElementPerformAction(nxt, "AXScrollToVisible")
        if AXUIElementSetAttributeValue(nxt, "AXFocused", True) == 0:
            time.sleep(0.12)
            if _attr(nxt, "AXFocused") is not False:
                return dict(moved=_frame(nxt) or g, name=_name(nxt))
    if i == 0 and not any(_close(f, _frame(o)) for o in fields[1:]):
        return {}                      # a field on its own
    if role in ("AXTextField", "AXComboBox"):
        return dict(last=True)         # Return submits
    for b in buttons:                  # Return would only add a line here: use the form's own button
        g = _frame(b)
        if g and f and -4 <= g[1] - f[1] <= f[3] + NEAR and SUBMIT.match(_name(b) or "") and _attr(b, "AXEnabled") is not False:
            return dict(last=True, pressed=_name(b)) if AXUIElementPerformAction(b, "AXPress") in PRESSED else dict(last=True, stuck=True)
    return dict(last=True, stuck=True)


def _close(a, b):
    return bool(a and b) and abs(a[1] - b[1]) < NEAR


def _inside(box, max_nodes=1500, max_s=0.6):
    """(fields, buttons) inside, in reading order."""
    fields, buttons, todo, seen, t = [], [], [box], 0, time.time()
    while todo and seen < max_nodes and time.time() - t < max_s:
        node = todo.pop()
        seen += 1
        role = _role(node)
        if role in FIELDS:
            f = _frame(node)
            if f and f[2] > 3 and f[3] > 3 and _attr(node, "AXEnabled") is not False:
                fields.append(node)
            continue
        if role == "AXButton":
            buttons.append(node)
            continue
        if role in ("AXMenuBar", "AXToolbar", "AXMenu"):
            continue
        todo.extend(reversed(list(_attr(node, "AXChildren") or [])[:300]))
    return fields, buttons
