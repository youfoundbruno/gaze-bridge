"""Form controls, in apps and in web pages alike: what the wand is holding, the options of
an open menu, choosing one, switches, sliders, numbers, dates, times, colours and files, and
the next field of a form.

Runs in the accessibility helper (axhelper.py). Never reads a password field."""
from __future__ import annotations

import datetime as dt
import re
import time

import Quartz
from ApplicationServices import (AXUIElementCopyActionNames, AXUIElementCopyElementAtPosition, AXUIElementGetPid,
                                 AXUIElementIsAttributeSettable,
                                 AXUIElementPerformAction, AXUIElementSetAttributeValue, AXUIElementSetMessagingTimeout,
                                 kAXValueCGRectType)

from Foundation import NSDate, NSRunLoop

from . import macos
from .macos import PRESSED, TEXT_INPUT_ROLES, _attr, _frame, _label, _text
from .spoken import normalize

MENUS = {"AXPopUpButton": "choice", "AXMenuButton": "menu", "AXMenuBarItem": "menu"}
DATES = {"AXDateField", "AXTimeField", "AXDateTimeArea"}
PARTS = (("ampm", r"am ?/ ?pm|a\.?m\.?/p"), ("minute", r"minut"), ("second", r"second|segundo|sekund"), ("hour", r"hour|hora|heure|stunde|ore\b"),
         ("week", r"week|semana|semaine|woche|settimana"), ("day", r"\bday|\bdia|\bd[ií]a|\bjour|\btag\b|giorno"),
         ("month", r"month|m[eê]s\b|mois|monat|mese"), ("year", r"year|\bano|a[nñ]o|ann[eé]e|jahr|anno"))
# what a text field wants: from its input type, label, placeholder or id. The first one counts
TYPES = (("email", r"e-?mail|correio eletr|\S@\S+\.\w"),
         ("tel", r"phone|telef|telem|\btel\b|mobile|\bcelular|whatsapp"),
         ("url", r"\burl\b|web ?site|\bsite\b|web address|https?://|\bwww\."),
         ("user", r"user ?name|\bhandle\b|nickname|nome de utilizador|nome de usu[aá]rio|\butilizador\b"),
         ("code", r"post(al)? ?code|\bzip\b|c[oó]digo|\bcep\b|verification|one.time|\botp\b|\biban\b|\bnif\b|\bcpf\b|vat (number|id)|"
                  r"tax (number|id)|card number|n[uú]mero d[eo] cart|\bcv[vc]\b|coupon|voucher|promo code|\bcode\b|reference number|order number"),
         ("amount", r"\bamount\b|\bprice\b|quantity|\bqty\b|\bage\b|\bidade\b|pre[cç]o|\bvalor\b|quantidade|quantia|montante"))
# "Email subject" and "Search email" take ordinary words
WORDY = re.compile(r"subject|message|\bbody\b|search|\bname\b|title|descri|comment|notes?\b|assunto|mensagem|pesquis|procur|\bnome\b(?! de u)|"
                   r"t[ií]tulo|coment|nota", re.I)
SURE = re.compile(r"\W*(?:(?:your|work|business|the|enter|confirm|repeat|new|o seu|o teu|seu|teu|confirmar?|repetir|novo)\s+)*"
                  r"(?:e-?mail|correio eletr[oó]nico|endere[cç]o de e-?mail|user ?name|nome de utilizador|nome de usu[aá]rio|url|web ?site)"
                  r"(?: address| or (?:phone|user ?name).*| ou (?:telem|telef|nome de u).*)?\W*(?:required|obrigat[oó]rio)?\W*", re.I)
NO_FILE = re.compile(r"no files? (chosen|selected)|nenhum (ficheiro|arquivo) |: [^:]+\.\w{2,5}$", re.I)
MENU_LEVEL = 101                       # the window level of every open menu
_held = None                           # (number, element, kind)
_moved_to = None                       # the field thumbs up went to last
_options = (None, [], None)            # (number, [(element, name)], the menu or None)


def _role(el):
    return _text(_attr(el, "AXRole"))


TERMINAL_APPS = {"com.apple.Terminal", "com.googlecode.iterm2", "com.mitchellh.ghostty", "dev.warp.Warp-Stable",
                 "net.kovidgoyal.kitty", "org.alacritty", "com.github.wez.wezterm", "co.zeit.hyper"}


def _front() -> int | None:
    """The app in front. This process has no event loop, so let the news in first."""
    NSRunLoop.currentRunLoop().runMode_beforeDate_("kCFRunLoopDefaultMode", NSDate.dateWithTimeIntervalSinceNow_(0.01))
    app = macos.NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app else None


def _settable(el, name):
    return bool(AXUIElementIsAttributeSettable(el, name, None)[1])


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
    """The control under a point: {kind: text | choice | menu | radio | switch | slider | number |
    date | time | datetime | month | week | color | list | file, ...}, or {} when it's something else."""
    el = macos.find_element_at(x, y)
    got = _describe(el)
    if not got and el is not None and _in_page(el):
        time.sleep(0.05)                   # Chrome's first answer at a new place can be a rough one
        again = macos.find_element_at(x, y)
        if again != el:
            el, got = again, _describe(again)
    if not got and el is not None:         # a link in a text you write: the text is meant
        box = _attr(el, "AXHighestEditableAncestor")
        got = _describe(box) if box is not None and _role(box) in TEXT_INPUT_ROLES else got
    return got or (_describe(_deeper(el, x, y)) if el is not None and _role(el) in ("AXGroup", "AXWebArea") else {})


# ---------------------------------------------------------------- the text in a field, and selected text
_selected = (0.0, None, None, "")      # when it was pinched, the app, what has it, the text


def _range(el):
    try:
        ok, r = macos.AXValueGetValue(_attr(el, "AXSelectedTextRange"), macos.kAXValueCFRangeType, None)
        return (int(r[0]), int(r[1])) if ok else None
    except Exception:
        return None


