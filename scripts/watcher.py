#!/usr/bin/env python3
"""
Filesystem Watcher
Maps filesystem changes to title folders (media/<movies|series>/<name>) and
regenerates the library once those folders settle.
"""

import os
import time
import threading
from pathlib import Path
from typing import Optional
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
import yaml
from datetime import datetime


class MediaFileHandler(FileSystemEventHandler):
    """Forwards watchdog events to the MediaWatcher."""

    def __init__(self, watcher):
        self.watcher = watcher

    def on_any_event(self, event):
        if event.event_type in ('opened', 'closed_no_write'):
            return
        # Directory "modified" fires whenever a file inside is written
        # (including our own posters/NFOs/pages), so ignore it.
        if event.is_directory and event.event_type == 'modified':
            return
        for path in (event.src_path, getattr(event, 'dest_path', '')):
            if path:
                self.watcher.on_path_event(path, event.is_directory)


class MediaWatcher:
    """Watches media directories, debounces per title folder, waits until
    copies finish and hands batches of changed folders to the MediaManager."""

    def __init__(self, config_path: str = "config.yaml", stable_delay: float = 1.0):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)

        watching = self.config.get('watching', {})
        self.watching_enabled = watching.get('enabled', True)
        self.scan_interval = watching.get('scan_interval', 60)
        self.debounce_delay = watching.get('debounce_delay', 3)
        # Seconds between two size checks; a folder is processed once its
        # video files stopped changing (i.e. copying finished).
        self.stable_delay = stable_delay

        self.video_formats = set(self.config['video_formats'])
        # .vtt is excluded: the generator writes extracted/downloaded .vtt files itself.
        self.watched_formats = self.video_formats | (set(self.config['subtitle_formats']) - {'vtt'})

        self.media_root = Path(self.config['server']['media_root'])
        self.media_root_real = os.path.realpath(self.media_root)
        self.observer = None
        self.running = False
        self.media_manager = None
        self.last_scan_time = None

        self.cond = threading.Condition()
        self.timers = {}      # folder -> pending debounce Timer
        self.queue = {}       # folders ready to process (dict as ordered set)
        self.signatures = {}  # folder -> video signature at last processing

    def set_media_manager(self, media_manager):
        self.media_manager = media_manager

    def start(self):
        if not self.watching_enabled:
            print("File watching is disabled")
            return
        if not self.media_root.exists():
            print(f"Media directory {self.media_root} does not exist")
            return

        self.running = True
        # Baseline: the library was just generated.
        self.signatures = {f: self._signature(f) for f in self._title_folders()}

        self.observer = Observer()
        self.observer.schedule(MediaFileHandler(self), str(self.media_root), recursive=True)
        self.observer.start()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._scan_loop, daemon=True).start()
        print(f"Started media watcher for {self.media_root} (safety scan every {self.scan_interval}s)")

    def stop(self):
        self.running = False
        if self.observer:
            self.observer.stop()
            self.observer.join()
            self.observer = None
        with self.cond:
            for t in self.timers.values():
                t.cancel()
            self.timers.clear()
            self.cond.notify_all()
        print("Media watcher stopped")

    # ----- event mapping ---------------------------------------------------
    def _title_folder(self, path: str) -> Optional[Path]:
        """media/<movies|series>/<name> containing `path`, or None."""
        parts = Path(os.path.relpath(os.path.realpath(path), self.media_root_real)).parts
        if len(parts) < 2 or parts[0] not in ('movies', 'series') or parts[1].startswith('.'):
            return None
        return self.media_root / parts[0] / parts[1]

    def on_path_event(self, path: str, is_directory: bool):
        folder = self._title_folder(path)
        if folder is None:
            return
        name = os.path.basename(path)
        if not is_directory and Path(path) != folder:
            if name.startswith('.') or Path(name).suffix.lower().lstrip('.') not in self.watched_formats:
                return
        self._schedule(folder)

    def _schedule(self, folder: Path):
        """(Re)start the debounce timer for `folder`."""
        with self.cond:
            old = self.timers.pop(folder, None)
            if old:
                old.cancel()
            timer = threading.Timer(self.debounce_delay, self._enqueue, [folder])
            timer.daemon = True
            self.timers[folder] = timer
            timer.start()

    def _enqueue(self, folder: Path):
        with self.cond:
            self.timers.pop(folder, None)
            self.queue[folder] = None
            self.cond.notify()

    # ----- processing ------------------------------------------------------
    def _signature(self, folder: Path) -> Optional[frozenset]:
        """(path, size, mtime) of all video files in `folder`; None if it is gone."""
        if not folder.is_dir():
            return None
        sig = set()
        for p in folder.rglob('*'):
            if p.suffix.lower().lstrip('.') not in self.video_formats:
                continue
            try:
                st = p.stat()
            except FileNotFoundError:
                continue
            sig.add((str(p), st.st_size, st.st_mtime_ns))
        return frozenset(sig)

    def _worker(self):
        while self.running:
            with self.cond:
                while self.running and not self.queue:
                    self.cond.wait()
                folders = list(self.queue)
                self.queue.clear()
            if not folders:
                continue
            try:
                before = {f: self._signature(f) for f in folders}
                time.sleep(self.stable_delay)
                stable = []
                for f in folders:
                    if self._signature(f) == before[f]:
                        stable.append(f)
                    else:
                        self._schedule(f)  # still being copied
                if not stable:
                    continue
                self.media_manager.update_folders(stable)
                with self.cond:
                    for f in stable:
                        if before[f] is None:
                            self.signatures.pop(f, None)
                        else:
                            self.signatures[f] = before[f]
            except Exception as e:
                print(f"Error processing {folders}: {e}")

    def _title_folders(self):
        for kind in ('movies', 'series'):
            kind_dir = self.media_root / kind
            if kind_dir.is_dir():
                for p in kind_dir.iterdir():
                    if p.is_dir() and not p.name.startswith('.'):
                        yield p

    def _scan_loop(self):
        """Safety net for events watchdog misses (e.g. network volumes)."""
        while self.running:
            time.sleep(self.scan_interval)
            current = {f: self._signature(f) for f in self._title_folders()}
            with self.cond:
                known = dict(self.signatures)
            for f in current.keys() | known.keys():
                if current.get(f) != known.get(f):
                    self._schedule(f)
            self.last_scan_time = datetime.now()

    def get_status(self) -> dict:
        return {
            'enabled': self.watching_enabled,
            'running': self.running,
            'scan_interval': self.scan_interval,
            'last_scan_time': self.last_scan_time.isoformat() if self.last_scan_time else None,
        }


