#!/bin/bash
# Only after changing main.m: makes the program "Nerdflix" (Apple Silicon and Intel), which is part of the repository.
# SDK=/path/to/MacOSX….sdk for another one than the default.
set -e
cd "$( dirname "${BASH_SOURCE[0]}" )"
clang -Wall -Os -fobjc-arc -arch arm64 -arch x86_64 -mmacosx-version-min=13.0 ${SDK:+-isysroot "$SDK"} \
    -framework AppKit -framework ServiceManagement main.m -o Nerdflix
strip Nerdflix
./install.sh