def _breaks_count(el, value) -> bool:
    """In a web page's rich text, places are counted without the line breaks its value has."""
    i = value.find("\n")
    if i < 0 or _role(el) != "AXTextArea" or not _in_page(el):
        return True
    r = macos.AXValueCreate(macos.kAXValueCFRangeType, (len(value[:i].encode("utf-16-le")) // 2, 1))
    err, got = macos.AXUIElementCopyParameterizedAttributeValue(el, "AXStringForRange", r, None)
    return err != 0 or got is None or str(got) == "\n"


def _select(el, a, b, value) -> bool:
    """Select part of the text. Places count the way macOS does: an emoji is two."""
    if _breaks_count(el, value):
        plain = lambda s: s
    else:
        plain = lambda s: s.replace("\n", "")
    n = lambda s: len(plain(s).encode("utf-16-le")) // 2
    want = (n(value[:a]), n(value[a:b]))
    if a < b and value[b:b + 1] in ("\n", "") and _in_page(el) and _role(el) == "AXTextArea":
        # at the end of a paragraph, Chrome's selection would run on into the next one, and at the
        # very end it does nothing: use the keys
        if (a, b) == (0, len(value)):
            macos.shortcut("a")
        elif b - a > 80 or not _select(el, a, a, value):
            return False
        else:
            for _ in range(b - a):
                macos.key(124, shift=True)
        for _ in range(8):
            time.sleep(0.05)
            if str(_attr(el, "AXSelectedText") or "").strip() == plain(value[a:b]).strip():
                return True
        return False
    AXUIElementSetAttributeValue(el, "AXSelectedTextRange", macos.AXValueCreate(macos.kAXValueCFRangeType, want))
    for _ in range(6):
        time.sleep(0.05)
        if _range(el) == want and (a == b or _attr(el, "AXSelectedText") == plain(value[a:b])):
            return True
    return False


def _writing():
    """(text field that has the keyboard, its text, where the cursor is in it), or None. Never a password."""
    pid = _front()
    el = _keyboard_in(pid) if pid else None
    if el is None or macos.secure_input() or _text(_attr(el, "AXSubrole")) == "AXSecureTextField" or _bundle(el) in TERMINAL_APPS:
        return None
    if _role(el) not in TEXT_INPUT_ROLES:
        el = _attr(el, "AXHighestEditableAncestor")
        if el is None or _role(el) not in TEXT_INPUT_ROLES:
            return None
    value, at_ = _attr(el, "AXValue"), _range(el)
    if not isinstance(value, str) or at_ is None or len(value) > 50000:
        return None
    value = str(value)
    real = [i for i, c in enumerate(value) if c != "\n"] if not _breaks_count(el, value) else range(len(value))
    raw = "".join(value[i] for i in real).encode("utf-16-le")

    def back(i):
        i = len(raw[:i * 2].decode("utf-16-le", "ignore"))
        return real[i] if i < len(real) else len(value)
    return el, value, back(at_[0]), back(at_[0] + at_[1])


def place(end) -> dict:
    """Before writing more by voice: the cursor to the end of a one-line field, and in a longer text
    not in the middle of a word. Returns the characters around it."""
    w = _writing()
    if w is None:
        return {}
    el, value, a, b = w
    if a == b:
        to = len(value) if end else a
        while not end and 0 < to < len(value) and value[to - 1].isalnum() and value[to].isalnum():
            to += 1
        if to != a and _select(el, to, to, value):
            a = b = to
    return dict(before=value[a - 1:a] if a else "", after=value[b:b + 1])


def fix(said, what=None, one_line=True) -> dict:
    """"Change Lisbon to Porto", said in a field: selects the old words, so that the new ones can be
    pasted over them. {new, old}, {missing: words} when they aren't there, {} when it's no fix."""
    from . import spoken
    w = _writing()
    got = spoken.fix(said, w[1], what, w[2]) if w else None
    if got is None:
        return {}
    el, value = w[:2]
    a, b, new = got
    if a is None:                          # in a longer text it may well be words to write
        return dict(missing=new) if one_line else {}
    if b - a == len(value) and not one_line and len(value) > 600:
        return dict(missing="")            # never a whole document
    return dict(new=new, old=value[a:b]) if _select(el, a, b, value) else dict(missing="")


def _bounds(el):
    """Where the selected text is. Chrome doesn't say."""
    try:
        r = _attr(el, "AXSelectedTextRange")
        err, got = macos.AXUIElementCopyParameterizedAttributeValue(el, "AXBoundsForRange", r, None) if r is not None else (1, None)
        if err != 0 or got is None:
            m = _attr(el, "AXSelectedTextMarkerRange")
            err, got = macos.AXUIElementCopyParameterizedAttributeValue(el, "AXBoundsForTextMarkerRange", m, None) if m is not None else (1, None)
        ok, f = macos.AXValueGetValue(got, kAXValueCGRectType, None) if err == 0 and got is not None else (False, None)
        return [f.origin.x, f.origin.y, f.size.width, f.size.height] if ok and f.size.width > 1 and f.size.height > 1 else None
    except Exception:
        return None


def selected_at(x, y, area=None) -> dict:
    """The selected text, when this point is on it: {kind: "selection", text, editable, ...}.
    area: where the wand selected something, if the point is in there."""
    global _selected
    pid = _front()
    under = macos.find_element_at(x, y)
    if not pid or under is None or AXUIElementGetPid(under, None)[1] != pid or macos.secure_input():
        return {}
    el = _keyboard_in(pid, wake=False)
    text = _attr(el, "AXSelectedText") if el is not None and _text(_attr(el, "AXSubrole")) != "AXSecureTextField" else None
    if not isinstance(text, str) or not text.strip():
        return {}
    f = _bounds(el)
    if f and not (f[0] - 8 <= x <= f[0] + f[2] + 8 and f[1] - 8 <= y <= f[1] + f[3] + 8):
        return {}
    role, box = _role(el), el
    if not f:
        g = _frame(el)
        whole = role in TEXT_INPUT_ROLES and str(text).strip() == (str(_attr(el, "AXValue") or "")).strip() \
            and g and g[0] <= x <= g[0] + g[2] and g[1] <= y <= g[1] + g[3]
        f = area or (g if whole else None)
        if not f:
            return {}
    if role not in TEXT_INPUT_ROLES:
        box = _attr(el, "AXHighestEditableAncestor")
    bundle = _bundle(el)
    edit = box is not None and bundle not in TERMINAL_APPS and (_settable(box, "AXValue") or _settable(box, "AXSelectedText"))
    _selected = (time.time(), pid, el, str(text))
    out = dict(kind="selection", id=_selected[0], text=str(text)[:20000], editable=bool(edit), frame=f, name="", bundle_id=bundle, pid=pid, arrow=False,
               one_line=True, type=None)
    if edit:
        out["one_line"] = _role(box) not in ("AXTextArea", "AXWebArea", "AXGroup")
        if _role(box) in ("AXTextField", "AXComboBox"):
            out.update(_wants(box, _name(box)))
    return out


def still_selected(n) -> bool:
    t, pid, el, text = _selected
    return t == n and _front() == pid and _keyboard_in(pid, wake=False) == el and _attr(el, "AXSelectedText") == text


def _before(el) -> str:
    """The character just before the cursor."""
    try:
        ok, at = macos.AXValueGetValue(_attr(el, "AXSelectedTextRange"), macos.kAXValueCFRangeType, None)
        if not ok or at[0] < 1:
            return ""
        rng = macos.AXValueCreate(macos.kAXValueCFRangeType, (at[0] - 1, 1))
        err, got = macos.AXUIElementCopyParameterizedAttributeValue(el, "AXStringForRange", rng, None)
        return str(got)[:1] if err == 0 and got else ""
    except Exception:
        return ""


# apps that show no accessibility at all inside their window, text fields included (checked:
# Spotify refuses AXManualAccessibility). Only these get the "type where the wand clicked" fallback.
HIDDEN_FIELD_APPS = {"com.spotify.client"}


def hidden_field_at(x, y, log=None) -> dict:
    """In an app that hides its fields (Spotify), the search box: the top-middle strip of its
    window. A pinch held there talks to it instead of dragging; anywhere else is untouched."""
    el = macos.find_element_at(x, y)
    if el is None:
        return {}
    err, pid = macos.AXUIElementGetPid(el, None)
    app = macos.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if err == 0 else None
    bundle = str(app.bundleIdentifier()) if app and app.bundleIdentifier() else None
    if bundle not in HIDDEN_FIELD_APPS or macos.secure_input():      # never into a password
        return {}
    win = _attr(macos.AXUIElementCreateApplication(pid), "AXFocusedWindow")
    w = _frame(win) if win is not None else None
    if not w:
        return {}
    rx, ry = (x - w[0]) / max(w[2], 1), y - w[1]
    if log:
        log(f"hidden field check: {rx:.2f} across, {ry:.0f} pt down the window")
    if not (0.2 <= rx <= 0.8 and 0 <= ry <= 80):
        return {}
    return dict(kind="text", blind=True, frame=[x - 110, y - 16, 220, 32], window=w, name="",
                bundle_id=bundle, pid=pid, type=None, one_line=True)


def _keyboard_in(pid, wake=True):
    """What has the keyboard in this app. Chrome says nothing about its pages until something
    in one is described, not just found."""
    app = macos.AXUIElementCreateApplication(pid)
    el = _attr(app, "AXFocusedUIElement")
    if el is None and wake:
        win = _attr(app, "AXFocusedWindow")
        f = _frame(win) if win is not None else None
        if f:
            at(f[0] + f[2] / 2, f[1] + f[3] / 2)
            for _ in range(5):
                time.sleep(0.08)
                el = _attr(app, "AXFocusedUIElement")
                if el is not None:
                    break
    return el


def focused(own_pid=None, pid=None) -> dict:
    """The text field that has the keyboard, like at(); {kind: "secret"} for a password, {} when
    you're not in one (or it can only be read), {own: True} in our own window."""
    if not macos.ax_trusted():
        return dict(error="Accessibility isn't allowed")
    pid = pid or _front()
    if not pid:
        return {}
    if pid == own_pid:
        return dict(own=True)
    macos._enable_app_accessibility(pid)
    app = macos.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    bundle = str(app.bundleIdentifier()) if app and app.bundleIdentifier() else None
    for wait in (0, 0.15, 0.3):            # an app that was just told to answer needs a moment
        time.sleep(wait)
        el = _keyboard_in(pid, wake=wait > 0)
        if el is not None:
            break
    if (el is None or bundle in TERMINAL_APPS) and macos.secure_input():      # sudo, or an app that doesn't say
        return dict(kind="secret")
    if bundle in TERMINAL_APPS:            # some draw their own text and say nothing about it
        win = _attr(macos.AXUIElementCreateApplication(pid), "AXFocusedWindow")
        f = (_frame(el) if el is not None else None) or (_frame(win) if win is not None else None)
        return dict(kind="text", frame=f, name="", bundle_id=bundle, pid=pid, type=None, one_line=True) if f else {}
    if el is None and bundle in HIDDEN_FIELD_APPS:    # it hides its insides: only a wand click says where
        win = _attr(macos.AXUIElementCreateApplication(pid), "AXFocusedWindow")
        return dict(kind="text", blind=True, frame=None, window=_frame(win) if win is not None else None,
                    name="", bundle_id=bundle, pid=pid, type=None, one_line=True)
    if el is None:
        return {}
    if _text(_attr(el, "AXSubrole")) == "AXSecureTextField":
        return dict(kind="secret")
    if _role(el) not in TEXT_INPUT_ROLES:  # a page you write in (a mail, a document) is named by its outer part
        el = _attr(el, "AXHighestEditableAncestor")
        f = _frame(el) if el is not None else None
        return dict(kind="text", frame=f, name=_name(el), bundle_id=bundle, pid=pid, type=None, one_line=False, before=_before(el)) if f else {}
    if not (_settable(el, "AXValue") or _settable(el, "AXSelectedText")):
        return {}
    got = _describe(el)
    return dict(got, kind="text", type=got.get("type"), one_line=got.get("one_line", True), bundle_id=bundle, before=_before(el)) \
        if got.get("kind") in ("text", "number") else {}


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


def _field_of(el, up=6):
    """The whole field that el is a part of: the date around its day, the number field around its arrows."""
    node = el
    for _ in range(up):
        if node is None or _role(node) in EDGES:
            break
        if _role(node) in DATES or (node != el and _role(node) == "AXList" and _listbox(node)) or (_role(node) == "AXTextField" and node != el and _role(el) == "AXIncrementor"):
            return node
        node = _attr(node, "AXParent")
    return el


def _listbox(el):
    """A list that takes the keyboard, to choose one or several from (<select multiple>), not just any list."""
    kids = _attr(el, "AXChildren") or []
    return bool(kids) and _role(kids[0]) == "AXStaticText" and _settable(el, "AXFocused") \
        and _attr(kids[0], "AXSelected") is not None and "AXPress" in (AXUIElementCopyActionNames(kids[0], None)[1] or ())


def _dropped_down(el, max_nodes=1500, max_s=0.3):
    """Is this list a drop-down some control on the page has open? Its rows just want a click."""
    if _settable(_attr(el, "AXChildren")[0], "AXSelected"):
        return False                       # Safari: only a real list says this
    while el is not None and _role(el) != "AXWebArea":
        el = _attr(el, "AXParent")
    todo, seen, t = [el] if el is not None else [], 0, time.time()
    while todo and seen < max_nodes and time.time() - t < max_s:
        node = todo.pop()
        seen += 1
        if _role(node) in ("AXPopUpButton", "AXComboBox", "AXMenuButton", "AXButton") and _attr(node, "AXExpanded"):
            return True
        todo.extend(_attr(node, "AXChildren") or [])
    return bool(todo)                      # too big a page to be sure


def _file(el):
    return _text(_attr(el, "AXSubrole")) == "AXFileUploadButton" or bool(_in_page(el) and NO_FILE.search(_name(el)))


def _in_page(el, up=40):
    while el is not None and up:
        if _role(el) == "AXWebArea":
            return True
        el, up = _attr(el, "AXParent"), up - 1
    return False


def _parts(el, max_nodes=40) -> list:
    """[(what, part)] of a web date or time field, in order."""
    found, todo, seen = [], [el], 0
    while todo and seen < max_nodes:
        node = todo.pop()
        seen += 1
        if _role(node) == "AXIncrementor":
            found.append(node)
            continue
        todo.extend(reversed(list(_attr(node, "AXChildren") or [])))
    own, out = _name(el), []
    for p in found:
        name = _name(p)
        if own and name.endswith(own):
            name = name[:-len(own)]        # Chrome adds the field's own name: "Day Birthday"
        out.append((next((k for k, r in PARTS if re.search(r, name, re.I)), None if name.strip() else "ampm"), p))
    kinds = {k for k, _ in out}            # an app's date picker has arrows with no name: not parts
    return out if None not in kinds and kinds - {"ampm"} else []


def _num(v):
    try:
        v = float(v)
        return v if abs(v) < 1e15 else None
    except (TypeError, ValueError):
        return None


def _half(part):
    """A or P: what an AM/PM part says, or None."""
    said = re.match(r"\s*([ap])\.?\s?m", _text(_attr(part, "AXValueDescription")) or "", re.I)
    return said[1].upper() if said else None


def _when(el) -> dict:
    """A date or time field: its kind, and its value as text (2026-12-24T09:45)."""
    v = _attr(el, "AXValue")
    parts = _parts(el)
    if not parts:
        if not _settable(el, "AXValue") or not hasattr(v, "timeIntervalSince1970"):
            return {}
        has = int(_num(_attr(el, "AXDateTimeComponents")) or 0xEC)         # an app's own date picker
        kind = "time" if not has & 0xE0 else "datetime" if has & 0xC else "date"
        at = dt.datetime.fromtimestamp(v.timeIntervalSince1970()).isoformat()[:16]
        return dict(kind=kind, value=at[11:] if kind == "time" else at[:10] if kind == "date" else at)
    got = {k: _num(_attr(p, "AXValue")) for k, p in parts}
    kind = "week" if "week" in got else "time" if "year" not in got else "datetime" if "hour" in got else "date" if "day" in got else "month"
    if not all(v for k, v in got.items() if k in ("day", "month", "year", "week")):
        return dict(kind=kind, value=None)
    n = {k: int(v or 0) for k, v in got.items()}
    hour, clock = n.get("hour", 0), None
    half = next((_half(p) for k, p in parts if k == "ampm"), "")
    if half:
        hour = hour % 12 + (12 if half == "P" else 0)
    if half is not None and n.get("hour", 0) + n.get("minute", 0):
        clock = "%02d:%02d" % (hour, n.get("minute", 0))
    if kind == "time":                 # an empty one reads as 00:00
        return dict(kind=kind, value=clock)
    if kind == "datetime":
        return dict(kind=kind, value="%04d-%02d-%02d" % (n["year"], n["month"], n["day"]) + (f"T{clock}" if clock else ""))
    return dict(kind=kind, value="%04d-W%02d" % (n["year"], n["week"]) if kind == "week" else
                "%04d-%02d-%02d" % (n["year"], n["month"], n.get("day", 1)) if kind != "month" else "%04d-%02d" % (n["year"], n["month"]))


def _wants(el, name) -> dict:
    """What a one-line field wants. sure: it can't be ordinary words."""
    by_type = _text(_attr(el, "AXRoleDescription")) or ""          # "email field": the page says so itself
    for hint in (by_type, name, _text(_attr(el, "AXPlaceholderValue"), 80) or "", re.sub(r"[-_]", " ", _text(_attr(el, "AXDOMIdentifier"), 60) or "")):
        if hint is not by_type and WORDY.search(re.sub(r"(?i)user ?name", "", hint)):
            break
        t = next((t for t, r in TYPES if re.search(r, hint, re.I)), None)
        if t:
            return dict(type=t, sure=hint is by_type or bool(SURE.fullmatch(hint)))
    return dict(type=None)


def _describe(el) -> dict:
    global _held
    arrow = el is not None and _text(_attr(el, "AXSubrole")) in ("AXIncrementArrow", "AXDecrementArrow")
    el = _field_of(_attr(el, "AXParent") if arrow else el) if el is not None else None
    for _ in range(4):
        if el is None:
            return {}
        role, sub = _role(el), _text(_attr(el, "AXSubrole"))
        if role in TEXT_INPUT_ROLES:
            kind = None if sub == "AXSecureTextField" else "text"
        elif role == "AXButton":
            kind = "switch" if sub == "AXSwitch" else "file" if _file(el) else None
            if kind is None:
                return {}
        else:
            kind = MENUS.get(role) or {"AXCheckBox": "switch", "AXSwitch": "switch", "AXRadioButton": "radio", "AXSlider": "slider",
                                       "AXIncrementor": "number", "AXColorWell": "color"}.get(role)
            if role in DATES:
                kind = "date"
            elif role == "AXList":
                if not _listbox(el) or _dropped_down(el):
                    return {}
                kind = "list"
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
    out = dict(kind=kind, frame=f, name=_name(el), bundle_id=_bundle(el), pid=AXUIElementGetPid(el, None)[1],
               arrow=arrow)                # a little up or down arrow: a pinch still clicks it
    if kind == "slider":
        out.update(value=_num(_attr(el, "AXValue")), lo=_num(_attr(el, "AXMinValue")), hi=_num(_attr(el, "AXMaxValue")))
        if None in (out["value"], out["lo"], out["hi"]) or out["hi"] <= out["lo"]:
            return {}
    elif kind == "switch":
        out["on"] = _attr(el, "AXValue") in (1, True, "1")
    elif kind == "date":
        w = _when(el)
        if not w:
            return {}
        out.update(w)
    elif kind == "color":
        if not _settable(el, "AXValue"):   # Safari and apps have only their own colour panel
            return {}
        out["value"] = None
    elif kind == "text" and role == "AXTextField" and any(_role(k) == "AXIncrementor" for k in _attr(el, "AXChildren") or []):
        kind = "number"                    # Safari
    elif kind == "text":
        out.update(_wants(el, out["name"]) if role in ("AXTextField", "AXComboBox") else dict(type=None))
        out["one_line"] = role != "AXTextArea"
    if kind == "number":
        lo, hi = _num(_attr(el, "AXMinValue")), _num(_attr(el, "AXMaxValue"))
        real = lo is not None and hi is not None and hi > lo
        out.update(kind=kind, value=_num(_attr(el, "AXValue")), lo=lo if real else None, hi=hi if real else None)
    _held = (time.time(), el, out["kind"])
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
                        or _role(el) == "AXRadioButton" and _attr(el, "AXValue") in (1, True, "1")
                        or bool(menu is None and _attr(el, "AXSelected"))))
    _options = (time.time(), found, menu)
    return dict(id=_options[0], options=out, box=_frame(menu) if menu is not None else None) if found else {}


