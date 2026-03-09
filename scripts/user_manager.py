#!/usr/bin/env python3
"""
User Progress Management System
Handles watching progress, ratings, and user preferences
"""

import os
import json
from pathlib import Path
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, asdict
from datetime import datetime
import yaml

@dataclass
class WatchProgress:
    """Represents watch progress for a media item"""
    media_id: str
    position: float  # seconds
    duration: float  # seconds
    percent: float   # 0-100
    last_updated: datetime
    watched: bool = False
    watch_count: int = 0

@dataclass
class UserRating:
    """Represents user rating for a media item"""
    media_id: str
    rating: int  # 1-10
    review: Optional[str] = None
    rated_at: datetime = None

@dataclass
class UserPreferences:
    """User preferences and settings"""
    auto_play_next: bool = True
    subtitle_language: str = "en"
    audio_language: str = "en"
    default_quality: str = "auto"
    continue_watching_enabled: bool = True
    watched_threshold: float = 90.0  # percent

class UserManager:
    """Manages user data and progress tracking"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.user_root = Path(self.config['server']['user_root'])
        self.current_user = "user"  # Hardcoded for now
        
        # Setup user directory
        self.user_dir = self.user_root / self.current_user
        self.user_dir.mkdir(parents=True, exist_ok=True)
        
        # Data files
        self.progress_file = self.user_dir / "progress.json"
        self.ratings_file = self.user_dir / "ratings.json"
        self.preferences_file = self.user_dir / "preferences.json"
        self.watchlist_file = self.user_dir / "watchlist.json"
        
        # Load data
        self.progress_data: Dict[str, WatchProgress] = {}
        self.ratings_data: Dict[str, UserRating] = {}
        self.preferences: UserPreferences = UserPreferences()
        self.watchlist: List[str] = []
        
        self.load_all_data()
    
    def load_all_data(self):
        """Load all user data from files"""
        self.load_progress()
        self.load_ratings()
        self.load_preferences()
        self.load_watchlist()
    
    def load_progress(self):
        """Load watch progress data"""
        if self.progress_file.exists():
            try:
                with open(self.progress_file, 'r') as f:
                    data = json.load(f)
                
                for media_id, progress_data in data.items():
                    self.progress_data[media_id] = WatchProgress(
                        media_id=media_id,
                        position=progress_data['position'],
                        duration=progress_data['duration'],
                        percent=progress_data['percent'],
                        last_updated=datetime.fromisoformat(progress_data['last_updated']),
                        watched=progress_data.get('watched', False),
                        watch_count=progress_data.get('watch_count', 0)
                    )
            except Exception as e:
                print(f"Error loading progress data: {e}")
    
    def save_progress(self):
        """Save watch progress data"""
        try:
            data = {}
            for media_id, progress in self.progress_data.items():
                data[media_id] = {
                    'position': progress.position,
                    'duration': progress.duration,
                    'percent': progress.percent,
                    'last_updated': progress.last_updated.isoformat(),
                    'watched': progress.watched,
                    'watch_count': progress.watch_count
                }
            
            with open(self.progress_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"Error saving progress data: {e}")
    
    def load_ratings(self):
        """Load user ratings data"""
        if self.ratings_file.exists():
            try:
                with open(self.ratings_file, 'r') as f:
                    data = json.load(f)
                
                for media_id, rating_data in data.items():
                    self.ratings_data[media_id] = UserRating(
                        media_id=media_id,
                        rating=rating_data['rating'],
                        review=rating_data.get('review'),
                        rated_at=datetime.fromisoformat(rating_data['rated_at']) if rating_data.get('rated_at') else None
                    )
            except Exception as e:
                print(f"Error loading ratings data: {e}")
    
    def save_ratings(self):
        """Save user ratings data"""
        try:
            data = {}
            for media_id, rating in self.ratings_data.items():
                data[media_id] = {
                    'rating': rating.rating,
                    'review': rating.review,
                    'rated_at': rating.rated_at.isoformat() if rating.rated_at else None
                }
            
            with open(self.ratings_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"Error saving ratings data: {e}")
    
    def load_preferences(self):
        """Load user preferences"""
        if self.preferences_file.exists():
            try:
                with open(self.preferences_file, 'r') as f:
                    data = json.load(f)
                
                self.preferences = UserPreferences(
                    auto_play_next=data.get('auto_play_next', True),
                    subtitle_language=data.get('subtitle_language', 'en'),
                    audio_language=data.get('audio_language', 'en'),
                    default_quality=data.get('default_quality', 'auto'),
                    continue_watching_enabled=data.get('continue_watching_enabled', True),
                    watched_threshold=data.get('watched_threshold', 90.0)
                )
            except Exception as e:
                print(f"Error loading preferences: {e}")
    
    def save_preferences(self):
        """Save user preferences"""
        try:
            data = asdict(self.preferences)
            with open(self.preferences_file, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"Error saving preferences: {e}")
    
    def load_watchlist(self):
        """Load user watchlist"""
        if self.watchlist_file.exists():
            try:
                with open(self.watchlist_file, 'r') as f:
                    self.watchlist = json.load(f)
            except Exception as e:
                print(f"Error loading watchlist: {e}")
                self.watchlist = []
    
    def save_watchlist(self):
        """Save user watchlist"""
        try:
            with open(self.watchlist_file, 'w') as f:
                json.dump(self.watchlist, f, indent=2)
        except Exception as e:
            print(f"Error saving watchlist: {e}")
    
    def update_progress(self, media_id: str, position: float, duration: float) -> bool:
        """Update watch progress for a media item"""
        if duration <= 0:
            return False
        
        percent = (position / duration) * 100
        now = datetime.now()
        
        # Get existing progress or create new
        if media_id in self.progress_data:
            progress = self.progress_data[media_id]
            progress.position = position
            progress.duration = duration
            progress.percent = percent
            progress.last_updated = now
        else:
            progress = WatchProgress(
                media_id=media_id,
                position=position,
                duration=duration,
                percent=percent,
                last_updated=now
            )
            self.progress_data[media_id] = progress
        
        # Check if watched
        if percent >= self.preferences.watched_threshold and not progress.watched:
            progress.watched = True
            progress.watch_count += 1
        
        self.save_progress()
        return True
    
    def mark_as_watched(self, media_id: str):
        """Mark a media item as watched"""
        if media_id in self.progress_data:
            progress = self.progress_data[media_id]
            progress.watched = True
            progress.percent = 100.0
            progress.watch_count += 1
            progress.last_updated = datetime.now()
        else:
            progress = WatchProgress(
                media_id=media_id,
                position=0,
                duration=0,
                percent=100.0,
                last_updated=datetime.now(),
                watched=True,
                watch_count=1
            )
            self.progress_data[media_id] = progress
        
        self.save_progress()
    
    def mark_as_unwatched(self, media_id: str):
        """Mark a media item as unwatched"""
        if media_id in self.progress_data:
            progress = self.progress_data[media_id]
            progress.watched = False
            progress.percent = 0.0
            progress.position = 0.0
            progress.last_updated = datetime.now()
        
        self.save_progress()
    
    def get_progress(self, media_id: str) -> Optional[WatchProgress]:
        """Get watch progress for a media item"""
        return self.progress_data.get(media_id)
    
    def get_all_progress(self) -> Dict[str, Dict]:
        """Get all progress data as dict"""
        result = {}
        for media_id, progress in self.progress_data.items():
            result[media_id] = {
                'position': progress.position,
                'percent': progress.percent,
                'watched': progress.watched,
                'duration': progress.duration
            }
        return result
    
    def is_watched(self, media_id: str) -> bool:
        """Check if a media item is watched"""
        progress = self.progress_data.get(media_id)
        return progress.watched if progress else False
    
    def get_continue_watching(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get continue watching list"""
        continue_items = []
        
        for media_id, progress in self.progress_data.items():
            if not progress.watched and progress.percent > 5:  # Started but not finished
                continue_items.append({
                    'media_id': media_id,
                    'position': progress.position,
                    'duration': progress.duration,
                    'percent': progress.percent,
                    'last_updated': progress.last_updated
                })
        
        # Sort by last updated
        continue_items.sort(key=lambda x: x['last_updated'], reverse=True)
        return continue_items[:limit]
    
    def get_recently_watched(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recently watched items"""
        recent_items = []
        
        for media_id, progress in self.progress_data.items():
            if progress.watched:
                recent_items.append({
                    'media_id': media_id,
                    'watch_count': progress.watch_count,
                    'last_updated': progress.last_updated
                })
        
        # Sort by last updated
        recent_items.sort(key=lambda x: x['last_updated'], reverse=True)
        return recent_items[:limit]
    
    def set_rating(self, media_id: str, rating: int, review: str = None):
        """Set user rating for a media item"""
        if not 1 <= rating <= 10:
            raise ValueError("Rating must be between 1 and 10")
        
        user_rating = UserRating(
            media_id=media_id,
            rating=rating,
            review=review,
            rated_at=datetime.now()
        )
        
        self.ratings_data[media_id] = user_rating
        self.save_ratings()
    
    def get_rating(self, media_id: str) -> Optional[UserRating]:
        """Get user rating for a media item"""
        return self.ratings_data.get(media_id)
    
    def remove_rating(self, media_id: str):
        """Remove user rating for a media item"""
        if media_id in self.ratings_data:
            del self.ratings_data[media_id]
            self.save_ratings()
    
    def get_top_rated(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get top rated items"""
        rated_items = []
        
        for media_id, rating in self.ratings_data.items():
            rated_items.append({
                'media_id': media_id,
                'rating': rating.rating,
                'review': rating.review,
                'rated_at': rating.rated_at
            })
        
        # Sort by rating (descending)
        rated_items.sort(key=lambda x: x['rating'], reverse=True)
        return rated_items[:limit]
    
    def add_to_watchlist(self, media_id: str):
        """Add media item to watchlist"""
        if media_id not in self.watchlist:
            self.watchlist.append(media_id)
            self.save_watchlist()
    
    def remove_from_watchlist(self, media_id: str):
        """Remove media item from watchlist"""
        if media_id in self.watchlist:
            self.watchlist.remove(media_id)
            self.save_watchlist()
    
    def is_in_watchlist(self, media_id: str) -> bool:
        """Check if media item is in watchlist"""
        return media_id in self.watchlist
    
    def get_watchlist(self) -> List[str]:
        """Get watchlist"""
        return self.watchlist.copy()
    
    def update_preferences(self, **kwargs):
        """Update user preferences"""
        for key, value in kwargs.items():
            if hasattr(self.preferences, key):
                setattr(self.preferences, key, value)
        
        self.save_preferences()
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get user statistics"""
        total_items = len(self.progress_data)
        watched_items = sum(1 for p in self.progress_data.values() if p.watched)
        total_watch_time = sum(p.duration for p in self.progress_data.values() if p.watched)
        rated_items = len(self.ratings_data)
        
        return {
            'total_items': total_items,
            'watched_items': watched_items,
            'unwatched_items': total_items - watched_items,
            'watch_percentage': (watched_items / total_items * 100) if total_items > 0 else 0,
            'total_watch_time_hours': total_watch_time / 3600,
            'rated_items': rated_items,
            'watchlist_items': len(self.watchlist),
            'average_rating': sum(r.rating for r in self.ratings_data.values()) / rated_items if rated_items > 0 else 0
        }
    
    def export_data(self, export_path: str):
        """Export all user data"""
        export_data = {
            'exported_at': datetime.now().isoformat(),
            'user': self.current_user,
            'progress': {k: asdict(v) for k, v in self.progress_data.items()},
            'ratings': {k: asdict(v) for k, v in self.ratings_data.items()},
            'preferences': asdict(self.preferences),
            'watchlist': self.watchlist,
            'statistics': self.get_statistics()
        }
        
        with open(export_path, 'w') as f:
            json.dump(export_data, f, indent=2)
    
    def import_data(self, import_path: str, merge: bool = True):
        """Import user data"""
        with open(import_path, 'r') as f:
            import_data = json.load(f)
        
        if not merge:
            # Clear existing data
            self.progress_data.clear()
            self.ratings_data.clear()
            self.watchlist.clear()
        
        # Import progress
        for media_id, progress_data in import_data.get('progress', {}).items():
            progress_data['last_updated'] = datetime.fromisoformat(progress_data['last_updated'])
            self.progress_data[media_id] = WatchProgress(**progress_data)
        
        # Import ratings
        for media_id, rating_data in import_data.get('ratings', {}).items():
            if rating_data.get('rated_at'):
                rating_data['rated_at'] = datetime.fromisoformat(rating_data['rated_at'])
            self.ratings_data[media_id] = UserRating(**rating_data)
        
        # Import preferences
        if 'preferences' in import_data:
            pref_data = import_data['preferences']
            self.preferences = UserPreferences(**pref_data)
        
        # Import watchlist
        if 'watchlist' in import_data:
            self.watchlist = import_data['watchlist']
        
        # Save all data
        self.save_progress()
        self.save_ratings()
        self.save_preferences()
        self.save_watchlist()

if __name__ == "__main__":
    # Test user manager
    manager = UserManager()
    
    # Test progress tracking
    manager.update_progress("test_movie", 1200, 3600)  # 33% through
    manager.mark_as_watched("test_series_s1e1")
    
    # Test ratings
    manager.set_rating("test_movie", 8, "Great movie!")
    
    # Test watchlist
    manager.add_to_watchlist("test_series_s2")
    
    # Get statistics
    stats = manager.get_statistics()
    print(f"User statistics: {stats}")
    
    # Export data
    manager.export_data("user_export.json")
    print("Data exported to user_export.json")
