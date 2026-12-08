"""Real-world experiments with the same webcam:

  * Air writing  - hold right Shift, pinch thumb and index finger and write in the air;
                   release and the handwriting is read (Apple Vision, offline) and typed.
  * Hand gestures - pinch-tap = click what's selected, point and move up/down = scroll,
                   open palm held = pause / resume.
  * Phone glance - look down at your phone for a moment and what you were looking at
                   on the Mac lands on the clipboard (Universal Clipboard -> iPhone).
"""
from __future__ import annotations

import math
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from .model import OneEuro

MODEL = Path(__file__).resolve().parent.parent / "models" / "hand_landmarker.task"

# camera-image region that maps onto the writing pad (mirrored x, normalised)
PAD_X = (0.15, 0.85)
PAD_Y = (0.18, 0.75)
PAD_ASPECT = 900 / 400


def _d(a, b, ar):
    return math.hypot((a.x - b.x) * ar, a.y - b.y)


def _d3(a, b, ar):
    """With depth, which the camera only guesses: good enough to tell near from far."""
    return math.hypot((a.x - b.x) * ar, a.y - b.y, (a.z - b.z) * ar)


# what macOS calls the things people hold near a webcam
HELD = {"beer", "book", "bottle", "bubble_tea", "coffee", "cup", "drink", "drinking_glass", "food", "fork", "jar", "juice", "mug", "pen",
        "phone", "red_wine", "soda", "sparkling_wine", "spoon", "straw_drinking", "tableware", "tea_drink", "teapot", "thermos", "utensil",
        "white_wine", "wine", "wine_bottle"}


def held_thing(rgb, h, sure=0.4) -> str | None:
    """A cup, bottle, phone… in this hand, as macOS's own image recognition sees it (offline), or None."""
    import cv2
    import Vision
    from Foundation import NSData
    H, W = rgb.shape[:2]
    xs, ys = [p.x * W for p in h], [p.y * H for p in h]
    m = 0.15 * max(max(xs) - min(xs), max(ys) - min(ys))
    part = rgb[max(0, int(min(ys) - m)):int(max(ys) + m), max(0, int(min(xs) - m)):int(max(xs) + m)]
    if min(part.shape[:2]) < 24:
        return None
    data = cv2.imencode(".jpg", cv2.cvtColor(part, cv2.COLOR_RGB2BGR))[1].tobytes()
    req = Vision.VNClassifyImageRequest.alloc().init()
    Vision.VNImageRequestHandler.alloc().initWithData_options_(NSData.dataWithBytes_length_(data, len(data)), None) \
        .performRequests_error_([req], None)
    best = max((r for r in req.results() or [] if str(r.identifier()) in HELD), key=lambda r: r.confidence(), default=None)
    return str(best.identifier()) if best is not None and best.confidence() > sure else None


def warm_up():
    """The first look takes half a second: have it at the start, not when you show your hand."""
    try:
        from types import SimpleNamespace as P
        held_thing(np.zeros((64, 64, 3), np.uint8), (P(x=0.1, y=0.1), P(x=0.9, y=0.9)))
    except Exception:
        pass


