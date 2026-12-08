"""Gaze features, regression model, smoothing and fixation detection.

Pure numpy, no camera or macOS dependencies, so it can be tested on its own.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np

# MediaPipe FaceLandmarker (478 landmarks incl. irises).
# "Right"/"left" are the subject's own eyes.
RIGHT_EYE = dict(outer=33, inner=133, top=159, bottom=145, iris=468)
LEFT_EYE = dict(outer=263, inner=362, top=386, bottom=374, iris=473)

BLEND_NAMES = [
    "eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight",
    "eyeBlinkLeft", "eyeBlinkRight",
]


BASE_DIM = 35


def extend_features(v):
    """Geometry-motivated terms that let the model handle a moving head.

    Where your gaze lands on screen is roughly
        eye position + distance x tan(head angle + eye-in-head angle)
    so the effect of an eye or head rotation on the screen point scales with your
    distance to the camera (tz), and moving sideways (tx, ty) shifts it directly.
    The terms are computed from the 35 base features, so older calibrations still load."""
    v = np.asarray(v, dtype=float)
    if v.shape[-1] != BASE_DIM:
        v = v[..., :BASE_DIM]
    hx, vy, bh, bv, yaw, pitch = (v[..., i] for i in range(6))
    tx, ty, dist = v[..., 32], v[..., 33], np.abs(v[..., 34])
    extra = np.stack([dist * yaw, dist * pitch, dist * bh, dist * bv, dist * hx, dist * vy,
                      tx * dist, ty * dist], axis=-1)
    return np.concatenate([v, extra], axis=-1)


@dataclass
class Sample:
    """One camera frame turned into gaze features."""
    t: float
    vec: np.ndarray          # feature vector fed to the model
    blink: float             # 0..1, max of both eyes
    yaw: float
    pitch: float
    iris_px: list            # [(x, y), (x, y)] in camera pixels, for the preview


def _eye(lm, idx, W, H):
    p = lambda i: np.array([lm[i].x * W, lm[i].y * H, lm[i].z * W])
    o, n, top, bot, ir = p(idx["outer"]), p(idx["inner"]), p(idx["top"]), p(idx["bottom"]), p(idx["iris"])
    axis = n - o
    w = np.linalg.norm(axis) + 1e-9
    ax = axis / w
    rel = ir - (o + n) / 2
    up = top - bot
    up = up - up.dot(ax) * ax
    up = up / (np.linalg.norm(up) + 1e-9)
    return rel.dot(ax) / w, rel.dot(up) / w, (ir[0], ir[1])


def head_pose(matrix) -> tuple[float, float, float, float, float, float]:
    M = np.asarray(matrix, dtype=float).reshape(4, 4)
    R = M[:3, :3]
    pitch = math.atan2(R[2, 1], R[2, 2])
    yaw = math.asin(max(-1.0, min(1.0, -R[2, 0])))
    roll = math.atan2(R[1, 0], R[0, 0])
    tx, ty, tz = M[:3, 3]
    return yaw, pitch, roll, tx, ty, tz


def features(landmarks, blendshapes, matrix, W, H, t=None) -> Sample:
    """landmarks: list of NormalizedLandmark; blendshapes: list of Category; matrix: 4x4."""
    uR, vR, irR = _eye(landmarks, RIGHT_EYE, W, H)
    uL, vL, irL = _eye(landmarks, LEFT_EYE, W, H)
    b = {c.category_name: c.score for c in blendshapes} if blendshapes else {}
    g = lambda k: b.get(k, 0.0)
    bh = (g("eyeLookOutLeft") + g("eyeLookInRight") - g("eyeLookInLeft") - g("eyeLookOutRight")) / 2
    bv = (g("eyeLookUpLeft") + g("eyeLookUpRight") - g("eyeLookDownLeft") - g("eyeLookDownRight")) / 2
    yaw, pitch, roll, tx, ty, tz = head_pose(matrix) if matrix is not None else (0, 0, 0, 0, 0, 0)

    hx, vy = uR - uL, vR + vL
    core = [hx, vy, bh, bv, yaw, pitch]
    quad = [core[i] * core[j] for i in range(len(core)) for j in range(i, len(core))]
    vec = extend_features(np.array(core + quad + [uR, uL, vR, vL, roll, tx / 10, ty / 10, tz / 10], dtype=float))
    return Sample(
        t=t if t is not None else time.time(), vec=vec,
        blink=max(g("eyeBlinkLeft"), g("eyeBlinkRight")),
        yaw=yaw, pitch=pitch, iris_px=[irR, irL],
    )


class GazeModel:
    """Weighted ridge regression from features to global screen points."""

    def __init__(self, alpha: float = 1.0):
        self.alpha = alpha
        self.mu = self.sd = self.beta = None
        self.bias = np.zeros(2)      # one-dot "recenter" correction

    @property
    def ready(self) -> bool:
        return self.beta is not None

    def fit(self, X, Y, w=None, floor=0.0):
        """floor: the least spread to assume per feature, so one that barely moved during
        calibration can't throw the result off when it moves later."""
        X, Y = np.asarray(X, float), np.asarray(Y, float)
        w = np.ones(len(X)) if w is None else np.asarray(w, float)
        self.mu = (X * w[:, None]).sum(0) / w.sum()
        self.sd = np.sqrt(((X - self.mu) ** 2 * w[:, None]).sum(0) / w.sum()) + 1e-6
        self.sd = np.maximum(self.sd, floor)
        Z = np.hstack([(X - self.mu) / self.sd, np.ones((len(X), 1))])
        reg = self.alpha * np.eye(Z.shape[1])
        reg[-1, -1] = 0  # don't shrink the intercept
        A = Z.T @ (Z * w[:, None]) + reg
        self.beta = np.linalg.solve(A, Z.T @ (Y * w[:, None]))
        self.bias = np.zeros(2)
        return self

    def predict(self, x) -> np.ndarray:
        z = np.append((np.asarray(x, float) - self.mu) / self.sd, 1.0)
        return z @ self.beta + self.bias

    def to_dict(self):
        return dict(alpha=self.alpha, mu=self.mu, sd=self.sd, beta=self.beta, bias=self.bias)

    @classmethod
    def from_dict(cls, d):
        m = cls(float(d["alpha"]))
        m.mu, m.sd, m.beta, m.bias = (np.asarray(d[k], float) for k in ("mu", "sd", "beta", "bias"))
        return m


