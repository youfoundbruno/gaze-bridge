"""Native gaze visuals drawn with Core Animation: a soft glow that glides after your
gaze, a highlight that snaps onto the element you rest your eyes on, and a ripple
when something is captured or done.

All windows are transparent, click-through, on every Space, and excluded from
screenshots. Everything here must run on the main thread (call from Tk's loop).
"""
from __future__ import annotations

import math
import os
import time

import Quartz as Q
from AppKit import NSColor, NSWindow

ROLES_TOO_GENERIC = {"AXWindow", "AXScrollArea", "AXSplitGroup", "AXApplication", "AXWebArea",
                     "AXLayoutArea", "AXSharedScreen"}


def _cg(hex_color: str, alpha: float):
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha).CGColor()


class Spring:
    """Critically damped spring: the glow trails your gaze smoothly instead of jumping."""

    def __init__(self, stiffness=160.0):
        self.k = stiffness
        self.c = 2 * math.sqrt(stiffness)
        self.x = self.v = None

    def step(self, target, dt):
        if self.x is None:
            self.x, self.v = list(target), [0.0, 0.0]
            return self.x
        if math.hypot(target[0] - self.x[0], target[1] - self.x[1]) > 1500:   # jumped screens
            self.x, self.v = list(target), [0.0, 0.0]
            return self.x
        dt = min(dt, 0.05)
        for i in (0, 1):
            a = -self.k * (self.x[i] - target[i]) - self.c * self.v[i]
            self.v[i] += a * dt
            self.x[i] += self.v[i] * dt
        return self.x


class ScreenLayer:
    def __init__(self, d, main_h, color, glow_radius):
        self.d = d
        rect = ((d["x"], main_h - (d["y"] + d["h"])), (d["w"], d["h"]))   # Cocoa: bottom-left origin
        w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(rect, 0, 2, False)
        w.setTitle_("gaze-glow")
        w.setOpaque_(False)
        w.setBackgroundColor_(NSColor.clearColor())
        w.setIgnoresMouseEvents_(True)
        w.setHasShadow_(False)
        w.setLevel_(1000)
        w.setCollectionBehavior_(1 | 16 | 256)   # all Spaces, stationary, over full-screen apps
        from .ui_native import share
        share(w)                                 # not in recordings unless Demo Mode is on
        view = w.contentView()
        view.setWantsLayer_(True)
        # AppKit owns the view's own layer (and resets its flipping), so draw in a
        # container layer with a top-left origin, like Quartz global coordinates.
        root = Q.CALayer.layer()
        root.setFrame_(((0, 0), (d["w"], d["h"])))
        root.setGeometryFlipped_(True)
        view.layer().addSublayer_(root)
        self.window, self.root = w, root

        r = glow_radius
        g = Q.CAGradientLayer.layer()
        g.setType_(Q.kCAGradientLayerRadial)
        g.setColors_([_cg(color, 0.38), _cg(color, 0.15), _cg(color, 0.0)])
        g.setLocations_([0.0, 0.45, 1.0])
        g.setStartPoint_((0.5, 0.5))
        g.setEndPoint_((1.0, 1.0))
        g.setBounds_(((0, 0), (2 * r, 2 * r)))
        g.setOpacity_(0.0)
        root.addSublayer_(g)
        self.glow = g

        h = Q.CALayer.layer()
        h.setCornerRadius_(9)
        h.setBorderWidth_(2.5)
        h.setBorderColor_(_cg(color, 0.95))
        h.setBackgroundColor_(_cg(color, 0.07))
        h.setShadowColor_(_cg(color, 1.0))
        h.setShadowRadius_(14)
        h.setShadowOpacity_(0.85)
        h.setShadowOffset_((0, 0))
        h.setOpacity_(0.0)
        root.addSublayer_(h)
        self.highlight = h

        win = Q.CALayer.layer()               # outline of the window you're looking at
        win.setCornerRadius_(11)
        win.setBorderWidth_(1.5)
        win.setBorderColor_(_cg(color, 0.55))
        win.setShadowColor_(_cg(color, 1.0))
        win.setShadowRadius_(10)
        win.setShadowOpacity_(0.5)
        win.setShadowOffset_((0, 0))
        win.setOpacity_(0.0)
        root.insertSublayer_atIndex_(win, 0)
        self.win = win

        edge = Q.CALayer.layer()              # brief glow around the screen when you switch to it
        edge.setFrame_(((2, 2), (d["w"] - 4, d["h"] - 4)))
        edge.setBorderWidth_(5)
        edge.setBorderColor_(_cg(color, 0.8))
        edge.setCornerRadius_(10)
        edge.setOpacity_(0.0)
        root.insertSublayer_atIndex_(edge, 0)
        self.edge = edge
        w.orderFrontRegardless()

    def local(self, x, y):
        return x - self.d["x"], y - self.d["y"]


