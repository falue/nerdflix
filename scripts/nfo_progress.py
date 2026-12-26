#!/usr/bin/env python3
"""
Takes over the watched titles and resume positions that Kodi (library export) and
Jellyfin (with "Save user watch data to NFO files") write into their NFO files. An NFO
belongs to no user, so they go to the first user. One way: Nerdflix never writes them.

What was taken over is remembered per title (state key 'nfo_progress'), so a title
marked as unwatched in Nerdflix stays that way until its NFO says something new.
"""

import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from scripts import user
from scripts.metadata import read_nfo
from scripts.store import get_store

_lock = threading.Lock()
_seen = {}  # NFO path -> (its modification time, media_progress key) when last read


def _number(text: Optional[str]) -> float:
    try:
        return float(text or 0)
    except ValueError:
        return 0.0


def _entry(root, seconds: float, modified: float) -> Optional[Dict]:
    """The NFO's state as an entry of media_progress; None when it was never played."""
    watched = root.findtext('watched', '').strip().lower() == 'true' or _number(root.findtext('playcount')) > 0
    position = _number(root.findtext('resume/position'))
    if not watched and position <= 0:
        return None
    total = _number(root.findtext('resume/total')) or seconds
    try:
        played = datetime.fromisoformat(root.findtext('lastplayed', '').strip()).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        played = datetime.fromtimestamp(modified, timezone.utc)
    return {
        'percentage': 100 if watched else min(100, round(position / total * 100)) if total else 0,
        'timeWatched': 0 if watched else int(position),
        'watched': watched,
        'lastUpdated': played.strftime('%Y-%m-%dT%H:%M:%S.000Z'),
    }


def _nfos(copy: Dict, progress_id: str, title_nfo):
    """(media_progress key, NFO path, length in seconds) of a movie, or of a series' episodes"""
    if copy['type'] == 'movie':
        nfo = title_nfo(copy['dir'])
        if nfo:
            yield progress_id, nfo[0], next((vf['seconds'] for vf in copy['video_files'] if not vf['extra']), 0)
        return
    for vf in copy['video_files']:
        if vf['season'] and vf['episode'] is not None:
            yield f"{progress_id}-S{vf['season']:02d}E{vf['episode']:02d}", Path(vf['file_path']).with_suffix('.nfo'), vf['seconds']


def take_over(items: List[Dict], title_nfo) -> int:
    """Save what the NFO files of the library's cards say, unless Nerdflix has something
    newer. `title_nfo`: MetadataManager.title_nfo. Returns the number of entries saved."""
    with _lock:
        name = user.first_user()
        if name is None:
            return 0
        progress = user.read_setting(name, 'media_progress') or {}
        new = {}
        for item in items:
            for copy in item['copies']:
                found = {}
                for key, path, seconds in _nfos(copy, item['progress_id'], title_nfo):
                    try:
                        modified = path.stat().st_mtime
                    except OSError:
                        continue
                    if _seen.get(path) == (modified, key):
                        continue
                    _seen[path] = (modified, key)
                    root = read_nfo(path)
                    entry = _entry(root, seconds, modified) if root is not None else None
                    if entry:
                        found[key] = entry
                if not found:
                    continue
                known = get_store().state(copy['dir']).get('nfo_progress', {})
                if item['progress_id'] != copy['id']:  # taken over by folder name, before there was a TMDB match
                    for key in [k for k in known if k == copy['id'] or k.startswith(f"{copy['id']}-S")]:
                        del known[key]
                        new[key] = None
                changed = {key: entry for key, entry in found.items() if known.get(key) != entry}
                if changed:
                    for key, entry in changed.items():
                        have = new.get(key) or progress.get(key)
                        if not have or have.get('lastUpdated', '') < entry['lastUpdated']:
                            new[key] = entry
                    get_store().update_state(copy['dir'], nfo_progress={**known, **changed})
        if new:
            user.write_setting_entries(name, 'media_progress', new)
            print(f"Watch progress of {sum(map(bool, new.values()))} titles/episodes taken over from NFO files")
        return len(new)
