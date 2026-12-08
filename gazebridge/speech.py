"""Speech to text: which engine turns what you say into words.

Offline: macOS's own (26 or later, the default; one or two languages at once) and Whisper
in three sizes. Over the internet, with your own API key: OpenAI, Mistral, Groq, ElevenLabs
and Deepgram. If a service can't be reached, an offline engine that's ready takes over."""
from __future__ import annotations

import io
import json
import os
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .voice import RATE, Transcriber


@dataclass(frozen=True)
class Engine:
    id: str
    name: str
    online: bool = False
    size: str = ""               # what it downloads, once
    model: str = ""
    keys: str = ""               # the page where you get a key


ENGINES = [
    Engine("mac", "macOS"),
    Engine("small", "Whisper Small", size="0.5 GB", model="mlx-community/whisper-small-mlx"),
    Engine("turbo", "Whisper Turbo", size="1.6 GB", model="mlx-community/whisper-large-v3-turbo"),
    Engine("large", "Whisper Large", size="3.1 GB", model="mlx-community/whisper-large-v3-mlx"),
    Engine("openai", "OpenAI", True, model="gpt-transcribe", keys="https://platform.openai.com/api-keys"),
    Engine("mistral", "Mistral", True, model="voxtral-mini-transcribe-3", keys="https://console.mistral.ai/api-keys"),
    Engine("groq", "Groq", True, model="whisper-large-v3-turbo", keys="https://console.groq.com/keys"),
    Engine("elevenlabs", "ElevenLabs", True, model="scribe_v3", keys="https://elevenlabs.io/app/settings/api-keys"),
    Engine("deepgram", "Deepgram", True, model="nova-3", keys="https://console.deepgram.com"),
]
BY_ID = {e.id: e for e in ENGINES}
URLS = dict(openai="https://api.openai.com/v1/audio/transcriptions",
            mistral="https://api.mistral.ai/v1/audio/transcriptions",
            groq="https://api.groq.com/openai/v1/audio/transcriptions",
            elevenlabs="https://api.elevenlabs.io/v1/speech-to-text",
            deepgram="https://api.deepgram.com/v1/listen")


class Failed(Exception):
    """kind: "key" (none, or not accepted), "net" (no answer) or "service" (it said no)."""
    def __init__(self, kind, detail=""):
        super().__init__(f"{kind} {detail}".strip())
        self.kind = kind


# ---------------------------------------------------------------- the macOS helper
def helper() -> str | None:
    app = os.environ.get("GAZE_BRIDGE_APP")
    p = Path(app, "Contents/Helpers/gaze-speech") if app else Path(__file__).resolve().parent.parent / "build/gaze-speech"
    return str(p) if p.exists() else None


def ask_helper(*args, data=b"", timeout=30.0) -> dict:
    exe = helper()
    if exe is None:
        return {"error": "the speech helper is missing (run ./setup.sh)"}
    try:
        r = subprocess.run([exe, *args], input=data, capture_output=True, timeout=timeout)
        return json.loads(r.stdout or b'{"error": "no answer"}')
    except (subprocess.TimeoutExpired, OSError, ValueError) as e:
        return {"error": type(e).__name__}


_locales: list | None = None


def locales() -> list[str]:
    """What macOS can listen to, such as "pt-PT". Empty before macOS 26."""
    global _locales
    if _locales is None:
        a = ask_helper("locales", timeout=10)
        if "locales" not in a:             # no answer this time: ask again later
            return []
        _locales = list(a["locales"] or [])
    return _locales


def match(wanted, known) -> str | None:
    """"pt-PT" or "pt-Latn-AO" -> the closest one known."""
    parts = wanted.replace("_", "-").split("-")
    lang, area = parts[0], parts[-1].upper() if len(parts) > 1 else ""
    same = [k for k in known if k.split("-")[0] == lang]
    usual = {"en": "US", "pt": "PT" if area not in ("", "BR") else "BR", "zh": "CN"}.get(lang, lang.upper())
    return next((k for a in (area, usual) for k in same if k.endswith("-" + a)), same[0] if same else None)


def usual_languages(preferred, known) -> list[str]:
    """The first two languages from System Settings."""
    out = []
    for p in preferred:
        m = match(p, known)
        if m and m.split("-")[0] not in [o.split("-")[0] for o in out]:
            out.append(m)
    return out[:2] or ["en-US"]


