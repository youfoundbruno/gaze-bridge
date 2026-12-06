"""Render the Gaze Bridge app icon (an eye on a deep blue-violet squircle) to an .icns."""
import subprocess, sys, tempfile
from pathlib import Path
from AppKit import (NSBezierPath, NSBitmapImageRep, NSColor, NSGradient, NSGraphicsContext,
                    NSImage, NSImageSymbolConfiguration, NSPNGFileType, NSShadow, NSMakeRect)

def render(px):
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, px, px, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    s = px / 1024
    inset = 100 * s
    r = NSMakeRect(inset, inset, px - 2 * inset, px - 2 * inset)
    path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 185 * s, 185 * s)
    sh = NSShadow.alloc().init()
    sh.setShadowColor_(NSColor.colorWithWhite_alpha_(0, 0.35)); sh.setShadowOffset_((0, -10 * s)); sh.setShadowBlurRadius_(28 * s)
    NSGraphicsContext.saveGraphicsState(); sh.set()
    NSColor.blackColor().set(); path.fill()
    NSGraphicsContext.restoreGraphicsState()
    NSGradient.alloc().initWithColors_([NSColor.colorWithSRGBRed_green_blue_alpha_(0.36, 0.42, 1.0, 1),
                                        NSColor.colorWithSRGBRed_green_blue_alpha_(0.55, 0.25, 0.95, 1),
                                        NSColor.colorWithSRGBRed_green_blue_alpha_(0.12, 0.08, 0.35, 1)]).drawInBezierPath_angle_(path, -70)
    # soft glow behind the eye
    glow = NSGradient.alloc().initWithStartingColor_endingColor_(NSColor.colorWithWhite_alpha_(1, 0.30), NSColor.colorWithWhite_alpha_(1, 0))
    glow.drawInBezierPath_relativeCenterPosition_(path, (0, 0))
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(440 * s, 0.3)
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("eye", None).imageWithSymbolConfiguration_(cfg)
    w, h = img.size()
    tinted = NSImage.alloc().initWithSize_((w, h)); tinted.lockFocus()
    img.drawInRect_(NSMakeRect(0, 0, w, h)); NSColor.whiteColor().set()
    from AppKit import NSRectFillUsingOperation; NSRectFillUsingOperation(NSMakeRect(0, 0, w, h), 3)  # source-atop
    tinted.unlockFocus()
    tinted.drawInRect_(NSMakeRect((px - w) / 2, (px - h) / 2, w, h))
    NSGraphicsContext.restoreGraphicsState()
    return rep.representationUsingType_properties_(NSPNGFileType, None)

out = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as t:
    iconset = Path(t) / "AppIcon.iconset"; iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            render(size * scale).writeToFile_atomically_(str(iconset / name), True)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out)], check=True)
print("icon:", out)
