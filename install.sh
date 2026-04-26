#!/bin/bash
# Nerdflix installer for a fresh macOS machine.
# Installs: Xcode CLT (via Homebrew), Homebrew, python@3.13, ffmpeg, caddy, and the Python deps.

set -e

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )"
cd "$SCRIPT_DIR"

echo "🎬 Nerdflix installer"

# 1. Homebrew (installs Xcode Command Line Tools automatically if missing)
if ! command -v brew &> /dev/null; then
    echo "📦 Installing Homebrew..."
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

    # Add brew to PATH for this session (Apple Silicon default location)
    if [ -x /opt/homebrew/bin/brew ]; then
        eval "$(/opt/homebrew/bin/brew shellenv)"
    elif [ -x /usr/local/bin/brew ]; then
        eval "$(/usr/local/bin/brew shellenv)"
    fi
else
    echo "✅ Homebrew already installed"
fi

# 2. System packages
echo "📦 Installing python@3.13, ffmpeg, caddy..."
brew install python@3.13 ffmpeg caddy

# 3. Pick python
PYTHON3=$(command -v python3.13 || command -v python3.12 || command -v python3.11 || command -v python3)
echo "🐍 Using $PYTHON3"

# 4. Python packages
echo "📦 Installing Python requirements..."
"$PYTHON3" -m pip install --upgrade pip --break-system-packages || "$PYTHON3" -m pip install --upgrade pip
"$PYTHON3" -m pip install -r requirements.txt --break-system-packages || "$PYTHON3" -m pip install -r requirements.txt

# 5. Make scripts executable
chmod +x start.command stop.command generate.sh 2>/dev/null || true

echo ""
echo "✅ Install complete."
echo "   Edit config.yaml (set media_root + TMDB/OpenSubtitles keys), then run ./start.command"