class Hands:
    """MediaPipe hand landmarks -> pen strokes and gesture events. Runs in the camera
    thread, only while writing or when gestures are on."""

    def __init__(self, log):
        from mediapipe.tasks.python import BaseOptions, vision
        self.log = log
        opts = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(MODEL)),
            running_mode=vision.RunningMode.VIDEO, num_hands=1,
            min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5,
            min_tracking_confidence=0.5)
        self.lm = vision.HandLandmarker.create_from_options(opts)
        self.lock = threading.Lock()
        self.gestures = False
        self.asked = None        # since when a question is on screen that a thumb can answer
        self.signs = False       # Hand Control off: only the call sign and thumbs up or down
        self.palm_only = False   # while paused: only the open palm (resume) counts
        self.writing = False
        self.strokes: list[list[tuple[float, float]]] = []
        self.tip = None          # pad coords 0..1 (None = no hand)
        self.pen = False
        self.fx = OneEuro(1.2, 0.02)
        self.events: list = []
        self._pinch_t = None
        self._pinch_xy = None
        self._palm_since = None
        self._point_y = None
        self._point_since = None
        self._last_ts = -1
        self.status = {"seen": False, "t": 0.0}
        self.suspect = False     # this detection may be an ear / face edge
        self.far = False         # the hand is too small in the picture to be sure of
        self.touching = False    # a real hand, resting on your face
        self._wand_arm = None
        self._vee_since = None
        self._palm_wand = None   # since when the hand is open with the wand on
        self._scroll_y = None
        self.wand = Wand()
        self._wand_until = 0.0
        self._wand_pinch = False
        self._near_since = None  # since when thumb and index finger touch: a pinch once that lasts
        self._near_need = 0.0    # how long it has to
        self._near_void = False  # it was a closing hand: open it before a pinch counts again
        self._apart_since = None # since when a held pinch looks open
        self._fist_since = None
        self._picture = None     # (the camera's picture, the hand in it)
        self._used = 0.0         # when the wand last saw a pointing finger or a pinch
        self.typed = lambda: 0.0 # when you last typed on the keyboard (set by the tracker)
        self._turns = []         # (time, how much of the palm shows, its angle)
        self._thumb_since = None
        self._down_since = None
        self._hand_t = self._thumb_t = self._palm_t = 0.0      # last time: a hand, a thumb, an open hand
        self.expected = False    # you just wrote something by voice: a thumb is likely meant
        self._thumb_done = None  # the thumb that already counted: lower it before it counts again
        self._palm_done = False  # the same for the open hand
        self._pinch_open = False # another finger was out during this pinch
        self._open = []          # (time, x, y, open, hand size) for the open hand
        self._flick = []         # (time, x, y) while two fingers are up
        self._flick_rest = True  # the hand came to rest since the last flick
        self._swipe_block = 0.0
        self._sweep_rest = None  # when the open hand was last still
        self._sweep_until = 0.0
        self.asking = False      # the call sign is up: you're talking to your AI
        self._call_since = self._call_seen = self._no_since = None
        self._hush = None        # after the sign: until when, and while the hand still makes another one
        self.touch_frame = None      # iPhone Mirroring window while air touch is on
        self._touch_pinch = False
        from .iphone import AirTouch
        self.air = AirTouch()

    @property
    def active(self):
        return self.writing or self.gestures or self.signs or self.touch_frame is not None

    def release(self):
        """Let go of the mouse (camera thread, when tracking pauses or stops)."""
        self.wand.stop()
        self.air.update(None, None, False)
        self._touch_pinch = self._wand_pinch = False
        self._forget()
        self.asking, self._call_since, self._hush = False, None, None

    def _forget(self):
        """The hand was gone: whatever it was starting to do doesn't count any more."""
        self._thumb_since = self._down_since = self._palm_since = self._point_since = None
        self._wand_arm = self._vee_since = self._palm_wand = self._pinch_t = None
        self._near_since = self._apart_since = self._fist_since = None
        self._near_void = False

    def _end_wand(self, ev):
        if self.wand.down:
            ev.append(("drag", False))
        elif self.wand.pending:
            ev.append(("unpress", None))
        if self.wand.talking:
            ev.append(("talk", False))
        self.wand.stop()
        self._wand_pinch = False
        ev.append(("wand", False))

    # ------------------------------------------------------------- writing
    def begin_write(self):
        with self.lock:
            self.strokes, self.pen, self.writing = [], False, True
            self.fx = OneEuro(1.2, 0.02)

    def end_write(self):
        with self.lock:
            self.writing, self.pen = False, False
            return [s for s in self.strokes if len(s) > 1]

    def snapshot(self):
        with self.lock:
            return [list(s) for s in self.strokes], self.tip, self.pen

    # ------------------------------------------------------------- per frame
    def _suspect(self, res, h, ar, face):
        """True when the detection could be an ear, hair or the edge of the face.
        Such detections are still tracked (the hand is never dropped); they just
        can't START the wand. face: (x0, y0, x1, y1) of the face, camera coords."""
        score = res.handedness[0][0].score if res.handedness else 1.0
        size = _d(h[0], h[9], ar)
        if score < 0.6 or self.far:
            return True
        if face is None:
            return False
        fx0, fy0, fx1, fy1 = face
        fw = fx1 - fx0
        zx0, zx1, zy0, zy1 = fx0 - 0.4 * fw, fx1 + 0.4 * fw, fy0 - 0.1 * fw, fy1 + 0.05 * fw
        xs, ys = [p.x for p in h], [p.y for p in h]
        hx0, hx1, hy0, hy1 = min(xs), max(xs), min(ys), max(ys)
        ix = max(0.0, min(hx1, zx1) - max(hx0, zx0))
        iy = max(0.0, min(hy1, zy1) - max(hy0, zy0))
        inside = ix * iy / max((hx1 - hx0) * (hy1 - hy0), 1e-6)
        # mostly over the head and not clearly bigger than an ear
        return inside > 0.5 and size < 0.55 * fw * ar

    @staticmethod
    def _touching(h, ar, face):
        """A hand resting on your face or under your chin: as far from the camera as your face, so
        no bigger next to it than a real hand is. Held out in front of you, it looks bigger."""
        if face is None:
            return False
        fx0, fy0, fx1, fy1 = face
        fw = fx1 - fx0
        if _d(h[0], h[9], ar) > 0.95 * fw * ar:
            return False
        zx0, zx1, zy0, zy1 = fx0 - 0.15 * fw, fx1 + 0.15 * fw, fy0 - 0.2 * fw * ar, fy1 + 0.1 * fw * ar
        return sum(zx0 < p.x < zx1 and zy0 < p.y < zy1 for p in h) >= 7      # a third of the hand

    def process(self, mp_image, ts_ms, now, W, H, face=None):
        if ts_ms <= self._last_ts:
            ts_ms = self._last_ts + 1
        self._last_ts = ts_ms
        res = self.lm.detect_for_video(mp_image, ts_ms)
        if res.hand_landmarks:               # about 2 m away. A little closer than that to count again
            self.far = _d(res.hand_landmarks[0][0], res.hand_landmarks[0][9], W / H) < (0.075 if self.far else 0.065)
        self.suspect = bool(res.hand_landmarks) and self._suspect(res, res.hand_landmarks[0], W / H, face)
        self.touching = bool(res.hand_landmarks) and self._touching(res.hand_landmarks[0], W / H, face)
        self._coach(res, now, W, H)
        if self.far and bool(res.hand_landmarks):
            self.status["hint"] = "closer"
        elif (self.suspect or self.touching) and not self.wand.on and self.gestures:
            self.status["hint"] = "away_face"
        if not res.hand_landmarks:
            with self.lock:
                self.tip = None
                if self.pen:
                    self.pen = False
            self._pinch_t = self._palm_since = self._point_since = None
            self._touch_pinch = False
            if self.touch_frame is not None or self.air.down:
                self.air.update(self.touch_frame, None, False)
            ev = []
            if self.asking:
                self._ask(False, False, now, ev)
            else:
                self._call_since = self._hush = None
            if self.wand.on and now > self._wand_until and not self.asking:
                self._end_wand(ev)
            return ev
        h = res.hand_landmarks[0]
        self._picture = mp_image, h
        ar = W / H
        size = _d(h[0], h[9], ar) + 1e-6
        pinch = _d(h[4], h[8], ar) / size
        ext = [_d(h[0], h[t], ar) > _d(h[0], h[p], ar) * 1.12 for t, p in ((8, 6), (12, 10), (16, 14), (20, 18))]

        # fingertip (between thumb and index while pinching) -> pad coordinates
        px = 1 - (h[4].x + h[8].x) / 2 if pinch < 0.5 else 1 - h[8].x
        py = (h[4].y + h[8].y) / 2 if pinch < 0.5 else h[8].y
        u = (px - PAD_X[0]) / (PAD_X[1] - PAD_X[0])
        v = (py - PAD_Y[0]) / (PAD_Y[1] - PAD_Y[0])
        u, v = self.fx((u, v), now)
        u, v = float(np.clip(u, 0, 1)), float(np.clip(v, 0, 1))

        dropped = []
        if self.asking and (self.writing or self.touch_frame is not None or not (self.gestures or self.signs)):
            self.asking, dropped = False, [("ask", None)]
        with self.lock:
            self.tip = (u, v)
            if self.writing:
                if not self.pen and pinch < 0.28:
                    self.pen = True
                    self.strokes.append([(u, v)])
                elif self.pen and pinch > 0.42:
                    self.pen = False
                elif self.pen:
                    last = self.strokes[-1][-1]
                    if math.hypot(u - last[0], (v - last[1]) / PAD_ASPECT) > 0.002:
                        self.strokes[-1].append((u, v))
                return dropped
        if self.touch_frame is not None:      # your finger on the mirrored iPhone
            if not self._touch_pinch and pinch < 0.28:
                self._touch_pinch = True
            elif self._touch_pinch and pinch > 0.42:
                self._touch_pinch = False
            self.air.update(self.touch_frame, (u, v), self._touch_pinch)
            return dropped
        if self.air.down:
            self.air.update(None, None, False)
        if not (self.gestures or self.signs):
            return dropped
        return self._gestures(h, ar, pinch, ext, u, v, now)

    def _coach(self, res, now, W, H):
        """What the camera sees of your hand, for the on-screen hand guide:
        where it is in the frame, its pose, and a tip when tracking will struggle."""
        st = self.status
        if not res.hand_landmarks:
            st.update(seen=False, pose=None, hint="raise" if now - st.get("t", 0) > 0.6 else st.get("hint"))
            return
        h = res.hand_landmarks[0]
        xs = [1 - p.x for p in h]
        ys = [p.y for p in h]
        ar = W / H
        size = _d(h[0], h[9], ar)
        score = res.handedness[0][0].score if res.handedness else 1.0
        hint = None
        if min(xs) < 0.02:
            hint = "right"           # mirrored: near the left edge of what you see -> move right
        elif max(xs) > 0.98:
            hint = "left"
        elif min(ys) < 0.02:
            hint = "lower"
        elif max(ys) > 0.98:
            hint = "higher"
        elif size < 0.11:
            hint = "closer"
        elif size > 0.42:
            hint = "further"
        elif score < 0.75:
            hint = "whole"
        pinch = _d(h[4], h[8], ar) / (size + 1e-6)
        ext = [_d(h[0], h[t], ar) > _d(h[0], h[q], ar) * 1.12 for t, q in ((8, 6), (12, 10), (16, 14), (20, 18))]
        if self.asking or (self._call(h, ar, ext) and not self.palm_only):
            pose = "call"
        elif self.wand.on:
            pose = "talk" if self.wand.talking else "grab" if self.wand.down else "press" if self.wand.pending else "wand"
        elif pinch < 0.28:
            pose = "pinch"
        elif all(ext):
            pose = "palm"
        elif ext[0] and ext[1] and not ext[2] and not ext[3]:
            pose = "vee"
        elif ext[0] and not any(ext[1:]):
            pose = "point"
        elif not any(ext):
            pose = "fist"
        else:
            pose = "hand"
        st.update(seen=True, t=now, x=sum(xs) / len(xs), y=sum(ys) / len(ys),
                  box=(min(xs), min(ys), max(xs), max(ys)), pose=pose, hint=hint)

    @staticmethod
    def _call(h, ar, ext) -> bool:
        """The "call me" sign: only the thumb and the little finger out, far apart."""
        size = _d(h[0], h[9], ar) + 1e-6
        return ext == [False, False, False, True] and _d(h[4], h[5], ar) > 0.55 * size and _d(h[4], h[20], ar) > 1.5 * size

    CALL_S = 0.45             # hold the sign this long to start
    LOST_S = 0.6              # gone this long: you're done. The last word is still heard

    def _ask(self, call, thumbs_down, now, ev) -> bool:
        """Talk to your AI while the call sign is up. True while it is: nothing else counts.
        Thumbs down throws it away."""
        if not self.asking:
            # the camera can miss the sign for a picture or two
            self._call_seen = now if call else self._call_seen
            if not call and (self._call_since is None or now - self._call_seen > 0.12):
                self._call_since = None
                return False
            self._call_since = self._call_since or now
            if not call or now - self._call_since < self.CALL_S:
                return True
            self.asking, self._no_since = True, None
            ev.append(("ask", True))
        if call:
            self._call_seen = now
        self._no_since = (self._no_since or now) if thumbs_down else None
        stop = self._no_since is not None and now - self._no_since > 0.35
        if stop or now - self._call_seen > self.LOST_S:
            self.asking, self._call_since, self._hush = False, None, now + 0.5
            ev.append(("ask", None if stop else False))
        return True

    def _holding(self) -> bool:
        """Asked once, just before a sign counts: is there a cup or a phone in that hand?"""
        try:
            img, h = self._picture or (None, None)
            what = held_thing(img.numpy_view(), h, 0.7 if self.expected else 0.4) if img is not None else None
        except Exception as e:
            self.log("couldn't check what the hand holds:", repr(e))
            return False
        if what:
            self.log("hand sign ignored, holding:", what)
        return bool(what)

    @staticmethod
    def _flat(h, ar) -> bool:
        """Straight fingers, pointing up: an open hand, not one around a cup."""
        ok = 0
        for k in (5, 9, 13, 17):
            way = _d3(h[k], h[k + 1], ar) + _d3(h[k + 1], h[k + 2], ar) + _d3(h[k + 2], h[k + 3], ar)
            ok += _d3(h[k], h[k + 3], ar) > 0.92 * way and h[k].y - h[k + 3].y > 0.7 * _d(h[k], h[k + 3], ar)
        return ok >= 3

    READ_S = 0.9              # nobody reads a question faster

    def _thumb(self, up, now, ev):
        """Thumb held up: Return or the next field. Held down: undo. Either answers a question on
        screen; one that has only just appeared, when you keep holding it. Once each time it's shown."""
        if now - self._thumb_t > 0.3:
            self._thumb_done = self._thumb_since = self._down_since = None
        self._thumb_t = now
        soon = self.asked is not None and now - self.asked < self.READ_S
        if up:
            self._down_since, self._thumb_since = None, self._thumb_since or now
            if now - self._thumb_since > 0.6 and not soon and self._thumb_done != "up":
                self._thumb_done = "up"
                if self.asked is not None or not self._holding():
                    ev.append(("enter", None))
        else:
            self._thumb_since, self._down_since = None, self._down_since or now
            if now - self._down_since > 0.7 and not soon and self._thumb_done != "down":
                self._thumb_done = "down"
                if self.asked is not None or not self._holding():
                    ev.append(("undo", None))

    FLICK_V = 1.3             # camera widths per second

    def _flicked(self, x, y, now, ev) -> bool:
        """Two fingers flicked sideways: back or forward. True while moving sideways, so it
        doesn't scroll too. The way back to the middle doesn't count."""
        f = self._flick
        if f and now - f[-1][0] > 0.15:
            f.clear()
        f.append((now, x, y))
        while now - f[0][0] > 0.6:
            f.pop(0)
        last = [q for q in f if now - q[0] <= 0.2]
        dt = last[-1][0] - last[0][0]
        if len(last) < 3 or dt < 0.08:
            return now < self._swipe_block
        vx, vy = (x - last[0][1]) / dt, (y - last[0][2]) / dt
        if now > self._swipe_block and abs(vx) < 0.35 and abs(vy) < 0.35:
            self._flick_rest = True
        sideways = abs(vx) > 2 * abs(vy)
        if sideways and abs(vx) > self.FLICK_V and abs(x - last[0][1]) > 0.12 and self._flick_rest and now > self._swipe_block \
                and now - f[0][0] > 0.3:
            ev.append(("go", "forward" if vx > 0 else "back"))
            self._swipe_block, self._flick_rest = now + 0.8, False
        return now < self._swipe_block or (sideways and abs(vx) > 0.5)

    SWEEP_V, SWEEP_D = 5.5, 1.8       # hand lengths per second, and in all: the same near or far

    def _motion(self, x, y, size, ext, flat, now):
        """Follows the open hand -> (still, swept): still if it isn't moving, swept is -1 or 1
        when it was held open, then swiped to the left or right. Moving blurs the fingers, so
        half of the pictures are enough. The way back to the middle doesn't count."""
        f = self._open
        if f and now - f[-1][0] > 0.25:
            f.clear()
            self._sweep_rest = None
        f.append((now, x, y, sum(ext) >= 3, size))
        while now - f[0][0] > 0.45:
            f.pop(0)
        size = max(q[4] for q in f)                # a turned or blurred hand looks smaller
        last = [q for q in f if now - q[0] <= 0.16]
        dt = now - last[0][0]
        if dt < 0.05:
            return False, 0
        vx, vy = (x - last[0][1]) / dt / size, (y - last[0][2]) / dt / size
        still = math.hypot(vx, vy) < 1.5
        rest = [q for q in f if now - q[0] <= 0.25]
        if still and all(ext) and flat and not (self.suspect or self.touching) and now > self._swipe_block and now - rest[0][0] > 0.17 \
                and max(max(q[i] for q in rest) - min(q[i] for q in rest) for i in (1, 2)) < max(0.2 * size, 0.014):
            self._sweep_rest = now                 # really at rest: waving only turns around
        if self._sweep_rest is None or now - self._sweep_rest > 0.6 or abs(vx) < self.SWEEP_V or abs(vx) < 2 * abs(vy):
            return still, 0
        way = 1 if vx > 0 else -1
        far = max((x - q[1]) * way for q in f) / size
        if far < self.SWEEP_D or 2 * sum(q[3] for q in f) < len(f):
            return still, 0
        self._sweep_rest, self._swipe_block = None, now + 0.8
        self._sweep_until = now + 0.5
        return still, way

    def _palm(self, held, now, ev):
        """An open hand, fingers up, held still for a second: pause or resume. Once, and not at the
        end of a swipe: close or lower your hand before it counts again."""
        if not held:
            self._palm_since = None
            return
        self._palm_since = self._palm_since or now
        if now - self._palm_since > 1.0 and not self._palm_done:
            self._palm_done = True
            if not self._holding():
                ev.append(("palm", None))

    PINCH_S = 0.06            # thumb and finger touch in at least two pictures
    TURN_S = 0.25             # and longer while the wrist turns: they pass in front of each other
    REST_S = 2.5              # neither pointing nor pinching for this long: the wand is put down
    TYPING_S = 0.8            # hands on the keyboard make all kinds of signs
    APART_S = 0.12            # a drag or a spoken answer survives a picture or two that look open

    @staticmethod
    def _fist(h, ar, ext) -> bool:
        """A closed hand, not a pinch: the index finger is curled in next to the middle one. Seen flat
        and with depth, because a finger pointing at the camera looks short too."""
        size = _d(h[0], h[9], ar) + 1e-6
        return not any(ext) and _d(h[8], h[12], ar) < 0.45 * size and \
            all(d(h[0], h[8], ar) < 0.95 * d(h[0], h[5], ar) for d in (_d, _d3))

    def _turning(self, h, ar, size, now) -> bool:
        """Is the wrist turning? The last quarter of a second, its second half against its first: one
        shaky picture isn't a turn."""
        ax, ay, bx, by = (h[5].x - h[0].x) * ar, h[5].y - h[0].y, (h[17].x - h[0].x) * ar, h[17].y - h[0].y
        f = self._turns
        f.append((now, (ax * by - ay * bx) / size ** 2, math.atan2(h[9].y - h[0].y, (h[9].x - h[0].x) * ar)))
        while now - f[0][0] > 0.25:
            f.pop(0)
        n = len(f) // 2
        if n == 0:
            return False
        shows = sum(q[1] for q in f[-n:]) / n - sum(q[1] for q in f[:n]) / n
        angle = [math.remainder(q[2] - f[-1][2], math.tau) for q in f]
        return abs(shows) > 0.15 or abs(sum(angle[-n:]) - sum(angle[:n])) / n > 0.15

    def _pinching(self, h, ar, pinch, fist, turning, now) -> bool:
        """Is the wand's pinch on? Only when it's meant: not a hand closing, a wrist turning, or a
        thumb far in front of the finger."""
        if pinch > 0.45:
            self._near_since, self._near_void = None, False
            if self._wand_pinch and (self.wand.down or self.wand.talking):
                self._apart_since = self._apart_since or now
                return now - self._apart_since < self.APART_S
            return False
        self._apart_since = None
        if self._wand_pinch:
            return True
        if self._near_since is None:
            if pinch >= 0.3 or _d3(h[4], h[8], ar) > 0.7 * _d(h[0], h[9], ar):
                return False
            self._near_since, self._near_need = now, self.PINCH_S
        if fist:
            self._near_void = True
        if turning:
            self._near_need = self.TURN_S
        return not self._near_void and now - self._near_since >= self._near_need

    def _gestures(self, h, ar, pinch, ext, u, v, now):
        """Hand poses (gestures on):
           point (index only)        -> wand: the pointer follows your hand over every screen
             while in wand: pinch = mouse down, move = drag, release = drop (quick = click)
             held still on a control: talk. A text field writes it, a list picks it, a slider moves
           pinch tap (no wand)       -> click the element your eyes selected
           two fingers up, move      -> scroll
           open palm, still for 1 s  -> pause / resume (also with Hand Control off)
           thumbs up, hold 0.6 s     -> next field of a form, else Return (send / confirm); yes to a question on screen
           thumbs down, hold 0.7 s   -> undo; no to a question on screen
           two fingers, flick aside  -> left: back, right: forward
           call sign, held up        -> talk to your AI; lower it to send, thumbs down to cancel
           open hand, swiped aside   -> next / previous desktop (Space)"""
        ev = []
        index, middle, ring, pinky = ext
        size = _d(h[0], h[9], ar) + 1e-6
        thumb_out = _d(h[4], h[5], ar) / size > (0.75 if self.asked is None else 0.6)     # no Return by accident
        clear = min(0.04, 0.2 * size)              # also from far away
        palm = all(ext) and pinch > 0.6
        point = index and not middle and not ring and not pinky
        vee = index and middle and not ring and not pinky
        thumbs_up = not any(ext) and thumb_out and h[4].y < min(h[i].y for i in (6, 10, 14, 18)) - clear
        thumbs_down = not any(ext) and thumb_out and h[4].y > max(h[i].y for i in (5, 6, 10, 14, 17, 18)) + clear

        if now - self._hand_t > 0.3:
            self._forget()
        self._hand_t = now
        turning, fist = self._turning(h, ar, size, now), self._fist(h, ar, ext)
        self._fist_since = (self._fist_since or now) if fist else None
        if now - self._palm_t > 0.3:
            self._palm_done = False
        if palm:
            self._palm_t = now
        off_face = not (self.suspect or self.touching)
        # a question may be answered from far away, but never by a chin resting on a fist
        thumb = (thumbs_up or thumbs_down) and not self.touching and (self.asked is not None or not self.suspect)

        flat = all(ext) and self._flat(h, ar)
        still, swept = self._motion((1 - h[9].x) * ar, h[9].y, size, ext, flat, now)
        thumb = thumb and (still or now - self._thumb_t < 0.3)      # not a mug on its way
        stop = palm and flat and still and h[12].y < h[0].y - size

        if self.palm_only:
            self._palm(stop, now, ev)
            return ev
        if now - self.typed() < self.TYPING_S and self.asked is None and not (self.asking or self.wand.down or self.wand.talking):
            self._forget()
            if self.wand.on:
                self._end_wand(ev)
            return ev

        # ---- call sign: talk to your AI. The wand stays where it is, so what it points at is meant
        if self._hush is not None:
            if now < self._hush or thumbs_up or thumbs_down or palm:
                self._wand_until = now + 1.5
                return ev                          # the hand is still on its way down
            self._hush = None
        busy = self._wand_pinch or self.wand.down or self.wand.talking or self.wand.pending or self._pinch_t is not None
        if self.asking or not busy:
            if self._ask(self._call(h, ar, ext) and (self.asking or not self.suspect), thumbs_down, now, ev):
                self._wand_until = now + 1.5
                self._thumb_since = self._down_since = self._palm_since = self._point_since = self._wand_arm = None
                return ev

        if not self.gestures:                      # only the signs
            if thumb:
                self._thumb(thumbs_up, now, ev)  # a missed frame is forgiven there, as above
            self._palm(stop and off_face, now, ev)
            return ev

        # ---- wand: knuckle-anchored so pinching doesn't move the pointer
        wx, wy = 1 - h[5].x, h[5].y
        if point and not self.wand.on and off_face:
            self._wand_arm = self._wand_arm or now
            if now - self._wand_arm > 0.25:     # a deliberate point, not a passing shape
                self.wand.start()
                ev.append(("wand", True))
        elif not point or not off_face:
            self._wand_arm = None
        if self.wand.on and vee and not self.wand.down and not self.wand.talking and self.wand.pending is None:
            self._vee_since = self._vee_since or now
            if now - self._vee_since > 0.25:      # two fingers up: leave the wand and scroll
                self._end_wand(ev)
        else:
            self._vee_since = None
        if self.wand.on:
            self._wand_until = now + 1.5
            # a finger pointing at the camera looks curled, so its depth counts as well
            if index or _d3(h[0], h[8], ar) > 1.12 * _d3(h[0], h[6], ar) or pinch < 0.45 and not fist \
                    or thumb or self.wand.down or self.wand.talking or self.wand.pending or ev:
                self._used = now
            elif now - self._used > self.REST_S:
                self._end_wand(ev)
                return ev
            self._palm_wand = (self._palm_wand or now) if (palm or (self.far and not self.wand.down)) and not self.wand.talking else None
            if self._palm_wand and now - self._palm_wand > 0.5:      # a pinch may end in an open hand too
                self._end_wand(ev)
            elif thumb and not (self._wand_pinch or self.wand.down or self.wand.talking or self.wand.pending):
                self._thumb(thumbs_up, now, ev)   # Return or undo; the pointer waits
                return ev
            else:
                # a frame or two without the thumb (blur, a turn of the hand) doesn't start the count
                # over: _thumb() forgets it after 0.3 s without one
                if self._wand_pinch or self.wand.down or self.wand.talking or self.wand.pending:
                    self._thumb_since = self._down_since = None
                if self.wand.pending and ((pinch > 0.45 and (thumbs_up or thumbs_down)) or (fist and now - self._fist_since > 0.1)):
                    self.wand.pending, self._wand_pinch, self._near_void = None, False, True
                    ev.append(("unpress", None))      # the hand was closing, on its way to another sign
                    return ev
                self._wand_pinch = self._pinching(h, ar, pinch, fist, turning, now)
                if fist and not (self._wand_pinch or self.wand.down or self.wand.talking or self.wand.pending):
                    return ev                         # the pointer waits where you left it
                r = self.wand.update(wx, wy, self._wand_pinch, now, self._near_since, self._apart_since, (size, ar))
                if r == "click":
                    ev.append(("wand_click", self.wand.p))
                elif r in ("pick", "helper"):
                    ev.append((r, self.wand.p))
                elif r in ("drag", "drop"):
                    ev.append(("drag", r == "drag"))
                elif r in ("talk", "talk_end"):
                    ev.append(("talk", r == "talk"))
                elif r == "press":
                    ev.append(("wand_press", self.wand.p))
                return ev

        # ---- open hand: held still = pause / resume, swiped sideways = switch desktop
        if swept:
            ev.append(("space", swept))
            self._palm_done, self._palm_t = True, now
        if now < self._sweep_until:                # the hand is still on its way
            self._palm_since = self._pinch_t = None
            return ev
        self._palm(stop and off_face, now, ev)
        # ---- pinch tap: click what the eyes selected. Not while eating, or picking something up
        if pinch < 0.25 and self._pinch_t is None and not fist:
            self._pinch_t, self._pinch_xy, self._pinch_open = now, (u, v, wx, wy), off_face and any(ext[1:])
        elif pinch > 0.42 and self._pinch_t is not None:
            dt = now - self._pinch_t
            a, b, c, d = self._pinch_xy
            if 0.06 < dt < 0.45 and math.hypot(u - a, v - b) < 0.05 and math.hypot((wx - c) * ar, wy - d) < 0.35 * size \
                    and self._pinch_open and off_face:
                ev.append(("click", None))
            self._pinch_t = None
        elif self._pinch_t is not None:
            self._pinch_open = off_face and (self._pinch_open or any(ext[1:]))
        # ---- thumbs up held = Return, thumbs down = undo
        if thumb and self._pinch_t is None:
            self._thumb(thumbs_up, now, ev)
        elif self._pinch_t is not None:
            self._thumb_since = self._down_since = None
        # ---- two fingers up and move = scroll; flicked sideways = back / forward
        aside = vee and pinch > 0.45 and self._flicked(wx, wy, now, ev)
        if aside:
            self._point_since = self._scroll_y = None
        elif vee and pinch > 0.45:
            ty = (h[8].y + h[12].y) / 2 / (PAD_Y[1] - PAD_Y[0])     # both fingertips, unclipped
            self._scroll_y = ty if self._scroll_y is None else self._scroll_y * 0.5 + ty * 0.5
            if self._point_since is None:
                self._point_since, self._point_y = now, self._scroll_y
            elif now - self._point_since > 0.15:
                dy = self._scroll_y - self._point_y
                if abs(dy) > 0.01:
                    ev.append(("scroll", dy))
                    self._point_y = self._scroll_y
        else:
            self._point_since = self._scroll_y = None
        return ev