def _items(menu) -> list:
    """What can be chosen in a menu: in a web list with groups, what's inside each group."""
    out = []
    for k in _attr(menu, "AXChildren") or []:
        inner = [x for x in _attr(k, "AXChildren") or [] if _role(x) == "AXMenuItem"]
        out.extend(inner or [k])
    return out


def _menus(pid):
    """What is at three heights of every menu window this app has on screen: a menu, or None
    if it couldn't be read. Chrome leaves the windows of closed panels behind, unseen: what's
    found there is the page (or another app) below, and they don't count."""
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0) or []:
        if w.get("kCGWindowLayer") != MENU_LEVEL or w.get("kCGWindowOwnerPID") != pid:
            continue
        b = w["kCGWindowBounds"]
        for y in (12, b["Height"] / 2, b["Height"] - 12):
            err, hit = AXUIElementCopyElementAtPosition(macos._SYSTEM, b["X"] + b["Width"] / 2, b["Y"] + y, None)
            if err != 0 or hit is None:
                yield None
                continue
            for _ in range(40):
                role = _role(hit)
                if role in ("AXMenu", "AXWindow", "AXApplication", None):
                    break
                hit = _attr(hit, "AXParent")
            if role == "AXMenu":
                yield hit
            elif role is None:
                yield None


