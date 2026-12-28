#!/usr/bin/env python3
"""
Media sources: folders that hold movies, series or both (one title per subfolder).

Defined in user/sources.json; without it the two folders next to the script,
./media/movies and ./media/series (downloaded app: in ~/Movies/Nerdflix or ~/Videos/Nerdflix). More can live anywhere (home folder, USB
drive, NAS). A source whose folder is unreachable is skipped until it is back.

Every media file has a virtual path "<source id>/<path inside the source>".
URLs (/media/<virtual path>) and the media API use it, so only this module
knows where a source lives on disk. The default sources have the ids
"movies" and "series", which keeps their virtual paths identical to the old
media/<kind>/... layout.
"""

import functools
import json
import os
import re
import socket
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from scripts.files import read_text, write_text

BASE_DIR = Path(__file__).resolve().parent.parent
SOURCES_FILE = BASE_DIR / 'user' / 'sources.json'
KINDS = ('movies', 'series')
MIXED = 'mixed'  # a source with both: the scan finds out what each title is (MediaCrawler.classify)
SOURCE_KINDS = (*KINDS, MIXED)
# The downloaded Nerdflix (app/build.sh) lives in a hidden folder: no place for films
VIDEOS = Path.home() / ('Movies' if sys.platform == 'darwin' else 'Videos')
INTERNAL_ROOT = str(VIDEOS / 'Nerdflix') if (BASE_DIR / 'version.json').exists() else './media'
SYSTEM_FOLDERS = {'$recycle.bin', 'system volume information', 'lost+found'}  # at the top of a drive (Windows, Linux)
DEFAULT_SOURCES = [
    {'id': 'movies', 'name': 'Movies', 'path': f'{INTERNAL_ROOT}/movies', 'kind': 'movies'},
    {'id': 'series', 'name': 'Series', 'path': f'{INTERNAL_ROOT}/series', 'kind': 'series'},
]
AVAILABILITY_TIMEOUT = 3  # seconds a caller waits for a check before taking the last answer
HANG_LIMIT = 60  # seconds a check may hang (busy drive) before the source counts as offline


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    path: Path   # as configured; relative paths are relative to the project folder
    kind: str    # one of SOURCE_KINDS
    ignored: Tuple[str, ...] = ()  # subfolders the user does not want in the library

    @property
    def kinds(self) -> Tuple[str, ...]:
        """What its titles can be."""
        return KINDS if self.kind == MIXED else (self.kind,)

    @property
    def real(self) -> str:
        return os.path.realpath(self.path)

    def skips(self, name: str) -> bool:
        """Whether this subfolder is not a title."""
        return is_hidden(name) or name in self.ignored


_lock = threading.Lock()
_cache = {'mtime': None, 'sources': []}


def all_sources() -> List[Source]:
    """Configured sources (re-read when user/sources.json changes); always with the
    default (internal) folders: Take along copies into them."""
    try:
        mtime = SOURCES_FILE.stat().st_mtime
    except FileNotFoundError:
        mtime = None
    with _lock:
        if _cache['mtime'] != mtime or not _cache['sources']:
            entries = DEFAULT_SOURCES
            if mtime is not None:
                try:
                    entries = json.loads(read_text(SOURCES_FILE))
                except ValueError as e:
                    print(f"Invalid {SOURCES_FILE}, using the default sources: {e}")
            ids = {e.get('id') for e in entries}
            entries = [d for d in DEFAULT_SOURCES if d['id'] not in ids] + entries
            _cache['sources'] = [_to_source(e) for e in entries]
            _cache['mtime'] = mtime
        return list(_cache['sources'])


def existing_sources() -> List[Source]:
    """All sources, the internal folders only once they exist."""
    return [s for s in all_sources() if not is_internal(s.id) or os.path.lexists(s.path)]


def internal(kind: str) -> Source:
    """The default folder of `kind` (DEFAULT_SOURCES)."""
    return next(s for s in all_sources() if s.id == kind)


def create_internal() -> None:
    """The internal folders, for people who keep their titles in Nerdflix's own folder."""
    for entry in DEFAULT_SOURCES:
        (BASE_DIR / entry['path']).mkdir(parents=True, exist_ok=True)


def is_internal(source_id: str) -> bool:
    return source_id in KINDS  # the default ids belong to the default folders (save)


def _to_source(entry: dict) -> Source:
    path = Path(os.path.expanduser(entry['path']))
    if not path.is_absolute():
        # Relative to the project folder, kept relative (media/movies/...) so cache keys stay stable
        path = Path(os.path.relpath(BASE_DIR / path))
    return Source(entry['id'], entry.get('name') or entry['id'], path, entry['kind'], tuple(entry.get('ignored', ())))


def save(entries: List[dict]) -> List[Source]:
    """Validate and store a new source list ({name, path, kind}; id and ignored optional)."""
    cleaned, ids = [], set()
    for entry in entries:
        path = str(entry.get('path') or '').strip()
        kind = entry.get('kind')
        if not path or kind not in SOURCE_KINDS:
            raise ValueError(f'each source needs a path and a kind ({" or ".join(SOURCE_KINDS)})')
        folder = Path(os.path.expanduser(path))
        # A default folder keeps its default id (its URLs and store data use it)
        default = next((d for d in DEFAULT_SOURCES if _is_default(d['id'], path)), None)
        # Default name from the last two folder names: /Volumes/USB/Movies -> "USB Movies"
        name = (str(entry.get('name') or '').strip() or (default and default['name'])
                or f'{folder.parent.name} {folder.name}'.strip() or path)  # path: a whole drive ("E:\\")
        source_id = (default and default['id']) or entry.get('id') or _slug(name)
        # The default ids belong to the default folders (page URLs use them too)
        reserved = set() if source_id in KINDS and _is_default(source_id, path) else set(KINDS)
        base, n = source_id, 2
        while source_id in ids or source_id in reserved:
            source_id, n = f'{base}-{n}', n + 1
        ids.add(source_id)
        cleaned.append({'id': source_id, 'name': name, 'path': path, 'kind': kind,
                        'ignored': sorted({str(folder_name) for folder_name in entry.get('ignored') or ()})})
    write_text(SOURCES_FILE, json.dumps(cleaned, indent=2))
    return all_sources()


