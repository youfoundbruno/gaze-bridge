"""How precise is the gaze right now? Decides whether we can point at an element,
only at a window, or only at a screen — and suggests head corrections."""
from __future__ import annotations

import collections
import math
import time

import numpy as np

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
        self._bad_since = None

    def update(self, model, vec, raw_point, screen, head_out_cm, face=True):
        if not face or model is None or not model.ready or screen not in model.screens:
            self.level, self.reason = "none", "no face / not calibrated"
            return self.level
        self.raw.append(raw_point)
        pts = np.array(self.raw)
        spread = float(np.sqrt(pts.var(0).sum())) if len(pts) > 3 else 0.0

        err = model.screens[screen].error
        err = 300.0 if err is None or not np.isfinite(err) else float(err)
        ref = getattr(model, "head_ref", {}).get(screen)
        yaw_off = abs(math.degrees(vec[4]) - ref["yaw"]) if ref else 0.0
        penalty = 1 + head_out_cm / 4 + max(0.0, yaw_off - 12) / 10
        r = self.scale * err * penalty + 0.7 * spread
        self.radius = r if self.radius is None else 0.85 * self.radius + 0.15 * r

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
        self.level = level
        self.reason = (f"±{self.radius:.0f} pt (calibration {err:.0f} pt, head offset {head_out_cm:.0f} cm, "
                       f"{yaw_off:.0f}° off-axis, jitter {spread:.0f} pt)")
        self._guide(vec, screen, ref, head_out_cm)
        return level

    def _guide(self, vec, screen, ref, head_out_cm):
        """A head hint when you've moved away from where you calibrated."""
        if not self.guidance or ref is None:
            self.hint = None
            return
        tz = vec[34] * 10
        dz = tz - ref["t"][2]            # tz is negative: more negative = farther from the camera
        hint = None
        if dz < -6:
            hint = "closer"
        elif dz > 6:
            hint = "back"
        elif head_out_cm > 5:
            hint = "usual"
        now = time.time()
        if hint:
            self._bad_since = self._bad_since or now
            self.hint = hint if now - self._bad_since > 1.5 else None
        else:
            self._bad_since, self.hint = None, None

    def to_json(self):
        return dict(gaze_level=self.level,
                    gaze_radius_pt=round(self.radius) if self.radius else None)