def _menu_open(pid) -> bool:
    return any(True for _ in _menus(pid))


def _find_menu(el):
    """The menu a control just opened: what's on screen, or its own, or one made by a web page."""
    menu = next((m for m in _menus(AXUIElementGetPid(el, None)[1]) if m is not None), None)
    if menu is not None:
        return menu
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
    if kind == "list":
        return _list(None, _attr(el, "AXChildren") or [])
    _, pid = AXUIElementGetPid(el, None)
    end = time.time() + wait
    while True:
        # a menu bar's menus are always there to read: wait until it's really open
        menu = _find_menu(el) if _role(el) != "AXMenuBarItem" or _menu_open(pid) else None
        if menu is not None:
            got = _list(menu, _items(menu))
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
    return time.time() - n < 0.6 or _menu_open(AXUIElementGetPid(_options[1][0][0], None)[1])


def _before_choice(el):
    """How a list, radio group or drop-down was, for undo. A menu that does things has nothing
    ticked: that's for the app's own undo."""
    if _held is None:
        return None
    ctl, kind = _held[1:]
    pid = AXUIElementGetPid(ctl, None)[1]
    if kind == "list":
        if _last and _last[1] == "rows" and _last[2] == ctl and _last[4:] == (_held[0],):
            return _last               # ticking several: back to how it all was
        return (pid, "rows", ctl, [bool(_attr(k, "AXSelected")) for k in _attr(ctl, "AXChildren") or []], _held[0])
    if kind == "radio":
        on = next((e for e, _ in _options[1] if _attr(e, "AXValue") in (1, True, "1")), None)
        return (pid, "press", on, True) if on is not None else None
    if kind == "choice":
        now = _text(_attr(ctl, "AXValue"), 80) or next((name for e, name in _options[1] if _attr(e, "AXMenuItemMarkChar")), None)
        return (pid, "choice", ctl, now if now in [name for _, name in _options[1]] else None)
    return None


