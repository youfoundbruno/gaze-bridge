#!/bin/zsh
# Build "Gaze Bridge.app": a self-contained menu bar app with its own Python 3.11,
# the libraries it uses (app/slim.py drops the rest) and the hand/face models.
# Run ./setup.sh once first.
#
#   app/build.sh             -> build/Gaze Bridge.app
#   app/build.sh --install   -> also copy it to /Applications
#
# Signing: your "Apple Development" identity if there is one (permissions then
# survive rebuilds), else ad-hoc. Override with GAZE_SIGN_IDENTITY="…".
# GAZE_RELEASE=1 (used by app/release.sh): every binary signed with that identity,
# hardened runtime, secure timestamp and app/entitlements.plist, as notarization needs.
set -e
cd "$(dirname "$0")/.."
ROOT=$PWD
PYFW=${GAZE_PYTHON_FRAMEWORK:-/Library/Frameworks/Python.framework/Versions/3.11}
APP="$ROOT/build/Gaze Bridge.app"
C="$APP/Contents"
PY="$C/Resources/python"
IDENTITY=${GAZE_SIGN_IDENTITY:-$(security find-identity -v -p codesigning | awk -F'"' '/Apple Development/{print $2; exit}')}
[[ -z $IDENTITY ]] && IDENTITY=-

[[ -x .venv/bin/python ]] || { echo "Run ./setup.sh first"; exit 1; }
[[ -d $PYFW ]] || { echo "Needs Python 3.11 from python.org at $PYFW"; exit 1; }

echo "• Layout"
rm -rf "$APP"
mkdir -p "$C/MacOS" "$C/Helpers" "$C/Resources/app"
clang -O2 -Wall -mmacosx-version-min=14.0 -fobjc-arc -framework AppKit -framework QuartzCore \
  -o "$C/MacOS/Gaze Bridge" app/launcher.c app/installer.m
swiftc -O -parse-as-library -target arm64-apple-macos14.0 app/speech.swift -o "$C/Helpers/gaze-speech"   # needs Xcode 26
.venv/bin/python app/make_icon.py "$C/Resources/AppIcon.icns" >/dev/null
cat > "$C/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>Gaze Bridge</string>
  <key>CFBundleIdentifier</key><string>app.gazebridge.mac</string>
  <key>CFBundleName</key><string>Gaze Bridge</string>
  <key>CFBundleDisplayName</key><string>Gaze Bridge</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.1</string>
  <key>CFBundleVersion</key><string>$(date +%Y%m%d%H%M)</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSCameraUsageDescription</key><string>Gaze Bridge uses the camera to follow your eyes, head and hands. Video never leaves your Mac.</string>
  <key>NSMicrophoneUsageDescription</key><string>Gaze Bridge listens while you hold a key, so you can talk to your AI or give commands. Speech is transcribed on your Mac, unless you choose an online service.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Gaze Bridge turns what you say into text.</string>
  <key>NSAppleEventsUsageDescription</key><string>Gaze Bridge controls apps when you ask it to by voice.</string>
</dict></plist>
PLIST

echo "• Python runtime"
rsync -a --delete \
  --exclude '/lib/python3.11/site-packages/' --exclude '/lib/python3.11/test/' \
  --exclude '/lib/python3.11/idlelib/' --exclude '/lib/python3.11/ensurepip/' \
  --exclude '/lib/python3.11/lib2to3/tests/' --exclude '/lib/python3.11/tkinter/test/' \
  --exclude '/insightface/' --exclude '/share/' --exclude '/include/' --exclude '/Headers' \
  --exclude '/_CodeSignature/' --exclude '/bin/python3.11-intel64' --exclude '/bin/python3-intel64' \
  --exclude '/Resources/Info.plist' --exclude '/Resources/English.lproj/' \
  "$PYFW/" "$PY/"
