#!/bin/bash
# Nerdflix on Linux. The first time, run from the unpacked download, it moves in: programs and
# data live in ~/.local/share/nerdflix, "nerdflix" becomes a command and an entry in the menu.
#   nerdflix             opens Nerdflix in the browser, starts it if needed
#   nerdflix start       starts or restarts it, without a browser
#   nerdflix stop
#   nerdflix login       starts it at login from now on; again: no more
#   nerdflix uninstall   removes it, but not your settings and films
set -e
HERE="$( cd "$( dirname "$( readlink -f "${BASH_SOURCE[0]}" )" )" && pwd )"
FOLDER="${XDG_DATA_HOME:-$HOME/.local/share}/nerdflix"
MENU="${XDG_DATA_HOME:-$HOME/.local/share}/applications/nerdflix.desktop"
LOGIN="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/nerdflix.desktop"
COMMAND="$HOME/.local/bin/nerdflix"

service() { "$FOLDER/python/bin/python3" "$FOLDER/scripts/service.py" "$@"; }
remove_programs() {  # not user/ and cache/
    for PART in python bin packages scripts static templates licenses; do rm -rf "${FOLDER:?}/$PART"; done
}
entry() {  # arguments of the command
    printf '[Desktop Entry]\nType=Application\nName=Nerdflix\nComment=Your films and series in the browser\n'
    printf 'Exec="%s" %s\nIcon=%s\nCategories=AudioVideo;Video;\n' "$FOLDER/nerdflix" "$1" "$FOLDER/icon.png"
}

if [ "$HERE" != "$( readlink -f "$FOLDER" )" ]; then
    echo "Installing Nerdflix in $FOLDER"
    [ ! -x "$FOLDER/python/bin/python3" ] || service stop
    remove_programs
    mkdir -p "$FOLDER" "$( dirname "$MENU" )" "$( dirname "$COMMAND" )"
    cp -R "$HERE/." "$FOLDER/"
    ln -sf "$FOLDER/nerdflix" "$COMMAND"
    {
        entry open
        printf 'Actions=stop;login;\n\n[Desktop Action stop]\nName=Stop\nExec="%s" stop\n' "$FOLDER/nerdflix"
        printf '\n[Desktop Action login]\nName=Start at login: on/off\nExec="%s" login\n' "$FOLDER/nerdflix"
    } > "$MENU"
    echo "Done. The downloaded folder can go; from now on: $COMMAND"
fi

case "${1:-open}" in
open)  service open ;;
start) service start --no-browser ;;
stop)  service stop ;;
login)
    if [ -f "$LOGIN" ]; then
        rm "$LOGIN"; MESSAGE="Nerdflix does not start at login any more"
    else
        mkdir -p "$( dirname "$LOGIN" )"; entry start > "$LOGIN"; MESSAGE="Nerdflix starts at login"
    fi
    echo "$MESSAGE"
    notify-send Nerdflix "$MESSAGE" 2>/dev/null || true ;;
uninstall)
    service stop
    remove_programs
    rm -f "$MENU" "$LOGIN" "$COMMAND" "$FOLDER/version.json" "$FOLDER/icon.png" "$FOLDER/nerdflix"
    echo "Nerdflix is removed. Your settings, watch progress and stills are still in $FOLDER" ;;
*) sed -n '2,9s/^# \{0,1\}//p' "$HERE/nerdflix"; exit 1 ;;
esac