def choose(n, i, name) -> dict:
    """Press an option, if it's still there and still the same. One that opens a further
    menu gives its options instead."""
    if _options[0] != n or not 0 <= i < len(_options[1]):
        return {}
    global _last
    el, was = _options[1][i]
    if was != name or not still_open(n):
        return {}
    _last = _before_choice(el)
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
            if _menu_open(pid) and _front() == pid:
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


# ---------------------------------------------------------------- back, forward, undo
GO = {"back": re.compile(r"(go )?back|voltar|retroceder|recuar|para tr[aá]s|atr[aá]s|ir atr[aá]s|pr[eé]c[eé]dente?|retour|zur[uü]ck|indietro", re.I),
      "forward": re.compile(r"(go )?forward|avan[cç]ar|para a frente|adelante|ir adelante|suivante?|avancer|vorw[aä]rts|avanti", re.I)}
_last = None                           # what undo would put back: (app, what, element, how it was)


def go(way) -> dict:
    """Back or forward with the front app's own menu item, so any keyboard layout will do.
    {done} or {none: True} when there's nowhere to go or the app has no such thing."""
    global _last
    pid = _front()
    bar = _attr(macos.AXUIElementCreateApplication(pid), "AXMenuBar") if pid else None
    t = time.time()
    for top in (_attr(bar, "AXChildren") or [])[1:] if bar is not None else []:
        for menu in _attr(top, "AXChildren") or []:
            for item in (_attr(menu, "AXChildren") or [])[:40]:
                if GO[way].fullmatch(_text(_attr(item, "AXTitle")) or "") or \
                        _text(_attr(item, "AXIdentifier")) == f"go{way.capitalize()}:":
                    if _attr(item, "AXEnabled") is False or AXUIElementPerformAction(item, "AXPress") not in PRESSED:
                        return dict(none=True)
                    _last = (pid, "go", None, "forward" if way == "back" else "back")
                    return dict(done=True)
        if time.time() - t > 1.5:
            break
    return dict(none=True)