class MediaManager:
    """Regenerates the library for title folders reported by the watcher."""

    def __init__(self, crawler, generator, transcoder=None):
        self.crawler = crawler
        self.generator = generator
        self.transcoder = transcoder
        self.status_callback = None

    def set_status_callback(self, callback):
        self.status_callback = callback

    def _status(self, status, message):
        if self.status_callback:
            self.status_callback(status, message)

    def update_folders(self, folders):
        ids = {f.name for f in folders}
        names = ', '.join(sorted(ids))
        print(f"Updating {names}")
        self._status('generating', f'Updating {names}...')
        try:
            media_data = self.generator.generate_all()
            present = {item['id'] for item in media_data['media_items']}
            for f in folders:
                if f.name not in present:
                    self._remove_pages(f)
                elif self.transcoder and self.transcoder.enabled:
                    item = self.crawler.scan_media_directory(f)
                    if item:
                        self.transcoder.process_media_library([item])
            self._status('idling', f'Updated {names} - reload to see changes')
        except Exception as e:
            print(f"Error updating {names}: {e}")
            self._status('error', f'Error updating {names}: {e}')

    @staticmethod
    def _remove_pages(folder: Path):
        """Delete generated pages left in a folder that no longer holds videos."""
        if not folder.is_dir():
            return
        for page in [folder / 'index.html', *folder.glob('s[0-9][0-9]e[0-9][0-9].html')]:
            page.unlink(missing_ok=True)
