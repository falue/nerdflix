# Install (fresh macOS)

```bash
./install.sh
```

Installs Homebrew (which pulls in Xcode Command Line Tools), `python@3.13`, `ffmpeg`, `caddy`, and the Python requirements.

After it finishes, edit `config.yaml` (set `server.media_root` and your TMDB / OpenSubtitles API keys) and run `./start.sh`.

> If you need subtitle burn-in, see the FFmpeg / `libass` note in `README.md`.
