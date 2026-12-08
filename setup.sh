#!/bin/zsh
# One-time setup: Python environment + MediaPipe face model.
set -e
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  uv venv --python /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 .venv 2>/dev/null || uv venv --python 3.11 .venv
fi
# exact versions, in builds that run on macOS 14 and later (not just on this Mac's macOS)
MACOSX_DEPLOYMENT_TARGET=14.0 uv pip install --python .venv/bin/python \
  --python-platform aarch64-apple-darwin --only-binary :all: -r requirements.lock
mkdir -p models
if [[ ! -f models/face_landmarker.task ]]; then
  echo "Downloading MediaPipe face landmarker model (~3.7 MB, Google, Apache-2.0)…"
  curl -fL -o models/face.part \
    https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task
  mv models/face.part models/face_landmarker.task
fi
if [[ ! -f models/hand_landmarker.task ]]; then
  echo "Downloading the hand model (air writing and gestures)…"
  curl -fL -o models/hand.part \
    https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task
  mv models/hand.part models/hand_landmarker.task
fi
if [[ ! -x build/gaze-speech || app/speech.swift -nt build/gaze-speech ]]; then
  mkdir -p build        # macOS's own speech to text (needs the macOS 26 SDK; without it, Whisper is used)
  swiftc -O -parse-as-library -target arm64-apple-macos14.0 app/speech.swift -o build/gaze-speech 2>/dev/null \
    || echo "No macOS speech to text: that needs Xcode 26 or its command line tools."
fi
echo "Ready. Start the tracker with:  .venv/bin/python -m gazebridge.tracker"
