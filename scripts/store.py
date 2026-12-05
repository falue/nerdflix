#!/usr/bin/env python3
"""
Nerdflix's own per-title data, kept outside the media folders:

    <cache_root>/library/<source id>/<title folder>/
        state.json      tmdb_id (user override), added_at, fallback (no TMDB match)
        poster.jpg, fanart.jpg, <video>-thumb.jpg, <video>.<lang>.vtt

Files are looked up in the media folder first (the user's own or Kodi's files
win), then here. Nerdflix always writes here; with Kodi compatibility on (the
settings page, else `metadata.kodi_compatible` in config.yaml) it also writes
the Kodi/Jellyfin files into the media folder.
"""

import functools
import json
import os
import shutil
from pathlib import Path
from typing import Optional

import yaml

from scripts import sources

# Library-wide choices made in the settings page; they win over config.yaml
SETTINGS_FILE = Path(__file__).resolve().parent.parent / 'user' / 'library_settings.json'
# Per-title flags that used to live as dotfiles in the media folder
LEGACY_STATE_FILES = {'.tmdbId': 'tmdb_id', '.added_at': 'added_at', '.fallback': 'fallback'}


class TitleStore:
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
        """Settings page switches (keys of self.settings); apply from the next write or build on."""
        self.settings.update({k: bool(v) for k, v in changes.items() if k in self.settings})
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(self.settings), encoding='utf-8')

    def dir(self, media_dir) -> Path:
        """Store folder of a title folder (or a subfolder of one)."""
        return self.root / sources.virtual(media_dir)

    def state(self, media_dir) -> dict:
        try:
            return json.loads((self.dir(media_dir) / 'state.json').read_text(encoding='utf-8'))
        except (FileNotFoundError, ValueError):
            return {}

    def update_state(self, media_dir, **changes):
        """Set state keys; a value of None removes the key."""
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

    def path(self, media_dir, name: str) -> Path:
        """Where Nerdflix writes `name` (in the store)."""
        path = self.dir(media_dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def publish(self, media_dir, name: str, replace: bool = False):
        """Copy a stored file into the media folder: with kodi_compatible when it
        is missing there; with `replace` over an existing (outdated) copy, which
        would otherwise shadow the new one."""
        source, target = self.dir(media_dir) / name, Path(media_dir) / name
        if source.exists() and (replace if target.exists() else self.kodi):
            try:
                shutil.copy2(source, target)
            except OSError as e:  # read-only share etc.
                print(f"Could not write {target}: {e}")


@functools.lru_cache(maxsize=None)
def get_store(config_path: str = 'config.yaml') -> TitleStore:
    with open(config_path, 'r') as f:
        return TitleStore(yaml.safe_load(f) or {})
