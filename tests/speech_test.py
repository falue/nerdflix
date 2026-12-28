#!/usr/bin/env python3
"""
Tests the jump to speech (scripts/speech.py, /speech, allWebPlayer.js) with a film that has
subtitles in it. Uses its own ports and changes nothing; the player part needs Google Chrome.

    venv/bin/python tests/speech_test.py <film> [unittest options, e.g. -k Player]

speech_timeline.py shows the same to look at and listen to.
"""

import json
import logging
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from bisect import bisect_left
from pathlib import Path
from urllib.parse import quote

import psutil
import requests
import simple_websocket
from flask import Flask
from werkzeug.serving import make_server

TEMP = Path(tempfile.mkdtemp(prefix='nerdflix speech '))
tempfile.tempdir = str(TEMP)  # HLS segments: not among those of a running Nerdflix
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import media_api, sources, speech  # noqa: E402

FILM = Path(sys.argv.pop(1)).expanduser().resolve()
sources.SOURCES_FILE = TEMP / 'sources.json'
sources.SOURCES_FILE.write_text(json.dumps([{'id': 'test', 'path': str(FILM.parent), 'kind': 'movies'}]))
VIDEO_PATH = quote(f'test/{FILM.name}')
PROBE = media_api.run_ffprobe(FILM)
AUDIO = media_api.get_audio_streams(PROBE)
DURATION = float(PROBE['format']['duration'])
logging.getLogger('werkzeug').setLevel(logging.ERROR)
random.seed(1)


def ffmpeg(*options):
    return subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *map(str, options)], check=True, capture_output=True).stdout


def language(stream):
    return stream.get('tags', {}).get('language', '?')


def milliseconds(times):
    times = sorted(t * 1000 for t in times)
    return f'median {statistics.median(times):.0f} ms, slowest {times[-1]:.0f} ms'


class Onsets(unittest.TestCase):
    """The rule, with half a second without speech (25 frames of 20 ms)."""

    def find(self, pattern, quiet=False, pause=0.5, needed=6):
        return speech.onsets(speech.without_clicks([c == '#' for c in pattern], needed), quiet, pause)

    def test_pause(self):
        self.assertEqual(self.find('#' * 20 + '.' * 25 + '#' * 20), [45])
        self.assertEqual(self.find('#' * 20 + '.' * 24 + '#' * 20), [])

    def test_beginning(self):
        self.assertEqual(self.find('#' * 20), [])  # began before
        self.assertEqual(self.find('#' * 20, quiet=True), [0])

    def test_click_is_no_speech_and_no_end_of_a_pause(self):
        self.assertEqual(self.find('.' * 30 + '##' + '.' * 30), [])
        self.assertEqual(self.find('.' * 15 + '##' + '.' * 15 + '#' * 20), [32])

    def test_shortest_speech(self):
        for length in (10, 15, 30, 31, 45):
            for needed in (10, 30):
                self.assertEqual(self.find('.' * 30 + '#' * length + '.' * 30, pause=0.06, needed=needed), [30] if length >= needed else [])

    def test_nothing(self):
        self.assertEqual(self.find(''), [])
        self.assertEqual(self.find('.' * 100, quiet=True), [])


class Decoding(unittest.TestCase):
    def test_time_in_the_file(self):
        """A beep at 5 s, in a track that starts 2 s late."""
        file = TEMP / 'beep.mkv'
        ffmpeg('-f', 'lavfi', '-i', 'color=s=64x64:d=10', '-itsoffset', 2, '-f', 'lavfi', '-i',
               'aevalsrc=if(between(t\\,3\\,4)\\,sin(3000*t)\\,0):d=8:s=48000', '-c:a', 'aac', '-c:v', 'libx264', file)
        for start, end in ((0, 10), (1, 9), (4.5, 5.5)):
            pcm = memoryview(speech.decode(file, start, end, 0)).cast('h')
            beep = next(i for i, sample in enumerate(pcm) if abs(sample) > 3000) / speech.SAMPLE_RATE + start
            self.assertAlmostEqual(beep, 5, delta=0.05, msg=f'from {start}')

    def test_silence(self):
        file = TEMP / 'silence.m4a'
        ffmpeg('-f', 'lavfi', '-i', 'anullsrc=d=10', file)
        self.assertEqual(speech.starts(file, 0, 10), [])
        self.assertEqual(speech.starts(file, 20, 30), [])  # after the end


