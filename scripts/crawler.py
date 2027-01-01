#!/usr/bin/env python3
"""
Media Library Crawler
Scans media directories for video files and extracts metadata
"""

import os
import re
import shutil
import sys
import time
import unicodedata
import json
import yaml
from pathlib import Path
from send2trash import send2trash
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, asdict
from datetime import datetime

from scripts import sources
from scripts.metadata import is_our_nfo
from scripts.store import get_store

@dataclass
class VideoFile:
    """Represents a video file with metadata"""
    path: str
    filename: str
    size: int
    modified_time: datetime
    format: str
    title: str
    year: Optional[int] = None
    is_series: bool = False
    season: Optional[int] = None
    episode: Optional[int] = None
    extra: bool = False  # sample, featurette, trailer, ... (series: season 0)

@dataclass
class MediaItem:
    """Represents a media item (movie or series)"""
    title: str
    year: Optional[int]
    is_series: bool
    path: str
    video_files: List[VideoFile]
    subtitle_files: List[str]
    added_at: str
    search_titles: List[Tuple[str, Optional[int]]] = None  # TMDB searches in order: folder name, then file name


# Extras, by folder or file name
EXTRAS = re.compile(r'(?:^|[^a-z0-9])(?:samples?|extras?|featurettes?|bonus|trailers?|teasers?|interviews?|bloopers?|outtakes?'
                    r'|deleted[\W_]*scenes?|behind[\W_]*the[\W_]*scenes|making[\W_]*of|animatics?|promos?|tv[\W_]*spots?)(?:$|[^a-z0-9])', re.I)
EXTRA_SIZE = 0.1  # a movie's video under this share of its largest one is an extra (samples, featurettes)
SEASON_DIR = re.compile(r'(?:^|[^a-z0-9\'’])(?:season|series|staffel|s)[\s._-]*(\d{1,2})(?:$|[^0-9])', re.I)
EPISODE_NUMBER = re.compile(r'(?:^|[^a-z0-9])(?:episode|ep)[\s._-]*(\d{1,3})(?:$|[^0-9])', re.I)
SEASON_DOT_EPISODE = re.compile(r'[\s_-](\d{1,2})\.(\d{2})$')  # "Show 1.01"
# Disc structures (a movie in many pieces next to menus): not read yet, the files inside are skipped
DISC_FOLDERS = ('VIDEO_TS', 'BDMV')
PARTS = re.compile(r'(?:^|[^a-z0-9])(?:cd|dis[ck]|part|pt)[\s._-]*\d', re.I)  # one movie split into files
CD_NUMBER = re.compile(r'[\s._-]+(?:cd|dis[ck])[\s._-]*\d+$', re.I)  # "Alien CD1"
TRACK_NUMBER = re.compile(r'^\d{1,3}[\s._-]+')  # "01 Raiders of the Lost Ark 1981.mp4"
# Sequel numbers as words, for comparing titles: "Evil Dead II" = "Evil Dead 2"
ROMANS = ['ii', 'iii', 'iv', 'v', 'vi', 'vii', 'viii', 'ix', 'x']
ROMAN = re.compile(rf'\b({"|".join(ROMANS)})\b')
# Folder names: "(1999" wins over a bare year, which must not start the name ("2001 A Space Odyssey (1968)")
PAREN_YEAR = re.compile(r'\(((?:19|20)\d{2})(?!\d)')
# A number inside a title, as in numbered series folders: "Alien 04 Resurrection", "Hellraiser VII Deader"
SEQUEL_NUMBER = re.compile(r'^(.+?)\s+(?:\d{1,2}|[IVX]+)(?:\s+(.*))?$')
BARE_YEAR = re.compile(r'(?<=.)\b((?:19|20)\d{2})\b')
# Where a folder name's title ends besides the year: season, release tag or [
FOLDER_TITLE_END = re.compile(
    r'\bS\d{1,2}(?:E\d+)?\b|\b(?:season|series)\s*\d|\[|\b(?:480p|576p|720p|1080p|2160p|4k|hdr'
    r'|dvdrip|dvdscr|brrip|bdrip|bluray|blu-ray|webrip|web-dl|webdl|hdtv|hdrip|xvid|divx|x264|x265|h264|h265|hevc|aac|ac3|dts'
    r'|remastered|extended|unrated|internal|complete)\b', re.I)