def ignore(virtual_path: str) -> None:
    """Leave a title folder ("<source id>/<folder>") out of the library."""
    source_id, folder = virtual_path.split('/', 1)
    current = existing_sources()
    if source_id not in {s.id for s in current}:
        raise ValueError(f'unknown media source: {source_id}')
    save([{**vars(s), 'path': str(s.path), 'ignored': [*s.ignored, folder] if s.id == source_id else s.ignored} for s in current])


def _is_default(source_id: str, path: str) -> bool:
    default = next(d for d in DEFAULT_SOURCES if d['id'] == source_id)
    return os.path.realpath(BASE_DIR / default['path']) == os.path.realpath(BASE_DIR / os.path.expanduser(path))


def _slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-') or 'source'


_checks = {}     # source -> (latest check thread, its start time)
_reachable = {}  # source -> answer of the latest finished check


def _check(source: Source) -> None:
    _reachable[source] = os.path.isdir(source.path) and os.access(source.path, os.R_OK)


def is_available(source: Source) -> bool:
    """True if the folder can be listed. Runs in a thread with a timeout, since a dead
    network mount or a stalling drive can block for a minute. While a check runs (also
    one another caller started), the last answer holds; only one hanging for HANG_LIMIT
    makes the source offline, so a busy drive does not flap."""
    check, started = _checks.get(source, (None, 0.0))
    if check is None or not check.is_alive():
        check, started = threading.Thread(target=_check, args=(source,), daemon=True), time.monotonic()
        _checks[source] = (check, started)
        check.start()
        check.join(AVAILABILITY_TIMEOUT)
    if check.is_alive() and time.monotonic() - started > HANG_LIMIT:
        return False
    return _reachable.get(source, False)


def is_hidden(name: str) -> bool:
    """A folder or file nobody put there to be seen."""
    return name.startswith('.') or name.lower() in SYSTEM_FOLDERS


def is_inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(os.path.join(folder, ''))  # join: a drive ("E:\\") ends with one already


def locate(path) -> Optional[Tuple[Source, Path]]:
    """(source, path inside it) for a file or folder in a source."""
    real = os.path.realpath(path)
    for source in all_sources():
        root = source.real
        if is_inside(real, root):
            return source, Path(os.path.relpath(real, root))
    return None


def virtual(path) -> str:
    """Virtual path "<source id>/<path inside>" of a file in a source."""
    found = locate(path)
    if found is None:
        raise ValueError(f'not in a media source: {path}')
    source, rel = found
    return f'{source.id}/{rel.as_posix()}'


def resolve(virtual_path: str) -> Path:
    """Real file for a virtual path; ValueError for unknown sources or paths
    escaping their source."""
    source_id, _, rest = virtual_path.strip('/').partition('/')
    source = next((s for s in all_sources() if s.id == source_id), None)
    if source is None:
        raise ValueError(f'unknown source: {source_id}')
    candidate = os.path.realpath(os.path.join(source.path, rest))
    if not is_inside(candidate, source.real):
        raise ValueError('path escapes its source')
    return Path(candidate)


@functools.lru_cache
def place(path: str) -> str:
    """A folder for people, by its drive: "FatBastard/…/Series", "Macintosh HD/…/series", "D:/…/Series"."""
    folder = Path(os.path.realpath(path))
    mount = Path(folder.anchor) if sys.platform == 'win32' else folder  # "E:\\"
    while not os.path.ismount(mount) and mount.parent != Path('/Volumes'):  # there: also an unplugged drive
        mount = mount.parent
    # The startup drive: its name from /Volumes (macOS), else this computer's
    drive = mount.name or mount.drive or next((v.name for v in Path('/Volumes').glob('*') if os.path.realpath(v) == '/'),
                               socket.gethostname().split('.')[0])
    inside = folder.relative_to(mount).parts
    return '/'.join([drive, *(['…'] if len(inside) > 1 else []), *inside[-1:]])


_title_kinds = {}  # (source id, title folder) in mixed sources -> 'movies' or 'series'


def set_title_kind(media_dir, kind: str) -> None:
    """What a title in a mixed source is; before anything else uses the title."""
    source, rel = locate(media_dir)
    if source.kind == MIXED:
        _title_kinds[source.id, rel.parts[:1]] = kind


def title_kind(source: Source, rel: Path) -> str:
    """'movies' or 'series' for a path in a source (see locate)."""
    return _title_kinds.get((source.id, rel.parts[:1]), 'movies') if source.kind == MIXED else source.kind


def kind_of(media_dir) -> Optional[str]:
    """'movies' or 'series' for a title folder (or anything inside one)."""
    found = locate(media_dir)
    return title_kind(*found) if found else None


def is_mixed(media_dir) -> bool:
    found = locate(media_dir)
    return bool(found) and found[0].kind == MIXED
