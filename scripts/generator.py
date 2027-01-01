#!/usr/bin/env python3
"""
Static HTML Generator
Generates HTML pages from media data using Jinja2 templates
"""

import os
import re
import json
from collections import Counter
import shutil
import unicodedata
import subprocess
import time
import threading
import yaml
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Union
from datetime import datetime
from urllib.parse import quote
from jinja2 import Environment, FileSystemLoader, select_autoescape

# Set up logging
# logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Import media components
from scripts.crawler import MediaCrawler, MediaItem, VideoFile
from scripts.metadata import MetadataManager
from scripts.subtitles import SubtitleManager
from scripts import api_keys
from scripts import sources
from scripts.store import CUSTOM_POSTER, get_store
from scripts.files import write_text
from scripts import user
from scripts import updater
from scripts import offline
from scripts import copies
from scripts import takealong
from scripts import nfo_progress

def _apply_sar(coded_w: int, coded_h: int, sar: Optional[str]) -> tuple:
    """Return display dimensions, factoring in the sample aspect ratio.

    For anamorphic content (e.g. PAL DVD rips with SAR 64:45), the stored
    pixel grid differs from the intended display size. Players expand the
    frame horizontally (or vertically) based on SAR before showing it.
    ffprobe exposes SAR as a "num:den" string; SAR "0:1" means "unspecified"
    and should be treated as 1:1.
    """
    if not sar or ':' not in sar:
        return coded_w, coded_h
    try:
        num_s, den_s = sar.split(':', 1)
        num, den = int(num_s), int(den_s)
    except (ValueError, TypeError):
        return coded_w, coded_h
    if num <= 0 or den <= 0 or num == den:
        return coded_w, coded_h
    if num > den:
        # Wider pixels → expand width
        disp_w = int(round(coded_w * num / den / 2)) * 2
        disp_h = coded_h
    else:
        # Taller pixels → expand height
        disp_w = coded_w
        disp_h = int(round(coded_h * den / num / 2)) * 2
    return disp_w, disp_h


