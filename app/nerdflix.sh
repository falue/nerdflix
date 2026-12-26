#!/bin/bash
# Only in the downloaded Nerdflix.app: runs start.command or stop.command with the programs in the app.
# The app itself stays unchanged: Nerdflix runs in, and keeps its data in, the user's Library.
set -e
APP="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
FOLDER="$HOME/Library/Application Support/Nerdflix"
number() { sed -n 's/.*"number": *\([0-9]*\).*/\1/p' "$1/version.json" 2>/dev/null || true; }

# First start, or a newer Nerdflix.dmg than what is there (its Update button may have been faster)
INSTALLED="$( number "$FOLDER" )"
if [ "$( number "$APP" )" -gt "${INSTALLED:-0}" ]; then
    mkdir -p "$FOLDER"
    rm -rf "$FOLDER/packages"                 # made by an update for the version before
    cp -cR "$APP/program/" "$FOLDER"          # -c: takes no extra space on the same drive
    cp "$APP/version.json" "$FOLDER/"         # last: an interrupted copy starts over
fi

export PATH="$APP/python/bin:$APP/bin:$PATH" PYTHONPATH="$FOLDER/packages"
cd "$FOLDER"
exec /bin/bash "$@"
