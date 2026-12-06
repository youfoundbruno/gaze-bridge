#!/bin/zsh
# Build a release of Gaze Bridge.app that opens on any Apple Silicon Mac:
# signed with your Developer ID, notarized by Apple and stapled, then zipped.
#
# One-time, on the Mac that signs:
#   1. ./setup.sh                                  (Python env + models)
#   2. A "Developer ID Application" certificate in your keychain
#   3. xcrun notarytool store-credentials gaze-bridge \
#        --apple-id you@example.com --team-id YOURTEAMID
#      (asks for an app-specific password from appleid.apple.com)
#
# Then:
#   app/release.sh                     -> dist/Gaze-Bridge-<version>-arm64.zip
#   app/release.sh --publish v1.0.0    -> also creates a GitHub release with it (gh CLI)
#
# Settings (environment):
#   GAZE_SIGN_IDENTITY   default: the first "Developer ID Application" identity
#   NOTARY_PROFILE       default: gaze-bridge
set -e
cd "$(dirname "$0")/.."
ROOT=$PWD
export GAZE_SIGN_IDENTITY=${GAZE_SIGN_IDENTITY:-$(security find-identity -v -p codesigning | awk -F'"' '/Developer ID Application/{print $2; exit}')}
[[ -z $GAZE_SIGN_IDENTITY ]] && { echo "No 'Developer ID Application' identity in your keychain"; exit 1; }
PROFILE=${NOTARY_PROFILE:-gaze-bridge}
VERSION=${2:-$(date +%Y.%m.%d)}
VERSION=${VERSION#v}
APP="$ROOT/build/Gaze Bridge.app"
mkdir -p dist
ZIP="$ROOT/dist/Gaze-Bridge-$VERSION-arm64.zip"

GAZE_RELEASE=1 app/build.sh
plutil -replace CFBundleShortVersionString -string "$VERSION" "$APP/Contents/Info.plist"
codesign --force --timestamp --options runtime --entitlements app/entitlements.plist \
  --sign "$GAZE_SIGN_IDENTITY" "$APP"

echo "• Notarizing (a few minutes)"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
xcrun notarytool submit "$ZIP" --keychain-profile "$PROFILE" --wait
xcrun stapler staple "$APP"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
spctl --assess --type execute -v "$APP"
echo "Release: $ZIP"

if [[ $1 == --publish ]]; then
  gh release create "v$VERSION" "$ZIP" --title "Gaze Bridge $VERSION" \
    --notes "Signed and notarized build for Apple Silicon Macs (macOS 14 or later). Unzip, move Gaze Bridge to Applications and open it."
fi
