#!/bin/bash
# Build + sign EvieHelperSpike.app with swiftc only (no Xcode). Same identity rules as packaging/macos/build_evie_app.sh:
#   EVIE_SIGNING_IDENTITY=<SHA-1 of a codesigning identity> ./build.sh
# Own bundle id (com.evie-assistant.helper-spike), so its permission grants never touch Evie.app's.
set -euo pipefail
cd "$(dirname "$0")"
IDENTITY="${EVIE_SIGNING_IDENTITY:?set EVIE_SIGNING_IDENTITY to the SHA-1 of a codesigning identity}"
[[ "$IDENTITY" != "-" ]] || { echo "ad-hoc signing is not an identity; refusing" >&2; exit 2; }
security find-identity -v -p codesigning | grep -q "$IDENTITY" || { echo "identity not found/valid" >&2; exit 2; }
APP=build/EvieHelperSpike.app
rm -rf "$APP" && mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>com.evie-assistant.helper-spike</string>
  <key>CFBundleName</key><string>EvieHelperSpike</string>
  <key>CFBundleExecutable</key><string>EvieHelperSpike</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleVersion</key><string>$(date +%s)</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
</dict>
</plist>
PLIST
swiftc -O -framework Carbon -o "$APP/Contents/MacOS/EvieHelperSpike" HelperSpike.swift
codesign --force --timestamp=none --sign "$IDENTITY" "$APP"
codesign --verify --strict --verbose=2 "$APP"
codesign -dvvv "$APP" 2>&1 | grep -E "^(Identifier|CDHash|TeamIdentifier)="
codesign -d -r- "$APP" 2>&1 | grep designated
echo "BUILT $(pwd)/$APP"