class Wand:
    """Absolute 'laser pointer': the camera area maps onto the whole desktop (every
    screen), smoothed; drives the real mouse pointer, with press/drag/release."""

    REGION_X = (0.12, 0.88)
    REGION_Y = (0.10, 0.60)   # the bottom of the screens without lowering your hand to the desk
    EDGE = 0.06               # overshoot, so every edge (Dock, menu bar) is reached before the band ends
    SMOOTH = (0.6, 1.0)   # steady when still, quick when the hand moves (in parts of the desktop, not pixels)
    HOLD_S = 1.0          # pinch shorter than this = click; longer = press and drag
    PULL = (0.45, 0.7)    # on a text field, only a clear pull selects (sideways, up or down; in hand lengths)

    def __init__(self):
        import Quartz as Q
        self.Q = Q
        self.on = False
        self.down = False
        self.pending = None     # (t, point) while a pinch could still be a click
        self.hist = []
        self.down_at = None
        self.p = None
        self.sent = None        # where the pointer really is: the last move we sent
        self.f = OneEuro(*self.SMOOTH)
        self.src = Q.CGEventSourceCreate(Q.kCGEventSourceStateHIDSystemState)
        self.last_click = None   # (time, point, count): for double and triple clicks
        self.drag_from = None    # where the last drag started
        self.start_at = None     # where the hand was when it pinched
        self.hold_at = None      # (pinched point, click it first, a pinch opens a helper, its kind), when it's on a control (set by the tracker)
        self.choosing = False    # a list of options is up: a pinch picks from it, the mouse isn't pressed
        self.talking = False     # pinch held on a control: speaking to it
        self.refresh()

    def refresh(self):
        from . import macos
        self.displays = macos.displays()
        xs = [d["x"] for d in self.displays] + [d["x"] + d["w"] for d in self.displays]
        ys = [d["y"] for d in self.displays] + [d["y"] + d["h"] for d in self.displays]
        self.box = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        try:
            from AppKit import NSEvent
            self.dbl = float(NSEvent.doubleClickInterval())
        except Exception:
            self.dbl = 0.5

    def start(self):
        self.on, self.f, self.sent = True, OneEuro(*self.SMOOTH), None
        self.hist.clear()
        self.refresh()

    def stop(self):
        if self.down and self.p:
            self._post(self.Q.kCGEventLeftMouseUp, self.p)
        self.on, self.down, self.pending, self.talking, self.hold_at = False, False, None, False, None

    def _post(self, t, p, count=1, push=(0, 0)):
        e = self.Q.CGEventCreateMouseEvent(self.src, t, p, self.Q.kCGMouseButtonLeft)
        if any(push):
            self.Q.CGEventSetIntegerValueField(e, self.Q.kCGMouseEventDeltaX, push[0])
            self.Q.CGEventSetIntegerValueField(e, self.Q.kCGMouseEventDeltaY, push[1])
        if count > 1:
            self.Q.CGEventSetIntegerValueField(e, self.Q.kCGMouseEventClickState, count)
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, e)

    def _click(self, anchor, now):
        """A click; quick repeats near the last one become a double / triple click at
        exactly the same spot (the hand drifts a little between pinches)."""
        count = 1
        if self.last_click is not None:
            t, q, n = self.last_click
            # the camera adds ~0.2 s of lag to each pinch, so allow a little more than macOS's interval
            if now - t <= self.dbl + 0.35 and abs(anchor[0] - q[0]) + abs(anchor[1] - q[1]) < 60:
                count, anchor = min(n + 1, 3), q
        self._post(self.Q.kCGEventMouseMoved, anchor)
        self._post(self.Q.kCGEventLeftMouseDown, anchor, count)
        self._post(self.Q.kCGEventLeftMouseUp, anchor, count)
        self.last_click = (now, anchor, count)
        return anchor, count

    def _edge(self, p, want):
        """Your hand points past the edge of a screen -> (the very edge, how hard it pushes). Like a mouse
        pushed against it: that is what shows a hidden Dock, or the menu bar over a full-screen app."""
        from . import macos
        d = macos.display_at(*p, self.displays)
        if d is None:
            return p, (0, 0)
        p, push = list(p), [0, 0]
        for i, (a, n) in enumerate((("x", "w"), ("y", "h"))):
            lo, hi = d[a], d[a] + d[n]
            for way, end, over in ((-1, lo, lo - want[i]), (1, hi - 0.01, want[i] - hi)):
                if over > 0 and abs(p[i] - end) < 8:
                    q = list(p)
                    q[i] = end + way
                    if macos.display_at(*q, self.displays) is None:      # no other screen there
                        p[i], push[i] = end, way * int(min(max(over, 2), 12))
        return tuple(p), tuple(push)

    def _pulled(self, x, y, p, anchor, hand) -> bool:
        """Did the hand clearly move since the pinch? Nobody holds it perfectly still while talking."""
        if hand is None:
            return abs(p[0] - anchor[0]) + abs(p[1] - anchor[1]) > 170
        size, ar = hand
        return abs(x - self.start_at[0]) * ar > self.PULL[0] * size or abs(y - self.start_at[1]) > self.PULL[1] * size

    def update(self, x, y, pinched, now, since=None, apart=None, hand=None):
        """hand: (its length, the picture's shape). since: when thumb and finger met, apart: when they parted. A pinch is only sure a little later."""
        from . import macos
        u = (x - self.REGION_X[0]) / (self.REGION_X[1] - self.REGION_X[0])
        v = (y - self.REGION_Y[0]) / (self.REGION_Y[1] - self.REGION_Y[0])
        u = (u - 0.5) * (1 + 2 * self.EDGE) + 0.5
        v = (v - 0.5) * (1 + 2 * self.EDGE) + 0.5
        bx, by, bw, bh = self.box
        want = bx + u * bw, by + v * bh
        u, v = self.f((min(max(u, 0), 1), min(max(v, 0), 1)), now)
        p, push = self._edge(macos.clamp_to_displays(bx + u * bw, by + v * bh, self.displays), want)
        Q = self.Q
        self.hist.append((now, p))
        while len(self.hist) > 2 and now - self.hist[0][0] > 0.6:
            self.hist.pop(0)
        ev = None
        if self.talking:                          # the pointer stays on the field while you speak
            if pinched:
                return None
            self.talking = False
            return "talk_end"
        if pinched and self.pending is None and not self.down:
            # Pinching moves the hand a little: anchor where the pointer was just before.
            since = now if since is None else since
            anchor = next((q for t, q in self.hist if since - t <= 0.15), p)
            lc = self.last_click
            if lc and now - lc[0] <= self.dbl + 0.35 and abs(anchor[0] - lc[1][0]) + abs(anchor[1] - lc[1][1]) < 60:
                anchor = lc[1]
            self.pending, self.hold_at, self.start_at = (since, anchor), None, (x, y)
            self._post(Q.kCGEventMouseMoved, anchor)
            self.p = self.sent = anchor
            return "press"
        if self.pending is not None:
            t0, anchor = self.pending
            if not pinched and self.choosing:
                self.pending, self.p = None, anchor
                return "pick"
            hold = self.hold_at if self.hold_at and self.hold_at[0] == anchor else None
            kind = hold[3] if hold and len(hold) > 3 else None
            # two pinches select a word, and the third the line: that one isn't for the options yet
            again = kind == "selection" and self.last_click is not None and self.last_click[1] == anchor \
                and now - self.last_click[0] <= self.dbl + 0.35
            if not pinched and hold and hold[2] and not again:
                self.pending, self.p = None, anchor
                return "helper"                   # a calendar, number pad… instead of a click
            if not pinched:                       # released within HOLD_S: a click
                anchor, self.clicks = self._click(anchor, now)
                self.pending = None
                self.p = anchor
                return "click"
            pulled = self._pulled(x, y, p, anchor, hand) and now - t0 > 0.2
            if now - t0 < self.HOLD_S and not (kind == "text" and pulled and not self.choosing):
                return None                       # still deciding: pointer stays put
            still = not pulled if kind in ("text", "selection") else abs(p[0] - anchor[0]) + abs(p[1] - anchor[1]) < 90
            if self.choosing or (hold and still):  # held still on a control: talk to it
                if hold and hold[1] and not self.choosing:
                    self._click(anchor, now)
                self.pending, self.talking, self.p = None, True, anchor
                return "talk"
            self._post(Q.kCGEventLeftMouseDown, anchor)   # held long enough: start a drag
            self.pending, self.drag_from = None, anchor
            self.down, self.down_at = True, now
            self.p = self.sent = anchor
            return "drag"
        if not pinched and self.down:
            if apart is not None:                 # where it was when the fingers parted
                p = next((q for t, q in self.hist if t >= apart), p)
            self._post(Q.kCGEventLeftMouseUp, p)
            self.down, self.sent = False, p
            ev = "drop"
        elif self.sent is None or any(push) or abs(p[0] - self.sent[0]) + abs(p[1] - self.sent[1]) > 1.0:
            self._post(Q.kCGEventLeftMouseDragged if self.down else Q.kCGEventMouseMoved, p, push=push)
            self.sent = p
        self.p = p
        return ev


