#!/usr/bin/env python3

import os
import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass
import requests
from tmdbv3api import TMDb, Movie, TV

from scripts.crawler import MediaItem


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


class MetadataManager:
    def __init__(self, config_path: str = "config.yaml"):
        self.config_path = config_path
        try:
            import yaml
            with open(config_path, 'r') as f:
                config = yaml.safe_load(f) or {}
        except Exception:
            config = {}
        self.cache_dir = Path((config.get('server') or {}).get('cache_root') or './cache')
        # Max age (s) of cached series details and of remembered failed lookups.
        self.cache_duration = (config.get('metadata') or {}).get('cache_duration', 86400)
        self.tmdb = None
        
        # Load TMDB API key
        api_key = self._load_api_key()
        if api_key:
            self.tmdb = TMDb()
            self.tmdb.api_key = api_key
            print("TMDB initialized successfully")
        else:
            print("Warning: No TMDB API key found")
        
        # Ensure cache directory exists
        self.cache_dir.mkdir(parents=True, exist_ok=True)
    
    def _load_api_key(self) -> Optional[str]:
        """Load TMDB API key from config or environment"""
        # Try environment variable first
        api_key = os.environ.get('TMDB_API_KEY')
        if api_key:
            return api_key
        
        # Try config file
        config_file = Path(self.config_path)
        if config_file.exists():
            try:
                import yaml
                with open(config_file, 'r') as f:
                    config = yaml.safe_load(f)
                    return config.get('tmdb', {}).get('api_key')
            except Exception as e:
                print(f"Error loading config: {e}")
        
        return None
    
    def _fetch_series_tmdb_data(self, tmdb_id: int) -> Optional[Dict]:
        """Fetch TMDB series details + credits + aggregate_credits bundled for _parse_tmdb_series."""
        cache_key = f"tv_details_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key, max_age=self.cache_duration)
        if cached:
            return cached
        try:
            from tmdbv3api import TV
            tv = TV()
            details = tv.details(tmdb_id)
            credits = tv.credits(tmdb_id)
        except Exception as e:
            print(f"TMDB series details fetch failed for {tmdb_id}: {e}")
            return None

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
            'name': getattr(details, 'name', ''),
            'title': getattr(details, 'name', ''),
            'original_name': getattr(details, 'original_name', ''),
            'original_title': getattr(details, 'original_name', ''),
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

    def _read_tmdb_id_file(self, media_dir: Path) -> Optional[int]:
        """Read TMDB ID from .tmdbId file in media directory"""
        tmdb_id_file = media_dir / '.tmdbId'
        if tmdb_id_file.exists():
            try:
                content = tmdb_id_file.read_text(encoding='utf-8').strip()
                
                # Support both JSON format (for backward compatibility) and plain number
                if content.startswith('{'):
                    try:
                        tmdb_data = json.loads(content)
                        if isinstance(tmdb_data, dict) and 'tmdb_id' in tmdb_data:
                            return tmdb_data['tmdb_id']
                    except json.JSONDecodeError:
                        pass
                
                # Plain number format
                if content.isdigit():
                    return int(content)
                else:
                    print(f"Warning: .tmdbId file contains invalid content: {content}")
            except Exception as e:
                print(f"Error reading .tmdbId file: {e}")
        return None
    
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
        
        # First, check for .tmdbId file
        tmdb_id_from_file = self._read_tmdb_id_file(media_dir)
        if tmdb_id_from_file:
            print(f"Found TMDB ID {tmdb_id_from_file} in .tmdbId file for {media_dir.name}")
            
            # Determine media type from directory structure
            is_series = self._is_series_directory(media_dir)
            
            if is_series:
                tv_data = self._fetch_series_tmdb_data(tmdb_id_from_file)
                if tv_data:
                    return self._parse_tmdb_series(tv_data)
            else:
                # Use Movie API for movies
                movie_details = self.get_movie_details_tmdb(tmdb_id_from_file)
                if movie_details:
                    return self._parse_tmdb_movie(movie_details)
        
        # Check for both movie.nfo and tvshow.nfo (prioritize tvshow.nfo)
        nfo_path = media_dir / 'tvshow.nfo'
        is_tv_show = True
        
        if not nfo_path.exists():
            nfo_path = media_dir / 'movie.nfo'
            is_tv_show = False
            
        if not nfo_path.exists():
            return None

        try:
            tree = ET.parse(nfo_path)
            root = tree.getroot()

            tmdb_id = None
            tmdb_text = root.findtext('tmdbid')
            if tmdb_text and tmdb_text.strip().isdigit():
                tmdb_id = int(tmdb_text.strip())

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
            rating_text = root.findtext('rating')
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

            poster_url = root.findtext('thumb')
            fanart_url = root.findtext('fanart')
            imdb_id = root.findtext('imdbid')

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
    
    def _is_series_directory(self, media_dir: Path) -> bool:
        """Determine if media directory is a series based on directory structure"""
        dir_path = str(media_dir).lower()
        return 'series' in dir_path
    
    def load_from_cache(self, category: str, key: str, max_age: Optional[float] = None) -> Optional[Dict]:
        """Load data from cache; entries older than `max_age` seconds count as missing."""
        cache_file = self._get_cache_path(category, key)
        if cache_file.exists():
            if max_age is not None and time.time() - cache_file.stat().st_mtime > max_age:
                return None
            try:
                with open(cache_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                print(f"Error loading cache {cache_file}: {e}")
                try:
                    cache_file.unlink()
                except Exception:
                    pass
        return None
    
    def save_to_cache(self, category: str, key: str, data: Dict):
        """Save data to cache"""
        cache_file = self._get_cache_path(category, key)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        
        try:
            tmp_file = cache_file.with_suffix(cache_file.suffix + ".tmp")
            with open(tmp_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, default=str)
            tmp_file.replace(cache_file)
        except Exception as e:
            print(f"Error saving cache {cache_file}: {e}")

    def _is_recent_miss(self, key: str) -> bool:
        """True if a lookup for `key` found nothing within cache_duration."""
        cached = self.load_from_cache('tmdb', key, max_age=self.cache_duration)
        return isinstance(cached, dict) and cached.get('miss') is True

    def _save_miss(self, key: str):
        self.save_to_cache('tmdb', key, {'miss': True})

    def search_movie_tmdb(self, title: str, year: Optional[int] = None, force_refresh: bool = False) -> Optional[Dict]:
        """Search for movie on TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"movie_{title}_{year or ''}"
        if not force_refresh:
            cached = self.load_from_cache('tmdb', cache_key)
            if cached and isinstance(cached, dict) and cached.get('id'):
                return cached
            if self._is_recent_miss(cache_key):
                return None

        try:
            movie = Movie()
            movie.api_key = 'a2cc0ff7b6400879ad0ce3cefc830838'
            raw_results = movie.search(term=title)
            try:
                results = list(raw_results) if raw_results else []
            except Exception:
                results = []
            
            # Filter by year if provided
            if year:
                filtered = [
                    r for r in results
                    if getattr(r, 'release_date', None)
                    and str(getattr(r, 'release_date')).startswith(str(year))
                ]
                if not filtered:
                    filtered = [
                        r for r in results
                        if getattr(r, 'release_date', None)
                        and str(getattr(r, 'release_date')).startswith(str(year - 1))
                    ]
                if not filtered:
                    filtered = [
                        r for r in results
                        if getattr(r, 'release_date', None)
                        and str(getattr(r, 'release_date')).startswith(str(year + 1))
                    ]
                if filtered:
                    results = filtered
            
            if results:
                result = results[0]
                movie_dict = {
                    'id': getattr(result, 'id', None),
                    'title': getattr(result, 'title', ''),
                    'release_date': getattr(result, 'release_date', ''),
                    'poster_path': getattr(result, 'poster_path', ''),
                    'backdrop_path': getattr(result, 'backdrop_path', ''),
                    'overview': getattr(result, 'overview', ''),
                    'vote_average': getattr(result, 'vote_average', 0),
                    'vote_count': getattr(result, 'vote_count', 0)
                }
                
                # Only cache valid results with a real TMDB id
                if movie_dict.get('id'):
                    self.save_to_cache('tmdb', cache_key, movie_dict)
                    return movie_dict
            self._save_miss(cache_key)
        except Exception as e:
            print(f"TMDB search error for {title}: {e}")
        
        return None
    
    def get_movie_details_tmdb(self, tmdb_id: int, force_refresh: bool = False) -> Optional[Dict]:
        """Get detailed movie info from TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"movie_details_{tmdb_id}"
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
        
        return None
    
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
            aspect_ratio=aspect_ratio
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
            tmdb_id=data.get('id'),  # Add the missing tmdb_id!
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
            
            response = requests.get(url, params=params)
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
            still_url=f"https://image.tmdb.org/t/p/w500{data.get('still_path', '')}" if data.get('still_path') else None,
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
    
    def generate_movie_nfo(self, metadata: MovieMetadata) -> str:
        """Generate Kodi-compatible movie NFO XML"""
        root = ET.Element('movie')
        
        ET.SubElement(root, 'title').text = metadata.title
        ET.SubElement(root, 'originaltitle').text = metadata.original_title
        ET.SubElement(root, 'year').text = str(metadata.year)
        ET.SubElement(root, 'plot').text = metadata.plot
        ET.SubElement(root, 'runtime').text = str(metadata.runtime)
        ET.SubElement(root, 'rating').text = str(metadata.rating)
        ET.SubElement(root, 'votes').text = str(metadata.votes)
        ET.SubElement(root, 'mpaa').text = metadata.mpaa
        
        # Genres
        for genre in metadata.genres or []:
            ET.SubElement(root, 'genre').text = genre
        
        # Countries (entries may be dicts {iso_3166_1, name} or plain strings)
        for country in metadata.countries or []:
            name = country.get('name') if isinstance(country, dict) else country
            if name:
                ET.SubElement(root, 'country').text = name
        
        # Studios (entries may be dicts {id, name} or plain strings)
        for studio in metadata.studios or []:
            name = studio.get('name') if isinstance(studio, dict) else studio
            if name:
                ET.SubElement(root, 'studio').text = name
        
        # Directors
        for director in metadata.directors or []:
            ET.SubElement(root, 'director').text = director
        
        # Writers
        for writer in metadata.writers or []:
            ET.SubElement(root, 'writer').text = writer
        
        # Cast
        for cast_member in metadata.cast or []:
            if isinstance(cast_member, dict):
                actor = ET.SubElement(root, 'actor')
                ET.SubElement(actor, 'name').text = cast_member.get('name', '')
                ET.SubElement(actor, 'role').text = cast_member.get('character', '')
                ET.SubElement(actor, 'order').text = str(cast_member.get('order', 0))
                if cast_member.get('profile_path'):
                    ET.SubElement(actor, 'thumb').text = cast_member['profile_path']
            else:
                actor = ET.SubElement(root, 'actor')
                ET.SubElement(actor, 'name').text = str(cast_member)
                ET.SubElement(actor, 'role').text = ''
                ET.SubElement(actor, 'order').text = '0'
        
        # Crew
        for crew_member in metadata.crew or []:
            if isinstance(crew_member, dict):
                crew = ET.SubElement(root, 'crew')
                ET.SubElement(crew, 'name').text = crew_member.get('name', '')
                ET.SubElement(crew, 'role').text = crew_member.get('job', '')
                ET.SubElement(crew, 'department').text = crew_member.get('department', '')
                ET.SubElement(crew, 'order').text = str(crew_member.get('order', 0))
        
        # IDs
        if metadata.imdb_id:
            ET.SubElement(root, 'imdbid').text = metadata.imdb_id
        if metadata.tmdb_id:
            ET.SubElement(root, 'tmdbid').text = str(metadata.tmdb_id)
        
        # Artwork URLs
        if metadata.poster_url:
            ET.SubElement(root, 'thumb').text = metadata.poster_url
        if metadata.fanart_url:
            ET.SubElement(root, 'fanart').text = metadata.fanart_url
        
        return self._prettify_xml(root)
    
    def generate_series_nfo(self, metadata: SeriesMetadata) -> str:
        """Generate Kodi-compatible TV series NFO XML"""
        root = ET.Element('tvshow')
        
        ET.SubElement(root, 'title').text = metadata.title
        ET.SubElement(root, 'originaltitle').text = metadata.original_title
        ET.SubElement(root, 'plot').text = metadata.plot
        ET.SubElement(root, 'rating').text = str(metadata.rating)
        ET.SubElement(root, 'votes').text = str(metadata.votes)
        ET.SubElement(root, 'mpaa').text = metadata.mpaa
        ET.SubElement(root, 'premiered').text = metadata.premiered
        if metadata.ended:
            ET.SubElement(root, 'ended').text = metadata.ended
        
        # Genres
        for genre in metadata.genres or []:
            ET.SubElement(root, 'genre').text = genre
        
        # Countries (entries may be dicts {iso_3166_1, name} or plain strings)
        for country in metadata.countries or []:
            name = country.get('name') if isinstance(country, dict) else country
            if name:
                ET.SubElement(root, 'country').text = name
        
        # Studios (entries may be dicts {id, name} or plain strings)
        for studio in metadata.studios or []:
            name = studio.get('name') if isinstance(studio, dict) else studio
            if name:
                ET.SubElement(root, 'studio').text = name
        
        # Directors
        for director in metadata.directors or []:
            ET.SubElement(root, 'director').text = director
        
        # Writers
        for writer in metadata.writers or []:
            ET.SubElement(root, 'writer').text = writer
        
        # Cast
        for cast_member in metadata.cast or []:
            actor = ET.SubElement(root, 'actor')
            ET.SubElement(actor, 'name').text = cast_member.name
            ET.SubElement(actor, 'role').text = cast_member.role
            ET.SubElement(actor, 'order').text = str(cast_member.order)
            if cast_member.thumb:
                ET.SubElement(actor, 'thumb').text = cast_member.thumb
        
        # IDs
        if metadata.imdb_id:
            ET.SubElement(root, 'imdbid').text = metadata.imdb_id
        if metadata.tmdb_id:
            ET.SubElement(root, 'tmdbid').text = str(metadata.tmdb_id)
        
        # Artwork URLs
        if metadata.poster_url:
            ET.SubElement(root, 'thumb').text = metadata.poster_url
        if metadata.fanart_url:
            ET.SubElement(root, 'fanart').text = metadata.fanart_url
        
        return self._prettify_xml(root)
    
    def _prettify_xml(self, element: ET.Element) -> str:
        """Pretty print XML"""
        from xml.dom import minidom
        rough_string = ET.tostring(element, 'utf-8')
        reparsed = minidom.parseString(rough_string)
        return reparsed.toprettyxml(indent="  ")
    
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
            plot="No description available.",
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
            plot="No description available.",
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
            if cached and cached.get('id'):
                tmdb_id = cached['id']
            elif not force_refresh and self._is_recent_miss(cache_key):
                return None
            else:
                # Search for series
                from tmdbv3api import TV
                tv = TV()
                search_results = tv.search(title)

                # Convert to list if it's an AsObj
                results = list(search_results) if hasattr(search_results, '__iter__') else []

                # Filter by year if provided
                if year:
                    results = [r for r in results if hasattr(r, 'first_air_date') and getattr(r, 'first_air_date', '').startswith(str(year))]

                tmdb_id = getattr(results[0], 'id', None) if results else None
                if not tmdb_id:
                    self._save_miss(cache_key)
                    return None
                self.save_to_cache('tmdb', cache_key, {'id': tmdb_id})

            details_data = self._fetch_series_tmdb_data(tmdb_id)
            if not details_data:
                return None
            return self._parse_tmdb_series(details_data)
        except Exception as e:
            print(f"TMDB series search error for {title}: {e}")
            return None
    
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
                print(f"Downloaded {save_path.name}")
                return True
            else:
                print(f"Failed to download {url}: {response.status_code}")
                return False
        except Exception as e:
            print(f"Error downloading image {url}: {e}")
            return False
    
    def save_metadata(self, metadata, media_path: str) -> bool:
        """Save metadata to NFO file and download images"""
        media_dir = Path(media_path)
        
        try:
            # Generate NFO file based on metadata type
            if isinstance(metadata, SeriesMetadata):
                nfo_content = self.generate_series_nfo(metadata)
                nfo_path = media_dir / "tvshow.nfo"
            else:
                nfo_content = self.generate_movie_nfo(metadata)
                nfo_path = media_dir / "movie.nfo"
            
            # Write NFO file (overwrite if exists)
            with open(nfo_path, 'w', encoding='utf-8') as f:
                f.write(nfo_content)
            print(f"Saved NFO: {nfo_path}")
            
            # Create .fallback flag file if this is fallback metadata
            if hasattr(metadata, 'poster_url') and metadata.poster_url == '/static/images/no_poster.jpg':
                fallback_file = media_dir / ".fallback"
                from datetime import datetime
                fallback_file.write_text(datetime.now().isoformat(), encoding='utf-8')
                print(f"Created fallback flag: {fallback_file}")
            
            # Download poster (skip for fallback metadata)
            if metadata.poster_url and not metadata.poster_url.startswith('/static/images/'):
                poster_path = media_dir / "poster.jpg"
                if self.download_image(metadata.poster_url, poster_path):
                    print(f"Downloaded poster: {poster_path}")
            # Note: For fallback metadata, we reference /static/images/no_poster.jpg directly
            # No need to copy the file to media folder
            
            # Download fanart (skip for fallback metadata)
            if metadata.fanart_url and not metadata.fanart_url.startswith('/static/images/'):
                fanart_path = media_dir / "fanart.jpg"
                if self.download_image(metadata.fanart_url, fanart_path):
                    print(f"Downloaded fanart: {fanart_path}")
            
            return True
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
        if cached:
            return cached

        try:
            import requests
            url = f'https://api.themoviedb.org/3/person/{person_id}/movie_credits'
            params = {
                'api_key': self.tmdb.api_key,
                'language': 'en-US',
            }
            response = requests.get(url, params=params)
            if response.status_code != 200:
                print(f"TMDB person movie_credits API error for {person_id}: {response.status_code}")
                return []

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
            return []

    def _discover(self, kind: str, params: Dict, cache_key: str) -> List[Dict]:
        """Run a TMDB /discover/{movie|tv} query with caching.

        Returns up to 20 simplified entries sorted by TMDB popularity desc.
        `kind` must be 'movie' or 'tv'. Results are cached under `cache_key`.
        Used to power similar-by-company / similar-by-country lookups.
        """
        if not self.tmdb:
            return []
        cached = self.load_from_cache('tmdb', cache_key)
        if cached is not None:
            return cached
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
                return []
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
                        'release_date': r.get('release_date', ''),
                        'poster_path': r.get('poster_path'),
                        'popularity': r.get('popularity', 0) or 0,
                    })
                else:
                    out.append({
                        'id': r.get('id'),
                        'title': r.get('name') or r.get('original_name') or '',
                        'release_date': r.get('first_air_date', ''),
                        'poster_path': r.get('poster_path'),
                        'popularity': r.get('popularity', 0) or 0,
                    })
            self.save_to_cache('tmdb', cache_key, out)
            return out
        except Exception as e:
            print(f"TMDB discover/{kind} failed ({cache_key}): {e}")
            return []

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

    def get_similar_movies(self, tmdb_id: int) -> List[Dict]:
        """Get similar movies from TMDB API with caching"""
        if not self.tmdb:
            return []
        
        cache_key = f"similar_movies_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            return cached
        
        try:
            import requests
            url = f'https://api.themoviedb.org/3/movie/{tmdb_id}/similar'
            params = {
                'api_key': self.tmdb.api_key,
                'language': 'en-US',
                'page': 1
            }
            
            response = requests.get(url, params=params)
            if response.status_code == 200:
                data = response.json()
                results = data.get('results', [])
                
                # Parse and simplify the results
                similar_movies = []
                for movie in results[:20]:  # Limit to 20 results
                    movie_data = {
                        'id': movie.get('id'),
                        'title': movie.get('title', ''),
                        'release_date': movie.get('release_date', ''),
                        'overview': movie.get('overview', ''),
                        'vote_average': movie.get('vote_average', 0),
                        'vote_count': movie.get('vote_count', 0),
                        'poster_path': movie.get('poster_path'),
                        'backdrop_path': movie.get('backdrop_path')
                    }
                    similar_movies.append(movie_data)
                
                self.save_to_cache('tmdb', cache_key, similar_movies)
                return similar_movies
            else:
                print(f"TMDB similar movies API error for {tmdb_id}: {response.status_code}")
                
        except Exception as e:
            print(f"TMDB similar movies error for {tmdb_id}: {e}")
        
        return []
    
    def get_similar_series(self, tmdb_id: int) -> List[Dict]:
        """Get similar TV series from TMDB API with caching"""
        if not self.tmdb:
            return []
        
        cache_key = f"similar_series_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            return cached
        
        try:
            import requests
            url = f'https://api.themoviedb.org/3/tv/{tmdb_id}/similar'
            params = {
                'api_key': self.tmdb.api_key,
                'language': 'en-US',
                'page': 1
            }
            
            response = requests.get(url, params=params)
            if response.status_code == 200:
                data = response.json()
                results = data.get('results', [])
                
                # Parse and simplify the results
                similar_series = []
                for series in results[:20]:  # Limit to 20 results
                    series_data = {
                        'id': series.get('id'),
                        'name': series.get('name', ''),
                        'first_air_date': series.get('first_air_date', ''),
                        'overview': series.get('overview', ''),
                        'vote_average': series.get('vote_average', 0),
                        'vote_count': series.get('vote_count', 0),
                        'poster_path': series.get('poster_path'),
                        'backdrop_path': series.get('backdrop_path')
                    }
                    similar_series.append(series_data)
                
                self.save_to_cache('tmdb', cache_key, similar_series)
                return similar_series
            else:
                print(f"TMDB similar series API error for {tmdb_id}: {response.status_code}")
                
        except Exception as e:
            print(f"TMDB similar series error for {tmdb_id}: {e}")
        
        return []