mkdir -p "$PY/lib/python3.11/site-packages"
echo "• Libraries"
rsync -a --exclude '_virtualenv*' .venv/lib/python3.11/site-packages/ "$PY/lib/python3.11/site-packages/"
.venv/bin/python app/slim.py "$PY/lib/python3.11/site-packages"
echo "• Gaze Bridge"
rsync -a --exclude '__pycache__' gazebridge models "$C/Resources/app/"
# the bundled interpreter announces itself as Gaze Bridge and never shows in the Dock
PI="$PY/Resources/Python.app/Contents/Info.plist"
plutil -replace CFBundleName -string "Gaze Bridge" "$PI"
plutil -replace CFBundleIdentifier -string "app.gazebridge.mac.engine" "$PI"
plutil -replace LSUIElement -bool YES "$PI"

echo "• Relinking to the bundled runtime"
MACHO="$ROOT/build/macho.txt"
.venv/bin/python - "$PY" "$PYFW" "$MACHO" <<'EOF'
import os, subprocess, sys
root, old, listing = sys.argv[1], sys.argv[2] + "/", open(sys.argv[3], "w")
def macho(p):
    try:
        with open(p, "rb") as f:
            return f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xce\xfa\xed\xfe")
    except OSError:
        return False
n = 0
for d, _, files in os.walk(root):
    for name in files:
        p = os.path.join(d, name)
        if os.path.islink(p) or not macho(p):
            continue
        if not p.endswith("Python.app/Contents/MacOS/Python"):
            listing.write(p + "\0")
        out = subprocess.run(["otool", "-L", p], capture_output=True, text=True).stdout.splitlines()[1:]
        args = []
        for line in out:
            dep = line.strip().split(" (")[0]
            if dep.startswith(old):
                rel = os.path.relpath(os.path.join(root, dep[len(old):]), d)
                args += ["-change", dep, "@loader_path/" + rel]
        idl = subprocess.run(["otool", "-D", p], capture_output=True, text=True).stdout.splitlines()[1:]
        if idl and idl[-1].startswith(old):
            args += ["-id", "@loader_path/" + name]
        if args:
            subprocess.run(["install_name_tool", *args, p], check=True, stderr=subprocess.DEVNULL)
            n += 1
print(f"  relinked {n} files")
EOF

echo "• Precompiling"
.venv/bin/python -m compileall -q -j0 "$C/Resources/app" "$PY/lib/python3.11" >/dev/null 2>&1 || true

echo "• Signing ($IDENTITY)"
if [[ -n $GAZE_RELEASE ]]; then
  [[ $IDENTITY == - ]] && { echo "A release needs a Developer ID Application identity"; exit 1; }
  ENT="$ROOT/app/entitlements.plist"
  SIGN=(codesign --force --timestamp --options runtime --sign "$IDENTITY")
  xargs -0 -n 20 -P 6 "${SIGN[@]}" < "$MACHO"
  "${SIGN[@]}" --identifier app.gazebridge.mac.speech "$C/Helpers/gaze-speech"
  "${SIGN[@]}" --entitlements "$ENT" "$PY/Resources/Python.app"
  "${SIGN[@]}" --entitlements "$ENT" "$APP"
else
  # parallel first; anything that failed (an occasional busy file) is retried one by one
  xargs -0 -n 40 -P 8 codesign --force --sign - < "$MACHO" 2>/dev/null \
    || xargs -0 -n 1 codesign --force --sign - < "$MACHO" 2>&1 | grep -v "replacing existing" || true
  xargs -0 codesign --verify < "$MACHO" || { echo "Some libraries could not be signed"; exit 1; }
  codesign --force --sign "$IDENTITY" --identifier app.gazebridge.mac.speech "$C/Helpers/gaze-speech"
  codesign --force --sign "$IDENTITY" "$PY/Resources/Python.app"
  codesign --force --sign "$IDENTITY" "$APP"
fi
codesign --verify --strict "$APP" && echo "  signature ok"
du -sh "$APP" | awk '{print "  size " $1}'

if [[ $1 == --install ]]; then
  echo "• Installing to /Applications"
  pkill -f "Gaze Bridge.app/Contents/MacOS/Gaze Bridge" 2>/dev/null || true
  rm -rf "/Applications/Gaze Bridge.app"
  ditto "$APP" "/Applications/Gaze Bridge.app"
  echo "  /Applications/Gaze Bridge.app"
fi
echo "Done."