# ================================================================== recognition
def render_strokes(strokes, path, width=1800):
    import cv2
    h = int(width / PAD_ASPECT)
    img = np.full((h, width), 255, np.uint8)
    pts_all = np.array([p for s in strokes for p in s])
    # crop to the ink with a margin so small writing still fills the image
    lo, hi = pts_all.min(0), pts_all.max(0)
    cx, cy = (lo + hi) / 2
    scale = min(h * 0.75 / max(hi[1] - lo[1], 0.02), width * 0.85 / max((hi[0] - lo[0]) * PAD_ASPECT, 0.02))
    for s in strokes:
        p = np.array([((x - cx) * PAD_ASPECT * scale + width / 2, (y - cy) * scale + h / 2) for x, y in s])
        cv2.polylines(img, [p.astype(np.int32)], False, 0, thickness=max(10, int(h / 28)), lineType=cv2.LINE_AA)
    cv2.imwrite(path, img)
    return path


def recognize(strokes, languages=("pt-BR", "en-US")) -> str:
    """Handwriting -> text with Apple's Vision framework (on-device)."""
    import Vision
    from Foundation import NSURL
    path = render_strokes(strokes, tempfile.mktemp(suffix=".png", prefix="gaze-ink-"))
    url = NSURL.fileURLWithPath_(path)
    lines = []
    # accurate (0) reads cursive best; fast (1) as a fallback when it returns nothing
    for level in (0, 1):
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(level)
        req.setUsesLanguageCorrection_(True)
        req.setRecognitionLanguages_(list(languages) if level == 0 else ["en-US"])
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
        ok, _ = handler.performRequests_error_([req], None)
        for o in (req.results() or []) if ok else []:
            c = o.topCandidates_(1)
            if c:
                lines.append((o.boundingBox().origin.y, str(c[0].string())))
        if lines:
            break
    Path(path).unlink(missing_ok=True)
    return " ".join(t for _, t in sorted(lines, key=lambda r: -r[0])).strip()