# ---------------------------------------------------------------- over the internet
def wav(audio) -> bytes:
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm(audio))
    return f.getvalue()


def pcm(audio) -> bytes:
    return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()


def request(e: Engine, key, sound, langs, likely, plain=False):
    """What to send. plain: without the extras, for a service that didn't like one of them."""
    short = list(dict.fromkeys(x.split("-")[0] for x in langs))
    one = short[0] if len(short) == 1 and not plain else None
    likely = [] if plain else [w for w in (" ".join(x.split()) for x in likely) if w and not set("<>{}[]\\") & set(w)][:40]
    if e.id == "deepgram":
        q = [("model", e.model), ("language", "multi"), ("smart_format", "true")]
        q += [] if plain else [("language_hint", x) for x in short] + [("keyterm", w[:50]) for w in likely[:20]]
        return urllib.request.Request(URLS[e.id] + "?" + urllib.parse.urlencode(q), sound,
                                      {"Authorization": f"Token {key}", "Content-Type": "audio/wav"})
    if e.id == "elevenlabs":
        f = [("model_id", e.model), ("tag_audio_events", "false")] + ([("language_code", one)] if one else [])
        auth = {"xi-api-key": key}
    else:
        f = [("model", e.model)]
        if e.id == "openai" and not plain:
            f += [("languages[]", x) for x in short] + [("keywords[]", w) for w in likely]
        elif one:
            f.append(("language", one))
        if e.id == "groq" and likely:
            f.append(("prompt", ", ".join(likely)[:400]))
        auth = {"Authorization": f"Bearer {key}"}
    b = uuid.uuid4().hex
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in f)
    body += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
    return urllib.request.Request(URLS[e.id], body + sound + f"\r\n--{b}--\r\n".encode(),
                                  {**auth, "Content-Type": f"multipart/form-data; boundary={b}"})


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):             # never take the key to another address
        return None


def _open(req, timeout):
    import ssl
    import certifi
    https = urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where()))
    return urllib.request.build_opener(https, _Stay).open(req, timeout=timeout)


def online(e: Engine, key, audio, langs, likely=()) -> tuple[str, str | None]:
    sound = wav(audio)
    for plain in (False, True):
        req = request(e, key, sound, langs, likely, plain)
        req.add_header("User-Agent", "GazeBridge")
        try:
            with _open(req, 12 + len(audio) / RATE / 4) as r:
                a = json.loads(r.read(4 << 20))
            break
        except urllib.error.HTTPError as err:
            if err.code in (400, 422) and not plain:
                continue
            raise Failed("key" if err.code in (401, 403) else "service", str(err.code)) from None
        except (OSError, ValueError) as err:         # no internet, too slow, not JSON
            raise Failed("net", type(err).__name__) from None
    try:
        if e.id == "deepgram":
            best = a["results"]["channels"][0]["alternatives"][0]
            return best["transcript"].strip(), (best.get("languages") or [None])[0]
        lang = (a.get("languages") or [{}])[0].get("code") if e.id == "openai" else a.get("language_code") or a.get("language")
        return a["text"].strip(), lang
    except (KeyError, IndexError, TypeError, AttributeError):
        raise Failed("service", "unexpected answer") from None


