"""Pack Gaze Bridge.app into a disk image with a designed install window.

    python app/make_dmg.py "build/Gaze Bridge.app" dist/Gaze-Bridge-1.1-arm64.dmg
    python app/make_dmg.py --background out.png        # only draw the artwork

The window layout lives in the .DS_Store file Finder reads. It's written here directly,
so building needs no Finder scripting and gives the same window every time.
"""
import ctypes, math, os, plistlib, struct, subprocess, sys, tempfile, time, warnings
from pathlib import Path
import objc, Quartz
from AppKit import (NSAffineTransform, NSBezierPath, NSBitmapImageRep, NSColor, NSColorSpace, NSFont,
                    NSFontAttributeName, NSForegroundColorAttributeName, NSGradient,
                    NSGraphicsContext, NSMakeRect, NSPNGFileType, NSString)

warnings.filterwarnings("ignore", category=objc.ObjCPointerWarning)
VOLUME = "Gaze Bridge"
W, H = 680, 430                     # what the window shows
BLEED_W, BLEED_H = 1400, 900        # the artwork goes on past it, for path bars and resizing
ICON = 128
APP_AT, FOLDER_AT = (180, 248), (500, 248)


# --- artwork ---------------------------------------------------------------------------

def rgb(r, g, b, a=1.0):
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, a)


def white(a):
    return rgb(1, 1, 1, a)


def background(scale):
    """The blues and violets all have the same middling brightness, so Finder's icon names
    read well both in black (light mode) and in white (dark mode)."""
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, BLEED_W * scale, BLEED_H * scale, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
    rep = rep.bitmapImageRepByRetaggingWithColorSpace_(NSColorSpace.sRGBColorSpace())
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    flip = NSAffineTransform.transform()          # y grows downwards, like Finder's icon positions
    flip.scaleXBy_yBy_(scale, -scale)
    flip.translateXBy_yBy_(0, -BLEED_H)
    flip.concat()

    NSGradient.alloc().initWithColors_atLocations_colorSpace_(
        [rgb(.25, .48, .98), rgb(.50, .42, .97), rgb(.70, .33, .90), rgb(.70, .33, .90)],
        [0, .26, .52, 1], rep.colorSpace()).drawFromPoint_toPoint_options_((0, 0), (BLEED_W, BLEED_H), 3)

    ax, ay = APP_AT
    fx, fy = FOLDER_AT
    # the eye's rings, spreading out from the app
    for i in range(9):
        r = 92 + i * 34 + i * i * 3
        ring = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(ax - r, ay - r, 2 * r, 2 * r))
        white(.17 * (1 - i / 9)).set()
        ring.setLineWidth_(1.25)
        ring.stroke()
    for (x, y), r, a in ((APP_AT, 118, .50), (FOLDER_AT, 104, .22)):
        NSGradient.alloc().initWithStartingColor_endingColor_(white(a), white(0)) \
            .drawFromCenter_radius_toCenter_radius_options_((x, y - 6), 0, (x, y - 6), r, 0)

    # the bridge: one smooth arrow from the eye to the folder, fading in as it goes
    x0, x1, y, rise, width = ax + 96, fx - 92, ay + 2, 24, 4.5
    tip = (x1, y)
    cg = NSGraphicsContext.currentContext().CGContext()
    Quartz.CGContextSaveGState(cg)
    Quartz.CGContextMoveToPoint(cg, x0, y)
    Quartz.CGContextAddQuadCurveToPoint(cg, (x0 + x1) / 2, y - 2 * rise, x1, y)
    Quartz.CGContextSetLineWidth(cg, width)
    Quartz.CGContextReplacePathWithStrokedPath(cg)
    Quartz.CGContextClip(cg)
    NSGradient.alloc().initWithColors_([white(0), white(1), white(1)]).drawFromPoint_toPoint_options_((x0, y), (x1, y), 3)
    Quartz.CGContextRestoreGState(cg)
    slope = math.atan2(4 * rise, x1 - x0) - .06   # eased a little: the line is still curving here
    head = NSBezierPath.bezierPath()
    wing = lambda side: (tip[0] - 19 * math.cos(slope + side), tip[1] - 19 * math.sin(slope + side))
    head.moveToPoint_(wing(.72)); head.lineToPoint_(tip); head.lineToPoint_(wing(-.72))
    head.setLineWidth_(width); head.setLineCapStyle_(1); head.setLineJoinStyle_(1)
    white(1).set(); head.stroke()

    ctx = NSGraphicsContext.graphicsContextWithCGContext_flipped_(
        NSGraphicsContext.currentContext().CGContext(), True)
    NSGraphicsContext.setCurrentContext_(ctx)
    for text, y, size, weight, alpha in (("Double-click the eye to install", 30, 27, .4, 1),
                                         ("Or drag it to Applications.", 67, 14.5, .23, 1)):
        NSString.stringWithString_(text).drawAtPoint_withAttributes_((36, y), {
            NSFontAttributeName: NSFont.systemFontOfSize_weight_(size, weight),
            NSForegroundColorAttributeName: white(alpha)})
    NSGraphicsContext.restoreGraphicsState()
    rep.setSize_((BLEED_W, BLEED_H))
    return rep


