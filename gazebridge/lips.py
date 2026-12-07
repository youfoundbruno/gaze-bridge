"""Are you the one talking? While you hold up the call sign, the camera notes how your mouth
moves, and only the sound from around those moments is kept. Other people talking before,
after or between your words is left out (not while you talk: that's one sound)."""
from __future__ import annotations

from collections import deque

import numpy as np

STILL = 0.012          # a closed mouth changes less than this, camera noise and all (half a millimetre)
MOVES = 0.035          # at most this much is asked for: some people hardly open their mouth
WINDOW = 0.45          # seconds: a syllable or two
BEFORE, AFTER = 0.35, 0.5  # the voice can start before the lips, and a headset's sound comes late
JOIN = 0.8             # a shorter pause stays in
TURNED = 0.6           # radians: the mouth can't be judged from the side


class Lips:
    def __init__(self):
        self.seen = deque(maxlen=20000)     # (time, opening, readable): five minutes

    def add(self, t, lm, yaw, aspect):
        """One picture. lm: the face's landmarks, or None when there's no face."""
        if lm is None:
            return self.seen.append((t, 0.0, False))
        d = lambda a, b: float(np.hypot((lm[a].x - lm[b].x) * aspect, lm[a].y - lm[b].y))
        # against the distance between the eyes' outer corners: a smile doesn't change that
        self.seen.append((t, 2 * d(13, 14) / (d(33, 263) + 1e-6), abs(yaw) < TURNED))

    def talking(self, start, end):
        """[(from, to)] when the mouth was moving, or None when it wasn't seen well enough to say."""
        s = [q for q in list(self.seen) if start - WINDOW <= q[0] <= end + WINDOW]
        good = [q for q in s if q[2]]
        span = end - start
        if span <= 0 or len(good) < max(8, 10 * span) or len(good) < 0.85 * len(s):
            return None
        t = np.array([q[0] for q in good])
        if max(np.diff(np.concatenate(([start], t[(t > start) & (t < end)], [end])))) > 0.5:
            return None                    # a hand in front of it, or looking away
        v = np.array([q[1] for q in good])
        v = np.convolve(np.pad(v, 1, mode="edge"), (0.25, 0.5, 0.25), "valid")      # the camera's own flicker
        near = [v[(t >= at - WINDOW / 2) & (t <= at + WINDOW / 2)] for at in t]
        moved = np.array([n.max() - n.min() if len(n) > 2 else 0.0 for n in near])
        enough = min(MOVES, max(STILL, 0.2 * float(np.percentile(moved, 95))))
        out = []
        for at, m in zip(t, moved):
            if m > enough:
                a, b = at - BEFORE, at + AFTER
                if out and a - out[-1][1] < JOIN:
                    out[-1][1] = b
                else:
                    out.append([a, b])
        return [(a, b) for a, b in out]


def only_yours(audio, rate, start, spans):
    """The sound from those moments, with a short silence where something was left out."""
    gap, parts = np.zeros(int(0.25 * rate), audio.dtype), []
    for a, b in spans:
        x = audio[max(0, int((a - start) * rate)):max(0, int((b - start) * rate))]
        if len(x):
            parts += [gap, x] if parts else [x]
    return np.concatenate(parts) if parts else audio[:0]
