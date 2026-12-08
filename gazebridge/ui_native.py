"""Native macOS interface for Gaze Bridge: menu bar item, Liquid Glass HUD pills,
full-screen calibration, camera panel and the onboarding window.

Everything here runs on the main thread (called from the Tk loop in tracker.py)."""
from __future__ import annotations

import base64
import json
import math
import os
import subprocess
import time
from pathlib import Path

import objc
import Quartz as Q
from AppKit import (
    NSApp, NSApplication, NSBackingStoreBuffered, NSBezierPath, NSBitmapImageRep, NSButton, NSColor, NSFont,
    NSImage, NSImageSymbolConfiguration, NSImageView, NSLocale, NSMakeRect, NSMenu, NSPasteboard, NSPasteboardNameDrag,
    NSMenuItem, NSPanel, NSProgressIndicator, NSScreen, NSStatusBar, NSTextField,
    NSView, NSVisualEffectView, NSWindow, NSWorkspace, NSAnimationContext, NSFontWeightSemibold,
    NSFontWeightRegular, NSFontWeightBold, NSFontWeightMedium,
)
from Foundation import NSDictionary, NSObject, NSData, NSURL

try:
    from AppKit import NSGlassEffectView
except ImportError:          # older macOS: fall back to the classic blur
    NSGlassEffectView = None

PANEL_NONACTIVATING = 1 << 7
BORDERLESS = 0
LEVEL_HUD = 1002
LEVEL_DROP = 102         # above the Dock, below macOS's drag layer (500): drags ignore windows above it
# 0 = hidden from screenshots/screen sharing (default); GAZE_GLOW_SHAREABLE=1 to capture them
SHARING = 1 if os.environ.get("GAZE_GLOW_SHAREABLE") else 0
APP_PATH = os.environ.get("GAZE_BRIDGE_APP")      # set when running as Gaze Bridge.app
LOGIN_PLIST = os.path.expanduser("~/Library/LaunchAgents/app.gazebridge.login.plist")


def login_enabled():
    return os.path.exists(LOGIN_PLIST)


def set_login(on):
    """Open Gaze Bridge.app when you log in (a per-user LaunchAgent)."""
    import plistlib
    if on and APP_PATH:
        os.makedirs(os.path.dirname(LOGIN_PLIST), exist_ok=True)
        with open(LOGIN_PLIST, "wb") as f:
            plistlib.dump({"Label": "app.gazebridge.login", "RunAtLoad": True,
                           "ProgramArguments": ["/usr/bin/open", "-a", APP_PATH]}, f)
    elif not on and os.path.exists(LOGIN_PLIST):
        os.remove(LOGIN_PLIST)


_SHARED = []          # every overlay window, so Demo Mode can switch them all at once


def share(w):
    """Register an overlay window: hidden from screen recordings unless Demo Mode is on."""
    w.setSharingType_(SHARING)
    _SHARED.append(w)


def alert(title, text):
    from AppKit import NSAlert, NSApplication
    NSApplication.sharedApplication().setActivationPolicy_(1)
    a = NSAlert.alloc().init()
    a.setMessageText_(T(title))
    a.setInformativeText_(T(text))
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    a.runModal()


def unshare(w):
    """An overlay window that is gone for good."""
    _SHARED[:] = [o for o in _SHARED if o is not w]


def set_demo(on):
    """Demo Mode: glow, wand, hints, camera and every other overlay appear in screenshots,
    screen recordings and screen sharing (normally they're only on your screen)."""
    global SHARING
    SHARING = 1 if on else 0
    for w in _SHARED:
        try:
            w.setSharingType_(SHARING)
        except Exception:
            pass


# ============================================================== strings
def ui_language() -> str:
    env = os.environ.get("GAZE_BRIDGE_LANG")
    if env:
        return env
    for lang in NSLocale.preferredLanguages():
        if str(lang).startswith("pt"):
            return "pt"
        if str(lang).startswith("en"):
            return "en"
    return "en"


