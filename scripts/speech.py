"""
Where people start to speak: voice activity detection (WebRTC VAD) on a part of a video's
sound, for the player's jump to speech. No speech recognition.
"""

import math
import subprocess
import threading
from pathlib import Path

import webrtcvad

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.02
FRAME_BYTES = int(SAMPLE_RATE * FRAME_SECONDS) * 2  # 16 bit mono
BEFORE = 6.0  # seconds heard before a part, for pauses that began there and for WebRTC to adapt
_one_at_a_time = threading.Semaphore(1)  # playback and HLS come first


class DecodeError(Exception):
    pass


def decode(filepath: Path, start: float, end: float, stream: int) -> bytes:
    """The sound of [start, end) as 16 kHz mono PCM. Gaps in the track become silence, so that
    the position in the result is the time in the file."""
    result = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1', '-ss', str(start), '-t', str(end - start), '-i', str(filepath),
         '-map', f'0:a:{stream}', '-af', 'aresample=async=1:first_pts=0', '-ac', '1', '-ar', str(SAMPLE_RATE),
         '-f', 's16le', 'pipe:1'], capture_output=True, timeout=60)
    if result.returncode:
        raise DecodeError(result.stderr.decode(errors='replace').strip())
    return result.stdout


def without_clicks(voiced: list, needed: int) -> list:
    """Speech is a voiced frame in a stretch of 10 frames, or `needed` if that is more, with `needed` voiced."""
    window = max(10, needed)
    found = [False] * len(voiced)
    for i in range(max(1, len(voiced) - window + 1)):
        if sum(voiced[i:i + window]) >= needed:
            found[i:i + window] = voiced[i:i + window]
    return found


def onsets(frames: list, quiet: bool, pause: float) -> list:
    """Frames where speech starts after `pause` seconds without. `quiet`: whether there was
    no speech before the first frame."""
    pause_frames = round(pause / FRAME_SECONDS)
    silent = pause_frames if quiet else 0
    found = []
    for i, is_speech in enumerate(frames):
        if is_speech:
            if silent >= pause_frames:
                found.append(i)
            silent = 0
        else:
            silent += 1
    return found


def tones(pcm: bytes) -> list:
    """For each frame, how much it sounds like a voice (0-1): repeats itself 70 to 400 times a
    second, here or within 0.1 s, as consonants have no tone."""
    samples = memoryview(pcm).cast('h')
    low = [float(sum(samples[i:i + 4])) for i in range(0, len(samples) - 3, 4)]  # 4 kHz
    tone = []
    for i in range(0, len(low) - 79, 80):
        part = low[i:i + 160]
        mean = sum(part) / len(part)
        part = [x - mean for x in part]
        energy = math.sumprod(part, part) + 1e5  # so that near silence has none
        tone.append(max(math.sumprod(part[lag:], part[:-lag]) / (1 - lag / len(part)) for lag in range(10, 58)) / energy)
    return [max(tone[max(0, i - 5):i + 6]) for i in range(len(tone))]


def detect(pcm: bytes, strictness: int, needed: int) -> list:
    """For each frame, whether it is speech. Strictness 0-3: the levels of WebRTC; 4-10: the
    highest of them, and more and more of the tone of a voice."""
    vad = webrtcvad.Vad(min(strictness, 3))
    voiced = [vad.is_speech(pcm[i:i + FRAME_BYTES], SAMPLE_RATE) for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]
    if strictness > 3:
        voiced = [v and tone > 0.4 + 0.08 * (strictness - 4) for v, tone in zip(voiced, tones(pcm))]
    return without_clicks(voiced, needed)


def analyse(pcm: bytes, skip: int, quiet: bool, pause: float, strictness: int, needed: int) -> tuple:
    """(for each frame after the first `skip`, whether it is speech; the numbers of those where
    speech starts). In pieces of 10 s, each heard from BEFORE on: WebRTC adapts to what it has
    heard, so the result would depend on the length."""
    before, piece = round(BEFORE / FRAME_SECONDS), round(10 / FRAME_SECONDS)
    frames, found = [], []
    for start in range(skip, len(pcm) // FRAME_BYTES, piece):
        first = max(0, start - before)
        heard = detect(pcm[first * FRAME_BYTES:(start + piece + needed) * FRAME_BYTES], strictness, needed)
        frames += heard[start - first:start - first + piece]
        found += [first + i - skip for i in onsets(heard, quiet and first == 0, pause) if start <= first + i < start + piece]
    return frames, found


def starts(filepath: Path, start: float, end: float, stream: int = 0, pause=0.12, strictness=3, needed=10) -> list:
    """Times in [start, end) where speech starts. Also listens after it, to confirm a start at
    the very end. Values to try out: tests/speech_timeline.py"""
    first = max(0.0, start - BEFORE)
    with _one_at_a_time:
        pcm = decode(filepath, first, end + needed * FRAME_SECONDS, stream)
    _, found = analyse(pcm, round((start - first) / FRAME_SECONDS), first == 0, pause, strictness, needed)
    return [t for i in found if (t := round(start + i * FRAME_SECONDS, 3)) < end]
