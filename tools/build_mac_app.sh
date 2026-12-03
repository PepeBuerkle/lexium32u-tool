#!/bin/zsh
# Baut die Mac-App "Lexium 32U.app" nach dist/.
# Voraussetzung: Xcode Command Line Tools (swiftc) und die Python-Installation in .venv.
#
#   tools/build_mac_app.sh
#
# Die App startet den Server aus DIESEM Projektordner. Wird der Ordner verschoben,
# App neu bauen.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/dist/Lexium 32U.app"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml" | head -1)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

[[ -x "$ROOT/.venv/bin/lexium32u" ]] || { echo "Fehlt: .venv/bin/lexium32u – zuerst installieren (siehe README)."; exit 1; }

echo "1/4 Programm übersetzen …"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos12.0" \
    -framework Cocoa -framework WebKit \
    "$ROOT/macapp/LexiumApp.swift" -o "$APP/Contents/MacOS/Lexium32U"

echo "2/4 Symbol zeichnen …"
swift "$ROOT/macapp/make_icon.swift" "$WORK/icon.png" >/dev/null
ICONSET="$WORK/AppIcon.iconset"
mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
    sips -z $s $s "$WORK/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$WORK/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"

echo "3/4 Info.plist schreiben …"
esc() { print -r -- "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Lexium 32U</string>
  <key>CFBundleDisplayName</key><string>Lexium 32U Inbetriebnahme</string>
  <key>CFBundleIdentifier</key><string>local.lexium32u.inbetriebnahme</string>
  <key>CFBundleExecutable</key><string>Lexium32U</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION:-0.1.0}</string>
  <key>CFBundleVersion</key><string>${VERSION:-0.1.0}</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>Internes Inbetriebnahme-Tool für Lexium 32U</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>LexiumProjectDir</key><string>$(esc "$ROOT")</string>
</dict>
</plist>
PLIST

echo "4/4 Signieren (lokal, ad hoc) …"
codesign --force --deep --sign - "$APP" >/dev/null 2>&1

echo "Fertig: $APP"
