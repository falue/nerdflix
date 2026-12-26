#!/bin/bash
# Puts Nerdflix.app (menu bar) together, next to start.command. Again after moving this folder.
set -e
cd "$( dirname "${BASH_SOURCE[0]}" )"
FOLDER="$( dirname "$PWD" )"
APP="$FOLDER/Nerdflix.app"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp Nerdflix "$APP/Contents/MacOS/"
cp icon.icns menubar.png "$APP/Contents/Resources/"
cp Info.plist "$APP/Contents/"
plutil -insert NerdflixFolder -string "$FOLDER" "$APP/Contents/Info.plist"
codesign --force --sign - "$APP" 2>/dev/null
echo "✅ Nerdflix.app is ready"