class HTMLGenerator:
    """Generates static HTML pages for the media library"""
    SORT_ARTICLES = re.compile(r'^(?:the|an?)\s+', re.IGNORECASE)  # leading words sorting skips (as Plex, Jellyfin)

    def __init__(self, config_path: str = "config.yaml", site_root: str = "."):
        self.config_path = config_path
        self.site_root = Path(site_root)
        self.static_dir = Path("static")
        self.template_dir = Path("templates")
        self.templates_dir = Path('templates')
        self.static_dir = Path('static')
        
        
        # Initialize components
        self.metadata_manager = MetadataManager("config.yaml")
        self.crawler = MediaCrawler("config.yaml")
        self.subtitle_manager = SubtitleManager("config.yaml")
        self.store = get_store()

        cache_dir = self.metadata_manager.cache_dir
        self._probe_cache_path = cache_dir / 'probe.json'
        try:
            with open(self._probe_cache_path, 'r', encoding='utf-8') as f:
                self._probe_cache = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self._probe_cache = {}
        self._probe_dirty = False
        # Serializes library builds (watcher, websocket commands)
        self._lock = threading.Lock()
        self.library = None  # set by build_library()
        self._extras_thread = None  # MDBList and TheIntroDB downloads after a build
        self._online_thread = None  # online part of the build (_update_online)
        self._online_pending = False
        self.status_callback = None  # (status, details) for build progress, set by main.py
        self._progress_at = 0
        self.build_message = 'Reading the media folders'  # what the running build does (startup page)
        self._downloads_at_start = 0

        try:
            with open(self.config_path, 'r') as f:
                self.config = yaml.safe_load(f) or {}
        except Exception:
            self.config = {}

        print(f"HTML Generator initialized with site root: {self.site_root}")
        
        # Setup Jinja2 environment
        self.jinja_env = Environment(
            loader=FileSystemLoader(self.templates_dir),
            autoescape=select_autoescape(['html', 'xml'])
        )
        
        # Add custom filters
        self.jinja_env.filters['format_time'] = self.format_time_filter
        self.jinja_env.filters['format_runtime'] = self.format_runtime_filter
        self.jinja_env.filters['urlencode'] = lambda s: quote(str(s))
        self.jinja_env.policies['json.dumps_kwargs'] = {}  # tojson keeps the order of the subtitle languages
        self.jinja_env.filters['display_title'] = self.display_title_filter
        self.jinja_env.globals['subtitle_language_names'] = SubtitleManager.LANGUAGE_NAMES

    @staticmethod
    def display_title_filter(filename, title=None, year=None):
        """Compute a human-friendly title for a video file.

        If the filename (normalized) starts with the item's title (normalized),
        the file is considered the "real" movie/episode and we return
        "Title (Year)". Otherwise we return the filename stem with any
        non-alphanumeric characters replaced by spaces.
        """
        if not filename:
            return ''
        stem = os.path.splitext(str(filename))[0]
        norm_stem = re.sub(r'[^a-z0-9]', '', stem.lower())
        norm_title = re.sub(r'[^a-z0-9]', '', (title or '').lower())
        if norm_title and norm_stem.startswith(norm_title):
            if year:
                return f"{title} ({year})"
            return title
        return re.sub(r'[^A-Za-z0-9]+', ' ', stem).strip()

    def _get_role_settings(self):
        """Load + cache the role configuration combined with user overrides.

        The `roles` section of config.yaml is re-read from disk on every
        cache miss so that adding/editing roles takes effect on the next
        regenerate without requiring a server restart.

        Returns a dict with keys:
            available_by_id : {id: {id,label,jobs}}
            cards / details / similar : ordered list of role ids
        """
        if getattr(self, '_role_settings_cache', None) is not None:
            return self._role_settings_cache

        # Hot-reload roles from config.yaml so the section can be edited
        # without restarting the server.
        roles_cfg = self.config.get('roles') or {}
        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                disk_cfg = yaml.safe_load(f) or {}
            disk_roles = disk_cfg.get('roles')
            if isinstance(disk_roles, dict):
                roles_cfg = disk_roles
                self.config['roles'] = disk_roles  # keep in-memory copy fresh too
        except Exception as e:
            print(f"Warning: could not re-read roles from {self.config_path}: {e}")

        available = roles_cfg.get('available') or []
        defaults = roles_cfg.get('defaults') or {}

        # Normalize available entries
        available_by_id = {}
        ordered_ids = []
        for entry in available:
            if not isinstance(entry, dict):
                continue
            rid = entry.get('id')
            if not rid:
                continue
            kind = entry.get('kind')
            jobs = entry.get('jobs') or ([entry.get('label') or rid] if kind != 'meta' else [])
            available_by_id[rid] = {
                'id': rid,
                'label': entry.get('label') or rid,
                'jobs': [str(j) for j in jobs if j],
                'kind': kind,
            }
            ordered_ids.append(rid)

        # Global role overrides — shared across all users.
        user_settings = user.read_role_settings()

        def select(place):
            ids = user_settings.get(place)
            if not isinstance(ids, list):
                ids = defaults.get(place, []) or []
            return [rid for rid in ids if rid in available_by_id]

        self._role_settings_cache = {
            'available_by_id': available_by_id,
            'ordered_ids': ordered_ids,
            'cards': select('cards'),
            'details': select('details'),
            'similar': select('similar'),
        }
        return self._role_settings_cache

    @staticmethod
    def _resolve_role_people(crew_by_job, synonyms):
        """Pick people from crew_by_job whose job matches any synonym (case-insensitive)."""
        if not crew_by_job:
            return []
        lower_map = {}
        for job, people in crew_by_job.items():
            lower_map.setdefault(str(job).lower(), []).extend(people or [])
        seen = set()
        out = []
        for syn in synonyms:
            for person in lower_map.get(str(syn).lower(), []):
                if not isinstance(person, dict):
                    continue
                key = person.get('id') or person.get('name')
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append(person)
        return out

    @staticmethod
    def _meta_role_people(rid, metadata):
        """Return list of `{name}` entries for a `kind: meta` pseudo-role.

        Pseudo-roles surface entities from movie metadata (production
        companies, countries) into the same `role.people` shape that
        the templates use for crew, so cards/details render uniformly.
        """
        if not metadata:
            return []
        # Movies expose `production_companies` / `production_countries`;
        # series store the same data under `studios` / `countries`.
        # Try the movie-shaped attr first, fall back to the series one.
        attr_map = {
            'production_companies': ('production_companies', 'studios'),
            'production_countries':  ('production_countries', 'countries'),
        }
        attrs = attr_map.get(rid)
        if not attrs:
            return []
        coll = []
        for attr in attrs:
            coll = getattr(metadata, attr, None) or []
            if coll:
                break
        # Stable ref key so the generator can run TMDB-backed similar
        # lookups by company id (rid='production_companies') or by ISO
        # 3166-1 code (rid='production_countries'). The templates only
        # read `name`, so the extra `_ref` field is harmless there.
        ref_key = 'id' if rid == 'production_companies' else 'iso_3166_1'
        out = []
        seen = set()
        for entry in coll:
            if isinstance(entry, dict):
                name = entry.get('name')
                ref = entry.get(ref_key)
            else:
                name = str(entry) if entry else ''
                ref = None
            if not name or name in seen:
                continue
            seen.add(name)
            out.append({'name': name, '_ref': ref})
        return out

    def _build_role_lists(self, crew_by_job, tmdb_id, tmdb_to_local, metadata=None, item_id=None):
        """Build (card_roles, details_roles, similar_roles) for a single item.

        Each role entry is `{id, label, people: [...]}`. Similar entries
        additionally carry `person_name` and `movies` (list of related films).
        """
        rs = self._get_role_settings()
        avail = rs['available_by_id']

        def make(place):
            out = []
            for rid in rs.get(place, []):
                role = avail.get(rid)
                if not role:
                    continue
                if role.get('kind') == 'meta':
                    people = self._meta_role_people(rid, metadata)
                    if not people:
                        continue
                    # `_ref` is only needed by the `similar` loop below; keep
                    # the public card/details payload to just `{name}`.
                    public_people = [{'name': p.get('name', '')} for p in people]
                    out.append({'id': rid, 'label': role['label'], 'people': public_people})
                    continue
                people = self._resolve_role_people(crew_by_job, role['jobs'])
                if not people:
                    continue
                out.append({'id': rid, 'label': role['label'], 'people': people})
            return out

        card_roles = make('cards')
        details_roles = make('details')

        similar_roles = []
        for rid in rs.get('similar', []):
            role = avail.get(rid)
            if not role:
                continue
            if role.get('kind') == 'meta':
                index_map = (
                    getattr(self, '_company_to_items', None) if rid == 'production_companies'
                    else getattr(self, '_country_to_items', None)
                ) or {}
                meta_people = self._meta_role_people(rid, metadata)
                for entity in meta_people:
                    name = entity.get('name', '')
                    ref = entity.get('_ref')
                    if not name:
                        continue
                    movies = []
                    seen_keys = set()
                    # 1) Local library matches first.
                    for entry in index_map.get(name.lower(), []) or []:
                        eid = entry.get('id')
                        epath = (entry.get('local_info') or {}).get('path')
                        if item_id and epath == item_id:
                            continue
                        if tmdb_id and eid == tmdb_id:
                            continue
                        key = eid if eid is not None else epath
                        if key in seen_keys:
                            continue
                        seen_keys.add(key)
                        movies.append({
                            'id': eid,
                            'title': entry.get('title'),
                            'release_date': entry.get('release_date'),
                            'local_info': entry.get('local_info'),
                        })
                        if len(movies) >= 6:
                            break
                    # 2) Top up with TMDB Discover until 6 entries.
                    if len(movies) < 6 and ref:
                        try:
                            if rid == 'production_companies':
                                cid = int(ref) if ref else None
                                tmdb_movies = (self.metadata_manager.get_company_movies(cid) or []) if cid else []
                                tmdb_series = (self.metadata_manager.get_company_series(cid) or []) if cid else []
                            else:
                                iso = str(ref).upper() if ref else ''
                                tmdb_movies = self.metadata_manager.get_country_movies(iso) or []
                                tmdb_series = self.metadata_manager.get_country_series(iso) or []
                        except Exception as e:
                            print(f"TMDB meta-similar lookup failed ({rid}={ref}): {e}")
                            tmdb_movies, tmdb_series = [], []
                        # Interleave so both kinds are represented.
                        merged = []
                        i = 0
                        while i < max(len(tmdb_movies), len(tmdb_series)):
                            if i < len(tmdb_movies):
                                merged.append(('movie', tmdb_movies[i]))
                            if i < len(tmdb_series):
                                merged.append(('series', tmdb_series[i]))
                            i += 1
                        for kind, m in merged:
                            mid = m.get('id') if isinstance(m, dict) else None
                            if not mid or mid == tmdb_id or mid in seen_keys:
                                continue
                            seen_keys.add(mid)
                            local_info = (tmdb_to_local or {}).get(mid)
                            movies.append({
                                'id': mid,
                                'title': self._title_of(m),
                                'release_date': m.get('release_date'),
                                'local_info': local_info,
                                'tmdb_kind': kind,  # 'movie' | 'series' for template links
                            })
                            if len(movies) >= 6:
                                break
                    if not movies:
                        continue
                    similar_roles.append({
                        'id': rid,
                        'label': role['label'],
                        'people': [{'name': name}],
                        'person_name': name,
                        'person_id': '',
                        'movies': movies,
                    })
                continue
            if not tmdb_id:
                continue
            people = self._resolve_role_people(crew_by_job, role['jobs'])
            if not people:
                continue
            primary = people[0]
            pid = primary.get('id')
            try:
                pid_int = int(pid) if pid else None
            except (TypeError, ValueError):
                pid_int = None
            movies = []
            if pid_int:
                try:
                    raw = self.metadata_manager.get_person_movies(pid_int, role['jobs']) or []
                except Exception as e:
                    print(f"Error fetching person movies for {pid_int} ({role['label']}): {e}")
                    raw = []
                for m in raw:
                    mid = m.get('id') if isinstance(m, dict) else None
                    if not mid or mid == tmdb_id:
                        continue
                    local_info = tmdb_to_local.get(mid) if tmdb_to_local else None
                    movies.append({
                        'id': mid,
                        'title': self._title_of(m),
                        'release_date': m.get('release_date'),
                        'local_info': local_info,
                    })
                    if len(movies) >= 6:
                        break
            if not movies:
                continue
            similar_roles.append({
                'id': rid,
                'label': role['label'],
                'people': people,
                'person_name': primary.get('name', ''),
                'person_id': primary.get('id', ''),
                'movies': movies,
            })
        return card_roles, details_roles, similar_roles

    def _build_meta_indexes(self, all_media_items, metadata_by_path):
        """Build production-company / country -> [local item entries] indexes.

        Used by `_build_role_lists` to populate the `similar` block for the
        `production_companies` / `production_countries` pseudo-roles with
        other library items sharing the same company/country.
        """
        company_to_items = {}
        country_to_items = {}
        for it in all_media_items:
            md = metadata_by_path.get(it.path)
            if not md:
                continue
            it_id = os.path.basename(it.path)
            it_tmdb_id = getattr(md, 'tmdb_id', None)
            release_date = getattr(md, 'release_date', None) or (str(it.year) if it.year else '')
            entry = {
                'id': it_tmdb_id,
                'title': self._title_of(md, it.title),
                'release_date': release_date,
                'local_info': {
                    'title': it.title,
                    'path': it_id,
                    'type': 'series' if it.is_series else 'movie',
                    'year': it.year,
                },
            }
            companies = (getattr(md, 'production_companies', None) or
                         getattr(md, 'studios', None) or [])
            countries = (getattr(md, 'production_countries', None) or
                         getattr(md, 'countries', None) or [])
            for c in companies:
                name = c.get('name') if isinstance(c, dict) else (str(c) if c else '')
                if name:
                    company_to_items.setdefault(name.lower(), []).append(entry)
            for c in countries:
                name = c.get('name') if isinstance(c, dict) else (str(c) if c else '')
                if name:
                    country_to_items.setdefault(name.lower(), []).append(entry)
        self._company_to_items = company_to_items
        self._country_to_items = country_to_items

    def _subtitle_files(self, title_dir) -> List[str]:
        """Subtitle files of a title: its folder, then the store (same name: folder wins)."""
        exts = set(self.config.get('subtitle_formats') or [])
        files = {}
        for folder in (self.store.dir(title_dir), Path(title_dir)):
            if folder.is_dir():
                for p in folder.iterdir():
                    if p.is_file() and p.suffix.lower().lstrip('.') in exts:
                        files[p.name] = str(p)
        return sorted(files.values())

    def item_for_video(self, video_path: Path):
        """(library item, its video file entry) for a real video path; (None, None) if unknown."""
        for item in (self.library or {'items': {}})['items'].values():
            for vf in item['video_files']:
                if os.path.realpath(vf['file_path']) == str(video_path):
                    return item, vf
        return None, None

    def set_poster(self, item: Dict, image: Optional[bytes]) -> str:
        """Use `image` as the title's poster (all its copies), or the automatic one again (None);
        returns its URL. With Kodi files on it also replaces the media folder's."""
        folders = [copy['dir'] for copy in item['copies']]
        for folder in folders:
            stored = self.store.path(folder, 'poster.jpg')
            there = self.store.own_pictures(folder, 'poster.jpg')
            if self.store.kodi:
                theirs = there[0].read_bytes() if there and not self.store.is_ours(folder, 'poster.jpg', there[0]) else None
                if image or (not theirs and stored.exists()):
                    self.store.write_picture(folder, 'poster.jpg', image or stored.read_bytes())
                if theirs:
                    stored.write_bytes(theirs)  # for "the automatic one again"
        for folder in folders:
            path = self.store.path(folder, CUSTOM_POSTER)
            if image is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(image)
        for entry in (item, *item['copies']):  # choose_copy builds the card from the copies
            poster = self.store.picture(entry['dir'], 'poster.jpg')
            old, entry['poster_url'] = entry['poster_url'], self._image_url(poster) if poster else '/static/images/no_poster.jpg'
            if entry.get('video_poster_url') == old:  # no fanart: the player shows the poster
                entry['video_poster_url'] = entry['poster_url']
        self.library['pages'].clear()
        return item['poster_url']

    def refresh_subtitles(self, item: Dict) -> None:
        """Re-read a library item's subtitle files from disk (also its copies, which
        choose_copy builds the card from) and drop the rendered pages."""
        for entry in (item, *item['copies']):
            files = self._subtitle_files(entry['dir'])
            entry['subtitle_files'] = [self._file_url(sub) for sub in files]
            entry['subtitle_tracks'] = self._subtitle_tracks(files)
            entry['subtitle_languages'] = self._get_subtitle_languages(files)
            for vf in entry['video_files']:
                own = files if vf['title_dir'] == entry['dir'] else self._subtitle_files(vf['title_dir'])
                vf['subtitle_tracks'] = self._subtitle_tracks(own, Path(vf['file_path']).stem)
        self.library['pages'].clear()

    def choose_copy(self, item: Dict, copy_key: str) -> Dict:
        """Show the copy `copy_key` (one of the card's copies) from now on; returns the new card."""
        with self._lock, offline.no_downloads():
            for copy in item['copies']:
                self.store.update_state(copy['dir'], copy=copy_key)
            if item['type'] == 'series':
                card = copies.merge(item['copies'], {copy_key})[0]
                self._prepare_series(card)
            else:
                card = copies.movie_card(item['copies'], {copy_key})
                card.update({key: item[key] for key in ('progress_id', 'edition') if key in item})
            self._attach_scores([card])
            self._attach_segments([card])
            library = self.library
            for key, value in list(library['items'].items()):
                if value is item:
                    library['items'][key] = card
            library['items'][(card['type'], card['id'])] = card
            media_items = library['data']['media_items']
            media_items[media_items.index(item)] = card
            library['pages'].clear()
            return card

    def delete_subtitle(self, item: Dict, file_id: int) -> List[str]:
        """Delete a downloaded OpenSubtitles file (<video>.os<file_id>.<lang>.vtt) from the
        item's store and folder; returns the URLs it had."""
        title_dirs = {item['dir'], *(vf['title_dir'] for vf in item['video_files'])}
        files = [p for title_dir in title_dirs for folder in (self.store.dir(title_dir), Path(title_dir))
                 for p in folder.glob(f'*.os{file_id}.*.vtt')]
        urls = [self._file_url(p) for p in files]
        for p in files:
            p.unlink()
        self.refresh_subtitles(item)
        return urls

    def _file_url(self, path) -> str:
        """URL of a file in a media source (/media/<virtual path>) or in the store."""
        found = sources.locate(path)
        rel = f"media/{found[0].id}/{found[1].as_posix()}" if found else os.path.relpath(path, self.site_root).replace(os.sep, "/")
        return "/" + quote(rel, safe="/")

    def _image_url(self, path: Path) -> str:
        """URL of a local image, versioned by its file time so a replaced image is refetched."""
        return self._file_url(path) + f"?v={int(path.stat().st_mtime)}"

    def _format_audio_channels(self, channels: Any) -> Optional[str]:
        """Format audio channel count for display"""
        try:
            channels_int = int(channels)
        except (ValueError, TypeError):
            return None

        if channels_int == 1:
            return "Mono"
        if channels_int == 2:
            return "Stereo"
        if channels_int == 6:
            return "5.1"
        if channels_int == 8:
            return "7.1"
        return f"{channels_int} channels"

    def _format_audio_sample_rate(self, sample_rate: Any) -> Optional[str]:
        """Format audio sample rate for display"""
        try:
            return f"{int(sample_rate) / 1000:.1f} kHz"
        except (ValueError, TypeError):
            return None

    def _format_audio_bitrate(self, bit_rate: Any) -> Optional[str]:
        """Format audio bitrate for display"""
        try:
            bitrate_kbps = int(bit_rate) / 1000
            return f"{bitrate_kbps:.0f} kbps"
        except (ValueError, TypeError):
            return str(bit_rate) if bit_rate else None

    def _probe(self, video_path: str) -> Dict[str, Any]:
        """ffprobe streams + format of a file, cached by path, size and mtime."""
        try:
            st = os.stat(video_path)
        except FileNotFoundError:
            return {}
        key = f"{st.st_size}:{st.st_mtime_ns}"
        entry = self._probe_cache.get(video_path)
        if entry and entry['key'] == key:
            return entry['data']
        cmd = ['ffprobe', '-v', 'quiet', '-print_format', 'json', '-show_streams', '-show_format', video_path]
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            data = json.loads(result.stdout) if result.returncode == 0 else {}
        except (subprocess.TimeoutExpired, json.JSONDecodeError, FileNotFoundError):
            return {}  # not cached: retried next time
        self._probe_cache[video_path] = {'key': key, 'data': data}
        self._probe_dirty = True
        return data

    def _quality(self, video_path: str) -> list:
        """[height, plays in the browser without converting, bitrate, audio channels]: ranks
        copies of a title (scripts/copies.py)"""
        video = next(iter(self._streams(video_path, 'video')), {})
        audio = next(iter(self._streams(video_path, 'audio')), {})
        bitrate = (self._probe(video_path).get('format') or {}).get('bit_rate')
        return [int(video.get('height') or 0), int(self._is_direct_playable(video_path)),
                int(bitrate or 0), int(audio.get('channels') or 0)]

    def _sort_title(self, title: str, translated: Optional[str]) -> str:
        """What the grid sorts and the letter bar files a title by: an original title in
        another script by its translation (기생충 as Parasite), without a leading The/A/An."""
        first = next((ch for ch in title if ch.isalpha()), '')
        if translated and first and not unicodedata.name(first, '').startswith('LATIN'):
            title = translated
        return self.SORT_ARTICLES.sub('', title, count=1)

    def _copy_label(self, item: MediaItem, place: str) -> str:
        """'FatBastard/…/Movies: 1080p · H264 · MKV': a copy of a title on its page, where it is first"""
        vf = next((vf for vf in item.video_files if not vf.extra), None)
        video = next(iter(self._streams(vf.path, 'video')), {}) if vf else {}
        parts = [f"{video['height']}p" if video.get('height') else '', (video.get('codec_name') or '').upper(),
                 Path(vf.path).suffix.lstrip('.').upper() if vf else '']
        return f"{place}: {' · '.join(p for p in parts if p)}"

    def _is_direct_playable(self, video_path: str) -> bool:
        """Browser plays the file without transcoding (mirrors media_api.decide_playback_mode)."""
        probe = self._probe(video_path)
        video = next(iter(self._streams(video_path, 'video')), {})
        audio = next(iter(self._streams(video_path, 'audio')), None)
        return (
            Path(video_path).suffix.lower() in {'.mp4', '.m4v'}
            and 'mp4' in (probe.get('format') or {}).get('format_name', '')
            and video.get('codec_name') in {'h264', 'avc1'}
            and (audio is None or audio.get('codec_name') in {'aac', 'mp4a'})
        )

    def _streams(self, video_path: str, codec_type: str) -> List[Dict[str, Any]]:
        return [s for s in self._probe(video_path).get('streams', []) if s.get('codec_type') == codec_type]

    def _save_probe_cache(self, keep_paths: set):
        """Write the probe cache, dropping entries of files not in `keep_paths`, except
        those on offline sources (unplugged drive), so their return needs no ffprobe."""
        offline_roots = tuple(os.path.join(s.path, '') for s in sources.all_sources() if not sources.is_available(s))
        pruned = {p: e for p, e in self._probe_cache.items() if p in keep_paths or p.startswith(offline_roots)}
        self._probe_dirty |= len(pruned) != len(self._probe_cache)
        self._probe_cache = pruned
        if self._probe_dirty:
            write_text(self._probe_cache_path, json.dumps(self._probe_cache))
            self._probe_dirty = False

    def _extract_audio_tracks(self, audio_streams: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Per-audio-track metadata from ffprobe audio streams"""
        tracks: List[Dict[str, Any]] = []
        for index, audio in enumerate(audio_streams, start=1):
            tags = audio.get('tags', {}) if isinstance(audio.get('tags'), dict) else {}
            disposition = audio.get('disposition', {}) if isinstance(audio.get('disposition'), dict) else {}

            track = {
                'index': index,
                'codec': audio.get('codec_name', '').upper() if audio.get('codec_name') else None,
                'sample_rate': self._format_audio_sample_rate(audio.get('sample_rate')),
                'channels': self._format_audio_channels(audio.get('channels')),
                'bitrate': self._format_audio_bitrate(audio.get('bit_rate')),
                'language': tags.get('language') or tags.get('LANGUAGE') or 'und',
                'title': tags.get('title') or tags.get('TITLE') or None,
                'default': bool(disposition.get('default', 0)),
            }
            tracks.append(track)
        return tracks

    def _extract_video_details(self, video_path: str) -> Dict[str, Any]:
        """Extract comprehensive video details from the (cached) ffprobe data"""
        details = {}
        for stream in self._streams(video_path, 'video'):
            if 'width' in stream and 'height' in stream:
                coded_w = int(stream['width'])
                coded_h = int(stream['height'])
                disp_w, disp_h = _apply_sar(coded_w, coded_h, stream.get('sample_aspect_ratio'))
                details['resolution'] = f"{disp_w}x{disp_h}"
                details['width'] = disp_w
                details['height'] = disp_h
                details['coded_width'] = coded_w
                details['coded_height'] = coded_h
                if stream.get('sample_aspect_ratio'):
                    details['sample_aspect_ratio'] = stream['sample_aspect_ratio']
                    
            if 'frame_rate' in stream:
                # Convert frame rate to decimal
                try:
                    if '/' in stream['frame_rate']:
                        num, den = stream['frame_rate'].split('/')
                        fps = float(num) / float(den)
                        details['frame_rate'] = f"{fps:.2f} fps"
                    else:
                        details['frame_rate'] = f"{float(stream['frame_rate']):.2f} fps"
                except (ValueError, ZeroDivisionError):
                    details['frame_rate'] = stream['frame_rate']
                    
            if 'bit_rate' in stream:
                # Convert to Mbps
                try:
                    bitrate_bps = int(stream['bit_rate'])
                    bitrate_mbps = bitrate_bps / 1000000
                    details['video_bitrate'] = f"{bitrate_mbps:.1f} Mbps"
                except (ValueError, TypeError):
                    details['video_bitrate'] = stream['bit_rate']
                    
            if 'codec_name' in stream:
                details['video_codec'] = stream['codec_name'].upper()
                    
            if 'pix_fmt' in stream:
                details['pixel_format'] = stream['pix_fmt']
                    
            # Get aspect ratio
            if 'display_aspect_ratio' in stream:
                details['aspect_ratio'] = stream['display_aspect_ratio']
            elif 'width' in stream and 'height' in stream:
                width = stream['width']
                height = stream['height']
                from math import gcd
                g = gcd(width, height)
                simplified_width = width // g
                simplified_height = height // g
                details['aspect_ratio'] = f"{simplified_width}:{simplified_height}"

        # Get audio stream information
        audio_tracks = self._extract_audio_tracks(self._streams(video_path, 'audio'))
        if audio_tracks:
            first_track = audio_tracks[0]
            if first_track.get('codec'):
                details['audio_codec'] = first_track['codec']
            if first_track.get('sample_rate'):
                details['sample_rate'] = first_track['sample_rate']
            if first_track.get('channels'):
                details['channels'] = first_track['channels']
            if first_track.get('bitrate'):
                details['audio_bitrate'] = first_track['bitrate']

            details['audio_streams'] = len(audio_tracks)
            details['audio_tracks'] = audio_tracks

        # General format information
        format_info = self._probe(video_path).get('format', {})
        if 'duration' in format_info:
            try:
                duration = float(format_info['duration'])
                hours = int(duration // 3600)
                minutes = int((duration % 3600) // 60)
                seconds = int(duration % 60)
                if hours > 0:
                    details['duration'] = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
                else:
                    details['duration'] = f"{minutes:02d}:{seconds:02d}"
            except (ValueError, TypeError):
                pass

        if 'bit_rate' in format_info:
            try:
                bitrate_bps = int(format_info['bit_rate'])
                bitrate_mbps = bitrate_bps / 1000000
                details['total_bitrate'] = f"{bitrate_mbps:.1f} Mbps"
            except (ValueError, TypeError):
                details['total_bitrate'] = format_info['bit_rate']

        if 'format_name' in format_info:
            details['container'] = format_info['format_name'].split(',')[0].upper()

        return details
    
    def _get_subtitle_languages(self, subtitle_files: List[str]) -> List[Dict[str, str]]:
        """Extract and map subtitle languages from subtitle files"""
        languages = []
        seen_langs = set()
        
        for sub in subtitle_files:
            subtitle_info = self.subtitle_manager.parse_subtitle_filename(Path(sub))
            if not subtitle_info:
                continue

            lang_code = (subtitle_info.get('language') or 'und').lower()
            forced = bool(subtitle_info.get('forced', False))
            label = subtitle_info.get('label') or lang_code.upper()
            name = label if forced else label.replace(' (Forced)', '')
            dedupe_key = f"{lang_code}:{'forced' if forced else 'normal'}"

            if dedupe_key in seen_langs:
                continue

            languages.append({
                'code': lang_code.upper(),
                'name': name,
                'forced': forced,
                'format': (subtitle_info.get('format') or '').upper(),
            })
            seen_langs.add(dedupe_key)
        
        return sorted(languages, key=lambda x: (x.get('code') or '', x.get('name') or ''))
    
    def format_time_filter(self, seconds):
        """Format seconds as MM:SS or HH:MM:SS"""
        if not seconds:
            return "0:00"
        
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        secs = int(seconds % 60)
        
        if hours > 0:
            return f"{hours}:{minutes:02d}:{secs:02d}"
        else:
            return f"{minutes}:{secs:02d}"
    
    def format_runtime_filter(self, runtime_minutes):
        """Format runtime in minutes as X:XXh or XXm format"""
        if not runtime_minutes or runtime_minutes <= 0:
            return ""
        
        hours = int(runtime_minutes // 60)
        minutes = int(runtime_minutes % 60)
        
        if hours > 0:
            return f"{hours}:{minutes:02d}h"
        else:
            return f"{minutes}m"
    
    def _title_of(self, data, fallback=None):
        """Title of TMDB data (dict or metadata): the original one (library setting), else the
        translated one; `fallback` without data"""
        if not data:
            return fallback
        get = data.get if isinstance(data, dict) else lambda key: getattr(data, key, None)
        original = self.store.original_titles and (get('original_title') or get('original_name'))
        return original or get('title') or get('name') or fallback

    def _progress(self, step: str, n: int, total: int, path: str = ''):
        """Build progress for the startup page and the status line (at most twice a second),
        with the downloads of this build (new titles, outdated TMDB data). Stops the online
        part when a new build is waiting."""
        if self._online_pending and not offline.active():
            raise _Superseded
        downloads = self.metadata_manager.downloads - self._downloads_at_start
        message = f'{step} {n}/{total}' + (f' ({path})' if path else '') + (f' · downloading from TMDB ({downloads} so far)' if downloads else '')
        self.build_message = message[0].upper() + message[1:]
        now = time.monotonic()
        # The online part shows up only once it downloads something
        if self.status_callback and (offline.active() or downloads) and (n == total or now - self._progress_at >= .5):
            self._progress_at = now
            self.status_callback('generating', {'message': f'Updating library: {message}'})

    def load_media_data(self) -> Dict[str, Any]:
        """Load and process all media data"""
        print("Loading media data...")

        # Get media items
        all_media_items = self.crawler.get_media_library()

        items = []

        # Create TMDB ID to local media mapping for similar items lookup.
        # IMPORTANT: built from ALL media items, not just filtered ones, and
        # always rebuilt so the similar-items links stay complete. The
        # underlying TMDB responses are still cached in cache/tmdb, so this
        # costs no extra API calls.
        print("Building complete TMDB mapping for similar items...")
        tmdb_to_local = {}
        metadata_by_path = {}  # NFO or TMDB match per title, reused below
        # First pass: build the complete TMDB mapping from all library items
        for n, item in enumerate(all_media_items, 1):
            self._progress('looking up titles', n, len(all_media_items), item.path)
            # Load metadata for this item to get TMDB ID
            # Without an NFO (Kodi compatibility off) the TMDB match is the metadata;
            # kept so the build below only downloads images that are missing
            metadata = self.metadata_manager.load_metadata(item.path) or self._tmdb_match(item)
            metadata_by_path[item.path] = metadata

            # Add to TMDB mapping if we have a TMDB ID
            tmdb_id = getattr(metadata, 'tmdb_id', None) if metadata else None
            if tmdb_id is not None:
                item_id = os.path.basename(item.path)
                tmdb_to_local[tmdb_id] = {
                    'title': item.title,
                    'path': item_id,
                    'type': 'series' if item.is_series else 'movie',
                    'year': item.year
                }
        
        print(f"TMDB mapping ready with {len(tmdb_to_local)} items")

        # Build production-company / country indexes for the `similar` block
        # of the `production_companies` / `production_countries` pseudo-roles.
        self._build_meta_indexes(all_media_items, metadata_by_path)

        # User progress is handled in localStorage (frontend)
        progress_data = {}
        
        warned_missing_os_key = False

        for n, item in enumerate(all_media_items, 1):
            self._progress('reading titles', n, len(all_media_items), item.path)
            print(f"Processing: {item.title}")
            
            # Placeholder metadata (no TMDB match yet): retry the match (searches that found
            # nothing are repeated after metadata.cache_duration), unless the user set a TMDB id
            media_dir = Path(item.path)
            state = self.store.state(media_dir)
            if state.get('fallback') and state.get('tmdb_id'):
                self.store.update_state(media_dir, fallback=None)
            if state.get('fallback') and not state.get('tmdb_id'):
                print(f"Retrying TMDB match for {item.title}...")
                retry_metadata = self._tmdb_match(item)

                if retry_metadata:
                    print(f"Found TMDB metadata for {item.title}")
                    self.metadata_manager.save_metadata(retry_metadata, item.path)
                    metadata = retry_metadata
                else:
                    metadata = metadata_by_path[item.path]
            else:
                metadata = metadata_by_path[item.path]
            
            # For series, if we still have no tmdb_id, try other methods
            if item.is_series and metadata and not getattr(metadata, 'tmdb_id', None):
                series_metadata = self._tmdb_match(item)
                if series_metadata:
                    metadata = series_metadata
                    print(f"Found series TMDB ID {series_metadata.tmdb_id} for {item.title}")

            if not metadata:
                metadata = self._tmdb_match(item)
                if not metadata:
                    print(f"Using fallback metadata for: {item.title}")
                    create = (self.metadata_manager.create_fallback_series_metadata if item.is_series
                              else self.metadata_manager.create_fallback_movie_metadata)
                    metadata = create(item.title, item.year)
                self.metadata_manager.save_metadata(metadata, item.path)
            else:
                # Another TMDB match than at the last build (better search): its images replace the old ones
                tmdb_id = getattr(metadata, 'tmdb_id', None)
                rematched = bool(tmdb_id) and state.get('match') not in (None, tmdb_id)
                # Missing images, only those TMDB has (else every build asks again)
                missing = any(getattr(metadata, f'{image}_url', None) and not self.store.picture(media_dir, f'{image}.jpg')
                              for image in ('poster', 'fanart'))
                if rematched or missing:
                    print(f"Downloading images for {item.title}...")
                    saved = self.metadata_manager.save_metadata(metadata, item.path, rematched=rematched)
                    rematched = rematched and not saved  # tried again in the next build
                if self.store.kodi:  # switched on later
                    for name in ('poster.jpg', 'fanart.jpg'):
                        if not self.store.own_pictures(media_dir, name) and (picture := self.store.picture(media_dir, name)):
                            self.store.write_picture(media_dir, name, picture.read_bytes())
                if tmdb_id and state.get('match') != tmdb_id and not rematched:
                    self.store.update_state(media_dir, match=tmdb_id)

            # Copy embedded text subtitles to .vtt only for directly playable files:
            # for transcoded (HLS) files the player reads embedded streams live.
            video_paths = [vf.path for vf in item.video_files]
            store_dir = self.store.dir(item.path)
            store_dir.mkdir(parents=True, exist_ok=True)
            embedded_languages = set()
            for vp in video_paths:
                sub_streams = self._streams(vp, 'subtitle')
                embedded_languages.update(
                    self.subtitle_manager.normalize_language_code((s.get('tags') or {}).get('language', 'und'))
                    for s in sub_streams if s.get('codec_name') in self.subtitle_manager.TEXT_SUBTITLE_CODECS
                )
                if sub_streams and self._is_direct_playable(vp):
                    self.subtitle_manager.extract_embedded_subtitles_to_media_dir(vp, store_dir, sub_streams)
            item.subtitle_files = self._subtitle_files(item.path)

            # Download missing subtitles from OpenSubtitles (movies only)
            preferred_langs = (self.config.get('metadata', {}).get('preferred_subtitle_languages') or ['de'])
            # Not in the local build: a failed search would still count as searched
            download_enabled = bool(self.config.get('metadata', {}).get('download_subtitles', True)) and not offline.active()
            if download_enabled and (not item.is_series):
                if not self.subtitle_manager.opensubtitles_api_key:
                    if not warned_missing_os_key:
                        print("OpenSubtitles download enabled, but OPENSUBTITLES_API_KEY is not set. Skipping subtitle downloads.")
                        warned_missing_os_key = True
                else:
                    try:
                        self.subtitle_manager.ensure_subtitles_for_movie(
                            media_directory=Path(item.path),
                            store_directory=store_dir,
                            video_files=[vf.path for vf in item.video_files if not vf.extra],
                            title=item.title,
                            year=item.year,
                            tmdb_id=getattr(metadata, 'tmdb_id', None) if metadata else None,
                            original_language=getattr(metadata, 'original_language', None) if metadata else None,
                            preferred_languages=preferred_langs,
                            embedded_languages=embedded_languages,
                        )
                        item.subtitle_files = self._subtitle_files(item.path)
                    except Exception:
                        pass
            for sub in store_dir.glob('*.vtt'):
                self.store.publish(item.path, sub.name)
            
            if metadata:
                self.metadata_manager.write_title_nfo(metadata, media_dir)

            # Process media item
            items.append(self.process_media_item(item, metadata, progress_data, tmdb_to_local))

        # One card per film or series, whatever folders and sources its copies are in
        self._homes = takealong.homes(self.store.settings)
        preferred = set()
        for item in items:
            state = self.store.state(item['dir'])
            takealong.mark(item, self._homes['series' if item['type'] == 'series' else 'movies'], state)
            if state.get('copy'):
                preferred.add(state['copy'])
        items = copies.merge(items, preferred)
        # By sort title; accents next to their letter ("Á bout" with the A's), case ignored
        items.sort(key=lambda x: (unicodedata.normalize('NFD', x['sort_title']).casefold(), x['release_date'] or ''))
        self._save_probe_cache({vf.path for item in all_media_items for vf in item.video_files})

        all_genres = {g for item in items for g in item.get('genres') or []}
        # Same year the cards carry, which the decade filter in core.js matches against
        all_decades = {f"{(int(item['year']) // 10) * 10}s" for item in items if str(item.get('year') or '').isdigit()}

        return {
            'media_items': items,
            'genres': sorted(all_genres),
            'years': sorted(all_decades, reverse=True),
            'tmdb_to_local': tmdb_to_local
        }
    
    def load_user_progress(self) -> Dict[str, Any]:
        """Load user progress data from localStorage (frontend-only)"""
        return {}
    
    def _subtitle_tracks(self, subtitle_files: List[str], video_stem: Optional[str] = None) -> List[Dict[str, str]]:
        """Player tracks for subtitle files; with video_stem only that video's `<stem>.*` files."""
        tracks = []
        label_counts = {}
        for sub in subtitle_files:
            name = os.path.basename(sub)
            if video_stem is not None and not name.startswith(video_stem + "."):
                continue
            m = re.search(r'\.(?P<lang>[a-zA-Z]{2,3})\.(srt|vtt|ass|ssa|sub)$', name)
            lang = self.subtitle_manager.normalize_language_code(m.group('lang').lower()) if m else 'undefined'
            label = self.subtitle_manager.create_subtitle_label(lang, False)
            # Further tracks of a language: "German 2", "German 3"
            label_counts[label] = label_counts.get(label, 0) + 1
            tracks.append({
                'path': self._file_url(sub),
                'lang': lang,
                'label': label if label_counts[label] == 1 else f"{label} {label_counts[label]}",
            })
        return tracks

    def process_media_item(self, item: MediaItem, metadata, progress_data: Dict, tmdb_to_local: Dict = None) -> Dict[str, Any]:
        """Process a media item into template data"""
        item_id = os.path.basename(item.path)
        
        # Debug: Check if tmdb_to_local is available
        # if 'flesh gordon' in item.title.lower() or 'empire strikes back' in item.title.lower():
        #     print(f"DEBUG: Processing {item.title}, tmdb_to_local has {len(tmdb_to_local) if tmdb_to_local else 0} items")
        #     if tmdb_to_local and 3687 in tmdb_to_local:
        #         print(f"DEBUG: Flesh Gordon found in tmdb_to_local: {tmdb_to_local[3687]}")
        #     else:
        #         print(f"DEBUG: Flesh Gordon NOT found in tmdb_to_local")
        
        # Get progress info
        progress = progress_data.get(item_id, {})
        watched = progress.get('watched', False)
        progress_percent = progress.get('percent', 0)
        resume_position = progress.get('position', 0)
        
        # Poster: the one chosen in the poster picker, the media folder's (user/Kodi), the store's
        poster = self.store.picture(item.path, 'poster.jpg')
        fanart = self.store.picture(item.path, 'fanart.jpg')
        if poster:
            poster_url = self._image_url(poster)
        elif getattr(metadata, 'poster_url', None):
            # Placeholder (/static/images/...) or not downloaded yet (TMDB)
            poster_url = metadata.poster_url if metadata.poster_url.startswith('/static/images/') else f"https://image.tmdb.org/t/p/w500{metadata.poster_url}"
        else:
            poster_url = "/static/images/no_poster.jpg"
        fanart_url = self._image_url(fanart) if fanart else None
        # Video player poster should work offline: only local fanart/poster
        video_poster_url = fanart_url or (poster_url if poster else None)

        crew_list = getattr(metadata, 'crew', []) if metadata else []
        crew_by_job: Dict[str, List[Dict[str, str]]] = {}
        if isinstance(crew_list, list):
            for member in crew_list:
                if not isinstance(member, dict):
                    continue
                job = member.get('job')
                name = member.get('name')
                person_id = member.get('id')
                if not job or not name:
                    continue
                crew_by_job.setdefault(job, []).append({'name': name, 'id': str(person_id) if person_id else '', 'thumb': member.get('thumb', '')})

        production_designers = crew_by_job.get('Production Design', [])

        display_year = item.year
        if not display_year and metadata is not None:
            display_year = getattr(metadata, 'year', None)
            # For series, try to extract year from premiered date
            if not display_year and hasattr(metadata, 'premiered') and metadata.premiered:
                year_match = re.search(r'(\d{4})', metadata.premiered)
                if year_match:
                    display_year = int(year_match.group(1))
        if not display_year:
            folder_match = re.search(r'\((\d{4})\)', item_id)
            if folder_match:
                try:
                    display_year = int(folder_match.group(1))
                except Exception:
                    display_year = None
        if not display_year and metadata is not None:
            premiered = getattr(metadata, 'premiered', None) or getattr(metadata, 'release_date', None) or getattr(metadata, 'first_air_date', None)
            if isinstance(premiered, str) and len(premiered) >= 4 and premiered[:4].isdigit():
                try:
                    display_year = int(premiered[:4])
                except Exception:
                    display_year = None
        
        # If still no year and it's a series, try to fetch TMDB metadata now
        if not display_year and item.is_series:
            try:
                series_metadata = self.metadata_manager.create_series_metadata(item.title, item.year)
                if series_metadata:
                    premiered = getattr(series_metadata, 'premiered', None) or getattr(series_metadata, 'release_date', None) or getattr(series_metadata, 'first_air_date', None)
                    if premiered and isinstance(premiered, str) and len(premiered) >= 4 and premiered[:4].isdigit():
                        try:
                            display_year = int(premiered[:4])
                        except Exception:
                            display_year = None
            except Exception:
                pass

        cast_list = getattr(metadata, 'cast', []) if metadata else []
        cast_names: List[str] = []
        if isinstance(cast_list, list):
            for c in cast_list:
                # Handle both CastMember objects and dictionaries
                if hasattr(c, 'name'):  # CastMember object
                    cast_names.append(c.name)
                elif isinstance(c, dict) and c.get('name'):  # Dictionary
                    cast_names.append(c.get('name'))

        genres_list = getattr(metadata, 'genres', []) if metadata else []
        if isinstance(genres_list, dict):
            genres_list = list(genres_list.keys())
        if not isinstance(genres_list, list):
            genres_list = []

        # Process directors with IDs
        directors_with_ids = crew_by_job.get('Director', [])
        processed_director = directors_with_ids[0]['name'] if directors_with_ids else ''
        
        # For search text, extract just names
        crew_names: List[str] = []
        for person_list in crew_by_job.values():
            for person in person_list:
                if isinstance(person, dict):
                    crew_names.append(person.get('name', ''))
                else:
                    crew_names.append(str(person))

        search_parts: List[str] = [
            str(item.title or ''),
            str(display_year or ''),
            str(item_id or ''),
            str(getattr(metadata, 'plot', '') if metadata else ''),
            str(getattr(metadata, 'tagline', '') if metadata else ''),
            # Both languages, whichever the cards show
            str(getattr(metadata, 'original_title', '') if metadata else ''),
            str(getattr(metadata, 'title', '') if metadata else ''),
            str(processed_director or ''),
            ", ".join([p['name'] for p in production_designers]),
        ]
        search_parts.extend(genres_list)
        search_parts.extend(cast_names)
        search_parts.extend(crew_names)

        # Production companies / countries (lists of dicts with 'name')
        def _names(coll):
            out = []
            for x in coll or []:
                if isinstance(x, dict):
                    n = x.get('name')
                    if n:
                        out.append(str(n))
                elif x:
                    out.append(str(x))
            return out

        search_parts.extend(_names(getattr(metadata, 'production_companies', []) if metadata else []))
        search_parts.extend(_names(getattr(metadata, 'production_countries', []) if metadata else []))
        search_parts.extend(_names(getattr(metadata, 'countries', []) if metadata else []))
        search_parts.extend(_names(getattr(metadata, 'studios', []) if metadata else []))
        search_parts.append(getattr(metadata, 'collection', None) or '')
        search_text = " ".join([p for p in search_parts if p]).lower()

        # A folder with several films (matched to one of them or not): the folders "Split into folders" makes
        split = None if item.is_series else list(self.crawler.split_plan(Path(item.path), item.video_files) or [])
        # Until it is split, such a folder goes by its own name, not that of the film it matched
        display_title = Path(item.path).name if split else self._title_of(metadata, item.title)
        translated = getattr(metadata, 'title', None) if metadata else None
        original = getattr(metadata, 'original_title', None) if metadata else None

        # What tmdb_id is: a series can be matched to a TMDB movie (chosen by the user)
        tmdb_kind = self.store.state(item.path).get('tmdb_kind') or ('series' if item.is_series else 'movie')
        source = sources.locate(item.path)[0]
        place = sources.place(source.path)
        processed = {
            'id': item_id,
            'dir': item.path,  # title folder on disk (any source)
            'source': source.id,
            'place': place,  # "FatBastard/…/Movies"
            'copy': sources.virtual(item.path),  # key of this copy (scripts/copies.py)
            'copy_label': self._copy_label(item, place),
            'progress_id': str(getattr(metadata, 'tmdb_id', None) or item_id),  # watch progress key
            'title': display_title,
            # The translated title below an original one (library setting)
            'title_translation': translated if self.store.show_translations and translated and translated != display_title else '',
            # The other of original and translated title (search ranks it after the shown one)
            'alt_title': next((t for t in (translated, original) if t and t != display_title), ''),
            'sort_title': self._sort_title(display_title, translated),
            # TMDB collection ("Star Wars"): search shows its films as a row
            'collection': (getattr(metadata, 'collection', None) or '').removesuffix(' Collection'),
            'year': display_year,
            'release_date': getattr(metadata, 'release_date', None) or '',
            'type': 'series' if item.is_series else 'movie',
            'is_series': item.is_series,
            'added_at': getattr(item, 'added_at', None),
            'poster_url': poster_url,
            'fanart_url': fanart_url,
            'video_poster_url': video_poster_url,
            'rating': getattr(metadata, 'rating', 0) if metadata else 0,
            'genres': genres_list,
            'description': getattr(metadata, 'plot', '') if metadata else '',
            'director': directors_with_ids[0] if directors_with_ids else {},
            'tmdb_id': getattr(metadata, 'tmdb_id', None) if metadata else None,
            'tmdb_kind': tmdb_kind,
            'split': split,
            'runtime': getattr(metadata, 'runtime', 0) if metadata else 0,
            'cast': cast_list,
            'crew': getattr(metadata, 'crew', []) if metadata else [],
            'production_designers': production_designers,
            'crew_by_job': crew_by_job,
            # Additional movie metadata
            'budget': getattr(metadata, 'budget', None) if metadata else None,
            'revenue': getattr(metadata, 'revenue', None) if metadata else None,
            'tagline': getattr(metadata, 'tagline', None) if metadata else None,
            'homepage': getattr(metadata, 'homepage', None) if metadata else None,
            'status': getattr(metadata, 'status', None) if metadata else None,
            'release_date': getattr(metadata, 'release_date', None) if metadata else None,
            'spoken_languages': getattr(metadata, 'spoken_languages', []) if metadata else [],
            'production_companies': getattr(metadata, 'production_companies', []) if metadata else [],
            'production_countries': getattr(metadata, 'production_countries', []) if metadata else [],
            'imdb_id': getattr(metadata, 'imdb_id', None) if metadata else None,
            'aspect_ratio': getattr(metadata, 'aspect_ratio', None) if metadata else None,
            'search_text': search_text,
            'people': {*cast_names, *crew_names},
            'watched': watched,
            'progress_percent': progress_percent,
            'resume_position': resume_position,
            'video_files': [
                {
                    'filename': vf.filename,
                    'path': "/" + quote(sources.virtual(vf.path), safe="/"),  # media API path
                    'size': vf.size,
                    'format': vf.format,
                    'season': vf.season,
                    'episode': vf.episode,
                    'title': vf.title,
                    'year': vf.year,
                    'is_series': vf.is_series,
                    'extra': vf.extra,
                    'file_path': vf.path,
                    'title_dir': item.path,  # a merged series has episodes from several folders
                    'quality': self._quality(vf.path),
                    'seconds': float((self._probe(vf.path).get('format') or {}).get('duration') or 0),
                    'subtitle_tracks': self._subtitle_tracks(item.subtitle_files, Path(vf.path).stem),
                    **self._extract_video_details(vf.path)
                }
                for vf in item.video_files
            ],
            'subtitle_files': [
                self._file_url(sub)
                for sub in item.subtitle_files
            ],
            'subtitle_tracks': [],
            'original_language': getattr(metadata, 'original_language', '') if metadata else ''
        }
        
        processed['subtitle_tracks'] = self._subtitle_tracks(item.subtitle_files)

        # Add subtitle languages
        processed['subtitle_languages'] = self._get_subtitle_languages(item.subtitle_files)

        
        # Add series-specific info
        if item.is_series:
            # Count local episodes (exclude extras / season 0)
            processed['episodes_local'] = sum(1 for vf in item.video_files if vf.season)
            # Official total from TMDB metadata
            tmdb_data = getattr(metadata, '_raw', None) or (metadata.__dict__ if metadata else {})
            if hasattr(metadata, 'number_of_episodes'):
                processed['episodes_total'] = metadata.number_of_episodes
            elif isinstance(tmdb_data, dict):
                processed['episodes_total'] = tmdb_data.get('number_of_episodes')
            else:
                processed['episodes_total'] = None
        
        # Add similar recommendations
        tmdb_id = getattr(metadata, 'tmdb_id', None) if metadata else None
        if tmdb_id:
            try:
                if tmdb_kind == 'series':
                    similar_items = self.metadata_manager.get_similar_series(tmdb_id)
                    # Check which similar items exist in local library
                    enhanced_similar = []
                    for sim_item in similar_items:
                        # Handle both dict and object structures
                        sim_id = sim_item.get('id') if isinstance(sim_item, dict) else getattr(sim_item, 'id', None)
                        sim_name = self._title_of(sim_item)
                        sim_first_air_date = sim_item.get('first_air_date') if isinstance(sim_item, dict) else getattr(sim_item, 'first_air_date', None)
                        
                        local_info = tmdb_to_local.get(sim_id) if tmdb_to_local and sim_id else None
                        enhanced_similar.append({
                            'id': sim_id,
                            'name': sim_name,
                            'first_air_date': sim_first_air_date,
                            'local_info': local_info
                        })
                    processed['similar_series'] = enhanced_similar
                else:
                    similar_items = self.metadata_manager.get_similar_movies(tmdb_id)
                    # Check which similar items exist in local library
                    enhanced_similar = []
                    for sim_item in similar_items:
                        # Handle both dict and object structures
                        sim_id = sim_item.get('id') if isinstance(sim_item, dict) else getattr(sim_item, 'id', None)
                        sim_title = self._title_of(sim_item)
                        sim_release_date = sim_item.get('release_date') if isinstance(sim_item, dict) else getattr(sim_item, 'release_date', None)
                        
                        local_info = tmdb_to_local.get(sim_id) if tmdb_to_local and sim_id else None
                        enhanced_similar.append({
                            'id': sim_id,
                            'title': sim_title,
                            'release_date': sim_release_date,
                            'local_info': local_info
                        })
                    processed['similar_movies'] = enhanced_similar
            except Exception as e:
                print(f"Error fetching similar recommendations for {item.title}: {e}")
                processed['similar_movies'] = []
                processed['similar_series'] = []
        else:
            processed['similar_movies'] = []
            processed['similar_series'] = []

        # Build configurable role buckets (cards / details top / similar bottom).
        # See `_get_role_settings` for the role config + user override flow.
        card_roles, details_roles, similar_roles = self._build_role_lists(
            crew_by_job, tmdb_id, tmdb_to_local, metadata=metadata, item_id=item_id
        )
        processed['card_roles'] = card_roles
        processed['details_roles'] = details_roles
        processed['similar_roles'] = similar_roles

        return processed
    
    # ----- Library in memory, pages rendered on request -------------------------

    def build_library(self, online: bool = True) -> Dict[str, Any]:
        """(Re)scan the library and keep everything the pages need in memory; pages are
        rendered from it on request (render_page). Only from what is on disk, without
        downloads (seconds, works offline); with `online`, the online part follows in the
        background (not for a source going offline or coming back: no intake)."""
        if online:
            self._online_pending = True  # also stops a running online part; it starts over after this
        with self._lock:
            with offline.no_downloads():
                media_data = self._build()
            if online and self._online_thread is None:
                self._online_thread = threading.Thread(target=self._update_online, daemon=True)
                self._online_thread.start()
            return media_data

    def clear_cache(self) -> None:
        """Delete everything in the cache folder (TMDB data, images, thumbnails, subtitles,
        chosen posters, video checks, ...). Build the library afterwards."""
        self._online_pending = True  # stops a running online part
        with self._lock:
            for path in self.metadata_manager.cache_dir.iterdir():
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
            self._probe_cache = {}

    def _update_online(self) -> None:
        """Intake, online part: the build again with downloads (new titles, missing images,
        outdated TMDB data, subtitles). Shown only if something was downloaded."""
        while True:
            with self._lock:
                if not self._online_pending:
                    self._online_thread = None
                    return
                self._online_pending = False
                downloads = self.metadata_manager.downloads
                try:
                    self._build()
                except _Superseded:
                    continue
                if self.metadata_manager.downloads > downloads and self.status_callback:
                    self.status_callback('idling', {'message': 'Library updated with new info',
                                                    'libraryUpdated': True})

    @staticmethod
    def _search_names(items: List[Dict[str, Any]]) -> List[str]:
        """Everyone in the library's cast and crew, by number of titles (one directed counts as four)"""
        titles = Counter()
        for item in items:
            titles.update(item['people'])
            titles.update({person['name']: 3 for person in item['crew_by_job'].get('Director', [])})
        return sorted(filter(None, titles), key=lambda name: (-titles[name], name))

    def _build(self) -> Dict[str, Any]:
        """One build (under self._lock): swaps in the new library."""
        self.build_message = 'Reading the media folders'
        if offline.active() and self.status_callback:
            self.status_callback('generating', {'message': 'Updating library: reading the media folders'})
        self._downloads_at_start = self.metadata_manager.downloads
        self.store.migrate_layout()
        # Re-read roles + user role overrides so edits apply without a restart
        self._role_settings_cache = None
        media_data = self.load_media_data()
        for item in media_data['media_items']:
            if item['type'] == 'series':
                self._prepare_series(item)
        # Swapped in one assignment, so requests see the old or the new library
        self.library = {
            'data': media_data,
            # Every copy's folder leads to its card
            'items': {**{(item['type'], copy['id']): item for item in media_data['media_items'] for copy in item['copies']},
                      **{(item['type'], item['id']): item for item in media_data['media_items']}},
            'search_index': json.dumps({item['id']: item['search_text'] for item in media_data['media_items']}),
            'search_names': json.dumps(self._search_names(media_data['media_items'])),
            'version': str(int(time.time())),  # cache-busting for static assets
            'pages': {},                        # rendered HTML per path
        }
        self._attach_scores(media_data['media_items'])
        self._attach_segments(media_data['media_items'])
        nfo_progress.rename(media_data['media_items'])
        self.take_over_progress()
        self.store.tidy({self.store.dir(copy['dir']).relative_to(self.store.root).as_posix(): copy['source']
                         for item in media_data['media_items'] for copy in item['copies']})
        print(f"Library ready: {len(media_data['media_items'])} items{' (local)' if offline.active() else ''}")
        if not (self._extras_thread and self._extras_thread.is_alive()):
            self._extras_thread = threading.Thread(target=self._fetch_extras, daemon=True)
            self._extras_thread.start()
        return media_data

    @property
    def updating(self) -> bool:
        return self.library is None or self._lock.locked() or self._online_thread is not None

    def take_over_progress(self) -> int:
        """Watched titles and resume positions from Kodi's and Jellyfin's NFO files."""
        if not self.library:
            return 0
        return nfo_progress.take_over(self.library['data']['media_items'], self.metadata_manager.title_nfos)

    def write_progress(self) -> None:
        """The first user's watch progress into the NFO files (Kodi files on)."""
        if self.library and self.store.kodi:
            nfo_progress.write_back(self.library['data']['media_items'], self.metadata_manager.title_nfos, self.library['version'])

    def changed_outside(self, folders) -> bool:
        """Did a picture or the match of one of these title folders change since the library was built?"""
        folders = {str(folder) for folder in folders}
        for item in self.library['data']['media_items']:
            for copy in item['copies']:
                if copy['dir'] not in folders:
                    continue
                poster, fanart = (self.store.picture(copy['dir'], name) for name in ('poster.jpg', 'fanart.jpg'))
                if (poster and self._image_url(poster) != copy['poster_url'] or fanart and self._image_url(fanart) != copy['fanart_url']
                        or self.metadata_manager.newer_nfo_id(copy['dir'], copy['tmdb_id'])):
                    return True
        return False

    def _fetch_extras(self) -> None:
        self._fetch_scores()
        self._fetch_segments()

    # Highest score of MDBList's sources; 100 for all others
    SCORE_SCALES = {'imdb': 10, 'metacriticuser': 10, 'letterboxd': 10, 'myanimelist': 10, 'rogerebert': 4}
    # Shown one by one; the others only count for the rating
    SHOWN_SCORES = [('tomatoes', 'Rotten Tomatoes critics'), ('popcorn', 'Rotten Tomatoes audience'), ('imdb', 'IMDb')]
    MIN_SCORES = 3  # for a rating: a single vote on one site says nothing
    FIVE_STARS = 90  # percent; rounding alone would ask for 95, which hardly any title reaches

    def _attach_scores(self, items: List[Dict]) -> None:
        """'stars': average of all stored scores in half stars, 5 from FIVE_STARS on (None with too few);
        'scores', one by one for the title page: [{name, percent, text}]."""
        for item in items:
            stored = self.metadata_manager.scores(item['tmdb_kind'], item['tmdb_id']) if item.get('tmdb_id') else {}
            percents = [value * 100 / self.SCORE_SCALES.get(source, 100) for source, value in stored.items()]
            item['stars'] = None
            if len(percents) >= self.MIN_SCORES:
                percent = sum(percents) / len(percents)
                item['stars'] = 5 if percent >= self.FIVE_STARS else int(percent / 10 + .5) / 2
            values = [(name, stored.get(source), self.SCORE_SCALES.get(source, 100)) for source, name in self.SHOWN_SCORES]
            item['scores'] = [{'name': name, 'percent': value * 100 / top, 'text': f'{value:.0f}%' if top == 100 else f'{value:.1f}/{top}'}
                              for name, value, top in [*values, ('TMDB', item['rating'], 10)] if value]

    def _fetch_scores(self) -> None:
        """Intake, online part: download missing and outdated scores (needs an MDBList key),
        then show them on the pages."""
        manager = self.metadata_manager
        if not api_keys.get('mdblist_api_key'):
            return
        stale = {'movie': set(), 'series': set()}
        for item in self.library['data']['media_items']:
            if item.get('tmdb_id') and manager.scores_stale(item['tmdb_kind'], item['tmdb_id']):
                stale[item['tmdb_kind']].add(item['tmdb_id'])
        if not any(stale.values()):
            return
        if not all([manager.fetch_scores(kind, list(ids)) for kind, ids in stale.items()]):
            print("MDBList not reachable, key wrong or limit reached; the rest follows with the next update")
        library = self.library  # may be a newer build by now
        self._attach_scores(library['data']['media_items'])
        library['pages'].clear()

    @staticmethod
    def _segment_targets(items: List[Dict]):
        """(cache key, TheIntroDB query, dict that shows the times) for each movie with
        one main file and each episode outside season 0."""
        for item in items:
            tmdb_id = item.get('tmdb_id')
            if not tmdb_id or item['tmdb_kind'] != item['type']:
                continue
            if item['type'] == 'movie':
                if sum(1 for vf in item['video_files'] if not vf.get('extra')) == 1:
                    yield f"movie_{tmdb_id}", {'tmdb_id': tmdb_id}, item
                continue
            for vf in item['video_files']:
                if vf.get('season') and vf.get('episode') is not None:
                    query = {'tmdb_id': tmdb_id, 'season': vf['season'], 'episode': vf['episode']}
                    yield f"tv_{tmdb_id}_{vf['season']}_{vf['episode']}", query, vf

    def _attach_segments(self, items: List[Dict]) -> None:
        """Intro/credits times from the TheIntroDB cache, as 'segments'."""
        for key, _, target in self._segment_targets(items):
            target['segments'] = self.metadata_manager.player_segments(key)

    def _fetch_segments(self) -> None:
        """Intake, online part: download missing and outdated TheIntroDB times for the
        whole library, then show them on its pages. Stops at the first failure (offline)."""
        manager = self.metadata_manager
        fetched = 0
        for key, query, _ in self._segment_targets(self.library['data']['media_items']):
            if not manager.segments_stale(key):
                continue
            if not manager.fetch_segments(key, query):
                print("TheIntroDB not reachable or limit reached; the rest follows with the next update")
                break
            fetched += 1
            time.sleep(manager.INTRODB_INTERVAL)
        if fetched:
            library = self.library  # may be a newer build by now
            self._attach_segments(library['data']['media_items'])
            library['pages'].clear()
            print(f"TheIntroDB: {fetched} titles/episodes updated")

    def _prepare_series(self, item: Dict):
        """Group a series' episodes by season with TMDB episode data and images."""
        episodes_by_season = {}
        for video_file in item.get('video_files', []):
            episodes_by_season.setdefault(video_file.get('season', 1), []).append(video_file)
        for episodes in episodes_by_season.values():
            episodes.sort(key=lambda x: x.get('episode', 0))
        # Seasons ascending, 0 (Extras) last
        episodes_by_season = dict(sorted(episodes_by_season.items(), key=lambda x: (x[0] == 0, x[0])))

        is_movie = item['tmdb_kind'] == 'movie'  # no episodes on TMDB
        series_tmdb_id = None if is_movie else item.get('tmdb_id')
        series_metadata = None
        if not is_movie and not (series_tmdb_id and item.get('cast') and item.get('crew') and item.get('year')):
            series_metadata = self.metadata_manager.create_series_metadata(item['title'], item.get('year'))
        if series_metadata:
            series_tmdb_id = series_tmdb_id or series_metadata.tmdb_id
            if not item.get('cast'):
                item['cast'] = series_metadata.cast or []
            if not item.get('crew'):
                item['crew'] = series_metadata.crew or []
            if not item.get('year') and (series_metadata.premiered or '')[:4].isdigit():
                item['year'] = int(series_metadata.premiered[:4])

        # Another TMDB match was chosen: also into the episode NFOs of other programs
        chosen = self.store.kodi and self.store.state(item['dir']).get('new_episode_nfos', False)
        if chosen and not offline.active():
            self.store.update_state(item['dir'], new_episode_nfos=None)
        for season, episodes in episodes_by_season.items():
            for episode in episodes:
                if season == 0:
                    # Extras: local files don't map to TMDB specials; use the cleaned filename
                    episode['title'] = self._extra_title(episode)
                elif series_tmdb_id:
                    episode_data = self.metadata_manager.get_episode_details_tmdb(series_tmdb_id, season, episode.get('episode', 1))
                    if episode_data:
                        meta = self.metadata_manager._parse_tmdb_episode(episode_data)
                        if self.store.kodi:
                            nfo = Path(episode['file_path']).with_suffix('.nfo')
                            self.metadata_manager.write_nfo(nfo, self.metadata_manager.generate_episode_nfo(meta), everyones=chosen)
                        episode.update({
                            'title': meta.title,
                            'plot': meta.plot,
                            'rating': meta.rating,
                            'air_date': meta.air_date,
                            'still_url': meta.still_url,
                            'tmdb_id': meta.tmdb_id,
                        })
                episode['thumb_url'] = self._episode_thumb_url(episode)
        item['episodes_by_season'] = episodes_by_season

    @staticmethod
    def _extra_title(video_file: Dict) -> str:
        return re.sub(r'[._]+', ' ', Path(video_file.get('filename', '')).stem).strip()

    def _episode_thumb_url(self, episode: Dict) -> Optional[str]:
        """URL of the episode image: `<video>-thumb.*` (Kodi naming) from the video's
        folder or the store, else the TMDB still downloaded into the store.
        None when there is none."""
        video = Path(episode['file_path'])
        names = [f"{video.stem}-thumb{ext}" for ext in ('.jpg', '.jpeg', '.png', '.webp')]
        thumb = next(filter(None, (self.store.find(video.parent, n) for n in names)), None)
        if thumb is None:
            if not episode.get('still_url'):
                return None
            thumb = self.store.path(video.parent, names[0])
            if not self.metadata_manager.download_image(episode['still_url'], thumb):
                return None
            self.store.publish(video.parent, names[0])
        return self._image_url(thumb)

    def _tmdb_match(self, item: MediaItem, force_refresh: bool = False):
        """TMDB metadata for the first of the item's search titles (folder name, then file name) that matches."""
        create = self.metadata_manager.create_series_metadata if item.is_series else self.metadata_manager.create_movie_metadata
        for title, year in item.search_titles:
            print(f"  trying TMDB search: '{title}' ({year})")
            try:
                metadata = create(title, year, force_refresh=force_refresh)
            except Exception as e:
                print(f"  TMDB search error: {e}")
                continue
            if metadata:
                return metadata
        return None

    def render_page(self, path: str, can_open: bool, can_manage: bool) -> Optional[str]:
        """HTML for a decoded URL path (/index.html, /media/series/<id>/s01e02.html, ...);
        None if there is no such page. A placeholder while the first build runs. can_open: the browser
        is where files open; can_manage: it may choose and split folders (scripts/access.py)."""
        library = self.library
        if library is None:
            return LOADING_PAGE
        key = (path, can_open, can_manage)
        html = library['pages'].get(key)
        if html is None:
            html = self._render(library, path, {'version': library['version'], 'can_open': can_open, 'can_manage': can_manage})
            if html is not None:
                library['pages'][key] = html
        return html

    def art(self) -> List[Dict[str, Any]]:
        """The titles' fanart (the player's poster image), as slides for the screensaver."""
        items = self.library['data']['media_items'] if self.library else []
        return [{
            'url': item['fanart_url'],
            'title': item['title'],
            'year': item['year'],
            'pageUrl': f"/media/{'series' if item['is_series'] else 'movies'}/{quote(item['id'])}/index.html",
            'cinematographer': next((p['name'] for p in item['crew_by_job'].get('Director of Photography', [])), ''),
        } for item in items if item['fanart_url']]

    def _render(self, library: Dict, path: str, common: Dict) -> Optional[str]:
        """`common`: what every template gets"""
        if path in ('/', '/index.html', '/movies.html', '/series.html'):
            return self._index_page_html(library['data'], path, common)
        if path == '/settings.html':
            return self.jinja_env.get_template('settings.html').render(title='Settings', **common, app_version=updater.version(),
                                                                          internal_root=sources.INTERNAL_ROOT.replace(str(Path.home()), '~'))

        parts = path.strip('/').split('/')
        if len(parts) not in (3, 4) or parts[0] != 'media' or parts[1] not in ('movies', 'series'):
            return None
        item = library['items'].get(('movie' if parts[1] == 'movies' else 'series', parts[2]))
        page = parts[3] if len(parts) == 4 else 'index.html'
        if item is None:
            return None
        if page == 'index.html':
            if item['type'] == 'movie':
                return self._movie_page_html(item, common)
            return self._series_index_html(item, common)
        if item['type'] == 'movie':
            m = re.fullmatch(r'x(\d+)\.html', page)
            return self._movie_page_html(item, common, int(m.group(1))) if m else None
        m = re.fullmatch(r's(\d+)e(\d+)\.html', page)
        if not m:
            return None
        season, number = int(m.group(1)), int(m.group(2))
        episodes = item['episodes_by_season'].get(season, [])
        episode = next((ep for ep in episodes if ep.get('episode') == number), None)
        if episode is None:
            return None
        return self._episode_page_html(item, season, episode, common)

    def _index_page_html(self, media_data: Dict[str, Any], path: str, common: Dict) -> str:
        """Library overview: all items, or only movies / series."""
        items = media_data['media_items']
        page_type = {'/movies.html': 'movie', '/series.html': 'series'}.get(path, '')
        context = {}
        if page_type:
            items = [item for item in items if item['type'] == page_type]
            context = {'page_type': 'movies' if page_type == 'movie' else 'series'}
        else:
            context = {
                'recent_items': sorted(items, key=lambda x: x.get('added_at') or '', reverse=True)[:5],
                'continue_watching': [i for i in items if i['progress_percent'] > 0 and not i['watched']][:5],
            }
        return self.jinja_env.get_template('index.html').render(
            media_items=items,
            no_tmdb_key=not api_keys.get('tmdb_api_key'),
            genres=media_data['genres'],
            years=media_data['years'],
            filters={'type': page_type, 'genre': '', 'year': ''},
            # Sources with copies of titles on this page, by their drive, for the source filter
            media_sources=[{'id': s.id, 'name': sources.place(s.path)} for s in sources.all_sources()
                           if any(c['source'] == s.id for i in items for c in i['copies'])],
            query='',
            # Where titles can be put, while there are none
            empty_sources=[] if items else [{'id': s.id, 'kind': s.kind, 'path': s.real, 'available': sources.is_available(s)}
                                            for s in sources.existing_sources() if context.get('page_type', s.kinds[0]) in s.kinds],
            page_title={'movie': 'Movies', 'series': 'TV Series'}.get(page_type, 'Media Library'),
            **common,
            **context,
        )

    def _movie_page_html(self, item: Dict, common: Dict, extra: Optional[int] = None) -> Optional[str]:
        """The movie's page; with `extra` (from 1) the page of one of its extras, None if there is none."""
        extras = [{**vf, 'number': n, 'title': self._extra_title(vf), 'thumb_url': self._episode_thumb_url(vf)}
                  for n, vf in enumerate((vf for vf in item['video_files'] if vf.get('extra')), 1)]
        if extra is not None and not 1 <= extra <= len(extras):
            return None
        return self.jinja_env.get_template('movie.html').render(
            extras=extras,
            current_extra=extras[extra - 1] if extra else None,
            player_files=[extras[extra - 1]] if extra else [vf for vf in item['video_files'] if not vf.get('extra')],
            segments=None if extra else item.get('segments'),
            media_id=item['id'],
            title=item['title'],
            title_translation=item.get('title_translation'),
            progress_id=item['progress_id'],
            edition=item.get('edition'),
            copies=item['choices'],
            folders=item['copies'],
            copy=item['copy'],
            year=item['year'],
            type=item['type'],
            is_series=item.get('is_series', False),
            poster_url=item['poster_url'],
            video_poster_url=item.get('video_poster_url'),
            stars=item['stars'],
            scores=item['scores'],
            genres=item['genres'],
            description=item['description'],
            director=item['director'],
            tmdb_id=item.get('tmdb_id'),
            tmdb_kind=item['tmdb_kind'],
            split=item.get('split'),
            split_dir=item['dir'],
            take_along=self._take_along(item),
            runtime=item['runtime'],
            cast=item['cast'],
            crew=item.get('crew', []),
            production_designers=item.get('production_designers', ''),
            crew_by_job=item.get('crew_by_job', {}),
            card_roles=item.get('card_roles', []),
            details_roles=item.get('details_roles', []),
            similar_roles=item.get('similar_roles', []),
            watched=item['watched'],
            progress_percent=item['progress_percent'],
            resume_position=item['resume_position'],
            video_files=item['video_files'],
            subtitle_files=item['subtitle_files'],
            subtitle_tracks=item.get('subtitle_tracks', []),
            original_language=item.get('original_language', ''),
            preferred_subtitle_languages=self._preferred_subtitle_languages(),
            fanart_url=item.get('fanart_url'),
            similar_movies=item.get('similar_movies', []),
            similar_series=item.get('similar_series', []),
            budget=item.get('budget'),
            revenue=item.get('revenue'),
            tagline=item.get('tagline'),
            homepage=item.get('homepage'),
            status=item.get('status'),
            release_date=item.get('release_date'),
            spoken_languages=item.get('spoken_languages', []),
            production_companies=item.get('production_companies', []),
            production_countries=item.get('production_countries', []),
            **common,
        )

    def _series_index_html(self, item: Dict, common: Dict) -> str:
        return self.jinja_env.get_template('series.html').render(
            media_id=item['id'],
            title=item['title'],
            title_translation=item.get('title_translation'),
            progress_id=item['progress_id'],
            edition=item.get('edition'),
            copies=item['choices'],
            folders=item['copies'],
            copy=item['copy'],
            year=item['year'],
            type=item['type'],
            poster_url=item['poster_url'],
            video_poster_url=item.get('video_poster_url'),
            stars=item['stars'],
            scores=item['scores'],
            genres=item['genres'],
            description=item['description'],
            director=item['director'],
            tmdb_id=item.get('tmdb_id'),
            tmdb_kind=item['tmdb_kind'],
            runtime=item['runtime'],
            cast=item['cast'],
            crew=item.get('crew', []),
            production_designers=item.get('production_designers', ''),
            crew_by_job=item.get('crew_by_job', {}),
            watched=item['watched'],
            progress_percent=item['progress_percent'],
            resume_position=item['resume_position'],
            video_files=item['video_files'],
            subtitle_files=item['subtitle_files'],
            subtitle_tracks=item.get('subtitle_tracks', []),
            original_language=item.get('original_language', ''),
            preferred_subtitle_languages=self._preferred_subtitle_languages(),
            fanart_url=item.get('fanart_url'),
            episodes_local=item.get('episodes_local', 0),
            episodes_total=item.get('episodes_total'),
            episodes_by_season=item['episodes_by_season'],
            is_series=True,
            is_series_index=True,
            take_along=self._take_along(item),
            similar_movies=item.get('similar_movies', []),
            similar_series=item.get('similar_series', []),
            card_roles=item.get('card_roles', []),
            details_roles=item.get('details_roles', []),
            similar_roles=item.get('similar_roles', []),
            **common,
        )

    @staticmethod
    def _neighbor_episode(item: Dict, season: int, number: int, step: int) -> Optional[Dict[str, str]]:
        """Page link of the next (step 1) or previous (-1) episode you have, across seasons:
        {href, code, title, skips: episodes in between are missing}. None if there is none."""
        # Season 0 holds the extras: on their own, without missing numbers
        episodes = {(s, ep.get('episode', 1)): ep for s, eps in item['episodes_by_season'].items()
                    if bool(s) == bool(season) for ep in eps}
        order = sorted(episodes)
        index = order.index((season, number)) + step
        if not 0 <= index < len(order):
            return None
        target_season, target = order[index]
        (s1, e1), (s2, e2) = sorted([(season, number), order[index]])
        return {'href': f's{target_season:02d}e{target:02d}.html',
                'code': f'E{target:02d}' if target_season == season else f'S{target_season:02d}E{target:02d}',
                'title': episodes[order[index]].get('title') or f'Episode {target}',
                'skips': season > 0 and (e2 - e1 > 1 if s1 == s2 else s2 - s1 > 1 or e2 > 1)}

    def _episode_page_html(self, item: Dict, season: int, episode: Dict, common: Dict) -> str:
        next_episode = self._neighbor_episode(item, season, episode.get('episode', 1), 1)
        # The player's file entry, from the episode (which carries its video details)
        episode_video_files = [{
            'filename': episode.get('filename'),
            'path': episode.get('path'),
            'file_path': episode.get('file_path'),
            'format': episode.get('format', 'mkv'),
            'season': episode.get('season'),
            'episode': episode.get('episode'),
            'title': episode.get('title'),
            'size': episode.get('size'),
            'resolution': episode.get('resolution'),
            'frame_rate': episode.get('video_bitrate'),  # Use video_bitrate as frame_rate equivalent
            'width': episode.get('width'),
            'height': episode.get('height'),
            'places': episode.get('places'),
        }]
        return self.jinja_env.get_template('series.html').render(
            media_id=item['id'],
            title=item['title'],
            title_translation=item.get('title_translation'),
            progress_id=item['progress_id'],
            edition=item.get('edition'),
            copies=item['choices'],
            folders=item['copies'],
            copy=item['copy'],
            year=item['year'],
            type=item['type'],
            is_series=item.get('is_series', False),
            poster_url=item['poster_url'],
            stars=item['stars'],
            scores=item['scores'],
            genres=item['genres'],
            description=item['description'],
            director=item['director'],
            tmdb_id=item.get('tmdb_id'),
            tmdb_kind=item['tmdb_kind'],
            runtime=item['runtime'],
            cast=item['cast'],
            crew=item.get('crew', []),
            spoken_languages=item.get('spoken_languages', []),
            production_companies=item.get('production_companies', []),
            production_countries=item.get('production_countries', []),
            imdb_id=item.get('imdb_id'),
            preferred_subtitle_languages=self._preferred_subtitle_languages(),
            fanart_url=item.get('fanart_url'),
            current_season=season,
            current_episode=episode.get('episode', 1),
            current_episode_title=episode.get('title'),
            current_episode_description=episode.get('plot'),
            prev_episode=self._neighbor_episode(item, season, episode.get('episode', 1), -1),
            next_episode=next_episode,
            # Player: intro/credits times and the next episode
            segments={**episode['segments'],
                      'next': next_episode,
                      'firstOfSeason': episode is item['episodes_by_season'][season][0]} if episode.get('segments') else None,
            video_poster_url=episode.get('thumb_url') or item.get('video_poster_url'),
            is_episode_page=True,
            similar_movies=item.get('similar_movies', []),
            similar_series=item.get('similar_series', []),
            card_roles=item.get('card_roles', []),
            details_roles=item.get('details_roles', []),
            similar_roles=item.get('similar_roles', []),
            video_files=episode_video_files,
            subtitle_files=item.get('subtitle_files', []),
            subtitle_tracks=episode.get('subtitle_tracks', []),
            original_language=item.get('original_language', ''),
            **common,
        )

    def _take_along(self, item: Dict) -> Dict:
        """Take along on a title page (scripts/takealong.py): {drive: it copies to,
        away: movie not on that drive (bool) or its series episodes not on it ["S01E02"], seasons:
        those by season, size: GB to copy, removable: drive of its copy that can go (another one stays) or ''}"""
        series = item['type'] == 'series'
        away = item['away_episodes'] if series else not item['taken_along']
        files = item['video_files'] if away is True else []
        seasons = {}
        for vf in item['video_files'] if series else []:
            code = vf.get('season') and f"S{vf['season']:02d}E{vf['episode']:02d}"
            if code in away:
                files.append(vf)
                seasons.setdefault(vf['season'], []).append(code)
        removable = next((c['place'].split('/')[0] for c in item['copies'] if c['removable_copy']), '') if item['removable'] else ''
        return {'drive': self._homes['series' if series else 'movies']['drive'],
                'away': away, 'seasons': seasons, 'size': round(sum(vf['size'] or 0 for vf in files) / 1e9, 1),
                'removable': removable}

    def _preferred_subtitle_languages(self) -> List[str]:
        return self.config.get('metadata', {}).get('preferred_subtitle_languages') or ['de']


# Served until the first library build finishes (server start)
class _Superseded(Exception):
    """The online part of a build stops: a new build is waiting."""


LOADING_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Nerdflix</title><style>
body{background:#0b0b0d;display:flex;flex-direction:column;gap:28px;align-items:center;justify-content:center;height:100vh;margin:0;overflow:hidden}
.status{color:#8d8b85;font:15px system-ui,sans-serif;min-height:1.2em;margin:0 24px;text-align:center;overflow-wrap:anywhere}
.logo{width:240px;height:53px;background:#f2b544;-webkit-mask:url('/static/images/logo.png') no-repeat center/contain;
mask:url('/static/images/logo.png') no-repeat center/contain;animation:pulse 1.2s ease-in-out infinite alternate}
.logo.done{animation:out .5s ease-in forwards}
@keyframes pulse{from{opacity:.3;transform:scale(1)}to{opacity:1;transform:scale(1.08)}}
@keyframes out{from{opacity:1;transform:scale(1.08)}to{opacity:0;transform:scale(4)}}
</style></head><body><div class="logo" aria-label="Loading library"></div><p class="status"></p><script>
// Shows what the first library build does; reloads when it is done
const logo = document.querySelector('.logo');
const status = document.querySelector('.status');
(async function poll() {
    try {
        const build = await (await fetch('/api/build-status', {cache: 'no-store'})).json();
        if (build.ready) {
            status.textContent = '';
            logo.addEventListener('animationend', () => location.reload());
            logo.classList.add('done');
            return;
        }
        status.textContent = build.message;
    } catch (e) { /* server restarting */ }
    setTimeout(poll, 1000);
})();
</script></body></html>"""

if __name__ == "__main__":
    HTMLGenerator().build_library()
