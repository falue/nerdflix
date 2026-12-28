#!/usr/bin/env python3
"""
Shows where the jump to speech lands in five minutes of a film: speech in the sound, subtitle lines,
and from any point the jump by the sound, by the subtitles and without either. Opens in the browser.

    venv/bin/python tests/speech_timeline.py <film> [start in minutes]

The detection can be tuned on the page; the values belong into scripts/speech.py.
With `pip install pysilero-vad` a second, more accurate detector marks the speech in the waveform,
and can be tried in place of the first.
"""

import functools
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
from scripts import media_api, speech  # noqa: E402

try:
    from pysilero_vad import SileroVoiceActivityDetector
except ImportError:
    SileroVoiceActivityDetector = None

PORT = 7380
SECONDS = 300
BEFORE = 6  # seconds the player's analysis listens before each ten (speech.starts)
FILM = Path(sys.argv[1]).expanduser().resolve()
PROBE = media_api.run_ffprobe(FILM)
START = float(sys.argv[2]) * 60 if len(sys.argv) > 2 else float(PROBE['format']['duration']) / 3
START = START // 10 * 10  # the player analyses from ten to ten seconds
TEMP = tempfile.TemporaryDirectory(prefix='nerdflix timeline ')
app = Flask(__name__, static_folder=str(ROOT / 'static'))


def ffmpeg(*options):
    return subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', *map(str, options)], check=True, capture_output=True).stdout


def language(stream):
    return stream.get('tags', {}).get('language', '?')


@functools.cache
def clip(track):
    file = Path(TEMP.name) / f'{track}.mp4'
    ffmpeg('-ss', START, '-t', SECONDS, '-i', FILM, '-map', '0:v:0', '-map', f'0:a:{track}', '-vf', 'scale=-2:480', '-c:v', 'libx264',
           '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-g', 24, '-c:a', 'aac', '-ac', 2, '-movflags', 'faststart', file)
    return file


def blocks(flags, seconds):
    """[start, end] of each run of true flags, `seconds` apart"""
    edges = [i for i, (a, b) in enumerate(zip([False, *flags], [*flags, False])) if a != b]
    return [[a * seconds, b * seconds] for a, b in zip(edges[::2], edges[1::2])]


def subtitle(track):
    """Lines in the language of the audio track, else of the first subtitle"""
    streams = [s for s in PROBE['streams'] if s['codec_type'] == 'subtitle']
    if not streams:
        return {'language': 'none', 'lines': []}
    index = next((i for i, s in enumerate(streams) if language(s) == language(media_api.get_audio_streams(PROBE)[track])), 0)
    vtt = ffmpeg('-i', FILM, '-map', f'0:s:{index}', '-f', 'webvtt', 'pipe:1').decode()
    lines = []
    for cue in vtt.split('\n\n'):
        if times := re.match(r'(?:(\d+):)?(\d+):(\d+\.\d+) --> (?:(\d+):)?(\d+):(\d+\.\d+).*\n', cue):
            a, b, c, d, e, f = (float(x or 0) for x in times.groups())
            start, end = a * 3600 + b * 60 + c - START, d * 3600 + e * 60 + f - START
            if end > 0 and start < SECONDS:
                lines.append([start, end, re.sub('<.*?>', '', cue[times.end():]).replace('\n', ' ')])
    return {'language': language(streams[index]), 'lines': lines}


@functools.cache
def sound(track):
    return speech.decode(FILM, START, START + SECONDS, track)


@functools.cache
def reference(track):
    """How likely each frame is speech, says the second detector"""
    chunks = list(SileroVoiceActivityDetector().process_chunks(sound(track)))
    return [chunks[min(len(chunks) - 1, int(i * speech.FRAME_SECONDS * speech.SAMPLE_RATE / 512))]
            for i in range(len(sound(track)) // speech.FRAME_BYTES)]


@app.route('/data/<int:track>')
@functools.cache
def data(track):
    samples = memoryview(sound(track)).cast('h')
    return jsonify(
        wave=[max(map(abs, samples[i:i + 800])) for i in range(0, len(samples) - 799, 800)], subtitle=subtitle(track),
        reference=blocks([p > 0.5 for p in reference(track)], speech.FRAME_SECONDS) if SileroVoiceActivityDetector else None)


@app.route('/tuned/<int:track>')
def tuned(track):
    """Speech and where it starts, with the values of the page"""
    pause, needed = request.args.get('pause', type=float), request.args.get('needed', type=int)
    if request.args['detector'] == 'silero':
        frames = speech.without_clicks([p > request.args.get('threshold', type=float) for p in reference(track)], needed)
        found = speech.onsets(frames, quiet=False, pause=pause)
    else:
        aggressiveness = request.args.get('aggressiveness', type=int)
        frames = speech.detect(sound(track), aggressiveness, needed)
        found, ten = [], round(10 / speech.FRAME_SECONDS)
        for start in range(0, len(frames), ten):  # in pieces, as the player
            first = max(0, start - round(BEFORE / speech.FRAME_SECONDS))
            piece = sound(track)[first * speech.FRAME_BYTES:(start + ten + 10) * speech.FRAME_BYTES]
            found += [first + i for i in speech.onsets(speech.detect(piece, aggressiveness, needed), quiet=False, pause=pause)
                      if start <= first + i < start + ten]
    return jsonify(speech=blocks(frames, speech.FRAME_SECONDS), starts=[i * speech.FRAME_SECONDS for i in found])


@app.route('/clip/<int:track>.mp4')
def video(track):
    return send_file(clip(track), conditional=True)


@app.route('/')
def page():
    return send_file(Path(__file__).with_suffix('.html'), max_age=0)


@app.route('/film')
def film():
    return jsonify(title=FILM.stem, start=START, seconds=SECONDS,
                   tracks=[f'{language(s)} {s["codec_name"]}' for s in media_api.get_audio_streams(PROBE)])


if __name__ == '__main__':
    print(f'http://localhost:{PORT} (Ctrl+C ends it)')
    threading.Timer(1, webbrowser.open, [f'http://localhost:{PORT}']).start()
    app.run('127.0.0.1', PORT, threaded=True)
