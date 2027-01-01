#!/usr/bin/env python3
"""
Preflight: what the library scan (scripts/crawler.py) will make of a folder
before it is added as a media source. Read-only.

    python -m scripts.preflight movies|series|mixed /Volumes/Drive/Movies [more folders] [--no-probe] [--health]

Every video is opened with ffprobe to find damaged files (about a minute per
1000 videos on a USB drive); --no-probe skips that. --health also reads every
video to the end and decodes a few pictures across it (slower: the whole file
is read).
"""

import argparse
import json
import os
import re
import subprocess
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from scripts import sources
from scripts.store import get_store
from scripts.crawler import DISC_FOLDERS, EPISODE_NUMBER, PARTS, SEASON_DOT_EPISODE, MediaCrawler, copy_in_progress

# Video formats the scan does not read, with what to do (by file extension)
UNSUPPORTED = {
    **dict.fromkeys(('iso', 'img'), 'disc images are not supported: convert them to one MKV or MP4 file (e.g. with MakeMKV or HandBrake)'),
    **dict.fromkeys(('rmvb', 'rm', 'divx', 'ogm'), 'this video format is not supported: convert it to MKV or MP4'),
    **dict.fromkeys(('rar', 'zip', '7z'), 'packed in an archive: unpack it'),
}

# Shown in this order; 'note' is no problem, 'info' only on the command line
GROUPS = {
    'not_added': ('error', 'Will not be added', None),
    'broken': ('error', 'Cannot be played', 'The file is damaged, incomplete or unreadable. Replace it.'),
    'unhealthy': ('error', 'Damaged or incomplete', 'Playback can stop or show errors. Replace the file.'),
    'copying': ('warn', 'Still being copied or downloaded', 'Added once the copy is finished; not checked yet.'),
    'collection': ('warn', 'Several movies in one folder', 'Shown as one title that plays them one after another. '
                   'To list them separately, give each movie its own folder named "Title (Year)" ("Split into folders" does that).'),
    'unclear': ('warn', 'Several films, or a series?', 'Shown as one film that plays them one after another. For a series, '
                'name the files like "Show S01E01". Several films each need their own folder named "Title (Year)".'),
    'as_series': ('warn', 'Will be added as a series', 'The file names have episode numbers (S01E01, 1x01). '
                  'If it is a movie, remove them from the file names.'),
    'no_episodes': ('warn', 'No episode numbers in the file names', 'Episodes are numbered in file name order. '
                    'Name the files like "Show S01E01" for the right order and episode details.'),
    'duplicate': ('note', 'Possible duplicates', 'Copies of the same film are shown once and play the best one; '
                  'different cuts are listed side by side. Delete a copy if you need the space.'),
    'in_library': ('note', 'Already in the library', 'Shown once and plays the best copy (switch on the title page); '
                   'different cuts are listed side by side. Delete a copy if you need the space.'),
    'healthy': ('ok', 'Healthy', None),
    'codecs': ('info', 'Video codecs (anything but h264 is converted while playing)', None),
}

NAMING = {'not_added', 'collection', 'unclear', 'as_series', 'no_episodes'}  # the page offers the naming help


