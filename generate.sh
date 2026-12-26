#!/bin/bash

echo "🎬 Starting generating everything..."

# Get the directory where this script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )"
cd "$SCRIPT_DIR"

export PATH="$PATH:/opt/homebrew/bin"
python3.13 main.py generate
    