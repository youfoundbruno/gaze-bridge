"""Your iPhone through macOS iPhone Mirroring: the phone's screen is a Mac window,
so Gaze Bridge can open it, tap and swipe on it with your hand in the air, and drive
it by voice (home, app switcher, open <app>, type).

iPhone Mirroring keyboard shortcuts: Cmd-1 Home Screen, Cmd-2 App Switcher,
Cmd-3 Spotlight."""
from __future__ import annotations

import subprocess
import time

import Quartz as Q

BUNDLE = "com.apple.ScreenContinuity"
KEY_1, KEY_2, KEY_3 = 18, 19, 20
KEY_RETURN = 36


def _pid():
    from AppKit import NSRunningApplication
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE)
    return apps[0].processIdentifier() if apps and len(apps) else None


def running() -> bool:
    return _pid() is not None


def is_front() -> bool:
    from AppKit import NSWorkspace
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app is not None and str(app.bundleIdentifier()) == BUNDLE


def window_frame():
    """(x, y, w, h) of the mirrored phone, global top-left coordinates, or None."""
    pid = _pid()
    if pid is None:
        return None
    wins = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements,
                                        Q.kCGNullWindowID) or []
    best = None
    for w in wins:
        if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer", 0) != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        f = (b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0))
        if f[2] > 150 and f[3] > 250 and (best is None or f[2] * f[3] > best[2] * best[3]):
            best = f
    return best


def open_mirroring():
    """Launch or bring forward iPhone Mirroring (it connects to your locked iPhone)."""
    subprocess.Popen(["open", "-b", BUNDLE])


def _key(code, cmd=False):
    src = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
    for down in (True, False):
        e = Q.CGEventCreateKeyboardEvent(src, code, down)
        Q.CGEventSetFlags(e, Q.kCGEventFlagMaskCommand if cmd and down else 0)
        Q.CGEventPost(Q.kCGHIDEventTap, e)
        time.sleep(0.02)


def _ensure_front(timeout=6.0) -> bool:
    if is_front():
        return True
    open_mirroring()
    t = time.time()
    while time.time() - t < timeout:
        if is_front() and window_frame():
            time.sleep(0.4)
            return True
        time.sleep(0.15)
    return False


def home():
    if _ensure_front():
        _key(KEY_1, cmd=True)
        return "iPhone home screen"


def app_switcher():
    if _ensure_front():
        _key(KEY_2, cmd=True)
        return "iPhone app switcher"


def type_text(text: str):
    """Type Unicode text as keystrokes (works in the mirrored phone, where pasting
    depends on Universal Clipboard)."""
    src = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
    for i in range(0, len(text), 16):
        chunk = text[i:i + 16]
        for down in (True, False):
            e = Q.CGEventCreateKeyboardEvent(src, 0, down)
            Q.CGEventKeyboardSetUnicodeString(e, len(chunk), chunk)
            Q.CGEventPost(Q.kCGHIDEventTap, e)
        time.sleep(0.03)


def open_app(name: str):
    """Open an app on the iPhone through its Spotlight."""
    if not _ensure_front():
        return None
    _key(KEY_3, cmd=True)
    time.sleep(0.7)
    type_text(name)
    time.sleep(0.6)
    _key(KEY_RETURN)
    return f"opened {name} on iPhone"


# ------------------------------------------------------------------ air touch
class AirTouch:
    """Your hand as a finger on the mirrored phone: moving your index finger moves the
    pointer over the phone; pinch = touch down, move while pinched = swipe/drag,
    release = lift. Driven from the camera thread with pad coordinates (0..1)."""

    def __init__(self):
        self.down = False
        self.frame = None
        self.last = None
        self.src = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)

    def _pt(self, u, v):
        x, y, w, h = self.frame
        m = 0.06       # a little margin so the edges are reachable
        u = min(max((u - m) / (1 - 2 * m), 0), 1)
        v = min(max((v - m) / (1 - 2 * m), 0), 1)
        return x + u * w, y + v * h

    def _post(self, etype, p):
        e = Q.CGEventCreateMouseEvent(self.src, etype, p, Q.kCGMouseButtonLeft)
        Q.CGEventPost(Q.kCGHIDEventTap, e)

    def update(self, frame, tip, pinched):
        """frame: phone window or None (inactive); tip: (u, v) or None."""
        self.frame = frame
        if frame is None or tip is None:
            if self.down and self.last is not None:
                self._post(Q.kCGEventLeftMouseUp, self.last)
            self.down = False
            return
        p = self._pt(*tip)
        if pinched and not self.down:
            self._post(Q.kCGEventLeftMouseDown, p)
            self.down = True
        elif not pinched and self.down:
            self._post(Q.kCGEventLeftMouseUp, p)
            self.down = False
        elif self.last is None or abs(p[0] - self.last[0]) + abs(p[1] - self.last[1]) > 1.5:
            self._post(Q.kCGEventLeftMouseDragged if self.down else Q.kCGEventMouseMoved, p)
        self.last = p
