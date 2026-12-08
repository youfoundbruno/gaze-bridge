"""Gaze Bridge tracker: webcam eye tracking for macOS that remembers what you looked at.

Run it in Terminal (Terminal needs Camera, Accessibility and Screen Recording):

    .venv/bin/python -m gazebridge.tracker

Threads:
  main    menu bar app: glow, HUD pills, calibration, camera panel, onboarding (AppKit via Tk's loop)
  camera  webcam -> MediaPipe -> features -> model -> smoothing -> fixations
  worker  accessibility lookups + screenshot crops for fixations
  http    127.0.0.1:47800, used by the MCP server, gazectl and Shortcuts
"""
from __future__ import annotations

import argparse
import base64
import collections
import json
import os
import queue
import random
import secrets
import re
import threading
import time
import tkinter as tk
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from . import ai, devices, macos, permissions, pickers, speech
from .conditions import Conditions, judge, measure
from .confidence import Confidence
from .hands import PhoneGlance
from .lips import Lips
from .model import (faced, MAX_SPOTS, SAME_SPOT_CM, FixationDetector, HeadPointer, HeadRefine, MultiScreenModel,
                    OneEuro, features, stance, stances_apart)

HOME = Path(os.environ.get("GAZE_BRIDGE_HOME", Path.home() / ".gaze-bridge"))
CROPS = HOME / "crops"
CALIB_FILE = HOME / "calibration.npz"
MODEL_FILE = Path(__file__).resolve().parent.parent / "models" / "face_landmarker.task"
PORT = int(os.environ.get("GAZE_BRIDGE_PORT", "47800"))
OWN_PID = os.getpid()



def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class AXClient:
    """Accessibility lookups run in a separate helper process. Querying the system-wide
    element from a background thread crashes when the point lands on *our own* windows
    or menu bar (AppKit then runs on that thread); out-of-process it's always safe."""

    def __init__(self):
        self.proc, self.buf, self.n = None, b"", 0
        self.lock = threading.Lock()

    def start(self):
        import subprocess
        import sys
        self.buf = b""
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "gazebridge.axhelper", str(OWN_PID)],
            cwd=str(Path(__file__).resolve().parent.parent),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)

    def element_at(self, x, y, timeout=4.0) -> dict:
        return self.call({"x": x, "y": y}, timeout)

    def _answer(self, n, timeout) -> dict | None:
        """The answer to question n; late answers to older ones are skipped."""
        import select
        end = time.monotonic() + timeout
        while True:
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                a = json.loads(line)
                if a["id"] == n:
                    return a["answer"]
            if not select.select([self.proc.stdout], [], [], max(0, end - time.monotonic()))[0]:
                return None
            data = os.read(self.proc.stdout.fileno(), 1 << 16)
            if not data:
                return None
            self.buf += data

    def call(self, q: dict, timeout=4.0) -> dict:
        with self.lock:
            # A press may have worked even if no answer came: never press twice.
            for attempt in ((1,) if q.get("cmd") in ONCE else (1, 2)):
                if self.proc is None or self.proc.poll() is not None:
                    self.start()
                self.n += 1
                try:
                    self.proc.stdin.write(json.dumps({**q, "id": self.n}).encode() + b"\n")
                    a = self._answer(self.n, timeout)
                    if a is not None:
                        return a
                    if timeout < 2 and self.proc.poll() is None:     # in a hurry: it's slow, not stuck
                        break
                except (ValueError, KeyError, OSError):
                    pass
                self.proc.kill()
                self.proc = None
            return {"error": "accessibility lookup failed"}


ONCE = ("press", "use_element", "choose", "set_value", "next_field", "options", "find_file", "focus", "go", "undo", "place", "fix")
AX = AXClient()
VOICE = None
HANDS = None        # hands.Hands, for air writing and gestures
WRITER = None


# ====================================================================== state
class State:
    def __init__(self, args):
        self.args = args
        self.lock = threading.RLock()
        self.displays = macos.displays()
        self.asking = False            # the call sign is up and being recorded
        self.lips = Lips()
        self.speech = speech.Speech(log, args.whisper_model)
        self.keys_on = lambda: False   # the keys you hold or tap work
        self.signs = True              # call sign and thumbs also with Hand Control off, while Eye Control is on
        self.lip_check = False         # with the call sign, only sound from when your lips move counts
        self.moved_to = (0.0, None)    # when thumbs up or "next field" led to a field, and where it is
        self.picked = None             # what the wand selected: (when, "drag" | "word" | "line", from, to)
        self.undo = (0.0, None)        # when Gaze Bridge last changed a control, and in which app
        self.bounds: dict = {}         # display id -> (x, y, w, h) the saved dots belong to
        self.calibrating = False
        self.cam_id = None             # the camera chosen in the menu
        self.cam_again = False         # open the camera again: another one was chosen
        self.crops_until = 0.0         # an AI tool asked lately: keep a screenshot of each look
        self.model = MultiScreenModel()   # head pose -> screen, then eyes+head -> point
        self.calib_X: list = []        # explicit calibration samples
        self.calib_Y: list = []
        self.calib_G: list = []        # dot index, for leave-one-out error
        self.calib_D: list = []        # display id of each sample
        self.calib_S: list = []        # 0 = full calibration, 1.. = quick ones from other head positions
        self.click_X: collections.deque = collections.deque(maxlen=60)   # implicit samples
        self.click_Y: collections.deque = collections.deque(maxlen=60)
        self.click_D: collections.deque = collections.deque(maxlen=60)
        self.screen = None             # display id you're looking at
        self.head = (0.0, None)        # when the camera last saw your face, and how you held it
        self.head_out = 0.0            # cm outside the head positions seen in calibration
        self.conf = Confidence(args.element_radius, args.window_radius, args.conf_scale, args.guidance)
        self.cond = Conditions()       # light, glare, distance...: what keeps the camera from seeing you well
        self.last_hint = None
        self.selected = None           # what the glow shows as selected (for voice actions)
        self.calib_error = None
        self.filter = OneEuro(args.min_cutoff, args.beta)
        self.refine = HeadRefine(jump=args.jump_radius, gain=args.head_gain) if args.pointer == "hybrid" else None
        self.headptr = HeadPointer(gain=args.head_gain, range_x_deg=args.head_range,
                                   range_y_deg=args.head_range * 0.65) if args.pointer == "head" else None
        if self.headptr is not None:
            self.model.classifier.switch_ratio = 0.55   # stickier screen choice while you steer
        self.detector = FixationDetector(radius=args.fix_radius, min_ms=args.fix_ms)
        self.history: collections.deque = collections.deque(maxlen=400)
        self.pin = None
        self.gaze = None               # filtered (x, y)
        self.raw_gaze = None
        self.face = False
        self.fps = 0.0
        self.recent_samples: collections.deque = collections.deque(maxlen=12)
        self.collecting = None         # (dot_index, (x, y), display_id) while a dot is sampled
        self.cursor_mode = args.cursor  # off | fixation | follow
        self.scroll_on = args.gaze_scroll
        self.preview_png = None
        self.eyes_on = True            # Eye Control (Hand Control is HANDS.gestures)
        self.ais: list = []            # AI apps and tools found on this Mac
        self.ai = None                 # the one you talk to
        self.paused = False
        self.offered = None            # since when a quick calibration is offered
        self.cal_page = None           # since when the welcome guide waits for a thumbs up
        self.try_field = None          # where its practice field is, on screen
        self.stopped = False           # "Turn Off Camera": camera released, nothing runs
        self.cam_problem = None        # None | "cam_denied" | "cam_missing"
        self.phone = PhoneGlance()     # look down at the phone -> copy to (Universal) clipboard
        self.phone_on = args.phone_glance
        self.dictating = False         # the mode of the recording the wand started
        self.control = None            # (point, control) the wand pinched last
        self.choice = None             # the options that are up: control, id, options
        self.phone_mirror = False      # glance at the phone -> open iPhone Mirroring instead
        self.air_write = True          # hold right ⇧ to write in the air
        self.air_touch = args.air_touch  # hand = finger on the mirrored iPhone
        self.ignore_bundles = set(args.ignore_app)
        self.composer_bundles = set(args.composer_app)
        self.ui_queue: queue.Queue = queue.Queue()
        self.work_queue: queue.Queue = queue.Queue()
        self.gesture_queue: queue.Queue = queue.Queue()
        self.asked_end = self.answered = 0.0      # when a question went away, and when a thumb answered one
        self.last_cursor = None
        self.load()

    def gesture(self, ev):
        """From the camera thread. Scrolling that's still waiting becomes one bigger scroll."""
        q = self.gesture_queue
        if ev[0] == "scroll":
            with q.mutex:
                if q.queue and q.queue[-1][1][0] == "scroll":
                    q.queue[-1] = (time.time(), ("scroll", q.queue[-1][1][1] + ev[1]))
                    return
        q.put((time.time(), ev))

    def pointer_mode(self) -> bool:
        """The mouse pointer (or the wand), not your eyes, says what you mean."""
        return not self.eyes_on or self.camera_off() or self.wand_on() \
            or not (self.model.ready or self.headptr is not None or self.args.mouse_as_gaze)

    def asked(self) -> float | None:
        """Since when something is asked on screen that a thumb can answer."""
        return (VOICE.waiting() if VOICE is not None else None) or self.offered or self.cal_page

    def camera_off(self) -> bool:
        """Turned off, not allowed, or nothing needs it: the voice keys go by the keyboard and the mouse."""
        return (self.stopped or bool(self.cam_problem) or not self.camera_needed()) and not self.args.mouse_as_gaze

    def wand_on(self) -> bool:
        return HANDS is not None and HANDS.wand.on

    def say(self, key) -> str:
        from . import ui_native
        return ui_native.T(key)

    def keep_picked(self):
        """Our own ⌘C doesn't move the selection."""
        if self.picked:
            self.picked = (time.time(), *self.picked[1:])

    def picked_at(self, p):
        """[x, y, w, h] of what the wand selected, if this point is on it. Forgotten as soon as a key
        or a button is pressed, or something scrolls: the text may be elsewhere then."""
        if not self.picked:
            return None
        t, kind, a, b = self.picked
        if min(macos.acted_age(), macos.scrolled_age()) < time.time() - t - 0.3:
            return None
        if kind != "drag":
            w = 70 if kind == "word" else 400
            return [a[0] - w, a[1] - 14, 2 * w, 28] if abs(p[0] - a[0]) <= w and abs(p[1] - a[1]) <= 14 else None
        (x0, y0), (x1, y1) = (a, b) if (a[1], a[0]) <= (b[1], b[0]) or abs(a[1] - b[1]) < 14 and a[0] <= b[0] else (b, a)
        if abs(y1 - y0) < 14:
            lo, hi = sorted((x0, x1))
            inside = lo - 10 <= p[0] <= hi + 10 and abs(p[1] - (y0 + y1) / 2) <= 18
        else:                                # several lines: from here to the end, and up to there
            lo, hi = sorted((x0, x1))
            inside = y0 - 12 <= p[1] <= y1 + 12 and (p[1] > y0 + 12 or p[0] >= x0 - 10) and (p[1] < y1 - 12 or p[0] <= x1 + 10)
        return [lo - 4, min(y0, y1) - 12, max(hi - lo, 8) + 8, abs(y1 - y0) + 24] if inside else None

    def wand_click(self, within=120.0):
        """Where the wand last clicked, if it was recent."""
        lc = HANDS.wand.last_click if HANDS is not None else None
        return lc[1] if lc and time.time() - lc[0] <= within else None

    def wand_clicked_in(self, frame, within=120.0) -> bool:
        """Was the wand's last click inside this frame (the field it put you in)? Or did thumbs up
        lead from there to this one?"""
        lc = HANDS.wand.last_click if HANDS is not None else None
        t, to = self.moved_to
        if frame and to and time.time() - t <= within and (not lc or t > lc[0]):
            return all(abs(a - b) < 12 for a, b in zip(to, frame))
        if not lc or not frame or time.time() - lc[0] > within:
            return False
        (x, y), (fx, fy, fw, fh) = lc[1], frame[:4]
        return fx - 6 <= x <= fx + fw + 6 and fy - 6 <= y <= fy + fh + 6

    def facing(self):
        """The display your face points at, also with Eye Control off. None when the camera
        hasn't just seen you."""
        t, vec = self.head
        if vec is None or time.time() - t > 1.5:
            return None
        ds = self.displays
        with self.lock:
            c = self.model.classifier
            if self.model.ready and {d["id"] for d in ds} <= set(c.ids):
                i = c.classify(vec, sticky=False)
                return next((d for d in ds if d["id"] == i), None) or faced(vec, ds)
        return faced(vec, ds)

    def camera_needed(self) -> bool:
        return self.eyes_on or (HANDS is not None and HANDS.gestures)

    def find_ais(self, wanted=None):
        """Look for AI apps again; keep the chosen one while it's installed."""
        self.ais = ai.detect()
        t = self.args.target_app
        if t and t not in ai.TERMINALS:
            self.ai = next((a for a in self.ais if a.bundle == t), None) or ai.custom(t)
            if self.ai not in self.ais:
                self.ais.append(self.ai)
        else:
            pool = [a for a in self.ais if a.kind == "cli"] if t else self.ais
            self.ai = ai.choose(pool, wanted or (self.ai.id if self.ai else None))
        if self.ai and self.ai.bundle:
            self.composer_bundles.add(self.ai.bundle)

    # ---- persistence
    def load(self):
        if not CALIB_FILE.exists():
            return
        with self.lock:
            self._load()

    def _load(self):
        try:
            d = np.load(CALIB_FILE, allow_pickle=False)
            X, Y = list(d["X"]), [np.array(y, float) for y in d["Y"]]
            if "B" in d:            # screens moved or scaled since: the dots move along
                self.bounds = {int(r[0]): tuple(r[1:]) for r in d["B"]}
                now = {s["id"]: (s["x"], s["y"], s["w"], s["h"]) for s in self.displays}
                Y = [remap(y, self.bounds.get(int(i)), now.get(int(i))) for y, i in zip(Y, d["D"])]
            self.calib_X, self.calib_Y = X, Y
            self.calib_G = list(d["G"]) if "G" in d else [0] * len(self.calib_X)
            if "D" in d:
                self.calib_D = list(d["D"])
            else:   # older file: work out each dot's display from its position
                self.calib_D = [(macos.display_at(*y, self.displays) or self.displays[0])["id"]
                                for y in self.calib_Y]
            self.calib_S = list(d["S"]) if "S" in d else [0] * len(self.calib_X)
            self.click_X.clear(); self.click_Y.clear(); self.click_D.clear()
            self.refit(log_it=False)
            for row in d["biases"] if "biases" in d else []:
                if int(row[0]) in self.model.screens:
                    self.model.screens[int(row[0])].model.bias = np.array(row[1:3])
            self.learn_spots()
            log(f"loaded calibration ({len(self.calib_X)} samples) from {CALIB_FILE}")
            self.log_quality()
        except Exception as e:
            log("could not load calibration:", e)

    def save(self):
        HOME.mkdir(parents=True, exist_ok=True)
        biases = [[d, *sm.model.bias] for d, sm in self.model.screens.items()]
        self.bounds.update({d["id"]: (d["x"], d["y"], d["w"], d["h"]) for d in self.displays})
        tmp = CALIB_FILE.with_name("calibration.tmp.npz")        # swapped in whole, never half written
        np.savez(tmp, X=np.array(self.calib_X), Y=np.array(self.calib_Y),
                 G=np.array(self.calib_G), D=np.array(self.calib_D), S=np.array(self.calib_S), biases=np.array(biases),
                 B=np.array([[i, *b] for i, b in self.bounds.items()], float))
        os.replace(tmp, CALIB_FILE)

    def log_quality(self):
        names = {d["id"]: ("MacBook" if d["main"] else f"display {d['id']}") for d in self.displays}
        for d, (err, subset, alpha) in self.model.errors().items():
            log(f"  {names.get(d, d)}: estimated error ≈ {err:.0f} pt  (features: {subset}, alpha {alpha:g})")
        if getattr(self.model, "dropped_dots", None):
            log(f"  dropped {len(self.model.dropped_dots)} dot(s) recorded before your head had turned to that screen")
        if len(self.model.screens) > 1:
            X, D = np.array(self.calib_X), np.array(self.calib_D)
            log(f"  head pose picks the right screen {self.model.screen_accuracy(X, D) * 100:.0f}% of the time")

    def erase_calibration(self):
        """Everything it learned about your eyes, on disk too."""
        with self.lock:
            CALIB_FILE.unlink(missing_ok=True)
            self.calib_X, self.calib_Y, self.calib_G, self.calib_D, self.calib_S = [], [], [], [], []
            self.click_X.clear(); self.click_Y.clear(); self.click_D.clear()
            self.model = MultiScreenModel()
            self.conf.level, self.conf.radius, self.conf.hint, self.conf.away_since = "none", None, None, None
            self.conf.moving = False
            self.gaze = None
        log("calibration erased")

    def learn_spots(self):
        with self.lock:
            if self.model.ready:
                self.model.learn_spots(self.calib_X, self.calib_Y, self.calib_D, self.calib_S)

    def add_spot(self, n0):
        """Keep the samples from n0 on as a new head position for their screen. It replaces
        one from about the same place with the head held alike, or the oldest when there are too many."""
        with self.lock:
            X, D, S = np.array(self.calib_X), np.array(self.calib_D), np.array(self.calib_S)
            mine = np.arange(len(X)) >= n0
            how = self.model.screens[D[-1]].ref["k"] if D[-1] in self.model.screens else 0.0
            bias = self.model.bias(D[-1])
            self.calib_Y[n0:] = [np.asarray(y, float) - bias for y in self.calib_Y[n0:]]
            old = sorted(set(S[(D == D[-1]) & ~mine].tolist()) - {0})
            drop = {k for k in old if stances_apart(stance(X[S == k], how), stance(X[mine], how)) < SAME_SPOT_CM}
            old = [k for k in old if k not in drop]
            drop |= set(old[:max(0, len(old) - MAX_SPOTS + 1)])
            S[mine] = max(S[~mine].tolist() + [0]) + 1
            keep = [i for i in range(len(X)) if S[i] not in drop]
            self.calib_S = S.tolist()
            for name in ("calib_X", "calib_Y", "calib_G", "calib_D", "calib_S"):
                v = getattr(self, name)
                setattr(self, name, [v[i] for i in keep])
        self.learn_spots()
        self.conf.relearned()

    def refit(self, log_it=True):
        with self.lock:
            full = [i for i, s in enumerate(self.calib_S) if s == 0]
            if len(full) < 20:
                return False
            X = [self.calib_X[i] for i in full] + list(self.click_X)
            Y = [self.calib_Y[i] for i in full] + list(self.click_Y)
            G = [self.calib_G[i] for i in full] + [-1] * len(self.click_X)
            D = [self.calib_D[i] for i in full] + list(self.click_D)
            w = [1.0] * len(full) + [3.0] * len(self.click_X)
            # Full feature search only on a fresh calibration; click refits reuse it.
            self.model.pt_per_cm = {d["id"]: d["pt_per_cm"] for d in self.displays}
            self.model.fit(X, Y, G, D, w, choose=not self.click_X)
            try:
                self.phone.fit(X[:len(full)], Y[:len(full)])
            except Exception:
                pass
            if self.click_X:
                self.model.learn_spots(self.calib_X, self.calib_Y, self.calib_D, self.calib_S)
            if log_it:
                log(f"model refit: {len(self.calib_X)} calibration + {len(self.click_X)} click samples")
            return True

    # ---- fixations
    def relevant(self, f) -> bool:
        if not f.info:
            return False
        return not macos.is_own_or_ignored(f.info, OWN_PID, self.ignore_bundles, self.composer_bundles)

    def target(self, consume=False):
        """What the user most likely means by 'this': an unconsumed pin, else the most
        recent sufficiently long fixation outside the place they're typing/dictating."""
        with self.lock:
            if self.pin and not self.pin.get("_consumed") and time.time() - self.pin["t_end"] < 600:
                p = dict(self.pin)
                if consume:
                    self.pin["_consumed"] = True
                p.pop("_consumed", None)
                return p
            for f in reversed(self.history):
                if time.time() - f.t_end > 600:      # too long ago to be "this"
                    break
                if f.committed and f.duration >= self.args.target_ms / 1000 and self.relevant(f):
                    return f.to_json()
        return None


