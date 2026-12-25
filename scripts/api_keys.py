#!/usr/bin/env python3
"""
TMDB, MDBList and OpenSubtitles credentials: entered in the settings page (user/api_keys.json),
else taken from config.yaml. Read on every use, so a change applies without a restart.
"""

import json
from pathlib import Path

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
KEYS_FILE = BASE_DIR / 'user' / 'api_keys.json'
# name -> (config.yaml section, key)
FIELDS = {
    'tmdb_api_key': ('tmdb', 'api_key'),
    'mdblist_api_key': ('mdblist', 'api_key'),
    'opensubtitles_api_key': ('opensubtitles', 'api_key'),
    'opensubtitles_username': ('opensubtitles', 'username'),
    'opensubtitles_password': ('opensubtitles', 'password'),
}

with open(BASE_DIR / 'config.yaml', encoding='utf-8') as f:
    _config = yaml.safe_load(f) or {}
_defaults = {name: str((_config.get(section) or {}).get(key) or '') for name, (section, key) in FIELDS.items()}
_saved = {'mtime': None, 'values': {}}


def _saved_values() -> dict:
    try:
        mtime = KEYS_FILE.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    if _saved['mtime'] != mtime:
        _saved.update(mtime=mtime, values=json.loads(KEYS_FILE.read_text(encoding='utf-8')))
    return _saved['values']


def get(name: str) -> str:
    """The value from the settings page, else config.yaml's; '' if neither has one."""
    return _saved_values().get(name) or _defaults[name]


def save(values: dict) -> None:
    """Store the given fields; an empty value falls back to config.yaml again."""
    merged = {**_saved_values(), **{k: str(v).strip() for k, v in values.items() if k in FIELDS}}
    KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = KEYS_FILE.with_suffix('.tmp')
    tmp.write_text(json.dumps({k: v for k, v in merged.items() if v}, indent=1), encoding='utf-8')
    tmp.replace(KEYS_FILE)
