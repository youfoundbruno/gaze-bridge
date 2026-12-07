"""Microphone recording, local speech-to-text (Whisper on Apple Silicon via MLX) and
the global push-to-talk hotkeys."""
from __future__ import annotations

import subprocess
import threading
import time

import numpy as np

RATE = 16000
VIRTUAL_MICS = ("virtual", "manycam", "blackhole", "zoom", "teams", "loopback", "soundflower")


def pick_microphone(prefer: str | None = None):
    """Index of the mic to use: the one named with --mic, else a real (non-virtual)
    microphone, preferring the built-in one."""
    import sounddevice as sd
    devs = [(i, d) for i, d in enumerate(sd.query_devices()) if d["max_input_channels"] > 0]
    if prefer:
        for i, d in devs:
            if prefer.lower() in d["name"].lower():
                return i, d["name"]
    real = [(i, d) for i, d in devs if not any(v in d["name"].lower() for v in VIRTUAL_MICS)]
    for i, d in real:
        if "macbook" in d["name"].lower() or "built-in" in d["name"].lower():
            return i, d["name"]
    if real:
        return real[0][0], real[0][1]["name"]
    return None, "default"


def ensure_mic_permission(log) -> bool:
    """Ask macOS for microphone access from the main thread."""
    import AVFoundation
    from Foundation import NSDate, NSRunLoop
    AV = AVFoundation.AVCaptureDevice
    status = AV.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio)
    if status == 3:
        return True
    if status in (1, 2):
        log("microphone access is denied — enable it in System Settings → Privacy & Security → "
            "Microphone for the app you launched this from")
        return False
    done = {}
    def answered(ok):            # PyObjC needs a None return for void blocks
        done["ok"] = ok
    AV.requestAccessForMediaType_completionHandler_(AVFoundation.AVMediaTypeAudio, answered)
    log("asking macOS for microphone access — click Allow")
    while "ok" not in done:
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.1))
    return bool(done["ok"])


