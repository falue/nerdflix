#!/usr/bin/env python3
"""
Tries a downloaded Nerdflix on the system it was made for: makes small films, adds them and
plays them. Changes its library, so only for one without films of its own (.github/workflows).

    <Nerdflix folder>/python/bin/python3 app/test.py <Nerdflix folder>
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import psutil
import requests

FOLDER = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(FOLDER / 'scripts'))
import desktop  # noqa: E402
import service  # noqa: E402

PAGES, MEDIA = service.ADDRESS, 'http://localhost:6375'
os.environ.update(service.environment())  # Windows looks for programs in the PATH of the caller
FILMS = Path(tempfile.mkdtemp(prefix='nerdflix test ')).resolve()
MOVIE = 'Fünf & Fümf (1999)'


def check(name, passed, details=''):
    print('✅' if passed else '❌', name, '' if passed else details, flush=True)
    if not passed:
        raise SystemExit(f'{name}: {details}')


def until(question, seconds=60):
    """The first true answer to `question`, else the last one."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            answer = question()
        except (requests.RequestException, KeyError, ValueError):
            answer = None
        if answer or time.monotonic() > deadline:
            return answer
        time.sleep(0.3)


def run(*command):
    return subprocess.run(command, cwd=FOLDER, capture_output=True, text=True, encoding='utf-8')


def control(command, *options):
    result = run(service.PYTHON, 'scripts/service.py', command, *options)
    check(f'service.py {command}', result.returncode == 0, result.stdout + result.stderr)


def film(path, *codecs, seconds=20):
    path.parent.mkdir(parents=True, exist_ok=True)
    result = run('ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc=d={seconds}:s=320x180:r=25', '-f', 'lavfi', '-i', f'sine=d={seconds}',
                 *(['-i', str(SUBTITLES), '-c:s', 'srt'] if path.suffix == '.mkv' else []), *codecs, str(path))
    check(f'ffmpeg makes {path.suffix}', result.returncode == 0, result.stderr)


def get(address, **more):
    return requests.get(address, timeout=60, **more)


def put(address, data, method='PUT'):
    response = requests.request(method, address, json=data, timeout=60)
    check(f'{method} {address.split("/", 3)[3]}', response.ok, response.text[:500])
    return response.json()


def titles():
    return get(f'{PAGES}/movies.html').text


def encoders():
    return [p for p in service._processes() if p.name().lower().startswith('ffmpeg')]


def segments(path, viewer):
    lines = get(f'{MEDIA}/hls/{quote(path)}?viewer={viewer}').text.splitlines()
    found = [MEDIA + line for line in lines if line.startswith('/hls-seg/')]
    check(f'playlist of {path}', found, lines)
    return found


SUBTITLES = FILMS / 'subtitles.srt'
SUBTITLES.write_text('1\n00:00:01,000 --> 00:00:04,000\nGrüezi 你好\n', encoding='utf-8')
film(FILMS / 'Movies' / MOVIE / 'fünf.mkv', '-c:v', 'libx264', '-c:a', 'ac3')
film(FILMS / 'Movies' / 'Old One (1950)' / 'old.avi', '-c:v', 'mpeg4', '-c:a', 'mp3', seconds=600)
film(FILMS / 'Series' / 'Some Show (2001)' / 'Season 1' / 'Some Show S01E01.mp4', '-c:v', 'libx264', '-c:a', 'aac')

control('start', '--no-browser')
check('library is read', until(lambda: get(f'{PAGES}/api/build-status').json()['ready']))
check('setup page', get(f'{PAGES}/settings.html').ok)
put(f'{MEDIA}/user', {'username': 'Änna'}, 'POST')

# Who may do what
for address in (f'{PAGES}/index.html', f'{PAGES}/api/keys', f'{MEDIA}/user'):
    check('not for a website with its name on this computer', get(address, headers={'Host': 'example.com'}).status_code == 403, address)