S = {
    "en": dict(
        listening="Listening", listening_ai="Release to send to {ai}", listening_hand="Lower your hand to send to {ai} · 👎 cancels", listening_field="Release the pinch to write it here",
        listening_cmd="Say a command, or ask {ai} — then release ⌘",
        listening_type="Release ⌘ to write it here  ·  “ask {ai} …” asks instead", listening_win="Release ⌘ to send this window to {ai}",
        no_password="Password field", no_password_sub="Type passwords yourself — nothing was kept or sent",
        transcribing="Transcribing", transcribing_sub="On this Mac, privately", transcribing_net="With {now}", no_mic="Microphone is off", no_mic_sub="Menu bar eye → How Gaze Bridge Works… → Microphone",
        one_key="One key now: right ⌘", one_key_sub="Hold it for a command, to write, or to ask your AI",
        no_shot="No screenshot: allow Screen Recording in System Settings", no_shot_failed="The screenshot didn't work",
        sent="Sent to {ai}", pasted="Ready in {ai} — review and send",
        nothing="Nothing sent", nothing_sub="I didn't hear anything", no_lips_sub="I didn't see you talking",
        cancelled="Cancelled", done="Done", not_understood="Didn't catch that",
        imprecise_el="Not precise enough for an element", imprecise_win="Not precise enough for a window",
        imprecise_sub="Look a bit closer, or sit where you calibrated",
        model_loading="Speech isn't ready yet", model_loading_sub="It's still being downloaded. Try again soon",
        stt_getting="Getting {stt} ({size})", stt_getting_sub="{now} is used until it's here", stt_ready="Speech to text: {stt}",
        stt_failed="That speech engine isn't ready", stt_failed_sub="It needs the internet once. {now} is still used",
        stt_key="{stt} didn't accept the key", stt_key_sub="Menu → Speech to Text → API Keys", stt_net="No answer from {stt}", stt_net_sub="Nothing sent. Choose an offline one in the menu",
        stt_service="{stt} couldn't do it", stt_used_mac_key="{stt} didn't accept the key, so macOS did it",
        stt_used_mac_net="No answer from {stt}, so macOS did it", stt_used_mac_service="{stt} couldn't do it, so macOS did",
        m_stt="Speech to Text", m_offline="Offline · Stays on Your Mac", m_online="Internet · Your Voice Is Sent to Them",
        m_langs="Languages I Speak", m_langs_two="Choose one or two", m_keys="API Keys", m_needs_key="needs a key", m_getting="downloading…", m_here="downloaded",
        key_title="{stt} API key", key_text="What you say will be sent to {stt} to be written down, and they may charge you for it. The key is kept in your Keychain.",
        key_hint="Paste your key here", key_get="Get a key…", key_save="Save", key_cancel="Cancel", key_remove="Remove Key",
        mic_error="Microphone unavailable", error="Something went wrong", error_sub="Details are in the log",
        closer="Come a little closer", closer_sub="Precision is best at your calibrated distance",
        back="Sit back a little", back_sub="You're closer than when you calibrated",
        usual="Back to your usual spot", usual_sub="Your head drifted from where you calibrated",
        thinking="Working out what you mean", thinking_sub="{ai} reads this window's buttons and fields",
        confirm_click="Click “{what}”?", confirm_type="Write “{what}”?",
        confirm_hand="👍 or tap right ⌘ to do it  ·  👎 cancels",
        confirm_sub="Tap right ⌘ to do it  ·  or hold it and say “yes”",
        changed="Not done", changed_sub="The window changed. Say it again",
        not_running="{ai} isn't open — message copied",
        not_running_sub="Start it in Terminal, then try again or paste",
        asking="{ai} is waiting for your answer", asking_sub="Answer it first. Your message is on the clipboard",
        ai_chosen="Talking to {ai}", m_ai="Talk to {ai}", m_ai_none="No AI app found", terminal="Terminal",
        m_mcp="Let AI Tools See What You Look At", m_mcp_other="Other Tools",
        mcp_copied="Setup copied", mcp_copied_sub="Paste it in Terminal, or in your tool's MCP settings",
        m_eyes="Eye Control", eyes_on="Eye Control on", eyes_off="Eye Control off",
        eyes_off_sub="Your voice now acts on what's under the pointer",
        m_voice_only="Voice only — camera off", m_hands_only="Following your hand",
        m_following="Following your gaze", m_paused="Paused", m_screen="Screen", m_precision="Precision",
        lv_element="element", lv_window="window", lv_screen="screen", lv_none="—",
        m_cmd="Hold right ⌘: a command, or ask your AI", m_signs="Hand Signs: 🤙 👍 👎 ✋", m_lips="🤙 Only When My Lips Move",
        m_glow="Show Gaze Glow", m_follow="Glow Follows Your Eyes", m_head="Head Helps Move the Pointer", m_bold="Bolder Element Selection", m_hints="Show Hints", m_cursor="Pointer Follows Gaze",
        m_scroll="Scroll by Looking at Edges", m_recenter="Recenter", m_recal="Recalibrate…", m_quick="Quick Calibration", m_cal="Calibration",
        m_over="Start Over", m_erase="Erase All Calibration and Begin Again",
        quick_title="Quick calibration", quick_intro="Stay as you are and look at 5 dots.   Esc cancels.",
        covered="The camera sees only black", covered_sub="Open its cover, or turn on a light",
        dark="It's too dark", dark_sub="Turn on a light in front of you",
        backlit="Too much light behind you", backlit_sub="Close the curtain, or turn away from the window",
        glare="Your glasses reflect the light", glare_sub="Tilt the screen a little, or move the lamp",
        unclear="Your eyes are hard to see", unclear_sub="Add light on your face, or wipe the camera",
        far="You're far from the camera", far_sub="Come closer, so it can see your eyes",
        too_high="Your head is out of the picture", too_high_sub="Tilt the screen back, or sit lower",
        edge="You're half out of the picture", edge_sub="Move to the middle, in front of the camera",
        unseen="I can't see you", unseen_sub="Tilt the screen, or turn the camera to your face",
        slow="Tracking is slow", slow_sub="Close a heavy app, or add some light",
        moving="You're moving", moving_sub="Stand or sit still for a moment to be precise",
        cal_soon="Calibration starts in a moment.   Esc cancels.",
        listening_choice="Say the name or its number", listening_list="Say one name, or several",
        listening_date="Say a day, like “next Friday”", listening_time="Say a time, like “half past two”",
        listening_datetime="Say a day and time, like “tomorrow at 3 pm”", listening_month="Say a month, like “March 2027”",
        listening_week="Say “next week” or a week number", listening_number="Say a number, more or less",
        listening_color="Say a colour", listening_file="Say part of the file's name", list_done="Done",
        went_back="Back", went_forward="Forward", no_back="Nothing to go back to", no_forward="Nothing to go forward to",
        no_desktop="No desktop on that side", no_desktop_sub="Add one in Mission Control: ⌃↑, then +",
        undone="Undone", no_undo="Can't undo that", no_undo_sub="Change it back by hand",
        not_set="It didn't take that", not_set_sub="This field may not allow that value",
        find_file="Pick your file", find_file_sub="Pinch it, then Open", say_hour="And at what time?",
        say_hour_sub="Pinch the hour, or hold and say it", listening_switch="Say on or off",
        listening_slider="Say a number, more or less", more_options="More…",
        no_option="That's not on the list", no_option_sub="Say a name or number, or pinch one",
        sel_say_replace="Replace by voice", sel_copy="Copy", sel_cut="Cut", sel_paste="Paste", sel_delete="Delete", sel_search="Search with Google",
        sel_translate="Translate with {ai}", sel_ask="Ask {ai}", sel_more="More…", ask_translate="Translate this into English.",
        listening_selection="Say the new words, or “make it shorter”", listening_read="Ask {ai} about it, or say “copy”",
        listening_replace="Say the new words, then pause", listening_ask="Ask {ai} about it, then pause",
        not_there="Couldn't find that here", not_there_sub="Nothing was changed", read_only="This text can't be changed",
        next_field="Next field", last_field="That was the last field", last_field_sub="Pinch the button to send the form",
        offer_far="New position?", offer="Sitting differently?", offer_sub="Keep looking here for a quick calibration", offer_tap="Keep looking here, or tap right ⌘, for a quick calibration", offer_thumb="Keep looking here, or show 👍, for a quick calibration",
        m_demo="Demo Mode (Show in Recordings)", m_login="Open at Login",
        m_turn_off="Turn Off Camera", m_turn_on="Turn On Camera", m_off="Camera off — voice keys still work", m_cmd_mouse="Hold right ⌘ to write in a field, or ask about a window",
        camera_off="Camera off", camera_off_sub="Hold right ⌘ to write in a field, or ask about the window under the mouse",
        cam_denied="No camera access", cam_denied_sub="Allow Gaze Bridge in System Settings → Privacy & Security → Camera",
        cam_missing="No camera found", cam_missing_sub="Connect a webcam and it starts by itself",
        not_sent="Not sent — message copied", not_sent_sub="Open the app you talk to and paste it there",
        camera_on="Camera on",
        m_settings="Settings", m_version="Version", m_cam_pick="Camera", m_mic_pick="Microphone", m_auto="Automatic",
        cam_moved="Camera changed", cam_moved_sub="Recalibrate, so it knows where this one sits",
        already="Gaze Bridge is already running", already_sub="Another copy is open, maybe in another user's account. Quit it, then open this one.",
        m_camera="Show Camera", m_howto="How Gaze Bridge Works…", m_pause="Pause Tracking",
        m_quit="Quit Gaze Bridge",
        cal_title="Calibration", cal_intro="Keep your head still and move only your eyes.",
        cal_intro2="Look at each dot until it fades.   Esc cancels.",
        cal_recenter="Look at the dot", cal_switch="Now this screen",
        cal_switch_sub="Turn your head to it, then move only your eyes",
        cal_done="Calibrated", cal_failed="Calibration didn't work",
        cal_failed_sub="Make sure your face is visible and well lit",
        camera="Camera",
        write_title="Write in the air", write_sub="Pinch to draw  ·  release ⇧ to type it",
        reading="Reading your handwriting", typed="Typed", ink_empty="Nothing written",
        ink_empty_sub="Pinch thumb and index finger to put the pen down",
        ink_unreadable="Couldn't read that", ink_unreadable_sub="Try bigger letters, one word at a time",
        phone="On your iPhone's clipboard", phone_sub="Paste it on your phone",
        phone_nothing="Nothing to copy yet", phone_nothing_sub="Look at something on the Mac first",
        gestures_on="Hand Control on", gestures_sub="Point = wand  ·  pinch = click  ·  ✌️ = scroll  ·  palm = pause  ·  👍 = Return",
        gestures_off="Hand Control off", phone_on="Phone glance on",
        phone_on_sub="Look down at your phone to copy what you were reading",
        phone_off="Phone glance off", needs_cal="Calibrate first",
        paused="Paused", paused_sub="Show your open palm again to resume", resumed="Tracking again",
        clicked="Clicked", no_hands="Hand tracking unavailable",
        m_write="Write in the Air (Hold Right ⇧)", m_lab="Experimental", m_x_other="iPhone and More", m_gestures="Hand Control",
        m_phone="Glance at Phone to Copy",
        m_desk="Show Desk View", desk_view="Desk View",
        demo_on="Demo Mode on", demo_on_sub="The glow, wand, hints and camera now show in recordings",
        demo_off="Demo Mode off", demo_off_sub="Overlays are only on your screen again",
        desk_none="No Desk View camera", desk_none_sub="Use your iPhone as the Mac's webcam (Continuity Camera)",
        m_guide="Gesture Guide", m_all="All Gestures and Voice Commands…", m_coach="Show Hand Guide",
        pose_wand="Wand", pose_grab="Dragging", pose_talk="Listening", pose_press="Click… hold to drag or talk", pose_pinch="Pinch", pose_palm="Open palm", pose_vee="Two fingers",
        pose_point="Pointing", pose_fist="Fist", pose_call="Talking to your AI", pose_hand="Hand", pose_none="Hand",
        hand_none="Hand not in view", hand_ok="Tracking well",
        hint_raise="Raise your hand in front of the camera", hint_right="Move your hand a little right",
        hint_left="Move your hand a little left", hint_lower="Lower your hand a little",
        hint_higher="Raise your hand a little", hint_closer="Move a little closer",
        hint_further="Move your hand back a little", hint_whole="Show your whole hand, palm to the camera",
        hint_away_face="Keep your hand away from your face",
        g_point="☝️  Point — wand: the pointer follows your hand",
        g_drag="🤏  Wand + quick pinch — click (twice = double click)  ·  hold 1 s — drag",
        g_talk="🎙  Wand + pinch and hold a field, list or slider — speak, let go",
        g_tap="🤏  Quick pinch — click what your eyes selected",
        g_palm="✋  Open hand, still for 1 s — pause / resume",
        g_call="🤙  Call me, held up — talk to your AI",
        g_thumb="👍  Thumbs up — next field, Return, or yes",
        g_vee="✌️  Two fingers up or down — scroll (also leaves the wand)",
        g_down="👎  Thumbs down — undo, or no",
        g_flick="✌️  Two fingers flicked left / right — back / forward",
        g_swipe="✋  Open hand, swipe left / right — change desktop",
        g_drop="📲  Drag onto “Send to iPhone” — AirDrop",
        g_write="✍️  Hold right ⇧ and pinch — write in the air",
        drop_title="Send to iPhone", drop_sub="Drop here · AirDrop",
        airdrop="AirDrop", airdrop_sub="Pick your iPhone", airdrop_fail="AirDrop isn't available",
        m_airdrop="Show iPhone Drop Spot",
        wand_on="Wand", wand_sub="Point to move  ·  quick pinch = click  ·  hold 1 s = drag", wand_off="Wand off",
        m_open_iphone="Open iPhone Mirroring", m_touch="Touch iPhone in the Air",
        m_phone_mirror="Glance at Phone Opens Mirroring",
        mirroring="iPhone Mirroring", mirroring_sub="Your iPhone, on the Mac",
        touch_on="Air touch on your iPhone", touch_sub="Pinch to tap  ·  pinch and move to swipe",
        touch_off="Air touch off", mirror_glance_on="Glance opens iPhone Mirroring",
        mirror_glance_sub="Look down at your phone to bring it up here",
        mirror_glance_off="Glance won't open Mirroring",
    ),
    "pt": dict(
        listening="A ouvir", listening_ai="Solte para enviar para {ai}", listening_hand="Baixe a mão para enviar para {ai} · 👎 cancela", listening_field="Abra os dedos para escrever aqui",
        listening_cmd="Diga um comando ou pergunte ao {ai} — depois solte o ⌘",
        listening_type="Solte o ⌘ para escrever aqui  ·  “pergunta ao {ai} …” pergunta", listening_win="Solte o ⌘ para enviar esta janela para {ai}",
        no_password="Campo de palavra-passe", no_password_sub="Escreva as palavras-passe à mão — nada foi guardado nem enviado",
        transcribing="A transcrever", transcribing_sub="Neste Mac, em privado", transcribing_net="Com {now}", no_mic="Microfone desligado", no_mic_sub="Olho na barra de menus → Como funciona… → Microfone",
        one_key="Agora é só uma tecla: ⌘ direito", one_key_sub="Segure para um comando, escrever ou falar com a IA",
        no_shot="Sem captura: permita a Gravação do ecrã nas Definições do Sistema", no_shot_failed="A captura de ecrã falhou",
        sent="Enviado para {ai}", pasted="Pronto em {ai} — reveja e envie",
        nothing="Nada enviado", nothing_sub="Não ouvi nada", no_lips_sub="Não vi os lábios a mexer",
        cancelled="Cancelado", done="Feito", not_understood="Não percebi",
        imprecise_el="Sem precisão para um elemento", imprecise_win="Sem precisão para uma janela",
        imprecise_sub="Olhe mais de perto ou sente-se onde calibrou",
        model_loading="A voz ainda não está pronta", model_loading_sub="Ainda está a ser descarregada. Tente daqui a pouco",
        stt_getting="A obter {stt} ({size})", stt_getting_sub="Até lá, é usado: {now}", stt_ready="Voz para texto: {stt}",
        stt_failed="Esse motor de voz não está pronto", stt_failed_sub="Precisa da internet uma vez. Continua: {now}",
        stt_key="{stt} não aceitou a chave", stt_key_sub="Menu → Voz para texto → Chaves de API", stt_net="Sem resposta de {stt}", stt_net_sub="Nada enviado. Escolha um offline no menu",
        stt_service="{stt} não conseguiu", stt_used_mac_key="{stt} não aceitou a chave; foi usado o macOS",
        stt_used_mac_net="Sem resposta de {stt}; foi usado o macOS", stt_used_mac_service="{stt} não conseguiu; foi usado o macOS",
        m_stt="Voz para texto", m_offline="Offline · Fica no seu Mac", m_online="Internet · A sua voz é enviada",
        m_langs="Línguas que falo", m_langs_two="Escolha uma ou duas", m_keys="Chaves de API", m_needs_key="precisa de chave", m_getting="a descarregar…", m_here="descarregado",
        key_title="Chave de API de {stt}", key_text="O que disser será enviado para {stt} para ser escrito, e pode ter custos. A chave fica no Porta-chaves.",
        key_hint="Cole aqui a sua chave", key_get="Obter uma chave…", key_save="Guardar", key_cancel="Cancelar", key_remove="Remover chave",
        mic_error="Microfone indisponível", error="Algo correu mal", error_sub="Os detalhes estão no registo",
        closer="Aproxime-se um pouco", closer_sub="A precisão é melhor à distância da calibração",
        back="Afaste-se um pouco", back_sub="Está mais perto do que na calibração",
        usual="Volte à posição habitual", usual_sub="A cabeça afastou-se de onde calibrou",
        thinking="A perceber o que quer", thinking_sub="{ai} lê os botões e campos desta janela",
        confirm_click="Clicar em “{what}”?", confirm_type="Escrever “{what}”?",
        confirm_hand="👍 ou toque em ⌘ direito para fazer  ·  👎 cancela",
        confirm_sub="Toque no ⌘ direito para fazer  ·  ou mantenha-o e diga “sim”",
        changed="Não foi feito", changed_sub="A janela mudou. Diga outra vez",
        not_running="{ai} não está aberto — mensagem copiada",
        not_running_sub="Abra-o no Terminal e tente de novo, ou cole",
        asking="{ai} está à espera da sua resposta", asking_sub="Responda primeiro. A mensagem está na área de transferência",
        ai_chosen="A falar com {ai}", m_ai="Falar com {ai}", m_ai_none="Nenhuma app de IA encontrada", terminal="Terminal",
        m_mcp="Mostrar às ferramentas de IA o que vê", m_mcp_other="Outras ferramentas",
        mcp_copied="Configuração copiada", mcp_copied_sub="Cole no Terminal ou nas definições MCP da ferramenta",
        m_eyes="Controlo com os olhos", eyes_on="Controlo com os olhos ligado", eyes_off="Controlo com os olhos desligado",
        eyes_off_sub="A voz passa a agir no que está debaixo do ponteiro",
        m_voice_only="Só voz — câmara desligada", m_hands_only="A seguir a mão",
        m_following="A seguir o olhar", m_paused="Em pausa", m_screen="Ecrã", m_precision="Precisão",
        lv_element="elemento", lv_window="janela", lv_screen="ecrã", lv_none="—",
        m_cmd="Segure o ⌘ direito: um comando, ou pergunte à IA", m_signs="Sinais com a mão: 🤙 👍 👎 ✋", m_lips="🤙 Só quando mexo os lábios",
        m_glow="Mostrar brilho do olhar", m_follow="Brilho segue os olhos", m_head="A cabeça ajuda a mover o ponteiro", m_bold="Seleção de elementos mais ousada", m_hints="Mostrar dicas", m_cursor="Ponteiro segue o olhar",
        m_scroll="Deslocar ao olhar para as margens", m_recenter="Recentrar", m_recal="Recalibrar…", m_quick="Calibração rápida", m_cal="Calibração",
        m_over="Começar do zero", m_erase="Apagar toda a calibração e recomeçar",
        quick_title="Calibração rápida", quick_intro="Fique como está e olhe para 5 pontos.   Esc cancela.",
        covered="A câmara só vê preto", covered_sub="Abra a tampa ou acenda uma luz",
        dark="Está demasiado escuro", dark_sub="Acenda uma luz à sua frente",
        backlit="Há demasiada luz atrás de si", backlit_sub="Feche a cortina ou vire-se da janela",
        glare="Os óculos refletem a luz", glare_sub="Incline um pouco o ecrã ou mova o candeeiro",
        unclear="Os olhos veem-se mal", unclear_sub="Ilumine a cara ou limpe a câmara",
        far="Está longe da câmara", far_sub="Aproxime-se, para ela ver os olhos",
        too_high="A cabeça está fora da imagem", too_high_sub="Incline o ecrã para trás ou sente-se mais baixo",
        edge="Está meio fora da imagem", edge_sub="Fique ao centro, em frente à câmara",
        unseen="Não consigo ver a sua cara", unseen_sub="Incline o ecrã ou vire a câmara para si",
        slow="O seguimento está lento", slow_sub="Feche uma app pesada ou dê mais luz",
        moving="Está em movimento", moving_sub="Pare um momento para ser preciso",
        cal_soon="A calibração começa já a seguir.   Esc cancela.",
        listening_choice="Diga o nome ou o número", listening_list="Diga um nome, ou vários",
        listening_date="Diga um dia, como “sexta-feira”", listening_time="Diga as horas, como “três e meia”",
        listening_datetime="Diga o dia e a hora, como “amanhã às 15h”", listening_month="Diga um mês, como “março de 2027”",
        listening_week="Diga “próxima semana” ou o número da semana", listening_number="Diga um número, mais ou menos",
        listening_color="Diga uma cor", listening_file="Diga parte do nome do ficheiro", list_done="Concluído",
        went_back="Atrás", went_forward="Avançar", no_back="Não há nada atrás", no_forward="Não há nada à frente",
        no_desktop="Não há secretária desse lado", no_desktop_sub="Adicione uma no Mission Control: ⌃↑ e depois +",
        undone="Desfeito", no_undo="Não dá para desfazer", no_undo_sub="Volte a mudar à mão",
        not_set="Não foi aceite", not_set_sub="Este campo pode não permitir esse valor",
        find_file="Escolha o ficheiro", find_file_sub="Aponte, junte os dedos e depois Abrir", say_hour="E a que horas?",
        say_hour_sub="Escolha a hora, ou segure e diga", listening_switch="Diga ligar ou desligar",
        listening_slider="Diga um número, mais ou menos", more_options="Mais…",
        no_option="Isso não está na lista", no_option_sub="Diga um nome ou número, ou aponte e junte os dedos",
        sel_say_replace="Substituir por voz", sel_copy="Copiar", sel_cut="Cortar", sel_paste="Colar", sel_delete="Apagar", sel_search="Pesquisar no Google",
        sel_translate="Traduzir com {ai}", sel_ask="Perguntar a {ai}", sel_more="Mais…", ask_translate="Traduz isto para português.",
        listening_selection="Diga as novas palavras, ou “torna mais curto”", listening_read="Pergunte a {ai}, ou diga “copia”",
        listening_replace="Diga as novas palavras e faça uma pausa", listening_ask="Pergunte a {ai} e faça uma pausa",
        not_there="Não encontrei isso aqui", not_there_sub="Nada foi alterado", read_only="Este texto não se pode alterar",
        next_field="Campo seguinte", last_field="Era o último campo", last_field_sub="Use o botão para enviar o formulário",
        offer_far="Nova posição?", offer="Está sentado de outra forma?", offer_sub="Continue a olhar para aqui para uma calibração rápida", offer_tap="Olhe para aqui, ou toque em ⌘ direito, para calibrar depressa", offer_thumb="Continue a olhar para aqui, ou mostre 👍, para uma calibração rápida",
        m_demo="Modo demo (aparece nas gravações)", m_login="Abrir ao iniciar sessão",
        m_turn_off="Desligar câmara", m_turn_on="Ligar câmara", m_off="Câmara desligada — a voz funciona", m_cmd_mouse="Segure o ⌘ direito para escrever num campo ou perguntar sobre uma janela",
        camera_off="Câmara desligada", camera_off_sub="Segure ⌘ direito para escrever, ou perguntar sobre a janela sob o rato",
        cam_denied="Sem acesso à câmara", cam_denied_sub="Permita o Gaze Bridge em Definições do Sistema → Privacidade e segurança → Câmara",
        cam_missing="Nenhuma câmara encontrada", cam_missing_sub="Ligue uma webcam e começa sozinho",
        not_sent="Não enviado — mensagem copiada", not_sent_sub="Abra a app com que fala e cole lá",
        camera_on="Câmara ligada",
        m_settings="Definições", m_version="Versão", m_cam_pick="Câmara", m_mic_pick="Microfone", m_auto="Automático",
        cam_moved="Câmara mudada", cam_moved_sub="Calibre de novo, para saber onde esta está",
        already="O Gaze Bridge já está aberto", already_sub="Há outra cópia aberta, talvez na conta de outro utilizador. Feche-a e abra esta.",
        m_camera="Mostrar câmara", m_howto="Como funciona o Gaze Bridge…", m_pause="Pausar",
        m_quit="Sair do Gaze Bridge",
        cal_title="Calibração", cal_intro="Mantenha a cabeça quieta e mova só os olhos.",
        cal_intro2="Olhe para cada ponto até desaparecer.   Esc cancela.",
        cal_recenter="Olhe para o ponto", cal_switch="Agora este ecrã",
        cal_switch_sub="Vire a cabeça para ele e depois mova só os olhos",
        cal_done="Calibrado", cal_failed="A calibração não resultou",
        cal_failed_sub="Confirme que a cara está visível e bem iluminada",
        camera="Câmara",
        write_title="Escreva no ar", write_sub="Junte os dedos para desenhar  ·  solte o ⇧ para escrever",
        reading="A ler a sua letra", typed="Escrito", ink_empty="Nada escrito",
        ink_empty_sub="Junte o polegar e o indicador para pousar a caneta",
        ink_unreadable="Não consegui ler", ink_unreadable_sub="Letras maiores, uma palavra de cada vez",
        phone="Na área de transferência do iPhone", phone_sub="Cole no telemóvel",
        phone_nothing="Ainda nada para copiar", phone_nothing_sub="Olhe primeiro para algo no Mac",
        gestures_on="Controlo com a mão ligado", gestures_sub="Apontar = varinha  ·  pinça = clicar  ·  ✌️ = deslocar  ·  palma = pausa  ·  👍 = Enter",
        gestures_off="Controlo com a mão desligado", phone_on="Olhar para o telemóvel ativo",
        phone_on_sub="Olhe para o telemóvel para copiar o que estava a ler",
        phone_off="Olhar para o telemóvel desativado", needs_cal="Calibre primeiro",
        paused="Em pausa", paused_sub="Mostre de novo a palma da mão para retomar", resumed="A seguir de novo",
        clicked="Clicado", no_hands="Seguimento das mãos indisponível",
        m_write="Escrever no ar (manter ⇧ direito)", m_lab="Experimental", m_x_other="iPhone e mais", m_gestures="Controlo com a mão",
        m_phone="Olhar para o telemóvel copia",
        m_desk="Mostrar vista da secretária", desk_view="Vista da secretária",
        demo_on="Modo demo ligado", demo_on_sub="O brilho, a varinha, as dicas e a câmara aparecem nas gravações",
        demo_off="Modo demo desligado", demo_off_sub="As camadas voltam a aparecer só no seu ecrã",
        desk_none="Sem câmara de vista da secretária", desk_none_sub="Use o iPhone como câmara do Mac (Câmara de Continuidade)",
        m_guide="Guia de gestos", m_all="Todos os gestos e comandos de voz…", m_coach="Mostrar guia da mão",
        pose_wand="Varinha", pose_grab="A arrastar", pose_talk="A ouvir", pose_press="Clique… mantenha para arrastar ou falar", pose_pinch="Pinça", pose_palm="Palma aberta", pose_vee="Dois dedos",
        pose_point="A apontar", pose_fist="Punho", pose_call="A falar com a IA", pose_hand="Mão", pose_none="Mão",
        hand_none="Mão fora de vista", hand_ok="A seguir bem",
        hint_raise="Levante a mão à frente da câmara", hint_right="Mova a mão um pouco para a direita",
        hint_left="Mova a mão um pouco para a esquerda", hint_lower="Baixe um pouco a mão",
        hint_higher="Levante um pouco a mão", hint_closer="Aproxime-se um pouco",
        hint_further="Afaste um pouco a mão", hint_whole="Mostre a mão inteira, palma para a câmara",
        hint_away_face="Afaste a mão da cara",
        g_point="☝️  Apontar — varinha: o ponteiro segue a mão",
        g_drag="🤏  Varinha + pinça rápida — clique (duas = duplo clique)  ·  1 s — arrastar",
        g_talk="🎙  Varinha + pinça mantida num campo, lista ou cursor — fale, solte",
        g_tap="🤏  Pinça rápida — clicar no que os olhos selecionaram",
        g_palm="✋  Mão aberta, parada 1 s — pausar / retomar",
        g_call="🤙  Sinal de telefone, mantido — falar com a IA",
        g_thumb="👍  Polegar para cima — campo seguinte, Enter ou sim",
        g_vee="✌️  Dois dedos para cima ou baixo — deslocar (também sai da varinha)",
        g_down="👎  Polegar para baixo — desfazer, ou não",
        g_flick="✌️  Dois dedos, gesto rápido à esquerda / direita — atrás / avançar",
        g_swipe="✋  Mão aberta, varrer à esquerda / direita — mudar de secretária",
        g_drop="📲  Arrastar para “Enviar para o iPhone” — AirDrop",
        g_write="✍️  Manter ⇧ direito e fazer pinça — escrever no ar",
        drop_title="Enviar para o iPhone", drop_sub="Largue aqui · AirDrop",
        airdrop="AirDrop", airdrop_sub="Escolha o seu iPhone", airdrop_fail="AirDrop indisponível",
        m_airdrop="Mostrar zona de envio para o iPhone",
        wand_on="Varinha", wand_sub="Aponte para mover  ·  pinça rápida = clique  ·  1 s = arrastar", wand_off="Varinha desligada",
        m_open_iphone="Abrir Espelhamento do iPhone", m_touch="Tocar no iPhone no ar",
        m_phone_mirror="Olhar para o telemóvel abre o espelhamento",
        mirroring="Espelhamento do iPhone", mirroring_sub="O seu iPhone, no Mac",
        touch_on="Toque no ar no iPhone", touch_sub="Pinça para tocar  ·  pinça e mova para deslizar",
        touch_off="Toque no ar desligado", mirror_glance_on="Olhar abre o espelhamento",
        mirror_glance_sub="Olhe para o telemóvel para o trazer para aqui",
        mirror_glance_off="Olhar já não abre o espelhamento",
    ),
}