class Api(unittest.TestCase):
    client = media_api.app.test_client()

    def get(self, path=VIDEO_PATH, **params):
        return self.client.get(f'/speech/{path}', query_string=params)

    def test_every_audio_track(self):
        found = []
        for stream in range(len(AUDIO)):
            response = self.get(start=DURATION / 3, end=DURATION / 3 + 60, stream=stream)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json, sorted(response.json))
            self.assertTrue(all(DURATION / 3 <= t < DURATION / 3 + 60 for t in response.json))
            found.append(response.json)
        self.assertTrue(any(found))
        if len(AUDIO) > 1:
            self.assertTrue(any(other != found[0] for other in found), 'every track gives the same')

    def test_wrong_requests(self):
        for params in ({}, {'start': 5}, {'start': 5, 'end': 5}, {'start': -1, 'end': 5}, {'start': 0, 'end': 61},
                       {'start': 'nan', 'end': 5}, {'start': 0, 'end': 'inf'}, {'start': 0, 'end': 5, 'stream': len(AUDIO)},
                       {'start': 0, 'end': 5, 'stream': -1}):
            self.assertEqual(self.get(**params).status_code, 400, params)
        self.assertEqual(self.get('test/none.mp4', start=0, end=5).status_code, 404)
        self.assertIn(self.get('test/../../x.mp4', start=0, end=5).status_code, (403, 404))

    def test_end_of_the_film(self):
        self.assertEqual(self.get(start=DURATION - 5, end=DURATION + 5).status_code, 200)
        self.assertEqual(self.get(start=DURATION + 10, end=DURATION + 20).json, [])

    def test_pieces_give_the_same_as_the_whole(self):
        """It does not matter in which ranges the player asks."""
        same = total = 0
        for start in range(600, int(DURATION) - 60, 1200):
            whole = speech.starts(FILM, start, start + 60)
            pieces = [t for s in range(start, start + 60, 10) for t in speech.starts(FILM, s, s + 10)]
            same += sum(any(abs(t - p) < 0.1 for p in pieces) for t in whole)
            total += max(len(whole), len(pieces))
        print(f'\n   in 10 s pieces: {same} of {total} starts the same as in 60 s ones')
        self.assertGreater(same, 0.95 * total)


class Accuracy(unittest.TestCase):
    """Against the subtitles in the film. They also show where the detector is wrong: music and noise."""
    MINUTES = 30  # of the film, spread over it

    def lines(self, track):
        """[(start, end)] of the subtitle in the language of the audio track, else of the first"""
        streams = [s for s in PROBE['streams'] if s['codec_type'] == 'subtitle']
        index = next((i for i, s in enumerate(streams) if language(s) == language(AUDIO[track])), 0)
        vtt = ffmpeg('-i', FILM, '-map', f'0:s:{index}', '-f', 'webvtt', 'pipe:1').decode()
        seconds = r'(?:(\d+):)?(\d+):(\d+\.\d+)'
        times = [[float(x or 0) for x in m] for m in re.findall(f'{seconds} --> {seconds}', vtt)]
        return language(streams[index]), [(a * 3600 + b * 60 + c, d * 3600 + e * 60 + f) for a, b, c, d, e, f in times]

    def test_against_subtitles(self):
        def near(times, others):
            others = [-1e9, *sorted(others), 1e9]
            return sum(min(t - others[(i := bisect_left(others, t)) - 1], others[i] - t) <= 0.5 for t in times) / max(1, len(times))

        ranges = [int(DURATION * (i + 0.5) / self.MINUTES) for i in range(self.MINUTES)]
        shifts = (7.3, -11.1, 23.7, -31.9)  # the same times elsewhere: what chance finds
        for track in range(len(AUDIO)):
            subtitle, lines = self.lines(track)
            dialogue, last = [], 0.0  # lines after half a second without one
            for start, end in sorted(lines):
                if start - last >= 0.5 and any(r <= start < r + 60 for r in ranges):
                    dialogue.append(start)
                last = max(last, end)
            found = [t for r in ranges for t in speech.starts(FILM, r, r + 60, track)]
            recall, chance = near(dialogue, found), statistics.mean(near([t + s for t in dialogue], found) for s in shifts)
            outside = sum(not any(a - 0.5 <= t <= b for a, b in lines) for t in found) / max(1, len(found))
            print(f'\n   track {track} {language(AUDIO[track])} (subtitle {subtitle}): {len(found)} starts, '
                  f'{recall:.0%} of {len(dialogue)} dialogue starts found (by chance {chance:.0%}), {outside:.0%} of the starts without a line', end='')
            self.assertGreater(recall, chance)
        print()