# Files of unfinished downloads and copies
IN_PROGRESS = {'.part', '.crdownload', '.download', '.partial', '.!qb', '.aria2'}
FINDER_COPYING = datetime(1984, 1, 24).date()  # creation date Finder gives a file until it is copied


def copying(path: Path) -> bool:
    """The file is still being downloaded or copied by Finder or Explorer."""
    if path.suffix.lower() in IN_PROGRESS:
        return True
    try:
        if sys.platform == 'darwin':
            return datetime.fromtimestamp(path.stat().st_birthtime).date() == FINDER_COPYING
        if sys.platform == 'win32' and time.time() - path.stat().st_mtime < 3600:  # has its full size from the start
            open(path, 'rb').close()
    except PermissionError:  # Windows lets nobody read it until it is copied
        return sys.platform == 'win32'
    except OSError:
        pass
    return False


def unfinished(video: Path) -> bool:
    """A video outside a title folder that is not complete: also an empty one, or with the
    browser's partial file next to it ("Film.mkv.part")."""
    return copying(video) or video.stat().st_size == 0 or any(
        video.with_name(name + end).exists() for name in (video.name, video.stem) for end in IN_PROGRESS)


def copy_in_progress(directory: Path) -> bool:
    """A file in `directory` is still being downloaded or copied."""
    return any(copying(p) for p in directory.rglob('*') if p.is_file())