def T(key):
    return S.get(ui_language(), S["en"]).get(key, S["en"].get(key, key))


# ============================================================== helpers
def color(hex_color, alpha=1.0):
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def symbol(name, size=22, weight=NSFontWeightSemibold, colors=None):
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if img is None:
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("circle", None)
    cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, weight)
    if colors:
        cfg = cfg.configurationByApplyingConfiguration_(
            NSImageSymbolConfiguration.configurationWithPaletteColors_(colors))
    return img.imageWithSymbolConfiguration_(cfg)


def symbol_png_data_uri(name, size=64, colors=("#0a84ff",)):
    img = symbol(name, size, NSFontWeightRegular, [color(c) for c in colors])
    tiff = img.TIFFRepresentation()
    rep = NSBitmapImageRep.imageRepWithData_(tiff)
    png = rep.representationUsingType_properties_(4, {})   # NSBitmapImageFileTypePNG
    return "data:image/png;base64," + base64.b64encode(bytes(png)).decode()


def label(text, size, weight, col=None):
    t = NSTextField.labelWithString_(text)
    t.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
    t.setTextColor_(col or NSColor.labelColor())
    t.setLineBreakMode_(4)   # truncate tail
    return t


def glass_view(frame, radius):
    """A Liquid Glass capsule on macOS 26+, a HUD blur before that."""
    if NSGlassEffectView is not None:
        v = NSGlassEffectView.alloc().initWithFrame_(frame)
        try:
            v.setCornerRadius_(radius)
        except Exception:
            pass
        return v, v
    v = NSVisualEffectView.alloc().initWithFrame_(frame)
    v.setMaterial_(13)        # HUD window
    v.setBlendingMode_(0)     # behind window
    v.setState_(1)            # always active
    v.setWantsLayer_(True)
    v.layer().setCornerRadius_(radius)
    v.layer().setMasksToBounds_(True)
    return v, v


def active_display(st):
    ds = st.displays
    return next((d for d in ds if d["id"] == st.screen), next((d for d in ds if d["main"]), ds[0]))


def cocoa_rect(d_main_h, x, y, w, h):
    """global top-left (Quartz) -> Cocoa bottom-left rect"""
    return ((x, d_main_h - y - h), (w, h))


