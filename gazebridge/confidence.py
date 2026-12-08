"""How precise is the gaze right now? Decides whether we can point at an element,
only at a window, or only at a screen — and suggests head corrections."""
from __future__ import annotations

import collections
import math
import time

import numpy as np

from .model import head_offset, held, tilt

LEVELS = ("none", "screen", "window", "element")


class Confidence:
    def __init__(self, element_radius=160.0, window_radius=450.0, scale=0.5, guidance=True):
        self.element_radius, self.window_radius, self.scale = element_radius, window_radius, scale
        self.guidance = guidance
        self.raw = collections.deque(maxlen=15)
        self.radius = None
        self.level = "none"
        self.reason = ""
        self.hint = None
        self.away_since = None
        self.moving = False              # walking, or changing position right now
        self.still_since = None          # in one place since then
        self.far_off = False             # somewhere else entirely: standing, another chair
        self.tilted = False              # for half a minute now, the head is held at another angle than was learned
        self._angles = collections.deque()
        self._head = collections.deque()
        self._hint_at = self._seen = 0.0
        self.quiet_until = 0.0

    def update(self, model, vec, raw_point, screen, head_out_cm, face=True, on_screen=True):
        if not face or model is None or not model.ready or screen not in model.screens:
            self.level, self.reason = "none", "no face / not calibrated"
            return self.level
        self.raw.append(raw_point)
        pts = np.array(self.raw)
        spread = float(np.sqrt(pts.var(0).sum())) if len(pts) > 3 else 0.0

        err = model.screens[screen].error
        err = 300.0 if err is None or not np.isfinite(err) else float(err)
        ref = model.near(vec, screen)
        yaw_off = abs(math.degrees(vec[4]) - ref["yaw"]) if ref else 0.0
        penalty = 1 + head_out_cm / 4 + max(0.0, yaw_off - 12) / 10
        r = self.scale * err * penalty + 0.7 * spread
        self.radius = r if self.radius is None else 0.85 * self.radius + 0.15 * r

        self._posture(model, vec, screen, on_screen)
        margin = model.classifier.margin(vec)
        cur = LEVELS.index(self.level)
        up = 0.87   # hysteresis: a level is easier to keep than to reach
        def ok(th, lvl):
            return self.radius <= (th if cur < LEVELS.index(lvl) else th / up)
        if ok(self.element_radius, "element"):
            level = "element"
        elif ok(self.window_radius, "window"):
            level = "window"
        else:
            level = "screen" if margin < 0.8 else "none"
        if level == "element" and ref and (self.tilted or head_offset(vec, ref) > self.FAR_OFF_CM
                                           or abs(vec[34] * 10 - ref["t"][2]) > self.DEPTH_CM):
            level = "window"             # standing, much closer or farther: steady, but not yet exact
        self.level = level
        self.reason = (f"±{self.radius:.0f} pt (calibration {err:.0f} pt, head offset {head_out_cm:.0f} cm, "
                       f"{yaw_off:.0f}° off-axis, jitter {spread:.0f} pt)")
        self._guide(vec, screen, ref, head_out_cm)
        return level

    AWAY_S, SHOW_S, QUIET_S = 3.0, 6.0, 60.0
    MOVING_CM, FAR_OFF_CM, DEPTH_CM = 2.5, 18.0, 12.0

    POSTURE_S, TILT_DEG = 30.0, np.array([10.0, 6.0, 8.0])     # turned, tipped, leaned

    def _posture(self, model, vec, screen, on_screen):
        """Leaning back, in bed, or the laptop's lid moved: the head is in about the same place but
        held differently. Judged over half a minute of looking at the screen, so a nod, the phone or
        somebody at the door doesn't count."""
        now, a = time.time(), self._angles
        if a and (now - a[-1][0] > 20 or a[-1][1] != screen or self.moving):
            a.clear()
            self.tilted = False
        if (a and now - a[-1][0] < 0.5) or self.moving or not on_screen:
            return
        a.append((now, screen, *held(vec, model.screens[screen].ref["k"])))
        while now - a[0][0] > self.POSTURE_S:
            a.popleft()
        if now - a[0][0] < self.POSTURE_S * 0.9 or len(a) < self.POSTURE_S * 0.8:
            self.tilted = self.tilted and len(a) > 1
            return
        usual = np.median([x[2:] for x in a], axis=0)
        sm = model.screens[screen]
        off = [tilt(usual, s) / self.TILT_DEG for s in (sm.ref, *sm.spots) if head_offset(vec, s) < self.DEPTH_CM]
        if len(model.screens) > 1:       # turning the head is how you go to another screen
            off = [o[1:] for o in off]
        self.tilted = bool(off) and min(o.max() for o in off) > (0.7 if self.tilted else 1)

    def relearned(self):
        self._angles.clear()
        self.tilted = False

    def _movement(self, vec, now):
        """Moving: the head hasn't stayed in one place over the last 3 seconds. Nodding or
        looking around hardly counts; walking, also on a treadmill, does."""
        if now - self._seen > 2:
            self._head.clear()
            self.moving, self.still_since = False, None
        self._head.append((now, *(vec[[32, 33, 34]] * (10, 10, 5))))     # the distance is less exact: half
        while now - self._head[0][0] > 3:
            self._head.popleft()
        if now - self._head[0][0] < 1.5:
            return
        sway = float(np.sqrt(np.array(self._head)[:, 1:].var(0).sum()))
        self.moving = sway > self.MOVING_CM * (0.7 if self.moving else 1)
        self.still_since = None if self.moving else self.still_since or now

    def _guide(self, vec, screen, ref, head_out_cm):
        """Ask you back to about where you calibrated, without nagging: only when you're
        well away for a few seconds, for a few seconds, and at most once a minute."""
        now = time.time()
        self._movement(vec, now)
        if now - self._seen > 2:         # you were gone: start over
            self.away_since, self.hint = None, None
        self._seen = now
        if not self.guidance or ref is None:
            self.away_since, self.hint, self.far_off = None, None, False
            return
        dz = vec[34] * 10 - ref["t"][2]  # negative: farther from the camera
        ease = 0.7 if self.hint else 1.0 # once shown, come clearly back to clear it
        away = None
        if abs(dz) > self.DEPTH_CM * ease:
            away = "closer" if dz < 0 else "back"
        elif head_offset(vec, ref) > 9 * ease:
            away = "usual"
        self.far_off = head_offset(vec, ref) > self.FAR_OFF_CM * ease
        if not away:
            self.away_since, self.hint = None, None
            return
        self.away_since = self.away_since or now
        # moving: no use asking; somewhere else on purpose: a quick calibration is offered instead
        if now < self.quiet_until or self.moving or self.far_off:
            self.hint = None
        elif self.hint:
            self.hint = away if now - self._hint_at < self.SHOW_S else None
        elif now - self.away_since > self.AWAY_S and now - self._hint_at > self.QUIET_S:
            self.hint, self._hint_at = away, now

    def to_json(self):
        return dict(gaze_level=self.level,
                    gaze_radius_pt=round(self.radius) if self.radius else None)
