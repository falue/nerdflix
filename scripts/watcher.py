#!/usr/bin/env python3
"""
Filesystem Watcher
Monitors media directories for changes and triggers updates
"""

import os
import time
import threading
from pathlib import Path
from typing import Set, Dict, Callable, Optional
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler, FileModifiedEvent, FileCreatedEvent, FileDeletedEvent, FileMovedEvent
import yaml
import json
from datetime import datetime

class MediaFileHandler(FileSystemEventHandler):
    """Handles filesystem events for media files"""
    
    def __init__(self, media_manager, debounce_delay: int = 5):
        self.media_manager = media_manager
        self.debounce_delay = debounce_delay
        self.pending_changes = set()
        self.debounce_timer = None
        self.lock = threading.Lock()
        
        # File extensions to watch
        self.video_extensions = {'.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv', '.webm', '.m4v', '.mpg', '.mpeg', '.3gp'}
        self.subtitle_extensions = {'.srt', '.vtt', '.ass', '.ssa', '.sub'}
        self.metadata_extensions = {'.nfo', '.xml', '.json'}
        self.image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
    
    def is_media_file(self, file_path: Path) -> bool:
        """Check if file is a media-related file"""
        ext = file_path.suffix.lower()
        return (ext in self.video_extensions or 
                ext in self.subtitle_extensions or 
                ext in self.metadata_extensions or 
                ext in self.image_extensions)
    
    def on_created(self, event):
        """Handle file creation"""
        if event.is_directory:
            return
        
        file_path = Path(event.src_path)
        if self.is_media_file(file_path):
            self.schedule_update(file_path.parent, "file_created", str(file_path))
    
    def on_modified(self, event):
        """Handle file modification"""
        if event.is_directory:
            return
        
        file_path = Path(event.src_path)
        if self.is_media_file(file_path):
            # Ignore metadata file modifications (too frequent)
            if file_path.suffix.lower() in self.metadata_extensions:
                return
            
            self.schedule_update(file_path.parent, "file_modified", str(file_path))
    
    def on_deleted(self, event):
        """Handle file deletion"""
        if event.is_directory:
            return
        
        file_path = Path(event.src_path)
        if self.is_media_file(file_path):
            self.schedule_update(file_path.parent, "file_deleted", str(file_path))
    
    def on_moved(self, event):
        """Handle file move/rename"""
        if event.is_directory:
            return
        
        src_path = Path(event.src_path)
        dest_path = Path(event.dest_path)
        
        if self.is_media_file(src_path) or self.is_media_file(dest_path):
            self.schedule_update(src_path.parent, "file_moved", str(event.src_path), str(event.dest_path))
            self.schedule_update(dest_path.parent, "file_moved", str(event.src_path), str(event.dest_path))
    
    def schedule_update(self, directory: Path, event_type: str, *args):
        """Schedule an update with debouncing"""
        with self.lock:
            key = (str(directory), event_type, args)
            self.pending_changes.add(key)
            
            # Cancel existing timer
            if self.debounce_timer:
                self.debounce_timer.cancel()
            
            # Schedule new timer
            self.debounce_timer = threading.Timer(
                self.debounce_delay, 
                self.process_pending_changes
            )
            self.debounce_timer.start()
    
    def process_pending_changes(self):
        """Process all pending changes"""
        with self.lock:
            if not self.pending_changes:
                return
            
            changes_to_process = list(self.pending_changes)
            self.pending_changes.clear()
        
        # Group changes by directory
        directory_changes = {}
        for directory, event_type, args in changes_to_process:
            if directory not in directory_changes:
                directory_changes[directory] = []
            directory_changes[directory].append((event_type, args))
        
        # Process changes for each directory
        for directory, changes in directory_changes.items():
            try:
                self.media_manager.handle_directory_change(directory, changes)
            except Exception as e:
                print(f"Error processing changes for {directory}: {e}")