def remap(p, old, new):
    """The same spot on a display after its place or size changed."""
    if old is None or new is None or tuple(old) == tuple(new):
        return p
    return np.array([new[i] + (p[i] - old[i]) * new[i + 2] / old[i + 2] for i in (0, 1)])


# ====================================================================== camera
def ensure_camera_permission() -> bool:
    """Ask macOS for camera access from the main thread (OpenCV can't from a worker
    thread). The prompt is attributed to the app that launched us: Terminal, iTerm or Claude."""
    import AVFoundation
    from Foundation import NSDate, NSRunLoop
    AV = AVFoundation.AVCaptureDevice
    status = AV.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeVideo)
    if status == 3:          # authorized
        return True
    if status in (1, 2):     # restricted / denied
        log("camera access is denied — enable it in System Settings → Privacy & Security → Camera "
            "for the app you launched this from, then restart")
        return False
    done = {}
    def answered(ok):            # PyObjC needs a None return for void blocks
        done["ok"] = ok
    AV.requestAccessForMediaType_completionHandler_(AVFoundation.AVMediaTypeVideo, answered)
    log("asking macOS for camera access — click Allow")
    while "ok" not in done:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.1))
    return bool(done["ok"])


def camera_problem():
    """Why the camera can't be opened right now, or None."""
    import AVFoundation
    AV = AVFoundation.AVCaptureDevice
    if AV.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeVideo) != 3:
        return "cam_denied"
    return None if AV.devicesWithMediaType_(AVFoundation.AVMediaTypeVideo) else "cam_missing"


def open_camera(st):
    d = None if st.args.camera is not None and st.cam_id is None else devices.pick_camera(st.cam_id)
    index = d["index"] if d else st.args.camera or 0
    cap = cv2.VideoCapture(index, cv2.CAP_AVFOUNDATION)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened():
        cap.release()
        return None
    log("camera open:", d["name"] if d else index)
    return cap


def let_go(st: State):
    """Release the mouse and stop dictating (camera thread)."""
    if st.choice is not None:
        threading.Thread(target=close_choice, args=(st,), daemon=True).start()
    if HANDS.wand.talking:
        st.gesture(("talk", None))
    if HANDS.asking:
        st.gesture(("ask", None))
    HANDS.release()
    st.ui_queue.put(("drag", False))
    st.ui_queue.put(("press", None))


def tell_hint(st: State, off=False):
    """One hint at a time: what the camera can't see comes before where you sit."""
    if off:
        st.cond.reset()
        hint = None
    else:
        hint = st.cond.hint or (st.conf.hint if st.eyes_on and time.time() - st.conf._seen < 2 else None)
    if hint != st.last_hint:
        st.last_hint = hint
        st.ui_queue.put(("guide", hint))


def check_conditions(st: State, frame, lm, blink=0.0):
    """Twice a second: is anything in the way of a good job?"""
    now = time.monotonic()
    if now >= st.cond.next:
        st.cond.next = now + 0.5
        found = st.cond.found          # eyes closed or looking down: nothing new to learn
        if blink < 0.35:
            try:
                found = judge(measure(frame, lm), st.fps or 30, st.eyes_on, macos.input_age() < 8)
            except Exception as e:     # a hint is never worth losing the tracking for
                found = None
                if not st.cond.failed:
                    st.cond.failed = True
                    log("conditions not checked:", repr(e))
        if found is None and lm is not None and st.eyes_on and st.conf.moving:
            found = "moving"
        before = st.cond.kind
        # while the dots are up the pill can't show: keep the hint for later
        if st.cond.update(found, st.conf.guidance and not st.calibrating) != before:
            log("conditions:", st.cond.kind or "fine again")
    tell_hint(st)


def camera_thread(st: State):
    """One bad frame must not end tracking until the next launch."""
    while True:
        try:
            camera_loop(st, None)
        except Exception as e:
            log("tracking error, starting again:", repr(e))
        if HANDS is not None:
            let_go(st)
        st.face, st.gaze = False, None
        time.sleep(2)


def camera_loop(st: State, cap):
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    if not MODEL_FILE.exists():
        log(f"missing {MODEL_FILE} — run ./setup.sh first")
        os._exit(1)
    opts = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(MODEL_FILE)),
        running_mode=vision.RunningMode.VIDEO, num_faces=1,
        output_face_blendshapes=True, output_facial_transformation_matrixes=True,
    )
    lm = vision.FaceLandmarker.create_from_options(opts)

    ts = 0                                    # MediaPipe's clock: only ever forwards
    away, away_t = False, 0.0
    frames, fps_t = 0, time.time()
    was_down = False
    last_preview = hands_t = 0.0
    scroll_since = None
    idle = False                              # paused or stopped, mouse already let go
    last_frame = time.time()
    seen_any = False                          # pictures since the camera was opened

    while True:
        if (st.stopped or st.paused) != idle:
            idle = not idle
            if HANDS is not None and idle:
                let_go(st)
            st.recent_samples.clear()         # stale samples would spoil a later recenter
        holding = HANDS is not None and (HANDS.wand.on or HANDS.air.down or HANDS.asking)
        if HANDS is not None:
            HANDS.signs = st.signs and st.eyes_on and not HANDS.gestures
            asked = st.asked()
            if asked is None and HANDS.asked is not None and time.time() - st.answered > 1:
                st.asked_end = time.time()
            HANDS.asked, HANDS.palm_only = asked, idle
            HANDS.expected = time.time() - max(st.moved_to[0] if st.moved_to else 0, VOICE.typed_at if VOICE is not None else 0) < 15
        if holding and (st.calibrating or not (HANDS.gestures or (HANDS.signs and not (HANDS.wand.on or HANDS.air.down)))):
            let_go(st)                        # Hand Control was just turned off
        if abs(time.time() - away_t) > 2:
            away, away_t = macos.away(), time.time()
        if st.stopped or away or st.cam_again or not st.camera_needed():
            st.cam_again = False
            if cap is not None:
                if holding:
                    let_go(st)
                cap.release()                 # the camera light goes off
                cap = None
                log("camera off")
            st.face, st.gaze, st.preview_png = False, None, None
            tell_hint(st, off=True)
            time.sleep(0.2)
            continue
        if cap is None:
            problem = camera_problem()
            if problem is None:
                cap = open_camera(st)
                st.cam_again, seen_any = False, False
                problem = None if cap is not None else "cam_missing"
            if problem != st.cam_problem:
                st.cam_problem = problem
                if problem:
                    log("no camera access: turn it on in System Settings → Privacy & Security → Camera"
                        if problem == "cam_denied" else
                        "could not open the camera (pick another in the menu bar)")
                    if permissions.allowed("camera") is not None:   # not asked yet: the guide does that
                        hud(st, problem)
            if cap is None:
                st.face = False
                for _ in range(20):           # look again in a few seconds
                    if st.stopped or not st.camera_needed():
                        break
                    time.sleep(0.2)
                continue
            last_frame = time.time()
        ok, frame = cap.read()
        if not ok:
            if holding and time.time() - last_frame > 1:
                let_go(st)                    # never leave the mouse button held down
            if time.time() - last_frame > 5:  # unplugged, or taken away: start over
                cap.release()
                cap = None
                st.face, st.gaze = False, None
                if seen_any:
                    log("the camera stopped sending pictures")
                else:                         # it never did: no need to try every 5 seconds
                    log("the camera sends no pictures")
                    for _ in range(100):
                        if st.stopped or st.cam_again or not st.camera_needed():
                            break
                        time.sleep(0.2)
                continue
            time.sleep(0.05)
            continue
        seen_any = True
        now = last_frame = time.time()
        ts = max(ts + 1, int(time.monotonic() * 1000))
        if st.paused:
            st.face = False
            tell_hint(st, off=True)
            if HANDS is not None and (HANDS.gestures or HANDS.signs) and (HANDS.status["seen"] or now - hands_t > 0.15):
                hands_t = now                            # an open palm resumes
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                for ev in HANDS.process(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb),
                                        ts, now, frame.shape[1], frame.shape[0]):
                    if ev[0] == "palm":
                        st.gesture(ev)
            else:
                time.sleep(0.05)
            continue
        frames += 1
        if now - fps_t >= 1:
            st.fps, frames, fps_t = frames / (now - fps_t), 0, now
        H, W = frame.shape[:2]
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        res = lm.detect_for_video(mp_img, ts)
        # only waiting for a sign: a few looks a second are enough until there's a hand
        if HANDS is not None and HANDS.active and not st.calibrating and (HANDS.gestures or HANDS.writing or HANDS.touch_frame is not None
                                                   or HANDS.asking or HANDS.status["seen"] or now - hands_t > 0.15):
            hands_t = now
            try:
                face_box = None
                if res.face_landmarks:
                    fx = [p.x for p in res.face_landmarks[0]]
                    fy = [p.y for p in res.face_landmarks[0]]
                    face_box = (min(fx), min(fy), max(fx), max(fy))
                for ev in HANDS.process(mp_img, ts, now, W, H, face_box):
                    st.gesture(ev)
            except Exception as e:
                log("hand tracking error:", repr(e))

        s = None
        if res.face_landmarks:
            s = features(res.face_landmarks[0],
                         res.face_blendshapes[0] if res.face_blendshapes else None,
                         res.facial_transformation_matrixes[0] if res.facial_transformation_matrixes else None,
                         W, H, now)
        st.face = s is not None
        if s is not None:
            st.head = (now, s.vec)
        elif now - st.head[0] > 1:            # nobody there: nothing is being looked at
            st.gaze = st.raw_gaze = None
        if st.asking:
            st.lips.add(now, res.face_landmarks[0] if s is not None else None, s.yaw if s is not None else 0.0, W / H)
        check_conditions(st, frame, res.face_landmarks[0] if s is not None else None, s.blink if s is not None else 0.0)
        if not st.eyes_on:                    # the face only helps tell a hand from an ear
            st.gaze = st.raw_gaze = None
            if st.args.preview and now - last_preview > 0.1:
                last_preview = now
                st.preview_png = make_preview(frame, None, st)
            continue
        if s is not None and (st.phone_on or st.phone_mirror) and st.phone.update(s.vec, now):
            st.work_queue.put(("phone", None))

        if s is not None and s.blink < 0.45:
            st.recent_samples.append(s)
            col = st.collecting
            if col is not None:
                with st.lock:
                    st.calib_X.append(s.vec)
                    st.calib_Y.append(col[1])
                    st.calib_G.append(col[0])
                    st.calib_D.append(col[2])
                    st.calib_S.append(0)
            if st.model.ready or st.headptr is not None:
                with st.lock:
                    model = st.model
                    ready = model.ready
                    if ready:
                        p, st.screen = model.predict(s.vec)
                        st.head_out = model.head_outside(s.vec, st.screen)
                if not ready and st.headptr is None:
                    continue
                if not ready:                       # head mode works without calibration (main screen only)
                    p, st.screen = None, st.displays[0]["id"]
                disp = [d for d in st.displays if d["id"] == st.screen] or st.displays
                if st.headptr is not None:
                    # head pointer: head picks the screen, then relative head angle moves it
                    g = st.headptr.update(s.yaw, s.pitch, disp[0], now)
                    st.conf.level, st.conf.radius = "element", 40.0   # you steer it precisely
                else:
                    b = disp[0]                     # well outside it: on the phone, or talking to someone
                    on = -0.4 < (p[0] - b["x"]) / b["w"] < 1.4 and -0.4 < (p[1] - b["y"]) / b["h"] < 1.4
                    p = macos.clamp_to_displays(p[0], p[1], disp)
                    st.raw_gaze = p
                    with st.lock:                   # a refit on another thread swaps the screens
                        st.conf.update(model, s.vec, p, st.screen, st.head_out, on_screen=on)
                    g = st.filter(p, now)
                    if st.refine is not None:
                        g = st.refine.update(g, s.yaw, s.pitch, now, (b["x"], b["y"], b["w"], b["h"]))
                        g = macos.clamp_to_displays(g[0], g[1], st.displays)
                st.gaze = (float(g[0]), float(g[1]))
                fix, ev = st.detector.update(st.gaze[0], st.gaze[1], now)
                if ev == "commit":
                    fix.level, fix.radius = st.conf.level, st.conf.radius
                    fix.looking, fix.looked = True, (fix.x, fix.y)
                    with st.lock:
                        st.history.append(fix)
                    st.work_queue.put(("lookup", fix))
                elif ev == "extend" and now < st.crops_until and fix.crop is None and fix.duration >= st.args.crop_ms / 1000 \
                        and fix.info and st.relevant(fix) and not getattr(fix, "_crop_queued", False):
                    fix._crop_queued = True
                    st.work_queue.put(("crop", fix))
                elif ev == "extend" and st.refine is not None:
                    head_moved(st, fix)
                handle_cursor(st, fix, ev)
                scroll_since = handle_scroll(st, fix, now, scroll_since)

        # Implicit recalibration: people look at what they click.
        if st.args.click_calibration and st.cursor_mode == "off":
            down = macos.left_button_down()
            seen = [x.vec for x in list(st.recent_samples)[-4:] if abs(now - x.t) < 0.6]
            if down and not was_down and len(seen) >= 3 and st.model.ready and not st.calibrating \
                    and not st.conf.moving and not st.cond.kind:
                mx, my = macos.mouse_location()
                vec = np.mean(seen, axis=0)
                with st.lock:
                    pred = st.model.predict(vec, sticky=False)[0] if st.model.ready else (1e9, 1e9)
                cd = macos.display_at(mx, my, st.displays)
                if cd and np.hypot(pred[0] - mx, pred[1] - my) < st.args.click_radius:
                    with st.lock:
                        st.click_X.append(vec)
                        st.click_Y.append(np.array((mx, my)) - st.model.bias(cd["id"]))
                        st.click_D.append(cd["id"])
                    st.refit(log_it=False)
            was_down = down

        if st.args.preview and now - last_preview > 0.1:
            last_preview = now
            st.preview_png = make_preview(frame, s, st)


def mouse_loop(st: State):
    """--mouse-as-gaze: treat the mouse pointer as the gaze point. For trying the
    Claude side (fixations, lookups, crops, MCP) without a camera or calibration."""
    log("mouse-as-gaze mode: the pointer stands in for your eyes")
    st.face = True
    st.fps = 30.0
    while True:
        now = time.time()
        if not st.eyes_on:
            st.gaze = None
            time.sleep(0.1)
            continue
        st.gaze = macos.mouse_location()
        fix, ev = st.detector.update(st.gaze[0], st.gaze[1], now)
        if ev == "commit":
            with st.lock:
                st.history.append(fix)
            st.work_queue.put(("lookup", fix))
        elif ev == "extend" and fix.crop is None and fix.duration >= st.args.crop_ms / 1000 \
                and fix.info and st.relevant(fix) and not getattr(fix, "_crop_queued", False):
            fix._crop_queued = True
            st.work_queue.put(("crop", fix))
        time.sleep(1 / 30)


