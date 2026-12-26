# Install

## Download (Apple chip, macOS 13 or newer)

1. Download [Nerdflix.dmg](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix.dmg), open it and drag Nerdflix into Applications.
2. Start Nerdflix. macOS says once that it cannot check the app, as it is not registered with Apple: close the message and click **Open Anyway** in System Settings → Privacy & Security.

Python, FFmpeg and Caddy are in the app; nothing else is installed. Settings, watch progress and the cache are in `~/Library/Application Support/Nerdflix`, the Nerdflix folder for films is `~/Movies/Nerdflix`. To remove everything, delete the app and these folders.

**Update** in the settings page gets a newer Nerdflix. The menu bar app, Python, FFmpeg and Caddy only change with a newer Nerdflix.dmg: drag it over the old one, your data stays. Updates replace `config.yaml`.

## With the terminal (also Intel)

```bash
git clone https://github.com/falue/nerdflix.git
cd nerdflix
./install.sh
```

Installs Homebrew (which pulls in Xcode Command Line Tools), `python@3.13`, `ffmpeg-full`, `caddy`, the Python requirements, and builds **Nerdflix.app**.

After it finishes, open **Nerdflix.app** in this folder. Its icon sits in the menu bar: open Nerdflix, update the library, start, stop, start at login. Quitting it stops the server. `./start.command` and `./stop.command` do the same in a terminal. After moving the folder, run `app/install.sh` again.

The first start opens a setup in the browser: your name, the folders with your films and series, and the API keys. Everything in it can be changed later in the settings page, which also has **Run setup again**.

To get a newer version later, press **Update** in the settings page (it shows the installed version); it restarts Nerdflix when there was something new. A copy downloaded as ZIP works too and becomes a git checkout on its first update.

## Troubleshooting

**Homebrew errors like `unknown or unsupported macOS version`** — your existing Homebrew is too old for this macOS. Easiest fix is a clean reinstall (on Apple Silicon this also moves brew from `/usr/local` to the correct `/opt/homebrew`):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/uninstall.sh)"
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Then follow the `eval "$(/opt/homebrew/bin/brew shellenv)"` hint the installer prints, and re-run `./install.sh`.