def check(folder, kind: str, crawler: MediaCrawler, probe: bool = True, entries=None, health: bool = False):
    """Yields {checked, total} after each video opened with ffprobe, then the report:
    {path, kind, titles, videos, health, groups: [{level, label, solution, naming, items: [{text, paths}]}]};
    `paths`: the folders or files an item is about. `entries`: only these subfolder names;
    `health`: also read and sample every video (see _video_health)."""
    root = Path(os.path.expanduser(str(folder)))
    found = defaultdict(list)  # group key -> items

    def report(key, text, *paths, **more):
        found[key].append({'text': text, 'paths': [str(p) for p in paths], **more})
    titles, videos, names = 0, [], defaultdict(list)  # names: (series?, normalized title) -> [(folder, year)]

    real = os.path.realpath(root)
    ignored = {name for source in sources.all_sources() if source.real == real for name in source.ignored}
    for entry in sorted(root.iterdir()):
        name = entry.name
        if sources.is_hidden(name) or name in ignored or (entries is not None and name not in entries):
            continue
        if not entry.is_dir():
            if crawler.is_video_file(name) and not get_store().settings['single_videos']:
                report('not_added', f'{name}: video directly in the folder: put it in its own folder named "Title (Year)"', entry)
            continue
        if copy_in_progress(entry):
            report('copying', name, entry)
            continue
        video_files, _ = crawler.list_files(entry)
        if not video_files:
            report('not_added', f'{name}: {_missing_video_reason(entry)}', entry)
            continue
        titles += 1
        videos += [Path(v.path) for v in video_files]
        title, year, is_series, _ = crawler.classify(entry, video_files, kind)
        names[is_series, re.sub(r'[^a-z0-9]', '', title.lower())].append((name, year))
        if kind == 'movies' or not is_series:
            mains = [v for v in video_files if not v.extra]
            if is_series:
                report('as_series', name, entry)
            elif len(mains) > 1 and not all(PARTS.search(v.filename) for v in mains):
                # split: the folders "Split into folders" makes (MediaCrawler.split_folder)
                report('collection' if kind == 'movies' else 'unclear', f'{name}  ({len(mains)}: {", ".join(v.filename for v in mains)})', entry,
                       split=list(crawler.split_plan(entry, video_files) or []))
        elif not any(crawler.parse_filename(v.filename)[2] or SEASON_DOT_EPISODE.search(Path(v.filename).stem)
                     or EPISODE_NUMBER.search(v.filename) for v in video_files):
            report('no_episodes', name, entry)

    for same in names.values():
        # Same title: a duplicate unless both have different years ("Dune (1984)", "Dune (2021)")
        if len(same) > 1 and (len({y for _, y in same}) < len(same) or any(y is None for _, y in same)):
            report('duplicate', ' | '.join(n for n, _ in same), *(root / n for n, _ in same))

    folder_names = {n for same in names.values() for n, _ in same}
    for source in sources.all_sources():
        if source.real == real:
            continue
        if sources.is_inside(real, source.real) or sources.is_inside(source.real, real):
            report('in_library', f'The whole folder overlaps the source "{source.name}" ({source.path})', root, source.path)
        elif (source.kind == kind or sources.MIXED in (source.kind, kind)) and sources.is_available(source):
            for name in sorted(folder_names & {p.name for p in Path(source.path).iterdir() if p.is_dir() and not source.skips(p.name)}):
                report('in_library', f'{name}  (also in "{source.name}")', root / name, Path(source.path) / name)

    if probe:
        codecs = Counter()
        pool = ThreadPoolExecutor(8)
        try:
            # Counted as they finish: one slow video does not hold up the count
            futures = {pool.submit(_probe, v, health): v for v in videos}
            for checked, future in enumerate(as_completed(futures), 1):
                path, (codec, error, damage) = futures[future], future.result()
                if error:
                    report('broken', f'{path.relative_to(root)}: {error}', path)
                else:
                    codecs[codec] += 1
                if damage:
                    report('unhealthy', f'{path.relative_to(root)}: {damage}', path)
                elif health and not error:
                    report('healthy', str(path.relative_to(root)), path)
                yield {'checked': checked, 'total': len(videos)}
        finally:
            # Also when the caller stops early: videos not opened yet are skipped
            pool.shutdown(cancel_futures=True)
        for key in ('broken', 'unhealthy', 'healthy'):
            found[key].sort(key=lambda item: item['text'])
        for codec, n in codecs.most_common():
            report('codecs', f'{codec}: {n}')

    yield {
        'path': str(root), 'kind': kind, 'titles': titles, 'videos': len(videos), 'health': probe and health,
        'groups': [{'level': level, 'label': label, 'solution': solution, 'naming': key in NAMING, 'items': found[key]}
                   for key, (level, label, solution) in GROUPS.items() if found[key]],
    }