def make_preview(frame, s, st):
    small = cv2.resize(frame, (480, 270))
    small = cv2.flip(small, 1)
    if s is not None:
        for (x, y) in s.iris_px:
            cx = 480 - int(x * 480 / frame.shape[1])
            cy = int(y * 270 / frame.shape[0])
            cv2.circle(small, (cx, cy), 3, (0, 255, 0), -1)
    if HANDS is not None and HANDS.status.get("seen") and HANDS.active:
        x0, y0, x1, y1 = HANDS.status["box"]
        cv2.rectangle(small, (int(x0 * 480), int(y0 * 270)), (int(x1 * 480), int(y1 * 270)), (242, 90, 191), 2)
    txt = f"{st.fps:4.1f} fps  " + ("hands only" if not st.eyes_on else "face ok" if s is not None else "NO FACE")
    if not st.eyes_on:
        pass
    elif not st.model.ready:
        txt += "  not calibrated"
    elif st.head_out > 4:
        cv2.putText(small, f"head {st.head_out:.0f} cm outside calibration", (6, 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 180, 255), 1, cv2.LINE_AA)
        cv2.putText(small, "move back, or say recenter / recalibrate", (6, 36),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 180, 255), 1, cv2.LINE_AA)
    cv2.putText(small, txt, (8, 260), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    try:
        ok, buf = cv2.imencode(".png", small)
    except cv2.error:          # e.g. while the app is shutting down
        return None
    return base64.b64encode(buf.tobytes()).decode() if ok else None


def head_moved(st: State, fix):
    """The head moved the pointer during this look: what's under it now is what you mean."""
    if st.refine.steering:
        fix.steered, (fix.x, fix.y) = True, st.gaze
    if fix.steered and not fix.looking and fix.looked and np.hypot(fix.x - fix.looked[0], fix.y - fix.looked[1]) > 8:
        fix.looking, fix.looked = True, (fix.x, fix.y)
        fix.level, fix.radius = st.conf.level, st.conf.radius
        fix._crop_queued = fix._moved = True         # a new screenshot once it's there, not all along the way
        st.work_queue.put(("lookup", fix))
        handle_cursor(st, fix, "commit")
    elif getattr(fix, "_moved", False) and not st.refine.steering and not fix.looking:
        fix.crop, fix._crop_queued, fix._moved = None, False, False


def handle_cursor(st: State, fix, ev):
    if st.cursor_mode == "follow" and st.gaze:
        if st.last_cursor is None or np.hypot(st.gaze[0] - st.last_cursor[0], st.gaze[1] - st.last_cursor[1]) > 30:
            st.last_cursor = st.gaze
            macos.move_mouse(*st.gaze)
    elif st.cursor_mode == "fixation" and ev == "commit":
        st.last_cursor = (fix.x, fix.y)
        macos.move_mouse(fix.x, fix.y)   # the worker snaps it onto the element later


def handle_scroll(st: State, fix, now, since):
    """Look at the top/bottom band of a window to scroll it."""
    if not st.scroll_on or not fix or not fix.committed or not fix.info.get("window_frame"):
        return None
    wx, wy, ww, wh = fix.info["window_frame"]
    gy = st.gaze[1]
    band = max(60, wh * 0.12)
    direction = 1 if gy > wy + wh - band else -1 if gy < wy + band + 40 else 0
    if direction == 0:
        return None
    since = since or now
    if now - since > 0.5:
        if st.last_cursor is None or np.hypot(st.gaze[0] - st.last_cursor[0], st.gaze[1] - st.last_cursor[1]) > 80:
            st.last_cursor = st.gaze
            macos.move_mouse(*st.gaze)   # scroll events go to the window under the cursor
        macos.scroll(direction * st.args.scroll_speed)
    return since


# ====================================================================== worker
def worker_loop(st: State):
    while True:
        kind, fix = st.work_queue.get()
        try:
            if kind == "lookup":
                fix.info = AX.element_at(fix.x, fix.y)
                if fix.info.get("pid") == OWN_PID:          # we hit our own overlay ring
                    st.ui_queue.put(("overlay_hide", 0.25))
                    time.sleep(0.08)
                    fix.info = AX.element_at(fix.x, fix.y)
                if st.cursor_mode == "fixation":
                    snap_cursor(st, fix)
                if st.args.verbose and st.relevant(fix):
                    seen = (fix.info.get("app"), fix.info.get("role"))
                    if seen != getattr(st, "_last_look", None):   # no screen text in the log, no repeats
                        st._last_look = seen
                        log("look:", *seen)
            elif kind == "crop":
                fix.crop = take_crop(st, fix.x, fix.y, fix.info, f"fix-{fix.id}", fix.level)
            elif kind == "phone":
                do_phone(st)
        except Exception as e:
            log("worker error:", repr(e))
        if kind == "lookup":
            fix.looking = False


def gesture_loop(st: State):
    """Gestures don't wait for what your eyes look up. One that did wait too long no longer counts."""
    while True:
        t, ev = st.gesture_queue.get()
        try:
            if ev[0] in ("enter", "undo", "click", "go", "space", "palm") and time.time() - t > 1:
                log("gesture too late:", ev[0])
            else:
                do_gesture(st, ev)
        except Exception as e:
            log("gesture error:", repr(e))


def snap_cursor(st: State, fix):
    f = fix.info.get("element_frame")
    if f and fix.info.get("role") in macos.INTERACTIVE_ROLES and f[2] < 400 and f[3] < 120 \
            and st.detector.cur is fix:
        cx, cy = f[0] + f[2] / 2, f[1] + f[3] / 2
        st.last_cursor = (cx, cy)
        macos.move_mouse(cx, cy)


def take_crop(st: State, x, y, info, name, level="element"):
    """Screenshot matched to how precise the gaze is: the element's surroundings,
    the whole window, or the whole screen."""
    CROPS.mkdir(parents=True, exist_ok=True)
    d = macos.display_at(x, y, st.displays) or st.displays[0]
    wf = (info or {}).get("window_frame")
    if level == "window" and wf:
        bx0, by0 = max(wf[0], d["x"]), max(wf[1], d["y"])
        bx1, by1 = min(wf[0] + wf[2], d["x"] + d["w"]), min(wf[1] + wf[3], d["y"] + d["h"])
        box, width = (bx0, by0, bx1 - bx0, by1 - by0), 1400
    elif level in ("window", "screen", "none"):
        box, width = (d["x"], d["y"], d["w"], d["h"]), 1600
    else:
        box, width = macos.crop_box(x, y, info, st.displays), 1200
    st.ui_queue.put(("overlay_hide", 0.4))
    time.sleep(0.05)
    path = macos.capture_region(*box, str(CROPS / f"{name}.png"), mark=(x, y), max_width=width)
    files = sorted(CROPS.glob("*.png"), key=lambda p: p.stat().st_mtime)
    for old in files[:-60]:
        old.unlink(missing_ok=True)
    return path


def Wand_HOLD():
    from .hands import Wand
    return Wand.HOLD_S


def middle(f):
    return f[0] + f[2] / 2, f[1] + f[3] / 2


def hud(st, kind, **kw):
    st.ui_queue.put(("hud", dict(kind=kind, **kw)))


def find_control(st: State, p):
    """What is being pinched? A text field, list, switch or slider listens while it's held."""
    f = st.try_field                         # our own window can't be asked
    if f and f[0] <= p[0] <= f[0] + f[2] and f[1] <= p[1] <= f[1] + f[3]:
        c = dict(kind="text", frame=f, practice=True)
    else:
        c = AX.call({"cmd": "control", "x": p[0], "y": p[1], "area": st.picked_at(p)}, 0.9)
        if c.get("kind") == "selection":
            c["at"] = p
    if not c.get("kind"):
        return
    if c.get("blind"):
        log("wand: pinch on a hidden search box, hold to talk to it")
    st.control = (p, c)
    w = HANDS.wand
    if VOICE is not None and w.pending is not None and w.pending[1] == p:
        w.hold_at = (p, c["kind"] in ("text", "choice", "menu"), helps(c), c["kind"])
        st.ui_queue.put(("field", c))


def helps(c) -> bool:
    """Does a pinch open a big helper here instead of clicking? Not on a wide slider: in a
    video, a click goes where you point."""
    if c.get("arrow") or (c["kind"] == "slider" and max(c["frame"][2:]) >= 300):
        return False
    return c["kind"] in ("list", "selection") or c["kind"] in pickers.KINDS


def set_control(st: State, c, value) -> bool:
    ok = bool(AX.call({"cmd": "set_value", "of": c["id"], "value": value}, 8.0).get("result"))
    changed(st, c, ok)
    return ok


def changed(st: State, c, ok=True):
    """Thumbs down now means this, until something else is done. A menu's command is for the app's own undo."""
    st.undo = (time.time(), c.get("bundle_id")) if ok and c["kind"] != "menu" else (0.0, None)


def show_options(st: State, c):
    """Put the options of a list or menu up, big and numbered; for a date, number or colour, a
    calendar, number pad or swatches."""
    if c["kind"] == "selection":
        names = (["say_replace"] if c["editable"] else []) + ["copy"] + (["cut", "paste", "delete"] if c["editable"] else ["search"]) \
            + ((["ask"] if c["editable"] else ["translate", "ask"]) if st.ai else []) + ["more"]
        if not (st.paused or st.stopped):
            open_choice(st, c, dict(id=c["id"], local=True, options=[
                dict(name=st.say("sel_" + n).replace("{ai}", st.ai.name if st.ai else ""), on=False, more=n == "more", do=n) for n in names]))
        return
    if c["kind"] in pickers.KINDS:
        if not (st.paused or st.stopped):
            p = pickers.Picker(c, pickers.region())
            open_choice(st, c, dict(id=c["id"], picker=p, **p.view()))
        return
    got = AX.call({"cmd": "options", "of": c["id"]}, 3.0)
    if got.get("options") and not (st.paused or st.stopped):
        open_choice(st, c, got)


def open_choice(st: State, c, got):
    st.choice = ch = dict(control=c, t=time.time(), **got)
    HANDS.wand.choosing = True
    st.ui_queue.put(("choice", ch))

    def watch():                             # chosen or closed with the mouse or keyboard, or forgotten
        while st.choice is ch:
            time.sleep(0.4)
            busy = VOICE is not None and VOICE.busy.locked()
            ask = "alive" if ch.get("picker") else "still_selected" if ch.get("local") else "still_open"
            if st.choice is ch and not busy and not ch.get("setting") and (
                    time.time() - ch["t"] > (60 if ch.get("picker") else 25) or AX.call({"cmd": ask, "of": ch["id"]}).get("result") is False):
                close_choice(st, ch)
    threading.Thread(target=watch, daemon=True).start()


def close_choice(st: State, ch=None, chosen=False):
    if st.choice is None or (ch is not None and st.choice is not ch):
        return
    ch, st.choice = st.choice, None
    HANDS.wand.choosing = False
    st.ui_queue.put(("choice", None))
    if not chosen and not ch.get("picker") and not ch.get("local"):
        AX.call({"cmd": "close", "of": ch["id"]})


def use_picker(st: State, ch, value, stay, name=None):
    """A cell of a helper was pinched, or a value said: set it, or show the next step."""
    c = ch["control"]
    if value is None and not stay:
        return close_choice(st, ch)
    if value is not None and not stay:
        close_choice(st, ch, chosen=True)
    ok = True
    if value is not None:
        ch["setting"] = True
        st.ui_queue.put(("field", c))
        ok = set_control(st, c, value)
        ch["setting"] = False
        if not ok:
            from .voice import sound
            sound("Basso")
        if not (ok and stay):
            hud(st, "done" if ok else "not_set", text=name or (pickers.shown(c["kind"], value, ch["picker"].r) if ok else ""))
        st.ui_queue.put(("field", None))
    if stay and st.choice is ch:
        ch.update(ch["picker"].view(), t=time.time())
        st.ui_queue.put(("choice", ch))


def choose_option(st: State, ch, i):
    if st.choice is not ch or ch.get("setting"):
        return
    if ch.get("picker"):
        cells = ch["options"]
        return use_picker(st, ch, *ch["picker"].pick(i)) if i < len(cells) and cells[i]["act"] else None
    if ch.get("local"):
        close_choice(st, ch, chosen=True)
        st.ui_queue.put(("field", None))
        return VOICE.with_selection(ch["control"], ch["options"][i]["do"])
    name = ch["options"][i]["name"]
    got = AX.call({"cmd": "choose", "of": ch["id"], "i": i, "name": name})
    changed(st, ch["control"], bool(got.get("done")))
    if got.get("options"):                   # it leads to a further menu
        return open_choice(st, ch["control"], got)
    if got.get("done") and ch["control"]["kind"] == "list":      # several can be ticked: stay
        time.sleep(0.15)
        got = AX.call({"cmd": "options", "of": ch["control"]["id"]}, 3.0)
        if got.get("options") and st.choice is ch:
            ch.update(got, t=time.time())
            st.ui_queue.put(("choice", ch))
        return
    close_choice(st, ch, chosen=bool(got.get("done")))
    st.ui_queue.put(("field", ch["control"]))            # answer where it was asked
    if got.get("done"):
        hud(st, "done", text=name)
    else:
        from .voice import sound
        sound("Basso")
        hud(st, "changed")
    st.ui_queue.put(("field", None))


def go(st: State, way):
    """Two fingers flicked sideways: the front app's Back or Forward."""
    if st.paused or st.stopped or st.choice is not None:
        return
    r = AX.call({"cmd": "go", "way": way}, 3.0)
    if r.get("done"):
        st.undo = (time.time(), macos.frontmost_app())
    hud(st, way if r.get("done") else "no_" + way)


def switch_desktop(st: State, way):
    """The hand moves the desktops like fingers on the trackpad: to the left brings the one on the right."""
    from Foundation import NSUserDefaults
    natural = NSUserDefaults.standardUserDefaults().objectForKey_("com.apple.swipescrolldirection")
    right = (way < 0) == (natural is None or bool(natural))
    before = macos.desktops()
    macos.switch_desktop(right)
    time.sleep(0.9)
    log("desktop swipe:", "right" if right else "left", before, macos.desktops())
    if before and before == macos.desktops():
        hud(st, "no_desktop")


def answer(st: State, yes: bool) -> bool:
    """Thumbs up or down while something is asked on screen: a quick calibration, or what your
    AI wants to click or type. True if that's what it was for."""
    if st.paused or st.stopped:
        return False
    if VOICE is not None and VOICE.waiting():
        if yes:
            return VOICE.confirm()
        VOICE.forget()
        hud(st, "cancelled")
        return True
    if st.offered:
        log("calibration offer:", "thumbs up" if yes else "thumbs down")
        st.ui_queue.put(("offer_yes" if yes else "offer_no", None))
        return True
    if st.cal_page:                          # else its Return would skip that page
        if yes:
            st.ui_queue.put(("onboard", {"action": "thumb"}))
        return True
    return False


def undo(st: State):
    """Thumbs down: close an open list, or put back what Gaze Bridge changed last (pages have no
    undo for a date or a switch). When something else happened since, the app's own undo."""
    if VOICE is not None and not VOICE.ready_for_return():
        return
    if st.paused or st.stopped:
        return
    if st.choice is not None:
        close_choice(st)
        return hud(st, "cancelled")
    (t, app), st.undo = st.undo, (0.0, None)
    front = macos.frontmost_app()
    ours = bool(app) and app == front and time.time() - t < 120 and macos.acted_age() > time.time() - t - 0.3
    hud(st, "undone" if AX.call({"cmd": "undo", "ours": ours}, 8.0).get("done") else "no_undo")


def press_return(st: State):
    """Thumbs up: on to the next field of a form; Return on its last one, and anywhere else."""
    if VOICE is not None and not VOICE.ready_for_return():
        return log("thumbs up: no Return, the words didn't get into the field")
    if st.paused or st.stopped or st.choice is not None:
        return log("thumbs up: no Return (paused, off, or a list is open)")
    front = macos.frontmost_app()
    log("thumbs up in", front)
    if front not in st.composer_bundles and front not in ai.TERMINALS:
        r = AX.call({"cmd": "next_field"}, 3.0)
        if r.get("moved"):
            st.moved_to = (time.time(), r["moved"])
            st.ui_queue.put(("field", dict(kind="next", frame=r["moved"])))
            hud(st, "next_field", text=r.get("name") or "")
            return st.ui_queue.put(("field", None))
        if r.get("pressed"):
            return hud(st, "done", text=r["pressed"])
        if r.get("stuck"):
            return hud(st, "last_field")
        if r.get("error") or macos.frontmost_app() != front:      # no telling where Return would go
            return hud(st, "changed")
    macos.key(macos.KEY_RETURN)
    log("thumbs up: Return pressed")
    hud(st, "done", text="↩︎")


def do_gesture(st: State, ev):
    kind, val = ev
    if st.calibrating and kind in ("palm", "enter", "undo", "click", "go", "space", "scroll"):
        return
    if kind == "palm":
        st.ui_queue.put(("menu", "pause"))
        hud(st, "resumed" if st.paused else "paused")
        return
    if kind == "wand":
        hud(st, "wand_on" if val else "wand_off")
        return
    if kind == "drag":
        st.ui_queue.put(("drag", val))
        if not val and HANDS.wand.drag_from and HANDS.wand.p:
            a, b, c = HANDS.wand.drag_from, HANDS.wand.p, st.control
            if c and c[0] == a and c[1].get("one_line"):       # one line, wherever the hand went
                b = (b[0], a[1])
            st.picked = (time.time(), "drag", a, b)
        if val:
            st.ui_queue.put(("field", None))
            from .voice import sound
            sound("Pop")                                   # held 1 s: now you're dragging
            st.ui_queue.put(("ripple", (*HANDS.wand.p, "#bf5af2")))
        return
    if kind == "unpress":                                  # the hand went away while pinching
        st.ui_queue.put(("press", None))
        return st.ui_queue.put(("field", None))
    if kind == "wand_press":
        st.ui_queue.put(("press", val))
        if st.choice is None:
            threading.Thread(target=find_control, args=(st, val), daemon=True).start()
        return
    if kind == "helper":                                   # pinched a date, number, colour…
        st.ui_queue.put(("press", None))
        held, st.control = st.control, None
        if held and held[0] == val and st.choice is None:
            def show(c=held[1]):
                if c["kind"] != "selection":
                    AX.call({"cmd": "focus", "of": c["id"]}, 3.0)
                show_options(st, c)
                st.ui_queue.put(("field", None))
            threading.Thread(target=show, daemon=True).start()
        else:
            st.ui_queue.put(("field", None))
        return
    if kind == "pick":
        st.ui_queue.put(("press", None))
        st.ui_queue.put(("pick", val))
        return
    if kind == "talk":
        st.ui_queue.put(("press", None))
        if VOICE is None:
            return hud(st, "no_mic") if val else None
        if val:
            ch, held = st.choice, st.control
            c = ch["control"] if ch else held[1] if held else None
            if c is None:                                  # the list closed just now
                return
            mode = "dictate" if c["kind"] == "text" else "choose"
            VOICE.control = c
            if (c["kind"] in ("choice", "menu", "radio", "list") or c["kind"] in pickers.KINDS) and st.choice is None:
                threading.Thread(target=show_options, args=(st, c), daemon=True).start()
            st.dictating = mode if VOICE.begin(mode) else False
            if not st.dictating:
                st.ui_queue.put(("field", None))
        elif st.dictating:                                 # never end a recording a key started
            mode, st.dictating = st.dictating, False
            threading.Thread(target=VOICE.end if val is False else VOICE.cancel, args=(mode,),
                             daemon=True).start()
        return
    if kind == "ask":                                      # the call sign: like holding right Option
        if VOICE is None:
            return hud(st, "no_mic") if val else None
        if val:
            if st.choice is not None:
                close_choice(st)
            st.lips = Lips()                               # the last one may still be in use
            st.asking = True                               # from now on, so the first word is seen too
            st.asking = VOICE.begin("claude", lips=st.lips if st.lip_check else None, hand=True)
        elif st.asking:                                    # never end a recording a key started
            st.asking = False
            threading.Thread(target=VOICE.end if val is False else VOICE.cancel, args=("claude",), daemon=True).start()
        return
    if kind == "wand_click":
        st.ui_queue.put(("press", None))
        st.ui_queue.put(("ripple", (*val, "#30d158")))
        st.ui_queue.put(("field", None))
        st.undo = (0.0, None)
        n = HANDS.wand.clicks
        st.picked = (time.time(), "word" if n == 2 else "line", val, val) if n > 1 else None
        if st.control and st.control[0] == val and st.control[1]["kind"] in ("choice", "menu") and st.choice is None \
                and HANDS.wand.clicks == 1:
            threading.Thread(target=show_options, args=(st, st.control[1]), daemon=True).start()
        st.control = None
        return
    if kind in ("enter", "undo"):
        if answer(st, kind == "enter"):
            st.answered = time.time()
            return
        if not HANDS.gestures or time.time() - st.asked_end < 2:      # Hand Control off: a thumb only answers.
            return                                                   # Or it was for a question that just went away
    if kind in ("undo", "go"):
        threading.Thread(target=undo if kind == "undo" else go, args=(st,) if kind == "undo" else (st, val), daemon=True).start()
        return
    if kind == "enter":
        st.undo = (0.0, None)
        threading.Thread(target=press_return, args=(st,), daemon=True).start()
        return
    if kind == "space":
        threading.Thread(target=switch_desktop, args=(st, val), daemon=True).start()
        return
    sel = st.selected
    if kind == "click":
        if not st.eyes_on:
            return                                         # nothing is selected by eye: use the wand
        if not sel or sel[0] != "element":
            from .voice import sound
            sound("Basso")
            return hud(st, "imprecise_el")
        f = sel[1]
        x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
        AX.call({"cmd": "press", "x": x, "y": y})
        st.ui_queue.put(("ripple", (x, y, "#30d158")))
        log("gesture click:", (sel[2] or {}).get("role"))
    elif kind == "scroll":
        if sel:
            f = sel[1]
            x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
        elif st.gaze:
            x, y = st.gaze
        elif not st.eyes_on:
            x, y = macos.mouse_location()
        else:
            return
        macos.move_mouse(x, y)
        total = -val * 2600        # finger up -> content moves up (scroll down)
        for _ in range(6):
            macos.scroll(int(total / 6))
            time.sleep(0.01)


def do_phone(st: State):
    """You glanced down at your phone: put what you were looking at on the clipboard
    (Universal Clipboard makes it pasteable on the iPhone)."""
    from .hands import copy_to_clipboard
    from .voice import sound
    if st.phone_mirror:
        from . import iphone
        iphone.open_mirroring()
        sound("Glass")
        log("phone glance: opening iPhone Mirroring")
        return hud(st, "mirroring")
    t = st.target()
    if not t:
        return hud(st, "phone_nothing")
    crop = t.get("crop")
    if not crop or not Path(crop).exists():
        crop = take_crop(st, t["x"], t["y"], t, f"phone-{int(time.time())}", t.get("gaze_level") or "window")
    text = "\n".join(v for v in (t.get("title"), t.get("value"), t.get("selected_text"), t.get("nearby_text"),
                                 t.get("url")) if v and isinstance(v, str))[:4000]
    copy_to_clipboard(text or None, crop)
    sound("Glass")
    log("phone glance: copied from", t.get("app"))
    hud(st, "phone", text=t.get("app") or "")


class Writer:
    """Hold the write key, pinch and write in the air, release: it's typed."""

    def __init__(self, st):
        self.st = st

    def begin(self):
        if HANDS is None:
            return hud(self.st, "no_hands")
        from .voice import sound
        HANDS.begin_write()
        sound("Tink")
        self.st.ui_queue.put(("ink", True))

    def cancel(self):
        if HANDS is not None:
            HANDS.end_write()
        self.st.ui_queue.put(("ink", False))
        hud(self.st, "cancelled")

    def end(self):
        if HANDS is None:
            return
        front = macos.frontmost_app()
        from . import ui_native
        from .hands import recognize
        strokes = HANDS.end_write()
        self.st.ui_queue.put(("ink", False))
        if not strokes:
            return hud(self.st, "ink_empty")
        hud(self.st, "reading")
        langs = ("pt-BR", "en-US") if ui_native.ui_language() == "pt" else ("en-US", "pt-BR")
        try:
            text = recognize(strokes, langs)
        except Exception as e:
            log("handwriting error:", repr(e))
            text = ""
        log(f"air writing: {len(strokes)} strokes, {len(text)} letters")
        if not text:
            return hud(self.st, "ink_unreadable")
        from . import iphone
        if iphone.is_front():
            iphone.type_text(text)          # typed straight into the mirrored iPhone
        else:
            if not macos.paste_items([("text", text)], only_in=front):
                from .hands import copy_to_clipboard
                copy_to_clipboard(text)
                return hud(self.st, "not_sent")
        hud(self.st, "typed", text=text)


def iphone_watch(st: State):
    """While iPhone Mirroring is in front, your hand becomes a finger on the phone."""
    from . import iphone
    was = False
    while True:
        frame = None
        try:
            if HANDS is not None and HANDS.gestures and st.air_touch and not st.paused and not st.stopped \
                    and iphone.is_front():
                frame = iphone.window_frame()
        except Exception:
            frame = None
        if HANDS is not None:
            HANDS.touch_frame = frame
        if bool(frame) != was:
            was = bool(frame)
            hud(st, "touch_on" if was else "touch_off")
            log("air touch on iPhone:", "on" if was else "off")
        time.sleep(0.4)


def make_pin(st: State) -> dict:
    """Freeze 'what I'm looking at right now', with a fresh screenshot."""
    cur = st.detector.cur
    if st.pointer_mode():
        x, y = macos.mouse_location()
    elif cur is not None and cur.committed and time.time() - cur.t_end < 1.0:
        x, y = cur.x, cur.y
    elif st.gaze:
        x, y = st.gaze
    else:
        return {"error": "no gaze yet (not calibrated or no face)"}
    info = AX.element_at(x, y)
    level, radius = ("element", None) if st.pointer_mode() else (st.conf.level, st.conf.radius)
    crop = take_crop(st, x, y, info, f"pin-{int(time.time())}", level)
    now = time.time()
    pin = dict(x=round(x), y=round(y), t_start=round(now, 2), t_end=round(now, 2), pinned=True,
               crop=crop, gaze_level=level, gaze_radius_pt=round(radius) if radius else None, **info)
    with st.lock:
        st.pin = pin
    log("pinned:", info.get("app"), info.get("role"))
    st.ui_queue.put(("flash", (x, y)))
    return pin


# ====================================================================== HTTP
def make_handler(st: State):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.do_GET()

        def _from_web_page(self) -> bool:
            """Any website can make your browser call 127.0.0.1. Only local tools (curl,
            Shortcuts, the MCP server) may: refuse browsers, and any other host name
            (DNS rebinding)."""
            h = self.headers
            host = (h.get("Host") or "").strip().lower()
            return (host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
                    or any(h.get(k) is not None for k in ("Origin", "Referer", "Sec-Fetch-Site", "Sec-Fetch-Mode"))
                    or (h.get("User-Agent") or "").lower().startswith("mozilla/"))

        def do_GET(self):
            if self._from_web_page():
                return self._send({"error": "web pages can't control Gaze Bridge"}, 403)
            if not secrets.compare_digest(self.headers.get("X-Gaze-Key") or "", st.http_key):
                return self._send({"error": "the key is missing. Use: curl -sK ~/.gaze-bridge/key localhost:"
                                            f"{PORT}{urlparse(self.path).path}"}, 403)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path.rstrip("/") or "/status"
            if path == "/status":
                return self._send(dict(
                    eye_control=st.eyes_on, hand_control=HANDS is not None and HANDS.gestures,
                    ai=st.ai.name if st.ai else None, calibrated=st.model.ready or st.args.mouse_as_gaze, mode="mouse" if st.args.mouse_as_gaze else "camera",
                    screen=st.screen, head_outside_cm=round(st.head_out, 1),
                    gaze_level=st.conf.level, gaze_radius_pt=round(st.conf.radius) if st.conf.radius else None,
                    confidence=st.conf.reason, head_hint=st.conf.hint, calib_error_pt={str(k): v for k, v in st.model.errors().items()}, face=st.face,
                    fps=round(st.fps, 1), gaze=[round(v) for v in st.gaze] if st.gaze else None,
                    cursor=st.cursor_mode, scroll=st.scroll_on, click_samples=len(st.click_X),
                    displays=st.displays, accessibility=macos.ax_trusted(),
                ))
            if path == "/target":
                t = st.target(consume=q.get("consume") == "1")
                if not st.eyes_on and not st.stopped and not (t and t.get("pinned")):   # no gaze: where the mouse is
                    x, y = macos.mouse_location()
                    info = AX.element_at(x, y)
                    t = dict(x=round(x), y=round(y), source="mouse pointer", gaze_level="element",
                             crop=take_crop(st, x, y, info, f"pointer-{int(time.time())}"), **info)
                elif t and not t.get("crop") and time.time() - t["t_end"] < 10:          # still on screen, most likely
                    t["crop"] = take_crop(st, t["x"], t["y"], t, f"fix-{int(time.time())}", t.get("gaze_level") or "window")
                st.crops_until = time.time() + 600
                return self._send(t or {"error": "nothing looked at recently (is the tracker calibrated?)"})
            if path == "/fixations":
                st.crops_until = time.time() + 600
                secs = float(q.get("seconds", 60))
                cut = time.time() - secs
                with st.lock:
                    fx = [f.to_json() for f in st.history
                          if f.committed and f.t_end >= cut and f.info and st.relevant(f)]
                return self._send(fx[-int(q.get("limit", 30)):])
            if st.stopped and path in ("/ask", "/command", "/write", "/pin", "/calibrate", "/recenter"):
                return self._send({"error": "the camera is turned off (menu bar → Turn On Camera)"})
            if path in ("/ask", "/command"):
                if VOICE is None:
                    return self._send({"error": "voice is off (started with --no-voice?)"})
                mode = "claude" if path == "/ask" else "command"
                ok = VOICE.begin(mode, until_silence=True)
                return self._send({"ok": ok, "message": "listening until you stop talking" if ok else "busy"})
            if path == "/pin":
                return self._send(make_pin(st))
            if path == "/calibrate":
                st.ui_queue.put(("calibrate", q.get("display", "all")))
                return self._send({"ok": True, "message": "calibration started on screen"})
            if path == "/recenter" and st.headptr is not None:
                st.headptr.recenter()
                return self._send({"ok": True, "message": "pointer centred"})
            if path == "/recenter":
                st.ui_queue.put(("recenter", None))
                return self._send({"ok": True, "message": "look at the dot"})
            if path == "/cursor":
                st.cursor_mode = q.get("mode", "fixation" if st.cursor_mode == "off" else "off")
                return self._send({"cursor": st.cursor_mode})
            if path == "/scroll":
                st.scroll_on = q.get("on", "0" if st.scroll_on else "1") == "1"
                return self._send({"scroll": st.scroll_on})
            if path == "/hud":     # show a HUD pill, e.g. /hud?kind=sent&text=hello (for testing)
                st.ui_queue.put(("hud", dict(q)) if q.get("kind") != "guide" else ("guide", q.get("key")))
                return self._send({"ok": True})
            if path == "/menu" and q.get("cmd") == "erase_cal":
                return self._send({"error": "only from the menu: it erases your calibration"}, 403)
            if path == "/menu":    # run a menu command, e.g. /menu?cmd=onboarding
                st.ui_queue.put(("menu", q.get("cmd")))
                return self._send({"ok": True})
            if path == "/write" and WRITER is not None and not HANDS.gestures:
                return self._send({"error": "Hand Control is off (menu bar)"})
            if path == "/write" and WRITER is not None:   # /write?do=begin|end
                (WRITER.begin if q.get("do", "begin") == "begin" else WRITER.end)()
                return self._send({"ok": True})
            if path == "/overlay":
                st.ui_queue.put(("overlay_toggle", None))
                return self._send({"ok": True})
            return self._send({"error": "unknown endpoint"}, 404)
    return H


# ====================================================================== UI (main thread)
class UI:
    """Main-thread interface: menu bar item, glass HUD pills, glow, calibration
    screens, camera panel and onboarding (native AppKit, see ui_native.py). Tk only
    drives the run loop and the optional red ring."""
    RING = 34

    HUD = {   # kind -> (SF Symbol, tint, title key, subtitle key, accessory, seconds)
        "transcribing": ("text.bubble.fill", "#0a84ff", "transcribing", "transcribing_sub", "spinner", None),
        "sent": ("paperplane.fill", "#30d158", "sent", None, None, 2.2),
        "pasted": ("doc.on.clipboard.fill", "#30d158", "pasted", None, None, 2.6),
        "no_password": ("lock.fill", "#8e8e93", "no_password", "no_password_sub", None, 3.0),
        "no_lips": ("mouth", "#8e8e93", "nothing", "no_lips_sub", None, 3.0),
        "nothing": ("mic.slash.fill", "#8e8e93", "nothing", "nothing_sub", None, 1.6),
        "cancelled": ("xmark.circle.fill", "#8e8e93", "cancelled", None, None, 1.2),
        "error": ("exclamationmark.triangle.fill", "#ff9f0a", "error", "error_sub", None, 2.6),
        "stt_getting": ("arrow.down.circle", "#0a84ff", "stt_getting", "stt_getting_sub", None, 5.0),
        "stt_ready": ("waveform", "#30d158", "stt_ready", None, None, 3.0),
        "stt_failed": ("waveform.slash", "#ff9f0a", "stt_failed", "stt_failed_sub", None, 5.0),
        "stt_key": ("key.slash", "#ff9f0a", "stt_key", "stt_key_sub", None, 5.0),
        "stt_net": ("wifi.slash", "#ff9f0a", "stt_net", "stt_net_sub", None, 5.0),
        "stt_service": ("exclamationmark.icloud", "#ff9f0a", "stt_service", "stt_net_sub", None, 5.0),
        "model_loading": ("waveform", "#ff9f0a", "model_loading", "model_loading_sub", None, 4.0),
        "no_mic": ("mic.slash.fill", "#ff9f0a", "no_mic", "no_mic_sub", None, 4.0),
        "one_key": ("command", "#0a84ff", "one_key", "one_key_sub", None, 7.0),
        "mic_error": ("mic.slash.fill", "#ff9f0a", "mic_error", None, None, 2.6),
        "imprecise_el": ("scope", "#ff9f0a", "imprecise_el", "imprecise_sub", None, 2.8),
        "imprecise_win": ("scope", "#ff9f0a", "imprecise_win", "imprecise_sub", None, 2.8),
        "done": ("checkmark.circle.fill", "#30d158", "done", None, None, 1.5),
        "not_understood": ("questionmark.circle.fill", "#ff9f0a", "not_understood", None, None, 2.6),
        "cal_done": ("checkmark.seal.fill", "#30d158", "cal_done", None, None, 3.0),
        "cal_failed": ("exclamationmark.triangle.fill", "#ff9f0a", "cal_failed", "cal_failed_sub", None, 4.0),
        "next_field": ("arrow.turn.down.right", "#30d158", "next_field", None, None, 1.8),
        "not_there": ("text.magnifyingglass", "#ff9f0a", "not_there", "not_there_sub", None, 3.0),
        "read_only": ("lock.fill", "#ff9f0a", "read_only", None, None, 2.6),
        "last_field": ("checkmark.rectangle", "#ff9f0a", "last_field", "last_field_sub", None, 3.5),
        "back": ("chevron.left", "#0a84ff", "went_back", None, None, 1.4),
        "forward": ("chevron.right", "#0a84ff", "went_forward", None, None, 1.4),
        "no_back": ("chevron.left", "#ff9f0a", "no_back", None, None, 2.0),
        "no_desktop": ("rectangle.on.rectangle.slash", "#ff9f0a", "no_desktop", "no_desktop_sub", None, 3.5),
        "no_forward": ("chevron.right", "#ff9f0a", "no_forward", None, None, 2.0),
        "undone": ("arrow.uturn.backward", "#30d158", "undone", None, None, 1.6),
        "no_undo": ("arrow.uturn.backward", "#ff9f0a", "no_undo", "no_undo_sub", None, 3.0),
        "say_hour": ("clock", "#0a84ff", "say_hour", "say_hour_sub", None, 4.0),
        "not_set": ("exclamationmark.circle", "#ff9f0a", "not_set", "not_set_sub", None, 3.5),
        "find_file": ("magnifyingglass", "#0a84ff", "find_file", "find_file_sub", None, 4.0),
        "no_option": ("list.number", "#ff9f0a", "no_option", "no_option_sub", None, 3.5),
        "reading": ("pencil.and.scribble", "#0a84ff", "reading", None, "spinner", None),
        "typed": ("character.cursor.ibeam", "#30d158", "typed", None, None, 2.4),
        "ink_empty": ("hand.pinch.fill", "#8e8e93", "ink_empty", "ink_empty_sub", None, 2.6),
        "ink_unreadable": ("scribble.variable", "#ff9f0a", "ink_unreadable", "ink_unreadable_sub", None, 2.8),
        "phone": ("iphone.gen3.radiowaves.left.and.right", "#0a84ff", "phone", "phone_sub", None, 2.6),
        "phone_nothing": ("iphone.gen3", "#8e8e93", "phone_nothing", "phone_nothing_sub", None, 2.4),
        "gestures_on": ("hand.raised.fill", "#30d158", "gestures_on", "gestures_sub", None, 3.2),
        "gestures_off": ("hand.raised.slash.fill", "#8e8e93", "gestures_off", None, None, 1.6),
        "phone_on": ("iphone.gen3", "#30d158", "phone_on", "phone_on_sub", None, 3.2),
        "phone_off": ("iphone.gen3.slash", "#8e8e93", "phone_off", None, None, 1.6),
        "cam_moved": ("video.fill", "#ff9f0a", "cam_moved", "cam_moved_sub", None, 5.0),
        "needs_cal": ("circle.grid.3x3.fill", "#ff9f0a", "needs_cal", None, None, 2.2),
        "paused": ("pause.circle.fill", "#8e8e93", "paused", "paused_sub", None, 3.0),
        "resumed": ("eye.circle.fill", "#30d158", "resumed", None, None, 1.6),
        "no_hands": ("hand.raised.slash.fill", "#ff9f0a", "no_hands", None, None, 2.4),
        "wand_on": ("wand.and.rays", "#bf5af2", "wand_on", "wand_sub", None, 2.6),
        "cam_denied": ("video.slash.fill", "#ff9f0a", "cam_denied", "cam_denied_sub", None, 10.0),
        "cam_missing": ("video.slash.fill", "#ff9f0a", "cam_missing", "cam_missing_sub", None, 10.0),
        "thinking": ("sparkles", "#0a84ff", "thinking", "thinking_sub", "spinner", None),
        "confirm_click": ("cursorarrow.click.2", "#ff9f0a", "confirm_click", "confirm_sub", None, 12.0),
        "confirm_type": ("character.cursor.ibeam", "#ff9f0a", "confirm_type", "confirm_sub", None, 12.0),
        "changed": ("arrow.triangle.2.circlepath", "#ff9f0a", "changed", "changed_sub", None, 3.5),
        "not_running": ("terminal", "#ff9f0a", "not_running", "not_running_sub", None, 5.0),
        "asking": ("questionmark.bubble.fill", "#ff9f0a", "asking", "asking_sub", None, 5.0),
        "ai_chosen": ("checkmark.circle.fill", "#30d158", "ai_chosen", None, None, 2.0),
        "mcp_copied": ("doc.on.clipboard.fill", "#30d158", "mcp_copied", "mcp_copied_sub", None, 6.0),
        "eyes_on": ("eye.fill", "#30d158", "eyes_on", None, None, 2.0),
        "eyes_off": ("eye.slash.fill", "#8e8e93", "eyes_off", "eyes_off_sub", None, 3.0),
        "not_sent": ("doc.on.clipboard", "#ff9f0a", "not_sent", "not_sent_sub", None, 5.0),
        "camera_off": ("video.slash.fill", "#8e8e93", "camera_off", "camera_off_sub", None, 3.0),
        "camera_on": ("video.fill", "#30d158", "camera_on", None, None, 2.5),
        "demo_on": ("record.circle", "#ff453a", "demo_on", "demo_on_sub", None, 3.5),
        "demo_off": ("eye.slash", "#8e8e93", "demo_off", "demo_off_sub", None, 3.0),
        "desk_none": ("iphone.gen3", "#ff9f0a", "desk_none", "desk_none_sub", None, 4.0),
        "airdrop": ("dot.radiowaves.up.forward", "#0a84ff", "airdrop", "airdrop_sub", None, 2.0),
        "airdrop_fail": ("exclamationmark.triangle.fill", "#ff9f0a", "airdrop_fail", None, None, 2.4),
        "wand_off": ("wand.and.rays.inverse", "#8e8e93", "wand_off", None, None, 1.2),
        "mirroring": ("iphone.gen3.radiowaves.left.and.right", "#0a84ff", "mirroring", "mirroring_sub", None, 2.4),
        "touch_on": ("hand.point.up.left.fill", "#0a84ff", "touch_on", "touch_sub", None, 3.4),
        "touch_off": ("hand.raised.slash.fill", "#8e8e93", "touch_off", None, None, 1.4),
        "mirror_glance_on": ("iphone.gen3", "#30d158", "mirror_glance_on", "mirror_glance_sub", None, 3.0),
        "mirror_glance_off": ("iphone.gen3.slash", "#8e8e93", "mirror_glance_off", None, None, 1.6),
    }
    GUIDE = {"closer": ("arrow.down.right.and.arrow.up.left", "closer", "closer_sub"),
             "back": ("arrow.up.left.and.arrow.down.right", "back", "back_sub"),
             "usual": ("figure.seated.side.right", "usual", "usual_sub"),
             "covered": ("video.slash.fill", "covered", "covered_sub"),
             "dark": ("lightbulb.fill", "dark", "dark_sub"),
             "backlit": ("sun.max.fill", "backlit", "backlit_sub"),
             "glare": ("eyeglasses", "glare", "glare_sub"),
             "unclear": ("eye.trianglebadge.exclamationmark", "unclear", "unclear_sub"),
             "far": ("arrow.down.right.and.arrow.up.left", "far", "far_sub"),
             "too_high": ("laptopcomputer", "too_high", "too_high_sub"),
             "edge": ("person.crop.rectangle", "edge", "edge_sub"),
             "unseen": ("person.crop.circle.badge.questionmark", "unseen", "unseen_sub"),
             "slow": ("gauge.with.dots.needle.33percent", "slow", "slow_sub"),
             "moving": ("figure.walk", "moving", "moving_sub")}

    def __init__(self, st: State):
        from . import ui_native as N
        from AppKit import NSApplication
        self.N, self.st = N, st
        self.root = tk.Tk()
        self.root.withdraw()
        # A menu bar app: no Dock icon, no app menu.
        NSApplication.sharedApplication().setActivationPolicy_(1)
        self.main_h = next((d for d in st.displays if d["main"]), st.displays[0])["h"]
        self.overlay_on = st.args.visual == "ring" and st.args.overlay
        self.hidden_until = 0.0
        self.calib = None
        self.paused = False
        self.listening = False
        self._make_overlay()
        self.glow = None
        if st.args.visual == "glow":
            try:
                from .glow import GlowOverlay
                self.glow = GlowOverlay(st.displays, color=st.args.glow_color)
            except Exception as e:
                log("glow overlay failed, using the ring instead:", repr(e))
                self.overlay_on = True
        self.pill = N.Pill(self.main_h, "top")
        self.field = None             # the control that is held or was just reached
        self.outline = N.FieldOutline(self.main_h)
        self.choices = N.ChoicePanel(self.main_h, lambda p: st.ui_queue.put(("pick", p)))
        self.guide = N.Pill(self.main_h, "top2")    # just under the status pill, near the camera
        self.guide_disp = None
        self.guide_key = None
        self.calscreen = N.CalibrationScreen(self.main_h, lambda: st.ui_queue.put(("calib_cancel", None)))
        self.camera = N.CameraPanel(self.main_h)
        self.desk = N.DeskViewPanel(self.main_h)
        self._last_png = None
        self.menu = N.MenuBar(self)
        self.ink = N.InkPad(self.main_h)
        self.drop = N.DropZone(self.main_h, lambda items: st.ui_queue.put(("airdrop", items)))
        self.drop_pinned = False      # shown from the menu (for normal mouse drags too)
        from .hands import Wand
        self.coach = N.HandCoach(self.main_h, (Wand.REGION_X, Wand.REGION_Y))
        self.coach_on = True
        self._drag_since = None
        self._drag_base = N.drag_count()
        self.bold = False
        self._load_settings()
        if st.stopped:                                       # left off last time: stays off
            self._cam_was_shown = bool(st.args.preview or self._cfg.get("camera"))
        elif st.args.preview or self._cfg.get("camera"):     # reopen the panels you left open
            self.camera.toggle(True, d=N.active_display(st))
            st.args.preview = self.camera.shown
        if self._cfg.get("desk") and not st.stopped:
            self.desk.toggle(True, d=N.active_display(st))
        self.onboarding = None
        self._guide_hello = False     # the welcome guide asks you to say hello to your AI
        self._guide_after = False     # calibration was started from the welcome guide
        self._offer, self._offer_next, self._offered = None, 0.0, []
        self._missed, self._top_since = 0, None
        self._asking_key = False
        self._cal_when_ready = False
        self._new_displays = None     # (since, displays): a change that hasn't settled yet
        self._icon_t = 0.0
        self.root.after(16, self.tick)

    # ------------------------------------------------------------- app adapter
    def cmd(self, name):
        """From the menu / native callbacks: never touch Tk inside an AppKit callback
        (it aborts Python), so queue it for the next tick."""
        self.st.ui_queue.put(("menu", name))

    SETTINGS = HOME / "settings.json"

    def _load_settings(self):
        try:
            cfg = json.loads(self.SETTINGS.read_text())
        except Exception:
            cfg = {}
        self._cfg = cfg
        st = self.st
        if self.glow:
            self.glow.visible = cfg.get("glow", True)
            self.glow.follow = cfg.get("glow_follow", True)
        st.conf.guidance = cfg.get("hints", st.conf.guidance)
        st.signs = cfg.get("signs", True) is True
        st.lip_check = cfg.get("lips_only", False) is True       # ("lip_check", from 1.2.3, was on by itself)
        if st.refine is not None:
            st.refine.on = cfg.get("head_help", True) is True
        self._set_bold(cfg.get("bold", False))
        if HANDS is not None:
            HANDS.gestures = cfg.get("gestures", HANDS.gestures)
        st.eyes_on = cfg.get("eyes", True)
        st.cam_id = cfg.get("cam_id")
        st.find_ais(cfg.get("ai"))
        # Phone glance isn't reliable yet: hidden and off unless started with --phone-glance
        st.phone_on = st.args.phone_glance and cfg.get("phone", True) and st.phone.ready
        st.phone_mirror = st.args.phone_glance and cfg.get("phone_mirror", False) and st.phone.ready
        st.air_touch = cfg.get("air_touch", st.air_touch)
        st.air_write = cfg.get("air_write", True)
        self.coach_on = cfg.get("coach", True)
        self.demo = cfg.get("demo", False)
        self.N.set_demo(self.demo)

    def _save_settings(self):
        st = self.st
        cfg = dict(one_key=True, glow=self.glow.visible if self.glow else True, glow_follow=self.glow.follow if self.glow else True,
                   hints=st.conf.guidance, lips_only=st.lip_check, signs=st.signs, head_help=st.refine.on if st.refine is not None else self._cfg.get("head_help", True),
                   bold=self.bold, gestures=HANDS.gestures if HANDS is not None else self._cfg.get("gestures", True),
                   phone=st.phone_on, phone_mirror=st.phone_mirror, air_touch=st.air_touch, air_write=st.air_write,
                   coach=getattr(self, "coach_on", True), demo=getattr(self, "demo", False),
                   login=self.N.login_enabled(), camera=self.camera.shown or (st.stopped and getattr(self, "_cam_was_shown", False)), desk=self.desk.shown,
                   off=st.stopped, eyes=st.eyes_on, cam_id=st.cam_id, mic=st.mic,
                   stt=st.speech.chosen.id, langs=st.speech.langs, stt_keys=st.speech.keys, ai=st.ai.id if st.ai else self._cfg.get("ai"))
        try:
            self.SETTINGS.write_text(json.dumps(cfg, indent=1))
        except Exception:
            pass

    # ------------------------------------------------------------- speech to text
    def choose_speech(self, i):
        s, e = self.st.speech, speech.BY_ID.get(i)
        if e is None or e is s.chosen:
            return
        if e.online and i not in s.keys:
            threading.Thread(target=self._speech_key, args=(i, True), daemon=True).start()
        else:
            self._load_speech(e)

    def _load_speech(self, e, say=True):
        """Switch to an engine (or get new languages for this one) without holding anything up."""
        s = self.st.speech
        if say and e.size and not s.downloaded(e):
            s.next = e
            self.show_hud({"kind": "stt_getting"})

        def go():
            try:
                done = s.choose(e)
            except Exception as err:
                log("speech to text failed to load:", repr(err))
                return hud(self.st, "stt_failed")
            if done and say:
                hud(self.st, "stt_ready")
            log("speech to text:", s.engine.name, s.langs)
            self.st.ui_queue.put(("save", None))
        threading.Thread(target=go, daemon=True).start()

    def _speech_key(self, i, use):
        """Ask for a service's API key. It goes straight from the window into the Keychain."""
        s, e, T = self.st.speech, speech.BY_ID.get(i), self.N.T
        if e is None or not e.online or self._asking_key:
            return
        self._asking_key = True
        try:
            texts = dict(title=T("key_title").replace("{stt}", e.name), text=T("key_text").replace("{stt}", e.name), hint=T("key_hint"),
                         get=T("key_get"), url=e.keys, save=T("key_save"), cancel=T("key_cancel"), remove=T("key_remove"),
                         has="1" if i in s.keys else "0", icon=(self.N.APP_PATH or "") + "/Contents/Resources/AppIcon.icns")
            a = speech.ask_helper("ask-key", i, data=json.dumps(texts).encode(), timeout=900)
        finally:
            self._asking_key = False
        if a.get("saved"):
            s.keys = [k for k in s.keys if k != i] + [i]
            if use:
                self.st.ui_queue.put(("menu", "stt:" + i))
        elif a.get("removed"):
            s.keys = [k for k in s.keys if k != i]
            if s.chosen is e:
                self.st.ui_queue.put(("menu", "stt:" + ("mac" if speech.locales() else "turbo")))
        elif a.get("error") or "saved" in a:
            return hud(self.st, "error")
        self.st.ui_queue.put(("save", None))

    def _set_bold(self, on):
        """Bolder: pick single elements at lower confidence (more selections, more mistakes)."""
        self.bold = on
        c, a = self.st.conf, self.st.args
        c.scale = a.conf_scale * (0.55 if on else 1.0)
        c.element_radius = a.element_radius * (1.5 if on else 1.0)
        c.window_radius = a.window_radius * (1.25 if on else 1.0)

    def _do_cmd(self, name):
        self.__do_cmd(name)
        self._save_settings()

    def __do_cmd(self, name):
        st = self.st
        name = name or ""
        if name in ("phone", "phone_mirror") and not st.args.phone_glance:
            return
        if st.stopped and name in ("camera", "desk", "pause", "recenter", "recalibrate", "quick_cal", "erase_cal"):
            return self.show_hud({"kind": "camera_off"})
        if name == "glow" and self.glow:
            self.glow.toggle()
        elif name == "glow":
            self.overlay_on = not self.overlay_on
        elif name == "glow_follow" and self.glow:
            self.glow.follow = not self.glow.follow
        elif name == "bold":
            self._set_bold(not self.bold)
        elif name == "head_help" and st.refine is not None:
            st.refine.on = not st.refine.on
        elif name == "signs":
            st.signs = not st.signs
        elif name == "lip_check":
            st.lip_check = not st.lip_check
        elif name == "hints":
            st.conf.guidance = not st.conf.guidance
            if not st.conf.guidance:
                self.show_guide(None)
        elif name == "cursor":
            st.cursor_mode = "fixation" if st.cursor_mode == "off" else "off"
        elif name == "scroll":
            st.scroll_on = not st.scroll_on
        elif name == "camera":
            self.camera.toggle(d=self.N.active_display(st))
            st.args.preview = self.camera.shown
        elif name == "demo":
            self.demo = not getattr(self, "demo", False)
            self.N.set_demo(self.demo)
            self.show_hud({"kind": "demo_on" if self.demo else "demo_off"})
        elif name == "login":
            self.N.set_login(not self.N.login_enabled())
        elif name == "desk":
            if self.desk.shown:
                self.desk.toggle(False)
            elif not self.desk.toggle(True, d=self.N.active_display(st)):
                self.show_hud({"kind": "desk_none"})
        elif name == "eyes":
            st.eyes_on = not st.eyes_on
            if not st.eyes_on:
                if self.calib is not None:
                    self._calib_finish(cancel=True)
                st.gaze = None
                self.show_guide(None)
            if st.eyes_on and st.stopped:
                self.__do_cmd("stop")                # it needs the camera
            self.show_hud({"kind": "eyes_on" if st.eyes_on else "eyes_off"})
            self.ask_camera_if_new()
            if st.eyes_on and not st.model.ready and not st.stopped and not st.args.mouse_as_gaze \
                    and (HOME / "onboarded").exists() and permissions.allowed("camera"):
                self.root.after(2500, lambda: self.start_calibration("all"))
        elif name.startswith("ai:"):
            pick = next((a for a in st.ais if a.id == name[3:]), None)
            if pick:
                st.ai = pick
                if pick.bundle:
                    st.composer_bundles.add(pick.bundle)
                if VOICE is not None:
                    VOICE.forget()
                if not (self.onboarding and self.onboarding.win.isVisible()):
                    self.show_hud({"kind": "ai_chosen"})
        elif name.startswith("cam:"):
            st.cam_id, st.cam_again = name[4:] or None, True
            self.show_hud({"kind": "cam_moved"} if st.model.ready else
                          {"kind": "done", "text": (devices.pick_camera(st.cam_id) or {}).get("name", "")})
        elif name.startswith("mic:"):
            st.mic = name[4:] or None
            if VOICE is not None:
                VOICE.rec.mic = st.mic or st.args.mic
            self.show_hud({"kind": "done", "text": (devices.pick_microphone(st.mic) or {}).get("name", "")})
        elif name.startswith("stt:"):
            self.choose_speech(name[4:])
        elif name.startswith("key:"):
            threading.Thread(target=self._speech_key, args=(name[4:], False), daemon=True).start()
        elif name.startswith("lang:"):
            s, x = st.speech, name[5:]
            if x in s.langs:
                s.langs = [k for k in s.langs if k != x] or s.langs
            else:                                    # two at most: the second one makes room
                s.langs = [s.langs[0], x]
            self._load_speech(s.engine, False)
        elif name.startswith("mcp:"):
            from .hands import copy_to_clipboard
            copy_to_clipboard(ai.mcp_setup(name[4:]))
            self.show_hud({"kind": "mcp_copied"})
        elif name == "pause":
            self.paused = st.paused = not self.paused
            if self.paused:
                st.gaze = None
                self.show_guide(None)
        elif name == "stop":
            st.stopped = not st.stopped
            if st.stopped:
                if VOICE is not None:              # the microphone goes off too
                    threading.Thread(target=VOICE.cancel, kwargs=dict(quiet=True), daemon=True).start()
                    VOICE.forget()
                if self.calib is not None:
                    self._calib_finish(cancel=True)
                self._cam_was_shown = self.camera.shown
                self.camera.toggle(False)
                self.desk.toggle(False)
                if HANDS is not None:
                    if HANDS.wand.on:
                        HANDS.wand.stop()          # never leave the mouse button held down
                    if HANDS.writing:
                        HANDS.end_write()
                        st.ui_queue.put(("ink", False))
                st.gaze = None
                self.show_guide(None)
                self.show_hud({"kind": "camera_off"})
            else:
                if getattr(self, "_cam_was_shown", False):
                    self.camera.toggle(True, d=self.N.active_display(st))
                self.show_hud({"kind": "camera_on"})
                self.ask_camera_if_new()
        elif name == "recenter":
            if st.headptr is not None:
                st.headptr.recenter()
            else:
                self.start_calibration("recenter")
        elif name == "recalibrate":
            self.start_calibration("all")
        elif name == "erase_cal":
            if self.calib is not None:
                return
            if not (st.stopped or st.cam_problem or not st.eyes_on):    # can't calibrate now: keep the old one
                st.erase_calibration()
            self.start_calibration("all")
        elif name == "quick_cal":
            self.start_calibration("quick")
        elif name == "gestures":
            if HANDS is None:
                return self.show_hud({"kind": "no_hands"})
            HANDS.gestures = not HANDS.gestures
            if HANDS.gestures and st.stopped:
                self.__do_cmd("stop")                # it needs the camera
            self.show_hud({"kind": "gestures_on" if HANDS.gestures else "gestures_off"})
            self.ask_camera_if_new()
        elif name == "phone":
            if not st.phone.ready:
                return self.show_hud({"kind": "needs_cal"})
            st.phone_on = not st.phone_on
            self.show_hud({"kind": "phone_on" if st.phone_on else "phone_off"})
        elif name == "iphone":
            from . import iphone
            iphone.open_mirroring()
            self.show_hud({"kind": "mirroring"})
        elif name == "air_write":
            st.air_write = not st.air_write
        elif name == "air_touch":
            if HANDS is None:
                return self.show_hud({"kind": "no_hands"})
            st.air_touch = not st.air_touch
        elif name == "phone_mirror":
            if not st.phone.ready:
                return self.show_hud({"kind": "needs_cal"})
            st.phone_mirror = not st.phone_mirror
            self.show_hud({"kind": "mirror_glance_on" if st.phone_mirror else "mirror_glance_off"})
        elif name == "coach":
            self.coach_on = not self.coach_on
        elif name == "dropzone":
            self.drop_pinned = not self.drop_pinned
            if self.drop_pinned:
                self.drop.show(self.N.active_display(st))
            else:
                self.drop.hide()
        elif name == "onboarding":
            self.show_onboarding()
        elif name == "all_gestures":
            self.show_onboarding("gestures")
        elif name == "quit":
            self.quit()

    def refresh_status(self):
        st, T, m = self.st, self.N.T, self.menu
        if st.stopped:
            status = T("m_off")
        elif not st.camera_needed():
            status = T("m_voice_only")
        elif st.cam_problem:
            status = T(st.cam_problem)
        elif self.paused:
            status = T("m_paused")
        elif not st.eyes_on and not st.cond.kind:
            status = f"{T('m_hands_only')} · {st.fps:.0f} fps"
        elif st.cond.kind:
            status = T(st.cond.kind)
        elif not st.face:
            status = "No face in view" if self.N.ui_language() == "en" else "Sem cara à vista"
        else:
            status = f"{T('m_following')} · {st.fps:.0f} fps"
        m.status.setTitle_(status)
        names = {d["id"]: ("MacBook" if d["main"] else f"Display {i + 1}") for i, d in enumerate(st.displays)}
        lv = T("lv_" + (st.conf.level or "none"))
        if st.cond.kind and not (st.stopped or self.paused or st.cam_problem):      # and how to fix it
            return m.detail.setTitle_(T(st.cond.kind + "_sub"))
        m.detail.setTitle_(f"{T('m_screen')}: {names.get(st.screen, '—')}   ·   {T('m_precision')}: {lv}")

    def refresh_menu(self):
        st, T, m = self.st, self.N.T, self.menu
        self.refresh_status()
        on = lambda b: 1 if b else 0
        m.i_glow.setState_(on(self.glow.visible if self.glow else self.overlay_on))
        m.i_follow.setState_(on(self.glow is not None and self.glow.follow))
        m.i_bold.setState_(on(self.bold))
        m.i_hints.setState_(on(st.conf.guidance))
        m.i_head.setState_(on(st.refine is not None and st.refine.on))
        m.i_head.setEnabled_(st.refine is not None)
        m.i_lips.setState_(on(st.lip_check))
        m.i_signs.setState_(on(st.signs))
        m.i_signs.setEnabled_(HANDS is not None)
        m.i_cursor.setState_(on(st.cursor_mode != "off"))
        m.i_scroll.setState_(on(st.scroll_on))
        m.i_camera.setState_(on(self.camera.shown))
        cams, mics = devices.cameras(), devices.microphones()
        m.set_devices(m.cam_menu, "chooseCam:", [(d["id"], d["name"]) for d in cams], st.cam_id,
                      devices.pick_camera(st.cam_id, cams))
        m.set_devices(m.mic_menu, "chooseMic:", [(d["name"], d["name"]) for d in mics], st.mic,
                      devices.pick_microphone(st.mic or st.args.mic, mics))
        m.set_speech(st.speech)
        m.i_cmd.setTitle_(T("m_cmd_mouse" if st.camera_off() else "m_cmd"))
        m.i_stop.setTitle_(T("m_turn_on") if st.stopped else T("m_turn_off"))
        m.i_stop.setImage_(self.N.symbol("video.fill" if st.stopped else "video.slash", 13, self.N.NSFontWeightRegular))
        m.i_desk.setState_(on(self.desk.shown))
        m.i_demo.setState_(on(getattr(self, "demo", False)))
        if m.i_login is not None:
            m.i_login.setState_(on(self.N.login_enabled()))
        m.i_pause.setState_(on(self.paused))
        m.i_phone.setState_(on(st.phone_on))
        m.i_touch.setState_(on(HANDS is not None and st.air_touch))
        m.i_phone_mirror.setState_(on(st.phone_mirror))
        m.i_drop.setState_(on(self.drop_pinned))
        m.i_coach.setState_(on(self.coach_on))
        m.i_write.setState_(on(st.air_write))
        m.i_gwrite.setHidden_(not st.air_write)
        m.hands.switch.setEnabled_(HANDS is not None)
        m.show_modes(eyes=bool(st.eyes_on), hands=HANDS is not None and HANDS.gestures,
                     glow=bool(self.glow is not None and self.glow.visible), glance=bool(st.args.phone_glance),
                     off=bool(st.stopped))
        st.find_ais()
        m.i_ai.setTitle_(self._t("m_ai"))
        m.set_ais(st.ais, st.ai)

    GUIDE_FILE = HOME / "guide.json"             # where the guide was, and what it already asked for

    def _guide(self, **change):
        try:
            g = json.loads(self.GUIDE_FILE.read_text())
        except Exception:
            g = {}
        if change:
            g.update(change)
            try:
                self.GUIDE_FILE.write_text(json.dumps(g))
            except Exception:
                pass
        return g

    def permissions(self):
        """For the guide: what is allowed, what was asked before, and if it takes a restart."""
        p = permissions.status()
        asked = self._guide().get("asked", [])
        return dict(p, asked=[k for k in permissions.KINDS if k in asked or p[k] is False and k in ("camera", "microphone")],
                    reopen=bool(self.N.APP_PATH) and p["input"] is True and not self.st.start_parts())

    def ask_permission(self, kind):
        """One at a time, and only after a click."""
        if kind not in permissions.KINDS or permissions.allowed(kind):
            return
        again = kind in self.permissions()["asked"]
        if again and not self.N.APP_PATH:         # it belongs to the terminal app: only Settings can change it
            return self.N.open_settings(kind)
        self._guide(asked=sorted({*self._guide().get("asked", []), kind}))
        def go():
            permissions.look_again()              # allowed in Settings meanwhile?
            if not permissions.allowed(kind):
                self.st.ui_queue.put(("ask", (kind, again)))
        threading.Thread(target=go, daemon=True).start()

    def ask_camera_if_new(self):
        """Something that needs the camera was just switched on."""
        if not self.st.stopped and self.st.camera_needed() and permissions.allowed("camera") is None:
            self.ask_permission("camera")

    def reopen(self):
        import subprocess
        subprocess.Popen(["/bin/sh", "-c", 'sleep 2; exec /usr/bin/open "$1"', "reopen", self.N.APP_PATH],
                         start_new_session=True)
        self.quit()

    def launcher_name(self):
        """The app macOS attributes our permissions to (whoever started us)."""
        import subprocess
        pid = os.getppid()
        for _ in range(12):
            try:
                out = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True,
                                     text=True).stdout.strip()
                ppid, comm = out.split(None, 1)
            except Exception:
                break
            if ".app/" in comm:
                name = comm.split(".app/")[0].rsplit("/", 1)[-1]
                return name[:1].upper() + name[1:]
            pid = int(ppid)
            if pid <= 1:
                break
        return "Terminal"

    def show_onboarding(self, page=None):
        if page is None:                          # macOS may restart the app halfway through
            page = self._guide().get("page", 0)
        if self.onboarding is None:
            self.onboarding = self.N.Onboarding(self, Path(__file__).with_name("onboarding.html"))
        self.onboarding.show(page)

    def onboarding_message(self, msg):
        self.st.ui_queue.put(("onboard", msg))

    @staticmethod
    def _page(msg):
        """Where the guide goes on if macOS restarts the app."""
        return msg.get("page") if msg.get("page") in ("try", "ais", "cal") else "perms"

    def _onboarding_message(self, msg):
        st = self.st
        a = msg.get("action")
        if a == "settings":
            self.N.open_settings(msg.get("pane"))
        elif a == "ask":
            self._guide(page=self._page(msg))
            self.ask_permission(msg.get("kind"))
        elif a == "perms":
            st.start_parts()
            if self.onboarding is None:
                return
            self.onboarding.update_perms()
            if self.onboarding.win.isVisible() and not (permissions.allowed("screen") and permissions.allowed("input")):
                threading.Thread(target=permissions.look_again, daemon=True).start()
        elif a == "reopen" and self.N.APP_PATH:
            self._guide(page=self._page(msg))
            self.reopen()
        elif a == "login":
            self._do_cmd("login")
        elif a == "ais":
            self.onboarding.update_ais()
        elif a == "get_ai" and msg.get("id") in ai.GET:
            import webbrowser
            webbrowser.open(ai.GET[msg["id"]])
        elif a == "ai":
            self._do_cmd("ai:" + str(msg.get("id")))
        elif a == "page":
            st.try_field = None
            self._guide_hello = bool(msg.get("hello"))
            st.cal_page = time.time() if msg.get("cal") and self.onboarding.win.isVisible() else None
        elif a == "hand":                         # several times a second, on the pages you practise on
            if not self.onboarding.win.isVisible():
                st.cal_page = st.try_field = None
                return
            st.try_field = self.onboarding.on_screen(msg.get("field"), self.main_h)
            seen = HANDS is not None and time.time() - HANDS.status.get("t", 0) < 0.6
            self.onboarding.tell("setHand", dict(
                cam=HANDS is not None and not st.stopped and not st.cam_problem and permissions.allowed("camera") is True,
                on=HANDS is not None and HANDS.gestures, paused=st.paused, seen=seen,
                hint=HANDS.status.get("hint") if seen else None, mic=VOICE is not None,
                speech=VOICE is not None and VOICE.model_ready, keys=st.keys_on(), nocam=st.stopped or st.cam_problem == "cam_missing",
                signs=HANDS is not None and not st.paused and (HANDS.gestures or HANDS.signs)))
        elif a == "hands_on":
            if HANDS is not None and not HANDS.gestures:
                self._do_cmd("gestures")
        elif a == "thumb":
            if st.cal_page and self.onboarding.win.isVisible():
                return self.onboarding.tell("thumb")
            st.cal_page = None
        elif a == "heard":
            self.onboarding.tell("heard", msg.get("text", ""))
        elif a == "gestures":
            (HOME / "onboarded").touch()
            self._guide(page=0)
            self.show_onboarding("gestures")
        elif a == "close_list":
            self.onboarding.close()
        elif a == "calibrate" and st.cam_problem == "cam_missing":      # nothing to calibrate with: stay here
            self.show_hud({"kind": "cam_missing"})
        elif a in ("close", "calibrate"):
            st.cal_page = st.try_field = None
            (HOME / "onboarded").touch()
            self._guide(page=0)
            self.onboarding.close()
            if a == "calibrate" and permissions.allowed("camera") is not True:
                st.eyes_on = True
                self._save_settings()
                self._cal_when_ready = True          # once you've clicked Allow
                return self.ask_permission("camera")
            if a == "calibrate":
                st.eyes_on, st.stopped = True, False
                self._save_settings()
                def start(tries=12):
                    if st.cam_problem and tries:                   # only just allowed, or turned on again
                        return self.root.after(500, lambda: start(tries - 1))
                    self.start_calibration("all")
                    self._guide_after = self.calib is not None     # then the guide again
                    if self.calib is None:
                        self.root.after(2600, lambda: self.show_onboarding("cal"))
                self.root.after(700, start)

    def check_displays(self):
        """A display came, went, moved or changed size: every overlay is placed from these."""
        st, now = self.st, macos.displays()
        if now == st.displays or not any(d["main"] for d in now):
            self._new_displays = None
            return
        if self._new_displays is None or self._new_displays[1] != now:
            self._new_displays = (time.time(), now)
        if time.time() - self._new_displays[0] < 1.5:
            return
        self._new_displays = None
        log(f"displays changed: {len(now)}")
        st.displays = now
        self.main_h = next(d for d in now if d["main"])["h"]
        if self.calib is not None:
            self._calib_finish(cancel=True)
        else:
            st.load()                                # moves the calibration along with its screen
        for w in (self.pill, self.guide, self.calscreen, self.camera, self.desk, self.ink, self.drop, self.coach):
            w.main_h = self.main_h
        if self.glow:
            from .glow import GlowOverlay
            old = self.glow
            old.close()
            for s in old.screens.values():
                self.N.unshare(s.window)
            self.glow = GlowOverlay(now, color=old.color)
            self.glow.visible, self.glow.follow = old.visible, old.follow

    def quit(self):
        release_mouse()
        try:
            self.calscreen.close()
            if self.glow:
                self.glow.close()
        finally:
            os._exit(0)

    # ------------------------------------------------------------- HUD
    def _t(self, key):
        e = self.st.speech.chosen
        return self.N.T(key).replace("{ai}", self.st.ai.name if self.st.ai else "AI") \
            .replace("{stt}", e.name).replace("{size}", e.size).replace("{now}", self.st.speech.engine.name)

    def _near(self):
        """(display, frame) of the control you're talking to, so the pill shows beside it."""
        f = self.choices.frame if self.choices.visible else self.field and self.field["frame"]
        d = f and macos.display_at(*middle(f), self.st.displays)
        return (d, f) if d else None

    def show_hud(self, ev):
        kind = ev.get("kind")
        ob = self.onboarding
        if kind in ("sent", "pasted") and ob is not None and ob.win.isVisible() and self._guide_hello:
            ob.tell("sent", kind == "pasted")         # your hello: see the answer, then the guide again
            if kind == "sent":
                self.root.after(5000, lambda: ob.win.isVisible() and self._guide_hello and ob.front())
        d = self.N.active_display(self.st)
        if kind == "listening":
            self.listening = True
            key = {"claude": "listening_hand" if ev.get("hand") else "listening_ai", "dictate": "listening_field",
                   "mouse": None, "field": "listening_type", "window": "listening_win"}.get(ev.get("mode"), "listening_cmd")
            if ev.get("mode") == "choose" and VOICE.control:
                k = VOICE.control["kind"]
                key = "listening_" + (k if k in ("switch", "file", "list", "selection") or k in pickers.KINDS else "choice")
                if k == "selection":
                    key = {"say_replace": "listening_replace", "ask": "listening_ask"}.get(
                        VOICE.control.get("want"), key if VOICE.control["editable"] else "listening_read")
            self.pill.show(d, "waveform", "#ff375f", self.N.T("listening"), self._t(key) if key else "", "meter", near=self._near())
            self.outline.paint("#ff375f")
            return
        self.listening = False
        spec = self.HUD.get(kind)
        if spec is None:
            return
        icon, tint, title, sub, acc, secs = spec
        if kind == "transcribing" and self.st.speech.engine.online:
            sub = "transcribing_net"
        subtitle = self._t(sub) if sub else ""
        title = self._t(title)
        text = (ev.get("text") or "").strip()
        if kind in ("confirm_click", "confirm_type"):
            if self._hands():
                subtitle = self._t("confirm_hand")
            title = title.replace("{what}", text if len(text) < 50 else text[:47] + "…")
        elif text and kind in ("sent", "pasted", "not_understood", "typed", "not_there"):
            subtitle = "“" + (text if len(text) < 60 else text[:57] + "…") + "”"
        elif text and kind in ("done", "phone", "next_field"):
            subtitle = text
        if ev.get("note"):                   # an online service failed, so macOS did it
            subtitle, secs = self._t(ev["note"]), 5.0
        if ev.get("no_shot"):                # it went without a picture: say why
            icon, tint, subtitle, secs = "photo.badge.exclamationmark", "#ff9f0a", self._t(ev["no_shot"]), 6.0
        self.pill.show(d, icon, tint, title, subtitle, acc, secs, near=self._near())
        self.outline.paint(tint)

    def _hand_up(self):
        """A hand was in view just now: you may be answering with your thumb."""
        return self._hands() and time.time() - HANDS.status.get("t", 0) < 1.5

    def show_guide(self, key):
        if self._offer and key and self._hand_up():
            return
        if key == self.guide_key:
            return
        self.guide_key = key
        if not key or key not in self.GUIDE or self.calib is not None or self.paused or self.st.stopped:
            self.guide.hide()
            return
        self._offer = self.st.offered = None         # it uses the same pill
        icon, title, sub = self.GUIDE[key]
        d = self.N.active_display(self.st)
        self.guide_disp = d["id"]
        self.guide.show(d, icon, "#ff9f0a", self.N.T(title), self.N.T(sub))

    # ------------------------------------------------------------- optional red ring
    def _make_overlay(self):
        r = self.RING
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.title("gaze-overlay")
        w.wm_attributes("-topmost", True)
        try:
            w.wm_attributes("-transparent", True)
            w.config(bg="systemTransparent")
            c = tk.Canvas(w, width=r, height=r, bg="systemTransparent", highlightthickness=0)
        except tk.TclError:
            c = tk.Canvas(w, width=r, height=r, highlightthickness=0)
        c.create_oval(4, 4, r - 4, r - 4, outline="#ff3b30", width=3)
        c.pack()
        w.geometry(f"{r}x{r}+-10000+-10000")
        self.overlay, self.overlay_canvas = w, c
        self.root.update_idletasks()
        self.root.after(300, self._configure_native_overlay)

    def _configure_native_overlay(self):
        try:
            from AppKit import NSApplication
            for nsw in NSApplication.sharedApplication().windows():
                if str(nsw.title()) == "gaze-overlay":
                    nsw.setIgnoresMouseEvents_(True)
                    self.N.share(nsw)
                    nsw.setLevel_(1000)
                    nsw.setCollectionBehavior_(1 | 16)
                    nsw.setHasShadow_(False)
        except Exception as e:
            log("overlay native config failed:", e)

    # ------------------------------------------------------------- loop
    def tick(self):
        """One beat of the interface. Whatever goes wrong in one, the next still comes."""
        try:
            self._tick()
        except Exception as e:
            if repr(e) != getattr(self, "_tick_error", None):
                self._tick_error = repr(e)
                log("ui tick error:", repr(e))
        st = self.st
        # with the camera off nothing moves on screen: a slow beat keeps the menu, the queue and the voice keys alive
        idle = not self.listening and self.calib is None
        self.root.after(100 if idle and (self.paused or st.stopped or not st.camera_needed()) and not st.args.mouse_as_gaze
                        else 16, self.tick)

    def _tick(self):
        st = self.st
        try:
            while True:
                kind, arg = st.ui_queue.get_nowait()
                if kind == "calibrate":
                    self.start_calibration(arg)
                elif kind == "recenter":
                    self.start_calibration("recenter")
                elif kind == "overlay_hide":
                    if not self.glow:
                        self.hidden_until = time.time() + arg
                elif kind == "overlay_toggle":
                    self.cmd("glow")
                elif kind == "ripple":
                    if self.glow:
                        self.glow.ripple(*arg[:2], color=arg[2] if len(arg) > 2 else None)
                elif kind == "hud":
                    self.show_hud(arg)
                elif kind == "guide":
                    self.show_guide(arg)
                elif kind == "field":
                    self.field = arg
                    if arg:
                        self.outline.show(arg["frame"], "#bf5af2")
                    else:
                        self.outline.hide()
                elif kind == "choice":
                    if arg:
                        self.choices.show(arg, macos.display_at(*middle(arg["control"]["frame"]), st.displays)
                                          or self.N.active_display(st),
                                          self.choices.page if self.choices.visible and self.choices.ch is arg else 0)
                        if self.listening:             # it was beside the control: move it out of the way
                            self.pill.move(self._near())
                    else:
                        self.choices.hide()
                elif kind == "pick":
                    i = self.choices.hit(*arg)
                    ch = st.choice
                    if ch is not None and i != "more":
                        threading.Thread(target=close_choice if i is None else choose_option,
                                         args=(st, ch) if i is None else (st, ch, i), daemon=True).start()
                        if i is None and (ch.get("picker") or ch.get("local")) and not self.choices.over(*arg):
                            macos.click(*arg)          # next to our calendar or number pad: you meant what's there
                elif kind == "menu":
                    self._do_cmd(arg)
                elif kind == "speech":
                    self._load_speech(arg)
                elif kind == "save":
                    self._save_settings()
                elif kind == "offer_no":
                    self._end_offer()
                elif kind == "offer_yes":
                    if self._offer:
                        self.start_calibration("quick")
                elif kind == "onboard":
                    self._onboarding_message(arg)
                elif kind == "ask":
                    permissions.ask(*arg, done=lambda: st.ui_queue.put(("onboard", {"action": "perms"})))
                elif kind == "drag":
                    self._drag_since = time.time() if arg else None
                    if not arg and not self.drop_pinned:
                        self.root.after(400, lambda: None if self._drag_since or self.drop_pinned else self.drop.hide())
                elif kind == "airdrop":
                    if not self.drop_pinned:
                        self.drop.hide()
                    ok = self.N.airdrop(arg)
                    log("airdrop:", len(arg), "item(s)", "ok" if ok else "unavailable")
                    self.show_hud({"kind": "airdrop" if ok else "airdrop_fail"})
                elif kind == "press":
                    if self.glow:
                        self.glow.hold_ring(arg, Wand_HOLD())
                elif kind == "calib_cancel":
                    self._calib_finish(cancel=True)
                elif kind == "ink":
                    if arg:
                        self.pill.hide()
                        self.ink.show(self.N.active_display(st))
                    else:
                        self.ink.hide()
                elif kind == "lock":
                    if self.glow:
                        self.glow.lock(arg)
                elif kind == "flash":
                    if self.glow:
                        self.glow.ripple(*arg, color="#30d158")
        except queue.Empty:
            pass
        except Exception as e:
            log("ui error:", repr(e))

        hide = self.calib is not None or self.paused or st.stopped or not st.eyes_on
        if self.glow:
            try:
                self.glow.update(None if hide else st.gaze, st.screen, st.detector.cur, hidden=hide,
                                 level=st.conf.level, radius=st.conf.radius)
                st.selected = None if hide else self.glow.selection()
            except Exception as e:
                log("glow error:", repr(e))
                self.glow = None
        if self.overlay_on and st.gaze and not hide and time.time() > self.hidden_until:
            r = self.RING
            self.overlay.geometry(f"+{int(st.gaze[0] - r / 2)}+{int(st.gaze[1] - r / 2)}")
        else:
            self.overlay.geometry("+-10000+-10000")

        self.pill.tick()
        self._tick_offer(hide)
        if self.guide_key and self.guide.visible and self.st.screen != self.guide_disp:
            key, self.guide_key = self.guide_key, None     # follow you to the screen you look at
            self.show_guide(key)
        self._tick_coach()
        if HANDS is not None and HANDS.wand.on and not HANDS.wand.down:
            self._drag_base = self.N.drag_count()      # so the next change is this drag
        if self._drag_since and not self.drop.visible and time.time() - self._drag_since > 0.35 \
                and self.N.drag_count() != self._drag_base and self.N.drag_has_item():
            d = macos.display_at(*macos.mouse_location(), st.displays) or self.N.active_display(st)
            self.drop.show(d)
        if self.ink.visible and HANDS is not None:
            self.ink.update(*HANDS.snapshot())
        if self.listening and VOICE is not None:
            self.pill.set_level(VOICE.rec.level)
            self.outline.set_level(VOICE.rec.level)
        if self.choices.visible:
            self.choices.point(macos.mouse_location())
        st.args.preview = self.camera.shown
        if self.camera.shown and st.preview_png and st.preview_png is not self._last_png:
            self._last_png = st.preview_png
            self.camera.set_png_b64(st.preview_png)
            if not getattr(self, "_cam_logged", False):
                self._cam_logged = True
                log("camera panel: showing live frames")
        now = time.time()
        if now - self._icon_t > 0.4:
            self._icon_t = now
            self.refresh_status()             # stays true while the menu is open
            state = ("listening" if self.listening and not self.paused else "off" if st.stopped else "paused" if self.paused
                     else "noface" if st.eyes_on and (not st.face or st.cond.kind not in (None, "moving")) and not st.args.mouse_as_gaze else "idle")
            if state != getattr(self, "_icon_state", None):
                self._icon_state = state
                self.menu.set_icon(state)
            self.check_displays()
            panels = (self.camera.shown, self.desk.shown)
            if panels != getattr(self, "_panels", panels) and not st.stopped:
                self._save_settings()              # closed with its own button: stays closed next time
            self._panels = panels
            if self.desk.session is not None and self.desk.session.isRunning() and not self.desk.shown:
                self.desk.toggle(False)            # closed with its own button: that camera goes off too
                self._save_settings()
            if self._cal_when_ready and (st.stopped or not st.eyes_on or st.model.ready):
                self._cal_when_ready = False
            elif self._cal_when_ready and st.face and not st.cam_problem:
                self._cal_when_ready = False
                self.start_calibration("all")

    OFFER_AFTER, OFFER_FAR, OFFER_S, OFFER_EVERY, OFFER_GAP, LOOK_S = 12.0, 6.0, 10.0, 1800.0, 120.0, 1.5
    TOP_S, MISSED = 12.0, 3

    def _new_place(self, now):
        """Not offered lately from about here. Sitting and standing are asked about separately."""
        st = self.st
        seen = list(st.recent_samples)
        if not seen:
            return None
        if st.screen not in st.model.screens:
            return None
        here = stance([s.vec for s in seen], st.model.screens[st.screen].ref["k"])
        self._offered = [o for o in self._offered if now - o[0] < self.OFFER_EVERY]
        return None if any(o[1] == st.screen and stances_apart(here, o[2]) < (6 if st.conf.tilted else 10)
                           for o in self._offered) else (now, st.screen, here)

    def _tick_offer(self, hide):
        """You've settled somewhere new: offer to learn it. After 12 seconds when you just
        sit a bit differently, after a few when it's another place altogether (you stood up),
        and after half a minute when only your head is held differently (leaning back).
        Looking at the offer is enough to start, or a tap on the command key. Looked at and
        let go, it won't be back from that place for long; not even seen, it asks again."""
        st, now = self.st, time.time()
        o = self._offer
        hand = bool(o) and now - o["born"] < 25 and self._hand_up()      # raising it moves you, and can hide your face
        busy = hide or self.listening or not st.model.ready or st.headptr is not None \
            or (self.onboarding is not None and self.onboarding.win.isVisible()) \
            or not hand and (not st.face or st.conf.moving or st.cond.kind)
        if o is None:
            away, still = st.conf.away_since, st.conf.still_since
            if not away and not st.conf.tilted:
                self._missed = 0
            if busy or not still or self.guide.visible or not st.conf.guidance or now < self._offer_next \
                    or not (st.conf.tilted or away and
                            now - max(away, still) >= (self.OFFER_FAR if st.conf.far_off else self.OFFER_AFTER)):
                self._top_since = None
                return
            d = self.N.active_display(st)
            top = self._looks_at_top(d)           # reading there, or it only seems so from this new place
            if top:
                self._top_since = self._top_since or now
                if now - self._top_since < self.TOP_S:
                    return
            self._top_since = None
            place = self._new_place(now)
            if place is None:
                return
            self._offered.append(place)
            self._offer_next = now + self.OFFER_GAP
            st.conf.quiet_until = now + self.OFFER_EVERY / 3
            far = st.conf.far_off
            # already "looking" there: that says nothing, so look away first (or tap the key)
            st.offered = now
            self._offer = dict(d=d, until=now + self.OFFER_S, born=now, t=now, look=0.0, far=far, stuck=top, seen=False)
            self.guide.show(d, "figure.stand" if far else "figure.seated.side.right", "#0a84ff",
                            self.N.T("offer_far" if far else "offer"), self.N.T("offer_thumb" if self._hands() else "offer_tap" if self._can_tap() else "offer_sub"), "meter")
            return
        looking = self._looks_at_top(o["d"], 1.6 if o["far"] else 1)
        o["stuck"] = o["stuck"] and looking
        looking = looking and not o["stuck"]
        o["look"] = max(0.0, o["look"] + (now - o["t"]) * (1 if looking else -2))
        o["seen"] = o["seen"] or o["look"] > 0.4
        o["t"] = now
        self.guide.set_level(o["look"] / self.LOOK_S / 18)
        if busy or (now > o["until"] and not looking and not hand):
            self._missed += 1
            if not o["seen"] and self._missed < self.MISSED and self._offered:
                self._offered[-1] = (now - self.OFFER_EVERY + self.OFFER_GAP, *self._offered[-1][1:])
            self._end_offer()
        elif o["look"] >= self.LOOK_S:
            self.start_calibration("quick")

    def _hands(self):
        return HANDS is not None and (HANDS.gestures or HANDS.signs) and not self.st.stopped

    def _can_tap(self):
        a = self.st.args
        return self.st.keys_on() and a.voice and a.command_key == "right_command"

    def _end_offer(self):
        self.st.offered = None
        if self._offer:
            self._offer = None
            self.guide.hide()

    def _looks_at_top(self, d, slack=1):
        """Looking at the pill, give or take: from a new position the gaze is a bit off."""
        g = self.st.gaze
        return bool(g) and self.st.screen == d["id"] and abs(g[0] - d["x"] - d["w"] / 2) < 330 * slack \
            and g[1] - d["y"] < 190 * slack

    def _tick_coach(self):
        """Hand guide: visible while gestures/wand/writing are on and a hand was seen
        in the last few seconds (or when one is needed but missing)."""
        if HANDS is None or not self.coach_on or not (HANDS.gestures or HANDS.writing) or self.st.stopped:
            return self.coach.hide()
        stt = HANDS.status
        recent = time.time() - stt.get("t", 0) < 4.0
        if not (recent or HANDS.wand.on or HANDS.writing):
            return self.coach.hide()
        d = macos.display_at(*macos.mouse_location(), self.st.displays) if HANDS.wand.on else None
        self.coach.show(d or self.N.active_display(self.st))
        self.coach.update(stt)

    # ------------------------------------------------------------- calibration
    def start_calibration(self, which):
        st = self.st
        if self.calib is not None:
            return
        if st.stopped or st.cam_problem:
            return self.show_hud({"kind": "camera_off" if st.stopped else st.cam_problem})
        if not st.eyes_on:
            return self.show_hud({"kind": "eyes_off"})
        self._new_displays = (0.0, macos.displays())        # no waiting for it to settle
        self.check_displays()
        if self.paused:
            self.paused = st.paused = False
        self._end_offer()
        self.show_guide(None)
        self.pill.hide()
        if which == "quick" and st.screen not in st.model.screens:
            which = "all"                         # nothing to add to yet
        if which == "quick":
            d = self.N.active_display(st)
            first = max([int(g) for g in st.calib_G] + [0]) + 1
            grid = [(0.5, 0.5), (0.12, 0.14), (0.88, 0.86), (0.88, 0.14), (0.12, 0.86)]
            points = [(first + i, d, (d["x"] + fx * d["w"], d["y"] + fy * d["h"])) for i, (fx, fy) in enumerate(grid)]
        elif which == "recenter":
            d = self.N.active_display(st)
            points = [(0, d, (d["x"] + d["w"] / 2, d["y"] + d["h"] / 2))]
        else:
            ds = st.displays if which in ("all", None) else \
                [d for i, d in enumerate(st.displays) if str(i) == str(which)] or st.displays[:1]
            points = []
            others = [i for i, d in enumerate(st.calib_D) if len(ds) < len(st.displays) and d not in {x["id"] for x in ds}]
            first = max([int(st.calib_G[i]) for i in others] + [-1]) + 1        # one screen: the others stay
            for d in ds:
                grid = [(fx, fy) for fy in (0.08, 0.5, 0.92) for fx in (0.06, 0.5, 0.94)]
                grid += [(0.28, 0.29), (0.72, 0.29), (0.28, 0.71), (0.72, 0.71)]
                random.shuffle(grid)
                points += [(first + len(points) + i, d, (d["x"] + fx * d["w"], d["y"] + fy * d["h"]))
                           for i, (fx, fy) in enumerate(grid)]
            with st.lock:
                for name in ("calib_X", "calib_Y", "calib_G", "calib_D", "calib_S"):
                    v = getattr(st, name)
                    setattr(st, name, [v[i] for i in others])
                st.click_X.clear()
                st.click_Y.clear()
                st.click_D.clear()
        self.calib = dict(mode=which, points=points, i=-1, disp=None, n0=len(st.calib_X))
        st.calibrating = True
        log(f"calibration: {len(points)} dots")
        self._calib_intro()

    def _calib_intro(self):
        T = self.N.T
        d = self.calib["points"][0][1]
        self.calib["disp"] = d["id"]
        bad = self.st.cond.kind                    # dots seen badly would teach it wrong: say so first
        if bad and not self.calib.get("warned"):
            self.calib["warned"] = True
            self.calscreen.message(d, T(bad), T(bad + "_sub") + "\n" + T("cal_soon"))
            return self._after(6000, self._calib_intro)
        if self.calib["mode"] == "recenter":
            self.calscreen.message(d, T("cal_recenter"), "")
            delay = 1400
        elif self.calib["mode"] == "quick":
            self.calscreen.message(d, T("quick_title"), T("quick_intro"))
            delay = 1800
        else:
            self.calscreen.message(d, T("cal_title"), T("cal_intro") + "\n" + T("cal_intro2"))
            delay = 3800
        self._after(delay, self._calib_next)

    def _after(self, ms, do):
        """Like root.after, but only while this same calibration is still running."""
        c = self.calib
        self.root.after(ms, lambda: do() if self.calib is c else None)

    def _calib_next(self):
        c = self.calib
        if c is None:
            return
        c["i"] += 1
        if c["i"] >= len(c["points"]):
            return self._calib_finish()
        idx, d, (gx, gy) = c["points"][c["i"]]
        if c["disp"] != d["id"]:
            # New screen: give the head time to turn before any samples are taken.
            c["disp"] = d["id"]
            c["i"] -= 1
            self.calscreen.message(d, self.N.T("cal_switch"), self.N.T("cal_switch_sub"))
            self._after(2200, self._calib_next)
            return
        self.calscreen.dot(d, gx, gy, c["i"] + 1, len(c["points"]))
        self._after(850, lambda: self._collect(idx, (gx, gy), d["id"]))

    def _collect(self, idx, pt, did):
        if self.calib is None:
            return
        if self.calib["mode"] == "recenter":
            self.calib["recenter_pt"] = pt
            self._after(1000, self._calib_finish)
            return
        self.st.collecting = (idx, pt, did)
        self._after(1000, self._stop_collect)

    def _stop_collect(self):
        self.st.collecting = None
        self._calib_next()

    def _calib_finish(self, cancel=False):
        c, st = self.calib, self.st
        st.collecting, self._cal_ok = None, False
        if c is None:
            return
        self.calscreen.close()
        self.calib = None
        st.calibrating = False
        if self._guide_after:
            self._guide_after = False
            self.root.after(2600, lambda: self.show_onboarding("levels" if self._cal_ok else "cal"))
        if cancel:
            log("calibration cancelled")
            self.show_hud({"kind": "cancelled"})
            st.load()
            return
        if c["mode"] == "recenter":
            samples = [s for s in list(st.recent_samples)[-8:] if abs(time.time() - s.t) < 1]
            did = c["points"][0][1]["id"]
            if len(samples) < 3:                     # your face wasn't in view just now
                return self.show_hud({"kind": "cal_failed"})
            if st.model.ready and did in st.model.screens:
                vec = np.mean([s.vec for s in samples], axis=0)
                with st.lock:
                    st.model.set_bias(did, c["recenter_pt"], vec)
                st.filter = OneEuro(st.args.min_cutoff, st.args.beta)
                if st.refine:
                    st.refine.reset()
                st.save()
                log(f"recentered display {did}, offset {st.model.screens[did].model.bias.round(0).tolist()} pt")
                self.show_hud({"kind": "done", "text": self.N.T("m_recenter")})
            return
        n = self._calib_keep_seen(c)
        if n < 30:
            log(f"calibration failed: only {n} usable samples (is your face visible and lit?)")
            self.show_hud({"kind": "cal_failed"})
            st.load()
            return
        if c["mode"] == "quick":
            st.add_spot(c["n0"])
        else:
            kept = {d: st.model.bias(d) for d in set(st.calib_D[:c["n0"]])}
            try:
                st.refit()
            except Exception as e:
                log("calibration failed:", repr(e))
                self.show_hud({"kind": "cal_failed"})
                return st.load()
            for d, b in kept.items():                # screens that weren't calibrated again
                if d in st.model.screens:
                    st.model.screens[d].model.bias = b
            st.learn_spots()                         # forget the old positions of the new ones
        st.filter = OneEuro(st.args.min_cutoff, st.args.beta)
        if st.refine:
            st.refine.reset()
        st.save()
        if c["mode"] == "quick":
            log(f"quick calibration: {len(st.model.screens[c['disp']].spots)} extra head position(s) on display {c['disp']}")
            return self.show_hud({"kind": "cal_done"})
        self._cal_ok = True
        log(f"calibrated with {n} samples:")
        st.log_quality()
        self.show_hud({"kind": "cal_done"})

    def _calib_keep_seen(self, c):
        """Drop screens where your face was lost for most dots. Returns how many samples are left."""
        st, need = self.st, 4 if c["mode"] == "quick" else 9
        with st.lock:
            new = range(c["n0"], len(st.calib_X))
            per = collections.Counter((st.calib_D[i], int(st.calib_G[i])) for i in new)
            dots = collections.Counter(d for (d, g), k in per.items() if k >= 5)
            keep = [i for i in range(len(st.calib_X)) if i < c["n0"] or dots[st.calib_D[i]] >= need]
            for name in ("calib_X", "calib_Y", "calib_G", "calib_D", "calib_S"):
                v = getattr(st, name)
                setattr(st, name, [v[i] for i in keep])
            return len(keep) - c["n0"]

    def run(self):
        self.root.mainloop()


