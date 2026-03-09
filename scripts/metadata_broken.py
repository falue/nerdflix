#!/usr/bin/env python3
"""
Metadata Management System
Handles NFO XML generation and TMDB API integration
"""

import os
import xml.etree.ElementTree as ET
from xml.dom import minidom
import requests
import json
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, asdict
from datetime import datetime
import time
import urllib.request
import yaml

try:
    from tmdbv3api import TMDb, Movie, TV
    from tmdbv3api.exceptions import TMDbException
    TMDB_AVAILABLE = True
except ImportError:
    TMDB_AVAILABLE = False

@dataclass
class CastMember:
    name: str
    role: str
    order: int
    thumb: Optional[str] = None

@dataclass
class CrewMember:
    name: str
    role: str
    thumb: Optional[str] = None

@dataclass
class MovieMetadata:
    title: str
    original_title: str
    year: int
    plot: str
    runtime: int
    rating: float
    votes: int
    mpaa: str
    genres: List[str]
    countries: List[str]
    studios: List[str]
    directors: List[str]
    writers: List[str]
    cast: List[CastMember]
    crew: List[CrewMember]
    poster_url: Optional[str] = None
    fanart_url: Optional[str] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None

@dataclass
class EpisodeMetadata:
    season: int
    episode: int
    title: str
    plot: str
    runtime: int
    rating: float
    air_date: str
    director: str
    writer: str
    guest_stars: List[str]

@dataclass
class SeriesMetadata:
    title: str
    original_title: str
    plot: str
    rating: float
    votes: int
    mpaa: str
    genres: List[str]
    countries: List[str]
    studios: List[str]
    directors: List[str]
    writers: List[str]
    cast: List[CastMember]
    crew: List[CrewMember]
    premiered: str
    ended: Optional[str]
    status: str
    network: str
    poster_url: Optional[str] = None
    fanart_url: Optional[str] = None
    imdb_id: Optional[str] = None
    tmdb_id: Optional[int] = None
    episodes: List[EpisodeMetadata] = None

