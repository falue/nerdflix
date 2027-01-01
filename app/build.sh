#!/bin/bash
# Makes the download for the system it runs on, from the last commit, with Python, FFmpeg and Caddy inside:
#   macOS 13 or newer, Apple chip     dist/Nerdflix.dmg
#   Windows 10 or newer (Git Bash)    dist/Nerdflix-Setup.exe     needs Inno Setup 6
#   Linux                             dist/Nerdflix-linux-x86_64.tar.gz or -aarch64.tar.gz
set -e
cd "$( dirname "${BASH_SOURCE[0]}" )/.."

# Where the programs come from (address, SHA-256); all may be passed on, FFmpeg under the GPL
PYTHONS=https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215
CADDYS=https://github.com/caddyserver/caddy/releases/download/v2.11.9/caddy_2.11.9
FFMPEGS=https://ffmpeg.martin-riedl.de/download
SYSTEM="$( uname -s )-$( uname -m )"
case "$SYSTEM" in
Darwin-arm64)
    PYTHON=($PYTHONS-aarch64-apple-darwin-install_only_stripped.tar.gz d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8)
    CADDY=(${CADDYS}_mac_arm64.tar.gz d075afc620376679a77b453399bf7ada264cab3280b2833e4ed1372abc0c1c13)
    FFMPEG=($FFMPEGS/macos/arm64/1795207104_9.1/ffmpeg.zip 1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1)
    FFPROBE=($FFMPEGS/macos/arm64/1795207104_9.1/ffprobe.zip 6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd) ;;
Linux-x86_64)
    PYTHON=($PYTHONS-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7)
    CADDY=(${CADDYS}_linux_amd64.tar.gz 5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb)
    FFMPEG=($FFMPEGS/linux/amd64/1795205506_9.1/ffmpeg.zip 707d4fa675932cc310e39e1506ac9224049786119689e345fed1c453a8a0896e)
    FFPROBE=($FFMPEGS/linux/amd64/1795205506_9.1/ffprobe.zip 5e4c53c9c86d6371027efa83d62c2cea00e02ded0234d8cc952d06c9259e4b33) ;;
Linux-aarch64)
    PYTHON=($PYTHONS-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz 6ba18019c976442543df14609e3c8d32943a85dff417900cea3fc9290a61748d)
    CADDY=(${CADDYS}_linux_arm64.tar.gz 5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165)
    FFMPEG=($FFMPEGS/linux/arm64/1795204341_9.1/ffmpeg.zip e42242dd20b01cf9fe6cff1902b6e5e72be07c2b551d95abc8f332cdb0ff7d86)
    FFPROBE=($FFMPEGS/linux/arm64/1795204341_9.1/ffprobe.zip a1561aa2136bce9f51dac9b13be4480466a3031f82907d551619dcdc3b867ccc) ;;
MINGW*-x86_64)
    PYTHON=($PYTHONS-x86_64-pc-windows-msvc-install_only_stripped.tar.gz 8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932)
    CADDY=(${CADDYS}_windows_amd64.zip ad93112d335ee687100c4c9f11bced16ca590377976b7fe7883882b9e797e472)
    FFMPEG=(https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd) ;;
*) echo "❌ No download for $SYSTEM"; exit 1 ;;
esac

DOWNLOADS=dist/downloads
rm -rf dist/image
if [[ $SYSTEM = Darwin* ]]; then
    RES=dist/image/Nerdflix.app/Contents/Resources
    PROGRAM=$RES/program  # the app cannot change itself: nerdflix.sh copies this to the user's Library
else
    RES=dist/image/Nerdflix
    PROGRAM=$RES
fi
mkdir -p "$DOWNLOADS" "$RES/bin" "$RES/licenses" "$PROGRAM"

fetch() {  # address, checksum → prints the downloaded file
    local FILE="$DOWNLOADS/$2"
    [ -f "$FILE" ] || curl -fsSL --retry 3 "$1" -o "$FILE" || return 1
    echo "$2 *$FILE" | $( command -v sha256sum || echo shasum -a 256 ) -c - >&2 || return 1
    echo "$FILE"
}

echo "📦 Programs"
FILE="$( fetch "${PYTHON[@]}" )"; tar xzf "$FILE" -C "$RES"
if [[ $SYSTEM = MINGW* ]]; then
    PY=$RES/python/python.exe
    LIB=$RES/python/Lib
