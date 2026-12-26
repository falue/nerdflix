#!/usr/bin/env python3
"""
Watched titles and resume positions in NFO files, shared with Kodi (library export) and
Jellyfin (with "Save user watch data to NFO files"): take_over() reads what they wrote,
write_back() writes what was watched in Nerdflix (Kodi files on). The newest wins. An NFO
belongs to no user, so this is the first user's progress.

State key 'nfo_progress' of a title: {media_progress key: {entry: what its NFO said last,
user, cleared: when it was marked as unwatched in Nerdflix}}.
"""

import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from scripts import user
from scripts.metadata import NFO_MARKER, is_our_nfo, read_nfo
from scripts.store import get_store

QUIET = 15  # seconds without new progress (saved every 5 s while playing) before it is written

_lock = threading.Lock()
_seen = {}  # NFO path -> (its modification time, media_progress key) when last read or written
_written = None  # (modification time of the progress file, library version) at the last write_back


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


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
        played = _iso(datetime.fromisoformat(root.findtext('lastplayed', '').strip()))
    except (ValueError, OverflowError):
        played = _iso(datetime.fromtimestamp(modified))
    return {
        'percentage': 100 if watched else min(100, round(position / total * 100)) if total else 0,
        'timeWatched': 0 if watched else int(position),
        'watched': watched,
        'lastUpdated': played,
    }


def _write(path: Path, entry: Optional[Dict], seconds: float) -> bool:
    """Put a media_progress entry (None: unwatched) into an NFO, keeping the rest of it."""
    try:
        ours = is_our_nfo(path.read_text(encoding='utf-8', errors='replace'))
        root = ET.parse(path, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))).getroot()
        if ours and NFO_MARKER not in ET.tostring(root, 'unicode'):  # an old one
            root.insert(0, ET.Comment(f' {NFO_MARKER} '))

        def put(parent, tag, text=None):
            element = parent.find(tag)
            if element is None:
                element = ET.SubElement(parent, tag)
            if text is not None:
                element.text = text
            return element

        watched = bool(entry and entry.get('watched'))
        put(root, 'watched', str(watched).lower())
        put(root, 'playcount', str(max(1, int(_number(root.findtext('playcount'))))) if watched else '0')
        if entry:
            put(root, 'lastplayed', datetime.fromisoformat(entry['lastUpdated']).astimezone().strftime('%Y-%m-%d %H:%M:%S'))
        resume = put(root, 'resume')
        put(resume, 'position', str(int(entry.get('timeWatched') or 0)) if entry and not watched else '0')
        put(resume, 'total', str(int(seconds)))
        ET.indent(root)
        path.write_bytes(ET.tostring(root, 'utf-8', xml_declaration=True))
        return True
    except (OSError, SyntaxError, LookupError, ValueError) as e:  # read-only, not XML, ...
        print(f"Could not write watch progress into {path}: {e}")
        return False


def _nfos(copy: Dict, progress_id: str, title_nfos):
    """(media_progress key, NFO path, length in seconds) of a movie's NFOs, or of a series' episodes"""
    if copy['type'] == 'movie':
        seconds = next((vf['seconds'] for vf in copy['video_files'] if not vf['extra']), 0)
        for path, _ in title_nfos(copy['dir']):
            yield progress_id, path, seconds
        return
    for vf in copy['video_files']:
        if vf['season'] and vf['episode'] is not None:
            yield f"{progress_id}-S{vf['season']:02d}E{vf['episode']:02d}", Path(vf['file_path']).with_suffix('.nfo'), vf['seconds']


def rename(items: List[Dict]) -> None:
    """Titles without a TMDB match keep their progress and watchlist entries under the folder name;
    once there is a match, move them (all users) to its id."""
    ids = {copy['id']: item['progress_id'] for item in items if item.get('tmdb_id') for copy in item['copies']
           if not copy['id'].isdigit()}  # "1917" could be an id
    for name in user.list_users():
        for setting in ('media_progress', 'media_watchlist'):
            data, moved = user.read_setting(name, setting) or {}, {}
            for key, value in data.items():
                folder, part = re.fullmatch(r'(.*?)(-[SX]\d\d+(?:E\d\d+)?)?', key, re.S).groups()
                if folder in ids:
                    moved[key] = None
                    moved.setdefault(ids[folder] + (part or ''), data.get(ids[folder] + (part or ''), value))
            if moved:
                user.write_setting_entries(name, setting, moved)