# ================================================================== phone glance
class PhoneGlance:
    """Looking down past the bottom of your screens (at a phone on the desk) for a
    moment. Learns what 'below the screens' means from the calibration data."""

    def __init__(self, hold_s=1.2):
        self.hold_s = hold_s
        self.ready = False
        self.since = None
        self.fired = False
        self.score = 0.0

    def fit(self, X, Y):
        X, Y = np.asarray(X), np.asarray(Y)
        if len(X) < 30:
            return
        y = Y[:, 1]
        self.sp = 1.0 if np.corrcoef(X[:, 5], y)[0, 1] >= 0 else -1.0     # head pitch
        self.sb = 1.0 if np.corrcoef(X[:, 3], y)[0, 1] >= 0 else -1.0     # eyes up/down
        self.p_edge = np.percentile(self.sp * X[:, 5], 98)
        self.b_edge = np.percentile(self.sb * X[:, 3], 98)
        self.ready = True

    def update(self, vec, now) -> bool:
        if not self.ready:
            return False
        p = self.sp * vec[5] - self.p_edge
        b = self.sb * vec[3] - self.b_edge
        self.score = max(p, 0) / 0.10 + max(b, 0) / 0.20
        if self.score > 1.0:
            self.since = self.since or now
            if now - self.since > self.hold_s and not self.fired:
                self.fired = True
                return True
        elif self.score < 0.6:
            self.since, self.fired = None, False
        return False


def copy_to_clipboard(text=None, image_path=None):
    """Put text and/or an image on the clipboard; with Universal Clipboard it's on
    your iPhone too (same Apple Account, Handoff on)."""
    from AppKit import NSImage, NSPasteboard, NSPasteboardTypeString
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    objs = []
    if image_path:
        img = NSImage.alloc().initWithContentsOfFile_(image_path)
        if img is not None:
            objs.append(img)
    if objs:
        pb.writeObjects_(objs)
    if text:
        pb.setString_forType_(text, NSPasteboardTypeString)
