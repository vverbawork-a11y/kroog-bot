#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
xcodebuild -version
plutil -lint Kroog/Info.plist
xcrun --sdk macosx swiftc Kroog/Record.swift Checks/main.swift -o "$work/verify"
"$work/verify"
xcodebuild -project Kroog.xcodeproj -scheme Kroog -configuration Debug \
  -destination 'generic/platform=iOS Simulator' -derivedDataPath "$work/dd" \
  CODE_SIGNING_ALLOWED=NO -quiet build
app="$work/dd/Build/Products/Debug-iphonesimulator/Kroog.app"
test -f "$app/Media/Palette.json"
test -f "$app/Media/Onest.ttf"
test -f "$app/Media/Vinyl-14.jpg"
echo "KROOG PASS simulator build"
xcodebuild -project Kroog.xcodeproj -scheme Kroog -configuration Debug \
  -destination 'generic/platform=iOS' -derivedDataPath "$work/phone" \
  CODE_SIGNING_ALLOWED=NO -quiet build
echo "KROOG PASS iPhone build (unsigned)"
if [ "$#" -eq 0 ] || [ "$1" != "--screenshots" ]; then exit 0; fi
device="$(xcrun simctl list devices available -j | python3 -c '
import sys,json
devices=json.load(sys.stdin)["devices"]
available=[d for k,rows in devices.items() if "iOS" in k for d in rows if d["name"].startswith("iPhone")]
for name in ("iPhone 17 Pro","iPhone 17","iPhone 16 Pro","iPhone 16","iPhone 15"):
    match=next((i for i in available if i["name"]==name),None)
    if match: break
print((match or available[0])["udid"])')"
xcrun simctl bootstatus "$device" -b
xcrun simctl install "$device" "$app"
id=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$app/Info.plist")
mkdir -p shots
for screen in Винил Треки Расчёт; do
  pid="$(xcrun simctl launch --terminate-running-process "$device" "$id" -KroogPreview "$screen" | awk '{print $NF}')"
  sleep 5
  kill -0 "$pid"
  xcrun simctl io "$device" screenshot "shots/$screen.png"
done
echo "KROOG PASS simulator launch"
