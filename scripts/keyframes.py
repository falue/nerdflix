"""
Keyframe times of a video from the index of its MKV or MP4 file, without reading the film.
"""

import struct
from itertools import accumulate, chain, repeat
from pathlib import Path
from typing import BinaryIO, Iterator, List, Optional, Tuple

MAX_GAP_SECONDS = 30  # an index with larger gaps leaves out keyframes


def from_index(path: Path) -> Optional[List[float]]:
    """Presentation times in seconds, sorted; None without a usable index."""
    read = {'.mkv': _mkv, '.webm': _mkv, '.mp4': _mp4, '.m4v': _mp4, '.mov': _mp4}.get(path.suffix.lower())
    if not read:
        return None
    try:
        with open(path, 'rb') as file:
            times = sorted({round(t, 6) for t in read(file)})
    except (KeyError, IndexError, ValueError, OverflowError, MemoryError, RuntimeError, struct.error):
        return None  # damaged or unusual (RuntimeError: no video track)
    gaps = (b - a for a, b in zip([0.0, *times], times))
    return times if times and max(gaps) <= MAX_GAP_SECONDS else None


# --- Matroska ---

SEGMENT, SEEK_HEAD, SEEK, SEEK_ID, SEEK_POSITION = 0x18538067, 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
INFO, TIMESTAMP_SCALE, TRACKS, TRACK, TRACK_NUMBER, TRACK_TYPE = 0x1549A966, 0x2AD7B1, 0x1654AE6B, 0xAE, 0xD7, 0x83
CLUSTER, CUES, CUE_POINT, CUE_TIME, CUE_POSITIONS, CUE_TRACK = 0x1F43B675, 0x1C53BB6B, 0xBB, 0xB3, 0xB7, 0xF7


def _number(data: bytes, at: int, keep_marker: bool) -> Tuple[int, int]:
    """A variable-length number and where it ends."""
    length = 9 - data[at].bit_length()
    if length > 8 or at + length > len(data):
        raise ValueError('not Matroska')
    value = int.from_bytes(data[at:at + length], 'big')
    return value if keep_marker else value & ~(1 << 7 * length), at + length


def _header(file: BinaryIO) -> Tuple[int, int]:
    """ID and size of the element here; the file is then at its content."""
    start = file.tell()
    data = file.read(12)
    kind, at = _number(data, 0, True)
    size, at = _number(data, at, False)
    file.seek(start + at)
    return kind, size


def _children(data: bytes) -> Iterator[Tuple[int, bytes]]:
    at = 0
    while at < len(data):
        kind, at = _number(data, at, True)
        size, at = _number(data, at, False)
        yield kind, data[at:at + size]
        at += size


def _mkv(file: BinaryIO) -> Iterator[float]:
    file.seek(_header(file)[1], 1)
    if _header(file)[0] != SEGMENT:
        raise ValueError('no segment')
    segment = file.tell()
    found = {}
    while CUES not in found:
        kind, size = _header(file)
        if kind == CLUSTER:  # the index is behind the film
            seeks = (dict(_children(data)) for name, data in _children(found[SEEK_HEAD]) if name == SEEK)
            positions = {int.from_bytes(s[SEEK_ID], 'big'): int.from_bytes(s[SEEK_POSITION], 'big') for s in seeks}
            file.seek(segment + positions[CUES])
            kind, size = _header(file)
            if kind != CUES:
                raise ValueError('no index')
        if kind in (SEEK_HEAD, INFO, TRACKS, CUES):
            found.setdefault(kind, file.read(size))
        else:
            file.seek(size, 1)
    scale = int.from_bytes(dict(_children(found[INFO])).get(TIMESTAMP_SCALE, b'\x0f\x42\x40'), 'big') / 1e9
    tracks = (dict(_children(data)) for kind, data in _children(found[TRACKS]) if kind == TRACK)
    video = next(int.from_bytes(t[TRACK_NUMBER], 'big') for t in tracks if t[TRACK_TYPE] == b'\x01')
    for kind, data in _children(found[CUES]):
        if kind == CUE_POINT:
            point = list(_children(data))
            if any(int.from_bytes(dict(_children(d))[CUE_TRACK], 'big') == video for k, d in point if k == CUE_POSITIONS):
                yield int.from_bytes(dict(point)[CUE_TIME], 'big') * scale


# --- MP4 ---

def _boxes(data: bytes) -> Iterator[Tuple[bytes, bytes]]:
    at = 0
    while at + 8 <= len(data):
        size, kind = struct.unpack_from('>I4s', data, at)
        head = 8
        if size == 1:
            size, head = struct.unpack_from('>Q', data, at + 8)[0], 16
        size = size or len(data) - at
        if size < head:
            raise ValueError('not MP4')
        yield kind, data[at + head:at + size]
        at += size


def _box(data: bytes, *path: bytes) -> bytes:
    for kind in path:
        data = dict(_boxes(data))[kind]
    return data


def _table(box: bytes, entry: str) -> List[tuple]:
    count = struct.unpack_from('>I', box, 4)[0]
    size = struct.calcsize(entry)
    return list(struct.iter_unpack(entry, box[8:8 + count * size]))


def _timescale(box: bytes) -> int:
    return struct.unpack_from('>I', box, 20 if box[0] else 12)[0]


def _moov(file: BinaryIO) -> bytes:
    while head := file.read(8):
        size, kind = struct.unpack('>I4s', head)
        size = struct.unpack('>Q', file.read(8))[0] - 16 if size == 1 else size - 8
        if kind == b'moov':
            return file.read(size)
        if size < 0:
            break
        file.seek(size, 1)
    raise ValueError('no index')


def _mp4(file: BinaryIO) -> Iterator[float]:
    moov = _moov(file)
    trak = next(data for kind, data in _boxes(moov) if kind == b'trak' and _box(data, b'mdia', b'hdlr')[8:12] == b'vide')
    scale = _timescale(_box(trak, b'mdia', b'mdhd'))
    tables = dict(_boxes(_box(trak, b'mdia', b'minf', b'stbl')))
    durations = chain.from_iterable(repeat(delta, count) for count, delta in _table(tables[b'stts'], '>II'))
    decoded = list(accumulate(durations, initial=0))
    delays = list(chain.from_iterable(repeat(delay, count) for count, delay in _table(tables[b'ctts'], '>Ii'))) if b'ctts' in tables else None

    delay, start = 0.0, 0  # edit list: an empty part first, then where in the track it begins
    if b'edts' in (parts := dict(_boxes(trak))):
        elst = _box(parts[b'edts'], b'elst')
        for duration, media_time, _ in _table(elst, '>QqI' if elst[0] else '>IiI'):
            if media_time == -1:
                delay += duration / _timescale(_box(moov, b'mvhd'))
            elif start:
                raise ValueError('several edits')
            else:
                start = media_time
    for (sample,) in _table(tables[b'stss'], '>I'):
        yield delay + (decoded[sample - 1] + (delays[sample - 1] if delays else 0) - start) / scale