def leave_one_point_out_error(X, Y, groups, alpha=1.0, floor=0.0) -> float:
    """Mean error (in points) when each calibration dot is predicted by a model fit without it."""
    X, Y, groups = np.asarray(X), np.asarray(Y), np.asarray(groups)
    errs = []
    for g in np.unique(groups):
        tr, te = groups != g, groups == g
        if tr.sum() < 10 or te.sum() == 0:
            continue
        m = GazeModel(alpha).fit(X[tr], Y[tr], floor=floor)
        pred = np.array([m.predict(x) for x in X[te]]).mean(0)
        errs.append(np.linalg.norm(pred - Y[te].mean(0)))
    return float(np.mean(errs)) if errs else float("nan")


class OneEuro:
    """One Euro filter (Casiez et al.): smooth when still, responsive when moving."""

    def __init__(self, min_cutoff=0.8, beta=0.004, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _a(cutoff, dt):
        r = 2 * math.pi * cutoff * dt
        return r / (r + 1)

    def __call__(self, x, t):
        x = np.asarray(x, float)
        if self.x is None:
            self.x, self.dx, self.t = x, np.zeros_like(x), t
            return x
        dt = max(t - self.t, 1e-3)
        dx = (x - self.x) / dt
        self.dx = self.dx + self._a(self.d_cutoff, dt) * (dx - self.dx)
        cutoff = self.min_cutoff + self.beta * np.linalg.norm(self.dx)
        self.x = self.x + self._a(cutoff, dt) * (x - self.x)
        self.t = t
        return self.x


@dataclass
class Fixation:
    id: int
    t_start: float
    t_end: float
    x: float
    y: float
    n: int = 1
    committed: bool = False
    info: dict = field(default_factory=dict)   # filled in by the accessibility lookup
    crop: str | None = None
    pinned: bool = False
    level: str = "element"          # how precise the gaze was: element / window / screen
    radius: float | None = None     # estimated gaze uncertainty (pt)
    looked: tuple | None = None     # where it was last looked up
    looking: bool = False           # being looked up right now
    steered: bool = False           # moved with the head since it began

    @property
    def duration(self) -> float:
        return self.t_end - self.t_start

    def to_json(self) -> dict:
        return dict(
            id=self.id, x=round(self.x), y=round(self.y),
            t_start=round(self.t_start, 2), t_end=round(self.t_end, 2),
            duration_ms=round(self.duration * 1000), pinned=self.pinned,
            crop=self.crop, gaze_level=self.level,
            gaze_radius_pt=round(self.radius) if self.radius else None, **self.info,
        )


class FixationDetector:
    """Dispersion-style detector: points within `radius` of the running centroid extend
    the current fixation; it becomes a real (committed) fixation after `min_ms`."""

    def __init__(self, radius=110.0, min_ms=280, max_gap_ms=250):
        self.radius, self.min_s, self.max_gap = radius, min_ms / 1000, max_gap_ms / 1000
        self.cur: Fixation | None = None
        self._next_id = 1

    def update(self, x, y, t):
        """Returns (fixation, event) where event is None, 'commit' or 'extend'."""
        c = self.cur
        if c and t - c.t_end <= self.max_gap and math.hypot(x - c.x, y - c.y) <= self.radius:
            c.n += 1
            k = 1.0 / min(c.n, 30)   # running mean that slowly forgets the start
            c.x += (x - c.x) * k
            c.y += (y - c.y) * k
            c.t_end = t
            if not c.committed and c.duration >= self.min_s:
                c.committed = True
                return c, "commit"
            return c, "extend" if c.committed else None
        self.cur = Fixation(self._next_id, t, t, x, y)
        self._next_id += 1
        return self.cur, None


# ---------------------------------------------------------------------------------
# Two-stage model: head pose picks the screen, then a per-screen eyes+head model
# finds the point on it.

# Indices into the feature vector built by features():
#   0..5 core (hx, vy, bh, bv, yaw, pitch), 6..26 quadratic terms of core,
#   27..30 raw eye uR uL vR vL, 31 roll, 32..34 head translation tx ty tz (cm/10)
HEAD_IDX = [4, 5, 32, 33, 34]          # yaw, pitch, tx, ty, tz — "where is my face pointing"
GEO = list(range(35, 43))
CANDIDATE_SUBSETS = {
    "geometric": [2, 3, 4, 5, 32, 33, 34] + GEO,
    "geometric+eyes": [0, 1, 2, 3, 4, 5, 27, 28, 29, 30, 32, 33, 34] + GEO,
    "geometric+all": list(range(43)),
    "core": list(range(6)),
    "blend+head": [2, 3, 4, 5],
    "core+quad": list(range(27)),
    "all": list(range(35)),
    "eyes+blend+head": [2, 3, 4, 5, 27, 28, 29, 30, 32, 33, 34],
}
# Calibrated from one spot: nothing was learned about moving the head around, so only
# the eyes and the direction you face count.
_EYE_QUAD = [6 + k for k, (i, j) in enumerate((i, j) for i in range(6) for j in range(i, 6)) if j < 4]
ONE_SPOT_SUBSETS = {
    "one spot": list(range(6)),
    "one spot, blend": [2, 3, 4, 5],
    "one spot, eyes": [2, 3, 4, 5, 27, 28, 29, 30],
    "one spot, curved": list(range(6)) + _EYE_QUAD,
}
# How much of the head's turning to take from geometry instead of learning it. Learned from one
# spot it comes out wrong: raise your head while you look at the same thing, and your eyes turn
# down in it. A still head never showed that, so the gaze point would go down.
TURNS = {1.0: 1.0, 0.7: 1.1, 0.0: 1.6}      # share: how clearly it must win. 0 is learning it after all
ONE_SPOT = 0.7                         # head stayed within 7 cm on every axis
CANDIDATE_ALPHAS = (1.0, 10.0, 100.0)
FLOOR = np.full(BASE_DIM + 8, 1e-6)
FLOOR[[4, 5]] = 0.035                  # facing direction: 2 degrees


def head_shift(x, spot):
    """Move your head 5 cm to the right, keep your eyes and face at the same angle, and you
    look 5 cm further right on the screen. The camera sees you mirrored (your right is its
    left) and its up is up, so both signs flip. Turn or tip it by a degree with your eyes still
    in it, and you look about a centimetre further (spot[3] of that, from the angles spot[2])."""
    if spot is None:
        return 0.0
    x = np.asarray(x)
    move = (spot[0] - x[..., [32, 33]]) * 10
    if spot[3]:
        turn = np.clip((x[..., [4, 5]] - spot[2]) * (-1, 1), -0.45, 0.45)      # to your right, down
        move = move + spot[3] * np.clip(np.abs(x[..., [34]]) * 10, 30, 100) * np.tan(turn)
    return move * spot[1]


def head_offset(x, ref) -> float:
    """cm between your head and the calibrated spot. Sideways and up or down shift the gaze
    point directly; closer or farther only scales it, so that counts half."""
    return head_offset_cm(np.asarray(x)[[32, 33, 34]] * 10, ref["t"])


def head_offset_cm(a, b) -> float:
    dx, dy, dz = np.asarray(a) - b
    return float(math.sqrt(dx * dx + dy * dy + dz * dz / 4))


def follow(X) -> float:
    """How much this person's head tips along when their eyes look up or down."""
    e, p = np.asarray(X)[:, 3], np.asarray(X)[:, 5]
    e = e - e.mean()
    return float(np.clip((e * (p - p.mean())).sum() / ((e ** 2).sum() + 0.002 * len(e)), -1.5, 1.5))


def held(X, k):
    """How the head is held, in degrees: turned, tipped, leaned. Tipped counts only beyond what
    the eyes explain: looking down tips head and eyes the same way, leaning back tips the head
    one way and the eyes make up for it."""
    X = np.asarray(X)
    return np.degrees(np.stack([X[..., 4], X[..., 5] - k * X[..., 3], X[..., 31]], axis=-1))


def stance(X, k=0.0) -> dict:
    """Where the head was (cm), and how it was held while looking around a screen."""
    X = np.asarray(X)
    a = held(X, k)
    return dict(t=np.median(X[:, [32, 33, 34]], axis=0) * 10, yaw=float(np.median(a[:, 0])), k=k,
                angle=np.median(a, axis=0), lo=np.percentile(a, 5, axis=0), hi=np.percentile(a, 95, axis=0))


def tilt(angle, s):
    """Degrees beyond how the head was usually held there."""
    return np.maximum(s["lo"] - angle, 0) + np.maximum(angle - s["hi"], 0)


def apart(x, s) -> float:
    """How far from a learned position, in cm. A degree of tipping or leaning the head beyond
    what was usual there counts as a centimetre."""
    return math.hypot(head_offset(x, s), *tilt(held(x, s["k"]), s)[1:])


def stances_apart(a, b) -> float:
    return math.hypot(head_offset_cm(a["t"], b["t"]), max(0.0, float(np.abs(a["angle"] - b["angle"])[1:].max()) - 2))


SAME_SPOT_CM = 5.0
MAX_SPOTS = 4                          # per screen; the oldest makes room


class ScreenClassifier:
    """Nearest centroid on head pose, with hysteresis so it doesn't flicker
    between screens when your head is half-way."""

    def __init__(self, switch_ratio=0.75):
        self.ids, self.centroids, self.scale = [], None, None
        self.switch_ratio = switch_ratio
        self.current = None
        self.moves = np.zeros((1, len(HEAD_IDX)))      # how the head differs at each learned position

    def fit(self, X, D):
        X, D = np.asarray(X, float)[:, HEAD_IDX], np.asarray(D)
        self.ids = sorted(set(D.tolist()))
        self.centroids = np.array([np.median(X[D == i], axis=0) for i in self.ids])
        within = np.concatenate([X[D == i] - c for i, c in zip(self.ids, self.centroids)])
        self.scale = np.maximum(within.std(0), [0.04, 0.04, 0.3, 0.3, 0.3])   # 2 degrees, 3 cm
        return self

    def distances(self, x):
        h = (np.asarray(x, float)[HEAD_IDX] - self.moves[:, None] - self.centroids) / self.scale
        dist = np.sqrt((h ** 2).sum(2))                # learned position x screen
        return dist[dist.min(1).argmin()]

    def margin(self, x) -> float:
        """best distance / second-best distance: near 0 = clearly one screen, near 1 = in between."""
        if len(self.ids) < 2:
            return 0.0
        dist = np.sort(self.distances(x))
        return float(dist[0] / (dist[1] + 1e-9))

    def classify(self, x, sticky=True):
        if len(self.ids) == 1:
            return self.ids[0]
        dist = self.distances(x)
        best = int(np.argmin(dist))
        if sticky and self.current in self.ids:
            cur = self.ids.index(self.current)
            if best != cur and dist[best] > self.switch_ratio * dist[cur]:
                best = cur
        if sticky:
            self.current = self.ids[best]
        return self.ids[best]


def faced(x, displays) -> dict:
    """The display your face points at, without any calibration: the camera sits on top of the
    built-in screen (or the main one), the others are where System Settings has them, about
    60 cm away, and the head does roughly 60% of the turning."""
    cam = next((d for d in displays if d.get("builtin")), None) or next((d for d in displays if d["main"]), displays[0])
    right, down = np.degrees([-x[4], x[5]])

    def off(d):
        cm = (cam["pt_per_cm"] + d["pt_per_cm"]) / 2
        dx = (d["x"] + d["w"] / 2 - cam["x"] - cam["w"] / 2) / cm
        dy = (d["y"] + d["h"] / 2 - cam["y"]) / cm
        return math.hypot(0.6 * math.degrees(math.atan2(dx, 60)) - right, 0.7 * (0.6 * math.degrees(math.atan2(dy, 60)) - down))
    return min(displays, key=off)


class ScreenModel:
    def __init__(self, idx, alpha, display_id):
        self.idx, self.alpha, self.display_id = idx, alpha, display_id
        self.model = GazeModel(alpha)
        self.error = None
        self.spot = None         # (head position, pt per cm, head angles, how much they count) when calibrated from one spot
        self.ref = None          # head position and angle of the full calibration
        self.spots = []          # positions learned later, see MultiScreenModel.learn_spots

    def at(self, x):
        """(slope, offset) that corrects a prediction for where your head is: the learned
        positions, blended by how near they are."""
        if not self.spots:
            return np.ones(2), np.zeros(2)
        spots = list(self.spots)
        if min(stances_apart(s, self.ref) for s in spots) > SAME_SPOT_CM:
            spots.append(dict(self.ref, a=np.ones(2), b=np.zeros(2)))
        d2 = np.array([apart(x, s) ** 2 for s in spots])
        w = np.exp(-(d2 - d2.min()) / SAME_SPOT_CM ** 2)
        w /= w.sum()
        return sum(k * s["a"] for k, s in zip(w, spots)), sum(k * s["b"] for k, s in zip(w, spots))

    def fit(self, X, Y, w=None):
        X = np.asarray(X)
        self.model.fit(X[:, self.idx], Y - head_shift(X, self.spot), w, floor=FLOOR[self.idx])
        return self

    def predict(self, x):
        x = np.asarray(x)
        a, b = self.at(x)
        return a * self.plain(x) + b + self.model.bias

    def plain(self, x):
        """The full calibration's answer, without the positions learned later or "recenter"."""
        return self.model.predict(x[self.idx]) - self.model.bias + head_shift(x, self.spot)


class MultiScreenModel:
    """Stage 1: ScreenClassifier on head pose. Stage 2: per-screen regression whose
    feature subset and regularisation are chosen by leave-one-dot-out error."""

    def __init__(self):
        self.classifier = ScreenClassifier()
        self.screens: dict[int, ScreenModel] = {}
        self.last_screen = None
        self.pt_per_cm: dict[int, float] = {}      # per display, from its physical size

    @property
    def ready(self):
        return bool(self.screens)

    def fit(self, X, Y, G, D, w=None, choose=True, clean=True):
        X, Y, G, D = (np.asarray(a) for a in (X, Y, G, D))
        if X.shape[1] != BASE_DIM + 8:
            X = extend_features(X)
        w = np.ones(len(X)) if w is None else np.asarray(w, float)
        old = self.screens
        # Head positions seen during calibration, to warn when you leave that range.
        h = X[:, [32, 33, 34]]
        self.head_lo, self.head_hi = np.percentile(h, 2, axis=0), np.percentile(h, 98, axis=0)
        self.screens = {}
        for d in sorted(set(D.tolist())):
            m = D == d
            if m.sum() < 15:
                continue
            if choose or d not in old:
                best = None
                t = X[m & (G >= 0)][:, [32, 33, 34]]
                still = len(t) > 0 and np.ptp(np.percentile(t, [5, 95], axis=0), axis=0).max() < ONE_SPOT
                Xg = X[m & (G >= 0)]
                for turns in TURNS if still else (None,):
                    spot = (np.median(t[:, :2], axis=0), self.pt_per_cm.get(d, 40.0), np.median(Xg[:, [4, 5]], axis=0), turns) if still else None
                    Yg = Y[m & (G >= 0)] - head_shift(Xg, spot)
                    for name, idx in (ONE_SPOT_SUBSETS if still else CANDIDATE_SUBSETS).items():
                        if turns:
                            idx = [i for i in idx if i not in (4, 5)]
                        for a in CANDIDATE_ALPHAS:
                            # only explicit dots (G >= 0) are used to score
                            e = leave_one_point_out_error(Xg[:, idx], Yg, G[m & (G >= 0)], a, FLOOR[idx])
                            score = e * TURNS.get(turns, 1.0)
                            if np.isfinite(e) and (best is None or score < best[5]):
                                best = (e, name, idx, a, spot, score)
                if best is None:
                    best = (float("nan"), "core", CANDIDATE_SUBSETS["core"], 10.0, spot)
                sm = ScreenModel(best[2], best[3], d)
                sm.error, sm.subset, sm.spot = best[0], best[1], best[4]
            else:
                sm = ScreenModel(old[d].idx, old[d].alpha, d)
                sm.error, sm.subset, sm.spot = old[d].error, getattr(old[d], "subset", "?"), old[d].spot
            Yd = Y[m].astype(float)
            if d in old and old[d].spots:         # clicks made from a learned position
                sm.spots, sm.ref = old[d].spots, old[d].ref
                for i in np.flatnonzero(G[m] < 0):
                    a, b = sm.at(X[m][i])
                    Yd[i] = (Yd[i] - b) / a
            sm.fit(X[m], Yd, w[m])
            if d in old and not choose:
                sm.model.bias = old[d].model.bias.copy()
            self.screens[d] = sm
        keep = np.isin(D, list(self.screens))
        self.classifier.fit(X[keep], D[keep])
        # Typical head position/angle per screen, for confidence and "move back" hints.
        self.head_ref = {int(d): stance(X[D == d], follow(X[D == d])) for d in self.screens}
        for d, sm in self.screens.items():
            sm.ref = self.head_ref[int(d)]
        if clean and len(self.screens) > 1:
            # Drop calibration dots recorded before the head had turned to that screen
            # (head pose says "other screen"), then fit again without them.
            bad = []
            for g in np.unique(G[G >= 0]):
                m = G == g
                picks = [self.classifier.classify(x, sticky=False) for x in X[m]]
                if np.mean(np.array(picks) == D[m][0]) < 0.5:
                    bad.append(int(g))
            if bad:
                self.dropped_dots = bad
                keep = ~np.isin(G, bad)
                return self.fit(X[keep], Y[keep], G[keep], D[keep], w[keep], choose, clean=False)
        self.dropped_dots = getattr(self, "dropped_dots", []) if not clean else []
        return self

    def learn_spots(self, X, Y, D, S):
        """Quick calibrations from other head positions (S: which one each sample is from).
        Each adds a small stretch and shift for that position; the full calibration stays."""
        X, Y, D, S = (np.asarray(a) for a in (X, Y, D, S))
        moves = [np.zeros(len(HEAD_IDX))]
        for d, sm in self.screens.items():
            sm.spots = []
            for k in sorted(set(S[D == d].tolist()) - {0}):
                m = (D == d) & (S == k)
                if m.sum() < 15:
                    continue
                P = np.array([sm.plain(x) for x in X[m]])
                c = Y[m].mean(0)
                u, r = (P - c) / 300, Y[m] - P
                um, rm = u.mean(0), r.mean(0)
                k1 = ((u - um) * (r - rm)).sum(0) / (((u - um) ** 2).sum(0) + 0.1 * len(u))
                a = np.clip(1 + k1 / 300, 0.6, 1.6)
                sm.spots.append(dict(stance(X[m], sm.ref["k"]), a=a, b=Y[m].mean(0) - a * P.mean(0)))
                moves.append(np.median(X[m][:, HEAD_IDX], axis=0) - self.classifier.centroids[self.classifier.ids.index(d)])
        self.classifier.moves = np.array(moves)

    def near(self, x, screen):
        """The calibrated or learned head position closest to yours, or None."""
        sm = self.screens.get(screen)
        if sm is None or sm.ref is None:
            return None
        return min([sm.ref, *sm.spots], key=lambda s: apart(x, s))

    def predict(self, x, sticky=True):
        d = self.classifier.classify(x, sticky)
        self.last_screen = d
        return self.screens[d].predict(x), d

    def head_outside(self, x, screen=None, margin=0.6):
        """How far (in cm) the head is from where this screen was calibrated; 0 if near enough."""
        ref = self.near(x, screen)
        if ref is not None and (self.screens[screen].subset.startswith("one spot") or ref is not self.screens[screen].ref):
            return max(0.0, head_offset(x, ref) - 4)
        if getattr(self, "head_lo", None) is None:
            return 0.0
        h = np.asarray(x)[[32, 33, 34]]
        out = np.maximum(self.head_lo - margin - h, 0) + np.maximum(h - self.head_hi - margin, 0)
        return float(np.linalg.norm(out) * 10)

    def bias(self, d):
        """The "recenter" offset of a screen. Points you looked at are stored without it."""
        return self.screens[d].model.bias if d in self.screens else np.zeros(2)

    def set_bias(self, d, target, x):
        sm = self.screens[d]
        sm.model.bias = np.zeros(2)
        sm.model.bias = np.asarray(target, float) - sm.predict(x)

    def errors(self):
        return {d: (round(float(s.error), 1), s.subset, s.alpha) for d, s in self.screens.items()}

    def screen_accuracy(self, X, D):
        """How often head pose alone picks the right screen (non-sticky)."""
        hits = [self.classifier.classify(x, sticky=False) == d for x, d in zip(X, D)]
        return float(np.mean(hits))


class HeadRefine:
    """Eyes for the coarse jump, head for the last bit.

    While your eyes stay in about the same area the pointer rests there, so eye-tracker
    noise doesn't shake it. Not quite on the spot? Keep looking at it and turn your head a
    little that way: the pointer follows your nose, and stays where you put it until you
    look somewhere else.

    Turning your head also moves the eye estimate, though you still look at the same thing.
    That part is taken out again (`leak`), or it would pull the pointer back."""

    EYE_PT = 50.0                       # pt per degree: the most a head turn alone can move the eye estimate
    SLOW, FAST = (3.0, 28.0), (12.0, 42.0)      # (degrees per second, pt per degree): slow is precise
    TOO_FAST = 17.0                     # degrees per second: nodding or looking away, not steering
    START, AGAIN = 0.7, 0.35            # degrees before it counts; less just after, for the finishing touch
    FAR = 400.0                         # pt it can be moved away from where the eyes seem to be
    ARRIVE_S, DRIFT_S = 0.9, 1.65       # the smoothed eye estimate needs a moment to get there
    KEEP_S, HELD_S = 1.2, 5.0           # where you put it, it stays

    def __init__(self, jump=170.0, gain=1.0):
        self.jump, self.gain, self.on = jump, gain, True
        self.steering = False
        self.reset()

    def reset(self):
        self.again = True               # start over with the next picture (called from another thread)

    def _land(self, g, t):
        self.base, self.off, self.leak = g.copy(), np.zeros(2), np.zeros(2)
        self.landed, self.far, self.budget = t, None, 0.0
        self.ready = self.steering = False      # the head often follows the eyes: wait until it rests
        self.stopped, self.speed = -1e9, 0.0

    def update(self, g, yaw, pitch, t, box=None):
        """g: the smoothed eye estimate. box: the screen it's on, (x, y, w, h)."""
        g, angle = np.asarray(g, float), np.degrees([-yaw, pitch])      # to your right, down
        if self.again or box != self.box or not 0 <= t - self.t < 0.7:
            self.again, self.smooth = False, OneEuro(1.5, 0.3)
            self.head = self.rest = self.smooth(angle, t)
            self.g, self.t, self.box, self.path = g, t, box, [(t, self.head)]
            self._land(g, t)
            return g
        dt = max(t - self.t, 1e-3)
        head = self.smooth(angle, t)
        step, dg = head - self.head, g - self.g
        self.head, self.g, self.t = head, g, t
        self.path.append((t, head))
        while t - self.path[0][0] > 0.3 and len(self.path) > 2:
            self.path.pop(0)
        self.speed += (1 - math.exp(-dt / 0.06)) * (float(np.hypot(*step)) / dt - self.speed)
        self._steer(head, step, float(np.hypot(*np.ptp([h for _, h in self.path], axis=0))), t, dt)

        self.budget *= math.exp(-dt / 0.5)
        n = float(np.hypot(*dg))
        if self.budget > 1 and n > 0:
            take = min(n, self.budget)
            self.leak = self.leak + dg * take / n
            self.budget -= take
        eye = g - self.leak
        if np.hypot(*(eye - self.base)) > self.jump:
            self.far = t if self.far is None else self.far
            if t - self.far >= 0.1:             # you looked somewhere else: go there
                self._land(g, t)
                return g
        else:
            self.far = None
            if t - self.stopped < self.KEEP_S:  # you put it there; the late part of the eye estimate isn't a look
                if np.hypot(*(eye - self.base)) < self.jump / 2:
                    self.leak = self.leak + (1 - math.exp(-dt / 0.3)) * (eye - self.base)
            elif not self.steering:
                slow = 0.1 if t - self.landed < self.ARRIVE_S else self.HELD_S if np.hypot(*self.off) > 15 else self.DRIFT_S
                self.base = self.base + (1 - math.exp(-dt / slow)) * (eye - self.base)
        n = float(np.hypot(*self.off))
        if n > self.FAR:
            self.off = self.off * self.FAR / n
        pos = self.base + self.off
        if box is not None:                     # pushed against the edge: come back at once
            pos = np.clip(pos, (box[0], box[1]), (box[0] + box[2] - 1, box[1] + box[3] - 1))
            self.off = pos - self.base
        return pos

    def _steer(self, head, step, moved, t, dt):
        """Steering is slow and goes one way. A nod or a shake is quick, or comes back: it
        doesn't count, and what it already did is undone."""
        if self.steering:
            self.way += float(np.hypot(*step))
        if not self.on or self.speed > self.TOO_FAST or (
                self.steering and self.way > 5 and self.way > 4 * np.hypot(*(head - self.start[2]))):
            if self.steering:
                self.off = self.start[0] if t - self.start[1] < 1.5 else self.off
                self.stopped = t
            self.ready = self.steering = False
        if not self.ready:
            self.rest = head
            self.ready = self.on and t - self.landed > 0.3 and t - self.path[0][0] > 0.2 and moved < 0.6
            return
        if not self.steering:
            if np.hypot(*(head - self.rest)) < (self.AGAIN if t - self.stopped < 2 else self.START):
                self.rest = self.rest + (1 - math.exp(-dt / 1.5)) * (head - self.rest)      # slow changes of posture
                return
            self.steering, self.way, self.start = True, 0.0, (self.off, t, self.rest)
        (v0, k0), (v1, k1) = self.SLOW, self.FAST
        self.off = self.off + self.gain * np.interp(self.speed, (v0, v1), (k0, k1)) * step
        self.budget += self.EYE_PT * float(np.hypot(*step))
        if moved < 0.2 and t - self.path[0][0] > 0.2:
            self.steering, self.rest, self.stopped = False, head, t


class HeadPointer:
    """Head-only pointer. Your head picks the screen; the pointer starts in its
    centre once your head settles; then small head turns move it, with an
    acceleration curve (tiny turns = precise, bigger turns = faster).

    Pushing past a screen edge slides the neutral angle with you (like a mouse
    hitting the edge), so drift corrects itself; recenter() puts it back in the
    middle using your current head angle as the new neutral."""

    def __init__(self, gain=1.0, expo=1.35, deadzone_deg=0.25, range_x_deg=8.0, range_y_deg=5.0,
                 sign_x=-1.0, sign_y=1.0):
        self.gain, self.expo, self.dz = gain, expo, deadzone_deg
        self.rx, self.ry = range_x_deg, range_y_deg
        self.sx, self.sy = sign_x, sign_y
        self.filter = OneEuro(min_cutoff=1.2, beta=0.4)   # on angles (degrees)
        self.neutral = None
        self.screen = None
        self.settling_since = None
        self.prev = None
        self.pos = None

    def recenter(self):
        self.neutral = None
        self.settling_since = None

    def _curve(self, deg, rng):
        """degrees from neutral -> fraction of half-screen (-1..1, can exceed)."""
        a = max(abs(deg) - self.dz, 0.0)
        frac = (a / rng) ** self.expo * self.gain
        return math.copysign(frac, deg)

    def update(self, yaw, pitch, d, t):
        ang = self.filter(np.degrees([yaw, pitch]), t)
        cx, cy = d["x"] + d["w"] / 2, d["y"] + d["h"] / 2
        if self.screen != d["id"]:
            self.screen, self.neutral, self.settling_since = d["id"], None, None
        speed = 0.0
        if self.prev is not None:
            dt = max(t - self.prev[1], 1e-3)
            speed = float(np.hypot(*(ang - self.prev[0]))) / dt   # deg/s
        self.prev = (ang, t)

        if self.neutral is None:
            # wait for the head to stop turning, then take this as "centre"
            if speed < 12:
                self.settling_since = self.settling_since or t
                if t - self.settling_since > 0.25:
                    self.neutral = ang.copy()
            else:
                self.settling_since = None
            self.pos = (cx, cy)
            return self.pos

        dv = ang - self.neutral
        x = cx + self.sx * self._curve(dv[0], self.rx) * d["w"] / 2
        y = cy + self.sy * self._curve(dv[1], self.ry) * d["h"] / 2
        # edge slip: if pushed past an edge, move neutral so the pointer sits on the edge
        lo_x, hi_x, lo_y, hi_y = d["x"] + 2, d["x"] + d["w"] - 3, d["y"] + 2, d["y"] + d["h"] - 3
        if not (lo_x <= x <= hi_x):
            x = min(max(x, lo_x), hi_x)
            self.neutral[0] = ang[0] - self._inverse(self.sx * (x - cx) / (d["w"] / 2), self.rx)
        if not (lo_y <= y <= hi_y):
            y = min(max(y, lo_y), hi_y)
            self.neutral[1] = ang[1] - self._inverse(self.sy * (y - cy) / (d["h"] / 2), self.ry)
        self.pos = (float(x), float(y))
        return self.pos

    def _inverse(self, frac, rng):
        a = (abs(frac) / self.gain) ** (1 / self.expo) * rng + self.dz
        return math.copysign(a, frac)