class MediaWatcher:
    """Watches media directories for changes"""
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.watching_enabled = self.config.get('watching', {}).get('enabled', True)
        self.scan_interval = self.config.get('watching', {}).get('scan_interval', 30)
        self.debounce_delay = self.config.get('watching', {}).get('debounce_delay', 5)
        
        self.media_root = Path(self.config['server']['media_root'])
        self.observers = []
        self.running = False
        self.scan_thread = None
        
        # Callback for media manager
        self.media_manager = None
        
        # Track last scan time
        self.last_scan_time = None
        
        # Change log
        self.change_log = []
        self.max_log_entries = 1000
    
    def set_media_manager(self, media_manager):
        """Set the media manager callback"""
        self.media_manager = media_manager
    
    def start(self):
        """Start the filesystem watcher"""
        if not self.watching_enabled:
            print("File watching is disabled")
            return
        
        self.running = True
        
        # Start watchdog observers
        self.start_watchdog()
        
        # Start periodic scanner
        self.start_periodic_scanner()
        
        print(f"Started media watcher for {self.media_root}")
    
    def stop(self):
        """Stop the filesystem watcher"""
        self.running = False
        
        # Stop watchdog observers
        for observer in self.observers:
            observer.stop()
            observer.join()
        self.observers.clear()
        
        # Stop scan thread
        if self.scan_thread:
            self.scan_thread.join()
        
        print("Media watcher stopped")
    
    def start_watchdog(self):
        """Start watchdog observers for media directories"""
        if not self.media_root.exists():
            print(f"Media directory {self.media_root} does not exist")
            return
        
        # Create event handler
        event_handler = MediaFileHandler(self.media_manager, self.debounce_delay)
        
        # Create observer
        observer = Observer()
        observer.schedule(event_handler, str(self.media_root), recursive=True)
        observer.start()
        self.observers.append(observer)
        
        print(f"Started watchdog observer for {self.media_root}")
    
    def start_periodic_scanner(self):
        """Start periodic full scan as backup"""
        def scan_loop():
            while self.running:
                try:
                    self.perform_full_scan()
                    time.sleep(self.scan_interval)
                except Exception as e:
                    print(f"Error in periodic scan: {e}")
                    time.sleep(60)  # Wait longer on error
        
        self.scan_thread = threading.Thread(target=scan_loop, daemon=True)
        self.scan_thread.start()
        print(f"Started periodic scanner (interval: {self.scan_interval}s)")
    
    def perform_full_scan(self):
        """Perform a full scan of media directories"""
        if not self.media_root.exists():
            return
        
        print(f"[DEBUG] Performing full media scan at {datetime.now()}...")
        scan_start = datetime.now()
        
        # Get current state
        current_directories = set()
        current_files = {}
        
        for item_path in self.media_root.rglob('*'):
            if item_path.is_dir():
                current_directories.add(str(item_path))
            elif item_path.is_file():
                ext = item_path.suffix.lower()
                video_extensions = {'.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv', '.webm', '.m4v', '.mpg', '.mpeg', '.3gp'}
                
                if ext in video_extensions:
                    current_files[str(item_path)] = {
                        'size': item_path.stat().st_size,
                        'modified': item_path.stat().st_mtime
                    }
        
        # Compare with previous state (if available)
        if hasattr(self, 'previous_files'):
            changes = self.detect_changes(current_files, self.previous_files)
            if changes:
                print(f"[DEBUG] Changes detected: {changes}")
                self.process_scan_changes(changes)
            else:
                print(f"[DEBUG] No changes detected")
        
        # Update state
        self.previous_files = current_files
        self.last_scan_time = scan_start
        
        scan_duration = (datetime.now() - scan_start).total_seconds()
        print(f"Full scan completed in {scan_duration:.2f}s")
    
    def detect_changes(self, current_files: Dict, previous_files: Dict) -> Dict:
        """Detect changes between scans"""
        changes = {
            'added': [],
            'modified': [],
            'deleted': [],
            'moved': []
        }
        
        current_set = set(current_files.keys())
        previous_set = set(previous_files.keys())
        
        # Find added files
        added = current_set - previous_set
        for file_path in added:
            changes['added'].append(file_path)
        
        # Find deleted files
        deleted = previous_set - current_set
        for file_path in deleted:
            changes['deleted'].append(file_path)
        
        # Find modified files
        common = current_set & previous_set
        for file_path in common:
            current_info = current_files[file_path]
            previous_info = previous_files[file_path]
            
            if (current_info['size'] != previous_info['size'] or 
                current_info['modified'] > previous_info['modified']):
                changes['modified'].append(file_path)
        
        return changes
    
    def process_scan_changes(self, changes: Dict):
        """Process changes detected during scan"""
        if not self.media_manager:
            return
        
        # Group changes by directory
        directory_changes = {}
        
        for file_path in changes['added'] + changes['modified'] + changes['deleted']:
            directory = str(Path(file_path).parent)
            if directory not in directory_changes:
                directory_changes[directory] = []
            
            if file_path in changes['added']:
                directory_changes[directory].append(('file_added', file_path))
            elif file_path in changes['modified']:
                directory_changes[directory].append(('file_modified', file_path))
            elif file_path in changes['deleted']:
                directory_changes[directory].append(('file_deleted', file_path))
        
        # Process changes
        for directory, change_list in directory_changes.items():
            try:
                self.media_manager.handle_directory_change(Path(directory), change_list)
                self.log_change(directory, change_list)
            except Exception as e:
                print(f"Error processing scan changes for {directory}: {e}")
    
    def log_change(self, directory: str, changes: list):
        """Log a change event"""
        log_entry = {
            'timestamp': datetime.now().isoformat(),
            'directory': directory,
            'changes': changes
        }
        
        self.change_log.append(log_entry)
        
        # Trim log if too long
        if len(self.change_log) > self.max_log_entries:
            self.change_log = self.change_log[-self.max_log_entries:]
    
    def get_change_log(self, limit: int = 100) -> list:
        """Get recent change log entries"""
        return self.change_log[-limit:]
    
    def get_status(self) -> Dict:
        """Get watcher status"""
        return {
            'enabled': self.watching_enabled,
            'running': self.running,
            'observers': len(self.observers),
            'scan_interval': self.scan_interval,
            'last_scan_time': self.last_scan_time.isoformat() if self.last_scan_time else None,
            'total_changes': len(self.change_log)
        }
    
    def force_scan(self):
        """Force an immediate full scan"""
        if self.running:
            threading.Thread(target=self.perform_full_scan, daemon=True).start()
            return True
        return False

