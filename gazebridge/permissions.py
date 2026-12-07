"""macOS permissions: looking is silent, asking only ever happens from a click.

`status()` never makes macOS show anything. `ask()` is called by the welcome guide, for
one permission at a time, or when you switch on something that needs the camera."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

KINDS = ("microphone", "accessibility", "input", "camera", "screen")
# What macOS calls them, to clear an old answer
SERVICES = dict(microphone="Microphone", accessibility="Accessibility", input="ListenEvent",
                camera="Camera", screen="ScreenCapture")
BUNDLE = "app.gazebridge.mac"

_fresh: dict = {}          # granted while running, which this process can't see by itself
_checking = threading.Lock()


def _av(kind):
    import AVFoundation
    return AVFoundation.AVMediaTypeVideo if kind == "camera" else AVFoundation.AVMediaTypeAudio


def allowed(kind) -> bool | None:
    """True, False, or None when macOS was never asked (camera and microphone)."""
    try:
        if kind in ("camera", "microphone"):
            import AVFoundation
            s = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(_av(kind))
            return True if s == 3 else None if s == 0 else False
        if kind == "accessibility":
            from . import macos
            return macos.ax_trusted()
        import Quartz
        check = Quartz.CGPreflightScreenCaptureAccess if kind == "screen" else Quartz.CGPreflightListenEventAccess
        return bool(_fresh.get(kind) or check())
    except Exception:
        return None


def status() -> dict:
    return {k: allowed(k) for k in KINDS}


def look_again():
    """A running process keeps its first answer about the screen and the keyboard, so ask a
    new one. Slow (a fraction of a second): not for the main thread."""
    if not _checking.acquire(blocking=False):
        return
    try:
        out = subprocess.run([sys.executable, "-c",
                              "import Quartz as Q, json; print(json.dumps(dict(screen=bool("
                              "Q.CGPreflightScreenCaptureAccess()), input=bool(Q.CGPreflightListenEventAccess()))))"],
                             capture_output=True, text=True, timeout=10).stdout
        _fresh.update(json.loads(out))
    except Exception:
        pass
    finally:
        _checking.release()


def ask(kind, again=False, done=lambda: None):
    """Have macOS ask for one permission. `again`: it was asked before and still isn't
    allowed, so clear the old answer first. An entry left by an older copy of the app looks
    switched on in System Settings but doesn't count for this one."""
    if again and os.environ.get("GAZE_BRIDGE_APP"):
        subprocess.run(["/usr/bin/tccutil", "reset", SERVICES[kind], bundle_id()], capture_output=True, timeout=10)
    if kind in ("camera", "microphone"):
        import AVFoundation

        def answered(ok):            # PyObjC needs a None return for void blocks
            done()
        AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(_av(kind), answered)
    elif kind == "accessibility":
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
        AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
    else:
        import Quartz
        (Quartz.CGRequestScreenCaptureAccess if kind == "screen" else Quartz.CGRequestListenEventAccess)()


def bundle_id():
    import plistlib
    try:
        with open(os.path.join(os.environ["GAZE_BRIDGE_APP"], "Contents/Info.plist"), "rb") as f:
            return plistlib.load(f)["CFBundleIdentifier"]
    except Exception:
        return BUNDLE
