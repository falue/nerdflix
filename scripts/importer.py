#!/usr/bin/env python3
"""
One-time import for someone switching from Kodi or Jellyfin (settings page and setup):
watched titles, resume positions, TMDB matches and posters. Kodi's are read from its
video database, Jellyfin's from the running server. Nothing is changed over there.

read_kodi() and read_jellyfin() return records:
    {kind: 'movie' | 'series' | 'episode', path, title, year, season, episode, ids: {tmdb, imdb, tvdb},
     show: the series' record of an episode, entry: media_progress entry or None, poster: URL or None, headers}
"""

import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional
from urllib.parse import unquote, urlsplit

import requests

from scripts import user
from scripts.store import CUSTOM_POSTER, get_store

KODI_FOLDERS = ['~/Library/Application Support/Kodi', '~/.kodi', '~/.var/app/tv.kodi.Kodi/data', '~/AppData/Roaming/Kodi',
                '~/AppData/Local/Packages/XBMCFoundation.Kodi_4n2hpmxwrvr6p/LocalCache/Roaming/Kodi']  # the last: Microsoft Store
JELLYFIN = 'http://localhost:8096'  # its usual address


class ImportFailed(Exception):
    """With a message for the user."""


def _progress(watched: bool, position: float, total: float, played: Optional[datetime]) -> Optional[Dict]:
    if not watched and position <= 0:
        return None
    return {
        'percentage': 100 if watched else min(100, round(position / total * 100)) if total else 0,
        'timeWatched': 0 if watched else int(position),
        'watched': watched,
        'lastUpdated': played.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z') if played else '',
    }


def _date(text: Optional[str]) -> Optional[datetime]:
    """Kodi: "2020-05-01 20:00:00" (local time); Jellyfin: "2020-05-01T18:00:00.1234567Z"."""
    try:
        moment = datetime.fromisoformat(re.sub(r'\.\d+', '', text or ''))
        return moment if moment.year > 1970 else None
    except ValueError:
        return None


# ----- Kodi ------------------------------------------------------------------

def kodi_database() -> Optional[Path]:
    """Kodi's video database on this computer: the one with the highest version number."""
    found = [p for folder in KODI_FOLDERS for p in (Path(folder).expanduser() / 'userdata/Database').glob('MyVideos*.db')]
    return max(found, key=lambda p: int(re.sub(r'\D', '', p.stem) or 0), default=None)