class Speed(unittest.TestCase):
    def test_analysis(self):
        for track in range(len(AUDIO)):
            decoding, everything = [], []
            for seconds in (10, 40):
                for _ in range(8):
                    start = random.uniform(0, DURATION - 60)
                    t = time.perf_counter()
                    speech.decode(FILM, start, start + seconds, track)
                    decoding.append(time.perf_counter() - t)
                    t = time.perf_counter()
                    speech.starts(FILM, start, start + seconds, track)
                    everything.append(time.perf_counter() - t)
            print(f'\n   track {track}: FFmpeg {milliseconds(decoding)}; with VAD {milliseconds(everything)}', end='')
            self.assertLess(statistics.median(everything), 5)  # the window is 15 s ahead
        print()


PAGE = '''<!DOCTYPE html><link rel="stylesheet" href="/static/css/allWebPlayer.css">
<video class="allWebPlayer" muted><source src="/media/%s"></video>
<script>
  window.TRANSCODE_SERVER_URL = 'http://localhost:%d';
  window.settings = { seekToSpeech: true };
  window.getPlayerSettings = () => settings;
  // What the player gets from /speech; `broken`: it fails, `delay`: it takes long
  window.answers = []; window.asked = []; window.broken = false; window.delay = 0;
  const realFetch = window.fetch;
  window.fetch = async (url, options) => {
    if (!String(url).includes('/speech/')) return realFetch(url, options);
    const params = new URL(url).searchParams;
    const range = { start: +params.get('start'), end: +params.get('end'), stream: +params.get('stream') };
    asked.push(range);
    await new Promise((resolve) => setTimeout(resolve, delay));
    if (broken) return new Response('', { status: 500 });
    const response = await realFetch(url, options);
    answers.push({ ...range, starts: await response.clone().json() });
    return response;
  };
</script>
<script src="/static/js/userSettings.js"></script><script src="/static/js/allWebPlayer.js"></script>
<script>window.ready = AllWebPlayer.init({ controls: ['play', 'time', 'seekBar', 'settings'] }).then(() => { window.v = AllWebPlayer.getVideo(); });</script>'''
CHROME = next(filter(None, ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' if sys.platform == 'darwin' else None,
                            shutil.which('google-chrome'), shutil.which('chrome'), shutil.which('chromium'))), None)