def sound(name: str):
    subprocess.Popen(["afplay", f"/System/Library/Sounds/{name}.aiff"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Recorder:
    """Records from the mic until stop() is called (push-to-talk) or, with
    until_silence=True, until you stop talking (for voice-triggered recordings)."""

    def __init__(self, device=None):
        self.device = device
        self.frames: list[np.ndarray] = []
        self.done = threading.Event()
        self.stream = None
        self.level = 0.0

    def start(self, until_silence=False, max_s=90.0, silence_s=1.6, give_up_s=8.0):
        import sounddevice as sd
        self.frames, self.done = [], threading.Event()
        t0 = time.time()
        state = {"noise": None, "spoke_at": None, "quiet_since": None}

        def cb(indata, frames, t, status):
            x = indata[:, 0].copy()
            self.frames.append(x)
            rms = float(np.sqrt(np.mean(x ** 2)) + 1e-9)
            self.level = rms
            now = time.time()
            if now - t0 > max_s:
                self.done.set()
            if not until_silence:
                return
            if now - t0 < 0.35:   # learn background noise level
                state["noise"] = rms if state["noise"] is None else 0.8 * state["noise"] + 0.2 * rms
                return
            thr = max((state["noise"] or 0.003) * 3.0, 0.01)
            if rms > thr:
                state["spoke_at"] = state["spoke_at"] or now
                state["quiet_since"] = None
            elif state["spoke_at"]:
                state["quiet_since"] = state["quiet_since"] or now
                if now - state["quiet_since"] > silence_s:
                    self.done.set()
            elif now - t0 > give_up_s:
                self.done.set()

        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                     device=self.device, callback=cb, blocksize=1600)
        self.stream.start()

    def stop(self) -> np.ndarray:
        self.done.set()
        if self.stream is not None:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        return np.concatenate(self.frames) if self.frames else np.zeros(0, np.float32)


class Transcriber:
    """Whisper via MLX. The model is downloaded from Hugging Face on first use
    (large-v3-turbo is ~1.6 GB; set --whisper-model to a smaller one if you prefer)."""

    def __init__(self, model: str, languages=("pt", "en")):
        self.model = model
        self.languages = languages
        self.lock = threading.Lock()

    def warm_up(self):
        self.transcribe(np.zeros(RATE // 2, np.float32))

    def transcribe(self, audio: np.ndarray) -> tuple[str, str | None]:
        import mlx_whisper
        if len(audio) < RATE * 0.3:
            return "", None
        with self.lock:
            lang = self._detect(audio)
            r = mlx_whisper.transcribe(audio, path_or_hf_repo=self.model, language=lang,
                                       condition_on_previous_text=False, temperature=(0.0, 0.2, 0.4),
                                       hallucination_silence_threshold=1.0)
        text = " ".join(seg["text"].strip() for seg in r.get("segments", [])).strip() or r.get("text", "").strip()
        return text, r.get("language", lang)

    def _detect(self, audio):
        """Whisper's language detection, nudged towards the preferred languages: any
        language works, but Portuguese/English win close calls (short clips are often
        misdetected as Spanish or Galician)."""
        try:
            from mlx_whisper.audio import N_FRAMES, log_mel_spectrogram, pad_or_trim
            from mlx_whisper.decoding import detect_language
            from mlx_whisper.load_models import load_model
            import mlx.core as mx
            if not hasattr(self, "_m"):
                self._m = load_model(self.model)
            mel = log_mel_spectrogram(audio, n_mels=self._m.dims.n_mels, padding=0)
            mel = pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16)
            _, probs = detect_language(self._m, mel)
            probs = probs[0] if isinstance(probs, list) else probs
            best = max(probs, key=probs.get)
            pref = max(self.languages, key=lambda l: probs.get(l, 0))
            if best not in self.languages and probs.get(pref, 0) > 0.25 * probs[best]:
                return pref
            return best
        except Exception:
            return None   # let transcribe() detect on its own


class Hotkeys:
    """Global hold-to-talk modifier keys via a listen-only Quartz event tap (needs
    Input Monitoring permission for the app you launched from).

    Holding a key alone for > hold_ms starts; releasing ends. Pressing any other key
    while holding cancels, so normal shortcuts like Option+E still work."""

    KEYCODES = {"right_option": 61, "right_command": 54, "right_shift": 60, "right_control": 62,
                "fn": 63}

    def __init__(self, bindings: dict, on_start, on_end, on_cancel, log, hold_ms=220, on_tap=None):
        # bindings: {"right_option": "claude", "right_command": "command"}
        self.codes = {self.KEYCODES[k]: v for k, v in bindings.items() if k in self.KEYCODES}
        self.on_start, self.on_end, self.on_cancel, self.log = on_start, on_end, on_cancel, log
        self.on_tap = on_tap    # pressed and let go at once, nothing else touched
        self.hold_s = hold_ms / 1000
        self.down = None        # (keycode, t_down)
        self.active = None      # mode while recording
        self.timer = None

    def start(self) -> bool:
        import Quartz
        mask = Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown) \
            | Quartz.CGEventMaskBit(Quartz.kCGEventLeftMouseDown)
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionListenOnly, mask, self._cb, None)
        if tap is None:
            self.log("hotkeys disabled: allow the app you launched this from in System Settings → "
                     "Privacy & Security → Input Monitoring, then restart")
            return False
        self.tap = tap

        def run():
            src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), src, Quartz.kCFRunLoopCommonModes)
            Quartz.CGEventTapEnable(tap, True)
            Quartz.CFRunLoopRun()

        threading.Thread(target=run, daemon=True).start()
        return True

    def _cb(self, proxy, etype, event, refcon):
        import Quartz
        if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            Quartz.CGEventTapEnable(self.tap, True)
            return event
        if etype == Quartz.kCGEventLeftMouseDown:
            if self.down and not self.active:
                self._cancel_pending()          # ⌘-click, not a tap
            return event
        code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
        if etype == Quartz.kCGEventKeyDown:
            if self.down and not self.active:
                self._cancel_pending()
            elif self.active:
                mode, self.active = self.active, None
                self.down = None
                threading.Thread(target=self.on_cancel, args=(mode,), daemon=True).start()
            return event
        if etype == Quartz.kCGEventFlagsChanged and code in self.codes:
            pressed = self._is_pressed(code, Quartz.CGEventGetFlags(event))
            if pressed and self.down is None:
                self.down = (code, time.time())
                self.timer = threading.Timer(self.hold_s, self._begin, args=(code,))
                self.timer.start()
            elif not pressed and self.down and self.down[0] == code:
                quick = time.time() - self.down[1] < self.hold_s
                self.down = None
                if self.active:
                    mode, self.active = self.active, None
                    threading.Thread(target=self.on_end, args=(mode,), daemon=True).start()
                else:
                    self._cancel_pending()
                    if self.on_tap and quick:
                        threading.Thread(target=self.on_tap, args=(self.codes[code],), daemon=True).start()
        elif etype == Quartz.kCGEventFlagsChanged and self.down and code != self.down[0]:
            self._cancel_pending()   # another modifier: it's a shortcut, not push-to-talk
        return event

    @staticmethod
    def _is_pressed(code, flags):
        import Quartz
        m = {61: Quartz.kCGEventFlagMaskAlternate, 54: Quartz.kCGEventFlagMaskCommand,
             60: Quartz.kCGEventFlagMaskShift, 62: Quartz.kCGEventFlagMaskControl,
             63: Quartz.kCGEventFlagMaskSecondaryFn}[code]
        return bool(flags & m)

    def _cancel_pending(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if not self.active:
            self.down = None

    def _begin(self, code):
        if self.down and self.down[0] == code and not self.active:
            mode = self.active = self.codes[code]
            if self.on_start(mode) is False and self.active == mode:
                self.active = None      # didn't start (busy or off): releasing the key does nothing
