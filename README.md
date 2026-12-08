# Gaze Bridge

**Control your Mac with your hand, your eyes or just your voice.**

Point at something, pinch to click, or say what you want. Gaze Bridge knows what you mean by "this" and tells
the AI you choose. All it needs is your Mac's camera and microphone.

**[⬇ Download the latest version](https://github.com/youfoundbruno/gaze-bridge/releases/latest)** · Free and open source · Apple Silicon, macOS 14 or later · [or install it from Terminal](#install)

The camera image never leaves your Mac. Neither does your voice, unless you choose an online speech service.
When you talk to your AI, it gets your words and a screenshot. [More on privacy](#privacy)

## Three ways to control your Mac

Use one, or mix them.

### ☝️ Hand Control (recommended)

Point with your index finger and the pointer follows your hand over every display. A quick pinch clicks. Pinch, hold for a second and move to drag.

<img src="docs/demo-wand.gif" width="640" alt="Point to move the pointer, pinch to click, hold and move to drag a file to another screen">

### 👀 Eye Control

Look at something and it lights up: the screen, the window or a single button, depending on how sure it is. Hold **right ⌘** and say "click", or ask your AI about it.

<img src="docs/demo-gaze.gif" width="640" alt="Look at a button, hold right ⌘ and say what you want">

### 🎙 Voice only

No camera, more limited. Hold **right ⌘** in a text field and it writes what you say. Hold it anywhere else and your AI gets your question with a picture of the window under the pointer.

<img src="docs/demo-voice.gif" width="640" alt="Hold right ⌘ to write in a text field, or to ask your AI about the window under the pointer">

## Fill in a form with your hand

1. 🤏 **Pinch a field and hold still** for a second, then say what goes in. Let go and it's filled in.
2. 👍 **Thumbs up** goes to the next field.
3. 👍 **Thumbs up on the last field** sends the form. If it can't find the button, it asks you to pinch it.

<img src="docs/demo-form.gif" width="640" alt="Pinch a field, say what goes in, thumbs up for the next field, thumbs up again to send">

It also works on lists ("Portugal"), dates ("next Friday"), sliders ("70 percent") and switches ("on"). 👎 undoes. Password fields are left alone. In a chat or a search box, 👍 presses Return.

## All the gestures

| | gesture | what it does |
|---|---|---|
| ☝️ | Point | moves the pointer, on every screen |
| 🤏 | Pinch | clicks (twice: double click) |
| 🤏 | Pinch, hold 1 s, move | drags |
| 🤏 | Pinch and hold still on a field, list or slider | you say what goes in |
| 🤏 | Pinch selected text | copy, replace by voice, ask your AI… |
| ✌️ | Two fingers up or down | scrolls |
| ✌️ | Two fingers flicked left or right | back, forward |
| 🤙 | Call sign, held up | talks to your AI. Lower your hand to send |
| 👍 | Thumbs up | yes, next field, or Return |
| 👎 | Thumbs down | no, or undo |
| ✋ | Open hand, swiped left or right | changes desktop |
| ✋ | Open hand, held still for 1 s | pauses, and resumes |

Each sign counts once: lower your hand before you repeat it. [Every detail](#hand-control-in-detail)

<sub>The demos are illustrations drawn in the app's own visual style (`docs/make_demo.py`).</sub>

## Install

You need a Mac with **Apple Silicon** (M1 or later), **macOS 14** or later and about **1 GB** free (the app takes 0.7 GB).
Before macOS 26, the speech model is another 1.6 GB, downloaded on first use. The built-in camera is enough, and voice only needs none.

1. Download the `.dmg` from the **[latest release](https://github.com/youfoundbruno/gaze-bridge/releases/latest)** (about 160 MB).
2. Open it and double-click the eye. It copies itself to Applications, opens and ejects the download.

**Or paste this in Terminal.** It downloads the latest release and starts the same installer:

```bash
curl -fL# -o /tmp/Gaze-Bridge.dmg "$(curl -fsSL https://api.github.com/repos/youfoundbruno/gaze-bridge/releases/latest | grep -o 'https://[^"]*arm64\.dmg')" && open "$(hdiutil attach -nobrowse /tmp/Gaze-Bridge.dmg 2>/dev/null | grep -o '/Volumes/.*')/Gaze Bridge.app"
```

The welcome guide then takes you through the permissions, lets you practise the gestures, and helps you pick your AI. Calibrating
your eyes is optional. Camera and Screen Recording are optional too, and it shows what each permission adds:

<img src="docs/permissions.png" width="560" alt="The permissions page: what is allowed, and what you can do with it">

**To remove it:** turn off **Open at Login** in the menu, quit, and move the app to the Trash. Your settings
and calibration are in `~/.gaze-bridge`, and Whisper, if you used it, in `~/.cache/huggingface`.

## The menu

Gaze Bridge lives in the menu bar: click the eye. **Eye Control** and **Hand Control** each have a switch, and show their
options only while they're on. With both off, the camera is off too, and it's voice only.

| Eye and Hand Control on | Only Eye Control on | Camera off |
|---|---|---|
| <img src="docs/menu.png" width="280" alt="The whole menu"> | <img src="docs/menu-eyes.png" width="280" alt="The menu with Hand Control off"> | <img src="docs/menu-off.png" width="330" alt="The menu with the camera off"> |

- **How Gaze Bridge Works…** opens the welcome guide again. **Gesture Guide → All Gestures and Voice Commands…** lists everything.
- **Messages** appear as small pills at the top of the screen you're looking at, or beside the field you're talking to. They're hidden from
  screenshots and screen sharing, so your AI never sees them. **Show Hints** turns tips like "Come a little closer" on or off.
- **Camera:** the built-in one is used if there is one. If you choose another, recalibrate your eyes.
- **Turn Off Camera** releases the camera (its light goes off): no tracking, glow or gestures. [Right ⌘](#right--one-key-for-your-voice) still works, and your AI gets a
  picture of the window under the pointer. It stays off after a restart, until you choose **Turn On Camera**. **Pause Tracking** is lighter: the camera stays on, so an open hand can resume.
- **Open at Login** starts Gaze Bridge when you log in. It's off until you turn it on.
- **Language:** English or Portuguese, like your macOS.

## Talk to your AI

**Talk to …** in the menu lists the AI apps and tools found on your Mac: Claude, ChatGPT, Codex, Gemini, Grok, Cursor, Antigravity,
Windsurf, T3 Code and others, or a tool running in Terminal or iTerm, such as Claude Code or Codex CLI.

<img src="docs/menu-ai.png" width="200" alt="Claude, ChatGPT, Claude Code, Codex CLI, Gemini CLI">

Show 🤙 or hold **right ⌘**, speak, then let go. Your words are turned into text, pasted into your AI's message box with the
screenshots, and sent. If the app isn't there, nothing is pasted anywhere: your message is put on the clipboard.

- **In a code editor** (Cursor, Antigravity, Windsurf, T3 Code) it only pastes into the chat
  box, so open the chat panel first. If it can't find the box, the message is on the clipboard.
- **In Terminal or iTerm** it finds the tab where the tool is running and sends one line, with
  the screenshots as file paths. It never pastes at a shell prompt, or while the
  tool is asking you to allow something. macOS asks once for
  permission to control Terminal.

**What it gets:** your words, the app, window, element, web address and nearby text, and screenshots of the element or window you look at (or point at) and of the whole screen. **With Eye Control off**, the way your face points picks the
screen and all of it is sent (with the camera on for Hand Control; otherwise the mouse
pointer says what you mean). After a calibration it knows your screens; without one it goes
by how they're arranged in System Settings. No screenshot? The pill says why: macOS needs
**Screen Recording** for it (System Settings → Privacy & Security).

## Right ⌘: one key for your voice

Hold it, speak, let go. Pressing any other key meanwhile cancels, so shortcuts like ⌘C keep working. "Cancel" sends nothing.

| where you are | what happens |
|---|---|
| **In a text field** | It writes what you say. Say "send" to press Return, or start with "ask Claude" (or your AI's name) to ask instead. Password fields are left alone. While you point with the wand, that's the field you pinched, or the one 👍 led to from there. |
| **Anywhere else** | Your AI gets your question, with a screenshot of what you mean. |
| **Anywhere else, and it's something to do** ("open the second link") | Your AI works out what to click or write, and a pill asks you first. Tap right ⌘, say "yes" or show 👍 to go ahead; ignore it and nothing happens. Needs Claude Code or Codex installed and signed in; other AIs get it as a message. |

These commands are done on the spot, about what you look at or point at:

| English | Português | |
|---|---|---|
| "click", "double click" | "clica", "duplo clique" | |
| "scroll down", "scroll up" | "desce", "sobe" | add "a lot" or "muito" for more |
| "focus" | "foca" | brings that window forward |
| "type …" | "escreve …" | |
| "send" | "envia" | presses Return |
| "pin this" | "marca isto" | remembers it for [AI tools you connect](#let-ai-tools-see-what-you-look-at-mcp) |
| "recenter", "quick calibration", "recalibrate" | "recentrar", "calibração rápida", "recalibrar" | |

### Say it your way

In a text field, with right ⌘ or by pinching it and holding:

| the field | you say | it writes |
|---|---|---|
| **Email, username** | "ana dot silva at example dot com", "ana ponto silva arroba exemplo ponto pt" | ana.silva@example.com, ana.silva@exemplo.pt |
| | in pieces: "ana", "at", "gmail", "dot com" | ana, @, gmail, .com |
| | spelled: "B R U N O at gmail dot com" | bruno@gmail.com |
| **Web address** | "example dot com slash about" | https://example.com/about |
| **Phone** | "plus 351, nine one two, double three…" | +351 91233… |
| **Postcode, code, card, tax number** | "1000 dash 205", "four two nine one" | 1000-205, 4291 |
| **Price, amount, age** | "twelve point five euros" | 12.5 |

It goes by the field's type, label, example text or name on the page.

| English | Português | |
|---|---|---|
| "next field" | "próximo campo" | like 👍, but never sends |
| "scratch that", "delete that" | "apaga isso" | undoes the last words |
| "clear the field" | "limpa o campo" | one-line fields only |
| "new line", "new paragraph" | "nova linha", "novo parágrafo" | in longer texts |
| "select all", "copy that", "paste here" | "seleciona tudo", "copia isso", "cola aqui" | |
| "change Lisbon to Porto" | "muda Lisboa para Porto" | changes just that |
| "delete Lisbon", "delete the last word" | "apaga Lisboa", "apaga a última palavra" | |
| "start over, Ana Costa" | "começa de novo, Ana Costa" | replaces everything (not in long texts) |

Pinch and hold the same field again to add more: in a one-line field the words go at the end, in a longer text where you pinched.

With the camera off, only "click", "double click", "scroll up", "scroll down" and "focus" work outside a text field.

### Speech to text

| Engines | Languages I Speak |
|---|---|
| <img src="docs/menu-speech.png" width="300" alt="Offline: macOS, Whisper Small, Turbo and Large. Internet: OpenAI, Mistral, Groq, ElevenLabs, Deepgram"> | <img src="docs/menu-languages.png" width="200" alt="Choose one or two languages"> |

| | engine | |
|---|---|---|
| **Offline** | macOS (default) | macOS 26 or later. Pick one or two languages: both listen, and the one that is surer wins, so each request can be in either. macOS downloads a language once. |
| **Offline** | Whisper Small, Turbo, Large | Any language. 0.5, 1.6 or 3.1 GB, downloaded once from Hugging Face. Turbo is the default before macOS 26. |
| **Internet** | OpenAI, Mistral, Groq, ElevenLabs, Deepgram | With your own API key, kept in your Keychain. Your recording is sent to that service, which may charge you. If it can't be reached, macOS does it and the pill says so. |

- **Microphone:** choose it in the menu bar (**Microphone**). Automatic uses the one from System
  Settings, and skips virtual microphones, and Bluetooth ones while there is another.

## Hand Control in detail

It's on from the first start.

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
  - **email, username, phone, web address, code and price** fields write it properly. See [Say it your way](#say-it-your-way);
  - move your hand while holding to drag instead. On a text field, a small drift doesn't matter: pull clearly to select text;
- **pinch selected text** for its options: replace by voice, copy, cut, paste, delete, ask your AI, or **More…** for the app's own right-click menu. Text you can only read has copy, search and translate. **Pinch and hold it** to say the new words, or "make it shorter", "translate to English", "fix the spelling" (Claude or Codex does it and gets only that text). 👎 undoes it. In Chrome, that's text you selected with the wand, or a whole field;
- **pinch a list or menu** (no hold) for the same big numbered options, and pinch the one you want. Pinch outside to close it (outside a calendar or number pad, that pinch also clicks what's there);
- **pinch a date, time, number, colour or small slider** for a helper made for the hand: a big calendar (pinch its title to jump years), a clock, a number pad, colour swatches or slider steps. Wide sliders, such as a video's, still take a plain click. Safari and apps open their own colour panel;
- a quick **pinch** without the wand clicks the element your eyes selected;
- **two fingers ✌️** moved up or down scroll, even while the wand is on (it switches the wand off);
- **two fingers ✌️ flicked sideways** go back (left) or forward (right), in browsers, Finder and other apps with a Back menu item;
- an **open hand** ✋ held still for a second, fingers up, pauses eye and hand tracking. Lower it and do the same again to resume;
- the **call sign** 🤙 (thumb and little finger out) talks to your AI about what you're looking at, or pointing at with the wand, also while you're in a text field. Keep it up while you talk, beside your face and not in front of your mouth. Lower your hand to send; 👎 cancels. Nobody else's voice can start it. In a noisy place, menu → **🤙 Only When My Lips Move** (off by default) uses only sound from around the moments your lips move, so people talking before, after or between your words are left out (not while you talk). If the camera can't see your mouth well, all the sound is used;
- a **thumbs up** 👍 says yes to a question on screen. Otherwise it goes to the next field while you fill in a form, and submits on the last one. Everywhere else it presses Return, which sends in most chats and search boxes. Right after dictating, it waits until your words are in;
- a **thumbs down** 👎 held for a moment says no to a question on screen. Otherwise it undoes. Right after Gaze Bridge changed a date, switch, slider, list or other control, or went back, it puts that back. Otherwise it's the app's own undo (⌘Z). It also closes an open list;
- an **open hand** held up, then **swiped left or right**, changes desktop (Space), in the same direction as on your trackpad: to the left brings the desktop on the right. With no desktop on that side, it says so.
- Each sign counts once: lower your hand before you repeat it. A hand resting on your face doesn't count, nor one holding a cup, bottle or phone (macOS checks the picture, on your Mac). A closing hand or a turning wrist isn't a pinch, and while you type nothing counts. A hand more than about 2 m away only counts for a 👍 or 👎 that answers a question on screen. The wand is put down after 2.5 s without pointing.
- **Hand guide:** while gestures are on, a small card in the top-right corner shows what the camera sees. The blue box is the area where your hand reaches every corner of your screens; the dot is your hand. It shows the pose it reads (Wand, Pinch, Palm…) and a tip when tracking struggles, for example "Move a little closer".
- **Hand Signs with only Eye Control on** (menu → Hand Signs, on by default): 🤙 talks to your AI about what you're looking at, and 👍 or 👎 answers a question on screen: a quick calibration, or what your AI wants to click or type. ✋ held still for a second pauses tracking, and resumes it. Nothing else your hand does counts, and a thumb doesn't press Return.

## Eye Control in detail

Calibration follows 13 dots on each display, about half a minute per screen. It's only needed once.

- **A soft blue glow** glides after your gaze with spring-like motion.
- **The element highlight:** when your eyes rest on a button, link or paragraph, a glowing
  outline snaps onto it and stays until you clearly look away. That's what "this"
  refers to, and what "click" presses.
- **The window outline:** a faint line around the window you're looking at, which slides
  when you move to another window.
- **The screen-switch flash:** a short glow around the edge of a screen when you turn
  to it.
- **Ripples:** red when you start talking, green when a command is done.

None of these can be clicked, they never appear in screenshots or screen sharing, and
they don't hide while the tracker looks things up.

Menu → **Glow Follows Your Eyes** turns off the moving glow and keeps the highlights.

### Precision: element, window or screen

The tracker continuously estimates how precise your gaze is. It uses each screen's
calibration error, how far your head is from where you calibrated, how far you're
turned away, and how much the gaze is jittering. From that it decides how much it can
claim:

| level | when | what's selected | what your AI gets |
|---|---|---|---|
| **element** | facing the calibrated screen, head in place, steady (±160 pt or better) | the element under the glow | element details + close-up + full screen |
| **window** | less precise (up to ±450 pt) | the window you're looking at (bold outline) | window name/URL + window screenshot + full screen, and a note to ask if unclear |
| **screen** | worse, e.g. the far screen | the whole screen (soft edge glow) | a full screenshot, and a note to infer from your words or ask |

- **Commands respect the level.** "click" needs element level, and "scroll down" and "focus"
  need window level. Otherwise you get "not precise enough — look closer" instead of a
  wrong click.
- **Head hints:** if you sit well away from where you calibrated (about 12 cm closer or
  farther, or 9 cm to a side) for a few seconds, an orange hint asks you back. It shows
  for a few seconds, at most about once a minute. Turn all hints off in the menu
  (**Show Hints**).
- **Something in the way?** Twice a second it checks whether the camera can see you well, and
  says what's wrong and how to fix it: too dark, too much light behind you, glasses that
  reflect, eyes hard to see, too far, half out of the picture, not in view while you type,
  camera covered, tracking too slow, or walking around. A hint shows for a few seconds, at most
  every 15 minutes for the same thing. The menu keeps saying it for as long as it's true.
  It also tells you before a calibration starts. All on your Mac; no picture is kept.
- **No jumping:** an element stays selected for at least 2 seconds. While you hold a voice
  key, the selection and glow freeze, and what's highlighted when you press is exactly
  what your AI or the command acts on.
- **Tuning:** see [Options](#options).

### Eyes for the area, head for the detail

Your eyes jump the glow to an area and it rests there, so
eye-tracker noise doesn't shake it. Almost on the button, but not quite? **Keep looking at
it and turn your head a little that way.** The glow follows your nose (slowly = precise)
and the outline moves along to what's under it. It stays where you put it until you look
elsewhere. Movements right after a glance,
tiny ones and quick shakes don't count. Menu → **Head Helps Move the Pointer** turns it off.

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
  it adds that click as a calibration sample and refits.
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
- **Recenter** (menu, Calibration, or say "recenter") shows one dot on the screen you're looking at and corrects that
  screen's offset in about 2 seconds. Use it
  after you change how you're sitting.
- **Recalibrate** (menu, Calibration, or say "recalibrate") runs the full dot grid again. Use it after big changes, such as a
  different chair, different lighting or moving the laptop.

## Experimental

Not proven yet. You'll find these in the menu under **Experimental**, unless it says otherwise.

- **Write in the air** (needs Hand Control): hold **right ⇧**. A glass writing pad appears. Pinch your thumb and index finger to put the pen down, write, and open your fingers to lift it. When you let go of ⇧, Apple's on-device handwriting recognition reads it and types the text where your cursor is. Big letters, one or two words at a time, work best.
- **iPhone Mirroring** (needs Hand Control for touch; not available in the EU):
  - while it's in front, your hand becomes a finger on the phone: pinch to tap, pinch and move to swipe;
  - voice commands (right ⌘): "home", "app switcher", "open Messages on iPhone", "type …";
  - air writing is typed straight into the phone.
- **Send to iPhone (AirDrop):** while you drag a file or link with the wand, a "Send to iPhone" spot appears near the bottom of the screen (not when you move a window or select text). Drop it there and the AirDrop sheet opens; pick your iPhone. Turn on "Show iPhone Drop Spot" in the menu to use it with normal mouse drags too.
- **Camera and Desk View:** "Show Camera" opens a live view of the tracking camera on the screen you're looking at, with your irises and your hand box marked. "Show Desk View" shows the top-down desk picture when a Desk View camera exists: an iPhone used as the Mac's webcam (Continuity Camera), or a Mac with a Center Stage camera. A regular built-in camera like the MacBook Pro's can't see the desk.
- **Bolder Element Selection** picks single elements when it's less sure. **Pointer Follows Gaze** moves the pointer to where your eyes rest, and **Scroll by Looking at Edges** scrolls the window.
- **Demo Mode (Show in Recordings)** makes the glow, wand, hints, hand guide and camera panels appear in screen recordings. Turn it off again for normal use.

### Let AI tools see what you look at (MCP)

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

- **Camera:** the image stays on your Mac and is never recorded. The camera turns off while the screen is locked or asleep.
- **Voice:** stays on your Mac, unless you choose an online service under Speech to Text.
- **When you talk to your AI**, it gets your words, what you were looking at or had the pointer over, and screenshots.
- **When you ask it to do something**, it gets your words, the window's title and the names of its buttons and fields. Screenshots go too if it
  turns out to be a question, or if your AI has no command-line tool. It runs locked down (read-only, no web access), can only pick from a short list of actions,
  and can't click or write until you confirm.
- **AI tools you connect** can ask for what you look at. Only tools on your Mac that have your key get an answer, and requests from web pages
  are refused. While you look around, screenshots are only kept after such a tool asked, for ten minutes each time.
- **On disk:** calibration, settings and screenshots are in `~/.gaze-bridge/`, which only your account can read. Screenshots are deleted right away when
  nothing is sent, after a week when they went with a question, and after a day otherwise (at the next start). The log never holds what you say or what is on screen.

# For developers

## Run from source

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

## Options

From source, add them to the command. With the app, quit it first, then for example:

```bash
open -a "Gaze Bridge" --args --cursor fixation
```

| flag | what it does |
|---|---|
| `--cursor fixation` | When you rest your eyes somewhere, the pointer jumps there and snaps onto the button or link. `follow` follows your gaze continuously (jittery). |
| `--gaze-scroll` | Look at the top or bottom edge of a window to scroll it. |
| `--pointer head` | Your head picks the screen and moves the pointer; about ±8° reaches the edges (`--head-range`). `eyes` is eyes only, without the steadying. The default is `hybrid`. |
| `--head-gain 1.5`, `--jump-radius` | How much small head turns move the glow; how far your eyes must move to leave it (170 pt). |
| `--element-radius`, `--window-radius`, `--conf-scale` | When it picks an element, a window or the screen (lower `--conf-scale` = bolder). |
| `--glow-color '#ff9f0a'`, `--visual ring`, `--visual none` | Another colour, the old red ring, or nothing. |
| `--no-click-calibration`, `--no-guidance` | Don't learn from clicks; no hints. |
| `--no-gestures`, `--write-key none`, `--no-voice` | Start without Hand Control, air writing or voice. |
| `--no-auto-send` | Paste into your AI so you can review, then say "send". |
| `--ask-key right_option` | A second key that always asks your AI, never a command. |
| `--target-app BUNDLE_ID`, `--composer-app BUNDLE_ID` | Talk to an app that isn't in the menu; treat an app's text box as a chat box. |
| `--whisper-model` | Any other MLX Whisper model. |
| `--mouse-as-gaze` | Test mode: the mouse pointer stands in for your eyes. No camera or calibration. |
| `--preview`, `--onboarding` | Open the camera panel, or the welcome guide, at start. |

`GAZE_BRIDGE_LANG=pt` or `en` sets the language.

## Scripts and Voice Control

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

To start listening by voice instead of a key, run `curl -sK ~/.gaze-bridge/key localhost:47800/ask` from a phrase such as "hey Claude". It listens until
you stop talking. `/command` does the same for commands.

## How it works

```
webcam ─► MediaPipe face + iris + hands ─► calibrated gaze model ─► smoothing ─► fixations
                                                                            │
          macOS Accessibility: app / window / element / text / URL  ◄───────┤
          screenshot crop with a ring at the gaze point              ◄──────┘
                                   │
            local HTTP (127.0.0.1:47800) ─► MCP server "gaze" ─► your AI tool
```

| path | what |
|---|---|
| `gazebridge/tracker.py` | camera loop, gaze model, UI, HTTP API, hotkeys |
| `gazebridge/hands.py` | hand tracking, gestures, wand, air writing |
| `gazebridge/controls.py`, `pickers.py`, `spoken.py` | lists, switches, sliders, dates and forms; matching what you said to them |
| `gazebridge/onboarding.html` | the welcome guide |
| `gazebridge/conditions.py` | can the camera see you well: light, glare, distance |
| `gazebridge/ui_native.py` | menu bar, pills, panels, onboarding (AppKit via PyObjC) |
| `gazebridge/glow.py` | the gaze glow and highlights (Core Animation) |
| `gazebridge/voice.py`, `actions.py` | right ⌘, dictation, commands |
| `gazebridge/speech.py`, `app/speech.swift` | speech to text: macOS, Whisper and online services; API keys in the Keychain |
| `gazebridge/lips.py` | keeps only the sound from when your lips move (call sign) |
| `gazebridge/iphone.py` | iPhone Mirroring control |
| `gazebridge/mcp_server.py` | MCP server for AI tools |
| `gazebridge/ai.py` | finds your AI apps, reaches terminal tabs, turns requests into actions |
| `app/` | launcher, icon, build and release scripts |
| `docs/` | README demos and the script that draws them |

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

## License

[MIT](LICENSE). Bundled in the app: Python (PSF License), MediaPipe and its models
(Apache 2.0), OpenCV (Apache 2.0), PyObjC (MIT), MLX and MLX Whisper (MIT), OpenAI
Whisper weights (MIT), PyTorch (BSD) and their dependencies, under their own licences.
