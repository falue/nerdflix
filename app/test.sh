#!/bin/bash
# Installs the download in dist/ (build.sh), tries it with test.py, updates and removes it. Only for
# a computer without Nerdflix: .github/workflows/downloads.yml runs it on fresh ones at GitHub.
set -eE
cd "$( dirname "${BASH_SOURCE[0]}" )/.."
[ "$GITHUB_ACTIONS" = true ] || { echo "❌ This would replace your own Nerdflix"; exit 1; }
answers() { curl -s http://localhost:8080 > /dev/null; }
fails() { if "$@" > /dev/null 2>&1; then echo "❌ still: $*"; return 1; fi; }
report() {  # what there is to know after a failure
    set +e
    echo "--- line $1"
    [ "$RUNNER_OS" != Windows ] || powershell -Command 'Get-CimInstance Win32_Process | ? Name -match "python|caddy|ffmpeg|Nerdflix" | % CommandLine'
    tail -n 25 "$FOLDER"/logs/*.out
}
trap 'report $LINENO; exit 1' ERR
wait_until() { for _ in {1..60}; do "$@" && return; sleep 1; done; echo "❌ $*"; return 1; }

if [ "$RUNNER_OS" = Windows ]; then
    FOLDER="$( cygpath "$LOCALAPPDATA" )/Nerdflix"
    PY="$FOLDER/python/python.exe"
    KEY='HKCU\Software\Microsoft\Windows\CurrentVersion\Run'
    export MSYS_NO_PATHCONV=1 PYTHONUTF8=1
    setup() { dist/Nerdflix-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /LOG=setup.log || { tail -40 setup.log; return 1; }; }

    setup                   # starts the tray icon, which starts the server
    wait_until answers
    echo "✅ installed, the tray icon started it"
    [ -f "$( cygpath "$APPDATA" )/Microsoft/Windows/Start Menu/Programs/Nerdflix.lnk" ]
    "$PY" "$( cygpath -w app/tray_test.py )" "$( cygpath -w "$FOLDER" )"
    "$PY" "$( cygpath -w app/test.py )" "$( cygpath -w "$FOLDER" )"
    setup                   # over it, while it runs
    wait_until answers
    [ -d "$FOLDER/user" ]
    echo "✅ installed again"
    "$FOLDER/unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES
    wait_until test ! -d "$FOLDER/python"
    fails answers
    [ -d "$FOLDER/user" ]
    fails reg query "$KEY" /v Nerdflix
elif [ "$RUNNER_OS" = macOS ]; then
    FOLDER="$HOME/Library/Application Support/Nerdflix"
    hdiutil attach -nobrowse -mountpoint dist/mounted dist/Nerdflix.dmg > /dev/null
    cp -R dist/mounted/Nerdflix.app /Applications/
    hdiutil detach dist/mounted > /dev/null
    codesign --verify --strict /Applications/Nerdflix.app

    open /Applications/Nerdflix.app
    wait_until answers
    echo "✅ the menu bar app started it"
    /Applications/Nerdflix.app/Contents/Resources/nerdflix.sh -c "python3.13 '$PWD/app/test.py' ."
    [ -d "$FOLDER/user" ]
    codesign --verify --strict /Applications/Nerdflix.app  # still unchanged
    osascript -e 'tell application id "io.github.falue.nerdflix" to quit'
    wait_until fails answers
    rm -r /Applications/Nerdflix.app
else
    FOLDER="$HOME/.local/share/nerdflix"
    NERDFLIX="$HOME/.local/bin/nerdflix"
    MENU="$HOME/.local/share/applications/nerdflix.desktop"
    mkdir unpacked
    tar xzf dist/Nerdflix-linux-*.tar.gz -C unpacked
    unpacked/Nerdflix/nerdflix
    answers
    grep -q 'Exec=".*/nerdflix" open' "$MENU"
    "$NERDFLIX" login; [ -f "$HOME/.config/autostart/nerdflix.desktop" ]
    "$NERDFLIX" login; [ ! -f "$HOME/.config/autostart/nerdflix.desktop" ]
    echo "✅ installed"

    "$NERDFLIX" stop
    mkdir fake; printf '#!/bin/bash\necho "$@" >> "%s/fake/notes"\n' "$PWD" > fake/notify-send; chmod +x fake/notify-send
    for PORT in 8080 9090; do  # another program is there: a notification, and that program stays
        python3 -m http.server $PORT > /dev/null 2>&1 & OTHER=$!
        wait_until curl -s -o /dev/null http://localhost:$PORT
        PATH="$PWD/fake:$PATH" fails "$NERDFLIX" open
        grep "Another program uses port $PORT" fake/notes
        kill $OTHER  # fails if it was ended
        wait $OTHER || true
    done
    "$NERDFLIX" start
    echo "✅ a taken port is reported"
    "$FOLDER/python/bin/python3" app/test.py "$FOLDER"
    unpacked/Nerdflix/nerdflix start  # over it
    answers
    [ -d "$FOLDER/user" ]
    echo "✅ installed again"
    "$NERDFLIX" uninstall
    fails answers
    [ ! -e "$NERDFLIX" ]
    [ ! -d "$FOLDER/python" ]
    [ -d "$FOLDER/user" ]
fi
echo "✅ removed"