else
    PY=$RES/python/bin/python3.13
    LIB=$RES/python/lib/python3.13
    # Windows keeps these, for the folder dialog
    rm -rf "${LIB:?}"/tkinter "${RES:?}"/python/lib/{tcl*,tk*,itcl*,thread*,libtcl*,libtk*}
fi
mkdir dist/image/unpacked
unpack() {  # address, checksum
    FILE="$( fetch "$@" )"
    if [[ $1 = *.zip ]]; then "$PY" -m zipfile -e "$FILE" dist/image/unpacked; else tar xzf "$FILE" -C dist/image/unpacked; fi
}
unpack "${CADDY[@]}"
unpack "${FFMPEG[@]}"
[ -z "$FFPROBE" ] || unpack "${FFPROBE[@]}"  # Windows: in the same file as FFmpeg
for NAME in caddy ffmpeg ffprobe; do
    find dist/image/unpacked -type f \( -name $NAME -o -name $NAME.exe \) -exec mv {} "$RES/bin/" \;
done
chmod +x "$RES"/bin/*
mv dist/image/unpacked/LICENSE "$RES/licenses/caddy.txt"
"$PY" -m pip install -q --disable-pip-version-check --no-compile --require-hashes -r requirements.txt
rm -rf "${LIB:?}"/{test,idlelib,turtledemo,ensurepip} "${RES:?}"/python/{include,share}
# Compiled now and never again: a changed file would break the signature of the Mac app
"$PY" -m compileall -q -f --invalidation-mode unchecked-hash "$LIB" || true

echo "🎬 Nerdflix"
git archive HEAD main.py config.yaml Caddyfile favicon.ico requirements.txt LICENSE start.command stop.command scripts static templates | tar x -C "$PROGRAM"
NUMBER="$( git rev-list --count HEAD )"
git log -1 --format="{\"number\": $NUMBER, \"date\": \"%cs\", \"commit\": \"%H\"}" > "$RES/version.json"
cp app/licenses.txt "$RES/licenses/"

case "$SYSTEM" in
Darwin*)
    APP=dist/image/Nerdflix.app
    mkdir "$APP/Contents/MacOS"
    lipo -thin arm64 app/Nerdflix -output "$APP/Contents/MacOS/Nerdflix"
    cp app/nerdflix.sh app/icon.icns app/menubar.png "$RES/"
    cp app/Info.plist "$APP/Contents/"
    plutil -replace CFBundleShortVersionString -string "$NUMBER" "$APP/Contents/Info.plist"
    plutil -replace CFBundleVersion -string "$NUMBER" "$APP/Contents/Info.plist"
    codesign --force --sign - "$APP"
    codesign --verify --strict "$APP"
    [ -x dist/dmgbuild/bin/dmgbuild ] || { python3 -m venv dist/dmgbuild && dist/dmgbuild/bin/pip install -q --require-hashes -r app/dmgbuild.txt; }
    FILE=dist/Nerdflix.dmg
    rm -f dist/Nerdflix.dmg
    dist/dmgbuild/bin/dmgbuild -s app/dmg.py Nerdflix "$FILE"
    # The icon of the file itself; a download from the browser loses it
    osascript -l JavaScript -e 'ObjC.import("AppKit"); run = ([icon, file]) => $.NSWorkspace.sharedWorkspace.setIconForFileOptions(
        $.NSImage.alloc.initWithContentsOfFile(icon), file, 0)' "$PWD/app/icon.icns" "$PWD/$FILE" ;;
Linux*)
    cp app/linux.sh "$RES/nerdflix"
    cp app/icon.png "$RES/"
    chmod +x "$RES/nerdflix"
    FILE="dist/Nerdflix-linux-$( uname -m ).tar.gz"
    tar czf "$FILE" --owner=0 --group=0 -C dist/image Nerdflix ;;
MINGW*)
    cp app/icon.ico "$RES/"
    FILE=dist/Nerdflix-Setup.exe
    MSYS_NO_PATHCONV=1 "/c/Program Files (x86)/Inno Setup 6/ISCC.exe" /Q "/DVersion=$NUMBER" app/windows.iss ;;
esac
rm -rf dist/image
echo "✅ $FILE ($( du -h "$FILE" | cut -f1 | tr -d ' ' )B, version $NUMBER)"
