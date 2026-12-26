#!/usr/bin/env python3
"""
Nerdflix's own per-title data, kept outside the media folders:

    <cache_root>/library/<movies|series>/<title folder>/
        state.json      tmdb_id, tmdb_kind (user override), added_at, fallback (no TMDB match), ...
        poster.jpg, fanart.jpg, <video>-thumb.jpg, <video>.<lang>.vtt

Keyed by kind and title folder, not by source: a title keeps its data when its
source is moved, renamed or removed and added again. Data of titles no source
has any more is deleted after KEEP_DAYS (seen.json: last build that had them).

Files are looked up in the media folder first (the user's own or Kodi's files), then
here. Nerdflix always writes here; with Kodi compatibility on (the settings page, else
`metadata.kodi_compatible` in config.yaml) also into the media folder: what is missing
there, and what the user changes in Nerdflix. The newest change wins, whoever made it.
"""

import filecmp
import functools
import json
import os
import shutil
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import List, Optional

import yaml
from send2trash import send2trash

from scripts import sources

# Library-wide choices made in the settings page; they win over config.yaml
SETTINGS_FILE = Path(__file__).resolve().parent.parent / 'user' / 'library_settings.json'
# Per-title flags that used to live as dotfiles in the media folder
LEGACY_STATE_FILES = {'.tmdbId': 'tmdb_id', '.added_at': 'added_at', '.fallback': 'fallback'}


# A title's pictures: the names Kodi, Jellyfin and others give them, without extension
PICTURES = {'poster.jpg': ('poster', 'folder', 'cover', 'movie', 'show'), 'fanart.jpg': ('fanart', 'backdrop', 'background')}
PICTURE_FORMATS = {'.jpg', '.jpeg', '.png', '.webp'}
CUSTOM_POSTER = 'poster-custom.jpg'  # chosen in the poster picker


def discard(path: Path):
    """A file of the user or another program that is about to be replaced: to the Bin, where there is one."""
    try:
        send2trash(path)
    except OSError:  # network drives have none
        pass