# ====================================================================== main
def list_cameras():
    for i in range(6):
        cap = cv2.VideoCapture(i, cv2.CAP_AVFOUNDATION)
        ok = cap.isOpened() and cap.read()[0]
        print(f"camera {i}: {'ok' if ok else '-'}")
        cap.release()


def voice_keys(st, args, voice):
    """The keys you hold to talk, command or write. Not started yet; None if there are none."""
    binds = {}
    if args.voice:
        if args.ask_key != "none":
            binds[args.ask_key] = "claude"
        if args.command_key != "none":
            binds[args.command_key] = "command"
    if WRITER is not None and args.write_key != "none":
        binds[args.write_key] = "write"
    if not binds:
        return None

    def on_start(m):
        if m == "write" and (st.stopped or not (HANDS.gestures and st.air_write)):     # needs the camera
            return False
        if m != "write" and VOICE is None:
            hud(st, "no_mic")
            return False
        return WRITER.begin() if m == "write" else VOICE.begin("mouse" if m == "command" and st.camera_off() else m)

    def on_tap(m):                         # OK to what your AI wants to click or type, or to a quick calibration
        if m == "command" and not (VOICE is not None and VOICE.confirm()):
            st.ui_queue.put(("offer_yes", None))

    def on_end(m):
        if m == "write":
            if not st.stopped:
                WRITER.end()
        elif VOICE is not None:
            VOICE.end(m)

    def on_cancel(m):
        if m == "write":
            WRITER.cancel()
        elif VOICE is not None:
            VOICE.cancel(m)

    keys = voice.Hotkeys(binds, on_start=on_start, on_end=on_end, on_cancel=on_cancel, log=log, on_tap=on_tap)
    if HANDS is not None:
        HANDS.typed = lambda: keys.typed
    keys.click_cancels = lambda m: m == "command" and not st.wand_on()      # ⌘-clicking things, not talking
    return keys


