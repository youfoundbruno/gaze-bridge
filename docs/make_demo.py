"""Render the illustrated demos in the README (docs/demo-gaze, -wand, -voice and -form.gif).

They are drawn, not screen-recorded, in Gaze Bridge's own visual language: the blue gaze
glow, element highlight, glass pills, the hand guide, the wand pointer and its hold ring.
For a real recording, turn on "Demo Mode (Show in Recordings)" in the menu bar app.

    .venv/bin/python docs/make_demo.py            # all of them
    .venv/bin/python docs/make_demo.py form       # just one
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).parent
W, H = 880, 520
SS = 2                       # supersampling
FPS = 15
BLUE = (10, 132, 255)
PURPLE = (191, 90, 242)
GREEN = (48, 209, 88)
RED = (255, 55, 95)


def font(size, bold=False):
    for p in ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            f = ImageFont.truetype(p, size * SS)
            if bold:
                try:
                    f.set_variation_by_name("Semibold")
                except Exception:
                    pass
            return f
        except Exception:
            continue
    return ImageFont.load_default()


F = {k: font(*v) for k, v in dict(t=(13,), tb=(13, True), s=(11,), sb=(11, True), h=(15, True),
                                     big=(20, True), cap=(14,), capb=(14, True)).items()}


def S(*v):
    return [x * SS for x in v]


def ease(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def lerp(a, b, t):
    return a + (b - a) * t


def path_at(keys, t):
    """keys: [(time, x, y)], smooth position at time t."""
    for (t0, x0, y0), (t1, x1, y1) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            k = ease((t - t0) / max(t1 - t0, 1e-6))
            return lerp(x0, x1, k), lerp(y0, y1, k)
    return keys[-1][1:] if t > keys[-1][0] else keys[0][1:]


# ------------------------------------------------------------------ building blocks
def wallpaper():
    img = Image.new("RGB", S(W, H))
    px = img.load()
    for y in range(0, H * SS, 2):
        for x in range(0, W * SS, 2):
            u, v = x / (W * SS), y / (H * SS)
            r = int(lerp(38, 120, u * 0.6 + v * 0.2))
            g = int(lerp(60, 70, v))
            b = int(lerp(140, 190, 1 - v * 0.5))
            c = (r, g, b)
            px[x, y] = c
            if x + 1 < W * SS:
                px[x + 1, y] = c
            if y + 1 < H * SS:
                px[x, y + 1] = c
                if x + 1 < W * SS:
                    px[x + 1, y + 1] = c
    return img.filter(ImageFilter.GaussianBlur(6))


def shadow_box(base, box, radius, blur=18, alpha=90, dy=8):
    sh = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(sh)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(S(x0, y0 + dy, x1, y1 + dy), radius * SS, fill=(0, 0, 0, alpha))
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur * SS / 2)))


def menubar(d, w=W, x0=0, title="Notes"):
    d.rectangle(S(x0, 0, x0 + w, 24), fill=(28, 28, 34, 235))
    d.text(S(x0 + 14, 5), "", font=F["tb"], fill="white")
    d.text(S(x0 + 34, 5), title, font=F["tb"], fill="white")
    for i, m in enumerate(("File", "Edit", "View", "Window")):
        d.text(S(x0 + 90 + i * 48, 5), m, font=F["t"], fill=(230, 230, 235))
    # Gaze Bridge eye in the menu bar
    ex, ey = x0 + w - 70, 12
    d.ellipse(S(ex - 8, ey - 5, ex + 8, ey + 5), outline="white", width=SS * 2)
    d.ellipse(S(ex - 2.5, ey - 2.5, ex + 2.5, ey + 2.5), fill="white")
    d.text(S(x0 + w - 48, 5), "9:41", font=F["t"], fill="white")


def glass_pill(base, cx, y, title, sub=None, tint=BLUE, icon="wave", t=0.0, alpha=1.0):
    if alpha <= 0.01:
        return
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    tw = d.textlength(title, font=F["h"]) / SS
    sw = d.textlength(sub, font=F["s"]) / SS if sub else 0
    w = max(tw, sw) + 78
    h = 50 if sub else 38
    box = (cx - w / 2, y, cx + w / 2, y + h)
    shadow_box(layer, box, h / 2, blur=14, alpha=int(80 * alpha))
    d.rounded_rectangle(S(*box), int(h / 2 * SS), fill=(250, 250, 252, int(225 * alpha)),
                        outline=(255, 255, 255, int(255 * alpha)), width=SS)
    ix, iy = box[0] + 26, y + h / 2
    d.ellipse(S(ix - 14, iy - 14, ix + 14, iy + 14), fill=tint + (int(255 * alpha),))
    if icon == "wave":
        for i in range(5):
            a = 3 + 5 * abs(math.sin(t * 9 + i * 1.3))
            d.rounded_rectangle(S(ix - 8 + i * 4, iy - a, ix - 6 + i * 4, iy + a), SS, fill=(255, 255, 255, int(255 * alpha)))
    elif icon == "check":
        d.line(S(ix - 6, iy, ix - 2, iy + 5, ix + 7, iy - 5), fill=(255, 255, 255, int(255 * alpha)), width=3 * SS, joint="curve")
    elif icon == "next":
        d.line(S(ix - 5, iy - 7, ix - 5, iy + 2, ix + 6, iy + 2), fill=(255, 255, 255, int(255 * alpha)), width=int(2.5 * SS), joint="curve")
        d.line(S(ix + 2, iy - 3, ix + 7, iy + 2, ix + 2, iy + 7), fill=(255, 255, 255, int(255 * alpha)), width=int(2.5 * SS), joint="curve")
    elif icon == "hand":
        d.text(S(ix - 7, iy - 9), "☝", font=F["h"], fill=(255, 255, 255, int(255 * alpha)))
    d.text(S(box[0] + 50, y + (8 if sub else 10)), title, font=F["h"], fill=(20, 20, 25, int(255 * alpha)))
    if sub:
        d.text(S(box[0] + 50, y + 28), sub, font=F["s"], fill=(90, 90, 100, int(255 * alpha)))
    base.alpha_composite(layer)


def gaze_glow(base, x, y, strength=1.0, color=BLUE, r=70):
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse(S(x - r, y - r, x + r, y + r), fill=color + (int(120 * strength),))
    base.alpha_composite(layer.filter(ImageFilter.GaussianBlur(r * SS * 0.45)))


def highlight(base, box, color=BLUE, alpha=1.0, radius=8):
    if alpha <= 0.01:
        return
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(S(x0 - 4, y0 - 4, x1 + 4, y1 + 4), radius * SS, outline=color + (int(110 * alpha),), width=6 * SS)
    glow = layer.filter(ImageFilter.GaussianBlur(5 * SS))
    d2 = ImageDraw.Draw(glow)
    d2.rounded_rectangle(S(x0 - 3, y0 - 3, x1 + 3, y1 + 3), radius * SS, outline=color + (int(255 * alpha),), width=2 * SS)
    base.alpha_composite(glow)


def ripple(base, x, y, k, color):
    if not 0 <= k <= 1:
        return
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    r = 10 + 46 * k
    d.ellipse(S(x - r, y - r, x + r, y + r), outline=color + (int(255 * (1 - k)),), width=int(4 * SS * (1 - k) + SS))
    base.alpha_composite(layer)


def hold_ring(base, x, y, k):
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    r = 22
    d.ellipse(S(x - r, y - r, x + r, y + r), outline=(255, 255, 255, 90), width=4 * SS)
    d.arc(S(x - r, y - r, x + r, y + r), -90, -90 + 360 * k, fill=PURPLE + (245,), width=4 * SS)
    base.alpha_composite(layer)


def pointer(base, x, y, color=PURPLE, pressed=False):
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    r = 9 if pressed else 11
    d.ellipse(S(x - r - 6, y - r - 6, x + r + 6, y + r + 6), fill=color + (70,))
    layer = layer.filter(ImageFilter.GaussianBlur(4 * SS))
    d = ImageDraw.Draw(layer)
    d.ellipse(S(x - r, y - r, x + r, y + r), fill=color + (235,), outline=(255, 255, 255, 255), width=2 * SS)
    base.alpha_composite(layer)


def caption(base, text, sub=None):
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle(S(0, H - 46, W, H), fill=(12, 12, 16, 215))
    d.text(S(20, H - 37), text, font=F["capb"], fill="white")
    if sub:
        d.text(S(20 + d.textlength(text, font=F["capb"]) / SS + 12, H - 37), sub, font=F["cap"], fill=(185, 185, 195))
    base.alpha_composite(layer)


def finish(img):
    return img.convert("RGB").resize((W, H), Image.LANCZOS)


def save(frames, name):
    pal = [f.quantize(colors=255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE) for f in frames]
    pal[0].save(OUT / name, save_all=True, append_images=pal[1:], duration=int(1000 / FPS), loop=0, optimize=True)
    print(OUT / name, f"{(OUT / name).stat().st_size / 1e6:.1f} MB", len(frames), "frames")


# ------------------------------------------------------------------ demo 1: look and talk
def notes_window(img, rows_hl=None):
    d = ImageDraw.Draw(img)
    win = (70, 52, 810, 450)
    shadow_box(img, win, 12, blur=26, alpha=120, dy=14)
    d.rounded_rectangle(S(*win), 12 * SS, fill=(248, 248, 250, 255))
    d.rounded_rectangle(S(win[0], win[1], win[0] + 210, win[3]), 12 * SS, fill=(232, 232, 238, 255))
    d.rectangle(S(win[0] + 200, win[1], win[0] + 210, win[3]), fill=(232, 232, 238, 255))
    for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        d.ellipse(S(win[0] + 16 + i * 20, win[1] + 16, win[0] + 28 + i * 20, win[1] + 28), fill=c)
    items = ["Weekend trip", "Groceries", "Gaze Bridge ideas", "Reading list", "Gift ideas"]
    for i, t in enumerate(items):
        y = win[1] + 54 + i * 36
        if i == 2:
            d.rounded_rectangle(S(win[0] + 10, y - 6, win[0] + 200, y + 24), 7 * SS, fill=(210, 214, 226))
        d.text(S(win[0] + 22, y), t, font=F["tb"] if i == 2 else F["t"], fill=(30, 30, 36))
    x = win[0] + 236
    d.text(S(x, win[1] + 50), "Gaze Bridge ideas", font=F["big"], fill=(20, 20, 26))
    lines = ["• Look at a button, say “click this”", "• Hold ⌘ and ask Claude about what you see",
             "• Point with a finger to drive the pointer", "• Pinch a field and say what goes in"]
    for i, t in enumerate(lines):
        d.text(S(x, win[1] + 92 + i * 26), t, font=F["t"], fill=(55, 55, 62))
    # toolbar buttons
    btns = {"Share": (x + 300, win[1] + 14, x + 362, win[1] + 38), "Delete": (x + 372, win[1] + 14, x + 436, win[1] + 38),
            "Pin": (x + 446, win[1] + 14, x + 492, win[1] + 38)}
    for name, b in btns.items():
        d.rounded_rectangle(S(*b), 6 * SS, fill=(236, 236, 241), outline=(214, 214, 222), width=SS)
        d.text(S(b[0] + 12, b[1] + 5), name, font=F["t"], fill=(40, 40, 48))
    return win, btns


def demo_gaze():
    bg = wallpaper().convert("RGBA")
    base = bg.copy()
    win, btns = notes_window(base)
    menubar(ImageDraw.Draw(base))
    pin = btns["Pin"]
    pc = ((pin[0] + pin[2]) / 2, (pin[1] + pin[3]) / 2)
    keys = [(0, 520, 300), (1.2, 380, 210), (2.2, 640, 160), (3.0, pc[0] - 10, pc[1] + 12), (3.6, pc[0], pc[1] + 2),
            (8.6, pc[0] + 2, pc[1] + 3)]
    frames = []
    T = 9.6
    for i in range(int(T * FPS)):
        t = i / FPS
        img = base.copy()
        x, y = path_at(keys, t)
        x += 3 * math.sin(t * 7)
        y += 2 * math.cos(t * 5)
        # precision grows as the eyes settle
        level = "Screen" if t < 1.2 else "Window" if t < 3.4 else "Element"
        if level == "Window":
            highlight(img, win, BLUE, alpha=min(1, (t - 1.2) * 3) * 0.6, radius=14)
        if level == "Element":
            highlight(img, pin, BLUE, alpha=min(1, (t - 3.4) * 4))
        gaze_glow(img, x, y, strength=0.9)
        # push to talk
        if 4.3 <= t < 6.6:
            glass_pill(img, W / 2, 38, "Listening", "Release ⌘ when you're done" if t < 4.9 else "“click this”",
                       BLUE, "wave", t, alpha=min(1, (t - 4.3) * 5))
        if 6.6 <= t:
            ripple(img, *pc, (t - 6.6) / 0.6, GREEN)
            glass_pill(img, W / 2, 38, "Done", "pressed “Pin”", GREEN, "check", alpha=min(1, (t - 6.6) * 5) * min(1, (9.4 - t) * 3))
        if t < 3.4:
            caption(img, "Your eyes move a soft glow,", "it gets more precise as you settle: screen → window → element")
        elif t < 6.6:
            caption(img, "Hold ⌘ and talk", "give a command, or ask your AI about what you see")
        else:
            caption(img, "“click this” → done", "the element under your gaze is pressed for you")
        lab = Image.new("RGBA", img.size, (0, 0, 0, 0))
        dl = ImageDraw.Draw(lab)
        dl.rounded_rectangle(S(W - 168, 34, W - 18, 58), 12 * SS, fill=(20, 20, 26, 170))
        dl.text(S(W - 156, 39), f"Precision: {level}", font=F["sb"], fill="white")
        img.alpha_composite(lab)
        frames.append(finish(img))
    save(frames, "demo-gaze.gif")


# ------------------------------------------------------------------ demo 2: the wand
def screens_bg():
    img = wallpaper().convert("RGBA")
    d = ImageDraw.Draw(img)
    d.rectangle(S(0, 0, W, H), fill=(22, 22, 28, 255))
    a = (24, 40, 430, 300)          # MacBook screen
    b = (452, 22, 858, 318)         # external display
    for box, title in ((a, "Finder"), (b, "Keynote")):
        sub = wallpaper().crop(S(*box)).convert("RGBA")
        img.alpha_composite(sub, (box[0] * SS, box[1] * SS))
        dd = ImageDraw.Draw(img)
        dd.rounded_rectangle(S(*box), 6 * SS, outline=(80, 80, 92), width=3 * SS)
        dd.rectangle(S(box[0] + 2, box[1] + 2, box[2] - 2, box[1] + 16), fill=(28, 28, 34))
        dd.text(S(box[0] + 10, box[1] + 3), title, font=F["s"], fill="white")
    d = ImageDraw.Draw(img)
    # Finder window with a file on screen A
    fw = (50, 80, 300, 250)
    d.rounded_rectangle(S(*fw), 8 * SS, fill=(246, 246, 249))
    d.text(S(fw[0] + 12, fw[1] + 8), "Downloads", font=F["tb"], fill=(30, 30, 36))
    # Keynote window on screen B with a drop area
    kw = (480, 60, 830, 290)
    d.rounded_rectangle(S(*kw), 8 * SS, fill=(250, 250, 252))
    d.text(S(kw[0] + 12, kw[1] + 8), "Pitch.key", font=F["tb"], fill=(30, 30, 36))
    d.rounded_rectangle(S(kw[0] + 30, kw[1] + 40, kw[2] - 30, kw[3] - 20), 6 * SS, outline=(200, 200, 210), width=SS)
    d.text(S(kw[0] + 120, kw[1] + 115), "Drop an image here", font=F["t"], fill=(150, 150, 160))
    # Desk + hand area under the screens
    d.rectangle(S(0, 330, W, H - 46), fill=(34, 30, 28))
    return img, a, b, fw, kw


def file_icon(img, x, y, alpha=1.0, lifted=False):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if lifted:
        shadow_box(layer, (x - 20, y - 24, x + 20, y + 20), 6, blur=10, alpha=100, dy=6)
    d.rounded_rectangle(S(x - 18, y - 22, x + 18, y + 18), 4 * SS, fill=(255, 255, 255, int(255 * alpha)), outline=(190, 190, 200, int(255 * alpha)), width=SS)
    d.rectangle(S(x - 13, y - 16, x + 13, y + 6), fill=(98, 160, 255, int(255 * alpha)))
    d.polygon(S(x - 13, y + 6, x - 3, y - 6, x + 5, y + 2, x + 9, y - 2, x + 13, y + 6), fill=(60, 200, 120, int(255 * alpha)))
    d.text(S(x - 22, y + 22), "photo.jpg", font=F["s"], fill=(40, 40, 48, int(255 * alpha)))
    img.alpha_composite(layer)


_SYM = {}


def symbol(name, px, rgb):
    """An SF Symbol rendered to a PIL image (the same hand glyphs the app's menus use)."""
    key = (name, px, rgb)
    if key not in _SYM:
        import io
        from AppKit import (NSBitmapImageRep, NSColor, NSCompositingOperationSourceAtop, NSGraphicsContext,
                            NSImage, NSImageSymbolConfiguration, NSMakeRect, NSPNGFileType, NSRectFillUsingOperation)
        cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(px, 0.0)
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None).imageWithSymbolConfiguration_(cfg)
        w, h = img.size()
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, int(w), int(h), 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
        img.drawInRect_(NSMakeRect(0, 0, w, h))
        NSColor.colorWithSRGBRed_green_blue_alpha_(*(c / 255 for c in rgb), 1).set()
        NSRectFillUsingOperation(NSMakeRect(0, 0, w, h), NSCompositingOperationSourceAtop)
        NSGraphicsContext.restoreGraphicsState()
        _SYM[key] = Image.open(io.BytesIO(bytes(rep.representationUsingType_properties_(NSPNGFileType, None)))).convert("RGBA")
    return _SYM[key]


