#!/usr/bin/env python3
"""
Take along: copies titles from other sources into the internal folders (media/movies,
media/series), to watch them with the other drives left at home, and removes such
copies again. A copy becomes another copy of the same card (scripts/copies.py) and
shares the title's cached data (scripts/store.py keys it by kind and folder name).

Files are copied into a hidden staging folder next to the title folders and moved in
once all are there, so the library never sees half a title.
"""

import os
import queue
import shutil
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from send2trash import send2trash

from scripts import sources


class TakeAlong:
    CHUNK = 8 << 20         # bytes per read while copying
    STATUS_EVERY = 1.0      # seconds between two progress messages
    STAGING = '.takealong'  # hidden folder in the internal folder

    def __init__(self, items: Callable[[], Dict], status: Callable, changed: Callable[[Path], None], video_formats):
        self.items = items        # () -> the library's {(type, folder): card}
        self.status = status      # emit_status(status, details)
        self.changed = changed    # (title folder) after it got files or went away
        self.video_formats = {f.lower() for f in video_formats}
        self.jobs = queue.Queue()
        threading.Thread(target=self._worker, daemon=True).start()

    def add(self, entries: List[Dict]):
        """Queue [{type, id, episodes?: ["S01E02"]}]; without episodes a whole title
        (of a series every episode that is not on the internal drive yet)."""
        for entry in entries:
            self.jobs.put((entry['type'], entry['id'], entry.get('episodes')))

    def remove(self, card: Dict):
        """The card's internal copies to the Bin (only when card['removable'])."""
        for copy in card['copies']:
            if sources.is_internal(copy['source']):
                send2trash(copy['dir'])
                self.changed(Path(copy['dir']))

    def _worker(self):
        while True:
            kind, folder_name, episodes = self.jobs.get()
            card = self.items().get((kind, folder_name))
            if card is None:
                continue
            target = sources.internal('series' if kind == 'series' else 'movies')
            drive = sources.place(target.path).split('/')[0]
            try:
                folder, files = self._plan(card, target, episodes)
                if not files:
                    self.status('idling', {'message': f"{card['title']} is on {drive} already"})
                    continue
                self._copy(card['title'], target, drive, folder, files)
            except Exception as e:  # unreachable drive, full disk, ...: the next job still runs
                self.status('error', {'message': f"Taking along {card['title']} failed: {e}", 'showNotification': True})
                continue
            self.status('idling', {'message': f"{card['title']} is on {drive} now", 'showNotification': True})
            self.changed(folder)

    def _plan(self, card: Dict, target, episodes: Optional[List[str]]) -> Tuple[Path, List[Tuple[Path, Path]]]:
        """(title folder in `target`, [(file, path in the title folder)]) of what is missing there."""
        own = next((c for c in card['copies'] if sources.is_internal(c['source'])), None)
        folder = Path(own['dir']) if own else Path(target.path) / Path(card['dir']).name
        if card['type'] == 'movie':
            if card['taken_along']:
                return folder, []
            root = Path(card['dir'])
            files = [(p, p.relative_to(root)) for p in sorted(root.rglob('*'))
                     if p.is_file() and not any(part.startswith('.') for part in p.relative_to(root).parts)]
        else:
            away = set(card['away_episodes']) & set(episodes) if episodes else set(card['away_episodes'])
            videos = [vf for vf in card['video_files']
                      if (f"S{vf['season']:02d}E{vf['episode']:02d}" in away if vf.get('season') else not episodes)]
            files = []
            for vf in videos:
                video, root = Path(vf['file_path']), Path(vf['title_dir'])
                # The video, its subtitles and NFO ("<video>.en.srt"), the title folder's own files (tvshow.nfo)
                for p in [video, *self._files_in(video.parent, video.stem + '.'), *self._files_in(root)]:
                    if p == video or p.suffix.lower().lstrip('.') not in self.video_formats:
                        files.append((p, p.relative_to(root)))
        files = list({rel: (src, rel) for src, rel in files}.values())
        return folder, [(src, rel) for src, rel in files if not (folder / rel).exists()]

    @staticmethod
    def _files_in(folder: Path, prefix: str = '') -> List[Path]:
        return [p for p in folder.iterdir() if p.is_file() and not p.name.startswith('.') and p.name.startswith(prefix)]

    def _copy(self, title: str, target, drive: str, folder: Path, files: List[Tuple[Path, Path]]):
        total = sum(src.stat().st_size for src, _ in files)
        Path(target.path).mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(target.path).free
        if total > free:
            raise OSError(f'{total / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free on {drive}')
        staging = Path(target.path) / self.STAGING / folder.name
        shutil.rmtree(staging, ignore_errors=True)
        done, shown = 0, 0.0
        try:
            for src, rel in files:
                dst = staging / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                with open(src, 'rb') as fin, open(dst, 'wb') as fout:
                    while chunk := fin.read(self.CHUNK):
                        fout.write(chunk)
                        done += len(chunk)
                        if time.monotonic() - shown > self.STATUS_EVERY:
                            shown = time.monotonic()
                            waiting = f' · {self.jobs.qsize()} more waiting' if self.jobs.qsize() else ''
                            self.status('generating', {'message': f'Taking along {title}: {done * 100 // max(total, 1)}% '
                                                                  f'of {total / 1e9:.1f} GB{waiting}'})
                shutil.copystat(src, dst)
            for _, rel in files:
                (folder / rel).parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging / rel, folder / rel)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