class MetadataManager:
    """Manages metadata fetching and NFO file generation"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.tmdb_config = self.config.get('tmdb', {})
        self.cache_root = Path(self.config['server']['cache_root'])
        self.cache_duration = self.config['metadata']['cache_duration']
        
        # Initialize TMDB if available
        self.tmdb = None
        if TMDB_AVAILABLE and self.tmdb_config.get('api_key'):
            try:
                self.tmdb = TMDb()
                self.tmdb.api_key = self.tmdb_config['api_key']
                self.tmdb.language = self.tmdb_config.get('language', 'en')
                print("TMDB initialized successfully")
            except TMDbException as e:
                print(f"TMDB initialization error: {e}")
                self.tmdb = None
        else:
            print("Warning: TMDB not available or API key not configured")
    
    def get_cache_path(self, cache_type: str, identifier: str) -> Path:
        """Get cache file path for metadata"""
        cache_dir = self.cache_root / cache_type
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir / f"{identifier}.json"
    
    def is_cache_valid(self, cache_path: Path) -> bool:
        """Check if cache file is still valid"""
        if not cache_path.exists():
            return False
        
        file_age = time.time() - cache_path.stat().st_mtime
        return file_age < self.cache_duration
    
    def load_from_cache(self, cache_type: str, identifier: str) -> Optional[Dict]:
        """Load metadata from cache"""
        cache_path = self.get_cache_path(cache_type, identifier)
        if self.is_cache_valid(cache_path):
            try:
                with open(cache_path, 'r') as f:
                    return json.load(f)
            except Exception as e:
                print(f"Error loading cache {cache_path}: {e}")
        return None
    
    def save_to_cache(self, cache_type: str, identifier: str, data: Dict):
        """Save metadata to cache"""
        cache_path = self.get_cache_path(cache_type, identifier)
        try:
            with open(cache_path, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"Error saving cache {cache_path}: {e}")
    
    def search_movie_tmdb(self, title: str, year: Optional[int] = None) -> Optional[Dict]:
        """Search for movie on TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"movie_{title}_{year or ''}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            return cached
        
        try:
            movie = Movie()
            results = movie.search(title)
            
            # Filter by year if provided
            if year and results:
                filtered_results = [
                    r for r in results 
                    if r.release_date and r.release_date.startswith(str(year))
                ]
                if filtered_results:
                    results = filtered_results
            
            if results:
                movie_data = results[0]  # Take first result
                # Convert to dict for caching (handle AsObj objects)
                movie_dict = {
                    'id': getattr(movie_data, 'id', None),
                    'title': getattr(movie_data, 'title', ''),
                    'release_date': getattr(movie_data, 'release_date', ''),
                    'poster_path': getattr(movie_data, 'poster_path', ''),
                    'backdrop_path': getattr(movie_data, 'backdrop_path', ''),
                    'overview': getattr(movie_data, 'overview', ''),
                    'vote_average': getattr(movie_data, 'vote_average', 0),
                    'genre_ids': getattr(movie_data, 'genre_ids', [])
                }
                self.save_to_cache('tmdb', cache_key, movie_dict)
                return movie_dict
        except Exception as e:
            print(f"TMDB search error for {title}: {e}")
        
        return None
    
    def search_series_tmdb(self, title: str) -> Optional[Dict]:
        """Search for TV series on TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"series_{title}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            return cached
        
        try:
            search = self.tmdb.Search()
            results = search.tv(query=title)
            
            if results['results']:
                series_data = results['results'][0]  # Take first result
                self.save_to_cache('tmdb', cache_key, series_data)
                return series_data
        except Exception as e:
            print(f"TMDB search error for {title}: {e}")
        
        return None
    
    def get_movie_details_tmdb(self, tmdb_id: int) -> Optional[Dict]:
        """Get detailed movie info from TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"movie_details_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            return cached
        
        try:
            movie = Movie()
            details = movie.details(tmdb_id)
            credits = movie.credits(tmdb_id)
            
            # Convert AsObj to dict for caching
            details_dict = {}
            if hasattr(details, '__dict__'):
                # Convert AsObj to regular dict
                for attr in ['id', 'title', 'original_title', 'release_date', 'poster_path', 
                              'backdrop_path', 'overview', 'vote_average', 'vote_count', 'runtime']:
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
    
    def get_series_details_tmdb(self, tmdb_id: int) -> Optional[Dict]:
        """Get detailed series info from TMDB"""
        if not self.tmdb:
            return None
        
        cache_key = f"series_details_{tmdb_id}"
        cached = self.load_from_cache('tmdb', cache_key)
        if cached:
            return cached
        
        try:
            series = self.tmdb.TV(tmdb_id)
            details = series.info()
            credits = series.credits()
            
            details['credits'] = credits
            self.save_to_cache('tmdb', cache_key, details)
            return details
        except Exception as e:
            print(f"TMDB details error for {tmdb_id}: {e}")
        
        return None
    
    def create_movie_metadata(self, title: str, year: Optional[int] = None) -> MovieMetadata:
        """Create movie metadata, fetching from TMDB if available"""
        # Try to fetch from TMDB
        tmdb_data = None
        if self.tmdb:
            search_result = self.search_movie_tmdb(title, year)
            if search_result:
                tmdb_data = self.get_movie_details_tmdb(search_result['id'])
        
        if tmdb_data:
            return self._parse_tmdb_movie(tmdb_data)
        else:
            # Fallback to basic metadata
            return MovieMetadata(
                title=title,
                original_title=title,
                year=year or datetime.now().year,
                plot=f"No description available for {title}",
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
                crew=[]
            )
    
    def create_series_metadata(self, title: str) -> SeriesMetadata:
        """Create series metadata, fetching from TMDB if available"""
        # Try to fetch from TMDB
        tmdb_data = None
        if self.tmdb:
            search_result = self.search_series_tmdb(title)
            if search_result:
                tmdb_data = self.get_series_details_tmdb(search_result['id'])
        
        if tmdb_data:
            return self._parse_tmdb_series(tmdb_data)
        else:
            # Fallback to basic metadata
            return SeriesMetadata(
                title=title,
                original_title=title,
                plot=f"No description available for {title}",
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
                premiered="",
                ended=None,
                status="Unknown",
                network="Unknown"
            )
    
    def _parse_tmdb_movie(self, data: Dict) -> MovieMetadata:
        """Parse TMDB movie data into MovieMetadata"""
        # Handle credits safely
        credits = data.get('credits', {})
        cast_data = []
        director_data = []
        crew_data = []
        
        try:
            if isinstance(credits, dict):
                # Parse cast - now it's a list of dicts
                cast_list = credits.get('cast', [])
                if isinstance(cast_list, list):
                    for cast_member in cast_list[:10]:  # Top 10 cast members
                        if isinstance(cast_member, dict):
                            cast_data.append(cast_member)
                
                # Parse crew for directors
                crew_list = credits.get('crew', [])
                if isinstance(crew_list, list):
                    for crew_member in crew_list:
                        if isinstance(crew_member, dict) and crew_member.get('job') == 'Director':
                            director_data.append(crew_member.get('name', ''))
                        
                # Parse crew for production designers
                for crew_member in crew_list:
                    if isinstance(crew_member, dict) and crew_member.get('job') == 'Production Design':
                        crew_data.append(crew_member)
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
        
        return MovieMetadata(
            title=data.get('title', ''),
            original_title=data.get('original_title', ''),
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
            tmdb_id=data.get('id')
        )
    
    def _parse_tmdb_series(self, data: Dict) -> SeriesMetadata:
        """Parse TMDB series data into SeriesMetadata"""
        credits = data.get('credits', {})
        cast_data = credits.get('cast', [])[:10]  # Top 10 cast members
        crew_data = credits.get('crew', [])
        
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
        
        return SeriesMetadata(
            title=data.get('name', ''),
            original_title=data.get('original_name', ''),
            plot=data.get('overview', ''),
            rating=data.get('vote_average', 0.0),
            votes=data.get('vote_count', 0),
            mpaa=self._get_mpaa_rating(data),
            genres=[genre['name'] for genre in data.get('genres', [])],
            countries=[country['name'] for country in data.get('production_countries', [])],
            studios=[studio['name'] for studio in data.get('production_companies', [])],
            directors=directors,
            writers=writers,
            cast=cast,
            crew=[],
            premiered=data.get('first_air_date', ''),
            ended=data.get('last_air_date'),
            status=data.get('status', 'Unknown'),
            network=', '.join([net['name'] for net in data.get('networks', [])]),
            poster_url=f"https://image.tmdb.org/t/p/w500{data['poster_path']}" if data.get('poster_path') else None,
            fanart_url=f"https://image.tmdb.org/t/p/original{data['backdrop_path']}" if data.get('backdrop_path') else None,
            imdb_id=data.get('imdb_id'),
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
        for genre in metadata.genres:
            ET.SubElement(root, 'genre').text = genre
        
        # Countries
        for country in metadata.countries:
            ET.SubElement(root, 'country').text = country
        
        # Studios
        for studio in metadata.studios:
            ET.SubElement(root, 'studio').text = studio
        
        # Directors
        for director in metadata.directors:
            ET.SubElement(root, 'director').text = director
        
        # Writers
        for writer in metadata.writers:
            ET.SubElement(root, 'writer').text = writer
        
        # Cast
        # Cast
        for cast_member in metadata.cast:
            if isinstance(cast_member, dict):
                actor = ET.SubElement(root, 'actor')
                ET.SubElement(actor, 'name').text = cast_member.get('name', '')
                ET.SubElement(actor, 'role').text = cast_member.get('character', '')
                ET.SubElement(actor, 'order').text = str(cast_member.get('order', 0))
        
        # Crew
        for crew_member in metadata.crew:
            if isinstance(crew_member, dict):
                crew = ET.SubElement(root, 'crew')
                ET.SubElement(crew, 'name').text = crew_member.get('name', '')
                ET.SubElement(crew, 'role').text = crew_member.get('job', '')
                ET.SubElement(crew, 'department').text = crew_member.get('department', '')
                ET.SubElement(crew, 'order').text = str(crew_member.get('order', 0))                if cast_member.get('profile_path'):
                    ET.SubElement(actor, 'thumb').text = cast_member['profile_path']
            else:
                actor = ET.SubElement(root, 'actor')
                ET.SubElement(actor, 'name').text = str(cast_member)
                ET.SubElement(actor, 'role').text = ''
                ET.SubElement(actor, 'order').text = '0'        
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
        ET.SubElement(root, 'status').text = metadata.status
        ET.SubElement(root, 'studio').text = metadata.network
        
        # Genres
        for genre in metadata.genres:
            ET.SubElement(root, 'genre').text = genre
        
        # Countries
        for country in metadata.countries:
            ET.SubElement(root, 'country').text = country
        
        # Directors
        for director in metadata.directors:
            ET.SubElement(root, 'director').text = director
        
        # Writers
        for writer in metadata.writers:
            ET.SubElement(root, 'writer').text = writer
        
        # Cast
        for cast_member in metadata.cast:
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
    
    def _prettify_xml(self, elem: ET.Element) -> str:
        """Pretty print XML"""
        rough_string = ET.tostring(elem, 'unicode')
        reparsed = minidom.parseString(rough_string)
        return reparsed.toprettyxml(indent="  ")
    
    def download_poster(self, poster_path: str, media_dir: Path) -> Optional[str]:
        """Download poster image to media directory"""
        if not poster_path:
            return None
        
        try:
            # TMDB image base URL
            base_url = "https://image.tmdb.org/t/p/w500"
            poster_url = f"{base_url}{poster_path}"
            
            # Download poster
            poster_file = media_dir / "poster.jpg"
            urllib.request.urlretrieve(poster_url, poster_file)
            print(f"Downloaded poster: {poster_file}")
            return str(poster_file)
        except Exception as e:
            print(f"Error downloading poster: {e}")
            return None
    
    def download_fanart(self, backdrop_path: str, media_dir: Path) -> Optional[str]:
        """Download fanart image to media directory"""
        if not backdrop_path:
            return None
        
        try:
            # TMDB image base URL
            base_url = "https://image.tmdb.org/t/p/w1280"
            fanart_url = f"{base_url}{backdrop_path}"
            
            # Download fanart
            fanart_file = media_dir / "fanart.jpg"
            urllib.request.urlretrieve(fanart_url, fanart_file)
            print(f"Downloaded fanart: {fanart_file}")
            return str(fanart_file)
        except Exception as e:
            print(f"Error downloading fanart: {e}")
            return None

    def save_metadata(self, media_path: str, metadata, is_series: bool = False):
        """Save metadata as NFO file and download artwork"""
        media_dir = Path(media_path)
        nfo_filename = "tvshow.nfo" if is_series else "movie.nfo"
        nfo_path = media_dir / nfo_filename
        
        if is_series:
            nfo_content = self.generate_series_nfo(metadata)
        else:
            nfo_content = self.generate_movie_nfo(metadata)
        
        with open(nfo_path, 'w', encoding='utf-8') as f:
            f.write(nfo_content)
        
        print(f"Saved NFO: {nfo_path}")
        
        # Download artwork if available
        if hasattr(metadata, 'poster_url') and metadata.poster_url:
            print(f"Found poster URL: {metadata.poster_url}")
            self.download_poster(metadata.poster_url, media_dir)
        else:
            print("No poster URL found in metadata")
        
        if hasattr(metadata, 'fanart_url') and metadata.fanart_url:
            print(f"Found fanart URL: {metadata.fanart_url}")
            self.download_fanart(metadata.fanart_url, media_dir)
        else:
            print("No fanart URL found in metadata")

if __name__ == "__main__":
    # Test metadata generation
    manager = MetadataManager()
    
    # Test movie metadata
    movie_meta = manager.create_movie_metadata("The Matrix", 1999)
    print("Movie metadata created:", movie_meta.title)
    
    # Test series metadata
    series_meta = manager.create_series_metadata("Breaking Bad")
    print("Series metadata created:", series_meta.title)