class GlowOverlay:
    def __init__(self, displays, color="#0a84ff", glow_radius=120, stiffness=160.0):
        main = next(d for d in displays if d["main"])
        self.main_h = main["h"]
        self.color = color
        self.screens = {d["id"]: ScreenLayer(d, self.main_h, color, glow_radius) for d in displays}
        self.spring = Spring(stiffness)
        self.t = time.time()
        self.snap = None            # (display_id, frame) currently highlighted
        self.snap_lost_at = None
        self.window = None          # (display_id, frame) of the window you're looking at
        self.window_info = None
        self.snap_info = None
        self.snap_since = 0.0
        self.min_hold = 2.0         # an element stays selected at least this long
        self.locked = None          # (x, y) while a voice command is being spoken
        self.last_screen = None
        self.visible = True
        self.follow = True          # False: no moving glow, only element/window/screen highlights

    # ---------------------------------------------------------------- per frame
    def lock(self, on: bool):
        """Freeze the current selection (and glow) while you speak a command."""
        self.locked = tuple(self.spring.x) if on and self.spring.x is not None else None

    def selection(self):
        """What is visibly selected right now: ('element', frame) / ('window', frame) / None."""
        if self.snap:
            return ("element", self.snap[1], self.snap_info)
        if self.window:
            return ("window", self.window[1], self.window_info)
        return None

    def update(self, gaze, screen_id, fixation, hidden=False, level="element", radius=None):
        now = time.time()
        dt, self.t = now - self.t, now
        if hidden or gaze is None:
            self._fade_all()
            self.spring.x = None
            return
        if self.locked is not None:          # speaking: hold everything still
            return
        self.level = level
        sx, sy = self.spring.step(gaze, dt)
        sl = self._screen_for(sx, sy, screen_id)
        if sl is None:
            return

        if level == "element":
            self._update_snap(gaze, fixation, now)
        elif self.snap and now - self.snap_since > self.min_hold:
            self.snap = None                 # not precise enough for single elements
        if level in ("element", "window"):
            self._update_window(fixation)
        elif self.window:
            self.window = None
        if not self.visible:                 # nothing to see, but a pinch or "click" still knows what you look at
            return self._hide_all()
        if self.last_screen is not None and sl.d["id"] != self.last_screen:
            self._flash_edge(sl)
        self.last_screen = sl.d["id"]

        Q.CATransaction.begin()
        Q.CATransaction.setDisableActions_(True)
        for s in self.screens.values():
            if s is sl:
                s.glow.setPosition_(s.local(sx, sy))
                if radius:   # bigger, softer glow when the gaze is less certain
                    r = min(max(radius * 0.9, 90), 320)
                    s.glow.setBounds_(((0, 0), (2 * r, 2 * r)))
        Q.CATransaction.commit()

        Q.CATransaction.begin()
        Q.CATransaction.setAnimationDuration_(0.22)
        for s in self.screens.values():
            on_this = s is sl
            snapped_here = self.snap is not None and self.snap[0] == s.d["id"]
            s.glow.setOpacity_(((0.35 if self.snap else 1.0) if on_this else 0.0) if self.follow else 0.0)
            s.highlight.setOpacity_(1.0 if snapped_here else 0.0)
            s.win.setOpacity_(1.0 if self.window and self.window[0] == s.d["id"] else 0.0)
            s.win.setBorderWidth_(3.0 if level == "window" else 1.5)
            # screen-level confidence only: keep a soft glow around that screen's edge
            s.edge.setOpacity_(0.45 if (on_this and level in ("screen", "none")) else 0.0)
        Q.CATransaction.commit()

    def _screen_for(self, x, y, screen_id):
        for s in self.screens.values():
            d = s.d
            if d["x"] <= x < d["x"] + d["w"] and d["y"] <= y < d["y"] + d["h"]:
                return s
        return self.screens.get(screen_id) or next(iter(self.screens.values()))

    def _fade_all(self):
        self._hide_all()
        self.snap = None
        self.window = None

    def _hide_all(self):
        Q.CATransaction.begin()
        Q.CATransaction.setAnimationDuration_(0.2)
        for s in self.screens.values():
            s.glow.setOpacity_(0.0)
            s.highlight.setOpacity_(0.0)
            s.win.setOpacity_(0.0)
            s.edge.setOpacity_(0.0)
        Q.CATransaction.commit()

    # ---------------------------------------------------------------- snapping
    @staticmethod
    def _good_frame(info):
        f = info.get("element_frame") if info else None
        if not f or info.get("role") in ROLES_TOO_GENERIC:
            return None
        x, y, w, h = f
        if w < 12 or h < 10 or w > 1100 or h > 520:
            return None
        return f

    def _update_snap(self, gaze, fixation, now):
        gx, gy = gaze
        # Release: gaze has left the element (with margin) for a moment.
        if self.snap:
            _, (x, y, w, h) = self.snap
            m = 55
            if x - m <= gx <= x + w + m and y - m <= gy <= y + h + m:
                self.snap_lost_at = None
            else:
                self.snap_lost_at = self.snap_lost_at or now
                if now - self.snap_lost_at > 0.22 and now - self.snap_since > self.min_hold:
                    self.snap, self.snap_lost_at = None, None
        # Acquire: a committed fixation whose element contains the gaze.
        if fixation is not None and fixation.committed and fixation.info:
            f = self._good_frame(fixation.info)
            if f:
                x, y, w, h = f
                m = 35
                if x - m <= gx <= x + w + m and y - m <= gy <= y + h + m:
                    did = self._screen_for(x + w / 2, y + h / 2, None).d["id"]
                    if self.snap and self.snap[1] != f and now - self.snap_since < self.min_hold:
                        return               # keep the current element for at least min_hold
                    if not self.snap or self.snap[1] != f:
                        self._move_highlight(did, f, animate=self.snap is not None and self.snap[0] == did)
                        self.snap_since = now
                    self.snap = (did, f)
                    self.snap_info = fixation.info
                    self.snap_lost_at = None

    def _move_highlight(self, did, f, animate):
        s = self.screens[did]
        x, y, w, h = f
        lx, ly = s.local(x, y)
        pad = 5
        Q.CATransaction.begin()
        if animate:   # glide from the previous element to the new one
            Q.CATransaction.setAnimationDuration_(0.18)
            Q.CATransaction.setAnimationTimingFunction_(
                Q.CAMediaTimingFunction.functionWithName_(Q.kCAMediaTimingFunctionEaseOut))
        else:
            Q.CATransaction.setDisableActions_(True)
        s.highlight.setFrame_(((lx - pad, ly - pad), (w + 2 * pad, h + 2 * pad)))
        Q.CATransaction.commit()

    def _update_window(self, fixation):
        if fixation is None or not fixation.committed or not fixation.info:
            return
        f = fixation.info.get("window_frame")
        if not f or f[2] < 80 or f[3] < 60:
            return
        if self.window and self.window[1] == f:
            return
        did = self._screen_for(f[0] + f[2] / 2, f[1] + f[3] / 2, None).d["id"]
        s = self.screens[did]
        lx, ly = s.local(f[0], f[1])
        moving_on_same = self.window is not None and self.window[0] == did
        Q.CATransaction.begin()
        if moving_on_same:
            Q.CATransaction.setAnimationDuration_(0.28)
            Q.CATransaction.setAnimationTimingFunction_(
                Q.CAMediaTimingFunction.functionWithName_(Q.kCAMediaTimingFunctionEaseOut))
        else:
            Q.CATransaction.setDisableActions_(True)
        s.win.setFrame_(((lx - 3, ly - 3), (f[2] + 6, f[3] + 6)))
        Q.CATransaction.commit()
        self.window = (did, f)
        self.window_info = fixation.info

    def _flash_edge(self, s):
        fade = Q.CABasicAnimation.animationWithKeyPath_("opacity")
        fade.setFromValue_(0.9)
        fade.setToValue_(0.0)
        fade.setDuration_(0.8)
        fade.setTimingFunction_(Q.CAMediaTimingFunction.functionWithName_(Q.kCAMediaTimingFunctionEaseOut))
        s.edge.addAnimation_forKey_(fade, "flash")

    # ---------------------------------------------------------------- effects
    def ripple(self, x, y, color=None):
        s = self._screen_for(x, y, None)
        lx, ly = s.local(x, y)
        r = 60
        ring = Q.CALayer.layer()
        ring.setBounds_(((0, 0), (2 * r, 2 * r)))
        ring.setPosition_((lx, ly))
        ring.setCornerRadius_(r)
        ring.setBorderWidth_(3)
        ring.setBorderColor_(_cg(color or self.color, 0.9))
        ring.setOpacity_(0.0)
        s.root.addSublayer_(ring)

        scale = Q.CABasicAnimation.animationWithKeyPath_("transform.scale")
        scale.setFromValue_(0.2)
        scale.setToValue_(2.2)
        fade = Q.CABasicAnimation.animationWithKeyPath_("opacity")
        fade.setFromValue_(0.9)
        fade.setToValue_(0.0)
        group = Q.CAAnimationGroup.animation()
        group.setAnimations_([scale, fade])
        group.setDuration_(0.65)
        group.setTimingFunction_(Q.CAMediaTimingFunction.functionWithName_(Q.kCAMediaTimingFunctionEaseOut))
        Q.CATransaction.begin()
        Q.CATransaction.setCompletionBlock_(lambda: ring.removeFromSuperlayer())
        ring.addAnimation_forKey_(group, "ripple")
        Q.CATransaction.commit()

    def hold_ring(self, pt, seconds=1.0):
        """A ring that fills while a wand pinch is held: full = it became a drag.
        pt None removes it (released early: it was a click)."""
        old = getattr(self, "_hold", None)
        if old is not None:
            old.removeFromSuperlayer()
            self._hold = None
        if pt is None:
            return
        s = self._screen_for(pt[0], pt[1], None)
        lx, ly = s.local(*pt)
        r = 22
        ring = Q.CAShapeLayer.layer()
        path = Q.CGPathCreateMutable()
        Q.CGPathAddEllipseInRect(path, None, ((-r, -r), (2 * r, 2 * r)))
        ring.setPath_(path)
        ring.setPosition_((lx, ly))
        ring.setFillColor_(None)
        ring.setStrokeColor_(_cg("#bf5af2", 0.95))
        ring.setLineWidth_(4)
        ring.setLineCap_(Q.kCALineCapRound)
        ring.setTransform_(Q.CATransform3DMakeRotation(-math.pi / 2, 0, 0, 1))
        ring.setStrokeEnd_(1.0)
        s.root.addSublayer_(ring)
        grow = Q.CABasicAnimation.animationWithKeyPath_("strokeEnd")
        grow.setFromValue_(0.0)
        grow.setToValue_(1.0)
        grow.setDuration_(seconds)
        ring.addAnimation_forKey_(grow, "fill")
        fade = Q.CABasicAnimation.animationWithKeyPath_("opacity")
        fade.setFromValue_(1.0)
        fade.setToValue_(0.0)
        fade.setBeginTime_(Q.CACurrentMediaTime() + seconds)
        fade.setDuration_(0.4)
        fade.setFillMode_(Q.kCAFillModeForwards)
        fade.setRemovedOnCompletion_(False)
        ring.addAnimation_forKey_(fade, "fade")
        self._hold = ring

    def toggle(self):
        self.visible = not self.visible

    def close(self):
        for s in self.screens.values():
            s.window.orderOut_(None)