# ============================================================== HUD pill
class Pill:
    """A floating capsule like the system's own HUDs: icon, title, subtitle and an
    optional live level meter or spinner. Never takes focus, never in screenshots."""

    H = 62

    def __init__(self, main_h, anchor="top"):
        self.main_h, self.anchor = main_h, anchor
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 340, self.H), BORDERLESS | PANEL_NONACTIVATING, NSBackingStoreBuffered, False)
        p.setLevel_(LEVEL_HUD)
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setIgnoresMouseEvents_(True)
        p.setCollectionBehavior_(1 | 16 | 256)
        share(p)
        p.setHidesOnDeactivate_(False)
        p.setFloatingPanel_(True)
        p.setLevel_(LEVEL_HUD)             # "floating" lowered it: an open menu would cover the pill
        p.setAlphaValue_(0.0)
        self.panel = p

        self.glass, content = glass_view(NSMakeRect(0, 0, 340, self.H), self.H / 2)
        host = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 340, self.H))
        self.icon = NSImageView.alloc().initWithFrame_(NSMakeRect(16, 15, 32, 32))
        self.title = label("", 14, NSFontWeightSemibold)
        self.sub = label("", 11.5, NSFontWeightRegular, NSColor.secondaryLabelColor())
        for v in (self.icon, self.title, self.sub):
            host.addSubview_(v)
        self.spinner = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(0, 21, 20, 20))
        self.spinner.setStyle_(1)          # spinning
        self.spinner.setControlSize_(1)    # small
        self.spinner.setDisplayedWhenStopped_(False)
        host.addSubview_(self.spinner)
        self.meter = NSView.alloc().initWithFrame_(NSMakeRect(0, 19, 46, 24))
        self.meter.setWantsLayer_(True)
        self.bars = []
        for i in range(6):
            b = Q.CALayer.layer()
            b.setCornerRadius_(1.5)
            b.setFrame_(((i * 8, 9), (4, 6)))
            self.meter.layer().addSublayer_(b)
            self.bars.append(b)
        host.addSubview_(self.meter)
        self.meter.setHidden_(True)
        if NSGlassEffectView is not None:
            self.glass.setContentView_(host)
            p.setContentView_(self.glass)
        else:
            self.glass.addSubview_(host)
            p.setContentView_(self.glass)
        self.host = host
        self.hide_at = None
        self.visible = False
        self.phase = 0.0

    def move(self, near):
        if near and self.visible:
            size = self.panel.frame().size
            NSAnimationContext.beginGrouping()             # replaces the one still sliding it in
            NSAnimationContext.currentContext().setDuration_(0.15)
            self.panel.animator().setFrame_display_(cocoa_rect(self.main_h, *self._beside(*near, size.width), size.width, size.height), True)
            NSAnimationContext.endGrouping()

    def _beside(self, d, f, w):
        """Just under a control, above it if there's no room, else along the bottom of the screen."""
        x = min(max(f[0] + f[2] / 2 - w / 2, d["x"] + 12), d["x"] + d["w"] - w - 12)
        under, above = f[1] + f[3] + 12, f[1] - self.H - 12
        return x, under if under + self.H < d["y"] + d["h"] - 8 else above if above > d["y"] + 30 else d["y"] + d["h"] - self.H - 24

    def show(self, d, icon, tint, title, subtitle="", accessory=None, hide_after=None, near=None):
        """accessory: None | 'meter' | 'spinner'. near: (display, frame) to show it beside"""
        self.icon.setImage_(symbol(icon, 24, NSFontWeightSemibold, [color(tint)]))
        self.title.setStringValue_(title)
        self.sub.setStringValue_(subtitle or "")
        self.title.sizeToFit()
        self.sub.sizeToFit()
        text_w = max(self.title.frame().size.width, self.sub.frame().size.width)
        acc_w = 58 if accessory == "meter" else 34 if accessory == "spinner" else 0
        w = int(min(max(60 + text_w + acc_w + 26, 220), 560))
        h = self.H
        if subtitle:
            self.title.setFrame_(NSMakeRect(58, 31, w - 58 - acc_w - 18, 19))
            self.sub.setFrame_(NSMakeRect(58, 13, w - 58 - acc_w - 18, 16))
            self.sub.setHidden_(False)
        else:
            self.title.setFrame_(NSMakeRect(58, 21, w - 58 - acc_w - 18, 20))
            self.sub.setHidden_(True)
        self.meter.setHidden_(accessory != "meter")
        if accessory == "meter":
            self.meter.setFrameOrigin_((w - 22 - 46, 19))
            for b in self.bars:
                b.setBackgroundColor_(color(tint, 0.9).CGColor())
        if accessory == "spinner":
            self.spinner.setFrameOrigin_((w - 22 - 20, 21))
            self.spinner.startAnimation_(None)
        else:
            self.spinner.stopAnimation_(None)
        self.host.setFrameSize_((w, h))
        self.glass.setFrameSize_((w, h))

        x = d["x"] + d["w"] / 2 - w / 2
        y = d["y"] + {"top": 42, "top2": 42 + self.H + 10}.get(self.anchor, d["h"] - h - 96)
        if near:
            x, y = self._beside(*near, w)
        target = cocoa_rect(self.main_h, x, y, w, h)
        if not self.visible:
            start = ((target[0][0], target[0][1] + (8 if self.anchor.startswith("top") else -8)), target[1])
            self.panel.setFrame_display_(start, True)
            self.panel.orderFrontRegardless()
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(0.22)
            self.panel.animator().setFrame_display_(target, True)
            self.panel.animator().setAlphaValue_(1.0)
            NSAnimationContext.endGrouping()
        else:
            self.panel.setFrame_display_(target, True)
        self.panel.invalidateShadow()
        self.visible = True
        self.hide_at = time.time() + hide_after if hide_after else None

    def set_level(self, level):
        """Animate the meter bars from a mic RMS level."""
        if self.meter.isHidden():
            return
        self.phase += 0.35
        v = min(1.0, (level or 0) * 18)
        Q.CATransaction.begin()
        Q.CATransaction.setAnimationDuration_(0.08)
        for i, b in enumerate(self.bars):
            wob = 0.55 + 0.45 * math.sin(self.phase + i * 1.1)
            hgt = 4 + 20 * v * wob
            b.setFrame_(((i * 8, 12 - hgt / 2), (4, hgt)))
        Q.CATransaction.commit()

    def hide(self):
        if not self.visible:
            return
        self.visible = False
        self.spinner.stopAnimation_(None)
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.25)
        self.panel.animator().setAlphaValue_(0.0)
        NSAnimationContext.endGrouping()

    def tick(self):
        if self.hide_at and time.time() > self.hide_at:
            self.hide_at = None
            self.hide()


# ============================================================== controls you hold
def overlay_panel(frame, level=LEVEL_HUD, click_through=True):
    p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, BORDERLESS | PANEL_NONACTIVATING, NSBackingStoreBuffered, False)
    p.setOpaque_(False)
    p.setBackgroundColor_(NSColor.clearColor())
    p.setIgnoresMouseEvents_(click_through)
    p.setCollectionBehavior_(1 | 16 | 256)
    share(p)
    p.setHidesOnDeactivate_(False)
    p.setFloatingPanel_(True)
    p.setLevel_(level)                     # last: "floating" lowers it, and menus would cover it
    p.setHasShadow_(False)
    return p


class FieldOutline:
    """A coloured outline around the control you're holding: purple when it's reached, red and
    moving with your voice while it listens, then the colour of the answer."""
    PAD = 14

    def __init__(self, main_h):
        self.main_h, self.visible, self.panel = main_h, False, overlay_panel(NSMakeRect(0, 0, 100, 40))
        v = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 40))
        v.setWantsLayer_(True)
        self.ring = Q.CALayer.layer()
        self.ring.setCornerRadius_(9)
        self.ring.setShadowOffset_((0, 0))
        self.ring.setShadowRadius_(6)
        self.ring.setShadowOpacity_(0.9)
        v.layer().addSublayer_(self.ring)
        self.panel.setContentView_(v)

    def show(self, f, tint):
        w, h, p = f[2] + 2 * self.PAD, f[3] + 2 * self.PAD, self.PAD - 4
        NSObject.cancelPreviousPerformRequestsWithTarget_(self.panel)
        self.panel.setFrame_display_(cocoa_rect(self.main_h, f[0] - self.PAD, f[1] - self.PAD, w, h), True)
        Q.CATransaction.begin()
        Q.CATransaction.setDisableActions_(True)
        self.ring.setFrame_(((p, p), (w - 2 * p, h - 2 * p)))
        self.ring.setBorderWidth_(2.5)
        Q.CATransaction.commit()
        self.visible = True
        self.paint(tint)
        self.panel.setAlphaValue_(1.0)
        self.panel.orderFrontRegardless()

    def paint(self, tint):
        if self.visible:
            self.ring.setBorderColor_(color(tint, 0.95).CGColor())
            self.ring.setShadowColor_(color(tint).CGColor())

    def set_level(self, level):
        if self.visible:
            Q.CATransaction.begin()
            Q.CATransaction.setAnimationDuration_(0.08)
            v = min(1.0, (level or 0) * 18)
            self.ring.setBorderWidth_(2.5 + 2.5 * v)
            self.ring.setShadowRadius_(5 + 8 * v)
            Q.CATransaction.commit()

    def hide(self):
        if self.visible:
            self.visible = False
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(0.7)      # long enough to see the answer's colour
            self.panel.animator().setAlphaValue_(0.0)
            NSAnimationContext.endGrouping()
            self.panel.performSelector_withObject_afterDelay_("orderOut:", None, 0.75)


class ClickView(NSView):
    on_click = None

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        from . import macos
        if self.on_click:
            self.on_click(macos.mouse_location())