def app_undo() -> dict:
    """⌘Z, with the key that types a z on this keyboard: on a French one, the usual key is a W."""
    from AppKit import NSEvent
    if _front() is None:
        return {}
    for code in (6, 16, 13, *range(51)):
        e = Quartz.CGEventCreateKeyboardEvent(None, code, True)
        Quartz.CGEventSetFlags(e, 0)
        if str(NSEvent.eventWithCGEvent_(e).charactersIgnoringModifiers() or "").lower() == "z":
            macos.key(code, cmd=True)
            return dict(done=True)
    return {}


def undo() -> dict:
    """Put back what was changed last here: a switch, slider, number, date, choice, or going back.
    {} when that isn't possible."""
    global _held, _last
    was, _last = _last, None
    if was is None or _front() != was[0]:
        return {}
    what, el, old = was[1:4]
    if what == "go":
        got = go(old)
        _last = None
        return got
    if old is None or _role(el) is None:
        return {}
    if what == "rows":
        rows = [k for k in _attr(el, "AXChildren") or []]
        done = len(rows) == len(old)
        for k, on in zip(rows, old) if done else ():
            if bool(_attr(k, "AXSelected")) != on:
                done = AXUIElementPerformAction(k, "AXPress") in PRESSED and done
                time.sleep(0.05)
        return dict(done=done)
    if what == "press":                # the radio button that was on
        return dict(done=AXUIElementPerformAction(el, "AXPress") in PRESSED)
    _held = (time.time(), el, what)
    n = _held[0]
    if what in ("choice", "menu"):
        AXUIElementSetMessagingTimeout(el, 0.4)
        AXUIElementPerformAction(el, "AXPress")
        got = options(n)
        i = next((i for i, o in enumerate(got.get("options", [])) if o["name"] == old), None)
        done = i is not None and bool(choose(got["id"], i, old).get("done"))
        if got and not done:
            close(got["id"])
    else:
        done = set_value(n, old)
    _last = None
    return dict(done=done)


def alive(n) -> bool:
    return _held is not None and _held[0] == n and _role(_held[1]) is not None


def focus(n) -> bool:
    """Bring the held control's window to the front and the keyboard to it."""
    if not alive(n):
        return False
    el = _held[1]
    pid = AXUIElementGetPid(el, None)[1]
    w = _attr(el, "AXWindow")
    if w is not None:
        AXUIElementPerformAction(w, "AXRaise")
    if _front() != pid:
        AXUIElementSetAttributeValue(macos.AXUIElementCreateApplication(pid), "AXFrontmost", True)
        end = time.time() + 1.0
        while _front() != pid and time.time() < end:
            time.sleep(0.04)
    _keyboard_to(el)
    return _front() == pid


def _keyboard_to(el) -> bool:
    """Web dates take the keyboard in their first part, not as a whole."""
    parts = _parts(el) if _role(el) in DATES else []
    el = parts[0][1] if parts else el
    if AXUIElementSetAttributeValue(el, "AXFocused", True) != 0:
        return False
    time.sleep(0.12)
    return _role(el) == "AXList" or _attr(el, "AXFocused") is not False      # a list hands it to one of its rows


def _type(el, text, pid, clear=False, panel=False) -> bool:
    """Type into one part of a field, only while it has the keyboard. panel: a file window, which
    macOS runs outside the app, so the keys can't be sent to the app itself."""
    AXUIElementSetAttributeValue(el, "AXFocused", True)
    time.sleep(0.06)
    if _front() != pid or _attr(el, "AXFocused") is False:
        return False
    if clear:
        macos.key(0, cmd=True)             # select all
        time.sleep(0.03)
    for ch in text:
        for down in (True, False):
            e = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
            Quartz.CGEventKeyboardSetUnicodeString(e, 1, ch)
            Quartz.CGEventSetFlags(e, 0)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, e) if panel else Quartz.CGEventPostToPid(pid, e)
        time.sleep(0.015)
    return True


def _set_when(el, value, pid) -> bool:
    parts = _parts(el)
    date, _, clock = value.partition("T") if "T" in value else ("", "", value) if ":" in value else (value, "", "")
    if not parts:
        now = dt.datetime.fromtimestamp(_attr(el, "AXValue").timeIntervalSince1970())
        if date:
            now = now.replace(**dict(zip(("year", "month", "day"), map(int, date.split("-")))))
        if clock:
            now = now.replace(hour=int(clock[:2]), minute=int(clock[3:5]), second=0)
        new = NSDate.dateWithTimeIntervalSince1970_(now.timestamp())
        AXUIElementSetAttributeValue(el, "AXValue", new)
        time.sleep(0.05)
        got = _attr(el, "AXValue")
        return got is not None and abs(got.timeIntervalSince1970() - now.timestamp()) < 60
    want = {}
    if "W" in date:
        want = dict(year=int(date[:4]), week=int(date[6:]))
    elif date:
        want = dict(zip(("year", "month", "day"), map(int, date.split("-"))))
    half = any(k == "ampm" for k, _ in parts)
    if clock:
        h = int(clock[:2])
        want.update(hour=(h - 1) % 12 + 1 if half else h, minute=int(clock[3:5]), second=0, ampm="P" if h >= 12 else "A")
    if not focus(_held[0]):
        return False

    def right(k, p):
        return _half(p) in (want[k], None) if k == "ampm" else _num(_attr(p, "AXValue")) == want[k]
    for again in (False, True):            # Safari can miss a key
        for k, p in parts:
            if k not in want or (again and right(k, p)):
                continue
            if not _type(p, want[k] if k == "ampm" else f"{want[k]:04d}" if k == "year" else f"{want[k]:02d}", pid):
                return False
            end = time.time() + 0.4        # let it take the last digit before the next part
            while not right(k, p) and time.time() < end:
                time.sleep(0.03)
        time.sleep(0.2)
        if all(right(k, p) for k, p in parts if k in want):
            return True
    return False


