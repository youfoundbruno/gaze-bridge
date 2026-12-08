# Gaze Bridge

**Control your Mac with your eyes, your voice and your hands — using only the webcam.**

Look at something and talk about it: Gaze Bridge works out what "this" means and tells
the AI you choose, or does it for you ("click this", "scroll down", "pin this note"). Point a finger
and your hand becomes a wand that drives the pointer across every screen. Everything
runs on your Mac: no video or audio leaves it, unless you choose an online service for speech to text.

**[⬇ Download the latest version](https://github.com/youfoundbruno/gaze-bridge/releases/latest)** · Apple Silicon, macOS 14 or later · [or install it from Terminal](#install)

| Eyes + voice | Hands: the wand |
|---|---|
| ![Look at something, hold ⌘ and talk](docs/demo-gaze.gif) | ![Point to drive the pointer, pinch to click, hold to drag](docs/demo-wand.gif) |
| A soft glow follows your gaze and snaps onto the window or element you settle on. Hold **right ⌘** and talk: a command is done, anything else goes to your AI. | Point with your index finger: the pointer follows your hand over every display. A quick pinch clicks; pinch and hold 1 s to drag. |

<sub>The demos are illustrations drawn in the app's own visual style (`docs/make_demo.py`).
To record the real thing, turn on **Demo Mode (Show in Recordings)** in the menu bar.</sub>

## What it does

- **Gaze tracking from the webcam** — MediaPipe face and iris landmarks, a per-screen
  calibrated model, head-pose fusion and multi-display support. It knows how precise it
  is right now and acts at the **screen**, **window** or **element** level accordingly.
- **Three ways, together or alone** — **Hand Control** (recommended), **Eye Control**, and your voice alone. The first two each have one
  switch in the menu. Turn one off and its options disappear. With both off the camera is
  off too, and your voice goes by the keyboard and the mouse, which can do less: hold right ⌘ to write in the
  field you're in, or to ask your AI about the window under the pointer.
- **Talk to the AI you choose** — Claude, ChatGPT, Codex, Cursor, Antigravity, Grok, T3 Code
  and others, or a tool running in Terminal or iTerm such as Claude Code or Codex. Hold right ⌘ or show 🤙, speak (any language, transcribed on-device
  with Whisper on MLX), let go: it gets your words plus what you were looking at
  (app, window, element, text, URL and a marked screenshot).
- **Voice commands** — hold right ⌘: "click", "double click", "scroll down", "focus",
  "type …", "send", "pin". In a text field, anything else you say is written there. Say
  "open the second link" and your AI works out what to click, then asks you first.
- **Hand Control** — the wand (point, pinch to click, hold to drag, even files between
  screens or onto your iPhone), V-sign scroll, open palm to pause, thumbs up for Return, pinch and hold a text field to dictate into it,
  swipe to switch Spaces, and **air writing** (hold right ⇧ and write with your finger).
- **iPhone** — control iPhone
  Mirroring with your hand and voice; AirDrop by dropping on a "Send to iPhone" spot.
- **A native menu bar app** — Liquid Glass status pills, onboarding, live permission
  checks, a hand guide, camera and Desk View panels, Demo Mode and Open at Login.
- **Works with your AI tools** — a built-in MCP server (`get_gaze_target`, `get_gaze_history`,
  `gaze_control`) so Claude Code, Codex, Cursor and others can look up what you mean by "this".

```
webcam ─► MediaPipe face + iris + hands ─► calibrated gaze model ─► smoothing ─► fixations
                                                                            │
          macOS Accessibility: app / window / element / text / URL  ◄───────┤
          screenshot crop with a ring at the gaze point              ◄──────┘
                                   │
            local HTTP (127.0.0.1:47800) ─► MCP server "gaze" ─► your AI tool
```

## Requirements

- A Mac with **Apple Silicon** (M1 or later) — on-device speech recognition uses MLX.
- **macOS 14** or later (the Liquid Glass look needs macOS 26; older versions get a
  frosted fallback).
- A webcam (the built-in one works; one on top of the screen you look at works best).
- About **2 GB** free. Before macOS 26, also 1.6 GB for the speech model, downloaded on
  first use.

## Install

### Download the app

1. Download the `.dmg` from the **[latest release](https://github.com/youfoundbruno/gaze-bridge/releases/latest)** (about 460 MB).
2. Open it and double-click the eye. It copies itself to Applications, opens and ejects the download.

**Or paste this in Terminal.** It downloads the latest release and starts the same installer:

```bash
curl -fL# -o /tmp/Gaze-Bridge.dmg "$(curl -fsSL https://api.github.com/repos/youfoundbruno/gaze-bridge/releases/latest | grep -o 'https://[^"]*arm64\.dmg')" && open "$(hdiutil attach -nobrowse /tmp/Gaze-Bridge.dmg 2>/dev/null | grep -o '/Volumes/.*')/Gaze Bridge.app"
```

The welcome guide walks you through permissions and calibration. Camera and Screen Recording
are optional, and it shows what each permission adds:

<img src="docs/permissions.png" width="560" alt="The permissions page: what is allowed, and what you can do with it">

**To remove it:** turn off **Open at Login** in the menu, quit, and move the app to the Trash. Your settings
and calibration are in `~/.gaze-bridge`, and Whisper, if you used it, in `~/.cache/huggingface`.

### Or run from source

```bash
git clone https://github.com/youfoundbruno/gaze-bridge.git
cd gaze-bridge
./setup.sh                                   # Python env + face and hand models
.venv/bin/python -m gazebridge.tracker -v    # start it
```

`setup.sh` needs [uv](https://docs.astral.sh/uv/) and **Python 3.11 from
[python.org](https://www.python.org/downloads/macos/)** (the app bundles that framework
build). It creates `.venv` with the exact versions in `requirements.lock` and downloads the
MediaPipe face (3.7 MB) and hand (7.5 MB) models from Google.

When run from a terminal, macOS asks for permissions for that terminal app: **Camera**,
**Microphone**, **Accessibility**, **Screen Recording** and **Input Monitoring** (System
Settings → Privacy & Security).

## Build the app

```bash
app/build.sh             # -> build/Gaze Bridge.app
app/build.sh --install   # ...and copy it to /Applications
```

The app is self-contained: a small native launcher (`app/launcher.c`) starts a bundled
copy of Python 3.11 with every library from `.venv`, the models and the `gazebridge`
package. Because the launcher starts it, macOS shows permissions as **Gaze Bridge**. The
icon is drawn by `app/make_icon.py`. Logs go to `~/.gaze-bridge/gaze-bridge.log`.

Signing: the build uses your **Apple Development** certificate if you have one (so
permissions survive rebuilds), otherwise an ad-hoc signature. Set
`GAZE_SIGN_IDENTITY="…"` to choose.

## Release: sign and notarize for any Mac

```bash
# once, on the Mac that signs:
xcrun notarytool store-credentials gaze-bridge --apple-id you@example.com --team-id TEAMID
# then:
app/release.sh                     # -> dist/Gaze-Bridge-<version>-arm64.dmg
app/release.sh --publish v1.1.0    # ...and publish it as a GitHub release (gh CLI)
```

`release.sh` signs every binary with your **Developer ID Application** certificate,
hardened runtime and a secure timestamp (`app/entitlements.plist` allows the camera,
microphone, JIT for Numba/MLX and loading the bundled libraries), sends the app to
Apple's notary service, staples the ticket and packs it in a disk image. Its install
window is drawn by `app/make_dmg.py`; the double-click install is `app/installer.m`.

## Using it

| Eye and Hand Control on | Only Eye Control on | Camera off |
|---|---|---|
| <img src="docs/menu.png" width="280" alt="The whole menu"> | <img src="docs/menu-eyes.png" width="280" alt="The menu with Hand Control off"> | <img src="docs/menu-off.png" width="330" alt="The menu with the camera off"> |

**Talk to …** lists the AI apps and tools found on your Mac:

<img src="docs/menu-ai.png" width="200" alt="Claude, ChatGPT, Claude Code, Codex CLI, Gemini CLI">

- **First launch** opens the welcome guide, and so does installing again after deleting the app
  (your calibration and settings are kept). Calibration follows 13 dots on each display
  (about 25 seconds per screen). It's saved in `~/.gaze-bridge/`.
- The built-in camera is used if there is one. Choose another in the menu bar (**Camera**), then recalibrate.

Options:

| flag | what it does |
|---|---|
| `--cursor fixation` | When you rest your eyes somewhere, the pointer jumps there and snaps onto the button or link. Pair it with Voice Control's "click". |
| `--cursor follow` | The pointer follows your gaze continuously (jittery). |
| `--gaze-scroll` | Look at the top or bottom edge of a window to scroll it. |
| `--mouse-as-gaze` | Test mode: the mouse pointer stands in for your eyes. Needs no camera or calibration. |
| `--preview`, `--no-overlay` | Open the camera panel at start; hide the gaze ring. |
| `--composer-app BUNDLE_ID` | Add an app whose text box you dictate into (its text fields aren't treated as targets). |

### Precision levels: screen, window or element
The tracker continuously estimates how precise your gaze is. It uses each screen's
calibration error, how far your head is from where you calibrated, how far you're
turned away, and how much the gaze is jittering. From that it decides how much it can
claim:

| level | when | what's selected | what your AI gets |
|---|---|---|---|
| **element** | facing the calibrated screen, head in place, steady (±160 pt or better) | the element under the glow | element details + close-up + full screen |
| **window** | less precise (up to ±450 pt) | the window you're looking at (bold outline) | window name/URL + window screenshot + full screen, and a note to ask if unclear |
| **screen** | worse, e.g. the far screen | the whole screen (soft edge glow) | a full screenshot, and a note to infer from your words or ask |

- **Commands respect the level.** "clica" needs element level, and "desce" and "foca"
  need window level. Otherwise you get "not precise enough — look closer" instead of a
  wrong click.
- **Head hints:** if you sit well away from where you calibrated (about 12 cm closer or
  farther, or 9 cm to a side) for a few seconds, an orange hint asks you back. It shows
  for a few seconds, at most about once a minute. Turn all hints off in the menu
  (**Show Hints**) or with `--no-guidance`.
- **Something in the way?** Twice a second it checks whether the camera can see you well, and
  says what's wrong and how to fix it: too dark, too much light behind you, glasses that
  reflect, eyes hard to see, too far, half out of the picture, not in view while you type,
  camera covered, tracking too slow, or walking around. A hint shows for a few seconds, at most
  every 15 minutes for the same thing. The menu keeps saying it for as long as it's true.
  It also tells you before a calibration starts. All on your Mac; no picture is kept.
- **No jumping:** an element stays selected for at least 2 seconds. While you hold a voice
  key, the selection and glow freeze, and what's highlighted when you press is exactly
  what your AI or the command acts on.
- **Tuning:** `--element-radius`, `--window-radius` and `--conf-scale` (lower = bolder).

### What you see
- **A soft blue glow** glides after your gaze with spring-like motion.
- **The element highlight:** when your eyes rest on a button, link or paragraph, a glowing
  outline snaps onto it and stays until you clearly look away. That's what "this"
  refers to, and what "clica" presses.
- **The window outline:** a faint line around the window you're looking at, which slides
  when you move to another window.
- **The screen-switch flash:** a short glow around the edge of a screen when you turn
  to it.
- **Ripples:** red when you start talking, green when a command is done.

None of these can be clicked, they never appear in screenshots or screen sharing, and
they don't hide while the tracker looks things up. Use `--glow-color '#ff9f0a'` to
change the colour, `--visual ring` for the old red ring, or `--visual none`.

### Optional head-only pointer (`--pointer head`)
Your head picks the screen and the pointer starts in its centre. Small head turns then
move it, and about ±8° reaches the edges (`--head-range`). It's off unless you pass the
flag; the default is still `hybrid`, described below.

### Steadier pointer: eyes for the area, head for the detail
By default (`--pointer hybrid`), your eyes jump the glow to an area and it rests there, so
eye-tracker noise doesn't shake it. Almost on the button, but not quite? **Keep looking at
it and turn your head a little that way.** The glow follows your nose (slowly = precise)
and the outline moves along to what's under it. It stays where you put it until you look
elsewhere (more than `--jump-radius`, 170 pt by default). Movements right after a glance,
tiny ones and quick shakes don't count. Menu → **Head Helps Move the Pointer** turns it
off; `--head-gain 1.5` makes it more sensitive. `--pointer eyes` is eyes only, without the
steadying.

### Two screens: head first, then eyes
Gaze is worked out in two stages:
1. **Which screen.** Your head position and angle pick the screen. When you switch
   screens your head turns a lot (often 20–30° between a laptop and an external display), so this
   step is reliable. It also waits for a clear change before switching, so it doesn't
   flicker when your head is half-way.
2. **Where on that screen.** Each screen has its own eyes-plus-head model. The model
   setup is chosen per screen during calibration.

When calibration moves to the other screen, it pauses to let you turn your head. Dots
recorded before your head turned are dropped automatically. The camera preview is
hidden while you calibrate.

### Head movement, drift and recalibration
- **You calibrate from one spot per screen, moving only your eyes.** Sit the way you usually do,
  turn your head to the screen, then keep it still. Which way your head
  faces picks the screen; your eyes and that angle find the point on it.
- **Small shifts are corrected by geometry.** Move 5 cm to the right at the same angles and
  you look 5 cm further right, so the gaze point is moved by that much, using the display's
  physical size. Turning or tipping your head is worked out the same way: raise it while you keep
  looking at one thing, and the gaze point stays there. Further away, precision drops from elements to windows.
- **The model reads head pose** (yaw, pitch, roll, distance) together with eye
  position, so moving your head a little is fine.
- **It learns from your clicks.** When you click near where it thinks you're looking,
  it adds that click as a calibration sample and refits. Turn this off with
  `--no-click-calibration`.
- **Sitting differently, or standing?** If you stay well away from your usual spot (about 10 cm
  or more) for some 15 seconds, or about 10 seconds when it's somewhere else altogether (you stood up, another
  chair), a pill at the top offers a quick calibration: keep looking at it, show 👍 or tap right ⌘ (👎 sends it away), and 5 dots
  (about 10 seconds) teach it this position too. The same goes when your head stays in place but you hold it
  differently for about half a minute: leaning back, working in bed, or after tilting the screen.
  Nodding or looking at your phone doesn't count. It's remembered next to the first one, up
  to 4 per screen. Back in a learned position, there's nothing to do.
  Look at the offer and let it go, and it won't come back for that position for half an hour; if
  you missed it, it asks again after 2 minutes. It needs **Show Hints** on and enough light. Until a position
  is learned, it selects windows there, not single elements. It never asks while you're moving. You can also start it
  from the menu (Calibration) or say "quick calibration".
- **Start Over** (menu, Calibration) erases everything it learned about your eyes and
  calibrates from scratch.
- **`recenter`** shows one dot on the screen you're looking at and corrects that
  screen's offset in about 2 seconds. Use it
  after you change how you're sitting.
- **`recalibrate`** runs the full dot grid again. Use it after big changes, such as a
  different chair, different lighting or moving the laptop.

### What your AI gets to see
Each request goes with screenshots: the element or window you look at (or point at with the
wand), and the whole screen. **With Eye Control off**, the way your face points picks the
screen and all of it is sent (with the camera on for Hand Control; otherwise the mouse
pointer says what you mean). After a calibration it knows your screens; without one it goes
by how they're arranged in System Settings. No screenshot? The pill says why: macOS needs
**Screen Recording** for it (System Settings → Privacy & Security).

## The menu bar app

Gaze Bridge runs as a menu bar app (the eye icon, no Dock icon). The menu shows whether it can see you, which screen you're looking at and how precise it is right now. **Talk to …** picks your AI. **Eye Control** and **Hand Control** are the two main switches, and each shows its options only while it's on. **Camera**, **Microphone** and **Show Hints** are always there, under **Settings**. Anything not proven yet is under **Experimental**: bolder selection, pointer and scrolling by gaze, air writing, iPhone features, Desk View, Demo Mode and the MCP setup.

- **First launch** opens a short welcome guide: the three ways to control your Mac and why each permission is needed, the permissions one by one with live status, a practice page (point at dots, pinch a button, say your name, 👍), the AI you want to talk to (with links to get one if you have none) and, if you like, calibration for Eye Control. Reopen it from the menu ("How Gaze Bridge Works…") or with `--onboarding`. Menu → Hand Control → **Gesture Guide → All Gestures and Voice Commands…** lists everything.
- **Status pills** are Liquid Glass capsules at the top of the screen you're looking at. They show listening (with a live level meter), transcribing, sent, command done, and not precise enough. Position hints ("Come a little closer") appear just below them.
- **Language:** the interface follows your macOS language (English or Portuguese). Set `GAZE_BRIDGE_LANG=pt` or `en` to override it.
- **Hidden from screenshots:** the pills and glow are hidden from screenshots and screen sharing, so they never end up in what's sent to your AI.
- **Demo Mode (Show in Recordings):** for recording a demo, this menu switch makes the glow, wand, hints, hand guide and camera panels appear in screen recordings and screenshots. Turn it off again for normal use.
- **Turn Off Camera:** the item just under the status line releases the camera (its light goes off): no tracking, glow or gestures. The voice keys keep working, by keyboard and mouse (the same when Eye and Hand Control are both off):
  - **hold right ⌘ in a text field** and what you say is written there, as with the camera on. No screenshot is taken, and password fields are left alone;
  - **hold right ⌘ anywhere else** and your AI gets what you say with a picture of the window under the mouse pointer. Only "click", "double click", "scroll up", "scroll down" and "focus", said just like that, are done on the spot;
  - **start with “ask Claude”** (or your AI's name) to ask from inside a text field.

  The camera stays off after a restart, until **Turn On Camera** brings it all back, including the camera panel if it was open. (**Pause Tracking** is lighter: the camera stays on so an open palm can resume.) From scripts: `curl -sK ~/.gaze-bridge/key 'localhost:47800/menu?cmd=stop'` toggles it.
- **Open at Login** (app only): starts Gaze Bridge when you log in. Off until you turn it on, at the end of the guide or in the menu.

## Hand Control and phone

All of these use the same webcam and stay on your Mac.

- **Write in the air** (needs Hand Control): hold **right ⇧**. A glass writing pad appears. Pinch your thumb and index finger to put the pen down, write, and open your fingers to lift it. When you let go of ⇧, Apple's on-device handwriting recognition reads it and types the text where your cursor is. Big letters, one or two words at a time, work best. `--write-key none` turns it off.
- **Hand Signs with only Eye Control on** (menu → Hand Signs, on by default): 🤙 talks to your AI about what you're looking at, and 👍 or 👎 answers a question on screen: a quick calibration, or what your AI wants to click or type. ✋ held still for a second pauses tracking, and resumes it. Nothing else your hand does counts, and a thumb doesn't press Return.
- **Hand Control** (menu → Hand Control; on from the first start, `--no-gestures` starts without it):
  - **point** with your index finger to turn on the **wand**: the real pointer follows your hand across every screen;
  - with the wand on, a quick **pinch** (under 1 s) clicks, and two or three quick pinches are a **double or triple click** on the same spot. **Pinch and hold** 1 s, then move and release, to drag. You can drag files and windows between screens, or onto iPhone Mirroring;
  - **pinch and hold still on a control** to talk to it. It gets a coloured outline, and the listening pill shows right beside it. Let go when you're done. Works in apps and web pages:
    - a **text field** writes what you say. Password fields are left alone;
    - a **list, menu, radio buttons or tabs** show their options big and numbered: say the name or the number. Where nothing is ticked yet, or in a menu that does things, only an exact name or a number counts;
    - a **switch or checkbox**: "on" or "off";
    - a **slider**: "40 percent", "half", "a bit more";
    - a **number**: "12", "two more"; a **rating**: "4";
    - a **date, time, month or week**: "next Friday", "half past two", "tomorrow at 3 pm". If you only say the day, it asks for the hour;
    - a **colour** (Chrome): "dark green";
    - a **list with several choices**: "ham and onion". Naming ones that are all ticked already unticks them;
    - a **file** button opens the file window and searches it for the name you say;
    - **email, phone and web address** fields write it properly: "ana at example dot com" becomes ana@example.com;
    - move your hand while holding to drag instead;
  - **pinch a list or menu** (no hold) for the same big numbered options, and pinch the one you want. Pinch outside to close it;
  - **pinch a date, time, number, colour or small slider** for a helper made for the hand: a big calendar (pinch its title to jump years), a clock, a number pad, colour swatches or slider steps. Wide sliders, such as a video's, still take a plain click. Safari and apps open their own colour panel;
  - a quick **pinch** without the wand clicks the element your eyes selected;
  - **two fingers ✌️** moved up or down scroll, even while the wand is on (it switches the wand off);
  - **two fingers ✌️ flicked sideways** go back (left) or forward (right), in browsers, Finder and other apps with a Back menu item;
  - an **open hand** ✋ held still for a second, fingers up, pauses eye and hand tracking. Lower it and do the same again to resume;
  - the **call sign** 🤙 (thumb and little finger out) talks to your AI about what you're looking at, or pointing at with the wand, also while you're in a text field. Keep it up while you talk, beside your face and not in front of your mouth. Lower your hand to send; 👎 cancels. Nobody else's voice can start it. In a noisy place, menu → **🤙 Only When My Lips Move** (off by default) uses only sound from around the moments your lips move, so people talking before, after or between your words are left out (not while you talk). If the camera can't see your mouth well, all the sound is used;
  - a **thumbs up** 👍 says yes to a question on screen. Otherwise it goes to the next field while you fill in a form, and submits on the last one. Everywhere else it presses Return, which sends in most chats and search boxes. Right after dictating, it waits until your words are in;
  - a **thumbs down** 👎 held for a moment says no to a question on screen. Otherwise it undoes. Right after Gaze Bridge changed a date, switch, slider, list or other control, or went back, it puts that back. Otherwise it's the app's own undo (⌘Z). It also closes an open list;
  - an **open hand** held up, then **swiped left or right**, changes desktop (Space), in the same direction as on your trackpad: to the left brings the desktop on the right. With no desktop on that side, it says so.
  - Each sign counts once: lower your hand before you repeat it. A hand resting on your face doesn't count, and neither does one more than about 2 m away, except for a 👍 or 👎 that answers a question on screen.
- **iPhone Mirroring** (needs Hand Control for touch; not available in the EU):
  - while it's in front, your hand becomes a finger on the phone: pinch to tap, pinch and move to swipe;
  - voice commands (right ⌘): "home", "app switcher", "open Messages on iPhone", "type …";
  - air writing is typed straight into the phone.
- **Hand guide:** while gestures are on, a small card in the top-right corner shows what the camera sees. The blue box is the area where your hand reaches every corner of your screens; the dot is your hand. It shows the pose it reads (Wand, Pinch, Palm…) and a tip when tracking struggles, for example "Bring your hand closer". The menu has a collapsible **Gesture Guide** listing every gesture.
- **Send to iPhone (AirDrop):** while you drag a file or link with the wand, a "Send to iPhone" spot appears near the bottom of the screen (not when you move a window or select text). Drop it there and the AirDrop sheet opens; pick your iPhone. Turn on "Show iPhone Drop Spot" in the menu to use it with normal mouse drags too.
- **Camera and Desk View:** "Show Camera" opens a live view of the tracking camera on the screen you're looking at, with your irises and your hand box marked. "Show Desk View" shows the top-down desk picture when a Desk View camera exists: an iPhone used as the Mac's webcam (Continuity Camera), or a Mac with a Center Stage camera. A regular built-in camera like the MacBook Pro's can't see the desk.
- **Position hints** ("Come a little closer") now appear at the top of the screen you're looking at, just under the status pill.
- **Calmer visuals:** turn off "Glow Follows Your Eyes" to keep only the element, window or screen highlight. "Bolder Element Selection" picks single elements at lower confidence. All menu settings are remembered.

## Connect your AI tools (MCP)

In the menu, **Experimental → Let AI Tools See What You Look At** copies the setup for Claude Code, Codex or
any other MCP tool. From source, for Claude Code:

```bash
claude mcp add --scope user gaze -- "$PWD/.venv/bin/python" "$PWD/gazebridge/mcp_server.py"
```

Run this from this folder, then start a new session. It adds three tools:

- `get_gaze_target`: the thing you looked at last (or the one you pinned), with a
  screenshot.
- `get_gaze_history`: your recent glances, for "compare these two".
- `gaze_control`: `pin`, `recalibrate`, `recenter`, `cursor_on`, `cursor_off`,
  `scroll_on`, `scroll_off`, `overlay`, `status`. You can just say
  "recalibrate my eyes".

The server's instructions tell the tool to look up your gaze whenever you point at
something without naming it.

## Look and talk (push-to-talk)

**Hold Right Command** while looking at something, and speak in Portuguese, English or
any other language. Let go when you're done. The tracker then:
1. captures a close-up of where you were looking, plus the whole screen, both marked
   with a red ring;
2. turns what you said into text, offline on your Mac unless you choose otherwise (see Speech to text);
3. focuses your AI's message box, pastes both images and the message, and sends it.
   If the app isn't there, nothing is pasted anywhere: your message is put on the clipboard.

- **In a code editor** (Cursor, Antigravity, Windsurf, T3 Code) it only pastes into the chat
  box, so open the chat panel first. If it can't find the box, the message is on the clipboard.
- **In Terminal or iTerm** it finds the tab where the tool is running and sends one line, with
  the screenshots as file paths. It never pastes at a shell prompt, or while the
  tool is asking you to allow something. macOS asks once for
  permission to control Terminal.

The message includes the app, window, element, URL and nearby text.

| | |
|---|---|
| **Hold Right Command** | First it checks for a command about what you're looking at: "clica / click", "clique duplo / double click", "desce / scroll down" (add "muito" or "a lot" for more), "sobe / up", "foca / focus" (bring that window forward), "escreve … / type …", "envia / send" (presses Return), "marca / pin", "recentrar", "recalibrar". |
| **…in a text field** | Anything else you say is written there. Return is only pressed when you say "envia / send". Password fields are left alone. "Ask Claude …" asks your AI instead. While you point with the wand, it's about what you point at, not the field. |
| **…anywhere else** | Your AI gets it, with a screenshot of what you mean. |
| **…or something to do** | Outside a text field, a request that starts like an action ("open the second link", "arquiva este email"): your AI picks the button or writes the text, and a pill shows what it wants to do. **Tap Right Command** (or hold it and say "yes / sim", or show 👍) to go ahead; ignore it and nothing happens. It takes a few seconds, and needs Claude Code or Codex installed and signed in; other AIs get your request as a message. |
| **Press any other key while holding** | Cancels, so shortcuts like ⌘C keep working. |
| **Say "cancelar / cancel"** | Sends nothing. |

- **Status pill:** shows Listening, transcribing, sent or not understood at the top of
  the screen you're looking at. It never takes keyboard focus.
- **Permissions:** the app you start the tracker from also needs **Microphone** and
  **Input Monitoring** (for the hotkeys).
- **Speech to text** (menu bar → **Speech to Text**):

  | Engines | Languages I Speak |
  |---|---|
  | <img src="docs/menu-speech.png" width="300" alt="Offline: macOS, Whisper Small, Turbo and Large. Internet: OpenAI, Mistral, Groq, ElevenLabs, Deepgram"> | <img src="docs/menu-languages.png" width="200" alt="Choose one or two languages"> |


  | | | |
  |---|---|---|
  | **Offline** | macOS (default) | macOS 26 or later. Pick one or two languages: both listen, and the one that is surer wins, so each request can be in either. macOS downloads a language once. |
  | **Offline** | Whisper Small, Turbo, Large | Any language. 0.5, 1.6 or 3.1 GB, downloaded once from Hugging Face. Turbo is the default before macOS 26. |
  | **Internet** | OpenAI, Mistral, Groq, ElevenLabs, Deepgram | With your own API key, kept in your Keychain. Your recording is sent to that service, which may charge you. If it can't be reached, macOS does it and the pill says so. |

  `--whisper-model` uses any other MLX Whisper model.
- **Microphone:** choose it in the menu bar (**Microphone**). Automatic uses the one from System
  Settings, and skips virtual microphones, and Bluetooth ones while there is another.
- Useful options: `--no-auto-send` (paste so you can review, then say "envia"),
  `--ask-key right_option` (a second key that always asks your AI, never a command), `--target-app <bundle id>` (an app that isn't in the menu's Talk to list),
  `--no-voice`.
- **Starting by voice instead of a key:** add a Voice Control phrase (for example "hey
  Claude") that runs a Shortcut with `curl -sK ~/.gaze-bridge/key localhost:47800/ask`. It then listens
  until you stop talking. `/command` does the same for commands.

## Hands-free control with Voice Control

Turn on **System Settings → Accessibility → Voice Control**. Built-in phrases that
help here: "click", "scroll down", "show numbers", "show grid", "press Command Return".

To make your own phrases (Voice Control → Commands → +), first create a Shortcut with
a **Run Shell Script** action, then set the command's Perform to **Run Shortcut**:

| say | Shortcut runs |
|---|---|
| "pin this" | `curl -sK ~/.gaze-bridge/key localhost:47800/pin` |
| "recenter eyes" | `curl -sK ~/.gaze-bridge/key localhost:47800/recenter` |
| "recalibrate eyes" | `curl -sK ~/.gaze-bridge/key localhost:47800/calibrate` |
| "eye cursor" | `curl -sK ~/.gaze-bridge/key localhost:47800/cursor` (toggles on and off) |
| "eye scroll" | `curl -sK ~/.gaze-bridge/key localhost:47800/scroll` (toggles on and off) |

Only tools that show the key in `~/.gaze-bridge/key` get an answer (`-K` hands it to curl), and only your account
can read it. Shortcuts made for 1.0 need `-K ~/.gaze-bridge/key` added.

From a terminal, the same commands are `./gazectl status|target|pin|recenter|calibrate|cursor|scroll|history`.

**A typical review loop:**
1. Look at a spot in an artifact and say "pin this".
2. Look at the Claude box and dictate: "the spacing under this heading is too big".
3. Say "press Command Return". Claude fetches the pinned target and fixes it.

## Limits

- **Webcam accuracy** is roughly 1–4 cm on screen. That's enough for a paragraph, a
  card or a button group, not a single word. Snapping to the element under your gaze
  and the screenshot crop make up for most of this.
- **For better accuracy**, use a webcam on top of the monitor you're looking at, light
  from the front, and recalibrate often. Better still is a hardware eye tracker (for
  example, Tobii through Talon), which this design could take its gaze points from
  instead of the webcam.
- **Two screens:** a display far from the camera is less accurate, because your eyes
  move less (as seen from the camera) when you look at it. Calibrate both screens, or calibrate only one with
  `curl -sK ~/.gaze-bridge/key 'localhost:47800/calibrate?display=1'`.
- **Electron and Chromium apps** (Claude, VS Code, Chrome) are switched into full
  accessibility mode at start. The first glance at an app opened later may only return
  its window.

## Privacy

Video stays on your Mac, and so does audio unless you choose an online service under Speech to Text. What you say goes to the AI you chose in two cases: when
you talk to it (your words, what you were looking at or had the mouse over, and screenshots), and when you give a
command in your own words (your words plus the window's title and the names of its buttons and
fields; screenshots too if it turns out to be a question, or if your AI has no command-line tool). For commands the AI runs locked down (read-only, no web access), can only pick
from a short list of actions, and can't click or write until you confirm. AI tools you connect
can also ask the local MCP server for your gaze target. The local server only answers tools on your Mac
that have your key (curl, Shortcuts, the MCP server) and refuses requests from web pages. While you look around,
screenshots are only kept after an AI tool asked what you look at, for ten minutes each time. Calibration, settings and
screenshots live in `~/.gaze-bridge/`, which only your account can read. Screenshots taken while you talk are deleted right away when nothing is sent. Those sent with a question are
deleted after a week, the others after a day (at the next start). The log never holds what you say or what is on screen.
The camera turns off while the screen is locked or asleep.

## Project layout

| path | what |
|---|---|
| `gazebridge/tracker.py` | camera loop, gaze model, UI, HTTP API, hotkeys |
| `gazebridge/hands.py` | hand tracking, gestures, wand, air writing, phone glance |
| `gazebridge/controls.py`, `spoken.py` | lists, switches, sliders and forms; matching what you said to them |
| `gazebridge/conditions.py` | can the camera see you well: light, glare, distance |
| `gazebridge/ui_native.py` | menu bar, pills, panels, onboarding (AppKit via PyObjC) |
| `gazebridge/glow.py` | the gaze glow and highlights (Core Animation) |
| `gazebridge/voice.py`, `actions.py` | push-to-talk, Whisper, commands |
| `gazebridge/speech.py`, `app/speech.swift` | speech to text: macOS, Whisper and online services; API keys in the Keychain |
| `gazebridge/lips.py` | keeps only the sound from when your lips move (call sign) |
| `gazebridge/iphone.py` | iPhone Mirroring control |
| `gazebridge/mcp_server.py` | MCP server for AI tools |
| `gazebridge/ai.py` | finds your AI apps, reaches terminal tabs, turns requests into actions |
| `app/` | launcher, icon, build and release scripts |
| `docs/` | README demos and the script that draws them |

## License

[MIT](LICENSE). Bundled in the app: Python (PSF License), MediaPipe and its models
(Apache 2.0), OpenCV (Apache 2.0), PyObjC (MIT), MLX and MLX Whisper (MIT), OpenAI
Whisper weights (MIT), PyTorch (BSD) and their dependencies, under their own licences.
