# Install

## Mac (Apple chip, macOS 13 or newer)

1. Download [Nerdflix.dmg](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix.dmg), open it and drag Nerdflix into Applications.
2. Start Nerdflix. macOS says once that it cannot check the app, as it is not registered with Apple: close the message and click **Open Anyway** in System Settings → Privacy & Security.

Python, FFmpeg and Caddy are in the app; nothing else is installed. Settings, watch progress and the cache are in `~/Library/Application Support/Nerdflix`, the Nerdflix folder for films is `~/Movies/Nerdflix`. To remove everything, delete the app and these folders.

When there is a new release, **Update to v…** appears in the menu bar menu and in the settings page. It updates and restarts Nerdflix. The menu bar app, Python, FFmpeg and Caddy only change with a newer Nerdflix.dmg: drag it over the old one, your data stays. Updates replace `config.yaml`.

## Windows (64 bit, Windows 10 or newer)

1. Download [Nerdflix-Setup.exe](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix-Setup.exe) and open it. Windows says that it protected your PC, as Nerdflix is not registered with Microsoft: click **More info**, then **Run anyway**. No administrator is needed.
2. Nerdflix starts and opens in the browser. When the firewall asks, allow access: otherwise the TV and the phone cannot reach it.

Its icon sits next to the clock (maybe behind the arrow there): a click opens Nerdflix, a right click shows the menu with Update Library, Update to v… (when there is a new release), Start/Stop, Start at Login and Quit. Programs, settings, watch progress and the cache are in `%LOCALAPPDATA%\Nerdflix`, the Nerdflix folder for films is `Videos\Nerdflix`. Removing it in the Windows settings keeps your settings, watch progress and the cache in that folder.

## Linux (64 bit Intel/AMD or ARM)

```bash
curl -L https://github.com/falue/nerdflix/releases/latest/download/Nerdflix-linux-$(uname -m).tar.gz | tar xz
Nerdflix/nerdflix
```

This installs Nerdflix in `~/.local/share/nerdflix` and starts it; the unpacked folder can go. It is then in your applications (right click: Stop, Start at login) and a command:

```bash
nerdflix             # opens it in the browser, starts it if needed
nerdflix start       # starts or restarts it, without a browser
nerdflix stop
nerdflix login       # starts it at login from now on; again: no more
nerdflix uninstall   # keeps your settings and films
```

On a server without a screen, open `http://<its address>:6373` in a browser. There, every device in your network can choose the folders. To start it with the computer, add `@reboot $HOME/.local/bin/nerdflix start` with `crontab -e`. A firewall has to allow the ports 6373 and 6375.

**Update to v…** appears in the settings page when there is a new release. Python, FFmpeg and Caddy only change with a newer download, installed over the old one.

## Mac with the terminal (also Intel)

```bash
git clone https://github.com/falue/nerdflix.git
cd nerdflix
./install.sh
```

Installs Homebrew (which pulls in Xcode Command Line Tools), `python@3.13`, `ffmpeg-full`, `caddy`, the Python requirements, and builds **Nerdflix.app**.

After it finishes, open **Nerdflix.app** in this folder. Its icon sits in the menu bar: open Nerdflix, update the library, start, stop, start at login. Quitting it stops the server. `./start.command` and `./stop.command` do the same in a terminal. After moving the folder, run `app/install.sh` again.

The first start opens a setup in the browser: your name, the folders with your films and series, and the API keys. Everything in it can be changed later in the settings page, which also has **Run setup again**.

When there is a new release, **Update to v…** appears in the menu bar menu and in the settings page; it updates and restarts Nerdflix. A copy downloaded as ZIP works too and becomes a git checkout of the main branch on its first update.

## Troubleshooting

**Homebrew errors like `unknown or unsupported macOS version`** — your existing Homebrew is too old for this macOS. Easiest fix is a clean reinstall (on Apple Silicon this also moves brew from `/usr/local` to the correct `/opt/homebrew`):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/uninstall.sh)"
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Then follow the `eval "$(/opt/homebrew/bin/brew shellenv)"` hint the installer prints, and re-run `./install.sh`.