def _set_color(el, value) -> bool:
    """Chrome: its colour panel has a box each for red, green and blue."""
    rgb = [int(value[i:i + 2], 16) for i in (1, 3, 5)]
    if not focus(_held[0]):
        return False
    pid = AXUIElementGetPid(el, None)[1]

    def boxes():
        return [b for k in _attr(el, "AXChildren") or [] for b in _inside(k)[0] if _role(b) == "AXTextField"]
    if len(boxes()) != 3:                  # else its panel is open already
        AXUIElementSetMessagingTimeout(el, 0.5)
        AXUIElementPerformAction(el, "AXPress")
        end = time.time() + 2.5
        while len(boxes()) != 3 and time.time() < end:
            time.sleep(0.1)
        time.sleep(0.3)                    # it takes the keys a moment after it's shown
    three = boxes()
    done = len(three) == 3 and all(_type(b, str(v), pid, clear=True) for b, v in zip(three, rgb))
    time.sleep(0.15)
    if _front() == pid:
        macos.key(macos.KEY_RETURN if done else 53)
        time.sleep(0.3)
    got = re.findall(r"[\d.]+", _text(_attr(el, "AXValue")) or "")
    return done and len(got) >= 3 and all(abs(float(g) * 255 - v) < 2 for g, v in zip(got, rgb))


def find_file(n, text) -> bool:
    """Open the held field's file window and search it for what was said."""
    text = " ".join(text.split())
    if not text or not alive(n) or _held[2] != "file" or not focus(n):
        return False
    el = _held[1]
    pid = AXUIElementGetPid(el, None)[1]
    app = macos.AXUIElementCreateApplication(pid)
    before = _attr(app, "AXFocusedUIElement")
    AXUIElementSetMessagingTimeout(el, 0.5)
    AXUIElementPerformAction(el, "AXPress")
    end = time.time() + 4
    while time.time() < end:
        time.sleep(0.3)
        now = _attr(app, "AXFocusedUIElement")
        if now is None or now == before or _front() != pid:
            continue
        if _text(_attr(now, "AXSubrole")) == "AXSearchField" and not _in_page(now):
            _type(now, text, pid, clear=True, panel=True)
            time.sleep(0.3)
            return normalize(_text(_attr(now, "AXValue")) or "") == normalize(text)
        if not _in_page(now):
            macos.key(3, cmd=True)         # ⌘F: the file window's own search
    return False


def set_value(n, value) -> bool:
    """Set the held switch, slider, number, date, time or colour. True only when it took."""
    global _last
    if _held is None or _held[0] != n:
        return False
    el, kind = _held[1:]
    if kind == "switch":
        old = _attr(el, "AXValue") in (1, True, "1")
    elif kind == "color":
        rgb = re.findall(r"[\d.]+", _text(_attr(el, "AXValue")) or "")[:3]
        old = "#" + "".join(f"{round(float(v) * 255):02x}" for v in rgb) if len(rgb) == 3 else None
    else:
        old = _when(el).get("value") if _role(el) in DATES else _num(_attr(el, "AXValue"))
    done = _set_value(n, value)
    if _last is None or _last[4:] != (n,):             # nudged step by step: back to the start
        _last = (AXUIElementGetPid(el, None)[1], kind, el, old, n)
    return done


def _set_value(n, value) -> bool:
    el, kind = _held[1:]
    pid = AXUIElementGetPid(el, None)[1]
    if kind in ("date", "time", "datetime", "month", "week"):
        return _set_when(el, value, pid)
    if kind == "color":
        return _set_color(el, value)
    if kind == "number":
        value = float(value)
        text = str(int(value)) if value.is_integer() else repr(value)
        if _settable(el, "AXValue"):
            AXUIElementSetAttributeValue(el, "AXValue", text)
            time.sleep(0.15)
            if _num(_attr(el, "AXValue")) == value:
                return True
            if focus(n) and _type(el, text, pid, clear=True):
                time.sleep(0.15)
            return _num(_attr(el, "AXValue")) == value
    if kind == "switch":
        on = _attr(el, "AXValue") in (1, True, "1")
        return on == bool(value) or AXUIElementPerformAction(el, "AXPress") in PRESSED
    before = _attr(el, "AXValue")
    lo, hi = _num(_attr(el, "AXMinValue")), _num(_attr(el, "AXMaxValue"))
    near = 0.001 if kind == "number" or lo is None or hi is None else (hi - lo) * 0.005
    now = before
    for v in (float(value), str(int(value)) if float(value).is_integer() else str(value)) if kind == "slider" else ():
        AXUIElementSetAttributeValue(el, "AXValue", v)             # Safari wants it as text
        time.sleep(0.1)
        now = _attr(el, "AXValue")
        if _num(now) is not None and abs(_num(now) - value) <= near:
            return True
    try:
        if abs(float(now) - value) <= near:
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
                             "AXColorWell"} | DATES
SUBMIT = re.compile(r"^(submit|send|save|continue|next|done|ok|sign up|sign in|log in|register|create( account)?|apply|"
                    r"enviar|guardar|gravar|continuar|seguinte|concluir|entrar|iniciar sessao|iniciar sessão|registar|"
                    r"criar( conta)?|aplicar)$", re.I)
EDGES = {"AXWebArea", "AXWindow", "AXSheet", "AXApplication"}
NEAR = 320                             # pt: a field further down than this is another part of the page,
FAR = 700                              # unless it looks like the same form (see _same_form)
# boxes where Return is what you want: a search, a comment under a post, a chat
ALONE = re.compile(r"^\W*(search|find|filter|procur|buscar|filtr)|\bsearch\b|pesquis|comment|\breply\b|\bchat|\bask\b|message|"
                   r"newsletter|subscribe|coment[aá]|\bresponder\b|mensage", re.I)
STOPS = re.compile(r"search|\bgo\b|post|publish|subscribe|reply|comment|pesquis|procur|buscar|publicar|subscrever|responder|comentar", re.I)


