#!/usr/bin/env python3
"""
Media Library Crawler
Scans media directories for video files and extracts metadata
"""

import os
import re
import json
import yaml
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, asdict
from datetime import datetime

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
    metadata_file: Optional[str] = None
    poster_file: Optional[str] = None
    fanart_file: Optional[str] = None

class MediaCrawler:
    """Crawls media directories and discovers video files"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.video_formats = self.config['video_formats']
        self.subtitle_formats = self.config['subtitle_formats']
        self.media_root = Path(self.config['server']['media_root'])
        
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
        
        # Check for series pattern: S01E01, 1x01, S01EP01, etc.
        series_patterns = [
            r'(.*?)[\s._-]+S(\d{1,2})E(\d{1,2})[\s._-]*',
            r'(.*?)[\s._-]+S(\d{1,2})EP(\d{1,2})[\s._-]*',  # Added S01EP01 pattern
            r'(.*?)[\s._-]+(\d{1,2})x(\d{1,2})[\s._-]*',
            r'(.*?)[\s._-]+Season\s*(\d{1,2})[\s._-]+Episode\s*(\d{1,2})[\s._-]*',
        ]
        
        for pattern in series_patterns:
            match = re.match(pattern, name, re.IGNORECASE)
            if match:
                title = match.group(1).strip(' ._-')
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
    
    def scan_directory(self, directory: Path) -> List[MediaItem]:
        """Scan a directory for media items (looks for movies/ and series/ subdirectories)"""
        media_items = []
        
        if not directory.exists():
            print(f"Directory {directory} does not exist")
            return media_items
        
        # Get existing media to detect deletions
        existing_items = set()
        if hasattr(self, '_previous_media_items'):
            existing_items = {item.path for item in self._previous_media_items}
        
        # Check for movies/ and series/ subdirectories
        movies_dir = directory / "movies"
        series_dir = directory / "series"
        
        # Scan movies directory
        if movies_dir.exists():
            for item_path in movies_dir.iterdir():
                if not item_path.is_dir():
                    continue
                
                media_item = self.scan_media_directory(item_path)
                if media_item:
                    media_items.append(media_item)
                    # Check if this is a new item
                    if media_item.path not in existing_items:
                        self.emit_status(f'New media found: {media_item.title} ({media_item.year})')
        
        # Scan series directory
        if series_dir.exists():
            for item_path in series_dir.iterdir():
                if not item_path.is_dir():
                    continue
                
                media_item = self.scan_media_directory(item_path)
                if media_item:
                    media_items.append(media_item)
                    # Check if this is a new item
                    if media_item.path not in existing_items:
                        self.emit_status(f'New media found: {media_item.title} ({media_item.year})')
        
        # Check for deletions
        if hasattr(self, '_previous_media_items'):
            for old_item in self._previous_media_items:
                if old_item.path not in {item.path for item in media_items}:
                    self.emit_status(f'Media deleted: {old_item.title} ({old_item.year})')
        
        # Store current items for next comparison
        self._previous_media_items = media_items
        
        return media_items
    
    def scan_media_directory(self, directory: Path) -> Optional[MediaItem]:
        """Scan a single media directory and create MediaItem"""
        video_files = []
        subtitle_files = []
        
        # Find video and subtitle files
        for file_path in directory.rglob('*'):
            if file_path.is_file():
                if self.is_video_file(file_path.name):
                    video_file = self.create_video_file(file_path)
                    if video_file:
                        video_files.append(video_file)
                elif self.is_subtitle_file(file_path.name):
                    subtitle_files.append(str(file_path))
        
        if not video_files:
            return None

        # Prefer folder name as the media item's title/year when available.
        folder_name = directory.name
        folder_title = None
        folder_year = None
        m_folder_year = re.match(r'(.+?)\s*\((\d{4})\)\s*$', folder_name)
        if m_folder_year:
            folder_title = m_folder_year.group(1).strip()
            try:
                folder_year = int(m_folder_year.group(2))
            except Exception:
                folder_year = None

        added_at_file = directory / ".added_at"
        added_at = None
        try:
            if added_at_file.exists():
                added_at = added_at_file.read_text(encoding='utf-8').strip() or None
            if not added_at:
                added_at = datetime.now().isoformat()
                added_at_file.write_text(added_at, encoding='utf-8')
        except Exception:
            added_at = datetime.now().isoformat()
        
        # Determine media type and title.
        # Directory structure takes priority over filename parsing
        # If in /series/ folder, it's definitely a series regardless of filename patterns
        is_in_series_folder = '/series/' in str(directory).lower()
        
        # Only treat as series if in series folder OR filenames contain series patterns
        # This avoids misclassifying movies with samples/extras as TV series.
        first_video = video_files[0]
        parsed_title, parsed_year, parsed_is_series, parsed_season, parsed_episode = self.parse_filename(first_video.filename)
        title = folder_title or parsed_title
        year = folder_year or parsed_year
        
        # Check if any video files have series patterns
        has_series_pattern = any(self.parse_filename(vf.filename)[2] for vf in video_files)
        
        # Priority: Directory structure > filename patterns
        is_series = is_in_series_folder or bool(parsed_is_series) or has_series_pattern

        # Update video files with parsed info
        # Files with SxxExx patterns keep their parsed season/episode.
        # Files without patterns (or in subdirectories) are assigned to
        # season 0 ("Extras") with sequential episode numbers.
        sorted_videos = sorted(video_files, key=lambda v: v.filename.lower())
        extras_idx = 0
        for idx, video in enumerate(sorted_videos, start=1):
            _, v_year, v_is_series, v_season, v_episode = self.parse_filename(video.filename)
            video.title = title
            video.year = v_year or year
            video.is_series = bool(v_is_series) or is_series
            if is_series:
                has_pattern = v_season is not None and v_episode is not None
                is_in_subdir = str(Path(video.path).parent) != str(directory)
                if has_pattern and not is_in_subdir:
                    video.season = v_season
                    video.episode = v_episode
                elif has_series_pattern or is_in_subdir:
                    extras_idx += 1
                    video.season = 0
                    video.episode = extras_idx
                else:
                    video.season = 1
                    video.episode = idx
            else:
                video.season = None
                video.episode = None

        # Keep original list reference but ensure it contains the sorted videos
        video_files = sorted_videos
        
        # Check for existing metadata and poster files
        metadata_file = directory / "movie.nfo" if not is_series else directory / "tvshow.nfo"
        if not metadata_file.exists():
            metadata_file = None
        
        poster_file = None
        fanart_file = None
        for ext in ['.jpg', '.jpeg', '.png']:
            poster_candidate = directory / f"poster{ext}"
            if poster_candidate.exists():
                poster_file = str(poster_candidate)
                break
            
            fanart_candidate = directory / f"fanart{ext}"
            if fanart_candidate.exists():
                fanart_file = str(fanart_candidate)
                break
        
        return MediaItem(
            title=title,
            year=year,
            is_series=is_series,
            path=str(directory),
            video_files=video_files,
            subtitle_files=subtitle_files,
            added_at=added_at,
            metadata_file=metadata_file,
            poster_file=poster_file,
            fanart_file=fanart_file
        )
    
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
        media_items = self.scan_directory(self.media_root)
        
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