class ChoicePanel:
    """The options of a list or menu as big numbered rows, over the small real ones. Pinch
    one, or hold and say its name or number."""
    ROW, MIN_W, MAX_W, COLS = 46, 260, 420, 3

    def __init__(self, main_h, on_click):
        self.main_h, self.visible, self.frame, self.cells, self.at = main_h, False, None, [], None
        self.page = 0
        self.panel = overlay_panel(NSMakeRect(0, 0, 300, 100), click_through=False)
        self.panel.setHasShadow_(True)
        self.on_click = on_click

    def _glass(self, w, h):
        glass, _ = glass_view(NSMakeRect(0, 0, w, h), 18)
        host = ClickView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        host.on_click = self.on_click
        host.setWantsLayer_(True)
        host.layer().setCornerRadius_(18)
        host.layer().setBackgroundColor_(NSColor.windowBackgroundColor().colorWithAlphaComponent_(0.94).CGColor())
        self.light = Q.CALayer.layer()
        self.light.setCornerRadius_(12)
        self.light.setBackgroundColor_(color("#0a84ff", 0.28).CGColor())
        self.light.setHidden_(True)
        host.layer().addSublayer_(self.light)
        return glass, host

    def _up(self, glass, host, frame):
        if NSGlassEffectView is not None:
            glass.setContentView_(host)
        else:
            glass.addSubview_(host)
        self.panel.setContentView_(glass)
        self.frame, self.at = frame, None
        self.panel.setFrame_display_(cocoa_rect(self.main_h, *frame), True)
        self.panel.orderFrontRegardless()
        self.panel.invalidateShadow()
        self.visible = True

    def _grid(self, ch, d):
        """A calendar, clock, number pad, colours or slider steps, under the field it's for."""
        g, f = ch["grid"], ch["control"]["frame"]
        cols, (cw, rh) = g["cols"], g["size"]
        rows, at = [], cols
        for i, o in enumerate(ch["options"]):
            if at + o["span"] > cols:
                rows.append([])
                at = 0
            rows[-1].append((i, at, o))
            at += o["span"]
        w, h = cols * cw + 20, len(rows) * rh + 20
        below = f[1] + f[3] + 10
        y = below if below + h + 90 <= d["y"] + d["h"] else f[1] - h - 10
        y = min(max(y, d["y"] + 34), d["y"] + d["h"] - h - 12)
        x = min(max(f[0] + f[2] / 2 - w / 2, d["x"] + 12), d["x"] + d["w"] - w - 12)
        glass, host = self._glass(w, h)
        self.cells = []
        for r, row in enumerate(rows):
            for i, c, o in row:
                cx, cy, wide = 10 + c * cw, h - 10 - (r + 1) * rh, o["span"] * cw
                if o["act"]:
                    self.cells.append((i, (cx, cy, wide, rh)))
                if o["on"] or o.get("today") or o.get("swatch") or o.get("accent"):
                    spot = Q.CALayer.layer()
                    spot.setFrame_(((cx + 4, cy + 4), (wide - 8, rh - 8)))
                    spot.setCornerRadius_(12)
                    if o.get("swatch") or o["on"] or o.get("accent"):
                        spot.setBackgroundColor_(color(o.get("swatch") or "#0a84ff").CGColor())
                    if o.get("swatch") or (o.get("today") and not o["on"]):
                        spot.setBorderWidth_(0.5 if o.get("swatch") else 1.5)
                        spot.setBorderColor_((NSColor.separatorColor() if o.get("swatch") else color("#0a84ff")).CGColor())
                    host.layer().insertSublayer_below_(spot, self.light)
                if o["name"] and not o.get("swatch"):
                    tint = NSColor.whiteColor() if o["on"] or o.get("accent") else NSColor.secondaryLabelColor() if o.get("dim") \
                        else color("#0a84ff") if o["act"] and o["name"] in "«‹›»⌫+−" else None
                    t = label(o["name"], 13 if o.get("dim") and not o.get("bold") else 18,
                              NSFontWeightSemibold if o.get("bold") or o["on"] else NSFontWeightMedium, tint)
                    t.setAlignment_(1)
                    t.sizeToFit()
                    th = t.frame().size.height
                    t.setFrame_(NSMakeRect(cx + 1, cy + (rh - th) / 2, wide - 2, th))
                    host.addSubview_(t)
        self._up(glass, host, (x, y, w, h))

    def show(self, ch, d, page=0):
        self.ch, self.d, self.page = ch, d, page
        if ch.get("grid"):
            return self._grid(ch, d)
        opts, f = ch["options"], ch.get("box") or ch["control"]["frame"]      # right over the real menu
        rows = max(3, int((d["h"] - 190) // self.ROW))             # room for the menu bar and the voice pill
        names = [label(o["name"], 16, NSFontWeightMedium) for o in opts]
        for t in names:
            t.sizeToFit()
        col = int(min(self.MAX_W, max(self.MIN_W, f[2] + 8, max(t.frame().size.width for t in names) + 110)))
        cols = max(1, min(self.COLS, int((d["w"] - 40) // col)))
        fit = rows * cols
        many = ch["control"]["kind"] == "list"
        paged = len(opts) > fit - many
        per = fit - many - paged
        self.pages = -(-len(opts) // per)
        here = list(range(page * per, min(len(opts), (page + 1) * per)))
        cells = here + (["more"] if paged else []) + (["done"] if many else [])
        tall = min(rows, len(cells))
        wide = -(-len(cells) // tall)
        w, h = col * wide + 12, tall * self.ROW + 12
        x = min(max(f[0] + f[2] / 2 - w / 2, d["x"] + 12), d["x"] + d["w"] - w - 12)
        y = min(max(f[1] - 6, d["y"] + 34), d["y"] + d["h"] - h - 90)
        glass, host = self._glass(w, h)
        self.cells = []
        for k, i in enumerate(cells):
            cx, cy = 6 + (k // tall) * col, h - 6 - (k % tall + 1) * self.ROW
            self.cells.append((i, (cx, cy, col, self.ROW)))
            own = {"more": T("more_options"), "done": T("list_done")}.get(i)
            o = dict(name=own, on=False, more=i == "more") if own else opts[i]
            mid = cy + self.ROW / 2
            n = label("" if own else str(i + 1), 15, NSFontWeightSemibold, color("#0a84ff"))
            n.setAlignment_(2)                                     # right, against the name
            n.setFrame_(NSMakeRect(cx + 8, mid - 10, 36, 20))
            t = names[i] if not own else label(own, 16, NSFontWeightSemibold, color("#0a84ff"))
            t.setFrame_(NSMakeRect(cx + 52, mid - 11, col - 92, 22))
            host.addSubview_(n)
            host.addSubview_(t)
            mark = "checkmark" if o["on"] else "chevron.right" if o["more"] else None
            if mark:
                iv = NSImageView.alloc().initWithFrame_(NSMakeRect(cx + col - 36, mid - 10, 20, 20))
                iv.setImage_(symbol(mark, 14, NSFontWeightSemibold, [color("#0a84ff")]))
                host.addSubview_(iv)
            if k % tall:                                           # a hairline between rows
                hair = Q.CALayer.layer()
                hair.setFrame_(((cx + 52, cy + self.ROW), (col - 64, 0.5)))
                hair.setBackgroundColor_(NSColor.separatorColor().CGColor())
                host.layer().addSublayer_(hair)
        self._up(glass, host, (x, y, w, h))

    def _cell(self, px, py):
        x, y, w, h = self.frame
        u, v = px - x, h - (py - y)
        return next((c for c in self.cells if c[1][0] <= u < c[1][0] + c[1][2] and c[1][1] <= v < c[1][1] + c[1][3]), None)

    def point(self, p):
        """Light up the row under the pointer."""
        c = self._cell(*p)
        if c == self.at:
            return
        self.at = c
        Q.CATransaction.begin()
        Q.CATransaction.setDisableActions_(True)
        self.light.setHidden_(c is None)
        if c:
            self.light.setFrame_(((c[1][0] + 2, c[1][1] + 2), (c[1][2] - 4, c[1][3] - 4)))
        Q.CATransaction.commit()

    def over(self, px, py):
        x, y, w, h = self.frame
        return self.visible and x <= px <= x + w and y <= py <= y + h

    def hit(self, px, py):
        """The option at a point, None outside; "more" turns the page."""
        if not self.visible:
            return None
        c = self._cell(px, py)
        if c is None:
            x, y, w, h = self.frame
            return "more" if x <= px <= x + w and y <= py <= y + h else None      # the rim: nothing happens
        if c[0] == "done":
            return None
        if c[0] == "more":
            self.show(self.ch, self.d, (self.page + 1) % self.pages)
        return c[0]

    def hide(self):
        self.visible = False
        self.panel.orderOut_(None)


# ============================================================== calibration screen
class KeyWindow(NSWindow):
    """Borderless window that can take the keyboard (for Esc)."""
    on_escape = None

    def canBecomeKeyWindow(self):
        return True

    def keyDown_(self, event):
        if event.keyCode() == 53 and self.on_escape:
            self.on_escape()


class CalibrationScreen:
    def __init__(self, main_h, on_escape):
        self.main_h, self.on_escape = main_h, on_escape
        self.win = None
        self.d = None

    def _ensure(self, d):
        if self.win is not None and self.d and self.d["id"] == d["id"]:
            return
        self.close()
        self.d = d
        w = KeyWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            cocoa_rect(self.main_h, d["x"], d["y"], d["w"], d["h"]), BORDERLESS, NSBackingStoreBuffered, False)
        w.on_escape = self.on_escape
        w.setLevel_(LEVEL_HUD + 1)
        w.setOpaque_(False)
        w.setBackgroundColor_(NSColor.clearColor())
        w.setCollectionBehavior_(1 | 16 | 256)
        share(w)
        bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, d["w"], d["h"]))
        bg.setMaterial_(15)       # full-screen UI
        bg.setBlendingMode_(0)
        bg.setState_(1)
        bg.setAppearance_(__import__("AppKit").NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
        bg.setWantsLayer_(True)
        dim = Q.CALayer.layer()
        dim.setFrame_(((0, 0), (d["w"], d["h"])))
        dim.setBackgroundColor_(color("#05070c", 0.72).CGColor())
        bg.layer().addSublayer_(dim)
        root = Q.CALayer.layer()
        root.setFrame_(((0, 0), (d["w"], d["h"])))
        root.setGeometryFlipped_(True)
        bg.layer().addSublayer_(root)
        w.setContentView_(bg)
        self.bg, self.root = bg, root

        self.title = label("", 30, NSFontWeightBold, NSColor.whiteColor())
        self.title.setAlignment_(1)
        self.sub = label("", 15, NSFontWeightRegular, color("#ffffff", 0.7))
        self.sub.setAlignment_(1)
        self.count = label("", 12, NSFontWeightMedium, color("#ffffff", 0.5))
        self.count.setAlignment_(1)
        self.hint = label("", 14, NSFontWeightMedium, color("#9fd0ff"))
        self.hint.setAlignment_(1)
        for v in (self.title, self.sub, self.count, self.hint):
            bg.addSubview_(v)

        # progress track
        self.track = Q.CALayer.layer()
        self.track.setFrame_(((d["w"] / 2 - 120, 30), (240, 4)))
        self.track.setCornerRadius_(2)
        self.track.setBackgroundColor_(color("#ffffff", 0.15).CGColor())
        self.fill = Q.CALayer.layer()
        self.fill.setFrame_(((0, 0), (0, 4)))
        self.fill.setCornerRadius_(2)
        self.fill.setBackgroundColor_(color("#0a84ff").CGColor())
        self.track.addSublayer_(self.fill)
        root.addSublayer_(self.track)

        # the dot: soft halo, shrinking ring, bright core
        self.halo = Q.CAGradientLayer.layer()
        self.halo.setType_(Q.kCAGradientLayerRadial)
        self.halo.setColors_([color("#0a84ff", 0.55).CGColor(), color("#0a84ff", 0.0).CGColor()])
        self.halo.setStartPoint_((0.5, 0.5))
        self.halo.setEndPoint_((1, 1))
        self.halo.setBounds_(((0, 0), (90, 90)))
        self.ring = Q.CALayer.layer()
        self.ring.setBounds_(((0, 0), (48, 48)))
        self.ring.setCornerRadius_(24)
        self.ring.setBorderWidth_(2.5)
        self.ring.setBorderColor_(color("#ffffff", 0.9).CGColor())
        self.core = Q.CALayer.layer()
        self.core.setBounds_(((0, 0), (12, 12)))
        self.core.setCornerRadius_(6)
        self.core.setBackgroundColor_(NSColor.whiteColor().CGColor())
        self.core.setShadowColor_(color("#0a84ff").CGColor())
        self.core.setShadowRadius_(8)
        self.core.setShadowOpacity_(1.0)
        self.core.setShadowOffset_((0, 0))
        for l in (self.halo, self.ring, self.core):
            l.setOpacity_(0.0)
            root.addSublayer_(l)

        self.win = w
        NSApp.activateIgnoringOtherApps_(True)
        w.makeKeyAndOrderFront_(None)
        w.setAlphaValue_(0.0)
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.3)
        w.animator().setAlphaValue_(1.0)
        NSAnimationContext.endGrouping()

    def _place(self, view, text, y, h):
        d = self.d
        view.setStringValue_(text or "")
        view.setHidden_(not text)
        view.setFrame_(NSMakeRect(40, d["h"] - y - h, d["w"] - 80, h))

    def message(self, d, title, subtitle=""):
        self._ensure(d)
        for l in (self.halo, self.ring, self.core):
            l.setOpacity_(0.0)
        self.hint.setHidden_(True)
        self.count.setHidden_(True)
        self._place(self.title, title, d["h"] / 2 - 50, 40)
        self._place(self.sub, subtitle, d["h"] / 2 + 2, 48)
        self.sub.setMaximumNumberOfLines_(2)

    def dot(self, d, x, y, i, n, hint=None):
        self._ensure(d)
        self.title.setHidden_(True)
        self.sub.setHidden_(True)
        lx, ly = x - d["x"], y - d["y"]
        Q.CATransaction.begin()
        Q.CATransaction.setAnimationDuration_(0.35)
        Q.CATransaction.setAnimationTimingFunction_(
            Q.CAMediaTimingFunction.functionWithName_(Q.kCAMediaTimingFunctionEaseInEaseOut))
        for l in (self.halo, self.ring, self.core):
            l.setPosition_((lx, ly))
            l.setOpacity_(1.0)
        self.fill.setFrame_(((0, 0), (240 * i / max(n, 1), 4)))
        Q.CATransaction.commit()
        shrink = Q.CABasicAnimation.animationWithKeyPath_("transform.scale")
        shrink.setFromValue_(1.6)
        shrink.setToValue_(0.35)
        shrink.setDuration_(1.4)
        shrink.setTimingFunction_(Q.CAMediaTimingFunction.functionWithName_(Q.kCAMediaTimingFunctionEaseOut))
        shrink.setFillMode_(Q.kCAFillModeForwards)
        shrink.setRemovedOnCompletion_(False)
        self.ring.addAnimation_forKey_(shrink, "shrink")
        pulse = Q.CABasicAnimation.animationWithKeyPath_("transform.scale")
        pulse.setFromValue_(0.8)
        pulse.setToValue_(1.15)
        pulse.setDuration_(0.9)
        pulse.setAutoreverses_(True)
        pulse.setRepeatCount_(1e9)
        self.halo.addAnimation_forKey_(pulse, "pulse")
        self._place(self.count, f"{i} / {n}", 44, 18)
        if hint:
            hy = ly + 46 if ly < d["h"] - 120 else ly - 70
            self.hint.setStringValue_(hint)
            self.hint.setHidden_(False)
            self.hint.setFrame_(NSMakeRect(lx - 220, d["h"] - hy - 22, 440, 22))
        else:
            self.hint.setHidden_(True)

    def close(self):
        if self.win is not None:
            self.win.orderOut_(None)
            self.win = None
            self.d = None


# ============================================================== air-writing pad
class InkPad:
    """A floating glass card that shows what you write in the air, live."""
    W, H = 900, 420
    X0, Y0, IW, IH = 30, 78, 840, 318     # ink area inside the card (top-left coords)

    def __init__(self, main_h):
        self.main_h = main_h
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.W, self.H), BORDERLESS | PANEL_NONACTIVATING, NSBackingStoreBuffered, False)
        p.setLevel_(LEVEL_HUD)
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setIgnoresMouseEvents_(True)
        p.setCollectionBehavior_(1 | 16 | 256)
        share(p)
        p.setAlphaValue_(0.0)
        glass, _ = glass_view(NSMakeRect(0, 0, self.W, self.H), 30)
        host = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, self.W, self.H))
        host.setWantsLayer_(True)
        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(26, self.H - 58, 32, 32))
        icon.setImage_(symbol("hand.draw.fill", 24, NSFontWeightSemibold, [color("#0a84ff")]))
        title = label(T("write_title"), 16, NSFontWeightSemibold)
        title.setFrame_(NSMakeRect(66, self.H - 44, 600, 22))
        sub = label(T("write_sub"), 12, NSFontWeightRegular, NSColor.secondaryLabelColor())
        sub.setFrame_(NSMakeRect(66, self.H - 62, 600, 18))
        for v in (icon, title, sub):
            host.addSubview_(v)
        root = Q.CALayer.layer()
        root.setFrame_(((0, 0), (self.W, self.H)))
        root.setGeometryFlipped_(True)
        host.layer().addSublayer_(root)
        base = Q.CALayer.layer()          # baseline, like ruled paper
        base.setFrame_(((self.X0 + 20, self.Y0 + self.IH * 0.72), (self.IW - 40, 1)))
        base.setBackgroundColor_(color("#8e8e93", 0.35).CGColor())
        root.addSublayer_(base)
        self.ink = Q.CAShapeLayer.layer()
        self.ink.setFillColor_(None)
        self.ink.setStrokeColor_(color("#0a84ff").CGColor())
        self.ink.setLineWidth_(6.5)
        self.ink.setLineCap_(Q.kCALineCapRound)
        self.ink.setLineJoin_(Q.kCALineJoinRound)
        self.ink.setShadowColor_(color("#0a84ff").CGColor())
        self.ink.setShadowRadius_(7)
        self.ink.setShadowOpacity_(0.7)
        self.ink.setShadowOffset_((0, 0))
        root.addSublayer_(self.ink)
        self.cursor = Q.CALayer.layer()
        self.cursor.setBounds_(((0, 0), (18, 18)))
        self.cursor.setCornerRadius_(9)
        self.cursor.setBorderWidth_(2)
        self.cursor.setBorderColor_(color("#0a84ff").CGColor())
        root.addSublayer_(self.cursor)
        if NSGlassEffectView is not None:
            glass.setContentView_(host)
        else:
            glass.addSubview_(host)
        p.setContentView_(glass)
        self.panel = p
        self.visible = False

    def show(self, d):
        x = d["x"] + d["w"] / 2 - self.W / 2
        y = d["y"] + d["h"] * 0.58 - self.H / 2
        self.update([], None, False)
        self.panel.setFrame_display_(cocoa_rect(self.main_h, x, y, self.W, self.H), True)
        self.panel.orderFrontRegardless()
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.2)
        self.panel.animator().setAlphaValue_(1.0)
        NSAnimationContext.endGrouping()
        self.visible = True

    def hide(self):
        if not self.visible:
            return
        self.visible = False
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.3)
        self.panel.animator().setAlphaValue_(0.0)
        NSAnimationContext.endGrouping()

    def _pt(self, u, v):
        return self.X0 + u * self.IW, self.Y0 + v * self.IH

    def update(self, strokes, tip, pen):
        path = Q.CGPathCreateMutable()
        for s in strokes:
            if len(s) < 1:
                continue
            Q.CGPathMoveToPoint(path, None, *self._pt(*s[0]))
            for u, v in s[1:]:
                Q.CGPathAddLineToPoint(path, None, *self._pt(u, v))
        Q.CATransaction.begin()
        Q.CATransaction.setDisableActions_(True)
        self.ink.setPath_(path)
        if tip is None:
            self.cursor.setOpacity_(0.0)
        else:
            self.cursor.setOpacity_(1.0)
            self.cursor.setPosition_(self._pt(*tip))
            self.cursor.setBackgroundColor_(color("#0a84ff", 0.9 if pen else 0.0).CGColor())
        Q.CATransaction.commit()


