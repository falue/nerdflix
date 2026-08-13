#!/usr/bin/env python3
"""
Static HTML Generator
Generates HTML pages from media data using Jinja2 templates
"""

import os
import re
import json
import subprocess
import time
import yaml
import logging
import shutil
from pathlib import Path
from typing import Dict, Any, List, Optional, Union
from datetime import datetime
from dataclasses import asdict
from urllib.parse import quote
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

# Set up logging
# logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Import media components
from scripts.crawler import MediaCrawler, MediaItem, VideoFile
from scripts.metadata import MetadataManager, CastMember
from scripts.subtitles import SubtitleManager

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


class CastMemberEncoder(json.JSONEncoder):
    """Custom JSON encoder for CastMember objects"""
    def default(self, obj):
        if isinstance(obj, CastMember):
            return asdict(obj)
        return super().default(obj)

class HTMLGenerator:
    """Generates static HTML pages for the media library"""
    
    def __init__(self, config_path: str = "config.yaml", output_root: str = "."):
        self.config_path = config_path
        self.output_root = Path(output_root)
        self.static_dir = Path("static")
        self.template_dir = Path("templates")
        self.templates_dir = Path('templates')
        self.static_dir = Path('static')
        
        # Status callback for WebSocket updates
        self.status_callback = None
        
        # Initialize components
        self.metadata_manager = MetadataManager("config.yaml")
        self.crawler = MediaCrawler("config.yaml")
        self.subtitle_manager = SubtitleManager("config.yaml")

        try:
            with open(self.config_path, 'r') as f:
                self.config = yaml.safe_load(f) or {}
        except Exception:
            self.config = {}

        print(f"HTML Generator initialized with output root: {self.output_root}")
        
        # Setup Jinja2 environment
        self.jinja_env = Environment(
            loader=FileSystemLoader(self.templates_dir),
            autoescape=select_autoescape(['html', 'xml'])
        )
        
        # Add custom filters
        self.jinja_env.filters['format_time'] = self.format_time_filter
        self.jinja_env.filters['format_runtime'] = self.format_runtime_filter
        self.jinja_env.filters['urlencode'] = lambda s: quote(str(s))
        self.jinja_env.filters['tojson'] = lambda obj: Markup(json.dumps(obj))
        self.jinja_env.filters['display_title'] = self.display_title_filter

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

    def set_status_callback(self, callback):
        """Set callback function for status updates"""
        self.status_callback = callback

    # ----- Role configuration ---------------------------------------------------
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
        user_root = (self.config.get('server') or {}).get('user_root') or './user'
        settings_path = Path(user_root) / 'role_settings.json'
        user_settings = {}
        try:
            if settings_path.exists():
                user_settings = json.loads(settings_path.read_text(encoding='utf-8')) or {}
        except Exception as e:
            print(f"Warning: failed to read {settings_path}: {e}")
            user_settings = {}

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
                                'title': m.get('title'),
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
                        'title': m.get('title'),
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

    def _build_meta_indexes(self, all_media_items):
        """Build production-company / country -> [local item entries] indexes.

        Used by `_build_role_lists` to populate the `similar` block for the
        `production_companies` / `production_countries` pseudo-roles with
        other library items sharing the same company/country.
        """
        company_to_items = {}
        country_to_items = {}
        for it in all_media_items:
            md = self.metadata_manager.load_metadata(it.path)
            if not md:
                continue
            it_id = os.path.basename(it.path)
            it_tmdb_id = getattr(md, 'tmdb_id', None)
            release_date = getattr(md, 'release_date', None) or (str(it.year) if it.year else '')
            entry = {
                'id': it_tmdb_id,
                'title': getattr(md, 'title', None) or it.title,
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

    def emit_status(self, status, details=None):
        """Emit status update via callback if available"""
        if self.status_callback:
            if details:
                # If details provided, create message with status and details
                message = {'status': status, 'message': details.get('message', status) if isinstance(details, dict) else details}
            else:
                # No details, just use status as message
                message = {'status': status, 'message': status}
                
            print(f'📡 Generator emitting status: {message}')
            self.status_callback('generating', message)

    def get_version(self) -> str:
        """Generate a version string for cache busting"""
        # Use current timestamp for simple versioning
        return str(int(time.time()))

    def _refresh_subtitle_files(self, item: MediaItem) -> None:
        try:
            media_dir = Path(item.path)
            subtitle_exts = set((self.config.get('subtitle_formats') or []))
            if not subtitle_exts:
                subtitle_exts = {'srt', 'vtt', 'ass', 'ssa', 'sub'}
            files = []
            for p in media_dir.iterdir():
                if not p.is_file():
                    continue
                ext = p.suffix.lower().lstrip('.')
                if ext in subtitle_exts:
                    files.append(str(p))
            item.subtitle_files = sorted(files)
        except Exception:
            return
    
    def _extract_aspect_ratio(self, video_path: str) -> Optional[str]:
        """Extract aspect ratio from video file using ffprobe"""
        try:
            # Use ffprobe to get video stream information
            cmd = [
                'ffprobe', '-v', 'quiet', '-print_format', 'json', 
                '-show_streams', '-select_streams', 'v', video_path
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            
            if result.returncode == 0:
                data = json.loads(result.stdout)
                for stream in data.get('streams', []):
                    # Look for display aspect ratio or calculate from width/height
                    if 'display_aspect_ratio' in stream:
                        return stream['display_aspect_ratio']
                    elif 'width' in stream and 'height' in stream:
                        width = stream['width']
                        height = stream['height']
                        # Calculate aspect ratio and simplify
                        from math import gcd
                        g = gcd(width, height)
                        simplified_width = width // g
                        simplified_height = height // g
                        return f"{simplified_width}:{simplified_height}"
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError):
            pass
        return None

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

    def _extract_audio_tracks(self, video_path: str) -> List[Dict[str, Any]]:
        """Extract per-audio-track metadata using ffprobe"""
        tracks: List[Dict[str, Any]] = []

        try:
            cmd_audio = [
                'ffprobe', '-v', 'quiet', '-print_format', 'json',
                '-show_streams', '-select_streams', 'a', video_path
            ]
            result_audio = subprocess.run(cmd_audio, capture_output=True, text=True, timeout=10)

            if result_audio.returncode != 0:
                return tracks

            data = json.loads(result_audio.stdout)
            audio_streams = data.get('streams', [])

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
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError):
            pass

        return tracks
    
    def _extract_video_details(self, video_path: str) -> Dict[str, Any]:
        """Extract comprehensive video details using ffprobe"""
        details = {}
        try:
            # Get video stream information
            cmd = [
                'ffprobe', '-v', 'quiet', '-print_format', 'json', 
                '-show_streams', '-select_streams', 'v', video_path
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            
            if result.returncode == 0:
                data = json.loads(result.stdout)
                for stream in data.get('streams', []):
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
            audio_tracks = self._extract_audio_tracks(video_path)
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
            
            # Get general format information
            cmd_format = [
                'ffprobe', '-v', 'quiet', '-print_format', 'json', 
                '-show_format', video_path
            ]
            result_format = subprocess.run(cmd_format, capture_output=True, text=True, timeout=10)
            
            if result_format.returncode == 0:
                data = json.loads(result_format.stdout)
                format_info = data.get('format', {})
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
                        
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError):
            pass
        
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
    
    def _get_tmdb_cache_path(self) -> Path:
        """Get the path for the TMDB cache file"""
        return self.output_root / '.tmdb_cache.json'
    
    def _get_cache_version(self) -> str:
        """Get current cache version to invalidate when functionality changes"""
        return "v2.0"  # Increment when similar items functionality changes
    
    def _load_tmdb_cache(self) -> Dict[str, Any]:
        """Load TMDB mapping from cache if available and not too old"""
        cache_path = self._get_tmdb_cache_path()
        if cache_path.exists():
            try:
                with open(cache_path, 'r', encoding='utf-8') as f:
                    cache_data = json.load(f)
                
                # Check cache version first
                cache_version = cache_data.get('version', '')
                current_version = self._get_cache_version()
                if cache_version != current_version:
                    print(f"Cache version mismatch (cache: {cache_version}, current: {current_version}), rebuilding...")
                    return {}
                
                # Check if cache is less than 1 hour old (3600 seconds)
                cache_time = cache_data.get('timestamp', 0)
                current_time = time.time()
                if current_time - cache_time < 3600:  # 1 hour cache
                    tmdb_mapping = cache_data.get('tmdb_to_local', {})
                    print(f"Using cached TMDB mapping ({len(tmdb_mapping)} items, version {current_version})")
                    return tmdb_mapping
            except Exception as e:
                print(f"Error loading TMDB cache: {e}")
        
        return {}
    
    def _save_tmdb_cache(self, tmdb_to_local: Dict[str, Any]):
        """Save TMDB mapping to cache"""
        cache_path = self._get_tmdb_cache_path()
        try:
            cache_data = {
                'version': self._get_cache_version(),
                'timestamp': time.time(),
                'tmdb_to_local': tmdb_to_local
            }
            with open(cache_path, 'w', encoding='utf-8') as f:
                json.dump(cache_data, f, indent=2)
            print(f"Saved TMDB cache with {len(tmdb_to_local)} items (version {self._get_cache_version()})")
        except Exception as e:
            print(f"Error saving TMDB cache: {e}")

    def copy_static_files(self):
        """Copy static files to output directory"""
        static_output = self.output_root / 'static'
        
        # Create static directory if it doesn't exist
        if not static_output.exists():
            print(f"Creating static directory: {static_output}")
            static_output.mkdir(parents=True, exist_ok=True)
        
        # Create subdirectories if they don't exist
        (static_output / 'css').mkdir(exist_ok=True)
        (static_output / 'js').mkdir(exist_ok=True)
        (static_output / 'images').mkdir(exist_ok=True)
        
        # Copy files only if they don't exist or are newer
        if self.static_dir.exists():
            for item in self.static_dir.rglob('*'):
                if item.is_file():
                    rel_path = item.relative_to(self.static_dir)
                    dest_path = static_output / rel_path
                    
                    # Copy if destination doesn't exist or source is newer
                    if not dest_path.exists() or item.stat().st_mtime > dest_path.stat().st_mtime:
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, dest_path)
                        print(f"Copied static file: {rel_path}")
        else:
            print(f"Warning: Static directory {self.static_dir} does not exist")
        
        print(f"Static files ready in {static_output}")
    
    def load_media_data(self, specific_folder: Optional[str] = None) -> Dict[str, Any]:
        """Load and process all media data"""
        print("Loading media data...")
        
        # Get media items
        all_media_items = self.crawler.get_media_library()
        
        # Filter to specific folder if provided
        if specific_folder:
            print(f"Filtering to specific folder: {specific_folder}")
            media_items = [item for item in all_media_items if specific_folder.lower() in str(item.path).lower()]
        else:
            media_items = all_media_items
        
        all_genres = set()
        all_decades = set()
        processed_items = []
        
        # Create TMDB ID to local media mapping for similar items lookup
        # IMPORTANT: Build mapping from ALL media items, not just filtered ones
        tmdb_to_local = {}
        
        # Try to load from cache first
        tmdb_to_local = self._load_tmdb_cache()
        
        # Always rebuild cache to ensure completeness for similar items
        print("Building complete TMDB mapping for similar items...")
        tmdb_to_local = {}
        # First pass: build the complete TMDB mapping from all library items
        for item in all_media_items:
            # Load metadata for this item to get TMDB ID
            metadata = self.metadata_manager.load_metadata(item.path)
            
            # For series, create metadata if needed to get TMDB ID
            if item.is_series and not metadata:
                metadata = self.metadata_manager.create_series_metadata(item.title, item.year)
                if not metadata:
                    metadata = self.metadata_manager.create_fallback_series_metadata(item.title, item.year)
            
            # For movies, create metadata if needed to get TMDB ID  
            if not item.is_series and not metadata:
                metadata = self.metadata_manager.create_movie_metadata(item.title, item.year)
                if not metadata:
                    metadata = self.metadata_manager.create_fallback_movie_metadata(item.title, item.year)
            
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
        
        # Save to cache for future use
        self._save_tmdb_cache(tmdb_to_local)
        
        print(f"TMDB mapping ready with {len(tmdb_to_local)} items")

        # Build production-company / country indexes for the `similar` block
        # of the `production_companies` / `production_countries` pseudo-roles.
        self._build_meta_indexes(all_media_items)

        # User progress is handled in localStorage (frontend)
        progress_data = {}
        
        warned_missing_os_key = False

        for item in media_items:
            print(f"Processing: {item.title}")
            
            # Check for .fallback flag and retry metadata if present
            media_dir = Path(item.path)
            fallback_file = media_dir / ".fallback"
            if fallback_file.exists():
                print(f"Found fallback flag for {item.title}, retrying metadata fetch (blank slate)...")
                # Blank slate: remove stale NFO + images so fresh ones are written
                for stale in ('movie.nfo', 'tvshow.nfo', 'poster.jpg', 'fanart.jpg'):
                    p = media_dir / stale
                    if p.exists():
                        try:
                            p.unlink()
                        except Exception:
                            pass

                # Build candidate search titles: folder name first (usually cleaner),
                # then the parsed item.title as fallback. Strip a trailing "(YYYY)".
                folder_name = media_dir.name
                m_year = re.match(r'^(.*?)\s*\((\d{4})\)\s*$', folder_name)
                folder_title = m_year.group(1).strip() if m_year else folder_name.strip()
                folder_year = int(m_year.group(2)) if m_year else None

                candidates = []
                seen = set()
                for (t, y) in [(folder_title, folder_year or item.year),
                               (item.title, item.year)]:
                    if t and (t, y) not in seen:
                        candidates.append((t, y))
                        seen.add((t, y))

                retry_metadata = None
                for cand_title, cand_year in candidates:
                    print(f"  trying TMDB search: '{cand_title}' ({cand_year})")
                    try:
                        if item.is_series:
                            retry_metadata = self.metadata_manager.create_series_metadata(
                                cand_title, cand_year, force_refresh=True)
                        else:
                            retry_metadata = self.metadata_manager.create_movie_metadata(
                                cand_title, cand_year, force_refresh=True)
                    except Exception as e:
                        print(f"  retry error: {e}")
                        retry_metadata = None
                    if retry_metadata:
                        break

                if retry_metadata:
                    print(f"Successfully fetched real metadata for {item.title}")
                    self.metadata_manager.save_metadata(retry_metadata, item.path)
                    fallback_file.unlink()
                    print(f"Removed fallback flag for {item.title}")
                    metadata = retry_metadata
                else:
                    print(f"Still no metadata available for {item.title}, keeping fallback")
                    metadata = self.metadata_manager.load_metadata(item.path)
            else:
                # Normal metadata loading
                metadata = self.metadata_manager.load_metadata(item.path)
            
            # For series with no metadata, create it immediately so we have TMDB ID for episode fetching
            if item.is_series and not metadata:
                metadata = self.metadata_manager.create_series_metadata(item.title, item.year)
                if not metadata:
                    # Fallback to basic metadata if TMDB fails
                    print(f"Using fallback metadata for series: {item.title}")
                    metadata = self.metadata_manager.create_fallback_series_metadata(item.title, item.year)
                if metadata:
                    self.metadata_manager.save_metadata(metadata, item.path)
            
            # For series, if we still have no tmdb_id, try other methods
            if item.is_series and metadata and not getattr(metadata, 'tmdb_id', None):
                series_metadata = self.metadata_manager.create_series_metadata(item.title, item.year)
                if series_metadata and getattr(series_metadata, 'tmdb_id', None):
                    metadata = series_metadata
                    print(f"Found series TMDB ID {series_metadata.tmdb_id} for {item.title}")
                else:
                    # If TMDB fails but we already have fallback metadata, keep it
                    if hasattr(metadata, 'poster_url') and metadata.poster_url == '/static/images/no_poster.jpg':
                        print(f"Keeping fallback metadata for series: {item.title}")
                    else:
                        # Try to read TMDB ID from .tmdbId file directly
                        tmdb_id_file = Path(item.path) / '.tmdbId'
                        if tmdb_id_file.exists():
                            try:
                                with open(tmdb_id_file, 'r') as f:
                                    tmdb_id = int(f.read().strip())
                                # Create a minimal metadata object with the TMDB ID
                                if hasattr(metadata, 'tmdb_id'):
                                    metadata.tmdb_id = tmdb_id
                                print(f"Read TMDB ID {tmdb_id} from .tmdbId file for {item.title}")
                            except Exception as e:
                                print(f"Error reading .tmdbId file: {e}")
            
            if not metadata:
                # Create metadata based on type
                if item.is_series:
                    metadata = self.metadata_manager.create_series_metadata(item.title)
                    if not metadata:
                        # Fallback to basic metadata if TMDB fails
                        print(f"Using fallback metadata for series: {item.title}")
                        metadata = self.metadata_manager.create_fallback_series_metadata(item.title, item.year)
                else:
                    metadata = self.metadata_manager.create_movie_metadata(item.title, item.year)
                    if not metadata:
                        # Fallback to basic metadata if TMDB fails
                        print(f"Using fallback metadata for movie: {item.title}")
                        metadata = self.metadata_manager.create_fallback_movie_metadata(item.title, item.year)
                
                if metadata:
                    self.metadata_manager.save_metadata(metadata, item.path)
            else:
                # Metadata was loaded (possibly from .tmdbId file), check if we need to download images
                media_dir = Path(item.path)
                poster_exists = (media_dir / "poster.jpg").exists()
                fanart_exists = (media_dir / "fanart.jpg").exists()
                
                # Download missing images if metadata has URLs
                if not poster_exists or not fanart_exists:
                    print(f"Downloading missing images for {item.title}...")
                    self.metadata_manager.save_metadata(metadata, item.path)
                    
                    # Update .added_at timestamp to reflect the update
                    from datetime import datetime
                    added_at_file = media_dir / ".added_at"
                    added_at = datetime.now().isoformat()
                    try:
                        added_at_file.write_text(added_at, encoding='utf-8')
                        print(f"Updated .added_at: {added_at}")
                    except Exception as e:
                        print(f"Error updating .added_at: {e}")

            # Always extract embedded subtitles from MKVs (movies + series)
            try:
                video_paths = [vf.path for vf in item.video_files]
                for vp in video_paths:
                    if str(vp).lower().endswith('.mkv'):
                        self.subtitle_manager.extract_embedded_subtitles_to_media_dir(vp, Path(item.path))
                self._refresh_subtitle_files(item)
            except Exception:
                pass

            # Download missing subtitles from OpenSubtitles (movies only)
            preferred_langs = (self.config.get('metadata', {}).get('preferred_subtitle_languages') or ['de'])
            download_enabled = bool(self.config.get('metadata', {}).get('download_subtitles', True))
            if download_enabled and (not item.is_series):
                if not self.subtitle_manager.opensubtitles_api_key:
                    if not warned_missing_os_key:
                        print("OpenSubtitles download enabled, but OPENSUBTITLES_API_KEY is not set. Skipping subtitle downloads.")
                        warned_missing_os_key = True
                else:
                    try:
                        self.subtitle_manager.ensure_subtitles_for_movie(
                            media_directory=Path(item.path),
                            video_files=video_paths,
                            title=item.title,
                            year=item.year,
                            tmdb_id=getattr(metadata, 'tmdb_id', None) if metadata else None,
                            original_language=getattr(metadata, 'original_language', None) if metadata else None,
                            preferred_languages=preferred_langs
                        )
                        self._refresh_subtitle_files(item)
                    except Exception:
                        pass
            
            # Process media item
            processed_item = self.process_media_item(item, metadata, progress_data, tmdb_to_local)
            processed_items.append(processed_item)
            
            # Add to TMDB ID mapping for similar items lookup
            if metadata and hasattr(metadata, 'tmdb_id') and metadata.tmdb_id:
                tmdb_to_local[metadata.tmdb_id] = {
                    'title': item.title,
                    'path': processed_item['id'],  # Use 'id' instead of 'media_id'
                    'type': 'series' if item.is_series else 'movie',
                    'year': item.year
                }
            
            # Collect genres and decades
            if metadata:
                genres = getattr(metadata, 'genres', [])
                if isinstance(genres, list):
                    all_genres.update(genres)
                elif isinstance(genres, dict):
                    all_genres.update(genres.keys())
                
                # Handle both movies (year) and series (premiered/release_date)
                year = getattr(metadata, 'year', None)
                if not year:
                    # Try series fields
                    premiered = getattr(metadata, 'premiered', None) or getattr(metadata, 'release_date', None) or getattr(metadata, 'first_air_date', None)
                    if premiered and isinstance(premiered, str) and len(premiered) >= 4 and premiered[:4].isdigit():
                        try:
                            year = int(premiered[:4])
                        except Exception:
                            year = None
                
                # If still no year and it's a series, try to fetch metadata now (for index pages)
                if not year and item.is_series:
                    try:
                        # Even if metadata exists, it might not have year info, so try to get fresh TMDB data
                        series_metadata = self.metadata_manager.create_series_metadata(item.title, item.year)
                        if series_metadata:
                            premiered = getattr(series_metadata, 'premiered', None) or getattr(series_metadata, 'release_date', None) or getattr(series_metadata, 'first_air_date', None)
                            if premiered and isinstance(premiered, str) and len(premiered) >= 4 and premiered[:4].isdigit():
                                try:
                                    year = int(premiered[:4])
                                except Exception:
                                    year = None
                    except Exception:
                        pass
                
                # Fallback to MediaItem's year if still no year found
                if not year and hasattr(item, 'year') and item.year:
                    year = item.year
                
                if year:
                    # Convert year to decade (e.g., 1994 -> "1990s")
                    decade = (year // 10) * 10
                    decade_label = f"{decade}s"
                    all_decades.add(decade_label)
        
        # Sort items by title
        processed_items.sort(key=lambda x: x['title'])
        
        decades_list = sorted(list(all_decades), reverse=True)
        
        return {
            'media_items': processed_items,
            'genres': sorted(list(all_genres)),
            'years': decades_list,
            'tmdb_to_local': tmdb_to_local
        }
    
    def load_user_progress(self) -> Dict[str, Any]:
        """Load user progress data from localStorage (frontend-only)"""
        return {}
    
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
        
        # Determine poster URL
        poster_url = None
        # Check for downloaded poster in media folder first
        media_poster = Path(item.path) / "poster.jpg"
        if media_poster.exists():
            rel_path = os.path.relpath(str(media_poster), self.output_root)
            poster_url = "/" + rel_path.replace(os.sep, "/")
        elif hasattr(metadata, 'poster_url') and metadata.poster_url:
            if metadata.poster_url.startswith('/static/images/'):
                # Use fallback poster URL directly
                poster_url = metadata.poster_url
            else:
                # Use TMDB poster URL as fallback
                poster_url = f"https://image.tmdb.org/t/p/w500{metadata.poster_url}"
        else:
            # Use placeholder if no poster available
            poster_url = "/static/images/no-poster.jpg"

        fanart_url = None
        media_fanart = Path(item.path) / "fanart.jpg"
        if media_fanart.exists():
            rel_path = os.path.relpath(str(media_fanart), self.output_root)
            fanart_url = "/" + rel_path.replace(os.sep, "/")

        # Add cache-busting parameters to local images using .added_at timestamp
        cache_param = ""
        try:
            added_at_file = Path(item.path) / ".added_at"
            if added_at_file.exists():
                added_at = added_at_file.read_text(encoding='utf-8').strip()
                if added_at:
                    # Convert to timestamp for cache-busting
                    from datetime import datetime
                    try:
                        dt = datetime.fromisoformat(added_at.replace('Z', '+00:00'))
                        timestamp = int(dt.timestamp())
                        cache_param = f"?v={timestamp}"
                    except Exception:
                        # Fallback to simple hash if timestamp parsing fails
                        cache_param = f"?v={hash(added_at)}"
        except Exception:
            pass

        # Apply cache-busting to local images
        if media_poster.exists() and cache_param:
            poster_url += cache_param
        if media_fanart.exists() and cache_param:
            fanart_url += cache_param

        # Video player poster should work offline: only use local fanart/poster.
        video_poster_url = None
        if media_fanart.exists():
            video_poster_url = fanart_url
        elif media_poster.exists():
            video_poster_url = poster_url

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
            str(getattr(metadata, 'original_title', '') if metadata else ''),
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
        search_text = " ".join([p for p in search_parts if p]).lower()

        # Build item data
        # Use TMDB title if available, otherwise fall back to item title
        display_title = getattr(metadata, 'title', None) if metadata else None
        if not display_title:
            display_title = item.title
            
        processed = {
            'id': item_id,
            'title': display_title,  # Use TMDB title when available
            'year': display_year,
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
            'watched': watched,
            'progress_percent': progress_percent,
            'resume_position': resume_position,
            'video_files': [
                {
                    'filename': vf.filename,
                    'path': "/" + quote(os.path.relpath(vf.path, self.output_root / "media").replace(os.sep, "/"), safe="/"),
                    'size': vf.size,
                    'format': vf.format,
                    'season': vf.season,
                    'episode': vf.episode,
                    'title': vf.title,
                    'year': vf.year,
                    'is_series': vf.is_series,
                    **self._extract_video_details(vf.path)
                }
                for vf in item.video_files
            ],
            'subtitle_files': [
                "/" + os.path.relpath(sub, self.output_root).replace(os.sep, "/")
                for sub in item.subtitle_files
            ],
            'subtitle_tracks': [],
            'original_language': getattr(metadata, 'original_language', '') if metadata else ''
        }
        
        # Subtitle tracks with language detection
        tracks = []
        for sub in item.subtitle_files:
            filename = os.path.basename(sub)
            # Try strict .<lang>.<ext> pattern first (e.g. movie.en.srt)
            m = re.search(r'\.(?P<lang>[a-zA-Z]{2,3})\.(srt|vtt|ass|ssa|sub)$', filename)
            if m:
                lang = self.subtitle_manager.normalize_language_code(m.group('lang').lower())
            else:
                lang = 'undefined'
            track_path = "/" + os.path.relpath(sub, self.output_root).replace(os.sep, "/")
            label = self.subtitle_manager.create_subtitle_label(lang, False)
            tracks.append({'path': track_path, 'lang': lang, 'label': label})
        processed['subtitle_tracks'] = tracks

        # Add subtitle languages
        processed['subtitle_languages'] = self._get_subtitle_languages(item.subtitle_files)

        
        # Add series-specific info
        if item.is_series:
            processed['episodes'] = []
            for video_file in item.video_files:
                if video_file.season is not None and video_file.episode is not None:
                    ep_stem = Path(video_file.path).stem
                    ep_tracks = []
                    for sub in item.subtitle_files:
                        sub_name = os.path.basename(sub)
                        if not sub_name.startswith(ep_stem + "."):
                            continue
                        m = re.search(r'\.(?P<lang>[a-zA-Z]{2,3})\.(srt|vtt|ass|ssa|sub)$', sub_name)
                        if m:
                            lang = self.subtitle_manager.normalize_language_code(m.group('lang').lower())
                        else:
                            lang = 'undefined'
                        track_path = "/" + os.path.relpath(sub, self.output_root).replace(os.sep, "/")
                        label = self.subtitle_manager.create_subtitle_label(lang, False)
                        ep_tracks.append({'path': track_path, 'lang': lang, 'label': label})

                    if video_file.season == 0:
                        ep_title = re.sub(r'[._]+', ' ', Path(video_file.filename).stem).strip()
                    else:
                        ep_title = f"S{video_file.season:02d}E{video_file.episode:02d}"
                    episode_data = {
                        'season': video_file.season,
                        'episode': video_file.episode,
                        'title': ep_title,
                        'path': "/" + quote(os.path.relpath(video_file.path, self.output_root / "media").replace(os.sep, "/"), safe="/"),
                        'filename': video_file.filename,
                        'format': video_file.format,
                        'subtitle_tracks': ep_tracks,
                        'file_path': video_file.path  # Add actual file path for video details extraction
                    }
                    processed['episodes'].append(episode_data)
            # Count local episodes (exclude extras / season 0)
            processed['episodes_local'] = sum(
                1 for ep in processed['episodes'] if ep.get('season', 0) != 0
            )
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
                if item.is_series:
                    similar_items = self.metadata_manager.get_similar_series(tmdb_id)
                    # Check which similar items exist in local library
                    enhanced_similar = []
                    for sim_item in similar_items:
                        # Handle both dict and object structures
                        sim_id = sim_item.get('id') if isinstance(sim_item, dict) else getattr(sim_item, 'id', None)
                        sim_name = sim_item.get('name') if isinstance(sim_item, dict) else getattr(sim_item, 'name', None)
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
                        sim_title = sim_item.get('title') if isinstance(sim_item, dict) else getattr(sim_item, 'title', None)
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
    
    def generate_index_page(self, media_data: Dict[str, Any]):
        """Generate main index page"""
        template = self.jinja_env.get_template('index.html')
        
        # Get recent items (by added_at if present)
        recent_items = sorted(
            media_data['media_items'],
            key=lambda x: x.get('added_at') or '',
            reverse=True
        )[:5]
        
        # Get continue watching items
        continue_watching = [
            item for item in media_data['media_items'] 
            if item['progress_percent'] > 0 and not item['watched']
        ][:5]
        
        html = template.render(
            media_items=media_data['media_items'],
            recent_items=recent_items,
            continue_watching=continue_watching,
            genres=media_data['genres'],
            years=media_data['years'],
            filters={'type': '', 'genre': '', 'year': ''},
            query='',
            page_title="Media Library",
            version=self.get_version()
        )
        
        # Write HTML file (overwrite if exists)
        try:
            with open(self.output_root / 'index.html', 'w', encoding='utf-8') as f:
                f.write(html)
            print("Generated: index.html")
        except OSError as e:
            print(f"Error writing index.html: {e}")
            # Try to remove and recreate
            index_path = self.output_root / 'index.html'
            if index_path.exists():
                index_path.unlink()
            with open(index_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print("Generated: index.html (recreated)")
    
    def generate_movies_page(self, media_data: Dict[str, Any]):
        """Generate movies page"""
        template = self.jinja_env.get_template('index.html')
        
        movies = [item for item in media_data['media_items'] if item['type'] == 'movie']
        
        html = template.render(
            media_items=movies,
            genres=media_data['genres'],
            years=media_data['years'],
            filters={'type': 'movie', 'genre': '', 'year': ''},
            query='',
            page_title="Movies",
            page_type="movies",
            version=self.get_version()
        )
        
        # Write HTML file (overwrite if exists)
        try:
            with open(self.output_root / 'movies.html', 'w', encoding='utf-8') as f:
                f.write(html)
            print("Generated: movies.html")
        except OSError as e:
            print(f"Error writing movies.html: {e}")
            # Try to remove and recreate
            movies_path = self.output_root / 'movies.html'
            if movies_path.exists():
                movies_path.unlink()
            with open(movies_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print("Generated: movies.html (recreated)")
    
    def generate_series_page(self, media_data: Dict[str, Any]):
        """Generate TV series page"""
        template = self.jinja_env.get_template('index.html')
        
        series = [item for item in media_data['media_items'] if item['type'] == 'series']
        
        html = template.render(
            media_items=series,
            genres=media_data['genres'],
            years=media_data['years'],
            filters={'type': 'series', 'genre': '', 'year': ''},
            query='',
            page_title="TV Series",
            page_type="series",
            version=self.get_version()
        )
        
        # Write HTML file (overwrite if exists)
        try:
            with open(self.output_root / 'series.html', 'w', encoding='utf-8') as f:
                f.write(html)
            print("Generated: series.html")
        except OSError as e:
            print(f"Error writing series.html: {e}")
            # Try to remove and recreate
            series_path = self.output_root / 'series.html'
            if series_path.exists():
                series_path.unlink()
            with open(series_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print("Generated: series.html (recreated)")
    
    def generate_media_pages(self, media_data: Dict[str, Any], specific_folder: Optional[str] = None):
        """Generate individual media pages in their respective media folders"""
        
        logger.info(f"generate_media_pages called with specific_folder: {specific_folder}")
        
        if specific_folder:
            logger.info(f"Looking for exact match with: {specific_folder}")
            # Try multiple matching approaches for robustness
            for item in media_data['media_items']:
                logger.info(f"Checking item: {item['id']} vs {specific_folder}")
                # Direct match
                if item['id'] == specific_folder:
                    logger.info(f"Found exact match: {item['id']}")
                    # Found the matching item, generate only this one
                    item_type = "Series" if item['type'] == 'series' else "Movie"
                    self.emit_status('generating', f'Generating {item_type}: {item["title"]} ({item.get("year", "N/A")})')
                    
                    if item['type'] == 'series':
                        series_template = self.jinja_env.get_template('series.html')
                        self._generate_series_pages(item, series_template)
                    else:
                        movie_template = self.jinja_env.get_template('movie.html')
                        self._generate_movie_page(item, movie_template)
                    return
            self.emit_status('generating', f'Generation specific folder complete.')
            
            # If no direct match found, try partial matching
            logger.info(f"No exact match found, trying partial matching")
            for item in media_data['media_items']:
                if specific_folder.lower() in item['id'].lower() or item['id'].lower() in specific_folder.lower():
                    logger.info(f"Found partial match: {item['id']}")
                    item_type = "Series" if item['type'] == 'series' else "Movie"
                    self.emit_status('generating', f'Generating {item_type}: {item["title"]} ({item.get("year", "N/A")})')
                    
                    if item['type'] == 'series':
                        series_template = self.jinja_env.get_template('series.html')
                        self._generate_series_pages(item, series_template)
                    else:
                        movie_template = self.jinja_env.get_template('movie.html')
                        self._generate_movie_page(item, movie_template)
                    return
            
            # If still no match, generate all (fallback)
            logger.warning(f"Could not find matching folder for '{specific_folder}', generating all")
        
        # Generate all items (original behavior)
        logger.info("Generating all media items")
        for item in media_data['media_items']:
            # Emit status for current folder being generated
            item_type = "Series" if item['type'] == 'series' else "Movie"
            self.emit_status('generating', f'Generating {item_type}: {item["title"]} ({item.get("year", "N/A")})')
            
            if item['type'] == 'series':
                series_template = self.jinja_env.get_template('series.html')
                self._generate_series_pages(item, series_template)
            else:
                movie_template = self.jinja_env.get_template('movie.html')
                self._generate_movie_page(item, movie_template)
        self.emit_status('generating', {'message': f'Generation complete.', 'showNotification': True})
    
    def _generate_movie_page(self, item: Dict, template):
        """Generate movie page (existing structure)"""
        # Create HTML in media/movies folder
        media_dir = Path('media') / 'movies' / item['id']
        media_dir.mkdir(parents=True, exist_ok=True)
        page_path = media_dir / 'index.html'
        
        html = template.render(
            media_id=item['id'],
            title=item['title'],
            year=item['year'],
            type=item['type'],
            is_series=item.get('is_series', False),
            poster_url=item['poster_url'],
            video_poster_url=item.get('video_poster_url'),
            rating=item['rating'],
            genres=item['genres'],
            description=item['description'],
            director=item['director'],
            tmdb_id=item.get('tmdb_id'),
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
            preferred_subtitle_languages=(self.config.get('metadata', {}).get('preferred_subtitle_languages') or ['de']),
            fanart_url=item.get('fanart_url'),
            episodes=item.get('episodes', []),
            similar_movies=item.get('similar_movies', []),
            similar_series=item.get('similar_series', []),
            # Additional movie metadata
            budget=item.get('budget'),
            revenue=item.get('revenue'),
            tagline=item.get('tagline'),
            homepage=item.get('homepage'),
            status=item.get('status'),
            release_date=item.get('release_date'),
            spoken_languages=item.get('spoken_languages', []),
            production_companies=item.get('production_companies', []),
            production_countries=item.get('production_countries', []),
            version=self.get_version()
        )
        
        # Write HTML file (overwrite if exists)
        try:
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path}")
        except (OSError, IOError, PermissionError) as e:
            print(f"Error writing {page_path}: {e}")
            # Try to remove and recreate
            if page_path.exists():
                page_path.unlink()
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path} (recreated)")
        except Exception as e:
            print(f"Unexpected error writing {page_path}: {e}")
            # Last resort: try to remove and recreate
            if page_path.exists():
                page_path.unlink()
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path} (recreated after unexpected error)")
    
    def _generate_series_pages(self, item: Dict, series_template):
        """Generate series pages with proper season folders and episode metadata"""
        series_dir = self.output_root / 'media' / 'series' / item['id']
        series_dir.mkdir(parents=True, exist_ok=True)
        
        # Use the passed item (which should have cast/crew data) instead of creating new data
        # Group episodes by season from the passed item
        episodes_by_season = {}
        for video_file in item.get('video_files', []):
            season = video_file.get('season', 1)
            if season not in episodes_by_season:
                episodes_by_season[season] = []
            episodes_by_season[season].append(video_file)
        
        # Sort episodes within each season
        for season in episodes_by_season:
            episodes_by_season[season].sort(key=lambda x: x.get('episode', 0))
        
        # Sort seasons with 0 (Extras) at the end
        episodes_by_season = dict(
            sorted(episodes_by_season.items(), key=lambda x: (x[0] == 0, x[0])))
        
        # Fetch episode metadata from TMDB
        metadata_manager = self.metadata_manager
        series_tmdb_id = item.get('tmdb_id')
        
        # If no series TMDB ID, try to find it by searching
        if not series_tmdb_id:
            series_metadata = metadata_manager.create_series_metadata(item['title'], item['year'])
            if series_metadata and hasattr(series_metadata, 'tmdb_id') and series_metadata.tmdb_id:
                series_tmdb_id = series_metadata.tmdb_id
        
        if series_tmdb_id:
            for season, episodes in episodes_by_season.items():
                if season == 0:
                    # Use cleaned filename as title for extras
                    for episode in episodes:
                        episode['title'] = re.sub(r'[._]+', ' ', Path(episode.get('filename', '')).stem).strip()
                    continue  # Skip TMDB fetch for Extras — local files don't map to TMDB specials
                for episode in episodes:
                    episode_num = episode.get('episode', 1)
                    episode_data = metadata_manager.get_episode_details_tmdb(series_tmdb_id, season, episode_num)
                    if episode_data:
                        episode_metadata = metadata_manager._parse_tmdb_episode(episode_data)
                        # Add metadata to episode dict
                        episode.update({
                            'title': episode_metadata.title,
                            'plot': episode_metadata.plot,
                            'rating': episode_metadata.rating,
                            'air_date': episode_metadata.air_date,
                            'still_url': episode_metadata.still_url,
                            'tmdb_id': episode_metadata.tmdb_id
                        })
        
        # Generate main series index page (show info + episode list)
        self._generate_series_index(item, series_dir, episodes_by_season, series_template)
        
        # Generate episode pages in series root
        for season, episodes in episodes_by_season.items():
            # Generate individual episode pages in series root
            for episode in episodes:
                episode_num = episode.get('episode', 1)
                episode_file = series_dir / f"s{season:02d}e{episode_num:02d}.html"
                self._generate_episode_page(item, season, episode, episode_file, series_template)
    
    def _generate_series_index(self, item: Dict, series_dir: Path, episodes_by_season: Dict, series_template):
        """Generate main series index page"""
        # For now, use player template but could create a dedicated series template
        page_path = series_dir / 'index.html'
        
        # Ensure we have series-level metadata (cast, crew) for the index page
        # If the item doesn't have cast/crew, try to get it from series metadata
        if not item.get('cast') or not item.get('crew'):
            series_metadata = self.metadata_manager.create_series_metadata(item['title'], item.get('year'))
            if series_metadata:
                if not item.get('cast'):
                    item['cast'] = getattr(series_metadata, 'cast', [])
                if not item.get('crew'):
                    item['crew'] = getattr(series_metadata, 'crew', [])
                if not item.get('crew_by_job'):
                    item['crew_by_job'] = getattr(series_metadata, 'crew_by_job', {})
                
                # Update year from TMDB metadata if we don't have one yet
                if not item.get('year') or item.get('year') == 'N/A':
                    premiered = getattr(series_metadata, 'premiered', None) or getattr(series_metadata, 'release_date', None) or getattr(series_metadata, 'first_air_date', None)
                    if premiered and isinstance(premiered, str) and len(premiered) >= 4 and premiered[:4].isdigit():
                        try:
                            item['year'] = int(premiered[:4])
                        except Exception:
                            pass
        
        html = series_template.render(
            media_id=item['id'],
            title=item['title'],
            year=item['year'],
            type=item['type'],
            poster_url=item['poster_url'],
            video_poster_url=item.get('video_poster_url'),
            rating=item['rating'],
            genres=item['genres'],
            description=item['description'],
            director=item['director'],
            tmdb_id=item.get('tmdb_id'),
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
            preferred_subtitle_languages=(self.config.get('metadata', {}).get('preferred_subtitle_languages') or ['de']),
            fanart_url=item.get('fanart_url'),
            episodes=item.get('episodes', []),
            episodes_local=item.get('episodes_local', 0),
            episodes_total=item.get('episodes_total'),
            episodes_by_season=episodes_by_season,
            is_series_index=True,
            similar_movies=item.get('similar_movies', []),
            similar_series=item.get('similar_series', []),
            card_roles=item.get('card_roles', []),
            details_roles=item.get('details_roles', []),
            similar_roles=item.get('similar_roles', []),
            version=self.get_version()
        )
        
        # Write HTML file (overwrite if exists)
        try:
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path}")
        except OSError as e:
            print(f"Error writing {page_path}: {e}")
            # Try to remove and recreate
            if page_path.exists():
                page_path.unlink()
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path} (recreated)")
    
    def _generate_season_page(self, item: Dict, season: int, episodes: List, season_dir: Path, player_template):
        """Generate season page with episode list"""
        page_path = season_dir / f"s{season:02d}.html"
        
        html = player_template.render(
            media_id=item['id'],
            title=item['title'],
            year=item['year'],
            type=item['type'],
            is_series=item.get('is_series', False),
            poster_url=item['poster_url'],
            video_poster_url=item.get('video_poster_url'),
            rating=item['rating'],
            genres=item['genres'],
            description=item['description'],
            director=item['director'],
            tmdb_id=item.get('tmdb_id'),
            runtime=item['runtime'],
            cast=item['cast'],
            crew=item.get('crew', []),
            production_designers=item.get('production_designers', ''),
            crew_by_job=item.get('crew_by_job', {}),
            watched=item['watched'],
            progress_percent=item['progress_percent'],
            resume_position=item['resume_position'],
            video_files=episodes,
            subtitle_files=item['subtitle_files'],
            subtitle_tracks=item.get('subtitle_tracks', []),
            original_language=item.get('original_language', ''),
            # Additional movie metadata for season template
            budget=item.get('budget'),
            revenue=item.get('revenue'),
            tagline=item.get('tagline'),
            homepage=item.get('homepage'),
            status=item.get('status'),
            release_date=item.get('release_date'),
            spoken_languages=item.get('spoken_languages', []),
            production_companies=item.get('production_companies', []),
            production_countries=item.get('production_countries', []),
            imdb_id=item.get('imdb_id'),
            aspect_ratio=item.get('aspect_ratio'),
            fanart_url=item.get('fanart_url'),
            episodes=item.get('episodes', []),
            current_season=season,
            is_season_page=True,
            version=self.get_version()
        )
        
        # DEBUG: Check values before template render
        print(f"DEBUG: Processing {item.get('title', 'UNKNOWN')}, budget = {item.get('budget', 'NOT_FOUND')}")
        if item.get('title') and 'Eyes Wide Shut' in item.get('title'):
            print(f"DEBUG: Before render - budget = {item.get('budget', 'NOT_FOUND')}")
        
        # Write HTML file (overwrite if exists)
        try:
            with open(page_path, 'w', encoding='utf-8') as f: 
                f.write(html)
            print(f"Generated: {page_path}")
        except OSError as e:
            print(f"Error writing {page_path}: {e}")
            # Try to remove and recreate
            if page_path.exists():
                page_path.unlink()
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path} (recreated)")
    
    def _generate_episode_page(self, item: Dict, season: int, episode: Dict, episode_file: Path, series_template):
        """Generate individual episode page"""
        # Get subtitle files for this episode
        episode_subtitle_files = item.get('subtitle_files', [])
        episode_subtitle_tracks = episode.get('subtitle_tracks', [])
        
        # Update year from TMDB metadata if we don't have one yet
        if not item.get('year') or item.get('year') == 'N/A':
            try:
                series_metadata = self.metadata_manager.create_series_metadata(item['title'], item.get('year'))
                if series_metadata:
                    premiered = getattr(series_metadata, 'premiered', None) or getattr(series_metadata, 'release_date', None) or getattr(series_metadata, 'first_air_date', None)
                    if premiered and isinstance(premiered, str) and len(premiered) >= 4 and premiered[:4].isdigit():
                        try:
                            item['year'] = int(premiered[:4])
                        except Exception:
                            pass
            except Exception:
                pass
        
        # Create video file data from episode data (episode already has video details from _process_item_for_media_page)
        episode_video_files = [{
            'filename': episode.get('filename'),
            'path': episode.get('path'),
            'format': episode.get('format', 'mkv'),
            'season': episode.get('season'),
            'episode': episode.get('episode'),
            'title': episode.get('title'),
            'size': episode.get('size'),
            'resolution': episode.get('resolution'),
            'frame_rate': episode.get('video_bitrate'),  # Use video_bitrate as frame_rate equivalent
            'width': episode.get('width'),
            'height': episode.get('height')
        }]
        
        try:
            html = series_template.render(
                media_id=item['id'],
                title=item['title'],
                year=item['year'],
                type=item['type'],
                is_series=item.get('is_series', False),
                poster_url=item['poster_url'],
                video_poster_url=item.get('video_poster_url'),
                rating=item['rating'],
                genres=item['genres'],
                description=item['description'],
                director=item['director'],
                tmdb_id=item.get('tmdb_id'),
                runtime=item['runtime'],
                cast=item['cast'],
                crew=item.get('crew', []),
                spoken_languages=item.get('spoken_languages', []),
                production_companies=item.get('production_companies', []),
                production_countries=item.get('production_countries', []),
                imdb_id=item.get('imdb_id'),
                preferred_subtitle_languages=(self.config.get('metadata', {}).get('preferred_subtitle_languages') or ['de']),
                fanart_url=item.get('fanart_url'),
                episodes=item.get('episodes', []),
                current_season=season,
                current_episode=episode.get('episode', 1),
                current_episode_title=episode.get('title'),
                current_episode_description=episode.get('plot'),
                current_season_episodes=[ep for ep in item.get('episodes', []) if ep.get('season') == season],
                is_episode_page=True,
                similar_movies=item.get('similar_movies', []),
                similar_series=item.get('similar_series', []),
                card_roles=item.get('card_roles', []),
                details_roles=item.get('details_roles', []),
                similar_roles=item.get('similar_roles', []),
                # Add missing video and subtitle data
                video_files=episode_video_files,
                subtitle_files=episode_subtitle_files,
                subtitle_tracks=episode_subtitle_tracks,
                version=self.get_version()
            )
            
            # Write HTML file (overwrite if exists)
            try:
                with open(episode_file, 'w', encoding='utf-8') as f:
                    f.write(html)
                print(f"Generated: {episode_file}")
            except OSError as e:
                print(f"Error writing {episode_file}: {e}")
                # Try to remove and recreate
                if episode_file.exists():
                    episode_file.unlink()
                with open(episode_file, 'w', encoding='utf-8') as f:
                    f.write(html)
                print(f"Generated: {episode_file} (recreated)")
        except Exception as e:
            print(f"ERROR generating episode page {episode_file}: {e}")
            import traceback
            traceback.print_exc()
    
    def generate_api_data(self, media_data: Dict[str, Any]):
        """Generate API data for JavaScript"""
        api_dir = self.output_root / 'api'
        api_dir.mkdir(exist_ok=True)
        
        # Generate individual media files
        for item in media_data['media_items']:
            api_file = api_dir / f"media/{item['id']}.json"
            api_file.parent.mkdir(parents=True, exist_ok=True)
            
            # Write API file (overwrite if exists)
            try:
                with open(api_file, 'w', encoding='utf-8') as f:
                    json.dump(item, f, indent=2, cls=CastMemberEncoder)
            except OSError as e:
                print(f"Error writing API file {api_file}: {e}")
                # Try to remove and recreate
                if api_file.exists():
                    api_file.unlink()
                with open(api_file, 'w', encoding='utf-8') as f:
                    json.dump(item, f, indent=2, cls=CastMemberEncoder)
                print(f"Generated: {api_file} (recreated)")
        
        print("Generated API data: output/api")
    
    def _clean_specific_folder(self, specific_folder: str):
        """Clean existing HTML and NFO files for specific folder"""
        print(f"Cleaning existing files for: {specific_folder}")
        
        # Find the media item that matches the specific folder
        media_items = self.crawler.get_media_library()
        matching_items = [item for item in media_items if specific_folder.lower() in str(item.path).lower()]
        
        for item in matching_items:
            # Create the same ID structure as in load_media_data
            item_id = f"{item.title} ({item.year})" if item.year else item.title
            # Delete HTML files
            media_dir = self.output_root / 'media' / ('movies' if not item.is_series else 'series') / item_id
            if media_dir.exists():
                html_file = media_dir / 'index.html'
                if html_file.exists():
                    print(f"Deleting: {html_file}")
                    html_file.unlink()
                
                # Delete NFO files
                nfo_file = media_dir / ('movie.nfo' if not item.is_series else 'tvshow.nfo')
                if nfo_file.exists():
                    print(f"Deleting: {nfo_file}")
                    nfo_file.unlink()
    
    def generate_all(self, specific_folder: Optional[str] = None):
        """Generate all HTML pages.

        When `specific_folder` is given, only that media's individual page is
        rebuilt, but the overview/index pages (index.html, movies.html,
        series.html, api feed) are always rebuilt from the FULL library so
        newly added media actually shows up on the home page.
        """
        print("Starting HTML generation...")

        # Always re-read roles + user role overrides from disk so edits to
        # config.yaml or user/user/role_settings.json take effect without
        # restarting the server.
        self._role_settings_cache = None
        self._company_to_items = None
        self._country_to_items = None

        # Delete existing files for specific folder if provided
        if specific_folder:
            self._clean_specific_folder(specific_folder)

        # Always load full media data — overview pages must reflect the entire library.
        media_data = self.load_media_data()

        # Copy static files
        self.copy_static_files()

        # Generate pages
        print("Generating pages...")
        self.generate_index_page(media_data)
        self.generate_movies_page(media_data)
        self.generate_series_page(media_data)
        # generate_media_pages filters internally when specific_folder is set
        self.generate_media_pages(media_data, specific_folder)
        self.generate_api_data(media_data)

        print("HTML generation complete!")
    
    def update_index_only(self, media_data: Optional[Dict[str, Any]] = None):
        """Update only the index pages without regenerating media pages"""
        print("Updating index pages only...")
        
        # Load media data only if not provided
        if media_data is None:
            print("Loading media data for index update...")
            media_data = self.load_media_data()
        else:
            print("Using provided media data for index update...")
        
        # Generate only index pages
        self.generate_index_page(media_data)
        self.generate_movies_page(media_data)
        self.generate_series_page(media_data)
        self.generate_api_data(media_data)
        
        print("Index pages updated!")

if __name__ == "__main__":
    # Test HTML generation
    generator = HTMLGenerator()
    generator.generate_all()
