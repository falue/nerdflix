# Nerdflix
Browse and play your own films and series in the browser of any device at home: TV, computer, tablet or phone.

Homepage: [nerdflixtv.com](https://nerdflixtv.com)

> **NOTE**: ⚠ VIBE CODED ⚠

- **Crew first:** director, cinematographer, production designer, sound engineer etc. take the front seat, and you can search for all of them.
- **No spoilers:** taglines, plots and episode descriptions stay blurred until you point at them.
- **Everything around the film:** posters, plots, cast and crew from TMDB, scores from Rotten Tomatoes and IMDb, subtitles.
- **Plays nearly any file:** what the browser cannot play is converted while you watch. The file itself stays as it is.
- **Works offline:** only new titles need the internet, for their data.

## Install
- **Mac** (Apple chip, macOS 13 or newer): [Nerdflix.dmg](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix.dmg)
- **Windows** (10 or newer): [Nerdflix-Setup.exe](https://github.com/falue/nerdflix/releases/latest/download/Nerdflix-Setup.exe)
- **Linux** (Intel/AMD or ARM): [paste two lines](INSTALL.md#linux-64-bit-intelamd-or-arm)
- **From this repository**, on any Mac: run `./install.sh` in the Terminal. It installs what is missing.

Details are in [INSTALL.md](INSTALL.md).

### First start
A short setup asks for your name, your folders, the API keys and what to import from Kodi or Jellyfin. **Run setup again** in the settings (Library & system) repeats it. All keys are free and can be added later under Settings → API keys:

| Key | For |
|-----|-----|
| TMDB | Posters, plots, cast and crew. Without it, titles show up with their name only |
| OpenSubtitles | Downloading subtitles |
| MDBList | Scores of Rotten Tomatoes and IMDb on the title pages, and the rating filter: the average of all scores MDBList has (at least three), in half stars up to five (five from 90%) |

### Start and stop
**Nerdflix.app** puts an icon in the menu bar: Open Nerdflix, Update Library, Update to a newer version when there is one, Start/Stop, Start at Login and Quit, which also stops the server. On Windows the same menu sits next to the clock, on Linux there is the command `nerdflix`. From this repository:
```bash
./start.command   # starts everything and opens http://localhost:6373
./stop.command    # stops everything
```

## Adding films and series
A media source is a folder with one subfolder per film or series. Add as many as you like under Settings → Library & system → **Media sources**, anywhere (home folder, USB drive, NAS): **Add folder…**, choose the type (**Movies**, **Series** or **Movies & series**), then **Check & add**. Without a folder of your own, **Use the Nerdflix folder** creates `media/movies` and `media/series`.

New files show up by themselves a few seconds after they are copied.

### Naming conventions
```
Movies/
├── Alien (1979)/
│   └── Alien.mkv
└── Die Hard (1988)/
    ├── Die Hard.mkv
    ├── Extras/
    │   └── Making of.mkv
    ├── Trailer (1988).mp4
    └── Interview with Willis.avi

Series/
├── Breaking Bad (2008)/
│   ├── Breaking Bad S01e01.mkv
│   ├── ...
│   └── Breaking Bad S02e01.mkv
└── The Simpsons (1989)/
    └── Season 1/
        ├── The Simpsons S01E01.mkv
        ├── The Simpsons S01E02.mkv
        └── ...
```

**Title and year** come from the folder name. Resolution, codec, release group and the like after the title are ignored: `Die.Hard.1988.1080p.BluRay.x264-GROUP` is Die Hard (1988). If TMDB finds nothing, Nerdflix tries the name of the video, then (with a year) the title without a number in it: "Alien 04 Resurrection (1997)" finds Alien Resurrection. With a year, only a film released within a year of it counts, or one with exactly that title. Without one, you can get another film of the same name.

**Films:** the largest video is the film, and parts play one after another: `Alien CD1.avi`, `Alien CD2.avi`.

**Series:** episodes are found by `S01E01`, `1x01`, `1.01` or `Season 1 Episode 2` in the file name, or by season folders (`Season 2`, `S02`). Without any numbers they are sorted by file name.

**Extras** have pages of their own:
- films: samples, featurettes, trailers, interviews etc., by folder or file name, or under a tenth of the film's size
- series: files in such folders, and season 0

**In a Movies & series folder**, a title is a series if one of these is true, else a film:
- a file name has `S01E01`, `1x01` or `Season 1 Episode 2`
- its videos are in season folders
- Kodi or Jellyfin left a `tvshow.nfo`
- it has several videos, not each with a year, that are all numbered ("Show 1.01", "Episode 3", "01 - Pilot") or whose title folder names a season

**Videos without a folder** are not read, unless Settings → Library & system → **Put single videos into folders** is on (off by default). Then each video directly in a media source moves into its own folder "Title (Year)" once it is complete and unchanged for 30 seconds. Its subtitles and NFO come along, and an episode goes into the folder of its show.

**Not read:** disc images (ISO), DVD and Blu-ray folders (`VIDEO_TS`, `BDMV`) and packed files (RAR, ZIP).

### Checking a folder
**Check** opens every video and lists what is wrong and what to do about it: folders that will not be added, several films in one folder, damaged files, series without episode numbers, possible duplicates and more. It also runs in the terminal, on any folder, with the type `movies`, `series` or `mixed`:
```bash
python3 -m scripts.preflight movies /path/to/folder --no-probe   # --no-probe: names only, without opening the videos
```

### Wrong or missing film
**Change TMDB match…** in the menu of a title page searches TMDB for the folder name. Change the text and press Enter to search again; a TMDB id or a themoviedb.org link works too. Click the right result.

### Ignoring a folder
A folder that is no title, like `_temp`: open what Nerdflix made of it, then menu → **Ignore _temp**. Its files stay. Settings → Library & system → Media sources lists the ignored folders and brings them back with a click.

### Unplugged drives and copies
The titles of an unplugged drive or an offline NAS are hidden until it is back.

A title found in several folders is shown once and plays its best copy: highest resolution first, then the one that plays without converting. The title page lets you switch, and the watch progress is shared.
- A series takes each episode from the best copy that has it.
- Copies whose lengths differ by more than 5% are different cuts, listed side by side.
- Identical copies (same file names and sizes) count as one.
- **Media File Info** shows where each file is.

### Take along
To watch with the big drive left at home, copy titles to the drive Nerdflix is on: **Take along** on a film's page, **Take along all**, **Take along next 5** or a season's **Take along** for a series, **Take along all** in the watchlist. The copies are made one after another in the background. **Remove from …** moves such a copy to the Bin while another one stays.

**Take along copies to** in the settings says where they go, for movies and series. **Auto** takes your folder on the drive of Nerdflix, or the Nerdflix folder if there is none; with several it asks the first time and keeps the answer.

## Watching
- **Converting:** MP4 with H.264 and AAC plays directly. In other files, H.264 is passed through untouched, and so is HEVC (H.265, also 4K and HDR) if the browser plays it. Everything else is converted while you watch, by the processor.
- **Subtitles:** those next to the video or inside it are found by themselves. **Get new subtitles…** in the player searches OpenSubtitles. To download missing ones for films automatically, set `metadata.download_subtitles` in `config.yaml` to `true`: original language, English, then `preferred_subtitle_languages`.
- **Picture salvage** smooths the pixel blocks of badly encoded videos, **Audio offset** plays the sound earlier or later and is remembered per file. Both are in the player's settings.
- **Search** finds titles, cast and crew and ignores accents ("almodovar" finds Almodóvar). Film series with at least two films in the library get a row of their own in release order ("star": Star Wars I–IX).
- **Sorting** leaves out a leading The, A or An. Titles in another script are sorted by their English one (기생충 under P, as Parasite).
- **On-screen keyboard** (Settings → General, per device): works with a mouse and the arrow keys of a remote. In the library search it dims letters that lead to nothing and suggests names.
- **Screensaver** (off until you switch it on): a half-hour fireplace that loops, your captured stills or the artwork of your titles. Nerdflix comes with the beginning of the fireplace and downloads the rest when it is first used.

## Kodi and Jellyfin
### Import
Add the same folders, then import once, in the setup or under Settings → Kodi & Jellyfin: watched titles, resume positions, matches and posters. The progress goes to the current user; what is newer in Nerdflix stays. Nothing is changed in Kodi or Jellyfin.
- **Kodi:** from its video database, found by itself on the same computer. Else choose the file: the `MyVideos….db` with the highest number in Kodi's `userdata/Database`. Kodi does not have to run.
- **Jellyfin:** from the running server, with its address and your name and password there (not stored).

### Their files in your folders
They are always read:
- **Pictures:** `poster`, `folder`, `cover`, `movie`, `show` (poster) and `fanart`, `backdrop`, `background` as `.jpg`, `.png` or `.webp`, also as `<video>-poster.jpg`, and `<video>-thumb.jpg` for episodes.
- **NFO files:** `tvshow.nfo`, `<video>.nfo` or `movie.nfo` give the match, by TMDB, IMDb or TheTVDB id, and the watch progress of the first user.

With **Write Kodi / Jellyfin files** on (Settings → Kodi & Jellyfin), Nerdflix also puts its own there where they are missing:
```
Die Hard (1988)/
├── Die Hard.mkv
├── Die Hard.de.vtt
├── fanart.jpg
├── movie.nfo
└── poster.jpg
```
What you change in Nerdflix (match, poster, the first user's progress) then also replaces what is in their files; replaced NFOs and pictures go to the Bin. When they change a file later, Nerdflix takes that over: the newest wins. Only "unwatched" is not taken over.

## How it works
`scripts/service.py` starts and stops three processes:

| Port | Process | Role |
|------|---------|------|
| 6373 | Caddy (`Caddyfile`) | The address you open. Serves `static/` and the pictures, passes pages, media files and `/api/*` on to port 6374 |
| 6374 | `main.py` | Library, pages, control API, status WebSocket, file watcher |
| 6375 | `scripts/media_api.py` | Converting (HLS), subtitles, where speech starts, stills, users and their settings. The browser calls it directly |

**Library:** `scripts/crawler.py` reads the folders, `scripts/metadata.py` gets the data, `scripts/generator.py` keeps the library in memory and renders the pages from `templates/` on request. There are no static HTML files. After changing a template, use **Update library** or restart.

**Updates:** each build first uses only what is on disk, which takes a few seconds. The same build then runs again in the background with downloads, and its result is shown if there was something new. Changes in the folders are noticed right away, with a safety scan every 60 seconds.

### Where the data is
The folders are set in `config.yaml` under `server:`

| Key | Default | Contents |
|-----|---------|----------|
| `site_root`  | `.`       | Base for page and image URLs. Must match Caddy's root |
| `cache_root` | `./cache` | Downloaded data (`tmdb`, `mdblist`) and the data per title (`library`) |
| `user_root`  | `./user`  | Users, their settings and stills, media sources, API keys |

```
cache/library/movies/Die Hard (1988)/
├── state.json                   # chosen TMDB id, date added
├── poster.jpg, fanart.jpg
├── poster-custom.jpg            # poster chosen on the title page
└── Die Hard.de.vtt              # extracted or downloaded subtitles
```
Your own files in the media folder come first. The data belongs to the type and title folder, not to the source: a source that was moved, renamed or added again finds it. Data of titles that are in no source any more is deleted after 30 days; titles of an unplugged drive are kept. **Clear cache** in the settings deletes everything in the cache, also chosen posters, corrected matches, the "Recent" dates and downloaded subtitles.

### Logs
```bash
tail -f logs/server.out      # main.py
tail -f logs/media_api.out   # media API
tail -f logs/caddy.log       # Caddy
```

### FFmpeg
Burning in subtitles needs `libass`, which Homebrew's `ffmpeg` lacks and `ffmpeg-full` has. `./install.sh` installs and links it. On an older install: `brew install ffmpeg-full && brew unlink ffmpeg; brew link --overwrite --force ffmpeg-full`.

## Making the downloads
`app/build.sh` packs the last commit for the system it runs on, on a Mac as `dist/Nerdflix.dmg`. GitHub makes them for all systems after each push, installs them on fresh machines and tries them (`.github/workflows/downloads.yml`, `app/test.sh`).

To publish, open [Actions → Downloads](https://github.com/falue/nerdflix/actions/workflows/downloads.yml) on GitHub and press **Run workflow**: the files of all systems become a new release, when all tests pass. It takes them from the push of the same commit, also if that is still being built, else it builds them. If GitHub has no free Mac, that part starts again by itself. Installed copies only update to releases: the settings page and the menu bar app offer a new one within an hour. The homepage and `INSTALL.md` link to the newest one.

The Mac app keeps itself unchanged, copies Nerdflix to `~/Library/Application Support/Nerdflix` and runs it there (`app/nerdflix.sh`). On Windows and Linux everything is in one folder.

The Python packages come in exact versions with checksums from `requirements.txt`, made from `requirements.in`; the command is at its top.

## Tuning the jump to speech
For developers: a page that shows where the short seek lands in five minutes of any film, with the speech, the subtitles and the values of the detection to play with. In a venv with `requirements.txt` installed:
```
python tests/speech_timeline.py
```
The values that work best belong into `starts()` in `scripts/speech.py`. `tests/speech_test.py <film>` tests the rest.

## Homepage
`homepage/` is [nerdflixtv.com](https://nerdflixtv.com): plain HTML and CSS without a build step, and a small script that offers the download for the visitor's system. Upload its contents to the top folder of the web server. Its folder `fireplace/` holds the four videos that `scripts/fireplace.py` downloads; they are too big for the repository and git-ignored. The pictures show a demo library of public-domain and Blender films, and a few famously bad ones on the wheel.

## Credits
Fireplace (`static/video/`): ["Cozy Fireplace 4K No Loop. Realtime Burning Fireplace Sounds. Relaxing Fireplace with Burning Logs"](https://www.youtube.com/watch?v=ES7WS08e3_M) by Warm Guy - Realtime Fireplace 4K, licensed under [CC BY](https://creativecommons.org/licenses/by/3.0/). Changes: cut to half an hour, crossfaded into a loop, split into four parts and re-encoded.

## License
[MIT](LICENSE). Third-party files keep their own licenses: the fireplace video (see Credits), the fonts, and the scripts that name one at the top.
