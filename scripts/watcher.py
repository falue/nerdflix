#!/usr/bin/env python3
"""
Filesystem Watcher
Maps filesystem changes to title folders (one subfolder of a media source,
see scripts/sources.py) and rebuilds the library once those folders settle.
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

from scripts import preflight, sources
from scripts.crawler import copy_in_progress, unfinished
from scripts.store import PICTURE_FORMATS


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

    def __init__(self, config_path: str = "config.yaml", stable_delay: float = 1.0, availability_interval: float = 5.0):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)

        watching = self.config.get('watching', {})
        self.watching_enabled = watching.get('enabled', True)
        self.scan_interval = watching.get('scan_interval', 60)
        self.debounce_delay = watching.get('debounce_delay', 3)
        # Seconds between two size checks; a folder is processed once its
        # video files stopped changing (i.e. copying finished).
        self.stable_delay = stable_delay
        # Seconds between checks whether each source is reachable (drives, NAS)
        self.availability_interval = availability_interval
        self.loose_delay = 30  # seconds a video without a folder must be unchanged before it gets one
        self.progress_interval = 10  # seconds between looks for new watch progress
        self.available = {}   # source id -> reachable at the last check

        self.video_formats = set(self.config['video_formats'])
        # .vtt is excluded: the generator writes extracted/downloaded .vtt files itself.
        self.watched_formats = self.video_formats | (set(self.config['subtitle_formats']) - {'vtt'})

        self.observer = None
        self.handler = MediaFileHandler(self)
        self.running = False
        self.media_manager = None
        self.last_scan_time = None

        self.cond = threading.Condition()
        self.timers = {}      # folder -> pending debounce Timer
        self.check_folders = set()  # with a changed NFO or picture, for _check_files
        self.check_timer = None
        self.queue = {}       # folders ready to process (dict as ordered set)
        self.signatures = {}  # folder -> video signature at last processing
        self.unmovable = set()  # videos that could not get a folder

    def set_media_manager(self, media_manager):
        self.media_manager = media_manager

    def start(self):
        if not self.watching_enabled:
            print("File watching is disabled")
            return
        self.running = True
        self.observer = Observer()
        self.observer.start()
        self.refresh_sources()
        threading.Thread(target=self._worker, daemon=True).start()
        threading.Thread(target=self._scan_loop, daemon=True).start()
        threading.Thread(target=self._availability_loop, daemon=True).start()
        threading.Thread(target=self._progress_loop, daemon=True).start()
        print(f"Started media watcher (safety scan every {self.scan_interval}s)")

    def refresh_sources(self, available: Optional[dict] = None):
        """Watch exactly the reachable sources (at the start, after a settings change or a
        drive coming or going) and take their title folders as the new baseline.
        `available`: source id -> reachable, as just checked (else checked here)."""
        if self.observer is None:
            return
        self.observer.unschedule_all()
        current = sources.all_sources()
        if available is None:
            available = {source.id: sources.is_available(source) for source in current}
        reachable = [source for source in current if available.get(source.id)]
        for root in {Path(source.path) for source in reachable}:
            try:
                self.observer.schedule(self.handler, str(root), recursive=True)
            except OSError as e:
                print(f"Cannot watch {root}: {e}")
        signatures = {f: self._signature(f) for f in self._title_folders(reachable)}
        with self.cond:
            self.available = available
            self.signatures = signatures

    def _availability_loop(self):
        """Notice drives and network shares going away or coming back."""
        while self.running:
            time.sleep(self.availability_interval)
            try:
                current = sources.all_sources()
                now = {src.id: sources.is_available(src) for src in current}
                with self.cond:
                    before = dict(self.available)
                if now == before:
                    continue
                messages = [
                    f"{src.name} is back" if now[src.id] else f"{src.name} is offline - its titles are hidden"
                    for src in current if now[src.id] != before.get(src.id, now[src.id])
                ]
                self.refresh_sources(now)
                if messages:
                    self.media_manager.sources_changed(messages)
            except Exception as e:
                print(f"Source availability check failed: {e}")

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
        """Title folder (a source's subfolder) containing `path`, or None."""
        found = sources.locate(path)
        if found is None or not found[1].parts or found[0].skips(found[1].parts[0]):
            return None
        source, rel = found
        return Path(source.path) / rel.parts[0]

    def on_path_event(self, path: str, is_directory: bool):
        folder = self._title_folder(path)
        if folder is None:
            return
        name = os.path.basename(path)
        if not is_directory and Path(name).suffix.lower() in {'.nfo', *PICTURE_FORMATS} and not name.startswith('.'):
            self._schedule_check(folder)
            return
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

    def _schedule_check(self, folder: Optional[Path] = None):
        """An NFO or picture changed, by Nerdflix or another program: have a look once it is quiet."""
        with self.cond:
            if folder:
                self.check_folders.add(folder)
            if self.check_timer:
                self.check_timer.cancel()
            self.check_timer = threading.Timer(self.debounce_delay, self._check_files)
            self.check_timer.daemon = True
            self.check_timer.start()

    def _check_files(self):
        if self.media_manager.generator.updating:  # it writes such files itself
            self._schedule_check()
            return
        with self.cond:
            folders, self.check_folders = self.check_folders, set()
        try:
            self.media_manager.files_changed(folders)
        except Exception as e:
            print(f"Error checking {folders}: {e}")

    def _progress_loop(self):
        while self.running:
            time.sleep(self.progress_interval)
            try:
                self.media_manager.generator.write_progress()
            except Exception as e:
                print(f"Writing watch progress into NFO files failed: {e}")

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
                    if f.is_file():
                        self._give_folder(f)
                    elif before[f] is None and f not in self.signatures and not f.exists():
                        continue  # gone, and never was a title
                    elif self._signature(f) == before[f] and not (f.is_dir() and copy_in_progress(f)):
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

    def _give_folder(self, video: Path):
        """A file directly in a source: with the setting on, a complete video moves into its
        own folder, whose events then update the library."""
        try:
            if not self.single_videos or video in self.unmovable or not self._is_video(video) or unfinished(video):
                return  # unfinished: its last change or the next safety scan brings it back
            if 0 <= time.time() - video.stat().st_mtime < self.loose_delay:
                self._schedule(video)
                return
            folder = self.media_manager.crawler.give_folder(video)
            print(f"Moved {video.name} into {folder.name}")
            self._schedule(folder)
        except FileNotFoundError:  # moved or deleted meanwhile
            pass
        except (OSError, ValueError) as e:
            print(f"No folder for {video.name}: {e}")
            self.unmovable.add(video)

    @property
    def single_videos(self) -> bool:
        return self.media_manager.generator.store.settings['single_videos']

    def _is_video(self, path: Path) -> bool:
        return path.suffix.lower().lstrip('.') in self.video_formats

    def check_single_videos(self):
        """Videos directly in the reachable sources get their folder, if the setting is on."""
        if not self.single_videos:
            return
        with self.cond:
            reachable = [s for s in sources.all_sources() if self.available.get(s.id)]
        for source in reachable:
            try:
                videos = [p for p in Path(source.path).iterdir() if self._is_video(p) and not source.skips(p.name) and p.is_file()]
            except OSError:  # went away meanwhile
                continue
            for video in videos:
                if video not in self.unmovable:
                    self._schedule(video)

    @staticmethod
    def _title_folders(reachable):
        for source in reachable:
            for p in Path(source.path).iterdir():
                if p.is_dir() and not source.skips(p.name):
                    yield p

    def _scan_loop(self):
        """Safety net for events watchdog misses (e.g. network volumes). Covers the sources
        the availability loop counts as reachable: their coming and going is its business,
        so a stalling drive never looks like hundreds of vanished titles."""
        while self.running:
            time.sleep(self.scan_interval)
            with self.cond:
                reachable = [s for s in sources.all_sources() if self.available.get(s.id)]
                roots = {Path(s.path) for s in reachable}
                known = {f: sig for f, sig in self.signatures.items() if f.parent in roots}
            try:
                current = {f: self._signature(f) for f in self._title_folders(reachable)}
            except OSError:  # a source went away meanwhile
                continue
            for f in current.keys() | known.keys():
                if current.get(f) != known.get(f):
                    self._schedule(f)
            self.check_single_videos()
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

    def __init__(self, crawler, generator):
        self.crawler = crawler
        self.generator = generator
        self.status_callback = None

    def set_status_callback(self, callback):
        self.status_callback = callback

    def _status(self, status, message):
        if self.status_callback:
            self.status_callback(status, message)

    def sources_changed(self, messages):
        """A source went offline or came back: rebuild from disk (no downloads) and tell the user."""
        text = '; '.join(messages)
        print(text)
        self._status('generating', f'{text} - updating library...')
        try:
            self.generator.build_library(online=False)
            if self.status_callback:
                self.status_callback('idling', {'message': f'{text}. Refresh to see changes.', 'showNotification': True, 'libraryUpdated': True})
        except Exception as e:
            print(f"Error updating library after source change: {e}")
            self._status('error', f'Error updating library: {e}')

    def files_changed(self, folders):
        """NFOs or pictures in these title folders changed."""
        if self.generator.changed_outside(folders):
            self.update_folders(folders)
            return
        if self.generator.take_over_progress() and self.status_callback:
            self.status_callback('idling', {'message': 'Watch progress updated from Kodi/Jellyfin', 'libraryUpdated': True})

    def update_folders(self, folders):
        ids = {f.name for f in folders}
        names = ', '.join(sorted(ids))
        print(f"Updating {names}")
        self._status('generating', f'Updating {names}...')
        try:
            known = {i['dir'] for i in self.generator.library['items'].values()}
            self.generator.build_library()
            dirs = {str(f) for f in folders}
            posters = [i['poster_url'] for i in self.generator.library['items'].values() if i['dir'] in dirs]
            self._status('idling', {'message': f'Updated {names} - reload to see changes',
                                    'posters': posters, 'libraryUpdated': True})
            self._check_new([f for f in folders if f.is_dir() and str(f) not in known])
        except Exception as e:
            print(f"Error updating {names}: {e}")
            self._status('error', f'Error updating {names}: {e}')

    def _check_new(self, folders):
        """Preflight (scripts/preflight.py) of folders new to the library; its errors,
        if any, go to the browsers as {preflight: report} (only errors in the groups)."""
        by_source = {}
        for f in folders:
            if not self.crawler.list_files(f)[0] and not preflight.unsupported(f):
                continue  # the video may still follow
            source, _ = sources.locate(str(f))
            by_source.setdefault(source, []).append(f.name)
        for source, names in by_source.items():
            *_, report = preflight.check(source.path, source.kind, self.crawler, entries=set(names))
            report['groups'] = [g for g in report['groups'] if g['level'] == 'error']
            report['entries'] = names
            if report['groups']:
                self._status('idling', {'message': f'Problems with {", ".join(names)}', 'preflight': report})