def save_png(rep, path):
    rep.representationUsingType_properties_(NSPNGFileType, None).writeToFile_atomically_(str(path), True)


# --- .DS_Store ---------------------------------------------------------------------------

def alias(path):
    """The classic alias record Finder keeps for a window's background picture."""
    cs = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
    handle, is_dir = ctypes.c_void_p(), ctypes.c_ubyte()
    err = cs.FSNewAliasFromPath(None, os.fsencode(path), 0, ctypes.byref(handle), ctypes.byref(is_dir))
    if err or not handle:
        raise OSError(f"FSNewAliasFromPath: {err}")
    cs.GetHandleSize.restype = ctypes.c_long
    cs.GetHandleSize.argtypes = [ctypes.c_void_p]
    size = cs.GetHandleSize(handle)
    full = ctypes.string_at(ctypes.cast(handle, ctypes.POINTER(ctypes.c_void_p))[0], size)
    # A 150-byte header, then tagged fields. Tag 20 says where the disk image file was on
    # the Mac that built it: that's private, and no use to anyone else.
    assert struct.unpack(">H", full[6:8])[0] == 2, "unexpected alias version"
    out, at = full[:150], 150
    while (tag := struct.unpack(">h", full[at:at + 2])[0]) != -1:
        n = struct.unpack(">H", full[at + 2:at + 4])[0]
        end = at + 4 + n + n % 2
        if tag != 20:
            out += full[at:end]
        at = end
    out += b"\xff\xff\x00\x00"
    return out[:4] + struct.pack(">H", len(out)) + out[6:]