def release_mouse():
    """Never leave the mouse button held down when quitting."""
    try:
        if HANDS is not None:
            HANDS.release()
    except Exception:
        pass


def http_key() -> str:
    """What local tools must show to talk to the server. Kept as a curl settings file that
    only you can read: curl -K ~/.gaze-bridge/key …"""
    f = HOME / "key"
    try:
        m = re.search(r"X-Gaze-Key: (\w{32,})", f.read_text())
        if m:
            os.chmod(f, 0o600)
            return m.group(1)
    except OSError:
        pass
    key = secrets.token_hex(24)
    f.unlink(missing_ok=True)
    with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
        out.write(f'header = "X-Gaze-Key: {key}"\n')
    return key


def tidy_home():
    """Only you can read the folder; old screenshots go, and so does a log that is too big or
    was written by 1.0, which kept what you said and what was on screen."""
    try:
        os.chmod(HOME, 0o700)
        macos.tidy(CROPS, 1)
        macos.tidy(HOME / "shots", 7)
        f = HOME / "gaze-bridge.log"
        if f.exists() and (f.stat().st_size > 5 << 20
                           or re.search(rb"heard \([^)]*\): ['\"]|look: .* \| ", f.read_bytes())):
            os.truncate(f, 0)
    except OSError as e:
        log("could not tidy up:", e)


