#!/usr/bin/env python3
"""
Shows where the jump to speech lands in five minutes of a film: speech in the sound, subtitle lines,
and from any point the jump by the sound, by the subtitles and without either. Opens in the browser.

    venv/bin/python tests/speech_timeline.py [film] [start in minutes]

The film can also be chosen on the page, and the detection tuned there; the values belong into
scripts/speech.py (`nearest`: nearestStart in static/js/allWebPlayer.js).
With `pip install pysilero-vad` a second, more accurate detector marks the speech in the waveform,
and can be tried in place of the first.
"""

import functools
import glob
import re
import subprocess
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path

from flask import Flask, jsonify, request, send_file

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts import desktop, media_api, speech  # noqa: E402

try:
    from pysilero_vad import SileroVoiceActivityDetector
except ImportError:
    SileroVoiceActivityDetector = None

PORT = 7380
TEMP = tempfile.TemporaryDirectory(prefix='nerdflix timeline ')
app = Flask(__name__, static_folder=str(ROOT / 'static'))


def ffmpeg(*options):
    return subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *map(str, options)], check=True, capture_output=True).stdout


def language(stream):
    return stream.get('tags', {}).get('language', '?')


def blocks(flags):
    """[start, end] of each run of true frames, in seconds"""
    edges = [i for i, (a, b) in enumerate(zip([False, *flags], [*flags, False])) if a != b]
    return [[a * speech.FRAME_SECONDS, b * speech.FRAME_SECONDS] for a, b in zip(edges[::2], edges[1::2])]