SOCKET = 'http://localhost:6374/socket.io/?EIO=4&transport=polling'
check('status not for other websites', get(SOCKET, headers={'Origin': 'http://example.com'}).status_code == 400)
check('status for the pages', get(SOCKET, headers={'Origin': PAGES}).ok)
elsewhere = {'X-Forwarded-For': '203.0.113.9'}  # as Caddy reports another device
check('folders only on this computer', get('http://localhost:6374/api/folders', headers=elsewhere).status_code == (403 if desktop.AVAILABLE else 200))
put(f'{PAGES}/api/keys', {'mdblist_api_key': 'secret-key-1234'})
check('keys are masked', get(f'{PAGES}/api/keys').json()['mdblist_api_key'] == '•' * 12 + '1234')
put(f'{PAGES}/api/keys', {'mdblist_api_key': ''})

# Sources
drives = get(f'{PAGES}/api/folders').json()
check('starting folders', drives['folders'], drives)
listed = get(f'{PAGES}/api/folders', params={'path': str(FILMS)}).json()
check('folder browser', [f['name'] for f in listed['folders']] == ['Movies', 'Series'], listed)
report = get(f'{PAGES}/api/preflight', params={'path': str(FILMS / 'Movies'), 'kind': 'movies'}).text.splitlines()
check('check of a folder', json.loads(report[-1])['titles'] == 2, report)
shown = put(f'{PAGES}/api/sources', [{'path': str(FILMS / 'Movies'), 'kind': 'movies'}, {'path': str(FILMS / 'Series'), 'kind': 'series'}])
print(shown)
ids = {s['kind']: s['id'] for s in shown if s['path'].startswith(str(FILMS))} if isinstance(shown, list) else {
    s['kind']: s['id'] for s in shown['sources'] if s['path'].startswith(str(FILMS))}
check('films in the library', until(lambda: 'Old One' in titles() and 'Fünf' in titles()), titles()[-3000:])
check('page of a film', 'fünf.mkv' in get(f'{PAGES}/media/movies/{quote(MOVIE)}/index.html').text)
check('page of an episode', get(f'{PAGES}/media/series/{quote("Some Show (2001)")}/s1e1.html').ok
      or get(f'{PAGES}/media/series/{quote("Some Show (2001)")}/s01e01.html').ok)
part = get(f'{PAGES}/media/{ids["series"]}/{quote("Some Show (2001)/Season 1/Some Show S01E01.mp4")}', headers={'Range': 'bytes=100-199'})
check('part of a file', part.status_code == 206 and len(part.content) == 100, part.status_code)

# Playing
mkv, avi = f'{ids["movies"]}/{MOVIE}/fünf.mkv', f'{ids["movies"]}/Old One (1950)/old.avi'
for n, address in enumerate(segments(mkv, 'one')):
    segment = get(address)
    check(f'mkv part {n}', segment.ok and segment.content[:1] == b'G', segment.text[:300] if not segment.ok else '')
parts = segments(avi, 'two')
check('avi starts', get(parts[0]).ok)
check('a far ahead encoder pauses', until(lambda: any(p.status() == psutil.STATUS_STOPPED for p in encoders())), encoders())
check('avi jumps', get(parts[100]).ok)
check('avi jumps back', get(parts[1]).ok)
check('a paused encoder goes on', get(parts[45]).ok)
check('still', get(f'{MEDIA}/still/{quote(mkv)}?t=5&w=100').content[:2] == b'\xff\xd8')
check('subtitles', '你好' in get(f'{MEDIA}/subtitles/{quote(mkv)}?stream=0').content.decode() or
      '你好' in get(f'{MEDIA}/subtitles/{quote(mkv)}').content.decode())
progress = {MOVIE: {'percentage': 40, 'timeWatched': 8, 'watched': False, 'lastUpdated': '2026-01-01T00:00:00.000Z'}}
for _ in range(100):  # reading while writing
    assert requests.patch(f'{MEDIA}/user/Änna/settings/media_progress', json=progress).ok
    assert get(f'{MEDIA}/user/Änna/settings').json()['media_progress'] == progress
check('watch progress', True)
print('network:', get(f'{PAGES}/api/network-info').json(), '· drive:', [s.get('place') for s in shown] if isinstance(shown, list) else '')

check('the short fireplace', get(f'{PAGES}/static/video/fireplace-start.webm').content[:4] == b'\x1a\x45\xdf\xa3')