# ============================================================== hand guide
class HandCoach:
    """A small card in the top-right corner: a live map of the camera's view with your
    hand in it, what pose it reads, and how to move if tracking is struggling."""
    W, H = 318, 92
    MW, MH = 112, 63          # mini camera view
    POSES = {"wand": ("wand.and.rays", "#bf5af2"), "grab": ("hand.pinch.fill", "#bf5af2"),
             "press": ("hand.tap.fill", "#bf5af2"),
             "pinch": ("hand.pinch.fill", "#30d158"), "palm": ("hand.raised.fill", "#30d158"),
             "vee": ("hand.point.up.fill", "#30d158"), "point": ("hand.point.up.left.fill", "#30d158"),
             "call": ("phone.fill", "#ff375f"), "fist": ("hand.raised.fill", "#8e8e93"), "hand": ("hand.raised.fill", "#30d158"),
             None: ("hand.raised.slash.fill", "#ff9f0a")}

    def __init__(self, main_h, region):
        self.main_h = main_h
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.W, self.H), BORDERLESS | PANEL_NONACTIVATING, NSBackingStoreBuffered, False)
        p.setLevel_(LEVEL_HUD)
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setIgnoresMouseEvents_(True)
        p.setCollectionBehavior_(1 | 16 | 256)
        share(p)
        p.setAlphaValue_(0.0)
        glass, _ = glass_view(NSMakeRect(0, 0, self.W, self.H), 24)
        host = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, self.W, self.H))
        host.setWantsLayer_(True)
        root = Q.CALayer.layer()
        root.setFrame_(((0, 0), (self.W, self.H)))
        root.setGeometryFlipped_(True)
        host.layer().addSublayer_(root)
        mx, my = 14, (self.H - self.MH) / 2
        self.mo = (mx, my)
        frame = Q.CALayer.layer()
        frame.setFrame_(((mx, my), (self.MW, self.MH)))
        frame.setCornerRadius_(8)
        frame.setBackgroundColor_(color("#000000", 0.25).CGColor())
        frame.setBorderColor_(color("#8e8e93", 0.5).CGColor())
        frame.setBorderWidth_(1)
        root.addSublayer_(frame)
        (rx0, rx1), (ry0, ry1) = region
        reg = Q.CALayer.layer()                 # where your hand reaches every screen corner
        reg.setFrame_(((mx + rx0 * self.MW, my + ry0 * self.MH), ((rx1 - rx0) * self.MW, (ry1 - ry0) * self.MH)))
        reg.setCornerRadius_(5)
        reg.setBorderColor_(color("#0a84ff", 0.55).CGColor())
        reg.setBorderWidth_(1)
        root.addSublayer_(reg)
        self.box = Q.CALayer.layer()
        self.box.setCornerRadius_(4)
        self.box.setBorderWidth_(1.5)
        root.addSublayer_(self.box)
        self.dot = Q.CALayer.layer()
        self.dot.setBounds_(((0, 0), (9, 9)))
        self.dot.setCornerRadius_(4.5)
        root.addSublayer_(self.dot)
        tx = mx + self.MW + 14
        self.icon = NSImageView.alloc().initWithFrame_(NSMakeRect(tx, self.H - 40, 22, 22))
        self.title = label("", 13.5, NSFontWeightSemibold)
        self.title.setFrame_(NSMakeRect(tx + 28, self.H - 38, self.W - tx - 40, 18))
        self.sub = label("", 11.5, NSFontWeightRegular, NSColor.secondaryLabelColor())
        self.sub.setFrame_(NSMakeRect(tx, 12, self.W - tx - 12, 36))
        self.sub.setMaximumNumberOfLines_(2)
        self.sub.setLineBreakMode_(0)
        for v in (self.icon, self.title, self.sub):
            host.addSubview_(v)
        if NSGlassEffectView is not None:
            glass.setContentView_(host)
        else:
            glass.addSubview_(host)
        p.setContentView_(glass)
        self.panel = p
        self.visible = False
        self.key = None
        self.disp = None

    def show(self, d):
        x = d["x"] + d["w"] - self.W - 16
        y = d["y"] + 40
        if not self.visible or self.disp != d["id"]:
            self.panel.setFrame_display_(cocoa_rect(self.main_h, x, y, self.W, self.H), True)
            self.panel.orderFrontRegardless()
            self.disp = d["id"]
        if not self.visible:
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(0.2)
            self.panel.animator().setAlphaValue_(1.0)
            NSAnimationContext.endGrouping()
            self.visible = True

    def hide(self):
        if not self.visible:
            return
        self.visible = False
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.35)
        self.panel.animator().setAlphaValue_(0.0)
        NSAnimationContext.endGrouping()

    def update(self, st):
        seen, pose, hint = st.get("seen"), st.get("pose"), st.get("hint")
        icon, tint = self.POSES.get(pose if seen else None, self.POSES["hand"])
        if hint and seen:
            tint = "#ff9f0a"
        key = (seen, pose, hint)
        if key != self.key:
            self.key = key
            self.icon.setImage_(symbol(icon, 17, NSFontWeightSemibold, [color(tint)]))
            self.title.setStringValue_(T("pose_" + (pose or "none")) if seen else T("hand_none"))
            self.sub.setStringValue_(T("hint_" + hint) if hint else T("hand_ok"))
        mx, my = self.mo
        Q.CATransaction.begin()
        Q.CATransaction.setAnimationDuration_(0.12)
        if seen:
            x0, y0, x1, y1 = st["box"]
            self.box.setFrame_(((mx + x0 * self.MW, my + y0 * self.MH), ((x1 - x0) * self.MW, (y1 - y0) * self.MH)))
            self.box.setBorderColor_(color(tint, 0.9).CGColor())
            self.box.setOpacity_(1.0)
            self.dot.setPosition_((mx + st["x"] * self.MW, my + st["y"] * self.MH))
            self.dot.setBackgroundColor_(color(tint).CGColor())
            self.dot.setOpacity_(1.0)
        else:
            self.box.setOpacity_(0.0)
            self.dot.setOpacity_(0.0)
        Q.CATransaction.commit()


# ============================================================== drop on iPhone
class DropView(NSView):
    """Accepts files and links dragged onto it (by mouse or by the hand wand)."""
    on_drop = None
    on_hover = None

    def draggingEntered_(self, info):
        if self.on_hover:
            self.on_hover(True)
        return 1                      # NSDragOperationCopy

    def draggingUpdated_(self, info):
        return 1

    def draggingExited_(self, info):
        if self.on_hover:
            self.on_hover(False)

    def prepareForDragOperation_(self, info):
        return True

    def performDragOperation_(self, info):
        pb = info.draggingPasteboard()
        items = list(pb.readObjectsForClasses_options_([NSURL], {}) or [])
        if self.on_hover:
            self.on_hover(False)
        if self.on_drop and items:
            self.on_drop(items)
        return bool(items)


def drag_count() -> int:
    """Goes up each time any app starts a drag with content."""
    return NSPasteboard.pasteboardWithName_(NSPasteboardNameDrag).changeCount()


def drag_has_item() -> bool:
    """Is what's being dragged something AirDrop can send (a file or a link)? Looks at
    the kind only, never the content. Moving a window or selecting text isn't a match."""
    types = NSPasteboard.pasteboardWithName_(NSPasteboardNameDrag).types() or []
    return any(t in types for t in ("public.file-url", "public.url"))


class DropZone:
    """A glass target near the bottom of the screen: drop on it to AirDrop to your iPhone."""
    W, H = 300, 92

    def __init__(self, main_h, on_drop):
        from AppKit import NSPasteboardTypeFileURL, NSPasteboardTypeURL
        self.main_h = main_h
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.W, self.H), BORDERLESS | PANEL_NONACTIVATING, NSBackingStoreBuffered, False)
        p.setLevel_(LEVEL_DROP)
        p.setIgnoresMouseEvents_(False)       # the glass is see-through: still catch drops on it
        p.setHidesOnDeactivate_(False)
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setCollectionBehavior_(1 | 16 | 256)
        share(p)
        p.setAlphaValue_(0.0)
        glass, _ = glass_view(NSMakeRect(0, 0, self.W, self.H), self.H / 2)
        host = DropView.alloc().initWithFrame_(NSMakeRect(0, 0, self.W, self.H))
        host.registerForDraggedTypes_([NSPasteboardTypeFileURL, NSPasteboardTypeURL])
        host.on_drop = on_drop
        host.on_hover = self._hover
        host.setWantsLayer_(True)
        self.ring = Q.CALayer.layer()
        self.ring.setFrame_(((4, 4), (self.W - 8, self.H - 8)))
        self.ring.setCornerRadius_((self.H - 8) / 2)
        self.ring.setBorderWidth_(2)
        self.ring.setBorderColor_(color("#0a84ff", 0.5).CGColor())
        host.layer().addSublayer_(self.ring)
        self.icon = NSImageView.alloc().initWithFrame_(NSMakeRect(22, 22, 48, 48))
        self.icon.setImage_(symbol("iphone.gen3.radiowaves.left.and.right", 32, NSFontWeightRegular, [color("#0a84ff")]))
        self.title = label(T("drop_title"), 15, NSFontWeightSemibold)
        self.title.setFrame_(NSMakeRect(80, 47, self.W - 96, 20))
        self.sub = label(T("drop_sub"), 11.5, NSFontWeightRegular, NSColor.secondaryLabelColor())
        self.sub.setFrame_(NSMakeRect(80, 28, self.W - 96, 16))
        for v in (self.icon, self.title, self.sub):
            host.addSubview_(v)
        if NSGlassEffectView is not None:
            glass.setContentView_(host)
        else:
            glass.addSubview_(host)
        p.setContentView_(glass)
        self.panel = p
        self.visible = False

    def _hover(self, on):
        Q.CATransaction.begin()
        Q.CATransaction.setAnimationDuration_(0.18)
        self.ring.setBorderColor_(color("#0a84ff", 1.0 if on else 0.5).CGColor())
        self.ring.setBorderWidth_(3 if on else 2)
        self.ring.setBackgroundColor_(color("#0a84ff", 0.16 if on else 0.0).CGColor())
        Q.CATransaction.commit()

    def show(self, d):
        x = d["x"] + d["w"] / 2 - self.W / 2
        y = d["y"] + d["h"] - self.H - 70
        NSObject.cancelPreviousPerformRequestsWithTarget_(self.panel)     # a hide still fading out
        self.panel.setFrame_display_(cocoa_rect(self.main_h, x, y, self.W, self.H), True)
        self.panel.orderFrontRegardless()
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.2)
        self.panel.animator().setAlphaValue_(1.0)
        NSAnimationContext.endGrouping()
        self.visible = True

    def hide(self):
        if not self.visible:
            return
        self.visible = False
        self._hover(False)
        NSAnimationContext.beginGrouping()
        NSAnimationContext.currentContext().setDuration_(0.25)
        self.panel.animator().setAlphaValue_(0.0)
        NSAnimationContext.endGrouping()
        # fully out of the way once faded, so it never catches clicks
        self.panel.performSelector_withObject_afterDelay_("orderOut:", None, 0.3)


_AIRDROP = None       # kept while its sheet is open


def airdrop(items) -> bool:
    """Open the AirDrop sheet for files or links (NSURL)."""
    global _AIRDROP
    from AppKit import NSSharingService, NSSharingServiceNameSendViaAirDrop
    svc = NSSharingService.sharingServiceNamed_(NSSharingServiceNameSendViaAirDrop)
    if svc is None or not svc.canPerformWithItems_(items):
        return False
    _AIRDROP = svc
    NSApp.activateIgnoringOtherApps_(True)
    svc.performWithItems_(items)
    return True


# ============================================================== camera panel
class CameraPanel:
    """What the tracking camera sees (mirrored, with your irises marked). Opens on the
    screen you're looking at, under the hand guide; drag it anywhere."""
    W, H = 400, 225

    def __init__(self, main_h, title=None):
        self.main_h = main_h
        style = 1 | 2 | (1 << 4) | (1 << 13) | PANEL_NONACTIVATING   # titled, closable, utility, HUD
        p = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.W, self.H), style, NSBackingStoreBuffered, False)
        p.setTitle_(title or T("camera"))
        p.setLevel_(LEVEL_HUD - 1)
        p.setFloatingPanel_(True)
        p.setHidesOnDeactivate_(False)
        p.setReleasedWhenClosed_(False)
        p.setCollectionBehavior_(1 | 256)
        share(p)
        iv = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, self.W, self.H))
        iv.setImageScaling_(3)   # proportionally up or down
        iv.setWantsLayer_(True)
        iv.layer().setCornerRadius_(8)
        iv.layer().setMasksToBounds_(True)
        iv.layer().setBackgroundColor_(color("#000000").CGColor())
        p.setContentView_(iv)
        self.panel, self.view = p, iv
        self.placed = False

    @property
    def shown(self):
        return bool(self.panel.isVisible())

    def set_png_b64(self, b64):
        if not self.shown or not b64:
            return
        raw = base64.b64decode(b64)
        img = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(raw, len(raw)))
        self.view.setImage_(img)

    def set_title(self, t):
        self.panel.setTitle_(t)

    def place(self, d, below=150):
        x = d["x"] + d["w"] - self.W - 16
        y = d["y"] + below
        self.panel.setFrame_display_(cocoa_rect(self.main_h, x, y, self.W, self.H + 22), True)

    def toggle(self, on=None, d=None):
        show = (not self.shown) if on is None else on
        if show:
            if d is not None:
                self.place(d)
            self.panel.orderFrontRegardless()
        else:
            self.panel.orderOut_(None)