class Excerpt:
    """Five minutes of a film. `start` in seconds, else a third into it"""

    def __init__(self, film: Path, start=None):
        self.film, self.probe = film, media_api.run_ffprobe(film)
        self.audio = media_api.get_audio_streams(self.probe)
        if not self.audio or not any(s['codec_type'] == 'video' for s in self.probe['streams']):
            raise ValueError(f'No film with sound: {film.name}')
        duration = float(self.probe['format']['duration'])
        start = duration / 3 if start is None else start
        self.start = int(max(0, min(start, duration - 300)) // 10 * 10)  # the player analyses from ten to ten seconds
        self.seconds = min(300, duration - self.start)

    @functools.cache
    def clip(self, track):
        file = Path(TEMP.name) / f'{id(self)}-{track}.mp4'
        ffmpeg('-ss', self.start, '-t', self.seconds, '-i', self.film, '-map', '0:v:0', '-map', f'0:a:{track}', '-vf', 'scale=-2:480',
               '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-g', 24, '-c:a', 'aac', '-ac', 2, '-movflags', 'faststart', file)
        return file

    @functools.cache
    def sound(self, track):
        return speech.decode(self.film, self.start, self.start + self.seconds, track)

    @functools.cache
    def reference(self, track):
        """How likely each frame is speech, says the second detector"""
        chunks = list(SileroVoiceActivityDetector().process_chunks(self.sound(track)))
        return [chunks[min(len(chunks) - 1, int(i * speech.FRAME_SECONDS * speech.SAMPLE_RATE / 512))]
                for i in range(len(self.sound(track)) // speech.FRAME_BYTES)]

    def subtitle(self, track):
        """Lines in the language of the audio track, else of the first text subtitle in the film or next to it"""
        found = [(language(s), self.film, f'0:s:{i}') for i, s in enumerate(s for s in self.probe['streams'] if s['codec_type'] == 'subtitle')
                 if s['codec_name'] in ('subrip', 'webvtt', 'ass', 'ssa', 'mov_text', 'text')]
        found += [(file.name[len(self.film.stem):], file, '0:s:0') for file in sorted(self.film.parent.glob(glob.escape(self.film.stem) + '*'))
                  if file.suffix.lower() in ('.srt', '.vtt', '.ass')]
        if not found:
            return {'language': 'none', 'lines': []}
        name, file, stream = next((f for f in found if f[0] == language(self.audio[track])), found[0])
        lines = []
        for cue in ffmpeg('-i', file, '-map', stream, '-f', 'webvtt', 'pipe:1').decode().split('\n\n'):
            if times := re.match(r'(?:(\d+):)?(\d+):(\d+\.\d+) --> (?:(\d+):)?(\d+):(\d+\.\d+).*\n', cue):
                a, b, c, d, e, f = (float(x or 0) for x in times.groups())
                start, end = a * 3600 + b * 60 + c - self.start, d * 3600 + e * 60 + f - self.start
                if end > 0 and start < self.seconds:
                    lines.append([start, end, re.sub('<.*?>', '', cue[times.end():]).replace('\n', ' ')])
        return {'language': name, 'lines': lines}


speech.tones = functools.cache(speech.tones)  # the slow part, the same for each strictness
excerpts = []  # the page asks for them by number


@app.errorhandler(ValueError)
@app.errorhandler(RuntimeError)  # of ffprobe
@app.errorhandler(subprocess.SubprocessError)
@app.errorhandler(speech.DecodeError)
def failed(error):
    return str(getattr(error, 'stderr', None) or error), 500


@app.post('/choose')
def choose():
    """The system's file dialog: the browser would only give the content of a file, not where it is."""
    title = 'Film for the jump to speech'
    if desktop.MAC:
        command = ['osascript', '-e', 'activate', '-e', f'POSIX path of (choose file of type {{"public.movie", "public.data"}} with prompt "{title}")']
    else:  # a process of its own: Tk wants the main thread
        command = [sys.executable, '-c', 'import tkinter.filedialog as d; w = d.Tk(); w.withdraw(); w.attributes("-topmost", True); '
                                         f'print(d.askopenfilename(parent=w, title="{title}"))']
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode and '(-128)' not in result.stderr:  # -128: cancelled
        raise ValueError(result.stderr)
    if path := result.stdout.strip():
        excerpts.append(Excerpt(Path(path)))
    return film()


@app.post('/start/<int:number>/<float:minute>')
def start(number, minute):
    excerpts.append(Excerpt(excerpts[number].film, minute * 60))
    return film()


@app.route('/film')
def film():
    """The last one"""
    if not excerpts:
        return jsonify(None)
    excerpt = excerpts[-1]
    return jsonify(number=len(excerpts) - 1, title=excerpt.film.stem, start=excerpt.start, seconds=excerpt.seconds,
                   tracks=[f'{language(s)} {s["codec_name"]}' for s in excerpt.audio])


@app.route('/data/<int:number>/<int:track>')
def data(number, track):
    excerpt = excerpts[number]
    samples = memoryview(excerpt.sound(track)).cast('h')
    return jsonify(
        wave=[max(map(abs, samples[i:i + 800])) for i in range(0, len(samples) - 799, 800)], subtitle=excerpt.subtitle(track),
        reference=blocks([p > 0.5 for p in excerpt.reference(track)]) if SileroVoiceActivityDetector else None)


@app.route('/tuned/<int:number>/<int:track>')
def tuned(number, track):
    """Speech and where it starts, with the values of the page"""
    excerpt, value = excerpts[number], request.args
    pause, needed = float(value['pause']), int(value['needed'])
    if value['detector'] == 'silero':
        frames = speech.without_clicks([p > float(value['threshold']) for p in excerpt.reference(track)], needed)
        found = speech.onsets(frames, quiet=False, pause=pause)
    else:
        frames, found = speech.analyse(excerpt.sound(track), 0, excerpt.start == 0, pause, int(value['strictness']), needed)
    return jsonify(speech=blocks(frames), starts=[i * speech.FRAME_SECONDS for i in found])


@app.route('/clip/<int:number>/<int:track>.mp4')
def clip(number, track):
    return send_file(excerpts[number].clip(track), conditional=True)


@app.route('/')
def page():
    return send_file(Path(__file__).with_suffix('.html'), max_age=0)


if __name__ == '__main__':
    if len(sys.argv) > 1:
        excerpts.append(Excerpt(Path(sys.argv[1]).expanduser().resolve(), float(sys.argv[2]) * 60 if len(sys.argv) > 2 else None))
    print(f'http://localhost:{PORT} (Ctrl+C ends it)')
    threading.Timer(1, webbrowser.open, [f'http://localhost:{PORT}']).start()
    app.run('127.0.0.1', PORT, threaded=True)
