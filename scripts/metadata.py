#!/usr/bin/env python3

import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass
import re
import requests
from tmdbv3api import TMDb, Movie, TV

from scripts import api_keys, offline, sources
from scripts.files import read_text, write_text
from scripts.store import CUSTOM_POSTER, discard, get_store


@dataclass
class CastMember:
    name: str
    role: str = ""
    order: int = 0
    thumb: Optional[str] = None


@dataclass
class MovieMetadata:
    title: str
    original_title: str = ""
    original_language: str = ""
    year: Optional[int] = None
    plot: str = ""
    runtime: int = 0
    rating: float = 0.0
    votes: int = 0
    mpaa: str = "Not Rated"
    genres: List[str] = None
    countries: List[str] = None
    studios: List[str] = None
    directors: List[str] = None
    writers: List[str] = None
    cast: List[Any] = None
    crew: List[Any] = None
    poster_url: Optional[str] = None
    fanart_url: Optional[str] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    # Additional technical specs from TMDB
    budget: Optional[int] = None
    revenue: Optional[int] = None
    tagline: Optional[str] = None
    homepage: Optional[str] = None
    status: Optional[str] = None
    release_date: Optional[str] = None
    spoken_languages: List[str] = None
    production_companies: List[str] = None
    production_countries: List[str] = None
    aspect_ratio: Optional[str] = None
    collection: Optional[str] = None  # TMDB film series ("Alien Collection")


@dataclass
class EpisodeMetadata:
    title: str
    episode: int
    season: int
    plot: str = ""
    runtime: int = 0
    rating: float = 0.0
    votes: int = 0
    air_date: str = ""
    poster_url: Optional[str] = None
    still_url: Optional[str] = None
    tmdb_id: Optional[int] = None


@dataclass
class SeriesMetadata:
    title: str
    original_title: str = ""
    original_language: str = ""
    plot: str = ""
    rating: float = 0.0
    votes: int = 0
    mpaa: str = "Not Rated"
    genres: List[str] = None
    countries: List[str] = None
    studios: List[str] = None
    directors: List[str] = None
    writers: List[str] = None
    cast: List[CastMember] = None
    premiered: Optional[str] = None
    ended: Optional[str] = None
    status: str = "Unknown"
    network: str = "Unknown"
    poster_url: Optional[str] = None
    fanart_url: Optional[str] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    crew: List[Dict] = None
    number_of_episodes: Optional[int] = None
    number_of_seasons: Optional[int] = None


# Marks NFO files Nerdflix wrote
NFO_MARKER = 'Written by Nerdflix'
# Elements of an NFO with the watch progress (scripts/nfo_progress.py)
PROGRESS_TAGS = ('watched', 'playcount', 'lastplayed', 'resume')


def is_our_nfo(text: str) -> bool:
    """Nerdflix's old NFOs start with a bare `<?xml version="1.0" ?>` (other tools declare an encoding)."""
    return NFO_MARKER in text or text.startswith('<?xml version="1.0" ?>')


def read_nfo(path) -> Optional[ET.Element]:
    """Root element of an NFO; None if it can't be read (many NFOs of downloads are plain text)."""
    try:
        return ET.parse(path).getroot()
    except (OSError, SyntaxError, LookupError, ValueError):
        return None


def _tmdb_image(url: Optional[str], size: str = 'original') -> Optional[str]:
    """Full image URL from a TMDB path or URL; None for local placeholders."""
    if not url or url.startswith('/static/'):
        return None
    return url if url.startswith('http') else f"https://image.tmdb.org/t/p/{size}{url}"


def _same_title(a, b) -> bool:
    """Equal titles, case and punctuation ignored"""
    return re.sub(r'\W', '', (a or '').casefold()) == re.sub(r'\W', '', (b or '').casefold())


def _names(items) -> List[str]:
    """Names from a list of strings or {'name': ...} dicts."""
    return [i.get('name') if isinstance(i, dict) else str(i) for i in items or [] if i and (not isinstance(i, dict) or i.get('name'))]