def _extensions(folder: Path) -> list:
    return sorted({p.suffix.lower().lstrip('.') for p in folder.rglob('*') if p.is_file() and not p.name.startswith('.')} - {''})


def unsupported(folder: Path):
    """Why the scan cannot read what is in a folder without videos, or None"""
    if any((folder / name).is_dir() for name in DISC_FOLDERS):
        return 'DVD or Blu-ray disc folder (VIDEO_TS, BDMV) is not supported: convert it to one MKV or MP4 file (e.g. with MakeMKV or HandBrake)'
    return next((UNSUPPORTED[e] for e in _extensions(folder) if e in UNSUPPORTED), None)


def _missing_video_reason(folder: Path) -> str:
    if reason := unsupported(folder):
        return reason
    extensions = _extensions(folder)
    if not extensions:
        return 'empty folder'
    return f'no video file (only {", ".join(extensions)}): add the video or remove the folder'


def _probe(path: Path, health: bool):
    """(codec, why it cannot be played, damage found by the health check), each or None"""
    codec, error = _video_codec(path)
    return codec, error, _video_health(path) if health and not error else None


def _video_health(path: Path):
    """None, or the first error from reading every packet (finds cut off and damaged
    files) and decoding the keyframes of 2 seconds at 5 points. Damage inside a picture
    is only found there; decoding everything would take minutes per file."""
    def first_error(*command):
        result = subprocess.run(command, capture_output=True, text=True)
        # Not from the null output ("[null @ 0x...]": e.g. VOB timestamps), without the "[matroska @ 0x...] " in front
        return next((re.sub(r'^(\[[^]]*\] )+', '', line) for line in result.stderr.splitlines()
                     if line.strip() and not line.startswith('[null @')), None), result.stdout
    error, _ = first_error('ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-map', '0', '-c', 'copy', '-f', 'null', '-')
    if error:
        return error
    _, duration = first_error('ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path))
    intervals = ','.join(f'{float(duration or 0) * p:.1f}%+2' for p in (0, .25, .5, .75, .97))
    # Keyframes only: files without an index (MPEG-TS, VOB) start reading between keyframes
    error, _ = first_error('ffprobe', '-v', 'error', '-skip_frame', 'nokey', '-select_streams', 'v:0', '-read_intervals', intervals,
                           '-show_entries', 'frame=pts_time', '-of', 'csv=p=0', str(path))
    return error


def _video_codec(path: Path):
    """(codec of the first video stream, None) or (None, why it cannot be played)"""
    try:
        if path.stat().st_size == 0:
            return None, 'empty file (0 bytes)'
    except OSError as e:
        return None, e.strerror
    result = subprocess.run(
        ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name',
         '-of', 'default=nw=1:nk=1', str(path)], capture_output=True, text=True)
    if result.returncode != 0:
        # Last line, without the "<path>: " ffprobe puts in front
        return None, (result.stderr.strip().splitlines() or ['ffprobe failed'])[-1].removeprefix(f'{path}: ')
    codec = result.stdout.split('\n')[0].strip()
    return (codec, None) if codec else (None, 'no video stream')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Check folders before adding them as media sources.')
    parser.add_argument('kind', choices=sources.SOURCE_KINDS)
    parser.add_argument('folders', nargs='+')
    parser.add_argument('--no-probe', action='store_true', help='do not open every video with ffprobe')
    parser.add_argument('--health', action='store_true', help='also read every video and decode a few pictures')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    crawler = MediaCrawler(str(sources.BASE_DIR / 'config.yaml'))
    for folder in args.folders:
        *_, report = check(folder, args.kind, crawler, not args.no_probe, health=args.health)
        if args.json:
            print(json.dumps(report, indent=2))
            continue
        print(f"\n{report['path']} ({report['kind']}): {report['titles']} titles, {report['videos']} videos")
        for group in report['groups']:
            print(f"\n  [{group['level']}] {group['label']}: {len(group['items'])}")
            if group['solution']:
                print(f"  → {group['solution']}")
            for item in group['items']:
                print(f"    {item['text']}")