def main():
    ap = argparse.ArgumentParser(description="Gaze Bridge webcam eye tracker")
    ap.add_argument("--camera", type=int, help="camera number (default: the one chosen in the menu, else the built-in one)")
    ap.add_argument("--list-cameras", action="store_true")
    ap.add_argument("--calibrate", action="store_true", help="calibrate on start even if a calibration exists")
    ap.add_argument("--cursor", choices=["off", "fixation", "follow"], default="off",
                    help="move the mouse pointer with your gaze (fixation = jump to what you rest on)")
    ap.add_argument("--gaze-scroll", action="store_true", help="look at a window's top/bottom edge to scroll")
    ap.add_argument("--scroll-speed", type=int, default=14, help="pixels per frame while gaze-scrolling")
    ap.add_argument("--no-overlay", dest="overlay", action="store_false", help="hide the red gaze ring")
    ap.add_argument("--visual", choices=["glow", "ring", "none"], default="glow",
                    help="glow: soft light that follows your gaze and snaps onto elements (default)")
    ap.add_argument("--glow-color", default="#0a84ff", help="glow/highlight colour, e.g. #ff9f0a")
    ap.add_argument("--preview", action="store_true", help="open the camera panel on start (also in the menu)")
    ap.add_argument("--onboarding", action="store_true", help="show the welcome guide again")
    ap.add_argument("--no-click-calibration", dest="click_calibration", action="store_false",
                    help="don't learn from where you click")
    ap.add_argument("--click-radius", type=float, default=260)
    ap.add_argument("--ignore-app", action="append", default=[], help="bundle id whose fixations are ignored")
    ap.add_argument("--composer-app", action="append",
                    default=["com.anthropic.claudefordesktop", "com.apple.Terminal", "com.googlecode.iterm2"],
                    help="apps whose text boxes are where you talk to your AI (ignored as targets)")
    ap.add_argument("--fix-radius", type=float, default=110)
    ap.add_argument("--fix-ms", type=int, default=280)
    ap.add_argument("--target-ms", type=int, default=450, help="min fixation length to count as 'this'")
    ap.add_argument("--crop-ms", type=int, default=700, help="screenshot fixations longer than this")
    ap.add_argument("--pointer", choices=["hybrid", "eyes", "head"], default="hybrid",
                    help="hybrid (default): eyes jump to an area, small head movements fine-tune; "
                         "eyes: eyes only; head (opt-in): head picks the screen, pointer starts centred, "
                         "head turns move it")
    ap.add_argument("--head-range", type=float, default=8.0,
                    help="degrees of head turn from centre to screen edge (smaller = more sensitive)")
    ap.add_argument("--head-gain", type=float, default=1.0, help="how far small head movements move the pointer")
    ap.add_argument("--jump-radius", type=float, default=170, help="eye movement (pt) that re-anchors the pointer")
    ap.add_argument("--element-radius", type=float, default=160,
                    help="gaze uncertainty (pt) below which single elements are picked")
    ap.add_argument("--window-radius", type=float, default=450,
                    help="gaze uncertainty (pt) below which windows are picked (above: whole screen)")
    ap.add_argument("--conf-scale", type=float, default=0.5,
                    help="how much to trust the calibration's error estimate (lower = bolder)")
    ap.add_argument("--no-guidance", dest="guidance", action="store_false",
                    help="don't show 'come closer / back to your usual position' hints")
    ap.add_argument("--min-cutoff", type=float, default=0.4, help="lower = smoother but laggier")
    ap.add_argument("--beta", type=float, default=0.003)
    ap.add_argument("--alpha", type=float, default=1.0, help="ridge regularisation")
    ap.add_argument("--no-voice", dest="voice", action="store_false", help="disable push-to-talk")
    ap.add_argument("--ask-key", default="none",
                    choices=["right_option", "right_command", "right_shift", "right_control", "fn", "none"],
                    help="a second key that always asks your AI, never a command")
    ap.add_argument("--command-key", default="right_command",
                    choices=["right_option", "right_command", "right_shift", "right_control", "fn", "none"],
                    help="hold and talk: a command (click, scroll, focus…) is done, anything else goes to your AI")
    ap.add_argument("--mic", help="part of the microphone's name (default: the one chosen in the menu, else the Mac's own)")
    ap.add_argument("--whisper-model", help="always use this MLX Whisper model from Hugging Face "
                    "(normally chosen in the menu, under Speech to Text)")
    ap.add_argument("--target-app",
                    help="bundle id of the app that receives your messages, instead of the one picked in the menu "
                         "(com.apple.Terminal: the AI tool running in Terminal)")
    ap.add_argument("--no-auto-send", dest="auto_send", action="store_false",
                    help="paste the message but let you press send")
    ap.add_argument("--no-paste-images", dest="paste_images", action="store_false",
                    help="don't paste the screenshots as images (paths are still in the text)")
    ap.add_argument("--no-hands", dest="hands", action="store_false", help="no hand tracking (air writing, gestures)")
    ap.add_argument("--gestures", action=argparse.BooleanOptionalAction, default=True,
                    help="Hand Control the first time it starts; after that, as you left it in the menu")
    ap.add_argument("--phone-glance", action="store_true",
                    help="experimental, hidden otherwise: look down at your phone to copy what you were reading")
    ap.add_argument("--no-air-touch", dest="air_touch", action="store_false",
                    help="don't use your hand as a finger on iPhone Mirroring")
    ap.add_argument("--write-key", default="right_shift",
                    choices=["right_option", "right_command", "right_shift", "right_control", "fn", "none"],
                    help="hold to write in the air")
    ap.add_argument("--mouse-as-gaze", action="store_true", help="test mode: the mouse pointer is the gaze")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    if args.list_cameras:
        if not ensure_camera_permission():
            return
        return list_cameras()

    HOME.mkdir(parents=True, exist_ok=True)
    tidy_home()
    if not macos.ax_trusted():
        log("WARNING: no Accessibility permission — turn on " + ("Gaze Bridge" if os.environ.get("GAZE_BRIDGE_APP") else "your terminal app") + " in System Settings → "
            "Privacy & Security → Accessibility, then restart.")
    AX.start()

    st = State(args)
    global VOICE, HANDS, WRITER
    from . import voice
    if args.hands:
        try:
            from .hands import Hands, warm_up
            HANDS = Hands(log)
            threading.Thread(target=warm_up, daemon=True).start()
            HANDS.gestures = args.gestures
            WRITER = Writer(st)
        except Exception as e:
            log("hand tracking unavailable:", repr(e), "(run ./setup.sh to get the hand model)")
    try:
        saved = json.loads(UI.SETTINGS.read_text())
    except Exception:
        saved = {}
    st.mic, st.cam_id = saved.get("mic"), saved.get("cam_id")
    from AppKit import NSLocale
    st.speech.setup(saved.get("stt"), saved.get("langs"), saved.get("stt_keys"), [str(x) for x in NSLocale.preferredLanguages()])
    keys = voice_keys(st, args, voice)
    st.keys_on = lambda: keys is not None and keys.tap is not None

    def start_parts():
        """Start what is allowed by now: at launch, and again as permissions come in, so
        nothing here makes macOS ask. True once the keys work."""
        global VOICE
        if args.voice and VOICE is None and permissions.allowed("microphone"):
            from . import actions
            args.home = str(HOME)
            VOICE = actions.VoiceController(st, AX, args, log, take_crop, make_pin, choose_option, close_choice, use_picker)
            VOICE.rec.mic = st.mic or args.mic
            log("microphone:", (devices.pick_microphone(VOICE.rec.mic) or {}).get("name"))
            threading.Thread(target=VOICE.warm_up, daemon=True).start()
            if st.speech.next:                       # finish the download that was cut short
                st.ui_queue.put(("speech", st.speech.next))
        if keys is None:
            return True
        if keys.tap is None and permissions.allowed("input"):
            keys.start()
        return keys.tap is not None

    st.start_parts = start_parts
    start_parts()
    if args.mouse_as_gaze:
        args.preview = False
        args.cursor = st.cursor_mode = "off"
        threading.Thread(target=mouse_loop, args=(st,), daemon=True).start()
    else:
        try:                                # what you turned off survives a restart
            cfg = json.loads(UI.SETTINGS.read_text())
            st.stopped, st.eyes_on = bool(cfg.get("off")), cfg.get("eyes", True)
            if HANDS is not None:
                HANDS.gestures = cfg.get("gestures", HANDS.gestures)
        except Exception:
            pass
        # No camera or no permission: keep running, say so, and start when there is one.
        threading.Thread(target=camera_thread, args=(st,), daemon=True).start()
    threading.Thread(target=worker_loop, args=(st,), daemon=True).start()
    threading.Thread(target=gesture_loop, args=(st,), daemon=True).start()
    threading.Thread(target=iphone_watch, args=(st,), daemon=True).start()
    st.http_key = http_key()
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), make_handler(st))
    except OSError:
        log(f"port {PORT} is taken: another Gaze Bridge is running")
        from . import ui_native
        ui_native.alert("already", "already_sub")
        AX.proc.kill()
        os._exit(1)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"listening on http://127.0.0.1:{PORT}  (try: ./gazectl status)")

    import signal
    for sig in (signal.SIGINT, signal.SIGTERM):      # Ctrl+C, quit or reinstall: stop at once, no teardown race
        signal.signal(sig, lambda *a: (release_mouse(), os._exit(0)))
    ui = UI(st)
    p = permissions.status()
    if not (HOME / "onboarded").exists() or args.onboarding:
        ui.root.after(600, ui.show_onboarding)               # it asks for permissions and offers calibration
    elif not st.stopped and (not p["accessibility"] or not p["input"] or (args.voice and p["microphone"] is None)):
        ui.root.after(600, lambda: ui.show_onboarding("perms"))
    elif not args.mouse_as_gaze and not st.stopped and st.eyes_on and p["camera"] \
            and args.calibrate:
        ui.root.after(2500, lambda: st.ui_queue.put(("calibrate", "all")))
    elif ui._cfg and "one_key" not in ui._cfg:               # updated from when right ⌥ was the key to talk
        ui.root.after(3000, lambda: (ui.show_hud({"kind": "one_key"}), ui._save_settings()))
    try:
        ui.run()
    except KeyboardInterrupt:
        os._exit(0)


if __name__ == "__main__":
    main()