class MetadataManager:
    def __init__(self, config_path: str = "config.yaml"):
        try:
            import yaml
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
        except Exception:
            config = {}
        self.cache_dir = Path((config.get('server') or {}).get('cache_root') or './cache')
        self.downloads = 0  # data and images fetched online (build progress)
        # Max age (s) of cached series details and of remembered failed lookups.
        self.cache_duration = (config.get('metadata') or {}).get('cache_duration', 86400)
        self._tmdb = TMDb()

        # Ensure cache directory exists
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @property
    def tmdb(self) -> Optional[TMDb]:
        """TMDB client with the current key (settings page or config.yaml); None without one."""
        key = api_keys.get('tmdb_api_key')
        if not key:
            return None
        self._tmdb.api_key = key  # tmdbv3api keeps it process-wide (os.environ)
        return self._tmdb

    def check_key(self) -> tuple[bool, str]:
        """(works, message) for the settings page's check button."""
        if not self.tmdb:
            return False, 'No TMDB API key set'
        try:
            resp = requests.get('https://api.themoviedb.org/3/configuration',
                                params={'api_key': self.tmdb.api_key}, timeout=15)
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            return False, f'TMDB not reachable: {e}'
        if resp.ok:
            return True, 'TMDB API key works'
        return False, f"TMDB: {data.get('status_message') or f'HTTP {resp.status_code}'}"

    def _fetch_series_tmdb_data(self, tmdb_id: int) -> Optional[Dict]:
        """Fetch TMDB series details + credits + aggregate_credits bundled for _parse_tmdb_series."""
        cache_key = f"tv_details_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key, max_age=self.cache_duration)
        # Caches written before imdb_id was stored get refetched
        if cached and 'imdb_id' in cached:
            return cached
        if not self.tmdb:  # also sets the key TV() uses
            return self.load_from_cache('tmdb', cache_key)
        try:
            from tmdbv3api import TV
            tv = TV()
            details = tv.details(tmdb_id, append_to_response='external_ids')
            credits = tv.credits(tmdb_id)
        except Exception as e:
            print(f"TMDB series details fetch failed for {tmdb_id}: {e}")
            return self.load_from_cache('tmdb', cache_key)  # offline: also outdated ones

        # Aggregate credits (cached) for episode-level directors/DOP/PD
        aggregate_crew: List[Dict] = []
        try:
            agg_cache_key = f"tv_aggregate_credits_{tmdb_id}"
            agg_cached = self.load_from_cache('tmdb', agg_cache_key)
            if agg_cached is not None:
                aggregate_crew = agg_cached or []
            else:
                import requests as _rq
                agg_url = f'https://api.themoviedb.org/3/tv/{tmdb_id}/aggregate_credits'
                agg_resp = _rq.get(agg_url, params={'api_key': self.tmdb.api_key, 'language': 'en-US'}, timeout=15)
                if agg_resp.status_code == 200:
                    agg_data = agg_resp.json() or {}
                    for m in agg_data.get('crew', []) or []:
                        if not isinstance(m, dict):
                            continue
                        for j in m.get('jobs') or []:
                            job_name = j.get('job') if isinstance(j, dict) else None
                            if not job_name:
                                continue
                            aggregate_crew.append({
                                'id': m.get('id'),
                                'name': m.get('name'),
                                'job': job_name,
                                'department': m.get('department', ''),
                                'profile_path': m.get('profile_path'),
                                'episode_count': j.get('episode_count', 0) if isinstance(j, dict) else 0,
                            })
                    self.save_to_cache('tmdb', agg_cache_key, aggregate_crew)
        except Exception as e:
            print(f"TMDB aggregate_credits fetch failed for tv/{tmdb_id}: {e}")

        data = {
            'id': getattr(details, 'id', None),
            'imdb_id': (getattr(details, 'external_ids', None) or {}).get('imdb_id'),
            'name': getattr(details, 'name', ''),
            'title': getattr(details, 'name', ''),
            'original_name': getattr(details, 'original_name', ''),
            'original_title': getattr(details, 'original_name', ''),
            'original_language': getattr(details, 'original_language', ''),
            'overview': getattr(details, 'overview', ''),
            'vote_average': getattr(details, 'vote_average', 0.0),
            'vote_count': getattr(details, 'vote_count', 0),
            'first_air_date': getattr(details, 'first_air_date', ''),
            'last_air_date': getattr(details, 'last_air_date', ''),
            'release_date': getattr(details, 'first_air_date', ''),
            'status': getattr(details, 'status', 'Unknown'),
            'genres': getattr(details, 'genres', []),
            'production_countries': [
                {
                    'iso_3166_1': getattr(c, 'iso_3166_1', None) if hasattr(c, '__dict__') else (c.get('iso_3166_1') if isinstance(c, dict) else None),
                    'name': getattr(c, 'name', None) if hasattr(c, '__dict__') else (c.get('name') if isinstance(c, dict) else None),
                }
                for c in (getattr(details, 'production_countries', []) or [])
            ],
            'production_companies': [
                {
                    'id': getattr(c, 'id', None) if hasattr(c, '__dict__') else (c.get('id') if isinstance(c, dict) else None),
                    'name': getattr(c, 'name', None) if hasattr(c, '__dict__') else (c.get('name') if isinstance(c, dict) else None),
                }
                for c in (getattr(details, 'production_companies', []) or [])
            ],
            'credits': credits,
            'aggregate_crew': aggregate_crew,
            'runtime': getattr(details, 'episode_run_time', [0])[0] if getattr(details, 'episode_run_time', None) else 0,
            'number_of_episodes': getattr(details, 'number_of_episodes', None),
            'number_of_seasons': getattr(details, 'number_of_seasons', None),
            'poster_path': getattr(details, 'poster_path', None),
            'backdrop_path': getattr(details, 'backdrop_path', None),
        }
        # tmdbv3api AsObj -> plain JSON so it can be cached and re-read identically
        data = json.loads(json.dumps(data, default=lambda o: o._json))
        self.save_to_cache('tmdb', cache_key, data)
        return data

    def _get_cache_path(self, category: str, key: str) -> Path:
        """Get cache file path for given category and key"""
        safe_key = "".join(c for c in key if c.isalnum() or c in ('-', '_')).lower()
        return self.cache_dir / category / f"{safe_key}.json"

    def load_metadata(self, media_path: str) -> Optional[MovieMetadata]:
        """Load existing metadata from a local NFO if present.

        If a tmdbid is present (from NFO or .tmdbId file), this prefers rehydrating 
        from TMDB details (cached) to keep metadata fields consistent (including original_language).
        """
        media_dir = Path(media_path)
        
        # A TMDB id the user set wins over everything
        state = get_store().state(media_dir)
        tmdb_id_from_file = state.get('tmdb_id')
        if not tmdb_id_from_file and state.get('imported_ids') and not offline.active():  # from Kodi or Jellyfin (importer.py)
            tmdb_id_from_file = self._imported_id(media_dir, state['imported_ids'])
            state = get_store().state(media_dir)
        if tmdb_id_from_file and self.newer_nfo_id(media_dir, tmdb_id_from_file):
            get_store().update_state(media_dir, tmdb_id=None, tmdb_kind=None, nfo_tmdb_id=None)
            tmdb_id_from_file = None
        if tmdb_id_from_file:
            # Older ids were stored without their kind
            is_series = (state.get('tmdb_kind') or sources.kind_of(media_dir)) == 'series'
            if is_series:
                tv_data = self._fetch_series_tmdb_data(tmdb_id_from_file)
                if tv_data:
                    return self._parse_tmdb_series(tv_data)
            else:
                # Use Movie API for movies
                movie_details = self.get_movie_details_tmdb(tmdb_id_from_file)
                if movie_details:
                    return self._parse_tmdb_movie(movie_details)
        
        nfos = self.title_nfos(media_dir)
        if not nfos:
            return None
        root = nfos[0][1]
        is_tv_show = root.tag == 'tvshow'

        try:
            tmdb_id, imdb_id = self._nfo_ids(root)
            if tmdb_id:
                if is_tv_show:
                    tv_data = self._fetch_series_tmdb_data(tmdb_id)
                    if tv_data:
                        return self._parse_tmdb_series(tv_data)
                    # Fall back to NFO parsing
                else:
                    # For movies, use the existing movie API
                    details = self.get_movie_details_tmdb(tmdb_id)
                    if details:
                        return self._parse_tmdb_movie(details)
                
                # If we get here, TMDB data loading failed, continue to NFO parsing
                print(f"TMDB data loading failed for {media_dir.name}, falling back to NFO")
        
        # Parse from NFO file as fallback
            title = root.findtext('title') or ''
            original_title = root.findtext('originaltitle') or ''
            year_text = root.findtext('year')
            year = int(year_text) if year_text and year_text.isdigit() else None
            plot = root.findtext('plot') or ''
            runtime_text = root.findtext('runtime')
            runtime = int(runtime_text) if runtime_text and runtime_text.isdigit() else 0
            rating_text = root.findtext('ratings/rating/value') or root.findtext('rating')
            try:
                rating = float(rating_text) if rating_text else 0.0
            except Exception:
                rating = 0.0

            genres = [g.text for g in root.findall('genre') if g is not None and g.text]
            directors = [d.text for d in root.findall('director') if d is not None and d.text]

            cast = []
            for actor in root.findall('actor'):
                name = actor.findtext('name') or ''
                character = actor.findtext('role') or ''
                order_text = actor.findtext('order') or '0'
                try:
                    order = int(order_text)
                except Exception:
                    order = 0
                if name:
                    cast.append({'name': name, 'character': character, 'order': order})

            crew = []
            for crew_el in root.findall('crew'):
                name = crew_el.findtext('name') or ''
                job = crew_el.findtext('role') or ''
                dept = crew_el.findtext('department') or ''
                if name and job:
                    crew.append({'name': name, 'job': job, 'department': dept})

            poster_url = next((t.text for t in root.findall('thumb') if t.get('aspect') in (None, 'poster')), None)
            if poster_url == '/static/images/no_poster.jpg':
                return None  # a placeholder written without a TMDB match: match again
            fanart_url = root.findtext('fanart/thumb') or root.findtext('fanart')

            return MovieMetadata(
                title=title,
                original_title=original_title,
                original_language='',
                year=year,
                plot=plot,
                runtime=runtime,
                rating=rating,
                votes=0,
                mpaa='Not Rated',
                genres=genres,
                countries=[],
                studios=[],
                directors=directors,
                writers=[],
                cast=cast,
                crew=crew,
                poster_url=poster_url,
                fanart_url=fanart_url,
                imdb_id=imdb_id,
                tmdb_id=tmdb_id
            )
        except Exception:
            return None
    
    @staticmethod
    def title_nfos(media_dir) -> List[Tuple[Path, ET.Element]]:
        """(path, root element) of a title folder's NFOs, the one that counts first: tvshow.nfo,
        a movie's "<video>.nfo" (Kodi, Jellyfin), movie.nfo (Nerdflix makes this one)."""
        media_dir = Path(media_dir)
        series = sources.kind_of(media_dir) == 'series'
        others = [] if series else sorted(
            p for p in media_dir.glob('*.nfo') if p.name not in ('tvshow.nfo', 'movie.nfo'))
        paths = [media_dir / 'tvshow.nfo', *others, media_dir / 'movie.nfo']
        if sources.is_mixed(media_dir):  # not one from when the source had another type
            paths = paths[:1] if series else paths[1:]
        found = [(path, read_nfo(path)) for path in paths]
        return [(path, root) for path, root in found
                if root is not None and root.tag == ('tvshow' if path.name == 'tvshow.nfo' else 'movie')]

    def _nfo_ids(self, root: ET.Element) -> Tuple[Optional[int], Optional[str]]:
        """(TMDB id, IMDb id) of an NFO; the TMDB id also by its IMDb or TheTVDB id."""
        ids = {u.get('type'): u.text for u in root.findall('uniqueid') if u.text}
        # Kodi/Jellyfin: <uniqueid type="tmdb">; Jellyfin and older Nerdflix NFOs: <tmdbid>
        tmdb_id = (ids.get('tmdb') or root.findtext('tmdbid') or '').strip()
        imdb_id = ids.get('imdb') or root.findtext('imdbid') or next((i.text for i in root.findall('id') if (i.text or '').startswith('tt')), None)
        if tmdb_id.isdigit():
            return int(tmdb_id), imdb_id
        return self._find_tmdb_id(root.tag == 'tvshow', imdb_id=imdb_id, tvdb_id=ids.get('tvdb') or root.findtext('tvdbid')), imdb_id

    def _imported_id(self, media_dir, ids: Dict[str, str]) -> Optional[int]:
        """Turns imported ids into a chosen match; None if TMDB doesn't know them (or not now)."""
        kind = 'series' if sources.kind_of(media_dir) == 'series' else 'movie'
        found = int(ids['tmdb']) if ids.get('tmdb', '').isdigit() else self._find_tmdb_id(
            kind == 'series', imdb_id=ids.get('imdb'), tvdb_id=ids.get('tvdb'))
        if found:
            get_store().update_state(media_dir, tmdb_id=found, tmdb_kind=kind, imported_ids=None,
                                     nfo_tmdb_id=self.nfo_tmdb_id(media_dir) or 0)
        return found

    def nfo_tmdb_id(self, media_dir) -> Optional[int]:
        nfos = self.title_nfos(media_dir)
        return self._nfo_ids(nfos[0][1])[0] if nfos else None

    def newer_nfo_id(self, media_dir, current: Optional[int]) -> Optional[int]:
        """TMDB id another program wrote into the NFO since `current` was matched, else None.
        'nfo_tmdb_id' in the state: the one it had when the match was chosen in Nerdflix (it may be written again)."""
        state = get_store().state(media_dir)
        if state.get('tmdb_id') and 'nfo_tmdb_id' not in state:
            return None
        found = self.nfo_tmdb_id(media_dir)
        return found if found and found not in (current, state.get('nfo_tmdb_id')) else None

    def _find_tmdb_id(self, is_tv_show: bool, **external: Optional[str]) -> Optional[int]:
        """TMDB id for an IMDb or TheTVDB id (imdb_id=, tvdb_id=); None if unknown or offline."""
        results = 'tv_results' if is_tv_show else 'movie_results'
        for source, value in external.items():
            value = (value or '').strip()
            if not value or not self.tmdb:
                continue
            cache_key = f'find_{source}_{value}_{results}'
            if self._is_recent_miss(cache_key):
                continue
            found = self.load_from_cache('tmdb', cache_key) or {}
            if not found.get('id'):
                try:
                    response = requests.get(f'https://api.themoviedb.org/3/find/{value}', timeout=15,
                                            params={'api_key': self.tmdb.api_key, 'external_source': source})
                    response.raise_for_status()
                except requests.RequestException:
                    continue
                found = {'id': next((r['id'] for r in response.json().get(results) or []), None)}
                if not found['id']:
                    self._save_miss(cache_key)
                    continue
                self.save_to_cache('tmdb', cache_key, found)
            return found['id']
        return None

    def load_from_cache(self, category: str, key: str, max_age: Optional[float] = None) -> Optional[Dict]:
        """Load data from cache; entries older than `max_age` seconds count as missing."""
        cache_file = self._get_cache_path(category, key)
        if cache_file.exists():
            if max_age is not None and time.time() - cache_file.stat().st_mtime > max_age:
                return None
            try:
                return json.loads(read_text(cache_file))
            except Exception as e:
                print(f"Error loading cache {cache_file}: {e}")
                try:
                    cache_file.unlink()
                except Exception:
                    pass
        return None
    
    def save_to_cache(self, category: str, key: str, data: Dict):
        """Save data to cache"""
        if not (isinstance(data, dict) and data.get('miss')):  # "found nothing" is no download
            self.downloads += 1
        cache_file = self._get_cache_path(category, key)
        try:
            write_text(cache_file, json.dumps(data, indent=2, default=str))
        except Exception as e:
            print(f"Error saving cache {cache_file}: {e}")

    def _is_recent_miss(self, key: str) -> bool:
        """True if a lookup for `key` found nothing within cache_duration."""
        cached = self.load_from_cache('tmdb', key, max_age=self.cache_duration)
        return isinstance(cached, dict) and cached.get('miss') is True

    def _save_miss(self, key: str):
        self.save_to_cache('tmdb', key, {'miss': True})

    def search_movie_tmdb(self, title: str, year: Optional[int] = None, force_refresh: bool = False) -> Optional[Dict]:
        """Best TMDB search result: released within a year of `year` first (searched by the year:
        the right film is not lost among same-named ones), then with exactly this title (a folder
        with a wrong year), each in TMDB's order."""
        if not self.tmdb:
            return None

        def exact(result):
            return _same_title(title, result.get('title')) or _same_title(title, result.get('original_title'))

        def near(result):
            released = str(result.get('release_date') or '')[:4]
            return bool(year) and released.isdigit() and abs(int(released) - year) <= 1

        cache_key = f"movie_{title}_{year or ''}"
        cached = None if force_refresh else self.load_from_cache('tmdb', cache_key)
        earlier = cached if isinstance(cached, dict) and cached.get('id') else None
        # Picks of earlier search code (without 'by_year') are searched again
        if earlier and earlier.get('by_year'):
            return earlier
        if not earlier and not force_refresh and self._is_recent_miss(cache_key):
            return None

        try:
            for search_year in (year, year - 1, year + 1, None) if year else (None,):
                response = requests.get('https://api.themoviedb.org/3/search/movie', timeout=15, params={
                    'api_key': self.tmdb.api_key, 'language': self.tmdb.language, 'query': title, 'year': search_year})
                response.raise_for_status()
                results = response.json().get('results') or []
                # "Die Hard" (1990): TMDB ranks Die Hard (1988) before Die Hard 2
                result = next((r for r in sorted(results, key=lambda r: (not near(r), not exact(r)))
                               if near(r) or exact(r) or not year), None)
                if result:
                    movie_dict = {key: result.get(key) for key in ('id', 'title', 'original_title', 'release_date',
                                  'poster_path', 'backdrop_path', 'overview', 'vote_average', 'vote_count')}
                    self.save_to_cache('tmdb', cache_key, {**movie_dict, 'by_year': True})
                    return movie_dict
            self._save_miss(cache_key)
        except Exception as e:
            print(f"TMDB search error for {title}: {e}")
            return earlier  # offline: the earlier pick
        return None

    def get_movie_details_tmdb(self, tmdb_id: int, force_refresh: bool = False) -> Optional[Dict]:
        """Get detailed movie info from TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"movie_details_{tmdb_id}"
        cached = None  # also the answer when a refresh fails (offline)
        if not force_refresh:
            cached = self.load_from_cache('tmdb', cache_key)
            if cached:
                if isinstance(cached, dict) and cached.get('original_language'):
                    # Treat as stale if production company/country IDs are
                    # missing — older caches stored only names, but the
                    # generator now needs ids/iso codes for similar lookups.
                    pcs = cached.get('production_companies') or []
                    pcc = cached.get('production_countries') or []
                    needs_refresh = (
                        any(isinstance(c, dict) and not c.get('id') for c in pcs)
                        or any(isinstance(c, dict) and not c.get('iso_3166_1') for c in pcc)
                        or 'collection' not in cached
                    )
                    if not needs_refresh:
                        return cached
        
        try:
            movie = Movie()
            movie.api_key = self.tmdb.api_key
            details = movie.details(tmdb_id)
            credits = movie.credits(tmdb_id)
            
            # Convert AsObj to dict for caching
            details_dict = {}
            if hasattr(details, '__dict__'):
                # Convert AsObj to regular dict - include all available fields
                for attr in ['id', 'title', 'original_title', 'release_date', 'poster_path', 
                              'backdrop_path', 'overview', 'vote_average', 'vote_count', 'runtime', 'original_language',
                              'budget', 'revenue', 'tagline', 'homepage', 'status', 'imdb_id']:
                    if hasattr(details, attr):
                        details_dict[attr] = getattr(details, attr)
                details_dict['collection'] = (getattr(details, 'belongs_to_collection', None) or {}).get('name')
                # Handle genres
                if hasattr(details, 'genres'):
                    details_dict['genres'] = []
                    for genre in getattr(details, 'genres', []):
                        if hasattr(genre, '__dict__'):
                            details_dict['genres'].append({
                                'id': getattr(genre, 'id'),
                                'name': getattr(genre, 'name')
                            })
                
                # Handle spoken languages
                if hasattr(details, 'spoken_languages'):
                    details_dict['spoken_languages'] = []
                    for lang in getattr(details, 'spoken_languages', []):
                        if hasattr(lang, '__dict__'):
                            details_dict['spoken_languages'].append({
                                'name': getattr(lang, 'name'),
                                'english_name': getattr(lang, 'english_name')
                            })
                
                # Handle production companies (keep TMDB id for similar lookups)
                if hasattr(details, 'production_companies'):
                    details_dict['production_companies'] = []
                    for company in getattr(details, 'production_companies', []):
                        if hasattr(company, '__dict__') or isinstance(company, dict):
                            details_dict['production_companies'].append({
                                'id': getattr(company, 'id', None) if hasattr(company, '__dict__') else company.get('id'),
                                'name': getattr(company, 'name', None) if hasattr(company, '__dict__') else company.get('name'),
                            })
                
                # Handle production countries (keep ISO code for similar lookups)
                if hasattr(details, 'production_countries'):
                    details_dict['production_countries'] = []
                    for country in getattr(details, 'production_countries', []):
                        if hasattr(country, '__dict__') or isinstance(country, dict):
                            details_dict['production_countries'].append({
                                'iso_3166_1': getattr(country, 'iso_3166_1', None) if hasattr(country, '__dict__') else country.get('iso_3166_1'),
                                'name': getattr(country, 'name', None) if hasattr(country, '__dict__') else country.get('name'),
                            })
            
            # Convert credits to dict
            credits_dict = {}
            if hasattr(credits, '__dict__'):
                credits_dict['cast'] = []
                credits_dict['crew'] = []
                
                # Handle cast
                if hasattr(credits, 'cast'):
                    for cast_member in getattr(credits, 'cast', []):
                        if hasattr(cast_member, '__dict__'):
                            credits_dict['cast'].append({
                                'id': getattr(cast_member, 'id'),
                                'name': getattr(cast_member, 'name'),
                                'character': getattr(cast_member, 'character'),
                                'order': getattr(cast_member, 'order'),
                                'profile_path': getattr(cast_member, 'profile_path')
                            })
                
                # Handle crew
                if hasattr(credits, 'crew'):
                    for crew_member in getattr(credits, 'crew', []):
                        if hasattr(crew_member, '__dict__'):
                            credits_dict['crew'].append({
                                'id': getattr(crew_member, 'id'),
                                'name': getattr(crew_member, 'name'),
                                'job': getattr(crew_member, 'job'),
                                'department': getattr(crew_member, 'department'),
                                'profile_path': getattr(crew_member, 'profile_path')
                            })
            
            # Combine details and credits
            details_dict['credits'] = credits_dict
            
            self.save_to_cache('tmdb', cache_key, details_dict)
            return details_dict
        except Exception as e:
            print(f"TMDB details error for {tmdb_id}: {e}")
        
        return cached
    
    def _parse_tmdb_movie(self, data: Dict) -> MovieMetadata:
        """Parse TMDB movie data into MovieMetadata"""
        # Handle credits safely
        credits = data.get('credits', {})
        cast_data = []
        director_data = []
        crew_data = []
        
        try:
            if isinstance(credits, dict):
                # Parse cast - convert to CastMember objects with proper image URLs
                cast_list = credits.get('cast', [])
                if isinstance(cast_list, list):
                    for cast_member in cast_list:  # All cast members, no limit
                        if isinstance(cast_member, dict):
                            # Convert TMDB profile_path to full image URL
                            profile_path = cast_member.get('profile_path')
                            thumb_url = None
                            if profile_path:
                                thumb_url = f"https://image.tmdb.org/t/p/w185{profile_path}"
                            
                            # Create CastMember object
                            cast_obj = CastMember(
                                name=cast_member.get('name', ''),
                                role=cast_member.get('character', ''),  # Map 'character' to 'role'
                                order=cast_member.get('order', 0),
                                thumb=thumb_url
                            )
                            cast_data.append(cast_obj)
                
                # Parse crew for directors and other roles
                crew_list = credits.get('crew', [])
                if isinstance(crew_list, list):
                    for crew_member in crew_list:
                        if isinstance(crew_member, dict):
                            job = crew_member.get('job')
                            # Convert TMDB profile_path to full image URL for crew
                            profile_path = crew_member.get('profile_path')
                            if profile_path:
                                crew_member['thumb'] = f"https://image.tmdb.org/t/p/w185{profile_path}"
                            
                            # Add directors to both director_data (as names) and crew_data (as full objects)
                            if job == 'Director':
                                director_data.append(crew_member.get('name', ''))
                                crew_data.append(crew_member)  # Add full director object to crew
                            else:
                                crew_data.append(crew_member)  # Include ALL crew members

        except Exception as e:
            print(f"Error parsing credits: {e}")
        
        # Handle genres safely
        genres_data = data.get('genres', [])
        genres = []
        if isinstance(genres_data, list):
            for genre in genres_data:
                if isinstance(genre, dict) and genre.get('name'):
                    genres.append(genre['name'])
        
        # Handle release date
        release_date = data.get('release_date', '')
        year = int(release_date[:4]) if release_date and len(release_date) >= 4 else None
        
        # Extract additional technical specs (keep ids/iso so the
        # generator can drive TMDB-backed similar lookups by company/country).
        production_companies = []
        prod_comps = data.get('production_companies', [])
        if isinstance(prod_comps, list):
            for company in prod_comps:
                if isinstance(company, dict) and company.get('name'):
                    production_companies.append({
                        'id': company.get('id'),
                        'name': company['name'],
                    })
        
        production_countries = []
        prod_countries = data.get('production_countries', [])
        if isinstance(prod_countries, list):
            for country in prod_countries:
                if isinstance(country, dict) and country.get('name'):
                    production_countries.append({
                        'iso_3166_1': country.get('iso_3166_1'),
                        'name': country['name'],
                    })
        
        # Handle spoken languages
        spoken_languages = []
        sp_langs = data.get('spoken_languages', [])
        if isinstance(sp_langs, list):
            for lang in sp_langs:
                if isinstance(lang, dict):
                    lang_name = lang.get('name') or lang.get('english_name', '')
                    if lang_name:
                        spoken_languages.append(lang_name)
        
        # Get aspect ratio from release information (TMDB doesn't always provide this directly)
        aspect_ratio = None
        # We'll need to fetch additional details for aspect ratio
        
        return MovieMetadata(
            title=data.get('title', ''),
            original_title=data.get('original_title', ''),
            original_language=data.get('original_language', '') or '',
            year=year,
            plot=data.get('overview', ''),
            runtime=data.get('runtime', 0) or 0,
            rating=data.get('vote_average', 0) or 0,
            votes=data.get('vote_count', 0) or 0,
            mpaa="Not Rated",
            genres=genres,
            countries=[],
            studios=[],
            directors=director_data,
            writers=[],
            cast=cast_data,
            crew=crew_data,
            poster_url=data.get('poster_path', ''),
            fanart_url=data.get('backdrop_path', ''),
            imdb_id=data.get('imdb_id', ''),
            tmdb_id=data.get('id'),
            budget=data.get('budget'),
            revenue=data.get('revenue'),
            tagline=data.get('tagline'),
            homepage=data.get('homepage'),
            status=data.get('status'),
            release_date=release_date,
            spoken_languages=spoken_languages,
            production_companies=production_companies,
            production_countries=production_countries,
            aspect_ratio=aspect_ratio,
            collection=data.get('collection'),
        )
    
    def _parse_tmdb_series(self, data: Dict) -> SeriesMetadata:
        """Parse TMDB series data into SeriesMetadata"""
        credits = data.get('credits', {})
        
        # Handle credits that might be AsObj or dict
        cast_data = []
        crew_data = []
        
        if hasattr(credits, 'get'):
            # It's a dict-like object
            cast_data = credits.get('cast', [])
            crew_data = credits.get('crew', [])
        elif hasattr(credits, '__iter__'):
            # Try to access as AsObj
            try:
                cast_data = getattr(credits, 'cast', [])
                crew_data = getattr(credits, 'crew', [])
            except:
                cast_data = []
                crew_data = []
        
        # Convert to list if it's an AsObj
        if hasattr(cast_data, '__iter__') and not isinstance(cast_data, list):
            cast_data = list(cast_data)  # All cast members, no limit
        elif not isinstance(cast_data, list):
            cast_data = []
            
        if hasattr(crew_data, '__iter__') and not isinstance(crew_data, list):
            crew_data = list(crew_data)
        elif not isinstance(crew_data, list):
            crew_data = []
        
        cast = []
        for actor in cast_data:
            cast.append(CastMember(
                name=actor.get('name', ''),
                role=actor.get('character', ''),
                order=actor.get('order', 0),
                thumb=f"https://image.tmdb.org/t/p/w185{actor['profile_path']}" if actor.get('profile_path') else None
            ))
        
        directors = [crew['name'] for crew in crew_data if crew.get('job') == 'Director']
        writers = [crew['name'] for crew in crew_data if crew.get('job') in ['Writer', 'Screenplay']]

        # Build normalized crew list with ids/thumbs for person-based recommendations.
        # For series, `data['aggregate_crew']` (from TMDB /tv/{id}/aggregate_credits)
        # provides episode-aggregated directors/DOP/production designers that the
        # sparse show-level credits.crew usually lacks.
        combined_crew = list(crew_data) + list(data.get('aggregate_crew') or [])

        # Sort by episode_count desc so the most prolific person per job wins dedup
        combined_crew.sort(key=lambda m: (m.get('episode_count', 0) if isinstance(m, dict) else 0), reverse=True)

        crew_normalized: List[Dict] = []
        seen_crew_keys = set()
        for member in combined_crew:
            if not isinstance(member, dict):
                continue
            pid = member.get('id')
            job = member.get('job')
            name = member.get('name')
            if not name or not job:
                continue
            key = (pid, job)
            if key in seen_crew_keys:
                continue
            seen_crew_keys.add(key)
            profile_path = member.get('profile_path')
            thumb = f"https://image.tmdb.org/t/p/w185{profile_path}" if profile_path else ''
            crew_normalized.append({
                'id': pid,
                'name': name,
                'job': job,
                'department': member.get('department', ''),
                'thumb': thumb,
            })

        return SeriesMetadata(
            title=data.get('title', data.get('name', '')),  # Try 'title' first, then 'name'
            original_title=data.get('original_title', data.get('original_name', '')),
            original_language=data.get('original_language', '') or '',
            plot=data.get('overview', ''),
            rating=data.get('vote_average', 0.0),
            votes=data.get('vote_count', 0),
            mpaa=self._get_mpaa_rating(data),
            genres=[genre['name'] for genre in data.get('genres', [])],
            countries=[
                {'iso_3166_1': c.get('iso_3166_1'), 'name': c.get('name')}
                for c in (data.get('production_countries') or [])
                if isinstance(c, dict) and c.get('name')
            ],
            studios=[
                {'id': s.get('id'), 'name': s.get('name')}
                for s in (data.get('production_companies') or [])
                if isinstance(s, dict) and s.get('name')
            ],
            directors=directors,
            writers=writers,
            cast=cast,
            premiered=data.get('first_air_date', ''),
            ended=data.get('last_air_date'),
            status=data.get('status', 'Unknown'),
            network="Unknown",
            poster_url=f"https://image.tmdb.org/t/p/w500{data.get('poster_path', '')}" if data.get('poster_path') else None,
            fanart_url=f"https://image.tmdb.org/t/p/w1280{data.get('backdrop_path', '')}" if data.get('backdrop_path') else None,
            imdb_id=data.get('imdb_id'),
            tmdb_id=data.get('id'),
            crew=crew_normalized,
            number_of_episodes=data.get('number_of_episodes'),
            number_of_seasons=data.get('number_of_seasons'),
        )
    
    def get_episode_details_tmdb(self, series_tmdb_id: int, season: int, episode: int) -> Optional[Dict]:
        """Get detailed episode info from TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"episode_{series_tmdb_id}_{season}_{episode}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            if isinstance(cached, dict) and cached.get('name'):
                return cached
        if self._is_recent_miss(cache_key):
            return None

        try:
            # Direct API call to get episode details
            import requests
            url = f'https://api.themoviedb.org/3/tv/{series_tmdb_id}/season/{season}/episode/{episode}'
            params = {
                'api_key': self.tmdb.api_key,
                'language': self.tmdb.language or 'en'
            }
            
            response = requests.get(url, params=params, timeout=15)
            if response.status_code == 200:
                data = response.json()
                self.save_to_cache('tmdb', cache_key, data)
                return data
            if response.status_code == 404:
                self._save_miss(cache_key)
            print(f"TMDB API error for S{season:02d}E{episode:02d}: {response.status_code}")
            
        except Exception as e:
            print(f"TMDB episode details error for S{season:02d}E{episode:02d}: {e}")
        
        return None
    
    # ===== MDBList: scores of Rotten Tomatoes, IMDb and others, by TMDB id =====
    MDBLIST_URL = 'https://api.mdblist.com'
    MDBLIST_MAX_AGE = 14 * 86400  # s; stored answers (also "unknown title") are asked again after this
    MDBLIST_BATCH = 100           # titles per request; a free key has 1000 requests a day

    def check_mdblist_key(self) -> tuple[bool, str]:
        """(works, message) for the settings page's check button."""
        key = api_keys.get('mdblist_api_key')
        if not key:
            return False, 'No MDBList API key set'
        try:
            resp = requests.get(f'{self.MDBLIST_URL}/user', params={'apikey': key}, timeout=15)
        except requests.RequestException:
            return False, 'MDBList not reachable'
        return (True, 'MDBList API key works') if resp.ok else (False, f'MDBList: HTTP {resp.status_code}')

    def scores(self, kind: str, tmdb_id: int) -> Dict[str, float]:
        """Stored scores of a movie or series: {source: value on the source's own scale}."""
        data = self.load_from_cache('mdblist', f'{kind}_{tmdb_id}') or {}
        return {r['source']: r['value'] for r in data.get('ratings') or [] if r.get('value')}

    def scores_stale(self, kind: str, tmdb_id: int) -> bool:
        return self.load_from_cache('mdblist', f'{kind}_{tmdb_id}', max_age=self.MDBLIST_MAX_AGE) is None

    def fetch_scores(self, kind: str, tmdb_ids: List[int]) -> bool:
        """Store everything MDBList has on these movies or series. False when it can't be
        asked now (offline, wrong key, limit reached); stored older answers stay."""
        for i in range(0, len(tmdb_ids), self.MDBLIST_BATCH):
            batch = tmdb_ids[i:i + self.MDBLIST_BATCH]
            try:
                resp = requests.post(f"{self.MDBLIST_URL}/tmdb/{'show' if kind == 'series' else 'movie'}",
                                     params={'apikey': api_keys.get('mdblist_api_key')}, json={'ids': batch}, timeout=60)
                resp.raise_for_status()
                found = {title['ids']['tmdb']: title for title in resp.json()}
            except requests.RequestException:
                return False
            for tmdb_id in batch:
                self.save_to_cache('mdblist', f'{kind}_{tmdb_id}', found.get(tmdb_id, {'miss': True}))
        return True

    # ===== TheIntroDB: intro and credits times, by TMDB id =====
    INTRODB_URL = 'https://api.theintrodb.org/v4/media'
    INTRODB_MAX_AGE = 14 * 86400  # s; stored answers (also "nothing known") are asked again after this
    INTRODB_INTERVAL = 0.35       # s between requests; the anonymous limit is 30 per 10 s

    def player_segments(self, key: str) -> Optional[Dict]:
        """Stored times in seconds: {'intro': [start, end] | None, 'credits': start | None};
        None when nothing is known."""
        data = self.load_from_cache('introdb', key) or {}
        intro = next((s for s in data.get('intro', []) if s.get('end_ms')), None)
        credits = next((s['start_ms'] for s in data.get('credits', []) if s.get('start_ms')), None)
        if not intro and not credits:
            return None
        return {
            'intro': [(intro['start_ms'] or 0) / 1000, intro['end_ms'] / 1000] if intro else None,
            'credits': credits / 1000 if credits else None,
        }

    def segments_stale(self, key: str) -> bool:
        return self.load_from_cache('introdb', key, max_age=self.INTRODB_MAX_AGE) is None

    def fetch_segments(self, key: str, params: Dict) -> bool:
        """Store TheIntroDB's answer for a movie or episode. False when it can't be
        asked now (offline, rate or usage limit); a stored older answer stays."""
        try:
            resp = requests.get(self.INTRODB_URL, params=params, timeout=15)
        except requests.RequestException:
            return False
        if resp.status_code == 404:  # unknown title or no submissions yet
            self.save_to_cache('introdb', key, {'miss': True})
        elif resp.ok:
            self.save_to_cache('introdb', key, resp.json())
        else:
            return False
        return True

    def _parse_tmdb_episode(self, data: Dict) -> EpisodeMetadata:
        """Parse TMDB episode data into EpisodeMetadata"""
        return EpisodeMetadata(
            title=data.get('name', ''),
            episode=data.get('episode_number', 0),
            season=data.get('season_number', 0),
            plot=data.get('overview', ''),
            runtime=0,  # Episode runtime not always available
            rating=data.get('vote_average', 0.0),
            votes=data.get('vote_count', 0),
            air_date=data.get('air_date', ''),
            poster_url=None,  # Episodes usually don't have posters
            still_url=f"https://image.tmdb.org/t/p/w1280{data.get('still_path', '')}" if data.get('still_path') else None,
            tmdb_id=data.get('id')
        )
    
    def _get_mpaa_rating(self, data: Dict) -> str:
        """Get MPAA rating from TMDB data"""
        release_dates = data.get('release_dates', {}).get('results', [])
        for country in release_dates:
            if country.get('iso_3166_1') == 'US':
                releases = country.get('release_dates', [])
                if releases:
                    return releases[0].get('certification', 'Not Rated')
        return 'Not Rated'
    
    # ----- Kodi / Jellyfin NFO ---------------------------------------------------

    def _nfo_root(self, tag: str, metadata) -> ET.Element:
        """NFO element with the fields movies and shows share (Kodi v20 layout)."""
        root = ET.Element(tag)
        root.append(ET.Comment(f' {NFO_MARKER} '))
        ET.SubElement(root, 'title').text = metadata.title
        if metadata.original_title:
            ET.SubElement(root, 'originaltitle').text = metadata.original_title
        if metadata.rating:
            rating = ET.SubElement(ET.SubElement(root, 'ratings'), 'rating', name='themoviedb', max='10', default='true')
            ET.SubElement(rating, 'value').text = str(metadata.rating)
            ET.SubElement(rating, 'votes').text = str(metadata.votes or 0)
        if metadata.plot:
            ET.SubElement(root, 'plot').text = metadata.plot
        if metadata.mpaa and metadata.mpaa != 'Not Rated':
            ET.SubElement(root, 'mpaa').text = metadata.mpaa
        if metadata.tmdb_id:
            ET.SubElement(root, 'uniqueid', type='tmdb', default='true').text = str(metadata.tmdb_id)
        if metadata.imdb_id:
            ET.SubElement(root, 'uniqueid', type='imdb').text = metadata.imdb_id
        for genre in metadata.genres or []:
            ET.SubElement(root, 'genre').text = genre
        for country in _names(metadata.countries):
            ET.SubElement(root, 'country').text = country
        for studio in _names(metadata.studios):
            ET.SubElement(root, 'studio').text = studio
        for director in metadata.directors or []:
            ET.SubElement(root, 'director').text = director
        for writer in metadata.writers or []:
            ET.SubElement(root, 'credits').text = writer
        poster = _tmdb_image(metadata.poster_url)
        if poster:
            ET.SubElement(root, 'thumb', aspect='poster').text = poster
        fanart = _tmdb_image(metadata.fanart_url)
        if fanart:
            ET.SubElement(ET.SubElement(root, 'fanart'), 'thumb').text = fanart
        for member in metadata.cast or []:
            # CastMember objects (TMDB) or dicts (older data)
            get = (lambda k: getattr(member, k, None)) if not isinstance(member, dict) else member.get
            actor = ET.SubElement(root, 'actor')
            ET.SubElement(actor, 'name').text = get('name') or ''
            ET.SubElement(actor, 'role').text = get('role') or get('character') or ''
            ET.SubElement(actor, 'order').text = str(get('order') or 0)
            thumb = get('thumb') or _tmdb_image(get('profile_path'))
            if thumb:
                ET.SubElement(actor, 'thumb').text = thumb
        return root

    def generate_movie_nfo(self, metadata: MovieMetadata) -> str:
        root = self._nfo_root('movie', metadata)
        if metadata.tagline:
            ET.SubElement(root, 'tagline').text = metadata.tagline
        if metadata.runtime:
            ET.SubElement(root, 'runtime').text = str(metadata.runtime)
        if metadata.release_date:
            ET.SubElement(root, 'premiered').text = metadata.release_date
        if metadata.year:
            ET.SubElement(root, 'year').text = str(metadata.year)
        return self._prettify_xml(root)

    def generate_series_nfo(self, metadata: SeriesMetadata) -> str:
        root = self._nfo_root('tvshow', metadata)
        if metadata.premiered:
            ET.SubElement(root, 'premiered').text = metadata.premiered
        if metadata.status and metadata.status != 'Unknown':
            ET.SubElement(root, 'status').text = metadata.status
        return self._prettify_xml(root)

    def generate_episode_nfo(self, episode: EpisodeMetadata) -> str:
        """`<video>.nfo` that Kodi's "local information only" mode needs per episode."""
        root = ET.Element('episodedetails')
        root.append(ET.Comment(f' {NFO_MARKER} '))
        ET.SubElement(root, 'title').text = episode.title
        ET.SubElement(root, 'season').text = str(episode.season)
        ET.SubElement(root, 'episode').text = str(episode.episode)
        if episode.plot:
            ET.SubElement(root, 'plot').text = episode.plot
        if episode.air_date:
            ET.SubElement(root, 'aired').text = episode.air_date
        if episode.rating:
            rating = ET.SubElement(ET.SubElement(root, 'ratings'), 'rating', name='themoviedb', max='10', default='true')
            ET.SubElement(rating, 'value').text = str(episode.rating)
            ET.SubElement(rating, 'votes').text = str(episode.votes or 0)
        if episode.tmdb_id:
            ET.SubElement(root, 'uniqueid', type='tmdb', default='true').text = str(episode.tmdb_id)
        if episode.still_url:
            ET.SubElement(root, 'thumb').text = episode.still_url
        return self._prettify_xml(root)

    def write_title_nfo(self, metadata, media_dir: Path, everyones: bool = False) -> None:
        """movie.nfo / tvshow.nfo into the title folder, or new content for the NFOs there
        (kodi_compatible only). `everyones`: also for those of other programs."""
        # A kind mismatch means the data was parsed back from an existing NFO
        # (TMDB unavailable): nothing new to write.
        series = isinstance(metadata, SeriesMetadata)
        if not get_store().kodi or (sources.kind_of(media_dir) == 'series') != series:
            return
        content = self.generate_series_nfo(metadata) if series else self.generate_movie_nfo(metadata)
        name = 'tvshow' if series else 'movie'
        for path in [p for p, root in self.title_nfos(media_dir) if root.tag == name] or [Path(media_dir) / f'{name}.nfo']:
            self.write_nfo(path, content, everyones)

    def write_nfo(self, path: Path, content: str, everyones: bool = False) -> None:
        """Write an NFO, keeping the watch progress in the existing one. One made by another
        program stays as it is, or goes to the Bin with `everyones`."""
        try:
            existing = path.read_text(encoding='utf-8', errors='replace') if path.exists() else None
            ours = existing is None or is_our_nfo(existing)
            if not ours and not everyones:
                return
            old = read_nfo(path)
            progress = [e for e in old if e.tag in PROGRESS_TAGS] if old is not None else []
            if progress:
                root = ET.fromstring(content, ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
                root.extend(progress)
                for element in root.iter():  # indented again below
                    element.text, element.tail = (element.text or '').strip() or None, None
                content = self._prettify_xml(root)
            if existing == content:
                return
            if not ours:
                discard(path)
            path.write_text(content, encoding='utf-8')
        except OSError as e:  # read-only share etc.
            print(f"Could not write {path}: {e}")

    def _prettify_xml(self, element: ET.Element) -> str:
        """Pretty print XML"""
        from xml.dom import minidom
        return minidom.parseString(ET.tostring(element, 'utf-8')).toprettyxml(indent="  ", encoding='utf-8').decode('utf-8')
    
    def create_movie_metadata(self, title: str, year: Optional[int] = None, force_refresh: bool = False) -> Optional[MovieMetadata]:
        """Create movie metadata from TMDB"""
        if not self.tmdb:
            return None
        
        # Search for movie
        search_data = self.search_movie_tmdb(title, year, force_refresh=force_refresh)
        if not search_data:
            return None
        
        # Get detailed info
        tmdb_id = search_data.get('id')
        if not tmdb_id:
            return None
        
        details_data = self.get_movie_details_tmdb(tmdb_id, force_refresh=force_refresh)
        if not details_data:
            return None
        
        return self._parse_tmdb_movie(details_data)
    
    def create_fallback_movie_metadata(self, title: str, year: Optional[int] = None) -> MovieMetadata:
        """Create fallback movie metadata when TMDB is unavailable"""
        return MovieMetadata(
            title=title,
            original_title=title,
            year=year,
            plot="",
            runtime=0,
            rating=0.0,
            votes=0,
            mpaa="Not Rated",
            genres=[],
            countries=[],
            studios=[],
            directors=[],
            writers=[],
            cast=[],
            crew=[],
            poster_url="/static/images/no_poster.jpg",
            fanart_url=None,
            imdb_id=None,
            tmdb_id=None
        )
    
    def create_fallback_series_metadata(self, title: str, year: Optional[int] = None) -> SeriesMetadata:
        """Create fallback series metadata when TMDB is unavailable"""
        return SeriesMetadata(
            title=title,
            original_title=title,
            plot="",
            rating=0.0,
            votes=0,
            mpaa="Not Rated",
            genres=[],
            countries=[],
            studios=[],
            directors=[],
            writers=[],
            cast=[],
            premiered=f"{year}-01-01" if year else None,
            ended=None,
            status="Unknown",
            network="Unknown",
            poster_url="/static/images/no_poster.jpg",
            fanart_url=None,
            imdb_id=None,
            tmdb_id=None
        )

    def create_series_metadata(self, title: str, year: Optional[int] = None, force_refresh: bool = False) -> Optional[SeriesMetadata]:
        """Create series metadata from TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"tv_search_{title}_{year or ''}"
        try:
            cached = None if force_refresh else self.load_from_cache('tmdb', cache_key)
            earlier = (cached or {}).get('id')
            # Without a year, picks made before exact names came first are searched again
            if earlier and (year or cached.get('by_name')):
                tmdb_id = earlier
            elif not force_refresh and self._is_recent_miss(cache_key):
                return None
            else:
                try:
                    search_results = TV().search(title)
                except requests.ConnectionError:
                    if not earlier:
                        raise
                    search_results = []  # Offline: keep the earlier pick

                # Convert to list if it's an AsObj
                results = list(search_results) if hasattr(search_results, '__iter__') else []

                # Filter by year if provided
                if year:
                    results = [r for r in results if hasattr(r, 'first_air_date') and getattr(r, 'first_air_date', '').startswith(str(year))]
                else:
                    # One with exactly this name first (TMDB ranks "Hilda Hurricane" before "Hilda")
                    results = sorted(results, key=lambda r: not (_same_title(title, getattr(r, 'name', ''))
                                                                 or _same_title(title, getattr(r, 'original_name', ''))))

                if results:
                    tmdb_id = getattr(results[0], 'id', None)
                    self.save_to_cache('tmdb', cache_key, {'id': tmdb_id, 'by_name': True})
                elif earlier:
                    tmdb_id = earlier
                else:
                    self._save_miss(cache_key)
                    return None

            details_data = self._fetch_series_tmdb_data(tmdb_id)
            if not details_data:
                return None
            return self._parse_tmdb_series(details_data)
        except Exception as e:
            print(f"TMDB series search error for {title}: {e}")
            return None
    
    def match_choices(self, kind: str, query: str) -> List[Dict]:
        """TMDB titles to choose the match of a movie or series (kind) from: for a
        themoviedb.org link that one, else the search results ("Title (Year)": by that year
        first). A number can be a TMDB id or a title ("1917"): the title with that id first. A series can also be a movie on TMDB (a collection of short films): series first,
        then movies. Online; raises requests.RequestException.
        [{kind, id, title, original_title, year, poster}]"""
        link = re.fullmatch(r'\s*\S*themoviedb\.org/(movie|tv)/(\d+)\S*\s*', query)
        number = query.strip() if re.fullmatch(r'\s*[0-9]+\s*', query) else None
        choices = []
        for path in ('tv', 'movie') if kind == 'series' else ('movie',):
            if link:
                choices += self._match_choices(path, query, link[2]) if link[1] == path else []
                continue
            by_id = self._match_choices(path, query, number) if number else []
            choices += by_id + [c for c in self._match_choices(path, query) if c not in by_id]
        return choices

    def _match_choices(self, path: str, query: str, tmdb_id: Optional[str] = None) -> List[Dict]:
        """match_choices() in TMDB's movies ('movie') or series ('tv')"""
        params = {'api_key': self.tmdb.api_key, 'language': self.tmdb.language}
        if tmdb_id:
            response = requests.get(f'https://api.themoviedb.org/3/{path}/{tmdb_id}', params=params, timeout=15)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            results = [response.json()]
        else:
            title, year = re.fullmatch(r'\s*(.*?)\s*(?:\((\d{4})\))?\s*', query).groups()
            results = []
            for search_year in dict.fromkeys((year, None)):
                response = requests.get(f'https://api.themoviedb.org/3/search/{path}', timeout=15, params={
                    **params, 'query': title, ('first_air_date_year' if path == 'tv' else 'year'): search_year})
                response.raise_for_status()
                results = response.json().get('results') or []
                if results:
                    break
        return [{'kind': 'series' if path == 'tv' else 'movie', 'id': r['id'], 'title': r.get('title') or r.get('name'),
                 'original_title': r.get('original_title') or r.get('original_name'),
                 'year': (r.get('release_date') or r.get('first_air_date') or '')[:4],
                 'poster': f"https://image.tmdb.org/t/p/w92{r['poster_path']}" if r.get('poster_path') else None}
                for r in results]

    def poster_choices(self, kind: str, tmdb_id: int) -> List[str]:
        """File paths of all TMDB posters of a movie or series (any language), best first.
        Online, for the poster picker; raises requests.RequestException."""
        response = requests.get(f"https://api.themoviedb.org/3/{'tv' if kind == 'series' else 'movie'}/{tmdb_id}/images",
                                params={'api_key': self.tmdb.api_key}, timeout=15)
        response.raise_for_status()
        return [p['file_path'] for p in response.json().get('posters', [])]

    def download_poster(self, file_path: str) -> bytes:
        """A TMDB poster (file path from poster_choices); raises requests.RequestException."""
        response = requests.get(f"https://image.tmdb.org/t/p/w780{file_path}", timeout=30)
        response.raise_for_status()
        return response.content

    def download_image(self, url: str, save_path: Path) -> bool:
        """Download image from URL"""
        if not url:
            return False
        
        try:
            # Construct full URL if it's a relative path
            if url.startswith('/'):
                url = f"https://image.tmdb.org/t/p/original{url}"
            # If it's already a full URL, use as-is
            
            # Download image
            response = requests.get(url, timeout=30)
            if response.status_code == 200:
                save_path.parent.mkdir(parents=True, exist_ok=True)
                with open(save_path, 'wb') as f:
                    f.write(response.content)
                self.downloads += 1
                print(f"Downloaded {save_path.name}")
                return True
            else:
                print(f"Failed to download {url}: {response.status_code}")
                return False
        except Exception as e:
            print(f"Error downloading image {url}: {e}")
            return False
    
    def save_metadata(self, metadata, media_path: str, rematched: bool = False, chosen: bool = False) -> bool:
        """Download missing images into the store; with kodi_compatible also write the NFO and
        images into the media folder. Placeholder metadata (no TMDB match) is flagged so the
        next build retries the match. `rematched` (another TMDB match): new images for the ones
        there. `chosen` (by the user): with kodi_compatible also over the files of other
        programs, else those are no longer shown until they change. False if a download failed."""
        media_dir = Path(media_path)
        store = get_store()
        try:
            is_fallback = metadata.poster_url == '/static/images/no_poster.jpg'
            store.update_state(media_dir, fallback=True if is_fallback else None)

            self.write_title_nfo(metadata, media_dir, everyones=chosen)

            complete = True
            for name, url in (('poster.jpg', metadata.poster_url), ('fanart.jpg', metadata.fanart_url)):
                if not url or url.startswith('/static/images/'):
                    continue
                own, stored = store.own_pictures(media_dir, name), store.path(media_dir, name)
                if not rematched and (own or stored.exists()):
                    continue
                ours = not own or store.is_ours(media_dir, name, own[0])
                image = stored.with_name(f'new-{name}')  # the old one is still compared with
                if not self.download_image(url, image):
                    complete = False
                    continue
                if chosen and store.kodi or ours and (own or store.kodi):
                    store.write_picture(media_dir, name, image.read_bytes(), everyones=chosen and store.kodi)
                elif chosen:
                    store.update_state(media_dir, tmdb_pictures=time.time())
                image.replace(stored)
            if rematched and complete:
                (store.dir(media_dir) / CUSTOM_POSTER).unlink(missing_ok=True)
            return complete
        except Exception as e:
            print(f"Error saving metadata: {e}")
            return False
    
    def get_person_movies(self, person_id: int, jobs) -> List[Dict]:
        """Get a person's top movies from TMDB filtered by one or more crew jobs.

        `jobs` may be a single job string (e.g. 'Director') or an iterable of
        equivalent job names. Results are sorted by TMDB popularity desc and
        cached. Returns up to 20 entries.
        """
        if not self.tmdb:
            return []

        if isinstance(jobs, str):
            job_set = {jobs}
        else:
            job_set = set(jobs)

        cache_key = f"person_movies_{person_id}_{'_'.join(sorted(job_set))}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached is not None and (not cached or 'original_title' in cached[0]):
            return cached
        cached = cached or []  # older cache without original titles: used if the download fails

        try:
            import requests
            url = f'https://api.themoviedb.org/3/person/{person_id}/movie_credits'
            params = {
                'api_key': self.tmdb.api_key,
                'language': 'en-US',
            }
            response = requests.get(url, params=params, timeout=15)
            if response.status_code != 200:
                print(f"TMDB person movie_credits API error for {person_id}: {response.status_code}")
                return cached

            data = response.json()
            crew = data.get('crew', []) or []

            # Dedupe by movie id, keep most relevant job entry
            by_id: Dict[int, Dict] = {}
            for entry in crew:
                if not isinstance(entry, dict):
                    continue
                if entry.get('job') not in job_set:
                    continue
                mid = entry.get('id')
                if not mid:
                    continue
                if mid in by_id:
                    continue
                by_id[mid] = {
                    'id': mid,
                    'title': entry.get('title', ''),
                    'original_title': entry.get('original_title', ''),
                    'release_date': entry.get('release_date', ''),
                    'overview': entry.get('overview', ''),
                    'vote_average': entry.get('vote_average', 0) or 0,
                    'vote_count': entry.get('vote_count', 0) or 0,
                    'popularity': entry.get('popularity', 0) or 0,
                    'poster_path': entry.get('poster_path'),
                    'backdrop_path': entry.get('backdrop_path'),
                }

            movies = sorted(
                by_id.values(),
                key=lambda m: (m.get('popularity', 0), m.get('vote_count', 0)),
                reverse=True,
            )[:20]

            self.save_to_cache('tmdb', cache_key, movies)
            return movies

        except Exception as e:
            print(f"TMDB person movies error for {person_id}: {e}")
            return cached

    def _discover(self, kind: str, params: Dict, cache_key: str) -> List[Dict]:
        """Run a TMDB /discover/{movie|tv} query with caching.

        Returns up to 20 simplified entries sorted by TMDB popularity desc.
        `kind` must be 'movie' or 'tv'. Results are cached under `cache_key`.
        Used to power similar-by-company / similar-by-country lookups.
        """
        if not self.tmdb:
            return []
        cached = self.load_from_cache('tmdb', cache_key)
        if cached is not None and (not cached or 'original_title' in cached[0]):
            return cached
        cached = cached or []  # older cache without original titles: used if the download fails
        try:
            import requests
            url = f'https://api.themoviedb.org/3/discover/{kind}'
            q = {
                'api_key': self.tmdb.api_key,
                'language': 'en-US',
                'sort_by': 'popularity.desc',
                'include_adult': 'false',
                'page': 1,
            }
            q.update(params or {})
            resp = requests.get(url, params=q, timeout=15)
            if resp.status_code != 200:
                print(f"TMDB discover/{kind} error ({cache_key}): {resp.status_code}")
                return cached
            data = resp.json() or {}
            results = data.get('results', []) or []
            out = []
            for r in results[:20]:
                if not isinstance(r, dict) or not r.get('id'):
                    continue
                if kind == 'movie':
                    out.append({
                        'id': r.get('id'),
                        'title': r.get('title') or r.get('original_title') or '',
                        'original_title': r.get('original_title', ''),
                        'release_date': r.get('release_date', ''),
                        'poster_path': r.get('poster_path'),
                        'popularity': r.get('popularity', 0) or 0,
                    })
                else:
                    out.append({
                        'id': r.get('id'),
                        'title': r.get('name') or r.get('original_name') or '',
                        'original_title': r.get('original_name', ''),
                        'release_date': r.get('first_air_date', ''),
                        'poster_path': r.get('poster_path'),
                        'popularity': r.get('popularity', 0) or 0,
                    })
            self.save_to_cache('tmdb', cache_key, out)
            return out
        except Exception as e:
            print(f"TMDB discover/{kind} failed ({cache_key}): {e}")
            return cached

    def get_company_movies(self, company_id: int) -> List[Dict]:
        """Top movies produced by a TMDB company (cached)."""
        if not company_id:
            return []
        return self._discover('movie', {'with_companies': str(company_id)},
                              f"company_movies_{company_id}")

    def get_company_series(self, company_id: int) -> List[Dict]:
        """Top series produced by a TMDB company (cached)."""
        if not company_id:
            return []
        return self._discover('tv', {'with_companies': str(company_id)},
                              f"company_series_{company_id}")

    def get_country_movies(self, iso_3166_1: str) -> List[Dict]:
        """Top movies originating from a country (ISO 3166-1, cached)."""
        if not iso_3166_1:
            return []
        return self._discover('movie', {'with_origin_country': iso_3166_1},
                              f"country_movies_{iso_3166_1}")

    def get_country_series(self, iso_3166_1: str) -> List[Dict]:
        """Top series originating from a country (ISO 3166-1, cached)."""
        if not iso_3166_1:
            return []
        return self._discover('tv', {'with_origin_country': iso_3166_1},
                              f"country_series_{iso_3166_1}")

    def _get_related(self, kind: str, tmdb_id: int) -> List[Dict]:
        """Up to 20 titles related to a TMDB movie or tv show (kind 'movie'/'tv'), cached.

        Uses TMDB recommendations (what viewers watch alongside it); falls back
        to /similar (loose keyword/genre overlap) only when there are none."""
        if not self.tmdb:
            return []
        cache_key = f"related_{kind}_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key)
        if isinstance(cached, list) and 'original_title' in cached[0]:
            return cached
        cached = cached if isinstance(cached, list) else []  # older cache without original titles: used if the download fails
        if self._is_recent_miss(cache_key):
            return []

        name_field, date_field = ('title', 'release_date') if kind == 'movie' else ('name', 'first_air_date')
        results = []
        for endpoint in ('recommendations', 'similar'):
            try:
                response = requests.get(
                    f'https://api.themoviedb.org/3/{kind}/{tmdb_id}/{endpoint}',
                    params={'api_key': self.tmdb.api_key, 'language': 'en-US', 'page': 1},
                    timeout=15,
                )
            except requests.RequestException as e:
                print(f"TMDB {endpoint} error for {kind}/{tmdb_id}: {e}")
                return cached
            if response.status_code == 404:  # unknown id: remember, like an empty result
                break
            if response.status_code != 200:
                print(f"TMDB {endpoint} API error for {kind}/{tmdb_id}: {response.status_code}")
                return cached
            results = response.json().get('results', [])
            if results:
                break

        related = [{
            'id': r.get('id'),
            name_field: r.get(name_field, ''),
            'original_title': r.get('original_title' if kind == 'movie' else 'original_name', ''),
            date_field: r.get(date_field, ''),
            'overview': r.get('overview', ''),
            'vote_average': r.get('vote_average', 0),
            'vote_count': r.get('vote_count', 0),
            'poster_path': r.get('poster_path'),
            'backdrop_path': r.get('backdrop_path'),
        } for r in results[:20]]
        if related:
            self.save_to_cache('tmdb', cache_key, related)
        else:
            self._save_miss(cache_key)
        return related

    def get_similar_movies(self, tmdb_id: int) -> List[Dict]:
        return self._get_related('movie', tmdb_id)

    def get_similar_series(self, tmdb_id: int) -> List[Dict]:
        return self._get_related('tv', tmdb_id)
