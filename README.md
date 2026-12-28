# nerdflix
This is a suite for browsing and playing movies and series in the browser.
It finds poster images, subtitles, fanart, and finds metadata like synopsis, taglines etc.
It converts everything to mp4 if setting in `config.yaml is enabled.
Starts a webserver that renders the pages on request - they need the running servers, there are no static HTML files.

Homepage: [nerdflixtv.com](https://nerdflixtv.com)

> **NOTE**: ⚠ VIBE CODED ⚠

## FFmpeg

Subtitle burn-in needs `libass`, which Homebrew's `ffmpeg` does not include, but `ffmpeg-full` does. `./install.sh` installs and links it. On an older install: `brew install ffmpeg-full && brew unlink ffmpeg; brew link --overwrite --force ffmpeg-full`.

On the first start a short setup asks for your name, the folders with your films and series, the API keys, and imports from Kodi or Jellyfin; **Run setup again** in the settings page (Library & System) repeats it. Posters and plots need a free TMDB key, downloading subtitles a free OpenSubtitles account. Both can be added later in the settings page (API keys). A free MDBList key adds the scores of Rotten Tomatoes (critics and audience) and IMDb to the title pages; everything MDBList returns per title (Metacritic, Letterboxd, awards, age ratings, ...) is stored in `cache/mdblist`. The average of all its scores (at least three) is the title's rating, in half stars up to five (five from 90%), for the rating filter.

This is a filmtechnician-first inspired project - meaning director, production designer, cinematographer, sound engineer, etc. take the front seat in the UI. You can search after them etc.

Also also the summaries are blurred on first sight as to not spoil the movie/series for you.

## Install
Download it for [Mac](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix.dmg) (Apple chip, macOS 13 or newer) or [Windows](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix-Setup.exe) (10 or newer), or [paste two lines on Linux](INSTALL.md#linux-64-bit-intelamd-or-arm). Or from this repository, on any Mac, no CLI tools required:
```bash
./install.sh
```
See `INSTALL.md` for details.

## Start/Stop
Open **Nerdflix.app** (built by `install.sh`, or with `app/install.sh`): an icon in the menu bar with Open Nerdflix, Update Library, Start/Stop, Start at Login and Quit (which also stops the server). Opening it starts the server and shows Nerdflix in the browser. On Windows the same menu is in the notification area (`scripts/tray.py`), on Linux there is the command `nerdflix` (`app/linux.sh`). Or in a terminal:
```bash
./start.command      # Starts all services, opens http://localhost:6373
./stop.command       # Stops all services
./generate.sh   # Build the library once (fetch metadata, posters, subtitles)
```

## Architecture
`scripts/service.py` starts and stops three processes, on all systems, that run side by side — "server" means something different in each case:

| Port | Process | Role |
|------|---------|------|
| 6373 | Caddy (`Caddyfile`) | The actual web server: serves `static/` and `media/` files, and reverse-proxies pages and `/api/*` to port 6374 |
| 6374 | `main.py` | Renders the pages from the in-memory library (`templates/`), control API (`/api/reboot`, `/api/shutdown`, `/api/roles`, `/api/similar`), status WebSocket, file watcher |
| 6375 | `scripts/media_api.py` | Media API: probe, duration, stills, HLS, subtitles, live transcode, and user/settings CRUD. The browser calls it **directly**, not through Caddy |

Supporting modules under `scripts/`: `crawler.py` (scan media), `metadata.py` (TMDB),
`generator.py` (render HTML), `subtitles.py`, `user.py` (all user/profile logic),
`watcher.py`, `transcoder.py`.

### Paths
Configured in `config.yaml` under `server:`

| Key | Default | Contents |
|-----|---------|----------|
| `site_root`  | `.`       | Base for page and image URLs. **Must match Caddy's root** |
| `cache_root` | `./cache` | TMDB metadata cache (`cache/tmdb`), per-title store (`cache/library`), transcoded output |
| `user_root`  | `./user`  | Per-user profiles, settings, saved stills, global `role_settings.json` and `sources.json` |

### Media sources
Folders with one subfolder per movie or series, for movies, series or both (**Movies & series**), set in the settings page under **Media Sources** (stored in `user/sources.json`). They can be anywhere (home folder, USB drive, NAS): **Add folder…**, choose its type, then **Check & add**. Without a folder of your own, **Use the Nerdflix folder** creates `./media/movies` and `./media/series` next to the script; they are sources whenever they exist. While the library has no titles, it lists the folders to put them in and shows how to name them (also under **Naming conventions** in the settings and in the check); on the computer Nerdflix runs on, a click opens the folder. The check (preflight) opens every video and, when it finds problems, lists them with what to do before you add or abort: folders that will not be added and why, several movies in one folder, in a mixed folder titles that could be a film or a series, movies that will be added as series, damaged files, series without episode numbers, possible duplicates and titles already in the library. It also runs from the command line, on any folder: `python3 -m scripts.preflight movies|series|mixed /path/to/folder [...] [--no-probe]`. A source that is unreachable (unplugged drive, offline NAS) is hidden until it is back; this is checked every few seconds while running, with a notification when a source goes away or returns. A film or series found in several folders or sources (same TMDB match) is shown once and plays its best copy (resolution first, then plays without converting), switchable under the title; watch progress is shared. Copies whose lengths differ by more than 5% are different cuts and are listed side by side. A series takes each episode from the best copy that has it. Identical copies (same video file names and sizes) count as one and play from the drive Take along copies to. **Media File Info** shows where each file is.

#### Take along
To watch with the other drives left at home, a title page copies titles from other drives to the one Nerdflix is on: **Take along** for a movie, **Take along all**, **Take along next 5** (unwatched) or a season's **Take along** for a series, and **Take along all** in the watchlist. Copies run one after another in the background, with progress in the status pill; files go to a hidden `.takealong` folder first and into the title folder when all are there, so the library never sees half a title. The copy shares the title's cached data, so it works offline. **Remove from <drive>** moves a copy made this way (or one in the Nerdflix folder) to the Bin when another copy stays.

Where the copies go is set under **Take along copies to**, for movies and series. **Auto** takes your folder on the drive of Nerdflix, or the Nerdflix folder (`./media/movies`, `./media/series`) when there is none; with several it asks the first time and keeps the answer.

How folders are read: the title and year come from the folder name ("Die Hard (1990) - Die Harder", "Space Cop 2016 AC3-EVO"); if TMDB finds nothing, the main video's file name is tried, then (with a year) the title without a number in it ("Alien 04 Resurrection (1997)" finds Alien Resurrection). With a year, only a film released within a year of it counts, or one with exactly the folder's title. The grid and its letter bar sort each title by its own name without a leading The/A/An; an original title in another script (Cyrillic, Korean, ...) by its English one (기생충 under P, as Parasite). A search shows the films of each film series (TMDB collection) whose name has the search text, if 2 or more are in the library, as a row of their own in release order ("star": Star Wars I–IX), then all other results. In a movie folder the largest video is the movie; samples, featurettes, trailers, interviews etc. (by folder or file name, or under a tenth of the movie's size) are extras with their own pages; CD1/CD2 parts play one after another. In a series, episodes are found by S01E01 / 1x01 / 1.01 / "Season 1 Episode 2" in the file name or by season folders ("Season 2", "S02"), also in subfolders; files in extras folders (Extras, Featurettes, ...) and season 0 are extras. In a folder of the type **Movies & series**, a title is a series if a file name has S01E01, 1x01 or "Season 1 Episode 2", if its videos are in season folders, if Kodi or Jellyfin left a `tvshow.nfo`, or if it has several videos, not each with a year, that are all numbered ("Show 1.01", "Episode 3", "01 - Pilot") or whose title folder names a season; everything else is a movie.

### Logs
```bash
tail -f logs/server.out      # control server (6374)
tail -f logs/media_api.out   # media API server (6375)
tail -f logs/caddy.log       # Caddy (6373)
```

## Adding Media
Put videos in a media source as folders, here the Nerdflix folder `media/movies/` and `media/series/`. The hierarchy looks as follows:
```
media/
├── movies/
│   └── Movie Name 1 (Year)/
│   |   └── video or whatever name.mp4
│   ├── Movie Name 2 (Year)/
│   ├── Movie Name 3 (Year)/
│   ├── Movie Name 4 (Year)/
│   └── ..
└── series/
    ├── Series Name 3 (Year)/
    |    ├── episode S01E01.mp4
    |    ├── episode S01E02.mp4
    |    ├── episode S01E03.mp4
    |    ├── episode S01E04.mp4
    |    ├── episode S02E01.mp4
    |    ├── episode S02E01.mp4
    |    └── ..
    ├── Series Name 2 (Year)/
    ├── Series Name 3 (Year)/
    ├── ..
```

**Optimal formats:** MP4 (H.264 + AAC) plays directly. Anything else (MKV, AVI, HEVC, AC3, etc.) is transcoded on the fly to HLS by the media API server (`scripts/media_api.py`, port 6375) using `ffmpeg` with VideoToolbox HW acceleration on Mac. Embedded subtitle tracks are extracted as WebVTT. **Picture salvage** (player settings: off, low, mid, high) smooths the pixel blocks of badly encoded videos; the media API then transcodes the picture, also for files that would play directly. **Audio offset** (player settings, remembered per file) plays the sound earlier or later: the media API re-encodes the sound, and copies the picture where it can.

**Best folder names:** Folder name `Movie Name (Year)` - TMDB uses this for matching. Name of the video file does not matter. Remove any additional information like resolution, codec, etc. for best matching.

## Data Generation
The crawler scans the media folders and the generator keeps the library in memory. Each build first uses only what is on disk (no downloads, a few seconds, works offline); then the same build runs again in the background with downloads (metadata and images for new titles, outdated TMDB data, subtitles), and its result is shown if something was downloaded. Pages are rendered from the library on request; the file watcher rebuilds it when files change (about 2 seconds).

Nerdflix keeps its own data per title outside the media folders, in `cache/library/` (`server.cache_root` in `config.yaml`):
```
cache/library/movies/Movie Name 1 (Year)/
├── state.json                         # TMDB id you set, date added, placeholder flag
├── poster.jpg, fanart.jpg
├── poster-custom.jpg                  # poster chosen on the title page
├── video or whatever name-thumb.jpg   # episode images (series)
└── video or whatever name.de.vtt      # extracted / downloaded subtitles
```
Files already in a media folder (your own poster, Kodi files, subtitles) are used first, see [Coming from Kodi or Jellyfin](#coming-from-kodi-or-jellyfin). The data is kept by type and title folder, not by source: a moved, renamed or re-added source finds its data again. Data of titles that are in no source any more (removed source, deleted title) is deleted after 30 days; titles of an unplugged drive are kept. Settings → Library & system → **Clear cache** deletes the whole cache folder (with a warning: chosen posters, TMDB id fixes, "Recent" dates and downloaded subtitles go too).

### Coming from Kodi or Jellyfin
Add the same folders, then import once, in the setup or under Settings → Kodi & Jellyfin: watched titles, resume positions, matches and posters. The progress goes to the current user; what is newer in Nerdflix stays.
- **Kodi:** from its video database, found by itself on the same computer. Else choose the file: the `MyVideos….db` with the highest number in Kodi's `userdata/Database`. Kodi does not have to run.
- **Jellyfin:** from the running server, with its address and your name and password there (not stored).

Titles are recognised by folder and file name, else by TMDB id or title and year. Nothing is changed in Kodi or Jellyfin.

Files in the media folders are read as well:
- **Pictures:** `poster`, `folder`, `cover`, `movie`, `show` (poster) and `fanart`, `backdrop`, `background` as `.jpg`, `.png` or `.webp`, also as `<video>-poster.jpg`, and `<video>-thumb.jpg` for episodes.
- **NFO files:** `tvshow.nfo`, `<video>.nfo` or `movie.nfo` give the match, by TMDB, IMDb or TheTVDB id (plots, cast etc. then come from TMDB), and watched titles and resume positions for the first user.

### Files for Kodi and Jellyfin
With **Write Kodi / Jellyfin files** on (Settings → Kodi & Jellyfin; default: `metadata.kodi_compatible` in `config.yaml`) Nerdflix puts its files into the media folders where they are missing. What you change in Nerdflix (match, poster, the first user's watch progress) also replaces what is in the files of Kodi or Jellyfin; replaced NFOs and pictures of theirs go to the Bin. When they change such a file later, Nerdflix takes that over: the newest wins. Only "unwatched" is not taken over from them.
```
media/movies/Movie Name 1 (Year)/
├── video or whatever name.mp4
├── video or whatever name.de.vtt
├── fanart.jpg
├── movie.nfo
└── poster.jpg
```

## Change the TMDB match
If TMDB does not find your movie from just the folder name, or picks the wrong one, use "Change TMDB match…" in the menu of its page: it searches TMDB for the folder name (change the text and press Enter to search again; a TMDB id or themoviedb.org link works too). Click the right result.


## Features
Included:

- **Generator:** Builds the library in memory and renders the pages on request
- **Crawler:** Auto-scans media folders every 30 seconds, finds poster, fanart and generates metadata
- **Subtitles:** Auto-extracts from `.mkv` files and/or downloads from OpenSubtitles. Looks for original language first, then `EN` and third a user defined lang - `DE` as default (change in `config.yaml` - key `metadata.preferred_subtitle_languages`).
- **Media API server:** On-the-fly HLS transcoding for non-MP4 / non-H.264 / non-AAC content. Uses VideoToolbox HW encoding on Mac, serves native WebVTT subtitle tracks from embedded streams. Also handles stills and user profiles/settings. Runs on port 6375.
- **Pages:** Rendered from `templates/` on request - edit the templates, then "Update library" or restart
- **On-screen keyboard:** Switched on per device, in TV mode or not (settings page, General). Click a text field or press OK on it; works with a mouse and with the arrow keys of a remote. QWERTZ if the browser's language is German, else QWERTY. In the library search it dims letters that lead to nothing (they still work), highlights likely next ones and offers matching cast and crew names. Search ignores accents ("almodovar" finds Almodóvar).
- **Screensaver:** A half-hour fireplace that loops forever (Nerdflix comes with its beginning only and downloads the rest when it is first used; offline the beginning loops), your captured stills or the artwork of your titles (settings page, Screensaver)

## Making the downloads
`app/build.sh` packs the last commit for the system it runs on. On a Mac that is `dist/Nerdflix.dmg`. GitHub makes them for all systems after each push, installs them on fresh machines and tries them (`.github/workflows/downloads.yml`, `app/test.sh`).

To publish, open [Actions → Downloads](https://github.com/falue/nerdflix/actions/workflows/downloads.yml) on GitHub and press **Run workflow**: when all tests pass, the files of all systems become a new release. The homepage and `INSTALL.md` link to the newest one.

The Mac app keeps itself unchanged, copies Nerdflix to `~/Library/Application Support/Nerdflix` and runs it there (`app/nerdflix.sh`). On Windows and Linux everything is in one folder.

## Homepage
`homepage/` is [nerdflixtv.com](https://nerdflixtv.com): plain HTML and CSS without a build step, and a small script that offers the download for the visitor's system. Upload its contents to the top folder of the web server. Its folder `fireplace/` holds the four videos that `scripts/fireplace.py` downloads; they are too big for the repository and git-ignored. Its pictures show a demo library of public-domain and Blender films.

## Credits
Fireplace (`static/video/`): ["Cozy Fireplace 4K No Loop. Realtime Burning Fireplace Sounds. Relaxing Fireplace with Burning Logs"](https://www.youtube.com/watch?v=ES7WS08e3_M) by Warm Guy - Realtime Fireplace 4K, licensed under [CC BY](https://creativecommons.org/licenses/by/3.0/). Changes: cut to half an hour, crossfaded into a loop, split into four parts and re-encoded.

## License
[MIT](LICENSE). Third-party files keep their own licenses: the fireplace video (see Credits), the fonts, and the scripts that name one at the top.
