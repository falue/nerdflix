# Install (fresh macOS)

```bash
git clone https://github.com/falue/nerdflix.git
cd nerdflix
./install.sh
```

Installs Homebrew (which pulls in Xcode Command Line Tools), `python@3.13`, `ffmpeg`, `caddy`, and the Python requirements.

After it finishes, run `./start.command` and enter your TMDB / OpenSubtitles API keys in the settings page (API keys). Media folders other than `./media/movies` and `./media/series` are added in the settings page (Media Sources).

To get a newer version later, press **Update** in the settings page (it shows the installed version); it restarts Nerdflix when there was something new. A copy downloaded as ZIP works too and becomes a git checkout on its first update.

> If you need subtitle burn-in, see the FFmpeg / `libass` note in `README.md`.

## Troubleshooting

**Homebrew errors like `unknown or unsupported macOS version`** — your existing Homebrew is too old for this macOS. Easiest fix is a clean reinstall (on Apple Silicon this also moves brew from `/usr/local` to the correct `/opt/homebrew`):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/uninstall.sh)"
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Then follow the `eval "$(/opt/homebrew/bin/brew shellenv)"` hint the installer prints, and re-run `./install.sh`.