def read_kodi(database: Path) -> List[Dict]:
    try:
        db = sqlite3.connect(f'{database.resolve().as_uri()}?mode=ro', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        ids, posters = {}, {}
        for row in db.execute("SELECT media_type, media_id, type, value FROM uniqueid"):
            ids.setdefault((row['media_type'], row['media_id']), {})[row['type']] = row['value']
        for row in db.execute("SELECT media_type, media_id, url FROM art WHERE type = 'poster'"):
            url = unquote(row['url'].removeprefix('image://').rstrip('/')) if row['url'].startswith('image://') else row['url']
            if url.startswith(('http://', 'https://')):
                posters[(row['media_type'], row['media_id'])] = url
        played = """files.strFilename, path.strPath, files.playCount, files.lastPlayed,
            (SELECT timeInSeconds FROM bookmark WHERE idFile = files.idFile AND type = 1) AS position,
            (SELECT totalTimeInSeconds FROM bookmark WHERE idFile = files.idFile AND type = 1) AS total"""

        def record(row, kind, media_type, key, **more):
            name = row['strFilename']
            return {'kind': kind, 'ids': ids.get((media_type, key), {}), 'poster': posters.get((media_type, key)),
                    # "stack://<part 1> , <part 2>" is a film in several files
                    'path': name.removeprefix('stack://').split(' , ')[0] if name.startswith('stack://') else row['strPath'] + name,
                    'entry': _progress((row['playCount'] or 0) > 0, row['position'] or 0, row['total'] or 0, _date(row['lastPlayed'])), **more}

        shows = {row['idShow']: {'kind': 'series', 'title': row['c00'], 'year': None, 'path': None, 'entry': None,
                                 'ids': ids.get(('tvshow', row['idShow']), {}), 'poster': posters.get(('tvshow', row['idShow']))}
                 for row in db.execute('SELECT idShow, c00 FROM tvshow')}
        movies = [record(row, 'movie', 'movie', row['idMovie'], title=row['c00'], year=(row['premiered'] or '')[:4])
                  for row in db.execute(f'SELECT idMovie, c00, premiered, {played} FROM movie JOIN files USING (idFile) JOIN path USING (idPath)')]
        episodes = [record(row, 'episode', 'episode', row['idEpisode'], show=shows.get(row['idShow']),
                           season=int(row['c12'] or 0), episode=int(row['c13'] or 0))
                    for row in db.execute(f'SELECT idEpisode, idShow, c12, c13, {played} FROM episode JOIN files USING (idFile) JOIN path USING (idPath)')]
        db.close()
    except (sqlite3.Error, ValueError) as e:
        raise ImportFailed(f'This is not a readable video database of Kodi ({e})')
    return [*movies, *shows.values(), *episodes]


# ----- Jellyfin --------------------------------------------------------------

def jellyfin_here() -> Optional[str]:
    """The address of a Jellyfin on this computer."""
    try:
        return JELLYFIN if requests.get(f'{JELLYFIN}/System/Info/Public', timeout=1).ok else None
    except requests.RequestException:
        return None


def read_jellyfin(address: str, name: str, password: str) -> List[Dict]:
    """Everything `name` sees; signs in for this only."""
    address = address.strip().rstrip('/') or JELLYFIN
    if '://' not in address:
        address = f'http://{address}' if ':' in address else f'http://{address}:8096'
    if '/web' in address:  # copied from the browser
        address = address.split('/web')[0]
    client = 'MediaBrowser Client="Nerdflix", Device="Nerdflix", DeviceId="nerdflix-import", Version="1"'
    try:
        login = requests.post(f'{address}/Users/AuthenticateByName', timeout=15, headers={'Authorization': client},
                              json={'Username': name, 'Pw': password})
        if login.status_code in (400, 401, 403):
            raise ImportFailed('Jellyfin does not accept this name and password')
        login.raise_for_status()
        login = login.json()
        headers = {'Authorization': f'{client}, Token="{login["AccessToken"]}"'}
        items = []
        while True:
            page = requests.get(f'{address}/Items', timeout=120, headers=headers, params={
                'userId': login['User']['Id'], 'recursive': 'true', 'includeItemTypes': 'Movie,Series,Episode',
                'fields': 'Path,ProviderIds', 'sortBy': 'SortName', 'startIndex': len(items), 'limit': 1000})
            page.raise_for_status()
            page = page.json()
            items += page['Items']
            if not page['Items'] or len(items) >= page['TotalRecordCount']:
                break
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        print(f'Jellyfin import: {e}')
        raise ImportFailed(f'No Jellyfin answers at {urlsplit(address).netloc or address}')
    records = {}
    for item in items:
        data, seconds = item.get('UserData') or {}, (item.get('RunTimeTicks') or 0) / 1e7
        records[item['Id']] = {
            'kind': item['Type'].lower(), 'path': item.get('Path'), 'title': item.get('Name') or '', 'year': str(item.get('ProductionYear') or ''),
            'season': item.get('ParentIndexNumber') or 0, 'episode': item.get('IndexNumber') or 0,
            'ids': {source.lower(): value for source, value in (item.get('ProviderIds') or {}).items()},
            'entry': None if item['Type'] == 'Series' else
                     _progress(bool(data.get('Played')), (data.get('PlaybackPositionTicks') or 0) / 1e7, seconds, _date(data.get('LastPlayedDate'))),
            'poster': f"{address}/Items/{item['Id']}/Images/Primary" if (item.get('ImageTags') or {}).get('Primary') else None,
            'headers': headers,
        }
    for item in items:
        if item['Type'] == 'Episode':
            records[item['Id']]['show'] = records.get(item.get('SeriesId'))
    return list(records.values())


# ----- Into the library ------------------------------------------------------

def _tail(path) -> tuple:
    """Folder and file name: the same drive can have another path over there."""
    return tuple(part.lower() for part in re.split(r'[/\\]', str(path))[-2:])


def take(records: List[Dict], generator, username: str, status: Callable) -> Dict:
    """Save the progress for `username` (the newer one wins), then fetch other matches and the
    posters in the background. Returns {watched, resumed, found, missing}: numbers of titles/episodes."""
    if not generator.library:
        raise ImportFailed('The library is still being read; try again in a moment')
    files, matches, names = {}, {}, {}  # -> (card, its video file or None)
    for item in generator.library['data']['media_items']:
        kind = item['type']
        for copy in item['copies']:
            for vf in copy['video_files']:
                if not vf['extra']:
                    files[_tail(vf['file_path'])] = (item, vf)
        if item.get('tmdb_id'):
            matches[(kind, str(item['tmdb_id']))] = item
        for title in (item['title'], item.get('original_title')):
            if title:
                names[(kind, title.lower(), str(item.get('year') or '') if kind == 'movie' else '')] = item

    def by_name(record, kind):
        return matches.get((kind, record['ids'].get('tmdb'))) or names.get((kind, record['title'].lower(), record['year'] if kind == 'movie' else ''))

    progress = user.read_setting(username, 'media_progress') or {}
    new, titles, counts = {}, {}, {'watched': 0, 'resumed': 0, 'found': 0, 'missing': 0}
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
    for record in records:
        if record['kind'] == 'series':
            continue
        show = record.get('show')
        item, vf = files.get(_tail(record['path'] or ''), (None, None))
        if item is None:
            item = by_name(record, 'movie') if record['kind'] == 'movie' else show and by_name(show, 'series')
        season, episode = (vf['season'], vf['episode']) if vf else (record.get('season'), record.get('episode'))
        if item is None or item['type'] == 'series' and not (season and episode is not None):
            counts['missing'] += 1
            continue
        counts['found'] += 1
        key = item['progress_id'] + (f'-S{season:02d}E{episode:02d}' if item['type'] == 'series' else '')
        title = record if item['type'] == 'movie' else show
        if title:
            titles[(item['type'], item['id'])] = title
        entry, have = record['entry'], new.get(key) or progress.get(key)
        if entry and (not have or have.get('lastUpdated', '') < entry['lastUpdated']):
            new[key] = {**entry, 'lastUpdated': entry['lastUpdated'] or now}
            counts['watched' if entry['watched'] else 'resumed'] += 1
    if new:
        user.write_setting_entries(username, 'media_progress', new)
    threading.Thread(target=_matches_and_posters, args=(titles, generator, status), daemon=True).start()
    return counts


def _matches_and_posters(titles: Dict, generator, status: Callable) -> None:
    """`titles`: {(type, title folder) of a card: record}"""
    try:
        store, rematch = get_store(), False
        for key, record in titles.items():
            item = generator.library['items'].get(key)
            ids = {source: value for source, value in record['ids'].items() if source in ('tmdb', 'imdb', 'tvdb') and value}
            if not item or not ids or str(item.get('tmdb_id')) == ids.get('tmdb') or store.state(item['dir']).get('tmdb_id'):
                continue
            store.update_state(item['dir'], imported_ids=ids)  # used by MetadataManager.load_metadata
            rematch = True
        if rematch:
            generator.build_library()
        while generator.updating:
            time.sleep(1)
        wanted = {key: record for key, record in titles.items() if record['poster']}
        for n, (key, record) in enumerate(wanted.items(), 1):
            item = generator.library['items'].get(key)
            if not item or (store.dir(item['dir']) / CUSTOM_POSTER).exists():
                continue
            there = store.own_pictures(item['dir'], 'poster.jpg')
            if there and not store.is_ours(item['dir'], 'poster.jpg', there[0]):
                continue  # the poster in the folder is theirs already
            status('generating', {'message': f'Importing posters {n}/{len(wanted)}'})
            try:
                image = requests.get(record['poster'], headers=record.get('headers'), timeout=30)
                image.raise_for_status()
                if image.headers.get('Content-Type', '').startswith('image/'):
                    generator.set_poster(item, image.content)
            except requests.RequestException as e:
                print(f"Poster of {item['title']} not imported: {e}")
        status('idling', {'message': 'Import finished', 'libraryUpdated': True, 'showNotification': True})
    except Exception as e:
        print(f'Import failed: {e}')
        status('error', {'message': f'Import failed: {e}', 'showNotification': True})