class TitleStore:
    _state_lock = threading.Lock()
    KEEP_DAYS = 30  # data of titles that are in no source any more

    def __init__(self, config: dict):
        server = config.get('server') or {}
        self.root = Path(server.get('cache_root') or './cache') / 'library'
        try:
            self.settings = json.loads(SETTINGS_FILE.read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            self.settings = {}
        self.settings.setdefault('kodi_compatible', bool((config.get('metadata') or {}).get('kodi_compatible', True)))
        self.settings.setdefault('original_titles', True)  # titles in their original language, else in tmdb.language
        self.settings.setdefault('show_translations', True)  # the translated title below an original one
        # Source ids Take along copies to; '': automatic (takealong.destination)
        self.settings.setdefault('take_along_movies', '')
        self.settings.setdefault('take_along_series', '')

    @property
    def kodi(self) -> bool:
        return self.settings['kodi_compatible']

    @property
    def original_titles(self) -> bool:
        return self.settings['original_titles']

    @property
    def show_translations(self) -> bool:
        return self.settings['show_translations']

    def save_settings(self, **changes):
        """Settings page values (keys of self.settings); apply from the next write or build on."""
        self.settings.update({k: type(self.settings[k])(v) for k, v in changes.items() if k in self.settings})
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(self.settings), encoding='utf-8')

    def dir(self, media_dir) -> Path:
        """Store folder of a title folder (or a subfolder of one): <kind>/<path in the source>."""
        found = sources.locate(media_dir)
        if found is None:
            raise ValueError(f'not in a media source: {media_dir}')
        return self.root / found[0].kind / found[1]

    def migrate_layout(self):
        """Old layout <source id>/<title folder> into <kind>/<title folder>. Folders of
        sources removed before are left (their kind is unknown)."""
        kinds = {source.id: source.kind for source in sources.all_sources()}
        for old in list(self.root.glob('*/')):
            if old.name not in sources.KINDS and old.name in kinds:
                for folder in old.iterdir():
                    _merge(folder, self.root / kinds[old.name] / folder.name)
                shutil.rmtree(old)

    def tidy(self, titles: dict):
        """After a build. `titles`: {store folder of each library title ("movies/Alien (1979)"):
        source id}. Deletes the data of other titles not seen for KEEP_DAYS, unless their
        source is only offline (unplugged drive)."""
        seen_file = self.root / 'seen.json'
        try:
            seen = json.loads(seen_file.read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            seen = {}
        today = date.today().isoformat()
        seen.update({key: {'source': source_id, 'date': today} for key, source_id in titles.items()})
        offline = {source.id for source in sources.all_sources() if not sources.is_available(source)}
        cutoff = (date.today() - timedelta(days=self.KEEP_DAYS)).isoformat()
        for kind in sources.KINDS:
            for folder in (self.root / kind).glob('*/'):
                key = f'{kind}/{folder.name}'
                record = seen.setdefault(key, {'source': None, 'date': today})
                if key not in titles and record['source'] not in offline and record['date'] < cutoff:
                    print(f"Deleting cached data of {key} (in no source for {self.KEEP_DAYS} days)")
                    shutil.rmtree(folder, ignore_errors=True)
                    del seen[key]
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = seen_file.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(seen, indent=1), encoding='utf-8')
        tmp.replace(seen_file)

    def state(self, media_dir) -> dict:
        try:
            return json.loads((self.dir(media_dir) / 'state.json').read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            return {}

    def update_state(self, media_dir, **changes):
        """Set state keys; a value of None removes the key."""
        with self._state_lock:
            state = self.state(media_dir)
            for key, value in changes.items():
                if value is None:
                    state.pop(key, None)
                else:
                    state[key] = value
            path = self.dir(media_dir) / 'state.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(f'.{os.getpid()}.tmp')
            tmp.write_text(json.dumps(state, indent=1), encoding='utf-8')
            tmp.replace(path)

    def migrate_legacy(self, media_dir):
        """Move old .tmdbId / .added_at / .fallback dotfiles into state.json."""
        media_dir = Path(media_dir)
        changes = {}
        for name, key in LEGACY_STATE_FILES.items():
            legacy = media_dir / name
            if legacy.exists():
                value = legacy.read_text(encoding='utf-8').strip()
                if key == 'tmdb_id':
                    value = int(value) if value.isdigit() else None
                elif key == 'fallback':
                    value = True
                changes[key] = value
        if not changes:
            return
        state = self.state(media_dir)
        self.update_state(media_dir, **{k: v for k, v in changes.items() if k not in state})
        for name in LEGACY_STATE_FILES:
            (media_dir / name).unlink(missing_ok=True)

    def find(self, media_dir, name: str) -> Optional[Path]:
        """`name` from the media folder, else from the store; None if neither has it."""
        for folder in (Path(media_dir), self.dir(media_dir)):
            if (folder / name).exists():
                return folder / name
        return None

    @staticmethod
    def own_pictures(media_dir, name: str) -> List[Path]:
        """The media folder's files for 'poster.jpg' or 'fanart.jpg', under all names of
        PICTURES, the one to show first: "<video>-poster.jpg", as in Kodi."""
        try:
            files = sorted((p for p in Path(media_dir).iterdir() if not p.name.startswith('.')), reverse=True)
        except OSError:
            return []
        pictures = {p.stem.lower(): p for p in files if p.suffix.lower() in PICTURE_FORMATS}
        videos = sorted({p.stem.lower() for p in files if p.suffix.lower() not in PICTURE_FORMATS})
        names = PICTURES[name]
        return [pictures[stem] for stem in (*(f'{video}-{n}' for video in videos for n in names), *names) if stem in pictures]

    def picture(self, media_dir, name: str) -> Optional[Path]:
        """The poster ('poster.jpg') or fanart ('fanart.jpg') to show. The newer one of the
        media folder's and the one chosen in the poster picker; else the media folder's, unless
        it is older than another TMDB match chosen here (state key 'tmdb_pictures': when)."""
        own = next(iter(self.own_pictures(media_dir, name)), None)
        stored, custom = self.dir(media_dir) / name, self.dir(media_dir) / CUSTOM_POSTER
        changed = own.stat().st_mtime if own else 0
        if name == 'poster.jpg' and custom.exists() and custom.stat().st_mtime >= changed:
            return custom
        if own and not (stored.exists() and changed < self.state(media_dir).get('tmdb_pictures', 0)):
            return own
        return stored if stored.exists() else None

    def is_ours(self, media_dir, name: str, picture: Path) -> bool:
        """Did Nerdflix put this picture into the media folder?"""
        return any(p.exists() and filecmp.cmp(picture, p, shallow=False)
                   for p in (self.dir(media_dir) / name, self.dir(media_dir) / CUSTOM_POSTER))

    def write_picture(self, media_dir, name: str, image: bytes, everyones: bool = True):
        """Put `image` into the media folder, in place of the pictures there under any name
        (only Nerdflix's own ones without `everyones`). Those of others go to the Bin."""
        there = self.own_pictures(media_dir, name)
        targets = [p for p in there if everyones or self.is_ours(media_dir, name, p)]
        try:
            for picture in targets:
                if not self.is_ours(media_dir, name, picture):
                    discard(picture)
                elif picture.suffix != '.jpg':
                    picture.unlink()
            for target in {p.with_suffix('.jpg') for p in targets} or (() if there else (Path(media_dir) / name,)):
                target.write_bytes(image)
        except OSError as e:  # read-only share etc.
            print(f"Could not write {name} into {media_dir}: {e}")

    def path(self, media_dir, name: str) -> Path:
        """Where Nerdflix writes `name` (in the store)."""
        path = self.dir(media_dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def publish(self, media_dir, name: str):
        """Copy a stored file into the media folder when it is missing there (kodi_compatible)."""
        source, target = self.dir(media_dir) / name, Path(media_dir) / name
        if self.kodi and source.exists() and not target.exists():
            try:
                shutil.copy2(source, target)
            except OSError as e:  # read-only share etc.
                print(f"Could not write {target}: {e}")


def _merge(src: Path, dst: Path):
    """Move folder `src` to `dst`. Into an existing one: files it has stay, a state.json
    keeps the earliest added_at."""
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return
    for path in src.iterdir():
        target = dst / path.name
        if path.is_dir():
            _merge(path, target)
        elif path.name == 'state.json' and target.exists():
            old, new = json.loads(path.read_text(encoding='utf-8')), json.loads(target.read_text(encoding='utf-8'))
            if old.get('added_at'):
                new['added_at'] = min(old['added_at'], new.get('added_at') or old['added_at'])
            target.write_text(json.dumps({**old, **new}, indent=1), encoding='utf-8')
        elif not target.exists():
            path.rename(target)
    shutil.rmtree(src)


@functools.lru_cache(maxsize=None)
def get_store(config_path: str = 'config.yaml') -> TitleStore:
    with open(config_path, 'r') as f:
        return TitleStore(yaml.safe_load(f) or {})