def desk_view_device():
    """The Desk View camera (an iPhone used as the Mac's webcam via Continuity Camera,
    or a Mac with a Center Stage camera), or None."""
    import AVFoundation as A
    try:
        types = [A.AVCaptureDeviceTypeDeskViewCamera]
    except AttributeError:
        return None
    s = A.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
        types, A.AVMediaTypeVideo, 0)
    devs = list(s.devices() or [])
    return devs[0] if devs else None


class DeskViewPanel(CameraPanel):
    """Live Desk View: the top-down picture of your desk, straight from AVFoundation."""

    def __init__(self, main_h):
        super().__init__(main_h, T("desk_view"))
        self.session = None

    def toggle(self, on=None, d=None):
        show = (not self.shown) if on is None else on
        if show:
            dev = desk_view_device()
            if dev is None:
                return False
            if self.session is None:
                import AVFoundation as A
                sess = A.AVCaptureSession.alloc().init()
                inp, err = A.AVCaptureDeviceInput.deviceInputWithDevice_error_(dev, None)
                if inp is None or not sess.canAddInput_(inp):
                    return False
                sess.addInput_(inp)
                layer = A.AVCaptureVideoPreviewLayer.layerWithSession_(sess)
                layer.setVideoGravity_(A.AVLayerVideoGravityResizeAspect)
                layer.setFrame_(self.view.bounds())
                self.view.layer().addSublayer_(layer)
                self.session = sess
            self.session.startRunning()
            if d is not None:
                self.place(d, below=150 + self.H + 40)
            self.panel.orderFrontRegardless()
            return True
        if self.session is not None:
            self.session.stopRunning()
        self.panel.orderOut_(None)
        return True


# ============================================================== AI apps
def ai_title(a):
    return a.name if a.kind == "app" else f"{a.name} · {T('terminal')}"


def ai_icon(a, size):
    """The app's own icon; tools in a terminal get Terminal's."""
    path = a.path if a.kind == "app" else "/System/Applications/Utilities/Terminal.app"
    img = NSWorkspace.sharedWorkspace().iconForFile_(path or "/Applications").copy()
    img.setSize_((size, size))
    return img


def ai_icon_uri(a):
    from AppKit import NSBitmapImageRep, NSGraphicsContext
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, 64, 64, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    ai_icon(a, 64).drawInRect_(NSMakeRect(0, 0, 64, 64))
    NSGraphicsContext.restoreGraphicsState()
    png = rep.representationUsingType_properties_(4, None)
    return "data:image/png;base64," + base64.b64encode(bytes(png)).decode()


# ============================================================== menu bar
class MenuController(NSObject):
    def initWithApp_(self, app):
        self = objc.super(MenuController, self).init()
        self.app = app
        return self

    def menuNeedsUpdate_(self, menu):
        self.app.refresh_menu()

    def switchEyes_(self, s):
        self.app.cmd("eyes")
        self.app.menu.show_modes(eyes=bool(s.state()))

    def switchHands_(self, s):
        self.app.cmd("gestures")
        self.app.menu.show_modes(hands=bool(s.state()))

    def toggleWrite_(self, s): self.app.cmd("air_write")
    def chooseAI_(self, s): self.app.cmd("ai:" + str(s.representedObject()))
    def chooseCam_(self, s): self.app.cmd("cam:" + str(s.representedObject()))
    def chooseMic_(self, s): self.app.cmd("mic:" + str(s.representedObject()))
    def chooseSpeech_(self, s): self.app.cmd("stt:" + str(s.representedObject()))
    def chooseLang_(self, s): self.app.cmd("lang:" + str(s.representedObject()))
    def editKey_(self, s): self.app.cmd("key:" + str(s.representedObject()))
    def copyMcp_(self, s): self.app.cmd("mcp:" + str(s.representedObject()))
    def toggleGlow_(self, s): self.app.cmd("glow")
    def toggleHints_(self, s): self.app.cmd("hints")
    def toggleHead_(self, s): self.app.cmd("head_help")
    def toggleLips_(self, s): self.app.cmd("lip_check")
    def toggleSigns_(self, s): self.app.cmd("signs")
    def toggleFollow_(self, s): self.app.cmd("glow_follow")
    def toggleCoach_(self, s): self.app.cmd("coach")
    def toggleBold_(self, s): self.app.cmd("bold")
    def toggleCursor_(self, s): self.app.cmd("cursor")
    def toggleScroll_(self, s): self.app.cmd("scroll")
    def toggleCamera_(self, s): self.app.cmd("camera")
    def toggleDemo_(self, s): self.app.cmd("demo")
    def toggleLogin_(self, s): self.app.cmd("login")
    def toggleDesk_(self, s): self.app.cmd("desk")
    def togglePhone_(self, s): self.app.cmd("phone")
    def openIPhone_(self, s): self.app.cmd("iphone")
    def toggleDrop_(self, s): self.app.cmd("dropzone")
    def toggleTouch_(self, s): self.app.cmd("air_touch")
    def togglePhoneMirror_(self, s): self.app.cmd("phone_mirror")
    def togglePause_(self, s): self.app.cmd("pause")
    def toggleStop_(self, s): self.app.cmd("stop")
    def recenter_(self, s): self.app.cmd("recenter")
    def recalibrate_(self, s): self.app.cmd("recalibrate")
    def quickCal_(self, s): self.app.cmd("quick_cal")
    def eraseCal_(self, s): self.app.cmd("erase_cal")
    def allGestures_(self, s): self.app.cmd("all_gestures")
    def howto_(self, s): self.app.cmd("onboarding")
    def quit_(self, s): self.app.cmd("quit")


class Toggle(NSButton):
    """A switch that keeps its colour. macOS draws its own grey while the app isn't active,
    and a menu bar app isn't when you open its menu."""

    def drawRect_(self, _):
        b = self.bounds()
        w, h, on = b.size.width, b.size.height, self.state() == 1
        alpha = 1.0 if self.isEnabled() else 0.4
        (NSColor.controlAccentColor() if on else NSColor.tertiaryLabelColor()).colorWithAlphaComponent_(alpha if on else 0.2 * alpha).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, h / 2, h / 2).fill()
        NSColor.whiteColor().colorWithAlphaComponent_(alpha).set()
        NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(w - h + 2 if on else 2, 2, h - 4, h - 4)).fill()

    def accessibilityValue(self):
        return self.state()


class ModeRow(NSView):
    """A menu row with a switch. Using it keeps the menu open, so the mode's
    options appear or disappear right under it."""

    def initWithTitle_icon_target_action_(self, title, icon, target, action):
        self = objc.super(ModeRow, self).initWithFrame_(NSMakeRect(0, 0, 290, 34))
        self.setAutoresizingMask_(2)
        self.image = NSImageView.alloc().initWithFrame_(NSMakeRect(13, 7, 22, 20))
        self.icon_name = icon
        lab = label(title, 13.5, NSFontWeightSemibold)
        lab.setFrame_(NSMakeRect(42, 8, 190, 18))
        self.switch = Toggle.alloc().initWithFrame_(NSMakeRect(290 - 34 - 17, 8, 34, 20))
        self.switch.setButtonType_(1)           # on and off
        self.switch.setBordered_(False)
        self.switch.setTitle_("")
        self.switch.setAccessibilityRole_("AXCheckBox")
        self.switch.setAccessibilitySubrole_("AXSwitch")
        self.switch.setAutoresizingMask_(1)
        self.switch.setTarget_(target)
        self.switch.setAction_(action)
        self.switch.setAccessibilityLabel_(title)
        for v in (self.image, lab, self.switch):
            self.addSubview_(v)
        return self

    @objc.python_method
    def set(self, on):
        if self.switch.state() != (1 if on else 0):
            self.switch.setState_(1 if on else 0)
        self.image.setImage_(symbol(self.icon_name, 15, NSFontWeightMedium,
                                    [NSColor.controlAccentColor() if on else NSColor.secondaryLabelColor()]))

    def mouseUp_(self, event):              # anywhere on the row
        self.switch.performClick_(None)