@unittest.skipUnless(CHROME and os.path.exists(CHROME), 'needs Google Chrome')
class Player(unittest.TestCase):
    """The real player in a browser, with the real media API."""

    @classmethod
    def setUpClass(cls):
        page = Flask('page', static_folder=str(ROOT / 'static'))
        page.add_url_rule('/', 'player', lambda: PAGE % (VIDEO_PATH, media.port))
        media = make_server('localhost', 0, media_api.app, threaded=True)
        pages = make_server('localhost', 0, page, threaded=True)
        for server in (media, pages):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            cls.addClassCleanup(server.shutdown)
        cls.address = f'http://localhost:{pages.port}/'

        profile = TEMP / 'chrome'
        chrome = subprocess.Popen([CHROME, '--headless', '--remote-debugging-port=0', f'--user-data-dir={profile}', '--no-first-run',
                                   '--mute-audio', '--autoplay-policy=no-user-gesture-required', 'about:blank'], stderr=subprocess.DEVNULL)
        cls.addClassCleanup(lambda: (chrome.terminate(), chrome.wait()))
        port_file = profile / 'DevToolsActivePort'
        while not (port_file.exists() and port_file.read_text().count('\n')):
            time.sleep(0.1)
        tabs = requests.get(f'http://127.0.0.1:{port_file.read_text().split()[0]}/json', timeout=10).json()
        cls.browser = simple_websocket.Client(next(t for t in tabs if t['type'] == 'page')['webSocketDebuggerUrl'], max_message_size=None)
        cls.addClassCleanup(cls.browser.close)
        cls.calls = 0

    def call(self, method, **params):
        type(self).calls += 1
        self.browser.send(json.dumps({'id': self.calls, 'method': method, 'params': params}))
        while (message := json.loads(self.browser.receive(timeout=60))).get('id') != self.calls:
            pass
        return message['result']

    def js(self, code):
        result = self.call('Runtime.evaluate', expression=code, awaitPromise=True, returnByValue=True)
        self.assertNotIn('exceptionDetails', result, code)
        return result['result'].get('value')

    def until(self, code, seconds=30):
        deadline = time.monotonic() + seconds
        while not (value := self.js(code)):
            self.assertLess(time.monotonic(), deadline, f'never: {code}')
            time.sleep(0.1)
        return value

    def setUp(self):
        self.call('Page.navigate', url=self.address)
        self.until('document.readyState === "complete"')
        self.js('localStorage.clear()')  # of the test before
        self.call('Page.navigate', url=self.address + '?')
        self.until('window.ready && ready.then(() => v.readyState >= 1 && v.dataset.playbackMode)')
        self.track = 0
        self.js('AllWebPlayer.setAudioStream(v, 0).then(() => 0)')

    def go(self, position):
        """Seeks and waits until everything around it is analysed."""
        self.js(f'AllWebPlayer.seek(v, {position})')
        self.until(f'!v.seeking && Math.abs(v.currentTime - {position}) < 1 && v.readyState >= 2')
        self.until(self.covered(position))

    def covered(self, position):
        return f'[-14, 0, 14].every((d) => answers.some((a) => a.stream === {self.track} && a.start <= {position} + d && {position} + d < a.end))'

    def starts(self):
        return self.js(f'answers.filter((a) => a.stream === {self.track}).flatMap((a) => a.starts).sort((a, b) => a - b)')

    def press(self, seconds):
        """(position before, after, ms the press took)"""
        return self.js(f'''(() => {{ const before = v.currentTime, t = performance.now(); AllWebPlayer.skipBy(v, {seconds}, true);
            return [before, AllWebPlayer.currentTime(v), performance.now() - t]; }})()''')

    def subtitle_starts(self):
        return self.js(f'''fetch(`${{TRANSCODE_SERVER_URL}}/subtitles/{VIDEO_PATH}?stream=0`).then((r) => r.text()).then((t) =>
            [...t.matchAll(/(?:(\\d+):)?(\\d+):(\\d+\\.\\d+) -->/g)].map((m) => (m[1] || 0) * 3600 + m[2] * 60 + +m[3]))''')

    def expected(self, before, seconds, *sources):
        """By the first source that has a start within reach"""
        starts = next((starts for starts in sources if self.reachable(starts, before, seconds)), [])
        targets = self.reachable(starts, before, seconds)
        return (min(targets) if seconds > 0 else max(targets)) - 0.05 if targets else before + seconds

    def reachable(self, starts, before, seconds):
        if seconds > 0:
            return [t for t in starts if before + seconds / 3 <= t <= before + seconds]
        return [t for t in starts if before + seconds <= t <= before + seconds / 3]

    def seeks(self, offset=0):
        took, jumped = [], 0
        subtitle = self.subtitle_starts()
        self.press(5)  # loads it in the player too
        self.until('performance.getEntriesByType("resource").filter((r) => r.name.includes("/subtitles/")).length > 1')
        for position in (DURATION * 0.2, DURATION * 0.4, DURATION * 0.6):
            for seconds in (3, 5, 10, -3, -5, -10):
                self.go(position)
                starts = [t + offset for t in self.starts()]
                before, after, ms = self.press(seconds)
                target = self.expected(before, seconds, starts, subtitle)
                self.assertAlmostEqual(after, target, delta=0.02, msg=f'{seconds} s from {before}, starts {starts}')
                jumped += target != before + seconds
                took.append(ms / 1000)
        self.assertGreater(jumped, 0)
        self.assertLess(max(took), 0.05)
        print(f'\n   {self.js("v.dataset.playbackMode")}: {len(took)} seeks, {jumped} to speech; the press took {max(took) * 1000:.1f} ms at most')

    def track_with(self, direct):
        """Selects an audio track that plays directly, or needs HLS."""
        for track in range(len(AUDIO)):
            self.track = track
            self.js(f'AllWebPlayer.setAudioStream(v, {track}).then(() => 0)')
            if (self.js('v.dataset.playbackMode') == 'direct') == direct:
                return self.until('v.readyState >= 2')
        self.skipTest(f'no audio track for {"direct" if direct else "HLS"} playback')

    def test_seeks_direct(self):
        self.track_with(direct=True)
        self.seeks()

    def test_seeks_hls(self):
        self.track_with(direct=False)
        self.seeks()

    def test_audio_offset(self):
        """The sound comes 0.5 s later, and so do the places to jump to."""
        self.js("""for (let i = 0; i < 10; i++) document.querySelector('[aria-label="Audio offset +50 ms"]').click()""")
        self.until('v.dataset.playbackMode !== "direct" && v.readyState >= 2')
        self.seeks(offset=0.5)

    def test_paused_seeks_before_the_end_of_a_segment(self):
        self.track_with(direct=False)
        ends = self.js("""fetch(performance.getEntriesByType('resource').map((r) => r.name).findLast((name) => name.includes('/hls/')))
            .then((r) => r.text()).then((t) => { let end = 0; return [...t.matchAll(/EXTINF:([\\d.]+)/g)].map((m) => end += Number(m[1])); })""")
        for i, before in enumerate((0.02, 0.08, 0.12, 0.16, 0.2, 0.24, 0.3)):
            position = ends[len(ends) // 2 + i * 9] - before
            self.js(f'AllWebPlayer.seek(v, {position})')
            self.until(f'!v.seeking && v.readyState >= 3 && Math.abs(v.currentTime - {position}) <= 0.11', seconds=10)

    def test_effect_on_loading(self):
        """From a seek until the film can play on, while it is re-encoded: with and without the analysis."""
        self.track_with(direct=False)
        self.js("""(() => { const q = document.querySelector('.qualitySelect'); q.value = 'low'; q.dispatchEvent(new Event('change')); })()""")
        self.until('performance.getEntriesByType("resource").some((r) => r.name.includes("q=low")) && v.readyState >= 3')
        took = {True: [], False: []}
        for i in range(12):
            on = i % 2 == 0
            took[on].append(self.js(f"""(async () => {{ settings.seekToSpeech = {json.dumps(on)}; const t = performance.now();
                const target = {DURATION * (0.1 + i * 0.06)};
                AllWebPlayer.seek(v, target);
                while (v.seeking || v.readyState < 3 || Math.abs(v.currentTime - target) > 1) await new Promise((resolve) => setTimeout(resolve, 5));
                return performance.now() - t; }})()""") / 1000)
            time.sleep(1.5)
        print(f'\n   Re-encoding, seek until it can play: with the analysis {milliseconds(took[True])}; without {milliseconds(took[False])}')
        self.assertLess(statistics.median(took[True]), statistics.median(took[False]) * 1.3 + 0.1)

    def test_other_audio_track(self):
        if len(AUDIO) < 2:
            self.skipTest('one audio track only')
        self.go(DURATION * 0.4)
        self.track = 1
        self.js('asked.length = 0; AllWebPlayer.setAudioStream(v, 1).then(() => 0)')
        self.js('v.play()')
        self.until(self.covered(DURATION * 0.4))
        self.assertEqual(self.js('[...new Set(asked.map((a) => a.stream))]'), [1])

    def test_only_missing_ranges_while_playing(self):
        self.go(DURATION * 0.4)
        first = self.js('asked.length')
        self.js('v.playbackRate = 4; v.play()')
        self.until(f'v.currentTime > {DURATION * 0.4 + 25}')
        self.js('v.pause()')
        ranges = self.js('asked')
        seconds = [s for r in ranges for s in range(int(r['start']), int(r['end']))]
        self.assertEqual(len(seconds), len(set(seconds)), f'asked twice: {ranges}')
        self.assertGreater(len(ranges), first)

    def test_does_not_wait_for_the_analysis(self):
        self.js(f'delay = 100000; AllWebPlayer.seek(v, {DURATION * 0.4})')
        self.until(f'asked.some((a) => a.start > {DURATION * 0.3}) && !v.seeking')
        self.assertLess(self.press(5)[2], 50)

    def test_subtitles_when_there_is_no_analysis(self):
        self.js(f'broken = true; AllWebPlayer.seek(v, {DURATION * 0.4})')
        self.press(5)  # loads the subtitle
        time.sleep(8)
        subtitle = self.subtitle_starts()
        line = next(t for t in subtitle if t > DURATION * 0.4)
        self.js(f'AllWebPlayer.seek(v, {line - 3})')
        self.until('!v.seeking && v.readyState >= 2')
        before, after, _ = self.press(5)
        self.assertAlmostEqual(after, self.expected(before, 5, subtitle), delta=0.02)
        self.assertFalse(self.js(f'answers.some((a) => a.start > {DURATION * 0.3})'))

    def test_switched_off(self):
        self.js(f'settings.seekToSpeech = false; asked.length = 0; AllWebPlayer.seek(v, {DURATION * 0.4})')
        time.sleep(1)
        self.assertEqual(self.js('asked.length'), 0)


if __name__ == '__main__':
    try:
        unittest.main(verbosity=2, warnings='ignore')
    finally:
        for encoder in psutil.Process().children():
            encoder.kill()
        shutil.rmtree(TEMP, ignore_errors=True)