class MediaManager:
    """Handles media updates triggered by the watcher"""
    
    def __init__(self, crawler, generator, transcoder=None):
        self.crawler = crawler
        self.generator = generator
        self.transcoder = transcoder
        
        # Track which directories are being processed
        self.processing_directories = set()
        self.lock = threading.Lock()
        
        # Status callback for WebSocket updates
        self.status_callback = None
    
    def set_status_callback(self, callback):
        """Set status callback for WebSocket updates"""
        self.status_callback = callback
    
    def handle_directory_change(self, directory, changes: list):
        """Handle changes in a media directory"""
        # Ensure directory is a Path object
        if isinstance(directory, str):
            directory = Path(directory)
            
        directory_str = str(directory)
        
        with self.lock:
            if directory_str in self.processing_directories:
                return  # Already processing this directory
            self.processing_directories.add(directory_str)
        
        try:
            print(f"Processing changes in {directory}: {changes}")
            
            # Wait a bit for file operations to complete
            time.sleep(0.5)
            
            # Re-scan the affected directory
            media_item = self.crawler.scan_media_directory(directory)
            
            if media_item:
                print(f"Updated media item: {media_item.title}")
                
                # Emit status for new media detection
                if self.status_callback:
                    self.status_callback('generating', f'New media detected: {media_item.title} ({media_item.year})')
                
                # Regenerate HTML for this item
                self.regenerate_media_item(media_item)
                
                # Check if transcoding is needed
                if self.transcoder:
                    self.transcoder.process_media_library([media_item])
                
                # Emit completion status
                if self.status_callback:
                    self.status_callback('idling', f'Processed {media_item.title} successfully')
            else:
                print(f"Media item removed from {directory}")
                
                # Remove generated files for this item
                self.remove_media_item_files(directory)
        
        except Exception as e:
            print(f"Error handling directory change {directory}: {e}")
            if self.status_callback:
                self.status_callback('error', f'Error processing {directory.name}: {str(e)}')
        
        finally:
            with self.lock:
                self.processing_directories.discard(directory_str)
    
    def regenerate_media_item(self, media_item):
        """Regenerate HTML for a specific media item"""
        try:
            # Get full media data
            media_data = self.generator.load_media_data()
            
            # Find the updated item
            updated_item = None
            for item in media_data['media_items']:
                if item['id'] == os.path.basename(media_item.path):
                    updated_item = item
                    break
            
            if updated_item:
                # Regenerate only this specific media page
                folder_name = os.path.basename(media_item.path)
                self.generator.generate_media_pages(media_data, specific_folder=folder_name)
                
                # Only update main index pages (fast operation)
                self.generator.update_index_only()
                
                print(f"Regenerated pages for {media_item.title}")
        
        except Exception as e:
            print(f"Error regenerating media item {media_item.title}: {e}")
    
    def remove_media_item_files(self, directory: Path):
        """Remove generated files for a deleted media item"""
        try:
            item_id = os.path.basename(directory)
            
            # Emit status update for folder removal
            if self.status_callback:
                self.status_callback('generating', f'Removing {item_id}...')
            
            output_item_dir = self.generator.output_root / item_id
            
            if output_item_dir.exists():
                import shutil
                shutil.rmtree(output_item_dir)
                print(f"Removed generated files for {item_id}")
            
            # Only update main index pages (fast operation)
            if self.status_callback:
                self.status_callback('generating', f'Updating indexes after removing {item_id}...')
            
            # Load media data once and pass to update_index_only to avoid re-scanning
            media_data = self.generator.load_media_data()
            self.generator.update_index_only(media_data)
            
            # Emit completion status
            if self.status_callback:
                self.status_callback('idling', f'Removed {item_id} successfully - reload to see changes')
        
        except Exception as e:
            print(f"Error removing media item files for {directory}: {e}")
            if self.status_callback:
                self.status_callback('error', f'Failed to remove {item_id}: {str(e)}')

if __name__ == "__main__":
    # Test the watcher
    from crawler import MediaCrawler
    from generator import HTMLGenerator
    from transcoder import TranscodeManager
    
    # Initialize components
    crawler = MediaCrawler()
    generator = HTMLGenerator()
    transcoder = TranscodeManager()
    
    # Create media manager
    media_manager = MediaManager(crawler, generator, transcoder)
    
    # Create and start watcher
    watcher = MediaWatcher()
    watcher.set_media_manager(media_manager)
    watcher.start()
    
    try:
        print("Media watcher running. Press Ctrl+C to stop.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping watcher...")
        watcher.stop()