# Changes in the folders
new = FILMS / 'Movies' / 'New One (2005)' / 'new.mkv'
new.parent.mkdir()
shutil.copy(FILMS / 'Movies' / MOVIE / 'fünf.mkv', new)
check('a new film appears', until(lambda: 'New One' in titles()))
single = FILMS / 'Movies' / 'single.one.2006.720p.mkv'
shutil.copy(new, single)
os.utime(single, (time.time() - 60,) * 2)
time.sleep(6)
check('a single video stays', single.exists())
check('moving single videos is set on this computer', requests.put(
    'http://localhost:6374/api/library-settings', json={'single_videos': True}, headers=elsewhere).status_code == (403 if desktop.AVAILABLE else 200))
put(f'{PAGES}/api/library-settings', {'single_videos': True})
check('a single video gets a folder', until(lambda: 'Single One' in titles()))
check('the file is in it', (FILMS / 'Movies' / 'Single One (2006)' / single.name).exists() and not single.exists())
put(f'{PAGES}/api/library-settings', {'single_videos': False})
several = FILMS / 'Movies' / 'Box'
film(several / 'sub' / 'Alpha (1961).mkv', '-c:v', 'libx264', '-c:a', 'aac', seconds=5)
film(several / 'Beta (1962).mkv', '-c:v', 'libx264', '-c:a', 'aac', seconds=5)
(several / 'sub' / 'note.txt').write_text('x')
split = get(f'{PAGES}/api/split-folder', params={'path': str(several)}).json()
check('a folder with several films', split.get('leftovers') == ['sub/note.txt'], split)
put(f'{PAGES}/api/split-folder', {'path': str(several), 'leftovers': {'sub/note.txt': 'trash'}}, 'POST')
check('it is split', (FILMS / 'Movies' / 'Alpha (1961)' / 'Alpha (1961).mkv').exists() and not several.exists())

# A folder with films and series
film(FILMS / 'Both' / 'Gamma (1963)' / 'gamma.mkv', '-c:v', 'libx264', '-c:a', 'aac', seconds=5)
film(FILMS / 'Both' / 'Delta (2003)' / 'Season 1' / 'one.mkv', '-c:v', 'libx264', '-c:a', 'aac', seconds=5)
put(f'{PAGES}/api/sources', [{'path': str(FILMS / 'Movies'), 'kind': 'movies'}, {'path': str(FILMS / 'Series'), 'kind': 'series'},
                             {'path': str(FILMS / 'Both'), 'kind': 'mixed'}])
check('films and series in one folder', until(lambda: get(f'{PAGES}/media/movies/{quote("Gamma (1963)")}/index.html').ok
                                              and get(f'{PAGES}/media/series/{quote("Delta (2003)")}/s1e1.html').ok))

put(f'{PAGES}/api/sources/ignore', {'folder': f'{ids["movies"]}/New One (2005)'}, 'POST')
check('an ignored folder', 'New One' not in titles() and 'Old One' in titles())

# Restarting and stopping
before = {p.pid for p in service._processes()}
put(f'{PAGES}/api/reboot', {}, 'POST')
check('restart', until(lambda: not before & {p.pid for p in service._processes()} and get(f'{PAGES}/api/build-status').json()['ready']),
      f'{before} {service._processes()}')
check('progress is kept', get(f'{MEDIA}/user/Änna/settings/media_progress').json() == progress)
check('films are kept, the ignored folder stays out', 'Old One' in titles() and 'New One' not in titles())
get(segments(avi, 'three')[0])
put(f'{PAGES}/api/shutdown', {}, 'POST')
check('shutdown', until(lambda: not service._processes() and not service.answers(6373)), service._processes())
control('start', '--no-browser')
control('start', '--no-browser')  # a second time: a restart
get(segments(avi, 'four')[0])
control('stop')
check('nothing left running', not service._processes(), service._processes())
logs = ''.join((service.LOGS / name).read_text(encoding='utf-8', errors='replace') for name in ('server.out', 'media_api.out'))
check('no errors in the logs', 'Traceback' not in logs, logs[logs.find('Traceback'):][:3000])
shutil.rmtree(FILMS, ignore_errors=True)
print('All good')