class MediaCrawler:
    """Crawls media directories and discovers video files"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.video_formats = self.config['video_formats']
        self.subtitle_formats = self.config['subtitle_formats']
        
        # WebSocket callback for status updates
        self.status_callback = None
        
        # Initialize previous media items for change detection
        self._previous_media_items = []
    
    def set_status_callback(self, callback):
        """Set callback function for status updates"""
        self.status_callback = callback
    
    def emit_status(self, status, details=None):
        """Emit status update via callback if available"""
        if self.status_callback:
            print(status)
            message = status  # {'type': 'status', 'status': status}
            # if details:
            #     message.update(details)
            print(f'📡 Crawler emitting status: {message}')
            self.status_callback('scanning', message)
        
    def is_video_file(self, filename: str) -> bool:
        """Check if file is a video format"""
        ext = Path(filename).suffix.lower().lstrip('.')
        return ext in self.video_formats
    
    def is_subtitle_file(self, filename: str) -> bool:
        """Check if file is a subtitle format"""
        ext = Path(filename).suffix.lower().lstrip('.')
        return ext in self.subtitle_formats
    
    def parse_filename(self, filename: str) -> Tuple[str, Optional[int], bool, Optional[int], Optional[int]]:
        """
        Parse filename to extract title, year, series info
        Returns: (title, year, is_series, season, episode)
        """
        # Remove extension
        name = Path(filename).stem

        # Normalize common separators early to improve parsing
        name = name.replace('.', ' ').replace('_', ' ')
        
        # Check for series pattern: S01E01 (also first in the name), S01 E01 (one separator), S01EP01, 1x01, etc.
        series_patterns = [
            r'(?:(.*?)[\s._-]+)??S(\d{1,2})[\s._-]?EP?(\d{3}(?!\d)|\d{1,2})[\s._-]*',
            r'(.*?)[\s._-]+(\d{1,2})x(\d{1,2})[\s._-]*',
            r'(.*?)[\s._-]+Season\s*(\d{1,2})[\s._-]+Episode\s*(\d{1,2})[\s._-]*',
        ]
        
        for pattern in series_patterns:
            match = re.match(pattern, name, re.IGNORECASE)
            if match:
                title = (match.group(1) or '').strip(' ._-')
                season = int(match.group(2))
                episode = int(match.group(3))
                return title, None, True, season, episode
        
        # Check for movie year pattern: Title (YYYY)
        year_pattern = r'(.+?)\s*\((\d{4})\)\s*$'
        match = re.match(year_pattern, name)
        if match:
            title = match.group(1).strip()
            year = int(match.group(2))
            return title, year, False, None, None
        
        # Check for year in filename: Title YYYY otherstuff (with various separators)
        year_match = re.search(r'\b(19\d{2}|20\d{2})\b', name)
        if year_match:
            year = int(year_match.group(1))
            title_part = name[:year_match.start()].strip()
            if title_part:
                return title_part, year, False, None, None
        
        # No pattern found, use filename as title
        title = name.strip(' ._-')

        # Strip common release tags that can harm TMDB matching
        # (lightweight heuristic; safe even when not present)
        title = re.sub(
            r'\b(480p|720p|1080p|2160p|4k|hdr|dvdrip|brrip|bdrip|webrip|web[- ]?dl|bluray|xvid|x264|x265|h\.?264|h\.?265|hevc|aac|ac3|dts)\b',
            '',
            title,
            flags=re.IGNORECASE,
        )
        title = re.sub(r'\s+', ' ', title).strip()
        return title, None, False, None, None
    
    def scan_sources(self) -> List[MediaItem]:
        """Title folders of every reachable source (scripts/sources.py). Copies of a title
        in several folders or sources are merged into one card later (scripts/copies.py)."""
        media_items = []
        existing_items = {item.path for item in self._previous_media_items}
        for source in sources.all_sources():
            if not sources.is_available(source):
                continue
            for item_path in sorted(Path(source.path).iterdir()):
                if not item_path.is_dir() or source.skips(item_path.name):
                    continue
                media_item = self.scan_media_directory(item_path)
                if media_item:
                    media_items.append(media_item)
                    if media_item.path not in existing_items:
                        self.emit_status(f'New media found: {media_item.title} ({media_item.year})')

        current = {item.path for item in media_items}
        for old_item in self._previous_media_items:
            if old_item.path not in current:
                self.emit_status(f'Media deleted: {old_item.title} ({old_item.year})')
        self._previous_media_items = media_items
        return media_items
    
    def scan_media_directory(self, directory: Path) -> Optional[MediaItem]:
        """Scan a single media directory and create MediaItem"""
        video_files, subtitle_files = self.list_files(directory)
        if not video_files:
            return None
        title, year, is_series, search_titles = self.classify(directory, video_files)

        store = get_store()
        store.migrate_legacy(directory)
        added_at = store.state(directory).get('added_at')
        if not added_at:
            added_at = datetime.now().isoformat()
            store.update_state(directory, added_at=added_at)

        return MediaItem(
            title=title,
            year=year,
            is_series=is_series,
            path=str(directory),
            video_files=video_files,
            subtitle_files=subtitle_files,
            added_at=added_at,
            search_titles=search_titles,
        )

    def list_files(self, directory: Path) -> Tuple[List[VideoFile], List[str]]:
        """Video files (sorted by name) and subtitle paths anywhere in a title folder;
        files still being copied are left out."""
        video_files, subtitle_files = [], []
        for file_path in directory.rglob('*'):
            if any(part.upper() in DISC_FOLDERS for part in file_path.relative_to(directory).parts[:-1]):
                continue
            if file_path.is_file() and not copying(file_path):
                if self.is_video_file(file_path.name):
                    video_file = self.create_video_file(file_path)
                    if video_file:
                        video_files.append(video_file)
                elif self.is_subtitle_file(file_path.name):
                    subtitle_files.append(str(file_path))
        video_files.sort(key=lambda v: v.filename.lower())
        return video_files, subtitle_files

    def parse_name(self, name: str) -> Tuple[str, Optional[int]]:
        """(title, year) of a title folder or file stem: "Die Hard (1990) - Die Harder" -> ("Die Hard", 1990),
        "I.May.Destroy.You.S01.COMPLETE.720p" -> ("I May Destroy You", None).
        Composed accents (macOS names can store "ü" as "u" + "¨", which TMDB does not find)."""
        name = unicodedata.normalize('NFC', name)
        if ' ' not in name:
            name = name.replace('.', ' ').replace('_', ' ')
        year = PAREN_YEAR.search(name) or BARE_YEAR.search(name)
        end = FOLDER_TITLE_END.search(name)
        title = name[:min([m.start() for m in (year, end) if m] + [len(name)])]
        if title.count('(') > title.count(')'):  # "Blutgeil (Short 1993)"
            title = title[:title.rfind('(')]
        return title.strip(' -_.,([') or name.strip(), int(year.group(1)) if year else None

    def classify(self, directory: Path, video_files: List[VideoFile], kind: Optional[str] = None) -> Tuple[str, Optional[int], bool, List[Tuple[str, Optional[int]]]]:
        """Sets each video's extra/season/episode; returns (title, year, is_series, TMDB search titles).
        kind: one of sources.SOURCE_KINDS, by default that of the folder's source; in a mixed one,
        looks_like_series decides.
        Title and year come from the folder name, the year from the main video if the folder has none.
        Movies: the largest video is the movie; samples, featurettes etc. (by name or size) are extras.
        Series: episodes are found by S01E01 / 1x01 / 1.01 / "Season 1 Episode 2" in the file name, or by a
        season folder ("Season 2", "S02") with "Episode 3" or the file order; files in extras folders
        (Extras, Featurettes, ...) and season 0 are extras."""
        parsed = {id(v): self.parse_filename(v.filename) for v in video_files}
        relative = {id(v): Path(v.path).relative_to(directory) for v in video_files}

        largest = max(video_files, key=lambda v: v.size)
        for v in video_files:
            v.extra = v is not largest and not PARTS.search(v.filename) and bool(
                EXTRAS.search(str(relative[id(v)].with_suffix(''))) or v.size < EXTRA_SIZE * largest.size)
        mains = [v for v in video_files if not v.extra]
        source_kind = kind or sources.locate(directory)[0].kind
        is_series = source_kind == 'series' or any(parsed[id(v)][2] for v in mains) or (
            source_kind == sources.MIXED and self.looks_like_series(directory, mains))
        if not kind:
            sources.set_title_kind(directory, 'series' if is_series else 'movies')

        if is_series:
            self._number_episodes(video_files, parsed, relative)
        else:
            for v in video_files:
                v.season = v.episode = None

        title, year = self.parse_name(directory.name)
        file_title, file_year = self.parse_name(Path((video_files[0] if is_series else mains[0]).filename).stem)
        year = year or file_year
        for v in video_files:
            v.title = title
            v.year = parsed[id(v)][1] or year
            v.is_series = is_series
        # Then without a number inside the title ("Alien 04 Resurrection": "Alien Resurrection",
        # "Resurrection", "Alien"), only with a year to check the match against ("Film 2" would
        # be "Film"); the part before " - " ("Bride of Re-Animator - Horror HP Lovecraft"); series last
        # without a year: TMDB matches their year exactly
        sequel = year and SEQUEL_NUMBER.match(title)
        variants = [((t or '').strip(' -:'), year) for t in (f'{sequel[1]} {sequel[2] or ""}', sequel[2], sequel[1])] if sequel else []
        if year and ' - ' in title:
            variants.append((title.partition(' - ')[0], year))
        candidates = [(title, year), (file_title, file_year or year), *variants] + ([(title, None)] if is_series else [])
        search_titles = list(dict.fromkeys(t for t in candidates if t[0]))
        return title, year, is_series, search_titles

    def looks_like_series(self, directory: Path, mains: List[VideoFile]) -> bool:
        """For titles in a mixed source without S01E01 or 1x01: another program's tvshow.nfo, a season
        folder, or several videos, not each with a year of its own, that are all numbered ("Show 1.01",
        "Episode 3", "01 - Pilot") or whose title folder names a season."""
        nfo = directory / 'tvshow.nfo'
        if nfo.exists() and not is_our_nfo(nfo.read_text(encoding='utf-8', errors='replace')):
            return True
        if any(SEASON_DIR.search(folder) for v in mains for folder in Path(v.path).relative_to(directory).parts[:-1]):
            return True
        stems = [Path(v.path).stem for v in mains]
        if len(stems) < 2 or all(self.parse_name(stem)[1] for stem in stems):
            return False
        return bool(SEASON_DIR.search(directory.name)) or all(
            SEASON_DOT_EPISODE.search(stem) or EPISODE_NUMBER.search(stem) or TRACK_NUMBER.match(f'{stem} ') for stem in stems)

    def split_plan(self, directory: Path, video_files: List[VideoFile]) -> Optional[Dict[str, List[Path]]]:
        """Several films in one movie folder ("Indiana Jones Series" with "01 Raiders of the Lost Ark
        1981.mp4", "02 Temple of Doom 1984.mp4"): new folder name "Title (Year)" -> its files (the video,
        subtitles etc. of the same year and title, or track number if all videos have one), else None.
        Every main video needs a title and year in its name; copies of a film (same title, "2" = "II",
        and year) share its folder. At least two films. After classify()."""
        mains = [v for v in video_files if not v.extra]
        if len(mains) < 2 or any(v.is_series or PARTS.search(v.filename) for v in mains):
            return None
        numbered = all(TRACK_NUMBER.match(v.filename) for v in mains)

        def film(filename):
            """(key, year), title"""
            title, year = self.parse_name(Path(filename).stem)
            number = TRACK_NUMBER.match(title)
            if numbered:
                title = TRACK_NUMBER.sub('', title)
            if title.islower():
                title = title.title()  # "evil.dead.2013.720p.mkv": "Evil Dead (2013)"
            key = int(number[0].rstrip(' ._-')) if numbered and number else re.sub(r'\W', '', ROMAN.sub(
                lambda m: str(ROMANS.index(m[0]) + 2), title.casefold()))
            return (key, year), title
        titles = {}
        for v in mains:
            key, title = film(v.filename)
            titles.setdefault(key, title)  # the first copy names the folder
        if len(titles) < 2 or not all(year and title for (_, year), title in titles.items()):
            return None
        plan = {f'{title} ({year})': [] for (_, year), title in titles.items()}
        for path in sorted(directory.rglob('*')):
            if path.is_file() and (key := film(path.name)[0]) in titles:
                plan[f'{titles[key]} ({key[1]})'].append(path)
        return plan

    def split_preview(self, directory: Path):
        """The moves split_folder makes [(file, destination)], the files that belong to no film
        (relative to `directory`, hidden ones left out) and the films there more than once:
        {folder name: [(video, resolution, size)], best first}. Raises ValueError if it can't split."""
        video_files, _ = self.list_files(directory)
        plan = video_files and not self.classify(directory, video_files, 'movies')[2] and self.split_plan(directory, video_files)
        if not plan:
            raise ValueError(f'{directory.name}: not several films with a year each')
        targets = [directory.parent / name for name in plan]
        if taken := [target.name for target in targets if target.exists()]:
            raise ValueError(f'Already exists: {", ".join(taken)}')
        moves = [(path, target / path.name) for target, files in zip(targets, plan.values()) for path in files]
        if len({destination for _, destination in moves}) < len(moves):
            raise ValueError(f'{directory.name}: files with the same name')
        moved = {path for path, _ in moves}
        leftovers = [rel for rel in (path.relative_to(directory) for path in sorted(directory.rglob('*'))
                                     if path.is_file() and path not in moved)
                     if not any(part.startswith('.') for part in rel.parts)]
        mains = {Path(v.path): v for v in video_files if not v.extra}
        copies = {}
        for name, files in plan.items():
            videos = [(path.relative_to(directory), self._resolution(path.name), mains[path].size)
                      for path in files if path in mains]
            if len(videos) > 1:
                copies[name] = sorted(videos, key=lambda v: (v[1], v[2]), reverse=True)
        return moves, leftovers, copies

    @staticmethod
    def _resolution(filename: str) -> int:
        """Lines of the picture in a file name ("1080p", "4K"), 0 if it says none."""
        if match := re.search(r'(?<![0-9])(480|576|720|1080|2160)p|\b(4k|uhd)\b', filename, re.I):
            return int(match[1]) if match[1] else 2160
        return 0

    def split_folder(self, directory: Path, leftovers: Optional[Dict[str, str]] = None,
                     trash_copies: List[str] = ()) -> List[Path]:
        """Moves each film of split_plan into its own folder next to `directory` (its files
        straight into it). leftovers: every file of no film (relative path) -> 'trash' or the name
        of a new folder to move it into (keeping its subfolders). trash_copies: videos of a film
        there more than once to trash; one copy of each stays. `directory` is removed after.
        Returns the new folders."""
        moves, unassigned, copies = self.split_preview(directory)
        targets = {destination.parent.name: destination.parent for _, destination in moves}
        leftovers = leftovers or {}
        if missing := {rel.as_posix() for rel in unassigned} - set(leftovers):
            raise ValueError(f'No choice for: {", ".join(sorted(missing))}')
        trash = []
        for rel, action in leftovers.items():
            if Path(rel) not in unassigned or (action != 'trash' and action not in targets):
                raise ValueError(f'{rel}: cannot {action}')
            if action == 'trash':
                trash.append(directory / rel)
            else:
                moves.append((directory / rel, targets[action] / rel))
        for name, videos in copies.items():
            gone = {rel.as_posix() for rel, _, _ in videos} & set(trash_copies)
            if len(gone) == len(videos):
                raise ValueError(f'{name}: one copy must stay')
            trash += [directory / rel for rel in gone]
        if unknown := set(trash_copies) - {rel.as_posix() for videos in copies.values() for rel, _, _ in videos}:
            raise ValueError(f'Not a copy: {", ".join(sorted(unknown))}')
        moves = [(path, destination) for path, destination in moves if path not in trash]
        if len({destination for _, destination in moves}) < len(moves):
            raise ValueError(f'{directory.name}: files with the same name')
        for path, destination in moves:
            destination.parent.mkdir(parents=True, exist_ok=True)
            path.rename(destination)
        for path in trash:
            send2trash(path)
        shutil.rmtree(directory)  # nothing but hidden files left
        return list(targets.values())

    def give_folder(self, video: Path) -> Path:
        """Moves a video lying directly in a source, with its subtitles and NFO, into a folder
        "Title (Year)"; an episode into its show's folder if there is one. Returns the folder."""
        name, _, is_series, _, _ = self.parse_filename(video.name)
        title, year = self.parse_name(name if is_series else video.stem)
        title = CD_NUMBER.sub('', title)
        if not title:
            raise ValueError(f'{video.name}: no title in the name')
        if title.islower():
            title = title.title()
        folder = video.parent / (f'{title} ({year})' if year else title)
        if is_series:
            def key(text):
                return re.sub(r'\W', '', text.casefold())
            for other in sorted(p for p in video.parent.iterdir() if p.is_dir() and not sources.is_hidden(p.name)):
                other_title, other_year = self.parse_name(other.name)
                if key(other_title) == key(title) and (not year or not other_year or year == other_year):
                    folder = other
                    break
        elif not PARTS.search(video.stem) and folder.is_dir() and self.list_files(folder)[0]:
            folder = video.parent / video.stem  # another copy of the film: they share a card
            if folder.exists():
                raise ValueError(f'{folder.name} already exists')
        # "Film.srt", "Film.en.srt", "Film.nfo"
        belongs = re.compile(re.escape(video.stem) + r'(\.[a-z-]{2,7})*\.(nfo|' + '|'.join(self.subtitle_formats) + ')', re.I)
        files = [video, *(p for p in video.parent.iterdir() if p.is_file() and belongs.fullmatch(p.name))]
        if taken := [p.name for p in files if (folder / p.name).exists()]:
            raise ValueError(f'Already in {folder.name}: {", ".join(taken)}')
        folder.mkdir(exist_ok=True)
        for path in files:
            path.rename(folder / path.name)
        return folder

    def _number_episodes(self, video_files, parsed, relative):
        """Season/episode of a series' videos; extras become season 0, numbered in file order."""
        any_numbers = any(p[2] for p in parsed.values())
        next_in_folder = {}  # season folder -> next episode number for files without one
        extras = 0
        for v in video_files:
            rel = relative[id(v)]
            folders = rel.parts[:-1]
            _, _, numbered, season, episode = parsed[id(v)]
            dot = SEASON_DOT_EPISODE.search(rel.stem)
            if not numbered and dot:
                numbered, season, episode = True, int(dot.group(1)), int(dot.group(2))
            v.extra = any(EXTRAS.search(f) for f in folders) or season == 0 or (
                not numbered and bool(EXTRAS.search(rel.stem)))
            if not v.extra and not numbered:
                season_dir = next((m for f in reversed(folders) if (m := SEASON_DIR.search(f))), None)
                if season_dir:
                    season = int(season_dir.group(1))
                    number = EPISODE_NUMBER.search(rel.stem)
                    folder = rel.parent
                    next_in_folder[folder] = next_in_folder.get(folder, 0) + 1
                    episode = int(number.group(1)) if number else next_in_folder[folder]
                elif not folders and not any_numbers:
                    # No episode numbers anywhere: season 1 in file order
                    season, episode = 1, next_in_folder.get('', 0) + 1
                    next_in_folder[''] = episode
                else:
                    v.extra = True
            if v.extra:
                extras += 1
                season, episode = 0, extras
            v.season, v.episode = season, episode

    def create_video_file(self, file_path: Path) -> Optional[VideoFile]:
        """Create VideoFile object from file path"""
        try:
            stat = file_path.stat()
            title, year, is_series, season, episode = self.parse_filename(file_path.name)
            
            return VideoFile(
                path=str(file_path),
                filename=file_path.name,
                size=stat.st_size,
                modified_time=datetime.fromtimestamp(stat.st_mtime),
                format=Path(file_path).suffix.lower().lstrip('.'),
                title=title,
                year=year,
                is_series=is_series,
                season=season,
                episode=episode
            )
        except Exception as e:
            print(f"Error processing {file_path}: {e}")
            return None
    
    def get_media_library(self) -> List[MediaItem]:
        """Get complete media library"""
        self.emit_status('Starting media scan...')
        media_items = self.scan_sources()
        
        for item in media_items:
            item_type = "Series" if item.is_series else "Movie"
            self.emit_status(f'Found new media: {item.title} ({item.year})')
        
        self.emit_status('scanning', {'message': f'Scan complete: {len(media_items)} items found.', 'showNotification': True})
        return media_items
    
    def save_index(self, media_items: List[MediaItem], output_path: str):
        """Save media index as JSON"""
        index_data = {
            'generated_at': datetime.now().isoformat(),
            'total_items': len(media_items),
            'movies': [asdict(item) for item in media_items if not item.is_series],
            'series': [asdict(item) for item in media_items if item.is_series]
        }
        
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, 'w') as f:
            json.dump(index_data, f, indent=2, default=str)

if __name__ == "__main__":
    crawler = MediaCrawler()
    media_items = crawler.get_media_library()
    
    print(f"Found {len(media_items)} media items:")
    for item in media_items:
        item_type = "Series" if item.is_series else "Movie"
        print(f"  {item_type}: {item.title} ({item.year}) - {len(item.video_files)} videos")
    
    crawler.save_index(media_items, "output/media_index.json")