def ds_store(records):
    """A .DS_Store holding (name, code, type, value) records: a "buddy allocator" file
    with one header, one root block and one 4 KB page of records."""
    def record(name, code, kind, value):
        out = struct.pack(">I", len(name.encode("utf-16-be")) // 2) + name.encode("utf-16-be") + code + kind
        return out + (struct.pack(">I", len(value)) + value if kind == b"blob" else value)

    records = sorted(records, key=lambda r: (r[0].lower(), r[1]))
    page = struct.pack(">II", 0, len(records)) + b"".join(record(*r) for r in records)
    assert len(page) <= 4096, "the window layout no longer fits one page"
    info = struct.pack(">IIIII", 2, 0, len(records), 1, 4096)     # records are in block 2
    blocks = [2048 | 11, 32 | 5, 4096 | 12]                       # offset | log2(size)
    root = struct.pack(">II", len(blocks), 0) + struct.pack(">256I", *blocks, *[0] * 253)
    root += struct.pack(">I", 1) + b"\x04DSDB" + struct.pack(">I", 1)
    for power in range(32):                                       # what is still free
        free = [1 << power] if 6 <= power <= 10 or 13 <= power <= 30 else []
        root += struct.pack(f">I{len(free)}I", len(free), *free)
    body = bytearray(8192)
    body[0:32] = b"Bud1" + struct.pack(">III", 2048, 2048, 2048) + bytes(16)
    body[32:32 + len(info)] = info
    body[2048:2048 + len(root)] = root
    body[4096:4096 + len(page)] = page
    return struct.pack(">I", 1) + bytes(body)


def layout(picture):
    binary = lambda d: plistlib.dumps(d, fmt=plistlib.FMT_BINARY)
    at = lambda p: struct.pack(">IIII", p[0], p[1], 0xFFFFFFFF, 0xFFFF0000)
    window = {"WindowBounds": f"{{{{240, 260}}, {{{W}, {H + 28}}}}}", "ShowStatusBar": False,
              "ShowToolbar": False, "ShowTabView": False, "ShowPathbar": False, "ShowSidebar": False,
              "ContainerShowSidebar": False, "PreviewPaneVisibility": False, "SidebarWidth": 0}
    icons = {"viewOptionsVersion": 1, "arrangeBy": "none", "iconSize": float(ICON), "textSize": 13.0,
             "gridSpacing": 100.0, "gridOffsetX": 0.0, "gridOffsetY": 0.0, "labelOnBottom": True,
             "showIconPreview": False, "showItemInfo": False, "scrollPositionX": 0.0, "scrollPositionY": 0.0,
             "backgroundType": 2, "backgroundColorRed": 1.0, "backgroundColorGreen": 1.0,
             "backgroundColorBlue": 1.0, "backgroundImageAlias": alias(picture)}
    return ds_store([
        (".", b"bwsp", b"blob", binary(window)),
        (".", b"icvp", b"blob", binary(icons)),
        (".", b"vSrn", b"long", struct.pack(">I", 1)),
        (".", b"icvl", b"type", b"icnv"),
        ("Gaze Bridge.app", b"Iloc", b"blob", at(APP_AT)),
        ("Applications", b"Iloc", b"blob", at(FOLDER_AT)),
        # for people who show hidden files: out of sight, below the window
        (".background", b"Iloc", b"blob", at((180, 1200))),
        (".VolumeIcon.icns", b"Iloc", b"blob", at((340, 1200))),
        (".DS_Store", b"Iloc", b"blob", at((500, 1200)))])


# --- disk image ----------------------------------------------------------------------------

def run(*args):
    subprocess.run([str(a) for a in args], check=True, stdout=subprocess.DEVNULL)


def insist(*args, gone=None):
    """Like run, but patient: macOS keeps a disk image busy for a while after using it."""
    for wait in (1, 2, 4, 8, 15, 30, 0):
        done = subprocess.run([str(a) for a in args], capture_output=True, text=True)
        if done.returncode == 0 or (gone and not os.path.exists(gone)):
            return
        time.sleep(wait)
    sys.exit(f"{args[0]} {args[1]}: {done.stderr.strip()}")


def build(app, out):
    app, out = Path(app).resolve(), Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    size = int(subprocess.run(["du", "-sk", app], check=True, capture_output=True, text=True).stdout.split()[0])
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:     # next to the result: it needs the same space
        tmp = Path(tmp)
        for scale in (1, 2):
            save_png(background(scale), tmp / f"bg{scale}.png")
        # mounted under its real name (but hidden from Finder), so the picture's alias is right
        mount, draft = Path("/Volumes") / VOLUME, tmp / "draft.dmg"
        if mount.exists():
            sys.exit(f"Eject the {VOLUME} disk first")
        run("hdiutil", "create", "-size", f"{size // 1024 + size // 10240 + 80}m", "-fs", "HFS+",
            "-volname", VOLUME, "-type", "UDIF", draft)
        attached = subprocess.run(["hdiutil", "attach", draft, "-nobrowse", "-noautoopen", "-owners", "off", "-plist"],
                                  check=True, capture_output=True).stdout
        device = min((e["dev-entry"] for e in plistlib.loads(attached)["system-entities"]), key=len)  # the whole disk
        try:
            run("ditto", app, mount / "Gaze Bridge.app")
            os.symlink("/Applications", mount / "Applications")
            (mount / ".background").mkdir()
            picture = mount / ".background" / "background.tiff"
            run("tiffutil", "-cathidpicheck", tmp / "bg1.png", tmp / "bg2.png", "-out", picture)
            run("cp", app / "Contents/Resources/AppIcon.icns", mount / ".VolumeIcon.icns")
            run("xattr", "-wx", "com.apple.FinderInfo", "00" * 8 + "0400" + "00" * 22, mount)  # has a custom icon
            (mount / ".DS_Store").write_bytes(layout(picture))
            run("rm", "-rf", mount / ".fseventsd", mount / ".Trashes")
            left = (mount / ".DS_Store").read_bytes()
            for private in (str(out.parent), str(Path.home()), draft.name):
                assert private.encode() not in left and private.encode("utf-16-be") not in left, "a local path leaked"
            run("codesign", "--verify", "--strict", mount / "Gaze Bridge.app")
        finally:
            run("sync")
            # by device: the volume can be gone while the disk under it is still closing
            insist("hdiutil", "detach", device, gone=device)
        out.unlink(missing_ok=True)
        insist("hdiutil", "convert", draft, "-format", "ULMO", "-ov", "-o", out)
    print(f"Disk image: {out} ({out.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    if sys.argv[1] == "--background":
        save_png(background(2), sys.argv[2])
    else:
        build(sys.argv[1], sys.argv[2])
