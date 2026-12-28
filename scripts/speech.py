"""
Where people start to speak: voice activity detection (WebRTC VAD) on a part of a video's
sound, for the player's jump to speech. No speech recognition.
"""

import subprocess
import threading
from pathlib import Path

import webrtcvad

SAMPLE_RATE = 16000
FRAME_SECONDS = 0.02
FRAME_BYTES = int(SAMPLE_RATE * FRAME_SECONDS) * 2  # 16 bit mono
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


def without_clicks(voiced: list, needed: int, window=10) -> list:
    """Speech is a voiced frame with `needed` of `window` frames voiced from there on or up to there."""
    return [is_voiced and max(sum(voiced[i:i + window]), sum(voiced[max(0, i - window + 1):i + 1])) >= needed
            for i, is_voiced in enumerate(voiced)]


def onsets(frames: list, quiet: bool, pause=0.5) -> list:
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


def detect(pcm: bytes, aggressiveness=2, needed=6) -> list:
    """For each frame, whether it is speech."""
    vad = webrtcvad.Vad(aggressiveness)
    return without_clicks([vad.is_speech(pcm[i:i + FRAME_BYTES], SAMPLE_RATE)
                           for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)], needed)


def starts(filepath: Path, start: float, end: float, stream: int = 0, before=6.0, after=0.2) -> list:
    """Times in [start, end) where speech starts. Also listens `before` it, for pauses that
    began there and because the detector adapts to the sound, and `after` it, to confirm a start at the very end."""
    first = max(0.0, start - before)
    with _one_at_a_time:
        pcm = decode(filepath, first, end + after, stream)
    times = (round(first + i * FRAME_SECONDS, 3) for i in onsets(detect(pcm), quiet=first == 0))
    return [t for t in times if start <= t < end]