class MenuBar:
    def __init__(self, app):
        self.app = app
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
        self.set_icon("idle")
        self.ctrl = MenuController.alloc().initWithApp_(app)
        m = NSMenu.alloc().init()
        m.setDelegate_(self.ctrl)
        m.setAutoenablesItems_(False)

        def add(title, action=None, key="", enabled=True, icon=None, to=m, indent=0):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            if action:
                it.setTarget_(self.ctrl)
            it.setEnabled_(enabled)
            if icon:
                it.setImage_(symbol(icon, 13, NSFontWeightRegular))
            it.setIndentationLevel_(indent)
            to.addItem_(it)
            return it

        def submenu(it):
            sub = NSMenu.alloc().initWithTitle_(it.title())
            sub.setAutoenablesItems_(False)
            it.setSubmenu_(sub)
            return sub

        def line():
            m.addItem_(NSMenuItem.separatorItem())

        def mode(title, icon, action):
            it = add(title)
            row = ModeRow.alloc().initWithTitle_icon_target_action_(title, icon, self.ctrl, action)
            it.setView_(row)
            return row

        # ---- what it's doing now
        self.status = add("", enabled=False, icon="eye")
        self.detail = add("", enabled=False, icon="scope")
        self.i_stop = add(T("m_turn_off"), "toggleStop:", icon="video.slash")
        line()

        # ---- the two modes: a switch each, with its options only while it's on
        self.eyes = mode(T("m_eyes"), "eye.fill", "switchEyes:")
        self.i_glow = add(T("m_glow"), "toggleGlow:", icon="sparkles", indent=1)
        self.i_follow = add(T("m_follow"), "toggleFollow:", icon="circle.dotted.circle", indent=2)
        self.i_head = add(T("m_head"), "toggleHead:", icon="arrow.up.and.down.and.arrow.left.and.right", indent=1)
        self.i_signs = add(T("m_signs"), "toggleSigns:", icon="hand.thumbsup", indent=1)
        self.i_cal = add(T("m_cal"), icon="circle.grid.3x3", indent=1)
        cal = submenu(self.i_cal)
        for key, action, icon in (("m_recenter", "recenter:", "scope"), ("m_quick", "quickCal:", "circle.grid.2x2"),
                                  ("m_recal", "recalibrate:", "circle.grid.3x3")):
            add(T(key), action, icon=icon, to=cal)
        cal.addItem_(NSMenuItem.separatorItem())
        over = submenu(add(T("m_over"), icon="trash", to=cal))       # one step further in: not by accident
        add(T("m_erase"), "eraseCal:", icon="trash", to=over)
        line()
        self.hands = mode(T("m_gestures"), "hand.point.up.left.fill", "switchHands:")
        self.i_coach = add(T("m_coach"), "toggleCoach:", icon="hand.raised.square", indent=1)
        self.i_guide = add(T("m_guide"), icon="list.bullet.rectangle", indent=1)
        sub = submenu(self.i_guide)
        add(T("m_all"), "allGestures:", icon="macwindow", to=sub)
        sub.addItem_(NSMenuItem.separatorItem())
        guide = {key: add(T(key), enabled=False, icon=icon, to=sub) for icon, key in (
            ("hand.point.up.left", "g_point"), ("hand.pinch", "g_drag"), ("mic", "g_talk"), ("phone", "g_call"), ("hand.tap", "g_tap"),
            ("hand.raised.fingers.spread", "g_palm"), ("hand.thumbsup", "g_thumb"), ("hand.thumbsdown", "g_down"), ("arrow.up.and.down", "g_vee"), ("chevron.left.chevron.right", "g_flick"),
            ("arrow.left.and.right", "g_swipe"), ("iphone.gen3.radiowaves.left.and.right", "g_drop"),
            ("hand.draw", "g_write"))}
        self.i_tap, self.i_gwrite = guide["g_tap"], guide["g_write"]
        line()

        # ---- voice
        self.i_ai = add(T("m_ai"), icon="bubble.left.and.text.bubble.right")
        self.ai_menu = submenu(self.i_ai)
        self.ai_shown = None
        self.i_cmd = add(T("m_cmd"), enabled=False, icon="command", indent=1)
        self.i_lips = add(T("m_lips"), "toggleLips:", icon="mouth", indent=1)
        line()

        self.i_camera = add(T("m_camera"), "toggleCamera:", icon="camera")
        self.i_pause = add(T("m_pause"), "togglePause:", icon="pause.circle")

        # ---- always there, also while both modes are off
        m.addItem_(NSMenuItem.sectionHeaderWithTitle_(T("m_settings")))
        self.i_cam_pick = add(T("m_cam_pick"), icon="web.camera")
        self.cam_menu = submenu(self.i_cam_pick)
        self.i_mic_pick = add(T("m_mic_pick"), icon="mic")
        self.mic_menu = submenu(self.i_mic_pick)
        self.i_stt = add(T("m_stt"), icon="waveform")
        self.stt_menu = submenu(self.i_stt)
        self.i_hints = add(T("m_hints"), "toggleHints:", icon="lightbulb")

        # ---- not proven yet
        x = submenu(add(T("m_lab"), icon="flask"))
        self.x_eyes = NSMenuItem.sectionHeaderWithTitle_(T("m_eyes"))
        x.addItem_(self.x_eyes)
        self.i_bold = add(T("m_bold"), "toggleBold:", icon="scope", to=x)
        self.i_cursor = add(T("m_cursor"), "toggleCursor:", icon="cursorarrow.motionlines", to=x)
        self.i_scroll = add(T("m_scroll"), "toggleScroll:", icon="arrow.up.and.down.text.horizontal", to=x)
        self.i_phone = add(T("m_phone"), "togglePhone:", icon="iphone.gen3", to=x)
        self.i_phone_mirror = add(T("m_phone_mirror"), "togglePhoneMirror:", icon="eyes", to=x)
        self.x_hands = NSMenuItem.sectionHeaderWithTitle_(T("m_gestures"))
        x.addItem_(self.x_hands)
        self.i_write = add(T("m_write"), "toggleWrite:", icon="hand.draw", to=x)
        self.i_touch = add(T("m_touch"), "toggleTouch:", icon="hand.point.up.left", to=x)
        x.addItem_(NSMenuItem.sectionHeaderWithTitle_(T("m_x_other")))
        add(T("m_open_iphone"), "openIPhone:", icon="iphone.gen3.radiowaves.left.and.right", to=x)
        self.i_drop = add(T("m_airdrop"), "toggleDrop:", icon="square.and.arrow.down.on.square", to=x)
        self.i_desk = add(T("m_desk"), "toggleDesk:", icon="rectangle.and.hand.point.up.left", to=x)
        self.i_demo = add(T("m_demo"), "toggleDemo:", icon="record.circle", to=x)
        mcp = submenu(add(T("m_mcp"), icon="link", to=x))
        for tool, name in (("claude", "Claude Code"), ("codex", "Codex"), ("other", T("m_mcp_other"))):
            add(name, "copyMcp:", to=mcp).setRepresentedObject_(tool)
        line()

        self.i_login = add(T("m_login"), "toggleLogin:", icon="power.circle") if APP_PATH else None
        add(T("m_howto"), "howto:", icon="questionmark.circle")
        add(T("m_quit"), "quit:", "q", icon="power")
        if APP_PATH:
            info = NSDictionary.dictionaryWithContentsOfFile_(APP_PATH + "/Contents/Info.plist") or {}
            add(f"{T('m_version')} {info.get('CFBundleShortVersionString', '')} ({info.get('CFBundleVersion', '')})",
                enabled=False)
        self.item.setMenu_(m)
        self.menu = m

    def show_modes(self, eyes=None, hands=None, glow=None, glance=None, off=None):
        """Show only what works right now. Called when the menu opens, and by the two
        switches while it's open."""
        new = dict(eyes=eyes, hands=hands, glow=glow, glance=glance, off=off)
        s = self.shown = {**getattr(self, "shown", {}), **{k: v for k, v in new.items() if v is not None}}
        e, h, off = s["eyes"], s["hands"], s["off"]
        self.eyes.set(e)
        self.hands.set(h)
        show = lambda on, *items: [it.setHidden_(not on) for it in items]
        show(e and not off, self.detail, self.i_glow, self.i_head, self.i_cal)
        show(e and not off and s["glow"], self.i_follow)
        show(e and not h and not off, self.i_signs)
        show(h and not off, self.i_coach, self.i_guide)
        show(e, self.i_tap)
        show(e and not off, self.x_eyes, self.i_bold, self.i_cursor, self.i_scroll)
        show(e and not off and s["glance"], self.i_phone, self.i_phone_mirror)
        show(h and not off, self.x_hands, self.i_write, self.i_touch)
        show((e or h) and not off, self.i_camera, self.i_pause)
        show(not off, self.i_desk)
        show((e or h) and not off, self.i_lips)
        show(e or h or off, self.i_stop)

    def set_devices(self, menu, action, found, chosen, used):
        """A camera or microphone submenu: Automatic, then what's connected.
        Its title also names the one that is used."""
        item, title = (self.i_cam_pick, T("m_cam_pick")) if menu is self.cam_menu else (self.i_mic_pick, T("m_mic_pick"))
        item.setTitle_(f"{title}: {used['name']}" if used else title)
        menu.removeAllItems()
        chosen = chosen if chosen in [i for i, _ in found] else ""
        for i, name in [("", T("m_auto")), *found]:
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(name, action, "")
            it.setTarget_(self.ctrl)
            it.setRepresentedObject_(i)
            it.setState_(1 if i == chosen else 0)
            menu.addItem_(it)

    def set_speech(self, s):
        """Speech to Text: what works offline, what needs the internet, your languages, your keys."""
        from . import speech
        known = speech.locales()
        self.i_stt.setTitle_(f"{T('m_stt')}: {s.chosen.name}")

        def add(menu, title, action=None, arg=None, on=False, icon=None, sub=""):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
            it.setEnabled_(action is not None)
            if action:
                it.setTarget_(self.ctrl)
                it.setRepresentedObject_(arg)
            it.setState_(1 if on else 0)
            if icon:
                it.setImage_(symbol(icon, 13, NSFontWeightRegular))
            if sub and it.respondsToSelector_("setSubtitle:"):
                it.setSubtitle_(sub)
            menu.addItem_(it)
            return it

        def inside(it):
            m = NSMenu.alloc().initWithTitle_(it.title())
            m.setAutoenablesItems_(False)
            it.setSubmenu_(m)
            it.setEnabled_(True)
            return m

        name = lambda x: str(NSLocale.currentLocale().localizedStringForLocaleIdentifier_(x) or x)
        m = self.stt_menu
        m.removeAllItems()
        for online in (False, True):
            m.addItem_(NSMenuItem.sectionHeaderWithTitle_(T("m_online" if online else "m_offline")))
            for e in speech.ENGINES:
                if e.online != online or (e.id == "mac" and not known):
                    continue
                note = ", ".join(name(x) for x in s.langs) if e.id == "mac" else "" if e.id in s.keys else T("m_needs_key") if online \
                    else f"{e.size} · {T('m_getting')}" if s.next is e and not s.downloaded(e) else f"{e.size} · {T('m_here')}" if s.downloaded(e) else e.size
                add(m, e.name, "chooseSpeech:", e.id, e is s.chosen, "cloud" if online else "apple.logo" if e.id == "mac" else "laptopcomputer", note)
        m.addItem_(NSMenuItem.separatorItem())
        if known:
            langs = inside(add(m, T("m_langs"), icon="globe"))
            langs.addItem_(NSMenuItem.sectionHeaderWithTitle_(T("m_langs_two")))
            mine = list(dict.fromkeys([*s.langs, *speech.usual_languages([str(x) for x in NSLocale.preferredLanguages()], known)]))
            for x in mine:
                add(langs, name(x), "chooseLang:", x, x in s.langs)
            langs.addItem_(NSMenuItem.separatorItem())
            for x in sorted((k for k in known if k not in mine), key=name):
                add(langs, name(x), "chooseLang:", x)
        keys = inside(add(m, T("m_keys"), icon="key"))
        for e in speech.ENGINES:
            if e.online:
                add(keys, e.name + "…", "editKey:", e.id, e.id in s.keys)

    def set_ais(self, ais, chosen):
        """The "Talk To" submenu: what's installed, with the chosen one ticked."""
        if self.ai_shown == (ais, chosen):
            return
        self.ai_shown = (list(ais), chosen)
        self.ai_menu.removeAllItems()
        for a in ais:
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(ai_title(a), "chooseAI:", "")
            it.setTarget_(self.ctrl)
            it.setRepresentedObject_(a.id)
            it.setState_(1 if a == chosen else 0)
            it.setImage_(ai_icon(a, 16))
            self.ai_menu.addItem_(it)
        if not ais:
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(T("m_ai_none"), None, "")
            it.setEnabled_(False)
            self.ai_menu.addItem_(it)

    def set_icon(self, state):
        name = {"idle": "eye", "listening": "waveform.circle.fill", "busy": "ellipsis.circle",
                "paused": "eye.slash", "off": "video.slash", "noface": "eye.trianglebadge.exclamationmark"}.get(state, "eye")
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "Gaze Bridge")
        if img is None:
            img = NSImage.imageWithSystemSymbolName_accessibilityDescription_("eye", "Gaze Bridge")
        img.setTemplate_(True)
        self.item.button().setImage_(img)


# ============================================================== onboarding
class OnboardingBridge(NSObject):
    def initWithApp_(self, app):
        self = objc.super(OnboardingBridge, self).init()
        self.app = app
        return self

    def userContentController_didReceiveScriptMessage_(self, ucc, msg):
        try:
            self.app.onboarding_message(dict(msg.body()))
        except Exception as e:
            print("onboarding message error:", e)


class Onboarding:
    def __init__(self, app, html_path: Path):
        from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration
        self.app = app
        cfg = WKWebViewConfiguration.alloc().init()
        ucc = WKUserContentController.alloc().init()
        self.bridge = OnboardingBridge.alloc().initWithApp_(app)
        ucc.addScriptMessageHandler_name_(self.bridge, "gb")
        cfg.setUserContentController_(ucc)
        style = 1 | 2 | 8 | (1 << 15)    # titled, closable, miniaturizable, full-size content view
        w = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 820, 624), style, NSBackingStoreBuffered, False)
        w.setTitlebarAppearsTransparent_(True)
        w.setTitleVisibility_(1)
        w.setMovableByWindowBackground_(True)
        w.setReleasedWhenClosed_(False)
        bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, 820, 624))
        bg.setMaterial_(12)      # window background
        bg.setBlendingMode_(0)
        bg.setState_(1)
        web = WKWebView.alloc().initWithFrame_configuration_(NSMakeRect(0, 0, 820, 624), cfg)
        web.setValue_forKey_(False, "drawsBackground")
        web.setAutoresizingMask_(2 | 16)
        bg.addSubview_(web)
        w.setContentView_(bg)
        w.center()
        self.win, self.web = w, web
        self.html_path = html_path

    def show(self, page=0):
        html = self.html_path.read_text()
        icons = {k: symbol_png_data_uri(v, 72, c) for k, (v, c) in {
            "eye": ("eye.circle.fill", ("#ffffff", "#0a84ff")),
            "wave": ("waveform.circle.fill", ("#ffffff", "#ff375f")),
            "cmd": ("command.circle.fill", ("#ffffff", "#30d158")),
            "lock": ("lock.shield.fill", ("#ffffff", "#5e5ce6")),
            "grid": ("circle.grid.3x3.circle.fill", ("#ffffff", "#ff9f0a")),
            "layers": ("square.3.layers.3d", ("#0a84ff",)),
            "check": ("checkmark.circle.fill", ("#ffffff", "#30d158")),
            "warn": ("exclamationmark.circle.fill", ("#ffffff", "#ff9f0a")),
            "person": ("figure.seated.side.right", ("#0a84ff",)),
            "phone": ("iphone.gen3", ("#0a84ff", "#cfe5ff")),
            "point": ("hand.point.up.left.fill", ("#0a84ff",)),
            "chat": ("bubble.left.and.text.bubble.right.fill", ("#0a84ff",)),
            "pinch": ("hand.pinch.fill", ("#30d158",)),
        }.items()}
        boot = dict(lang=ui_language(), icons=icons, page=page, perms=self.app.permissions(),
                    launcher="" if APP_PATH else self.app.launcher_name(), login=login_enabled() if APP_PATH else None,
                    ais=self.ais(), ai=self.app.st.ai.id if self.app.st.ai else None,
                    calibrated=bool(self.app.st.model.ready), online=bool(self.app.st.speech.engine.online))
        html = html.replace("/*BOOT*/", "window.BOOT = " + json.dumps(boot) + ";")
        self.web.loadHTMLString_baseURL_(html, None)
        self.front()

    def front(self):
        NSApp.activateIgnoringOtherApps_(True)
        self.win.makeKeyAndOrderFront_(None)
        self.win.orderFrontRegardless()      # a menu bar app doesn't always get to the front by itself

    def ais(self):
        self.app.st.find_ais()
        return [dict(id=a.id, name=a.name, kind=a.kind, icon=ai_icon_uri(a)) for a in self.app.st.ais]

    def update_ais(self):
        ais = self.ais()
        chosen = self.app.st.ai
        js = f"window.setAIs && setAIs({json.dumps(ais)}, {json.dumps(chosen.id if chosen else None)})"
        self.web.evaluateJavaScript_completionHandler_(js, None)

    def update_perms(self):
        js = "window.setPerms && setPerms(" + json.dumps(self.app.permissions()) + ")"
        self.web.evaluateJavaScript_completionHandler_(js, None)

    def tell(self, name, *args):
        js = f"window.{name} && {name}({', '.join(json.dumps(a) for a in args)})"
        self.web.evaluateJavaScript_completionHandler_(js, None)

    def on_screen(self, r, main_h):
        """[x, y, w, h] in the page -> on screen, from the top left."""
        if not r:
            return None
        f = self.win.frame()
        return [f.origin.x + r[0], main_h - f.origin.y - f.size.height + r[1], r[2], r[3]]

    def close(self):
        self.win.orderOut_(None)


SETTINGS_URLS = {
    "camera": "x-apple.systempreferences:com.apple.preference.security?Privacy_Camera",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "input": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
}


def open_settings(pane):
    url = SETTINGS_URLS.get(pane)
    if url:
        subprocess.Popen(["open", url])