def hand(img, x, y, pose):
    """Your hand: pointing (wand), pinching or thumbs up."""
    name = {"pinch": "hand.pinch.fill", "thumb": "hand.thumbsup.fill", "point": "hand.point.up.left.fill"}.get(pose, "hand.raised.fill")
    g = symbol(name, 64 * SS, (240, 196, 160))
    halo = symbol(name, 64 * SS, (120, 80, 60))
    gx, gy = int(x * SS - g.width / 2), int(y * SS - g.height / 2)
    img.alpha_composite(halo.filter(ImageFilter.GaussianBlur(3 * SS)), (gx, gy + 2 * SS))
    img.alpha_composite(g, (gx, gy))


def coach(img, ux, uy, pose_text):
    """The hand guide card: what the camera sees, the active region and the pose."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    box = (600, 346, 858, 418)
    shadow_box(layer, box, 16, blur=12, alpha=90)
    d.rounded_rectangle(S(*box), 16 * SS, fill=(250, 250, 252, 232), outline=(255, 255, 255, 255), width=SS)
    m = (box[0] + 10, box[1] + 10, box[0] + 92, box[1] + 62)
    d.rounded_rectangle(S(*m), 7 * SS, fill=(40, 40, 48, 255))
    rx0, ry0 = m[0] + 0.12 * 82, m[1] + 0.12 * 52
    rx1, ry1 = m[0] + 0.88 * 82, m[1] + 0.78 * 52
    d.rounded_rectangle(S(rx0, ry0, rx1, ry1), 3 * SS, outline=(255, 255, 255, 120), width=SS)
    hx, hy = lerp(rx0, rx1, ux), lerp(ry0, ry1, uy)
    d.rounded_rectangle(S(hx - 11, hy - 13, hx + 11, hy + 13), 3 * SS, outline=GREEN + (255,), width=2 * SS)
    d.ellipse(S(hx - 4, hy - 4, hx + 4, hy + 4), fill=PURPLE + (255,))
    d.text(S(box[0] + 104, box[1] + 14), pose_text[0], font=F["tb"], fill=(20, 20, 26, 255))
    d.text(S(box[0] + 104, box[1] + 36), pose_text[1], font=F["s"], fill=(100, 100, 110, 255))
    img.alpha_composite(layer)


def demo_wand():
    base, A, B, fw, kw = screens_bg()
    file_at = (110, 150)
    drop_at = (655, 180)
    # wand pointer across the union of both screens: (time, x, y)
    keys = [(0.0, 230, 200), (1.6, 230, 200), (2.6, 180, 170), (3.4, file_at[0], file_at[1]),
            (6.0, file_at[0], file_at[1]), (8.2, drop_at[0], drop_at[1]), (9.4, drop_at[0], drop_at[1]),
            (10.4, 760, 85), (12.6, 760, 85)]
    frames = []
    T = 13.0
    for i in range(int(T * FPS)):
        t = i / FPS
        img = base.copy()
        px, py = path_at(keys, t)
        wand = t >= 1.0
        holding = 4.0 <= t < 5.0
        dragging = 5.0 <= t < 8.6
        clicking = 10.9 <= t < 11.2
        # the file
        if t < 5.0:
            file_icon(img, *file_at)
        elif dragging:
            file_icon(img, px + 2, py + 4, lifted=True)
        else:
            ImageDraw.Draw(img).rectangle(S(kw[0] + 40, kw[1] + 100, kw[2] - 40, kw[1] + 140), fill=(250, 250, 252))
            file_icon(img, *drop_at)
            if t < 9.4:
                ripple(img, *drop_at, (t - 8.6) / 0.6, PURPLE)
        if wand:
            if holding:
                hold_ring(img, px, py, (t - 4.0) / 1.0)
            pointer(img, px, py, pressed=holding or dragging or clicking)
        if 10.9 <= t:
            ripple(img, 760, 85, (t - 10.9) / 0.6, GREEN)
        # hand on the desk, mirrored to the pointer position
        u = (px - 24) / (858 - 24)
        v = (py - 22) / (318 - 22)
        pinch = holding or dragging or clicking
        hand(img, 140 + u * 360, 402 + v * 8, "pinch" if pinch else "point" if t >= 0.4 else "open")
        if t < 1.0:
            pose = ("Point with your index", "hold it to start the wand")
        elif holding:
            pose = ("Pinch and hold…", "1 s to drag")
        elif dragging:
            pose = ("Dragging", "release to drop")
        elif clicking:
            pose = ("Click", "a quick pinch")
        else:
            pose = ("Wand", "pinch = click · hold = drag")
        coach(img, 1 - (1 - u) * 0.9 - 0.05, 0.25 + v * 0.5, pose)
        if t < 1.0:
            glass_pill(img, W / 2, 330, "Point to start the wand", None, PURPLE, "hand", alpha=min(1, t * 4))
        if t < 3.4:
            caption(img, "Point with one finger:", "the wand pointer follows your hand across every screen")
        elif t < 8.6:
            caption(img, "Pinch and hold 1 s, move, release:", "drag a file from one display to the other")
        else:
            caption(img, "A quick pinch (under 1 s) is a click", "· open palm pauses · V sign scrolls · thumbs up = Return")
        frames.append(finish(img))
    save(frames, "demo-wand.gif")


# ------------------------------------------------------------------ demo 3: fill in a form
FORM = (60, 48, 540, 440)
FIELDS = [("Name", "“Ana Silva”", "Ana Silva", "Release the pinch to write it here"),
          ("Email", "“ana at example dot com”", "ana@example.com", "Release the pinch to write it here"),
          ("Day", "“next Friday”", "Fri 18 Dec 2026", "Say a day, like “next Friday”")]


def field_box(i):
    y = FORM[1] + 92 + i * 76
    return FORM[0] + 32, y, FORM[2] - 32, y + 38


def form_window(img, values, sent):
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(S(*FORM), 12 * SS, fill=(248, 248, 250, 255))
    for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
        d.ellipse(S(FORM[0] + 16 + i * 20, FORM[1] + 14, FORM[0] + 28 + i * 20, FORM[1] + 26), fill=c)
    d.text(S(FORM[0] + 32, FORM[1] + 38), "Book a table", font=F["big"], fill=(20, 20, 26))
    for i, (name, *_) in enumerate(FIELDS):
        x0, y0, x1, y1 = field_box(i)
        d.text(S(x0, y0 - 19), name, font=F["sb"], fill=(110, 110, 120))
        d.rounded_rectangle(S(x0, y0, x1, y1), 8 * SS, fill="white", outline=(208, 208, 216), width=SS)
        d.text(S(x0 + 12, y0 + 9), values[i], font=F["h"], fill=(20, 20, 26))
    x0, y0 = FORM[0] + 32, FORM[3] - 72
    d.rounded_rectangle(S(x0, y0, x0 + 92, y0 + 34), 17 * SS, fill=GREEN if sent else BLUE)
    d.text(S(x0 + 46, y0 + 17), "Sent" if sent else "Send", font=F["h"], fill="white", anchor="mm")


def speech(img, cx, y, text, alpha, tail=True):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w = d.textlength(text, font=F["big"]) / SS + 36
    a = int(255 * alpha)
    d.rounded_rectangle(S(cx - w / 2, y, cx + w / 2, y + 44), 22 * SS, fill=(20, 20, 26, a))
    if tail:
        d.polygon(S(cx - 8, y + 43, cx + 8, y + 43, cx, y + 54), fill=(20, 20, 26, a))
    d.text(S(cx, y + 22), text, font=F["big"], fill=(255, 255, 255, a), anchor="mm")
    img.alpha_composite(layer)


def demo_form():
    base = wallpaper().convert("RGBA")
    menubar(ImageDraw.Draw(base), title="Safari")
    shadow_box(base, FORM, 12, blur=26, alpha=120, dy=14)
    HOLD, TALK, WRITE, THUMB, NEXT = 0.8, 1.8, 3.4, 4.1, 5.2       # seconds into each field
    side, frames = 706, []
    for f in range(int((3 * NEXT + 1.6) * FPS)):
        t = f / FPS
        n = min(2, int(t / NEXT))
        k = t - n * NEXT
        (x0, y0, x1, y1), (name, said, value, hint) = field_box(n), FIELDS[n]
        img = base.copy()
        values = [v[2] if i < n else "" for i, v in enumerate(FIELDS)]
        if k >= WRITE:
            values[n] = value
        thumb = k >= THUMB
        sent = thumb and n == 2
        form_window(img, values, sent and k > THUMB + 0.3)
        px, py = x1 - 60, (y0 + y1) / 2
        if not thumb:
            a = field_box(n - 1) if n else (0, 330, x1, 350)
            go = ease(k / 0.6)
            ptr = lerp(a[2] - 60, px, go), lerp((a[1] + a[3]) / 2, py, go)
        if TALK <= k < WRITE:
            highlight(img, (x0, y0, x1, y1), RED, alpha=min(1, (k - TALK) * 5), radius=10)
            glass_pill(img, side, y0 - 6, "Listening", hint, RED, "wave", t, alpha=min(1, (k - TALK) * 5))
            speech(img, side, 290, said, min(1, max(0, (k - TALK - 0.3) * 5)))
        elif WRITE <= k < THUMB:
            highlight(img, (x0, y0, x1, y1), GREEN, alpha=1 - (k - WRITE) / (THUMB - WRITE), radius=10)
        elif thumb:
            a = min(1, (k - THUMB - 0.2) * 5) if k > THUMB + 0.2 else 0
            if sent:
                glass_pill(img, side, field_box(2)[1] - 6, "Done", "Send", GREEN, "check", alpha=a)
            else:
                b = field_box(n + 1)
                highlight(img, b, GREEN, alpha=a, radius=10)
                glass_pill(img, side, b[1] - 6, "Next field", FIELDS[n + 1][0], GREEN, "next", alpha=a)
        if not thumb:
            if HOLD <= k < TALK:
                hold_ring(img, *ptr, (k - HOLD) / (TALK - HOLD))
            pointer(img, *ptr, pressed=HOLD <= k < WRITE)
        hand(img, side, 396, "thumb" if thumb else "pinch" if HOLD <= k < WRITE else "point")
        if sent:
            caption(img, "Thumbs up on the last field", "sends the form")
        elif thumb:
            caption(img, "Thumbs up", "goes to the next field")
        elif k >= WRITE:
            caption(img, "Let go", "and it's filled in")
        elif k >= TALK:
            caption(img, "Say it", "while you keep the pinch")
        else:
            caption(img, "Pinch a field and hold still", "for a second")
        frames.append(finish(img))
    save(frames, "demo-form.gif")


# ------------------------------------------------------------------ demo 4: voice only, no camera
CHAT, CHART = (40, 96, 425, 336), (455, 96, 840, 336)


def voice_windows(img, text, caret):
    d = ImageDraw.Draw(img)
    for win, title in ((CHAT, "Mail"), (CHART, "Sales")):
        d.rounded_rectangle(S(*win), 12 * SS, fill=(248, 248, 250, 255))
        for i, c in enumerate(((255, 95, 87), (254, 188, 46), (40, 200, 64))):
            d.ellipse(S(win[0] + 14 + i * 18, win[1] + 13, win[0] + 25 + i * 18, win[1] + 24), fill=c)
        d.text(S(win[0] + 80, win[1] + 10), title, font=F["tb"], fill=(30, 30, 36))
    x, y = CHAT[0] + 20, CHAT[1] + 56
    d.rounded_rectangle(S(x, y, x + 170, y + 38), 19 * SS, fill=(228, 228, 234))
    d.text(S(x + 16, y + 10), "Dinner tonight?", font=F["h"], fill=(20, 20, 26))
    box = (x, CHAT[3] - 58, CHAT[2] - 20, CHAT[3] - 20)
    d.rounded_rectangle(S(*box), 19 * SS, fill="white", outline=BLUE if caret is not None else (208, 208, 216), width=2 * SS if caret is not None else SS)
    d.text(S(box[0] + 16, box[1] + 10), text, font=F["h"], fill=(20, 20, 26))
    if caret:
        cx = box[0] + 18 + d.textlength(text, font=F["h"]) / SS
        d.rectangle(S(cx, box[1] + 10, cx + 1.5, box[3] - 10), fill=BLUE)
    for i, h in enumerate((70, 96, 118, 128, 46, 136)):
        bx = CHART[0] + 34 + i * 55
        d.rounded_rectangle(S(bx, 302 - h, bx + 36, 302), 5 * SS, fill=(255, 159, 10) if i == 4 else BLUE)
        d.text(S(bx + 18, 316), ("Jan", "Feb", "Mar", "Apr", "May", "Jun")[i], font=F["s"], fill=(110, 110, 120), anchor="mm")


def command_key(img, x, y, down):
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    dy = 5 if down else 0
    d.rounded_rectangle(S(x, y + 6, x + 132, y + 78), 13 * SS, fill=(120, 124, 138, 255))
    d.rounded_rectangle(S(x, y + dy, x + 132, y + 70 + dy), 13 * SS, fill=BLUE + (255,) if down else (250, 250, 252, 255))
    ink = (255, 255, 255, 255) if down else (30, 30, 36, 255)
    d.text(S(x + 16, y + 10 + dy), "⌘", font=F["big"], fill=ink)
    d.text(S(x + 16, y + 44 + dy), "right command", font=F["s"], fill=ink)
    img.alpha_composite(layer)


def arrow(img, x, y):
    d = ImageDraw.Draw(img)
    pts = [(0, 0), (0, 22), (5, 17.5), (8.5, 25.5), (12.5, 23.8), (9, 16), (16, 16)]
    flat = S(*[c for px, py in pts for c in (x + px, y + py)])
    d.polygon(flat, fill="black")
    d.line(flat + flat[:4], fill="white", width=int(1.5 * SS), joint="curve")


def demo_voice():
    base = wallpaper().convert("RGBA")
    menubar(ImageDraw.Draw(base), title="Mail")
    for win in (CHAT, CHART):
        shadow_box(base, win, 12, blur=22, alpha=110, dy=12)
    frames = []
    parts = [(0.9, 2.8, "“See you at eight”", "Release ⌘ to write it here"),
             (6.0, 8.2, "“Why the dip in May?”", "Release ⌘ to send this window to Claude")]
    for f in range(int(10.4 * FPS)):
        t = f / FPS
        img = base.copy()
        clicked = t >= 5.2
        blink = None if clicked else (t % 1.0 < 0.6 or 2.8 <= t < 3.6)
        voice_windows(img, "See you at eight" if t >= 3.1 else "", blink)
        x, y = path_at([(0, 330, 250), (4.3, 330, 250), (5.0, 600, 176), (11, 600, 176)], t)
        if clicked:
            ripple(img, 600, 176, (t - 5.2) / 0.5, BLUE)
        arrow(img, x, y)
        now = next((p for p in parts if p[0] <= t < p[1]), None)
        command_key(img, 60, 366, bool(now))
        if now:
            glass_pill(img, W / 2, 36, "Listening", now[3], RED, "wave", t, alpha=min(1, (t - now[0]) * 5))
            speech(img, 360, 380, now[2], min(1, max(0, (t - now[0] - 0.3) * 5)), tail=False)
        elif 3.1 <= t < 4.6:
            glass_pill(img, W / 2, 36, "Typed", "“See you at eight”", GREEN, "check", alpha=min(1, (t - 3.1) * 5))
        elif t >= 8.5:
            glass_pill(img, W / 2, 36, "Sent to Claude", "“Why the dip in May?”", GREEN, "check", alpha=min(1, (t - 8.5) * 5))
        if t < 2.8:
            caption(img, "In a text field, hold right ⌘ and talk", "no camera needed")
        elif t < 4.3:
            caption(img, "Let go", "and it's written there")
        elif t < 8.2:
            caption(img, "Anywhere else, hold right ⌘ and ask", "about the window under the pointer")
        else:
            caption(img, "Let go", "and your AI gets your words and a picture of the window")
        frames.append(finish(img))
    save(frames, "demo-voice.gif")


if __name__ == "__main__":
    for name, draw in dict(gaze=demo_gaze, wand=demo_wand, voice=demo_voice, form=demo_form).items():
        if not sys.argv[1:] or name in sys.argv[1:]:
            draw()
