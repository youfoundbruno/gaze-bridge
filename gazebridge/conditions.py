"""Can the camera see you well enough? Looks at the light, your eyes and where you are in
the picture, and says what is wrong and how to fix it.

Pure numpy, no camera or macOS dependencies, so it can be tested on its own."""
from __future__ import annotations

import time

import numpy as np

from .model import LEFT_EYE, RIGHT_EYE

# Asked first: can the eyes be made out at all? Only then why. A dark room, a dark wall or
# dark skin is fine as long as the white of the eye stands out from the rest.
EYE_CONTRAST = 28                      # brightest minus darkest around the eyes, of 255
EYE_PX = 20                            # eye width in camera pixels: about 1.5 m away
SLOW_FPS = 10


def _gray(a):
    return a.astype(np.float32) @ np.array([0.114, 0.587, 0.299], np.float32)      # BGR


def _soft(g):
    """Averaged over 3 x 3, so the grain of a dark picture doesn't pass for detail."""
    if min(g.shape) < 5:
        return g
    return sum(g[i:g.shape[0] - 2 + i, j:g.shape[1] - 2 + j] for i in range(3) for j in range(3)) / 9


def measure(frame, lm=None) -> dict:
    """frame: BGR picture. lm: the face's landmarks, or None."""
    H, W = frame.shape[:2]
    small = _gray(frame[::8, ::8])
    m = dict(top=float(np.percentile(small, 98)), light=float(np.percentile(small, 90)), flat=float(small.std()))
    if lm is None:
        return m
    x, y = np.array([p.x for p in lm]), np.array([p.y for p in lm])
    x0, x1, y0, y1 = x.min(), x.max(), y.min(), y.max()
    m["out"] = "top" if y0 < -0.05 else "side" if x0 < -0.02 or x1 > 1.02 or y1 > 1.08 else None
    px, contrast, glare = [], [], []
    for e in (RIGHT_EYE, LEFT_EYE):
        a, b = (np.array([lm[e[k]].x * W, lm[e[k]].y * H]) for k in ("outer", "inner"))
        w, c = float(np.linalg.norm(a - b)), (a + b) / 2
        px.append(w)
        r = [int(v) for v in (c[1] - w * 0.3, c[1] + w * 0.3 + 1, c[0] - w * 0.6, c[0] + w * 0.6 + 1)]
        eye = frame[max(0, r[0]):max(0, r[1]), max(0, r[2]):max(0, r[3])]
        if min(eye.shape[:2]) < 4:
            continue
        g = _soft(_gray(eye))
        contrast.append(float(np.subtract(*np.percentile(g, [95, 5]))))
        glare.append(float((g > 245).mean()))
    m["px"] = max(px)                  # turned a little, the far eye looks narrow
    if contrast:
        m["contrast"], m["glare"] = max(contrast), max(glare)
    f = np.zeros(small.shape, bool)
    f[max(0, int(y0 * H / 8)):max(0, int(y1 * H / 8) + 1), max(0, int(x0 * W / 8)):max(0, int(x1 * W / 8) + 1)] = True
    if f.any() and not f.all():
        m["face"], m["blown"] = float(np.median(small[f])), float((small[~f] > 240).mean())
    return m


def judge(m, fps=30.0, eyes=True, active=False) -> str | None:
    """The one thing most worth fixing, or None. eyes: Eye Control is on (hands only need
    light). active: the keyboard or mouse is being used, so someone is there."""
    if "px" not in m and m["top"] < 22 and m["flat"] < 5:
        return "covered" if active or not eyes else None
    dark = m["light"] < 60
    if not eyes:
        return "dark" if dark else None
    if "px" not in m:                  # no face
        return None if not active else "dark" if dark else "unseen"
    if m["out"]:
        return "too_high" if m["out"] == "top" else "edge"
    if m["px"] < EYE_PX:
        return "far"
    if m.get("glare", 0) > 0.25:
        return "glare"
    if m.get("contrast", 99) < EYE_CONTRAST:
        return "dark" if dark else "backlit" if m.get("blown", 0) > 0.15 and m["face"] < 90 else "unclear"
    return None if fps >= SLOW_FPS else "dark" if dark else "slow"


class Conditions:
    """A problem counts once it lasted, and goes when it's really gone. The hint shows for a
    few seconds and rarely; the menu keeps saying it for as long as it's true."""
    LASTS, CLEARS, SHOW_S, GAP_S, AGAIN_S = 5.0, 2.0, 8.0, 60.0, 900.0
    SLOWER = {"unseen": 10.0, "slow": 15.0, "moving": 8.0}

    def __init__(self):
        self.kind = None               # what's wrong now
        self.hint = None               # what to show now
        self.next = 0.0                # when to look again
        self.failed = False
        self.found = None              # seen in the latest picture
        self._since = self._ok = None
        self._told, self._told_at = {}, -1e9

    def reset(self):
        self.kind = self.hint = self.found = self._ok = None

    def update(self, found, show=True, now=None):
        now = time.monotonic() if now is None else now
        if found != self.found:
            self.found, self._since = found, now
        if found == self.kind:
            self._ok = None
        elif found and now - self._since >= self.SLOWER.get(found, self.LASTS):
            self.kind, self._ok = found, None
        elif self.kind and not found:
            self._ok = now if self._ok is None else self._ok
            if now - self._ok >= self.CLEARS:
                self.kind = None
        if self.hint and (self.hint != self.kind or now - self._told_at > self.SHOW_S):
            self.hint = None
        if show and self.kind and not self.hint and now - self._told_at > self.GAP_S \
                and now - self._told.get(self.kind, -1e9) > self.AGAIN_S:
            self.hint, self._told_at = self.kind, now
            self._told[self.kind] = now
        return self.kind
