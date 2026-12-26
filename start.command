#!/bin/bash
# Starts Nerdflix and opens it in the browser (--no-browser: only starts it)
cd "$( dirname "${BASH_SOURCE[0]}" )" || exit 1
export PATH="$PATH:/opt/homebrew/bin"
exec "$( command -v python3.13 || echo python3 )" scripts/service.py start "$@"
