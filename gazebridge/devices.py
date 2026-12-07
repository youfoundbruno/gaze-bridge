"""Cameras and microphones: what is connected, and which one to use."""
from __future__ import annotations

from functools import cmp_to_key

VIRTUAL = ("virtual", "manycam", "blackhole", "zoom", "teams", "loopback", "soundflower")


def _kind(d) -> str:
    """built-in, usb (any real one you plugged in), bluetooth, iphone, virtual or asleep (lid closed)."""
    t = int(d.transportType()).to_bytes(4, "big", signed=False)
    if t == b"virt" or t == b"grup" or any(v in str(d.localizedName()).lower() for v in VIRTUAL):
        return "virtual"
    if "DeskView" in str(d.deviceType()):
        return "virtual"
    if d.isSuspended():
        return "asleep"
    if t[:2] == b"cc" or "Continuity" in str(d.deviceType()):
        return "iphone"
    return {b"bltn": "built-in", b"blue": "bluetooth", b"blea": "bluetooth"}.get(t, "usb")


def _list(media):
    import AVFoundation
    return list(AVFoundation.AVCaptureDevice.devicesWithMediaType_(getattr(AVFoundation, media)))


def cameras() -> list[dict]:
    """In OpenCV's order (sorted by id), so "index" is the number OpenCV wants."""
    devs = _list("AVMediaTypeVideo") + _list("AVMediaTypeMuxed")
    devs.sort(key=cmp_to_key(lambda a, b: a.uniqueID().compare_(b.uniqueID())))
    return [dict(index=i, id=str(d.uniqueID()), name=str(d.localizedName()), kind=_kind(d)) for i, d in enumerate(devs)]


def pick_camera(chosen=None, devs=None) -> dict | None:
    """The one chosen in the menu if it's there, else the built-in one, else a real one."""
    devs = cameras() if devs is None else devs
    order = ["built-in", "usb", "bluetooth", "iphone", "virtual", "asleep"]
    return next((d for d in devs if d["id"] == chosen), None) or \
        min(devs, key=lambda d: order.index(d["kind"]), default=None)


def microphones() -> list[dict]:
    """The one chosen in System Settings is marked "default"."""
    import AVFoundation
    main = AVFoundation.AVCaptureDevice.defaultDeviceWithMediaType_(AVFoundation.AVMediaTypeAudio)
    return [dict(id=str(d.uniqueID()), name=str(d.localizedName()), kind=_kind(d),
                 default=main is not None and d.uniqueID() == main.uniqueID()) for d in _list("AVMediaTypeAudio")]


def pick_microphone(chosen=None, devs=None) -> dict | None:
    """The one chosen in the menu (or part of its name) if it's there, else the Mac's own choice.
    Bluetooth only when there is nothing else: recording makes headphones sound bad."""
    devs = microphones() if devs is None else devs
    order = ["built-in", "usb", "iphone", "bluetooth", "asleep", "virtual"]
    good = lambda d: d["default"] and d["kind"] in ("built-in", "usb", "iphone")
    return next((d for d in devs if chosen and d["name"] == chosen), None) or \
        next((d for d in devs if chosen and chosen.lower() in d["name"].lower()), None) or \
        min(devs, key=lambda d: (not good(d), order.index(d["kind"])), default=None)