def take_over(items: List[Dict], title_nfos) -> int:
    """Save what the NFO files of the library's cards say, unless Nerdflix has something
    newer. `title_nfos`: MetadataManager.title_nfos. Returns the number of entries saved."""
    with _lock:
        name = user.first_user()
        if name is None:
            return 0
        progress = user.read_setting(name, 'media_progress') or {}
        new = {}
        for item in items:
            for copy in item['copies']:
                found = {}
                for key, path, seconds in _nfos(copy, item['progress_id'], title_nfos):
                    try:
                        modified = path.stat().st_mtime
                    except OSError:
                        continue
                    if _seen.get(path) == (modified, key):
                        continue
                    _seen[path] = (modified, key)
                    root = read_nfo(path)
                    entry = _entry(root, seconds, modified) if root is not None else None
                    if entry and (key not in found or found[key]['lastUpdated'] < entry['lastUpdated']):
                        found[key] = entry
                if not found:
                    continue
                stored = known = get_store().state(copy['dir']).get('nfo_progress', {})
                if item['progress_id'] != copy['id']:  # taken over before there was a TMDB match, see rename()
                    known = {re.sub(f"^{re.escape(copy['id'])}(?=-S|$)", item['progress_id'], key): value for key, value in known.items()}
                changed = {key: entry for key, entry in found.items() if known.get(key, {}).get('entry') != entry
                           and known.get(key, {}).get('cleared', '') < entry['lastUpdated']}
                for key, entry in changed.items():
                    have = new.get(key) or progress.get(key)
                    if not have or have.get('lastUpdated', '') < entry['lastUpdated']:
                        new[key] = entry
                if changed or known != stored:
                    get_store().update_state(copy['dir'], nfo_progress={
                        **known, **{key: {'entry': entry, 'user': name} for key, entry in changed.items()}})
        if new:
            user.write_setting_entries(name, 'media_progress', new)
            print(f"Watch progress of {len(new)} titles/episodes taken over from NFO files")
        return len(new)


def write_back(items: List[Dict], title_nfos, version: str) -> None:
    """Write progress that is newer than what the NFO files say into them. Does nothing while
    something is playing, or when neither the progress nor the library (`version`) is new."""
    global _written
    with _lock:
        name = user.first_user()
        file = name and user.settings_file(name, 'media_progress')
        if not file or not file.exists():
            return
        modified = file.stat().st_mtime
        if (modified, version) == _written or time.time() - modified < QUIET:
            return
        progress = user.read_setting(name, 'media_progress')
        if not progress:  # emptied or unreadable: the NFO files keep theirs
            return
        count = 0
        for item in items:
            for copy in item['copies']:
                known = get_store().state(copy['dir']).get('nfo_progress', {})
                changed = {}
                for key, path, seconds in _nfos(copy, item['progress_id'], title_nfos):
                    entry, last = progress.get(key), known.get(key)
                    if entry:
                        updated = entry.get('lastUpdated', '')
                        if not updated or last and not last.get('cleared') and last['entry']['lastUpdated'][:19] >= updated[:19]:
                            continue
                    elif not last or last.get('cleared') or last['user'] != name:
                        continue
                    if not path.exists() or not _write(path, entry, seconds):
                        continue
                    written = path.stat().st_mtime
                    _seen[path] = (written, key)
                    if entry:
                        changed[key] = {'entry': _entry(read_nfo(path), seconds, written) or {'lastUpdated': updated}, 'user': name}
                    else:
                        changed[key] = {**last, 'cleared': _iso(datetime.now())}
                    count += 1
                if changed:
                    get_store().update_state(copy['dir'], nfo_progress={**known, **changed})
        _written = (modified, version)
        if count:
            print(f"Watch progress written into {count} NFO files")