def next_field(send=True) -> dict:
    """Move on in a form: {moved: frame, name} to the next field, {last: True} on the last one
    ({pressed: name} when its button was pressed, never without send), or {} when this isn't a form."""
    global _moved_to
    pid = _front()
    el = _keyboard_in(pid) if pid else None
    el = _field_of(el) if el is not None else None           # the keyboard is in the day of a date
    role = _role(el) if el is not None else None
    if el is None or not _is_field(el, role):
        return {}
    if (role == "AXSearchField" or _text(_attr(el, "AXSubrole")) == "AXSearchField") and el != _moved_to:
        return {}                      # a search box, unless the form itself led here
    chat = role == "AXTextArea" and macos.CHAT_BOX.search(_name(el))
    if chat and re.search(r"\bbody\b", _name(el), re.I):
        return {}                      # a mail
    # the smallest part of the page around this field that has other fields too, then one
    # level more at a time while the fields stay close together
    box, fields, buttons, order, t = el, [], [], [], time.time()
    for _ in range(14):
        if time.time() - t > 1.2:
            break
        up = _attr(box, "AXParent")
        if up is None or _role(up) == "AXApplication":
            break
        got, btn, line = _inside(up)
        if len(got) > len(fields) and el in got:
            fields, buttons, order = got, btn, line
        box = up
        sub = _text(_attr(up, "AXSubrole")) or ""
        if _role(up) in EDGES or sub.startswith("AXLandmark") or sub == "AXForm":
            break
    if len(fields) < 2 or el not in fields:
        return {}
    i, f = fields.index(el), _frame(el)
    alone = (chat or ALONE.search(_name(el))) and not any(
        _role(o) in ("AXTextField", "AXComboBox") and _lined_up(f, _frame(o)) and _close(f, _frame(o))
        and not ALONE.search(_name(o)) for o in fields if o != el)
    if chat and alone:
        return {}                      # a chat. "Message" under a name and an email is part of a form
    win = _attr(el, "AXWindow")
    win = _frame(win) if win is not None else None
    group = _attr(el, "AXParent") if role == "AXRadioButton" else None
    for nxt in fields[i + 1:]:
        g = _frame(nxt)
        if group is not None and _role(nxt) == "AXRadioButton" and _attr(nxt, "AXParent") == group:
            continue                   # one question, several buttons
        if g and win and (g[0] + g[2] <= win[0] or g[0] >= win[0] + win[2]):
            continue                   # tucked away beside the page: a trap for spam robots
        if not g or not f:
            break
        unseen = g[3] <= 3             # scrolled out of sight
        if unseen:
            if alone or _sends_between(order, el, nxt):
                break
            f, g = _bring(el, nxt)
            if not g or g[3] <= 3:
                continue               # it's hidden, not out of sight
            if not f or f[3] <= 3:     # more than a screen away
                AXUIElementPerformAction(el, "AXScrollToVisible")
                f = None
                break
        if (g[1] - f[1] - f[3] > NEAR or g[1] + g[3] < f[1]) and not _same_form(el, f, nxt, g, order):
            if unseen:
                AXUIElementPerformAction(el, "AXScrollToVisible")      # back to where you were
            break
        AXUIElementPerformAction(nxt, "AXScrollToVisible")
        if _keyboard_to(nxt):
            _moved_to = nxt
            return dict(moved=_frame(nxt) or g, name=_name(nxt))
    f = f or _frame(el)
    if i == 0 and not any(_close(f, _frame(o)) for o in fields[1:]):
        return {}                      # a field on its own
    if role in ("AXTextField", "AXComboBox"):
        return dict(last=True)         # Return submits
    for b in buttons if send else ():  # Return would only add a line here: use the form's own button
        g = _frame(b)
        if g and f and -4 <= g[1] - f[1] <= f[3] + NEAR and SUBMIT.match(_name(b) or "") and _attr(b, "AXEnabled") is not False:
            return dict(last=True, pressed=_name(b)) if AXUIElementPerformAction(b, "AXPress") in PRESSED else dict(last=True, stuck=True)
    return dict(last=True, stuck=True)


def _lined_up(a, b):
    return bool(a and b) and (abs(a[0] - b[0]) < 40 or abs(a[2] - b[2]) < 40)


def _same_form(el, f, nxt, g, order) -> bool:
    """The next field is far down, or at the top of a second column: is it still the same form?
    Both have a name, they line up, and no button that sends something is in between."""
    if not (_in_page(el) and _in_page(nxt)) or any(not _name(o) or ALONE.search(_name(o)) or _role(o) == "AXSearchField" or
                                                   _text(_attr(o, "AXSubrole")) == "AXSearchField" for o in (el, nxt)):
        return False
    if g[1] > f[1]:
        ok = g[1] - f[1] - f[3] <= FAR and abs(g[0] - f[0]) < 40
    else:
        ok = f[1] - g[1] <= FAR and g[0] >= f[0] + f[2] - 4 and abs(g[2] - f[2]) < 40
    return ok and not _sends_between(order, el, nxt)


def _sends_between(order, el, nxt) -> bool:
    return any(_role(b) == "AXButton" and (SUBMIT.match(_name(b)) or STOPS.search(_name(b)))
               for b in order[order.index(el) + 1:order.index(nxt)])


def _bring(el, nxt):
    """Scroll nxt into view, and wait until the page stands still: (frame of el, frame of nxt)."""
    AXUIElementPerformAction(nxt, "AXScrollToVisible")
    t, was, g = time.time(), None, None
    while time.time() - t < 0.9:
        time.sleep(0.08)
        g = _frame(nxt)
        if g and g[3] > 3 and g == was:
            break
        was = g
    return _frame(el), g


def _is_field(el, role):
    return role in FIELDS or (role == "AXList" and _listbox(el)) or (role == "AXButton" and
                                                                      (_text(_attr(el, "AXSubrole")) == "AXSwitch" or _file(el)))


def _close(a, b):
    return bool(a and b) and a[3] > 3 and b[3] > 3 and abs(a[1] - b[1]) < NEAR


def _inside(box, max_nodes=1500, max_s=0.6):
    """(fields, buttons, both together) inside, in reading order."""
    fields, buttons, order, todo, seen, t = [], [], [], [box], 0, time.time()
    while todo and seen < max_nodes and time.time() - t < max_s:
        node = todo.pop()
        seen += 1
        role = _role(node)
        if _is_field(node, role):
            f = _frame(node)
            # Chrome makes what is scrolled out of sight 1 pt high
            if f and f[2] > 3 and (f[3] > 3 or (f[3] > 0 and _in_page(node))) and _attr(node, "AXEnabled") is not False:
                fields.append(node)
                order.append(node)
            continue
        if role == "AXButton":
            buttons.append(node)
            order.append(node)
            continue
        if role in ("AXMenuBar", "AXToolbar", "AXMenu"):
            continue
        todo.extend(reversed(list(_attr(node, "AXChildren") or [])[:300]))
    return fields, buttons, order