# ---------------------------------------------------------------- the one in use
class Speech:
    def __init__(self, log, whisper_model=None):
        self.log = log
        self.custom = whisper_model                  # --whisper-model
        self.langs = ["en-US"]
        self.keys: list[str] = []                    # services with a key in the Keychain
        self.engine = BY_ID["turbo"]
        self.mac_ready: list | None = None           # the languages macOS has on this Mac
        self.whisper = None
        self.next: Engine | None = None              # chosen, but still being downloaded
        self.lock = threading.Lock()

    def setup(self, engine, langs, keys, preferred):
        known = locales()
        self.keys = [k for k in keys or [] if k in BY_ID and BY_ID[k].online]
        self.langs = [x for x in langs or [] if isinstance(x, str)][:2] or usual_languages(preferred, known or preferred)
        e = BY_ID.get(engine)
        if e is None or (e.id == "mac" and not known) or (e.online and e.id not in self.keys):
            e = BY_ID["mac" if known else "turbo"]
        if known and e.model and not e.online and not self.custom and not self.downloaded(e):
            e, self.next = BY_ID["mac"], e           # its download was cut short: macOS until it's there
        self.engine = BY_ID["turbo"] if self.custom else e

    def model(self, e=None) -> str:
        return self.custom or (e or self.engine).model

    def downloaded(self, e, model=None) -> bool:
        from huggingface_hub import constants
        d = Path(constants.HF_HUB_CACHE, "models--" + (model or e.model).replace("/", "--"), "snapshots")
        return any(f.stat().st_size > 1 << 20 for f in d.glob("*/weights.*")) if d.exists() else False

    @property
    def chosen(self) -> Engine:
        return self.next or self.engine

    @property
    def ready(self) -> bool:
        e = self.engine
        if e.online:
            return True
        return bool(self.mac_ready) if e.id == "mac" else self.whisper is not None and self.whisper.model == self.model()

    def choose(self, e: Engine) -> bool:
        """Switch to another engine once it's ready; the old one works until then. False if
        something else was chosen meanwhile."""
        self.next = e
        try:
            self.warm_up(e)
            if self.next is not e:
                return False
            self.engine = e
            if e.online or e.id == "mac":
                self._let_go()
            return True
        finally:
            if self.next is e:
                self.next = None

    def warm_up(self, e=None):
        """Download and load what an engine needs. Online ones get macOS ready too, for when
        there's no internet."""
        e = e or self.engine
        if e.model and not e.online and not self.downloaded(e, self.model(e)):
            from huggingface_hub import snapshot_download
            snapshot_download(self.model(e))
        with self.lock:
            langs = list(self.langs)
            if e.id == "mac" or (e.online and locales()):
                if self.mac_ready != langs:
                    a = ask_helper("prepare", *langs, timeout=1800)
                    self.mac_ready = a.get("ready") or self.mac_ready
                    if a.get("ready") != langs and e.id == "mac":
                        raise RuntimeError(a.get("error") or "macOS couldn't get the languages")
            if e.id != "mac" and not e.online and (self.whisper is None or self.whisper.model != self.model(e)):
                w = Transcriber(self.model(e))
                w.warm_up()
                self.whisper = w

    def _let_go(self):
        """Give Whisper's memory back."""
        if self.whisper is not None:
            with Transcriber.lock:
                self.whisper = None
                import mlx.core as mx
                from mlx_whisper.transcribe import ModelHolder
                ModelHolder.model = ModelHolder.model_path = None
                mx.clear_cache()

    def transcribe(self, audio, likely=(), known=None) -> tuple[str, str | None, str | None]:
        """(what was said, language, what went wrong). An online service that fails is
        replaced by macOS, when that's ready. known(text): is this a command? Between two
        languages, that decides a word or two ("send" also sounds like a Portuguese "sand")."""
        if len(audio) < RATE * 0.3:
            return "", None, None
        e, likely = self.engine, list(likely or [])
        if not e.online:
            if e.id != "mac" and self.whisper is None:
                raise RuntimeError("Whisper isn't loaded")
            return (*(self._mac(audio, likely, known) if e.id == "mac" else self._whisper(audio, likely)), None)
        try:
            key = ask_helper("key", e.id, timeout=60).get("key")     # macOS may ask you first
            if not key:
                raise Failed("key")
            return (*online(e, key, audio, self.langs, likely), None)
        except Failed as err:
            self.log(f"{e.name} transcription failed: {err}")
            if not self.mac_ready:
                raise
            return (*self._mac(audio, likely, known), err.kind)

    def _mac(self, audio, likely, known=None):
        a = ask_helper("transcribe", *(self.mac_ready or self.langs), *(["--", *likely[:100]] if likely else []),
                       data=pcm(audio), timeout=20 + len(audio) / RATE)
        if "text" not in a:
            raise RuntimeError("macOS speech: " + str(a.get("error")))
        if known and not known(a["text"]):
            for text, lang in a.get("all") or []:
                if len(text.split()) <= 3 and known(text):
                    return text, lang
        return a["text"], a.get("lang") or None

    def _whisper(self, audio, likely):
        w = self.whisper
        w.languages = tuple(dict.fromkeys(x.split("-")[0] for x in self.langs))
        return w.transcribe(audio, ", ".join(likely)[:400] or None)
