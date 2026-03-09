#!/usr/bin/env python3
"""
Static HTML Generator
Generates HTML pages from media data using Jinja2 templates
"""

import os
import yaml
import json
import shutil
from pathlib import Path
from typing import Dict, List, Any, Optional
from jinja2 import Environment, FileSystemLoader, select_autoescape
from datetime import datetime

# Import components
from crawler import MediaCrawler, MediaItem
from metadata import MetadataManager
from user_manager import UserManager

class HTMLGenerator:
    """Generates static HTML pages for the media library"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        # Root director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
        self.output_root = Path('.')
        self.templates_dir = Path('templates')
        self.static_dir = Path('static')
        
        # Initialize components
        self.metadata_manager = MetadataManager(config_path)
        self.user_manager = UserManager(config_path)
        self.crawler = MediaCrawler(config_path)
        
        print(f"HTML Generator initialized with output root: {self.output_root}")
        
        # Setup Jinja2 environment
        self.jinja_env = Environment(
            loader=FileSystemLoader(self.templates_dir),
            autoescape=select_autoescape(['html', 'xml'])
        )
        
        # Add custom filters
        self.jinja_env.filters['format_time'] = self.format_time_filter
    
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
    
    def copy_static_files(self):
        """Copy static files to output director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
        static_output = self.output_root / 'static'
        
        # Create static director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
        if not static_output.exists():
            print(f"Creating static director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
            static_output.mkdir(parents=True, exist_ok=True)
        
        # Create subdirector": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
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
            print(f"Warning: Static director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
        
        print(f"Static files ready in {static_output}")
    
    def load_media_data(self) -> Dict[str, Any]:
        """Load and process all media data"""
        print("Loading media data...")
        
        # Get media items
        media_items = self.crawler.get_media_library()
        all_genres = set()
        all_years = set()
        processed_items = []
        
        # Load user progress
        progress_data = self.user_manager.get_all_progress()
        
        for item in media_items:
            print(f"Processing: {item.title}")
            
            # Get metadata
            metadata = None
            if not item.is_series:
                # Use clean title for TMDB search
                clean_title = item.title
                metadata = self.metadata_manager.create_movie_metadata(clean_title, item.year)
            else:
                metadata = self.metadata_manager.create_series_metadata(item.title)
            
            # Save metadata if found
            if metadata:
                self.metadata_manager.save_metadata(item.path, metadata, item.is_series)
            
            # Process media item
            processed_item = self.process_media_item(item, metadata, progress_data)
            processed_items.append(processed_item)
            
            # Collect genres and years
            if metadata:
                genres = getattr(metadata, 'genres', [])
                if isinstance(genres, list):
                    all_genres.update(genres)
                elif isinstance(genres, dict):
                    all_genres.update(genres.keys())
                
                year = getattr(metadata, 'year', None)
                if year:
                    all_years.add(year)
        
        # Sort items by title
        processed_items.sort(key=lambda x: x['title'])
        
        return {
            'media_items': processed_items,
            'genres': sorted(list(all_genres)),
            'years': sorted(list(all_years), reverse=True)
        }
    
    def load_user_progress(self) -> Dict[str, Any]:
        """Load user progress data"""
        return self.user_manager.load_all_progress()
    
    def process_media_item(self, item: MediaItem, metadata, progress_data: Dict) -> Dict[str, Any]:
        """Process a media item into template data"""
        item_id = os.path.basename(item.path)
        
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
            # Use TMDB poster URL as fallback
            poster_url = f"https://image.tmdb.org/t/p/w500{metadata.poster_url}"
        else:
            # Use placeholder if no poster available
            poster_url = "/static/images/no-poster.jpg"
        
        # Build item data
        processed = {
            'id': item_id,
            'title': item.title,
            'year': item.year,
            'type': 'series' if item.is_series else 'movie',
            'poster_url': poster_url,
            'rating': getattr(metadata, 'rating', 0) if metadata else 0,
            'genres': getattr(metadata, 'genres', []) if metadata else [],
            'description': getattr(metadata, 'plot', '') if metadata else '',
            'director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
            'runtime': getattr(metadata, 'runtime', 0) if metadata else 0,
            'cast': getattr(metadata, 'cast', []) if metadata else [],
            'watched': watched,
            'progress_percent': progress_percent,
            'resume_position': resume_position,
            'video_files': [
                {
                    'filename': vf.filename,
                    'path': "/" + os.path.relpath(vf.path, self.output_root).replace(os.sep, "/"),
                    'size': vf.size,
                    'format': vf.format
                }
                for vf in item.video_files
            ],
            'subtitle_files': [
                "/" + os.path.relpath(sub, self.output_root).replace(os.sep, "/")
                for sub in item.subtitle_files
            ]
        }
        
        # Add series-specific info
        if item.is_series:
            processed['episodes'] = []
            for video_file in item.video_files:
                if video_file.season and video_file.episode:
                    episode_data = {
                        'season': video_file.season,
                        'episode': video_file.episode,
                        'title': f"S{video_file.season:02d}E{video_file.episode:02d}",
                        'path': "/" + os.path.relpath(video_file.path, self.output_root).replace(os.sep, "/"),
                        'filename': video_file.filename
                    }
                    processed['episodes'].append(episode_data)
        
        return processed
    
    def generate_index_page(self, media_data: Dict[str, Any]):
        """Generate main index page"""
        template = self.jinja_env.get_template('index.html')
        
        # Get recent items (last 5 modified)
        recent_items = sorted(
            media_data['media_items'], 
            key=lambda x: x.get('last_modified', 0), 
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
            page_title="Media Library"
        )
        
        with open(self.output_root / 'index.html', 'w', encoding='utf-8') as f:
            f.write(html)
        print("Generated: index.html")
    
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
            page_type="movies"
        )
        
        with open(self.output_root / 'movies.html', 'w', encoding='utf-8') as f:
            f.write(html)
        print("Generated: movies.html")
    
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
            page_type="series"
        )
        
        with open(self.output_root / 'series.html', 'w', encoding='utf-8') as f:
            f.write(html)
        print("Generated: series.html")
    
    def generate_media_pages(self, media_data: Dict[str, Any]):
        """Generate individual media pages in their respective media folders"""
        template = self.jinja_env.get_template('player.html')
        
        for item in media_data['media_items']:
            # Create HTML in media folder, not separate folder
            media_dir = Path('media') / item['id']
            page_path = media_dir / 'index.html'
            
            html = template.render(
                media_id=item['id'],
                title=item['title'],
                year=item['year'],
                type=item['type'],
                poster_url=item['poster_url'],
                rating=item['rating'],
                genres=item['genres'],
                description=item['description'],
                director": getattr(metadata, "directors", [""])[0] if getattr(metadata, "directors", []) else "",
                runtime=item['runtime'],
                cast=item['cast'],
                watched=item['watched'],
                progress_percent=item['progress_percent'],
                resume_position=item['resume_position'],
                video_files=item['video_files'],
                subtitle_files=item['subtitle_files'],
                episodes=item.get('episodes', [])
            )
            
            # Write to media folder
            with open(page_path, 'w', encoding='utf-8') as f:
                f.write(html)
            print(f"Generated: {page_path}")
    
    def generate_api_data(self, media_data: Dict[str, Any]):
        """Generate API data for JavaScript"""
        api_dir = self.output_root / 'api'
        api_dir.mkdir(exist_ok=True)
        
        # Generate individual media files
        for item in media_data['media_items']:
            api_file = api_dir / f"media/{item['id']}.json"
            api_file.parent.mkdir(parents=True, exist_ok=True)
            
            with open(api_file, 'w', encoding='utf-8') as f:
                json.dump(item, f, indent=2)
        
        print("Generated API data: output/api")
    
    def generate_all(self):
        """Generate all HTML pages"""
        print("Starting HTML generation...")
        
        # Load media data
        media_data = self.load_media_data()
        
        # Copy static files
        self.copy_static_files()
        
        # Generate pages
        print("Generating pages...")
        self.generate_index_page(media_data)
        self.generate_movies_page(media_data)
        self.generate_series_page(media_data)
        self.generate_media_pages(media_data)
        self.generate_api_data(media_data)
        
        print("HTML generation complete!")

if __name__ == "__main__":
    # Test HTML generation
    generator = HTMLGenerator()
    generator.generate_all()
