#!/bin/bash
# Nerdflix installer for a fresh macOS machine.
# Installs: Xcode CLT (via Homebrew), Homebrew, python@3.13, ffmpeg-full, caddy, and the Python deps.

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
echo "📦 Installing python@3.13, ffmpeg-full, caddy..."
brew install python@3.13 ffmpeg-full caddy
# ffmpeg-full has libass (subtitle burn-in), which ffmpeg lacks; Homebrew does not link it by itself
brew unlink ffmpeg 2>/dev/null || true
brew link --overwrite --force ffmpeg-full

# 3. Python packages (Homebrew's pip cannot upgrade itself)
echo "📦 Installing Python requirements..."
python3.13 -m pip install --break-system-packages -r requirements.txt

# 4. Make scripts executable
chmod +x start.command stop.command generate.sh app/install.sh 2>/dev/null || true

# 5. The menu bar app
app/install.sh

echo ""
echo "✅ Install complete."
echo "   Open Nerdflix.app in this folder: its icon appears in the menu bar and the setup"
echo "   opens in your browser (your films, API keys)."
open -R Nerdflix.app
