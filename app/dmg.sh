#!/bin/bash
# Makes dist/Nerdflix.dmg from the last commit: Nerdflix.app with Python, FFmpeg and Caddy inside,
# for Macs with Apple Silicon and macOS 13 or newer.
set -e
cd "$( dirname "${BASH_SOURCE[0]}" )/.."

# Where the programs come from (address, SHA-256); all may be passed on, FFmpeg under the GPL
PYTHON=(https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz
    d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8)
CADDY=(https://github.com/caddyserver/caddy/releases/download/v2.11.9/caddy_2.11.9_mac_arm64.tar.gz
    d075afc620376679a77b453399bf7ada264cab3280b2833e4ed1372abc0c1c13)
FFMPEG=(https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/ffmpeg.zip
    1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1)
FFPROBE=(https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/ffprobe.zip
    6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd)

DOWNLOADS=dist/downloads
IMAGE=dist/image
APP="$IMAGE/Nerdflix.app"
RES="$APP/Contents/Resources"
rm -rf "$IMAGE" dist/Nerdflix.dmg
mkdir -p "$DOWNLOADS" "$APP/Contents/MacOS" "$RES/bin" "$RES/program" "$RES/licenses"

fetch() {  # address, checksum → prints the downloaded file
    local FILE="$DOWNLOADS/$2"
    [ -f "$FILE" ] || curl -fsSL "$1" -o "$FILE"
    echo "$2  $FILE" | shasum -a 256 -c - >&2
    echo "$FILE"
}

echo "📦 Programs"
FILE="$( fetch "${PYTHON[@]}" )";  tar xzf "$FILE" -C "$RES"
FILE="$( fetch "${CADDY[@]}" )";   tar xzf "$FILE" -C "$RES/bin" caddy; tar xzOf "$FILE" LICENSE > "$RES/licenses/caddy.txt"
FILE="$( fetch "${FFMPEG[@]}" )";  unzip -q "$FILE" -d "$RES/bin"
FILE="$( fetch "${FFPROBE[@]}" )"; unzip -q "$FILE" -d "$RES/bin"
PY="$RES/python/bin/python3.13"
"$PY" -m pip install -q --disable-pip-version-check --no-compile -r requirements.txt
rm -rf "$RES"/python/lib/python3.13/{test,idlelib,tkinter,turtledemo,ensurepip} "$RES"/python/{include,share} "$RES"/python/lib/{tcl*,tk*,itcl*,thread*,libtcl*,libtk*}
# Compiled now and never again: a changed file would break the signature
"$PY" -m compileall -q --invalidation-mode unchecked-hash "$RES/python/lib" || true

echo "🎬 Nerdflix"
git archive HEAD main.py config.yaml Caddyfile favicon.ico transcode.html requirements.txt LICENSE start.command stop.command scripts static templates | tar x -C "$RES/program"
NUMBER="$( git rev-list --count HEAD )"
git log -1 --format="{\"number\": $NUMBER, \"date\": \"%cs\", \"commit\": \"%H\"}" > "$RES/version.json"
lipo -thin arm64 app/Nerdflix -output "$APP/Contents/MacOS/Nerdflix"
cp app/nerdflix.sh app/icon.icns app/menubar.png "$RES/"
cp app/licenses.txt "$RES/licenses/"
cp app/Info.plist "$APP/Contents/"
plutil -replace CFBundleShortVersionString -string "$NUMBER" "$APP/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$NUMBER" "$APP/Contents/Info.plist"
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"

echo "💿 Nerdflix.dmg"
[ -x dist/dmgbuild/bin/dmgbuild ] || { python3.13 -m venv dist/dmgbuild && dist/dmgbuild/bin/pip install -q dmgbuild; }
dist/dmgbuild/bin/dmgbuild -s app/dmg.py Nerdflix dist/Nerdflix.dmg
rm -rf "$IMAGE"
echo "✅ dist/Nerdflix.dmg ($( du -h dist/Nerdflix.dmg | cut -f1 | tr -d ' ' )B, version $NUMBER)"
