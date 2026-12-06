"""Look + talk.

Hold the "ask" key (Right Option): what you look at is captured (close-up + whole
screen + accessibility details), you speak in any language, and the transcript plus
that context is pasted into Claude and sent.

Hold the "command" key (Right Command): say a short command in Portuguese or English
("clica", "desce", "foca esta janela", "click", "scroll up", "escreve olá") and it is
done on whatever you are looking at.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from pathlib import Path

from . import macos
from .voice import Recorder, Transcriber, sound

CANCEL_WORDS = {"cancel", "cancela", "cancelar", "esquece", "nevermind", "never mind", "deixa"}


def normalize(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^\w\s]", " ", t).strip()


# iPhone (through macOS iPhone Mirroring). Checked before the Mac commands.
PHONE = r"(iphone|telemovel|phone)"
PHONE_OPEN = r"^(?:open|abre|abrir|abra|launch|lanca)\s+(?:a |o |as |os |the )?(.+?)(?:\s+(?:no|on the|on|in)\s+" + PHONE + r")?$"
PHONE_SHOW = r"\b(?:show|mostra|abre|open|ir para|go to)?\s*(?:o |my |the )?" + PHONE + r"\b"
PHONE_HOME = r"\b(home|home screen|ecra principal|ecra inicial|inicio)\b"
PHONE_SWITCH = r"\b(app switcher|switcher|multitarefa|apps abertas|aplicacoes abertas)\b"

# Order matters: first match wins.
COMMANDS = [
    ("type", r"^(type|write|escreve|escrever|escreva|digita|digitar)\b"),
    ("send", r"^(send|send it|envia|enviar|manda|mandar|submete)$"),
    ("double", r"\b(double click|duplo clique|clique duplo|clica duas vezes)\b"),
    ("click", r"\b(click|clique|clica|clicar|carrega|carregar|press|prime|carrega aqui|abre|abrir|open)\b"),
    ("scroll_down", r"\b(scroll down|down|desce|descer|baixo|abaixo|rola para baixo|next page)\b"),
    ("scroll_up", r"\b(scroll up|up|sobe|subir|cima|acima|rola para cima)\b"),
    ("focus", r"\b(focus|foca|focar|ativa|ativar|activate|switch to|muda para|vai para|go to)\b"),
    ("pin", r"\b(pin|pin this|marca|marcar|fixa)\b"),
    ("recenter", r"\b(recenter|recentra|recentrar|centra|centrar)\b"),
    ("recalibrate", r"\b(recalibrate|recalibra|recalibrar|calibra|calibrar)\b"),
]


class VoiceController:
    def __init__(self, st, ax, args, log, take_crop, make_pin):
        self.st, self.ax, self.args, self.log = st, ax, args, log
        self.take_crop, self.make_pin = take_crop, make_pin
        self.rec = Recorder(args.mic_index)
        self.stt = Transcriber(args.whisper_model)
        self.busy = threading.Lock()        # from key down until the message is sent
        self._state = threading.Lock()
        self._recording = False             # whoever clears it (end or cancel) owns the recording
        self._started = threading.Event()   # begin() has finished, one way or the other
        self._failed = False
        self.snapshot = None
        self.shots = Path(args.home) / "shots"

    # ------------------------------------------------------------- UI helpers
    def hud(self, kind, **kw):
        """Show a HUD pill (see UI.show_hud in tracker.py for the kinds)."""
        self.st.ui_queue.put(("hud", dict(kind=kind, **kw)))

    def warm_up(self):
        t = time.time()
        self.log(f"loading speech model {self.args.whisper_model} "
                 "(first run downloads it from Hugging Face; large-v3-turbo is ~1.6 GB)…")
        try:
            self.stt.warm_up()
            self.log(f"speech model ready ({time.time() - t:.0f}s)")
        except Exception as e:
            self.log("speech model failed to load:", repr(e))

    # ------------------------------------------------------------- lifecycle
    def begin(self, mode: str, until_silence=False):
        if not self.busy.acquire(blocking=False):
            return False
        self._started.clear()
        self._failed = False
        with self._state:
            self._recording = True
        try:
            self.mode = mode
            gx, gy, level, sel = self._target()
            self.st.ui_queue.put(("lock", True))      # freeze the selection while you speak
            self.snapshot = {"x": gx, "y": gy, "level": level, "selection": sel,
                             "radius": self.st.conf.radius, "ready": threading.Event()}
            threading.Thread(target=self._capture, args=(self.snapshot, mode), daemon=True).start()
            self.rec.start(until_silence=until_silence)
            sound("Tink")
            self.st.ui_queue.put(("ripple", (gx, gy, "#ff453a")))
            self.hud("listening", mode=mode)
            if until_silence:
                threading.Thread(target=self._wait_silence, args=(mode,), daemon=True).start()
            self._started.set()
            return True
        except Exception as e:
            self.log("could not start recording:", repr(e))
            self.hud("mic_error")
            self.st.ui_queue.put(("lock", False))
            self._failed = True
            self._started.set()
            if self._take():
                self.busy.release()
            return False

    def _take(self) -> bool:
        """Claim the current recording. Only one caller gets it, so one recording is
        never sent twice and the microphone is always released."""
        with self._state:
            was, self._recording = self._recording, False
        return was

    def _target(self):
        """What you mean: the visibly selected element/window if there is one,
        otherwise the gaze point at the current confidence level."""
        sel = self.st.selected
        if sel is not None:
            kind, f, info = sel
            return f[0] + f[2] / 2, f[1] + f[3] / 2, kind, sel
        gx, gy = self._gaze_point()
        level = self.st.conf.level
        if level == "element":
            level = "window"     # nothing highlighted: don't claim a specific element
        return gx, gy, level, None

    def _wait_silence(self, mode):
        self.rec.done.wait()
        self.end(mode)

    def cancel(self, mode=None, quiet=False):
        if not self._take():
            return
        try:
            self._started.wait(10)
            self.rec.stop()
            if not quiet and not self._failed:
                self.hud("cancelled")
        finally:
            self.st.ui_queue.put(("lock", False))
            self.busy.release()

    def end(self, mode):
        if not self._take():
            return
        try:
            self._started.wait(10)
            audio = self.rec.stop()
            if self._failed:
                return
            sound("Pop")
            self.hud("transcribing")
            text, lang = self.stt.transcribe(audio)
            self.log(f"heard ({lang}): {text!r}")
            if not text or normalize(text) in CANCEL_WORDS:
                self.hud("nothing")
                return
            if mode == "claude":
                self._send_to_claude(text, lang)
            else:
                self._run_command(text)
        except Exception as e:
            self.log("voice error:", repr(e))
            self.hud("error")
        finally:
            self.st.ui_queue.put(("lock", False))
            self.busy.release()

    # ------------------------------------------------------------- capture
    def _gaze_point(self):
        st = self.st
        cur = st.detector.cur
        if cur is not None and cur.committed and time.time() - cur.t_end < 0.8:
            return cur.x, cur.y
        if st.gaze:
            return st.gaze
        return macos.mouse_location()

    def _capture(self, snap, mode):
        x, y, level = snap["x"], snap["y"], snap["level"]
        try:
            sel = snap.get("selection")
            snap["info"] = (sel[2] if sel and sel[2] else None) or self.ax.element_at(x, y)
            if mode == "claude":
                self.shots.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                if level == "element":
                    snap["zoom"] = self.take_crop(self.st, x, y, snap["info"], f"ask-{stamp}-zoom", "element")
                elif level == "window":
                    snap["window"] = self.take_crop(self.st, x, y, snap["info"], f"ask-{stamp}-window", "window")
                d = macos.display_at(x, y, self.st.displays) or self.st.displays[0]
                snap["full"] = macos.capture_display(d, str(self.shots / f"ask-{stamp}-full.png"),
                                                     mark=(x, y) if level != "screen" else None)
                snap["screen_name"] = "MacBook screen" if d["main"] else "external screen"
                with self.st.lock:   # also make it the pinned target for get_gaze_target
                    self.st.pin = dict(x=round(x), y=round(y), t_start=time.time(), t_end=time.time(),
                                       pinned=True, crop=snap.get("zoom") or snap.get("window") or snap["full"],
                                       gaze_level=level, **snap["info"])
        except Exception as e:
            self.log("capture error:", repr(e))
        snap["ready"].set()

    # ------------------------------------------------------------- Claude
    def compose(self, text, lang, snap) -> str:
        info = snap.get("info") or {}
        level = snap.get("level", "element")
        r = snap.get("radius")
        acc = f"±{r:.0f} pt" if r else "unknown"
        if level in ("screen", "none"):
            lines = [text, "",
                     f"[gaze] I was looking somewhere on the {snap.get('screen_name', 'screen')} "
                     f"(gaze only precise enough to tell the screen, {acc}).",
                     f"[gaze] Full screenshot: {snap.get('full')}",
                     "[gaze] Work out what I mean from what I said; ask me if it's ambiguous."]
            return "\n".join(lines)
        if level == "window":
            lines = [text, "",
                     f"[gaze] I was looking at this window: {info.get('app') or '?'} › "
                     f"{info.get('window_title') or '(untitled)'} (gaze precise enough for the window, "
                     f"not a specific element, {acc}).",]
            if info.get("url"):
                lines.append(f"[gaze] URL: {info['url']}")
            lines.append(f"[gaze] Screenshots: window {snap.get('window')}, full screen {snap.get('full')} "
                         "(red ring = rough gaze point).")
            lines.append("[gaze] Work out the exact part from what I said; ask me if it's ambiguous.")
            return "\n".join(lines)
        what = info.get("title") or info.get("description") or info.get("value") or info.get("nearest_label") or ""
        where = " › ".join(p for p in [info.get("app"), info.get("window_title"),
                                        f'{info.get("role_description") or info.get("role") or "element"}'
                                        + (f' "{what[:80]}"' if what else "")] if p)
        lines = [text, "", f"[gaze] I was looking at: {where} (selected element, {acc})"]
        if info.get("url"):
            lines.append(f"[gaze] URL: {info['url']}")
        near = info.get("nearby_text") or info.get("contained_text")
        if near:
            lines.append(f'[gaze] Text there: "{near[:300]}"')
        shots = [f"close-up {snap['zoom']}" if snap.get("zoom") else None,
                 f"full screen {snap['full']}" if snap.get("full") else None]
        shots = [s for s in shots if s]
        if shots:
            lines.append(f"[gaze] Screenshots ({', '.join(shots)}); red ring = gaze point, "
                         f"webcam accuracy about ±3 cm. Spoken language: {lang or '?'}.")
        return "\n".join(lines)

    def _send_to_claude(self, text, lang):
        snap = self.snapshot
        snap["ready"].wait(6)
        msg = self.compose(text, lang, snap)
        app = self.args.target_app
        found = self.ax.call({"cmd": "focus_composer", "bundle": app}).get("result")
        if not macos.wait_front(app):       # never paste screenshots into some other app
            return self._not_sent(msg, f"{app} isn't in front")
        time.sleep(0.25)
        items = []
        if self.args.paste_images:
            items += [("image", p) for p in (snap.get("zoom"), snap.get("window"), snap.get("full")) if p]
        items.append(("text", msg))
        if not macos.paste_items(items, only_in=app):
            return self._not_sent(msg, f"{app} lost focus while pasting")
        send = self.args.auto_send and found      # message box not found: let the user check first
        if send:
            time.sleep(0.4)
            if macos.frontmost_app() != app:
                return self._not_sent(msg, f"{app} lost focus before sending")
            macos.key(macos.KEY_RETURN)
        self.hud("sent" if send else "pasted", text=text)
        self.log("sent:" if send else "pasted, not sent:", msg.splitlines()[0][:80])

    def _not_sent(self, msg, why):
        """The receiving app isn't there: keep the words on the clipboard instead."""
        from .hands import copy_to_clipboard
        copy_to_clipboard(msg)
        sound("Basso")
        self.log("not sent, copied to the clipboard:", why)
        self.hud("not_sent")

    # ------------------------------------------------------------- commands
    def _phone_command(self, text, t):
        """Commands for the iPhone. Returns a result string, or None if not one."""
        from . import iphone
        front = iphone.is_front()
        m = re.match(PHONE_OPEN, t)
        if m and (front or re.search(PHONE + r"$", t)) and not re.fullmatch(PHONE, m.group(1)):
            return iphone.open_app(m.group(1))
        if front and re.search(PHONE_HOME, t):
            return iphone.home()
        if front and re.search(PHONE_SWITCH, t):
            return iphone.app_switcher()
        if front and re.match(COMMANDS[0][1], t):          # "type ..." -> keystrokes on the phone
            parts = text.split(None, 1)
            body = parts[1].strip() if len(parts) > 1 else ""
            iphone.type_text(body)
            return f"typed {body[:40]!r} on iPhone"
        if re.search(PHONE_SHOW, t) and len(t.split()) <= 4:
            iphone.open_mirroring()
            return "iPhone Mirroring"
        return None

    def _run_command(self, text):
        snap = self.snapshot
        snap["ready"].wait(3)
        x, y, level = snap["x"], snap["y"], snap["level"]
        t = normalize(text)
        try:
            phone = self._phone_command(text, t)
        except Exception as e:
            self.log("iPhone command failed:", repr(e))
            phone = None
        if phone:
            self.log(f"command (iPhone): {phone}")
            return self.hud("done", text=phone)
        action = next((name for name, rx in COMMANDS if re.search(rx, t)), None)
        result = None
        need = {"click": "element", "double": "element", "scroll_down": "window", "scroll_up": "window",
                "focus": "window"}.get(action)
        rank = ["none", "screen", "window", "element"]
        if need and rank.index(level) < rank.index(need):
            sound("Basso")
            self.log(f"command {action} refused: gaze only {level}-level")
            self.hud("imprecise_el" if need == "element" else "imprecise_win")
            return
        if action == "type":
            parts = text.split(None, 1)
            body = parts[1].strip() if len(parts) > 1 else ""
            macos.paste_items([("text", body)])
            result = f"typed {body[:40]!r}"
        elif action == "send":
            macos.key(macos.KEY_RETURN)
            result = "pressed Return"
        elif action == "double":
            macos.click(x, y, double=True)
            result = "double-clicked"
        elif action == "click":
            result = self.ax.call({"cmd": "press", "x": x, "y": y}).get("result")
        elif action in ("scroll_down", "scroll_up"):
            big = re.search(r"\b(muito|a lot|lots|bastante|page|pagina)\b", t)
            total = (1400 if big else 500) * (1 if action == "scroll_down" else -1)
            macos.move_mouse(x, y)
            for _ in range(14):   # smooth: many small steps
                macos.scroll(total / 14)
                time.sleep(0.012)
            result = "scrolled"
        elif action == "focus":
            result = self.ax.call({"cmd": "raise", "x": x, "y": y}).get("result")
        elif action == "pin":
            self.make_pin(self.st)
            result = "pinned"
        elif action == "recenter":
            if getattr(self.st, "headptr", None) is not None:
                self.st.headptr.recenter()
                result = "pointer centred"
            else:
                self.st.ui_queue.put(("recenter", None))
                result = "recentering"
        elif action == "recalibrate":
            self.st.ui_queue.put(("calibrate", "all"))
            result = "recalibrating"
        if result:
            self.st.ui_queue.put(("ripple", (x, y, "#30d158")))
            self.log(f"command {action}: {result}")
            self.hud("done", text=result)
        else:
            sound("Basso")
            self.log(f"unknown command: {text!r}")
            self.hud("not_understood", text=text)
