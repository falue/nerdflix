#!/usr/bin/env python3
"""
Media API server (port 6375)

Serves everything the player needs directly to the browser — this is not
proxied through Caddy. Route groups:

  /health                        liveness
  /open, /duration, /probe       media inspection
  /still, /save-still,           frame stills (saved under user/<name>/stills)
  /delete-still
  /hls, /hls-seg/<id>/<seg>      on-demand HLS (video copy or transcode)
  /subtitles/<path>              embedded subtitle extraction as WebVTT
  /speech/<path>                 where speech starts in a part of an audio track
  /<path>                        direct play
  /user, /user/<name>/...        user CRUD + per-user settings

User-management logic lives in `scripts/user.py`; the routes here are thin
wrappers that translate its exceptions into HTTP responses.

See also: `main.py` (control API + WebSocket, port 6374) and the Caddyfile
(static file serving, port 6373).
"""
import functools
import json
import math
import shutil
import subprocess
import os
import sys
import tempfile
import hashlib
import threading
import time
import uuid
from pathlib import Path
from typing import NoReturn, Optional
from urllib.parse import urlparse

import psutil
from flask import Flask, Response, abort, request, jsonify, send_file
from werkzeug.exceptions import HTTPException

sys.path.append(str(Path(__file__).resolve().parent.parent))
from scripts import desktop, keyframes, sources, speech, user

app = Flask(__name__)


def _abort_on_user_error(exc: user.UserError) -> NoReturn:
    """Translate a user-management exception into an HTTP error."""
    status = {
        user.InvalidUsername: 400,
        user.InvalidSettingsKey: 400,
        user.InvalidStillPath: 403,
        user.UserNotFound: 404,
        user.UserExists: 409,
    }.get(type(exc), 400)
    abort(status, str(exc))


@app.errorhandler(HTTPException)
def _json_http_exception(exc: HTTPException):
    response = jsonify({
        "error": exc.description or exc.name,
        "status": exc.code,
    })
    response.status_code = exc.code or 500
    return response

# -----------------------------------------------------------------------------
# Config
# -----------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_ROOT = (BASE_DIR / "output").resolve()
STORE_ROOT = (BASE_DIR / "cache" / "library").resolve()  # Nerdflix's per-title files (scripts/store.py)
USER_ROOT = user.USER_ROOT

FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"

DEFAULT_VIDEO_CODEC = "libx264"
DEFAULT_AUDIO_CODEC = "aac"
# Default OFF: VideoToolbox H.264 produces visibly worse quality per bit than
# libx264 even at high bitrates. libx264 -preset superfast is fast enough for
# real-time HLS on Apple Silicon (>200 fps @ 1080p) and the encoder choice is
# the dominant quality factor. Re-enable explicitly with NERDFLIX_USE_VIDEOTOOLBOX=1.
USE_VIDEOTOOLBOX = os.environ.get("NERDFLIX_USE_VIDEOTOOLBOX", "0").strip().lower() not in {"0", "false", "no", "off"}
VIDEOTOOLBOX_VIDEO_CODEC = "h264_videotoolbox"

ALLOWED_VIDEO_EXTENSIONS = {
    ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".mp4", ".m4v", ".ts", ".mpeg", ".mpg", ".vob", ".m2ts", ".mts", ".3gp"
}

ALLOWED_SUBTITLE_EXTENSIONS = {
    ".srt", ".vtt", ".ass", ".ssa", ".sub"
}

BROWSER_FRIENDLY_VIDEO_CODECS = {"h264", "avc1"}
BROWSER_FRIENDLY_AUDIO_CODECS = {"aac", "mp4a", "mp4a.40.2"}
SUPPORTED_BURNABLE_SUBTITLE_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}

# Undo anamorphic SAR so the output has square pixels; stretches the short
# side up (never down) and keeps both dimensions even
DESAR_FILTER = "scale='trunc(iw*max(sar,1)/2)*2':'trunc(ih*max(1/sar,1)/2)*2',setsar=1"
# Deinterlaces only frames flagged interlaced; keeps the frame rate
DEINTERLACE_FILTER = "bwdif=mode=send_frame:deint=interlaced"
INTERLACED_FIELD_ORDERS = {"tt", "bb", "tb", "bt"}
HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}

# Audio codecs every HLS client plays from MPEG-TS; clients announce more via ?ac=
HLS_COPY_AUDIO_CODECS = frozenset({"aac", "mp3"})
CLIENT_COPY_AUDIO_CODECS = frozenset({"ac3", "eac3"})
# Same for video, via ?vc=; each codec with the pixel formats that can be passed through
HLS_COPY_VIDEO_CODECS = frozenset({"h264"})
CLIENT_COPY_VIDEO_CODECS = frozenset({"hevc"})
COPY_VIDEO_PIX_FMTS = {
    "h264": {"yuv420p", "yuvj420p"},
    "hevc": {"yuv420p", "yuvj420p", "yuv420p10le"},
}
AAC_BITRATE_PER_CHANNEL = 96000

HLS_CACHE_DIR = Path(tempfile.gettempdir()) / "transcode_hls"  # scripts/service.py finds the encoders by this name
HLS_CACHE_DIR.mkdir(exist_ok=True)
# Keyframe lists for video-copy streams, keyed by file path/size/mtime
KEYFRAME_CACHE_DIR = BASE_DIR / "cache" / "keyframes"

STILL_CACHE_DIR = Path(tempfile.gettempdir()) / "transcode_stills"
STILL_CACHE_DIR.mkdir(exist_ok=True)

TRACK_END_TOLERANCE_SECONDS = 0.5  # a track ending this much before the others still counts as complete
HLS_SEGMENT_SECONDS = 4          # target segment length (copy mode: at least this, cut on keyframes)
HLS_MAX_STREAMS = 4              # least recently used stream is dropped beyond this
HLS_IDLE_TTL_SECONDS = 1800      # drop a stream nobody requested for this long
HLS_AHEAD_PAUSE_SEGMENTS = 30    # pause a run this many segments ahead of the viewer
HLS_RESTART_GAP_SEGMENTS = 5     # start a new run at a requested segment further ahead than this
HLS_VIEWER_IDLE_SECONDS = 300    # a viewer silent this long is gone and its run stopped
HLS_KEEP_BEHIND_SEGMENTS = 150   # delete segments this far behind the viewer
HLS_SEGMENT_WAIT_SECONDS = 12    # how long a segment request waits before answering 503
STILL_CACHE_TTL_SECONDS = 1800
MAX_DELIVERED_VIDEO_BITRATE = 28000000
MIN_DELIVERED_VIDEO_BITRATE = 3500000

# Encoder presets for the HLS path. `auto` and `source` copy the video
# untouched when can_copy_video() allows it; otherwise these apply.
HLS_QUALITY_PRESETS = {
    "auto":   {"crf": "17", "preset": "veryfast",  "bitrate_mult": 1.35, "maxrate_mult": 1.8, "vt_q": "70"},
    "low":    {"crf": "23", "preset": "superfast", "bitrate_mult": 0.7,  "maxrate_mult": 1.2, "vt_q": "55"},
    "high":   {"crf": "14", "preset": "veryfast",  "bitrate_mult": 2.0,  "maxrate_mult": 2.4, "vt_q": "80"},
    "source": {"crf": "11", "preset": "veryfast",  "bitrate_mult": 3.0,  "maxrate_mult": 3.5, "vt_q": "90"},
}
DEFAULT_HLS_QUALITY = "auto"


# Picture salvage for badly encoded videos (?salvage=): deblock, denoise, deband, then
# scale up, sharpen and add grain. fspp looks better, but is too slow above DVD size.
SALVAGE_FILTERS = {
    "low": {
        "fspp": "fspp=quality=4:qp=5",
        "deblock": "deblock=filter=weak:block=8:alpha=0.06:beta=0.04:gamma=0.04:delta=0.04",
        "smooth": "hqdn3d=1.5:1:4:4,gradfun=1.2:16",
        "finish": "noise=c0s=3:c0f=t",
    },
    "mid": {
        "fspp": "fspp=quality=4:qp=8",
        "deblock": "deblock=filter=strong:block=8:alpha=0.1:beta=0.06:gamma=0.06:delta=0.06",
        "smooth": "hqdn3d=2:1:5:5,gradfun=1.6:16",
        "finish": "cas=0.3,noise=c0s=5:c0f=t",
    },
    "high": {
        "fspp": "fspp=quality=4:qp=11",
        "deblock": "deblock=filter=strong:block=8:alpha=0.16:beta=0.1:gamma=0.1:delta=0.1",
        "smooth": "hqdn3d=3:1.5:6:6,gradfun=2:16",
        "finish": "cas=0.4,noise=c0s=6:c0f=t",
    },
}
SALVAGE_FSPP_MAX_PIXELS = 720 * 576
SALVAGE_SIZE = (1920, 1080)  # the salvaged picture is scaled to fit this
SALVAGE_SCALE = "scale={}:{}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos".format(*SALVAGE_SIZE)


MAX_AUDIO_OFFSET_SECONDS = 10


def parse_audio_offset(value: Optional[str]) -> float:
    """?ao= in milliseconds, as seconds: how much later (negative: earlier) the sound plays."""
    return max(-MAX_AUDIO_OFFSET_SECONDS, min(MAX_AUDIO_OFFSET_SECONDS, int(value or 0) / 1000))


def normalize_salvage(value: Optional[str]) -> str:
    return value if value in SALVAGE_FILTERS else ""


def normalize_hls_quality(value: Optional[str]) -> str:
    if not value:
        return DEFAULT_HLS_QUALITY
    v = str(value).strip().lower()
    return v if v in HLS_QUALITY_PRESETS else DEFAULT_HLS_QUALITY

_HLS_LOCK = threading.Lock()
_HLS_STREAMS: dict[str, "HlsStream"] = {}
_SUBTITLES_FILTER_SUPPORTED: Optional[bool] = None

# -----------------------------------------------------------------------------
# Helpers: general
# -----------------------------------------------------------------------------

def safe_media_path(relative_path: str) -> Path:
    # "<source id>/<path inside the source>", see scripts/sources.py
    return sources.resolve(relative_path)


def file_reachable(filepath: Path) -> bool:
    """False once a file's drive or folder is gone (the source is checked with a timeout)."""
    located = sources.locate(filepath)
    return bool(located) and sources.is_available(located[0]) and filepath.is_file()


def safe_subtitle_path(relative_path: str) -> Path:
    normalized_path = (relative_path or "").strip()
    if normalized_path.startswith("http://") or normalized_path.startswith("https://"):
        parsed_url = urlparse(normalized_path)
        normalized_path = parsed_url.path

    normalized_path = normalized_path.lstrip("/")
    # Subtitle files live in a media source (/media/<source id>/...), the store or the output tree.
    if normalized_path.startswith("media/"):
        candidate = sources.resolve(normalized_path[len("media/"):])
    else:
        candidate = (BASE_DIR / normalized_path).resolve()
        if not any(str(candidate).startswith(str(r)) for r in (OUTPUT_ROOT, STORE_ROOT)):
            raise ValueError("Path escapes subtitle roots")
    if candidate.suffix.lower() not in ALLOWED_SUBTITLE_EXTENSIONS:
        raise ValueError("Unsupported subtitle file")
    if not candidate.is_file():
        raise ValueError("Subtitle file not found")
    return candidate


def is_allowed_video_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in ALLOWED_VIDEO_EXTENSIONS


def build_cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Range, Content-Type",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS, POST, PUT, PATCH, DELETE",
    }


def apply_cors_headers(response):
    for k, v in build_cors_headers().items():
        response.headers[k] = v
    return response


@app.before_request
def _reject_cross_site():
    # Only the pages (same host, port 6373) may use this API. Sec-Fetch-Site is
    # only sent to localhost/https; Origin also over LAN http.
    origin = request.headers.get("Origin")
    if (request.headers.get("Sec-Fetch-Site") == "cross-site"
            or origin and urlparse(origin).hostname != urlparse("//" + request.host).hostname):
        abort(403)


@app.after_request
def _add_cors(response):
    for k, v in build_cors_headers().items():
        response.headers[k] = v
    if request.method == "OPTIONS":
        response.status_code = 204
    return response


def _cors_text_response(body: str, content_type: str, status: int = 200) -> Response:
    resp = Response(body, status=status, mimetype=content_type)
    return apply_cors_headers(resp)


# -----------------------------------------------------------------------------
# Helpers: ffprobe
# -----------------------------------------------------------------------------

def run_ffprobe(filepath: Path) -> dict:
    """ffprobe streams + format; cached until the file changes (direct play
    calls this on every range request)."""
    st = filepath.stat()
    return _run_ffprobe_cached(str(filepath), st.st_size, st.st_mtime_ns)


@functools.lru_cache(maxsize=64)
def _run_ffprobe_cached(filepath: str, size: int, mtime_ns: int) -> dict:
    cmd = [
        FFPROBE_BIN,
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        filepath,
    ]
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ffprobe failed")

    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"Invalid ffprobe JSON: {e}") from e


def stream_end(filepath: Path, probe: dict, stream: dict) -> float:
    """Time of a stream's last packet; cached until the file changes."""
    st = filepath.stat()
    fmt = probe["format"]
    return _stream_end_cached(str(filepath), st.st_size, st.st_mtime_ns, stream["index"],
                              float(fmt.get("start_time") or 0), float(fmt["duration"]))


@functools.lru_cache(maxsize=128)
def _stream_end_cached(filepath: str, size: int, mtime_ns: int, index: int, start: float, duration: float) -> float:
    # Nearly always found in the last second; else look further back, then everywhere
    for tail in (1, 120, duration):
        # No -select_streams: with it ffprobe can take 10+ s to seek in an MKV
        result = subprocess.run(
            [FFPROBE_BIN, "-v", "error", "-read_intervals", f"{start + max(0.0, duration - tail):.3f}",
             "-show_entries", "packet=stream_index,pts_time", "-of", "csv=p=0", filepath],
            capture_output=True, text=True,
        )
        packets = (line.split(",") for line in result.stdout.splitlines())
        times = [float(p[1]) for p in packets if p[0] == str(index) and p[1] != "N/A"]
        if times:
            return max(times) - start
    return duration


def playable_duration(filepath: Path, probe: dict) -> float:
    """The file's duration, or where its picture ends if that is earlier: players
    wait forever for frames that never come."""
    duration = float(probe["format"]["duration"])
    video_stream = get_first_stream(probe, "video")
    video_end = stream_end(filepath, probe, video_stream) if video_stream else duration
    return video_end if video_end < duration - TRACK_END_TOLERANCE_SECONDS else duration


def ffmpeg_supports_subtitles_filter() -> bool:
    global _SUBTITLES_FILTER_SUPPORTED
    if _SUBTITLES_FILTER_SUPPORTED is not None:
        return _SUBTITLES_FILTER_SUPPORTED

    try:
        result = subprocess.run(
            [FFMPEG_BIN, "-hide_banner", "-filters"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        output = f"{result.stdout}\n{result.stderr}"
        _SUBTITLES_FILTER_SUPPORTED = " subtitles " in output or output.strip().endswith("subtitles         V->V       Render text subtitles onto input video using the libass library.")
    except Exception:
        _SUBTITLES_FILTER_SUPPORTED = False

    return _SUBTITLES_FILTER_SUPPORTED


def get_first_stream(probe: dict, codec_type: str) -> Optional[dict]:
    for stream in probe.get("streams", []):
        if stream.get("codec_type") == codec_type:
            return stream
    return None


def get_audio_streams(probe: dict) -> list[dict]:
    return [
        s for s in probe.get("streams", [])
        if s.get("codec_type") == "audio"
    ]


def get_subtitle_streams(probe: dict) -> list[dict]:
    subtitles_filter_supported = ffmpeg_supports_subtitles_filter()
    subtitle_streams = []
    for stream in probe.get("streams", []):
        if stream.get("codec_type") != "subtitle":
            continue
        codec_name = normalize_codec_name(stream.get("codec_name"))
        stream_copy = dict(stream)
        stream_copy["burn_supported"] = subtitles_filter_supported and codec_name in SUPPORTED_BURNABLE_SUBTITLE_CODECS
        subtitle_streams.append(stream_copy)
    return subtitle_streams


def get_container_name(probe: dict) -> str:
    return (probe.get("format", {}) or {}).get("format_name", "")


def is_mp4_container(probe: dict) -> bool:
    container = get_container_name(probe)
    return "mov,mp4,m4a,3gp,3g2,mj2" in container or container == "mp4"


def normalize_codec_name(name: Optional[str]) -> str:
    return (name or "").strip().lower()


def is_browser_friendly_video(stream: Optional[dict]) -> bool:
    if not stream:
        return False
    codec = normalize_codec_name(stream.get("codec_name"))
    return codec in BROWSER_FRIENDLY_VIDEO_CODECS


def is_browser_friendly_audio(stream: Optional[dict]) -> bool:
    if not stream:
        # no audio is okay
        return True
    codec = normalize_codec_name(stream.get("codec_name"))
    return codec in BROWSER_FRIENDLY_AUDIO_CODECS


def parse_optional_int(value) -> Optional[int]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def parse_optional_float(value) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def format_bitrate_label(bitrate: Optional[float]) -> str:
    if bitrate is None:
        return "unknown"
    if bitrate >= 1_000_000:
        return f"{bitrate / 1_000_000:.2f} Mbps"
    if bitrate >= 1_000:
        return f"{bitrate / 1_000:.0f} kbps"
    return f"{bitrate:.0f} bps"


def estimate_source_video_bitrate(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict]) -> Optional[float]:
    stream_bitrate = parse_optional_float((video_stream or {}).get("bit_rate"))
    if stream_bitrate is not None:
        return stream_bitrate

    format_bitrate = parse_optional_float((probe.get("format", {}) or {}).get("bit_rate"))
    audio_bitrate = parse_optional_float((audio_stream or {}).get("bit_rate")) or 0.0
    if format_bitrate is not None:
        estimated_video_bitrate = max(0.0, format_bitrate - audio_bitrate)
        if estimated_video_bitrate > 0:
            return estimated_video_bitrate

    return None


def get_video_dimensions(video_stream: Optional[dict]) -> tuple[Optional[int], Optional[int]]:
    return (
        parse_optional_int((video_stream or {}).get("width")),
        parse_optional_int((video_stream or {}).get("height")),
    )


def parse_sar(sar: Optional[str]) -> Optional[tuple[int, int]]:
    """Parse an ffprobe sample_aspect_ratio string (e.g. "64:45"). Returns
    (num, den) when the SAR is defined and off square by 1% or more, otherwise None."""
    if not sar or not isinstance(sar, str) or ":" not in sar:
        return None
    try:
        num_s, den_s = sar.split(":", 1)
        num, den = int(num_s), int(den_s)
    except (ValueError, TypeError):
        return None
    if num <= 0 or den <= 0 or abs(num / den - 1) < 0.01:
        return None
    return num, den


def get_video_display_dimensions(video_stream: Optional[dict]) -> tuple[Optional[int], Optional[int]]:
    """Return display-aspect-corrected dimensions (factoring in SAR).

    For anamorphic sources (e.g. PAL DVD rips stored as 720x552 with SAR
    64:45) the displayed frame is wider (or taller) than the coded frame.
    This helper returns what the user should see on screen, with both
    dimensions rounded to even values for encoder compatibility."""
    width, height = get_video_dimensions(video_stream)
    if width is None or height is None:
        return width, height
    sar = parse_sar((video_stream or {}).get("sample_aspect_ratio"))
    if sar is None:
        return width, height
    num, den = sar
    if num > den:
        return int(round(width * num / den / 2)) * 2, height
    return width, int(round(height * den / num / 2)) * 2


def estimate_quality_floor(width: Optional[int], height: Optional[int]) -> int:
    if width is None or height is None:
        return MIN_DELIVERED_VIDEO_BITRATE
    pixels = width * height
    if pixels >= 3840 * 2160:
        return 18000000
    if pixels >= 2560 * 1440:
        return 12000000
    if pixels >= 1920 * 1080:
        return 8000000
    if pixels >= 1280 * 720:
        return 5000000
    return MIN_DELIVERED_VIDEO_BITRATE


def estimate_target_video_bitrate(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict], quality: str = DEFAULT_HLS_QUALITY) -> int:
    source_video_bitrate = estimate_source_video_bitrate(probe, video_stream, audio_stream)
    width, height = get_video_dimensions(video_stream)
    quality_floor = estimate_quality_floor(width, height)
    preset = HLS_QUALITY_PRESETS.get(normalize_hls_quality(quality), HLS_QUALITY_PRESETS[DEFAULT_HLS_QUALITY])
    if source_video_bitrate is not None:
        target = int(min(MAX_DELIVERED_VIDEO_BITRATE, max(quality_floor, source_video_bitrate * float(preset["bitrate_mult"]))))
    else:
        target = 5200000 if get_active_video_codec() == VIDEOTOOLBOX_VIDEO_CODEC else 4500000
        target = max(target, quality_floor)
    return int(max(MIN_DELIVERED_VIDEO_BITRATE, min(MAX_DELIVERED_VIDEO_BITRATE, target)))


def resolve_delivery_bitrates(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict], quality: str = DEFAULT_HLS_QUALITY) -> tuple[int, int, int]:
    bitrate = estimate_target_video_bitrate(probe, video_stream, audio_stream, quality=quality)
    maxrate = int(bitrate * 1.18)
    bufsize = int(maxrate * 1.6)
    return bitrate, maxrate, bufsize


def can_copy_video(probe: dict, quality: str, salvage: str, copy_codecs: frozenset) -> bool:
    """True when HLS can pass the video through untouched: progressive, in a codec and
    pixel format the client plays, with square pixels, a file timeline starting at 0
    (keyframe times are used as seek targets), and the user picked neither a re-encoding
    quality nor picture salvage."""
    video_stream = get_first_stream(probe, "video") or {}
    codec = normalize_codec_name(video_stream.get("codec_name"))
    start_time = parse_optional_float((probe.get("format") or {}).get("start_time")) or 0.0
    return (
        not salvage
        and normalize_hls_quality(quality) in {"auto", "source"}
        and codec in copy_codecs
        and video_stream.get("pix_fmt") in COPY_VIDEO_PIX_FMTS[codec]
        # Dolby Vision profile 5 has wrong colors without a Dolby Vision decoder
        and all(data.get("dv_profile") != 5 for data in video_stream.get("side_data_list", []))
        and video_stream.get("field_order") not in INTERLACED_FIELD_ORDERS
        and parse_sar(video_stream.get("sample_aspect_ratio")) is None
        and start_time < 0.05
    )


def salvaged_video_stream(video_stream: Optional[dict]) -> dict:
    """The video stream with the size it has after picture salvage."""
    width, height = get_video_display_dimensions(video_stream)
    if not width or not height:
        return video_stream or {}
    factor = min(SALVAGE_SIZE[0] / width, SALVAGE_SIZE[1] / height)
    return {**video_stream, "width": int(width * factor), "height": int(height * factor), "sample_aspect_ratio": "1:1"}


def build_video_filter(video_stream: Optional[dict], salvage: str = "") -> str:
    """Transcode -vf: deinterlace, tone-map HDR to SDR BT.709, picture salvage, square pixels."""
    filters = [DEINTERLACE_FILTER]
    transfer = (video_stream or {}).get("color_transfer")
    if transfer in HDR_TRANSFERS:
        filters.append(
            f"zscale=tin={transfer}:pin=bt2020:min=bt2020nc:t=linear:npl=100,format=gbrpf32le,"
            "zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
        )
    if not salvage:
        return ",".join([*filters, DESAR_FILTER])
    chain = SALVAGE_FILTERS[salvage]
    width, height = get_video_dimensions(video_stream)
    pixels = (width or 0) * (height or 0)
    if pixels > SALVAGE_SIZE[0] * SALVAGE_SIZE[1]:  # too slow at full size
        filters += [DESAR_FILTER, SALVAGE_SCALE]
    filters += [chain["fspp" if pixels <= SALVAGE_FSPP_MAX_PIXELS else "deblock"], chain["smooth"]]
    return ",".join([*filters, DESAR_FILTER, SALVAGE_SCALE, chain["finish"]])


def parse_copy_codecs() -> tuple[frozenset, frozenset]:
    """Video and audio codecs HLS may pass through: the universal ones plus those the client announced."""
    video, audio = (set(request.args.get(name, "").lower().split(",")) for name in ("vc", "ac"))
    return HLS_COPY_VIDEO_CODECS | (CLIENT_COPY_VIDEO_CODECS & video), HLS_COPY_AUDIO_CODECS | (CLIENT_COPY_AUDIO_CODECS & audio)


def build_audio_args(audio_stream: Optional[dict], copy_codecs: frozenset) -> list[str]:
    """Copy the track when the client plays its codec, else AAC in the nearest standard layout."""
    # An unknown layout (AAC channel config 0) breaks browser decoders: re-encode it
    if (normalize_codec_name((audio_stream or {}).get("codec_name")) in copy_codecs
            and (audio_stream or {}).get("channel_layout", "unknown") != "unknown"):
        return ["-c:a", "copy"]
    channels = parse_optional_int((audio_stream or {}).get("channels")) or 2
    if channels <= 2:
        layout, count = ("mono", 1) if channels == 1 else ("stereo", 2)
    else:
        layout, count = ("5.1", 6) if channels <= 6 else ("7.1", 8)
    return ["-c:a", DEFAULT_AUDIO_CODEC, "-ch_layout", layout, "-b:a", str(count * AAC_BITRATE_PER_CHANNEL)]


def audio_ends_early(filepath: Path, probe: dict, audio_stream: Optional[dict], audio_offset: float) -> bool:
    """True when the track stops before the picture does. HLS then pads it with silence:
    players stall where one of the two runs out."""
    return bool(audio_stream) and (
        stream_end(filepath, probe, audio_stream) + audio_offset < playable_duration(filepath, probe) - TRACK_END_TOLERANCE_SECONDS)


def build_delivery_debug(filepath: Path, probe: dict, mode: str, audio_stream_index: int, subtitle_stream_index: Optional[int], subtitle_file: Optional[Path], copy_video_codecs: frozenset, copy_audio_codecs: frozenset, salvage: str, audio_offset: float) -> dict:
    video_stream = get_first_stream(probe, "video")
    audio_streams = get_audio_streams(probe)
    selected_audio_stream = audio_streams[audio_stream_index] if 0 <= audio_stream_index < len(audio_streams) else get_first_stream(probe, "audio")
    copy_video = mode != "direct" and can_copy_video(probe, DEFAULT_HLS_QUALITY, salvage, copy_video_codecs)
    if mode != "direct" and (audio_offset or audio_ends_early(filepath, probe, selected_audio_stream, audio_offset)):
        copy_audio_codecs = frozenset()  # shifting and padding need a re-encode
    audio_args = build_audio_args(selected_audio_stream, copy_audio_codecs)
    audio_untouched = mode == "direct" or audio_args[1] == "copy"
    source_video_bitrate = estimate_source_video_bitrate(probe, video_stream, selected_audio_stream)
    delivered_video_bitrate = None if mode == "direct" or copy_video else estimate_target_video_bitrate(
        probe, salvaged_video_stream(video_stream) if salvage else video_stream, selected_audio_stream)
    compression_ratio = None
    if source_video_bitrate and delivered_video_bitrate:
        compression_ratio = delivered_video_bitrate / source_video_bitrate

    ext = filepath.suffix.lower()
    source_container = get_container_name(probe) or ext.lstrip(".")
    source_width, source_height = get_video_display_dimensions(video_stream)
    source_coded_width = parse_optional_int((video_stream or {}).get("width"))
    source_coded_height = parse_optional_int((video_stream or {}).get("height"))
    source_fps = None
    frame_rate = (video_stream or {}).get("avg_frame_rate") or (video_stream or {}).get("r_frame_rate")
    if isinstance(frame_rate, str) and "/" in frame_rate:
        numerator, denominator = frame_rate.split("/", 1)
        try:
            denominator_value = float(denominator)
            if denominator_value:
                source_fps = float(numerator) / denominator_value
        except (TypeError, ValueError, ZeroDivisionError):
            source_fps = None

    if mode == "direct":
        delivery_label = "Direct play"
        delivery_reason = "Browser can play the original container and codecs without transcoding."
    elif salvage:
        delivery_label = "Full live transcode with picture salvage"
        delivery_reason = f"The picture is salvaged ({salvage}), so Nerdflix transcodes the video to H.264 for HLS."
    elif copy_video and audio_untouched:
        delivery_label = "Remuxed to HLS"
        delivery_reason = "Video and audio are passed through untouched; only the container is converted for HLS."
    elif copy_video:
        delivery_label = "Video copied, live audio transcode"
        delivery_reason = "The video is passed through untouched; only the container and audio are converted for HLS."
    else:
        if ext not in {".mp4", ".m4v"} or not is_mp4_container(probe):
            delivery_label = "Full live transcode for container compatibility"
            delivery_reason = "The original container is not directly browser-friendly, so Nerdflix transcodes the video to H.264 for HLS."
        else:
            delivery_label = "Full live transcode"
            delivery_reason = "The original codecs are not directly browser-friendly for this playback path."

    return {
        "source": {
            "container": source_container,
            "path_extension": ext.lstrip("."),
            "video_codec": normalize_codec_name((video_stream or {}).get("codec_name")) or None,
            "audio_codec": normalize_codec_name((selected_audio_stream or {}).get("codec_name")) or None,
            "width": source_width,
            "height": source_height,
            "coded_width": source_coded_width,
            "coded_height": source_coded_height,
            "sample_aspect_ratio": (video_stream or {}).get("sample_aspect_ratio"),
            "fps": round(source_fps, 3) if source_fps is not None else None,
            "duration_seconds": parse_optional_float((probe.get("format", {}) or {}).get("duration")),
            "size_bytes": parse_optional_int((probe.get("format", {}) or {}).get("size")),
            "overall_bitrate": parse_optional_float((probe.get("format", {}) or {}).get("bit_rate")),
            "video_bitrate": source_video_bitrate,
            "audio_bitrate": parse_optional_float((selected_audio_stream or {}).get("bit_rate")),
        },
        "delivery": {
            "mode": mode,
            "label": delivery_label,
            "reason": delivery_reason,
            "output_container": source_container if mode == "direct" else "mpegts",
            "video_codec": normalize_codec_name((video_stream or {}).get("codec_name")) if mode == "direct" or copy_video else get_active_video_codec(),
            "audio_codec": normalize_codec_name((selected_audio_stream or {}).get("codec_name")) if audio_untouched else DEFAULT_AUDIO_CODEC,
            "video_encoder": None if mode == "direct" or copy_video else get_active_video_codec(),
            "video_copied": copy_video,
            "video_bitrate": delivered_video_bitrate,
            "video_maxrate": int(delivered_video_bitrate * 1.18) if delivered_video_bitrate else None,
            "audio_copied": audio_untouched,
            "audio_bitrate": parse_optional_float((selected_audio_stream or {}).get("bit_rate")) if audio_untouched else int(audio_args[-1]),
            "pixel_format": (video_stream or {}).get("pix_fmt") if mode == "direct" or copy_video else "yuv420p",
            "subtitle_burned": False,
            "selected_audio_stream": audio_stream_index,
            "selected_subtitle_stream": subtitle_stream_index,
            "selected_subtitle_file": str(subtitle_file) if subtitle_file else None,
            "supports_subtitle_burn": ffmpeg_supports_subtitles_filter(),
        },
        "comparison": {
            "source_video_bitrate": source_video_bitrate,
            "delivered_video_bitrate": delivered_video_bitrate,
            "compression_ratio": compression_ratio,
            "compression_percent": round((1 - compression_ratio) * 100, 2) if compression_ratio is not None else None,
            "source_video_bitrate_label": format_bitrate_label(source_video_bitrate),
            "delivered_video_bitrate_label": format_bitrate_label(delivered_video_bitrate),
            "compression_ratio_label": f"{compression_ratio:.2f}x" if compression_ratio is not None else "unknown",
        },
    }


# -----------------------------------------------------------------------------
# Helpers: playback decision
# -----------------------------------------------------------------------------

def decide_playback_mode(filepath: Path, probe: dict) -> str:
    """
    Returns one of:
    - direct
    - transcode_audio
    - transcode_full
    """
    video_stream = get_first_stream(probe, "video")
    audio_stream = get_first_stream(probe, "audio")

    ext = filepath.suffix.lower()

    # Direct play only when:
    # - container is MP4-ish
    # - video is browser-friendly h264
    # - audio is browser-friendly AAC (or missing)
    if ext in {".mp4", ".m4v"} and is_mp4_container(probe):
        if is_browser_friendly_video(video_stream) and is_browser_friendly_audio(audio_stream):
            return "direct"
        if is_browser_friendly_video(video_stream):
            return "transcode_audio"

    return "transcode_full"


def get_effective_playback_mode(filepath: Path, probe: dict, audio_stream_index: int = 0, subtitle_stream_index: Optional[int] = None, subtitle_file: Optional[Path] = None, salvage: str = "", audio_offset: float = 0.0) -> str:
    mode = decide_playback_mode(filepath, probe)
    if salvage or subtitle_stream_index is not None or subtitle_file is not None:
        return "transcode_full"
    if (audio_stream_index > 0 or audio_offset) and mode == "direct":
        video_stream = get_first_stream(probe, "video")
        return "transcode_audio" if is_browser_friendly_video(video_stream) else "transcode_full"
    return mode


# -----------------------------------------------------------------------------
# Helpers: ffmpeg command builders
# -----------------------------------------------------------------------------

def _parse_optional_stream_index(value: Optional[str]) -> Optional[int]:
    if value is None or value == "":
        return None
    parsed = int(value)
    if parsed < 0:
        raise ValueError("Invalid stream index")
    return parsed


def get_active_video_codec() -> str:
    return VIDEOTOOLBOX_VIDEO_CODEC if USE_VIDEOTOOLBOX else DEFAULT_VIDEO_CODEC


def _h264_level_for_stream(video_stream: Optional[dict]) -> str:
    # Choose an H.264 level that can fit the source resolution.
    # MaxFS (macroblocks): L4.1=8192+pad→9216, L5.0=22080, L5.1=36864, L5.2=36864.
    try:
        width = int((video_stream or {}).get("width") or 0)
        height = int((video_stream or {}).get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    mbs = ((width + 15) // 16) * ((height + 15) // 16)
    if mbs <= 8192:
        return "4.1"
    if mbs <= 22080:
        return "5.0"
    return "5.1"


def build_video_encoder_args(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict], quality: str = DEFAULT_HLS_QUALITY) -> list[str]:
    codec = get_active_video_codec()
    bitrate, maxrate, bufsize = resolve_delivery_bitrates(probe, video_stream, audio_stream, quality=quality)
    level = _h264_level_for_stream(video_stream)
    preset_profile = HLS_QUALITY_PRESETS.get(normalize_hls_quality(quality), HLS_QUALITY_PRESETS[DEFAULT_HLS_QUALITY])

    if codec == VIDEOTOOLBOX_VIDEO_CODEC:
        # Constant-quality (CQ) mode on VideoToolbox: allocates bits per scene
        # complexity instead of flatlining at -b:v. -maxrate/-bufsize kept as a
        # safety ceiling so pathological scenes can't blow network budgets.
        return [
            "-c:v", codec,
            "-allow_sw", "1",
            "-pix_fmt", "yuv420p",
            "-q:v", preset_profile["vt_q"],
            "-maxrate", str(maxrate),
            "-bufsize", str(bufsize),
            "-profile:v", "high",
            "-level:v", level,
        ]

    # libx264: pure CRF rate control (no -b:v) so quality is not starved on
    # complex scenes; -maxrate/-bufsize only cap peaks.
    return [
        "-c:v", DEFAULT_VIDEO_CODEC,
        "-preset", preset_profile["preset"],
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-level:v", level,
        "-crf", preset_profile["crf"],
        "-sc_threshold", "0",
        "-maxrate", str(int(maxrate * float(preset_profile["maxrate_mult"]))),
        "-bufsize", str(int(bufsize * float(preset_profile["maxrate_mult"]))),
    ]


def _clamp_non_negative_float(value: Optional[str], default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    return max(0.0, float(value))


def _parse_optional_dimension(value: Optional[str]) -> Optional[int]:
    if value is None or value == "":
        return None

    parsed = int(value)
    if parsed <= 0:
        raise ValueError("Invalid dimension")
    return parsed


def get_still_cache_key(filepath: Path, seek_time: float, width: Optional[int], height: Optional[int]) -> str:
    file_hash = hashlib.md5(str(filepath).encode()).hexdigest()[:12]
    rounded_seek = int(round(max(0.0, seek_time) * 10))
    width_part = width if width is not None else "auto"
    height_part = height if height is not None else "auto"
    return f"{file_hash}_{rounded_seek}_{width_part}x{height_part}.jpg"


def build_still_filter(width: Optional[int], height: Optional[int]) -> str:
    """Build an ffmpeg -vf chain for still extraction.

    Always applies a SAR-normalizing pre-scale so anamorphic sources (e.g.
    DVD rips with SAR != 1:1) are rendered at their intended display
    aspect rather than as squished coded pixels. When no target size is
    requested, the output is simply the un-anamorphic'd frame."""
    if width is None and height is None:
        return DESAR_FILTER
    return f"{DESAR_FILTER},scale={width or -1}:{height or -1}:force_original_aspect_ratio=decrease"


def create_still_image(filepath: Path, seek_time: float, width: Optional[int], height: Optional[int]) -> Optional[Path]:
    cache_key = get_still_cache_key(filepath, seek_time, width, height)
    still_path = STILL_CACHE_DIR / cache_key
    if still_path.exists() and still_path.stat().st_size > 0:
        return still_path

    temp_still_path = still_path.with_suffix(still_path.suffix + f".{uuid.uuid4().hex}.tmp")
    clamped_seek = max(0.0, seek_time)
    # Fast-then-accurate seek: coarse -ss before -i gets us near the keyframe,
    # fine -ss after -i decodes forward to the exact frame. Pure pre-input -ss
    # often lands on a black/pre-keyframe; pure post-input -ss is accurate but
    # slow on long files.
    fast_seek = max(0.0, clamped_seek - 5.0)
    fine_seek = clamped_seek - fast_seek
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "warning",
        "-ss", str(fast_seek),
        "-i", str(filepath),
        "-ss", str(fine_seek),
        "-frames:v", "1",
    ]

    vf = build_still_filter(width, height)
    if vf:
        cmd.extend(["-vf", vf])

    cmd.extend([
        "-q:v", "3",
        "-f", "image2",
        "-vcodec", "mjpeg",
        str(temp_still_path),
    ])

    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if not temp_still_path.exists() or temp_still_path.stat().st_size == 0:
            return None
        temp_still_path.replace(still_path)
        return still_path
    except subprocess.CalledProcessError:
        try:
            if temp_still_path.exists():
                temp_still_path.unlink()
        except Exception:
            pass
        return None
    except Exception:
        try:
            if temp_still_path.exists():
                temp_still_path.unlink()
        except Exception:
            pass
        return None


# -----------------------------------------------------------------------------
# HLS streams
# -----------------------------------------------------------------------------

def cleanup_stale_stills() -> None:
    now = time.time()
    for item in STILL_CACHE_DIR.glob("*"):
        try:
            if now - item.stat().st_mtime > STILL_CACHE_TTL_SECONDS:
                item.unlink()
        except OSError:
            pass


def load_keyframes(filepath: Path) -> list[float]:
    """Times (pts) of a file's video keyframes, from its index or else a scan of the whole file (cached on disk)."""
    if (indexed := keyframes.from_index(filepath)) is not None:
        return indexed
    st = filepath.stat()
    key = f"{st.st_size}:{st.st_mtime_ns}:pts"
    cache_file = KEYFRAME_CACHE_DIR / f"{hashlib.md5(str(filepath).encode()).hexdigest()}.json"
    try:
        cached = json.loads(cache_file.read_text())
        if cached.get("key") == key:
            return cached["keyframes"]
    except (OSError, ValueError):
        pass

    result = subprocess.run(
        [FFPROBE_BIN, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", str(filepath)],
        capture_output=True, text=True,
    )
    packets = (line.split(",") for line in result.stdout.splitlines())
    times = sorted(float(p[0]) for p in packets if "K" in p[1] and p[0] != "N/A")
    KEYFRAME_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps({"key": key, "keyframes": times}))
    return times


def keyframe_dts(filepath: Path, video_index: int, pts: float, before: float) -> float:
    """Decoding time of the keyframe at `pts`; `before`: an earlier keyframe to read from."""
    # No -select_streams: with it ffprobe can take 10+ s to seek in an MKV
    result = subprocess.run(
        [FFPROBE_BIN, "-v", "error", "-read_intervals", f"{before:.6f}%{pts + 3:.6f}",
         "-show_entries", "packet=stream_index,pts_time,dts_time", "-of", "csv=p=0", str(filepath)],
        capture_output=True, text=True,
    )
    packets = (line.split(",") for line in result.stdout.splitlines())
    return next((float(p[2]) for p in packets if p[0] == str(video_index) and "N/A" not in p[1:3] and abs(float(p[1]) - pts) < 0.0005), pts)


def segment_bounds(duration: float, keyframes: Optional[list[float]]) -> list[float]:
    """Segment start times followed by the end time.

    Transcodes use a fixed grid; copied video cuts on the first keyframe at
    least HLS_SEGMENT_SECONDS after the previous cut."""
    if keyframes is None:
        bounds = [float(t) for t in range(0, math.ceil(duration), HLS_SEGMENT_SECONDS)]
    else:
        bounds = [0.0]
        for k in keyframes:
            if k < duration and k - bounds[-1] >= HLS_SEGMENT_SECONDS:
                bounds.append(k)
    if len(bounds) > 1 and duration - bounds[-1] < 0.5:
        bounds.pop()  # no sliver segment at the end
    bounds.append(duration)
    return bounds


class HlsSegmentUndecodable(Exception):
    """ffmpeg started at this segment and ended by itself without making it."""


class HlsRun:
    """One ffmpeg process writing segments start .. end-1 into a folder of its own,
    so runs that overlap never write the same file."""

    def __init__(self, stream: "HlsStream", start: int, end: int):
        self.start = start
        self.end = end  # first segment this run will not produce
        self.dir = stream.out_dir / f"run_{start:06d}_{time.monotonic_ns()}"
        self.dir.mkdir()
        self.list_path = self.dir / "run.csv"
        self.harvested = 0  # segments finished so far
        self.paused = False
        self.stopped = False  # by HlsStream._stop
        self.last_request = start
        with open(stream.out_dir / "ffmpeg.log", "ab") as log:
            self.process = psutil.Popen(stream._ffmpeg_cmd(start, end, self.dir), stdout=subprocess.DEVNULL, stderr=log)

    @property
    def position(self) -> int:
        """Segment the encoder is working on."""
        return self.start + self.harvested

    @property
    def running(self) -> bool:
        return self.process.poll() is None

    def covers(self, n: int) -> bool:
        return self.start <= n < self.end and n <= self.position + HLS_RESTART_GAP_SEGMENTS

    def resume(self) -> None:
        self.process.resume()
        self.paused = False


class HlsStream:
    """One rendition (file, audio track, quality, picture salvage, audio offset, copyable codecs) on a fixed segment grid.

    Every viewer (player instance) has its own ffmpeg run, (re)started at the
    segment it asks for, so viewers at different positions don't restart each
    other. A run stops at the next segment that already exists. Finished segments
    stay on disk, so seeking back into them is instant. A run is paused
    once it is far ahead of the viewers using it.
    """

    def __init__(self, stream_id: str, filepath: Path, probe: dict, audio_index: int, quality: str, salvage: str, audio_offset: float, copy_video_codecs: frozenset, copy_audio_codecs: frozenset):
        self.id = stream_id
        self.filepath = filepath
        self.probe = probe
        self.audio_index = audio_index
        self.quality = quality
        self.salvage = salvage
        self.audio_offset = audio_offset
        audio_streams = get_audio_streams(probe)
        self.audio_stream = audio_streams[audio_index] if audio_index < len(audio_streams) else None
        self.pad_audio = audio_ends_early(filepath, probe, self.audio_stream, audio_offset)
        self.audio_args = build_audio_args(self.audio_stream, frozenset() if self.pad_audio or audio_offset else copy_audio_codecs)
        self.copy_video = can_copy_video(probe, quality, salvage, copy_video_codecs)
        self.bounds = segment_bounds(playable_duration(filepath, probe), load_keyframes(filepath) if self.copy_video else None)
        self.cuts: dict[int, float] = {}  # copy mode: see _cut
        # Padding outruns the video copy, which would put all silence into the run's first
        # segments: from this segment on (none has sound left) every segment is its own run
        self.silent_from = self.segment_count
        if self.pad_audio:
            audio_end = stream_end(filepath, probe, self.audio_stream) + audio_offset
            self.silent_from = next((n for n, t in enumerate(self.bounds[:-1]) if t >= audio_end), self.segment_count)
        self.out_dir = HLS_CACHE_DIR / stream_id
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.done: dict[int, Path] = {}  # finished segment -> its file
        self.runs: dict[str, HlsRun] = {}  # viewer -> its encoder run
        self.viewers: dict[str, tuple[int, float]] = {}  # viewer -> (last requested segment, time)
        self.last_access = time.time()
        self.lock = threading.Lock()

    @property
    def segment_count(self) -> int:
        return len(self.bounds) - 1

    def playlist(self, viewer: str) -> str:
        durations = [b - a for a, b in zip(self.bounds, self.bounds[1:])]
        query = f"?viewer={viewer}" if viewer else ""
        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:6",
            f"#EXT-X-TARGETDURATION:{math.ceil(max(durations))}",
            "#EXT-X-MEDIA-SEQUENCE:0",
            "#EXT-X-PLAYLIST-TYPE:VOD",
            "#EXT-X-INDEPENDENT-SEGMENTS",
        ]
        for i, duration in enumerate(durations):
            lines += [f"#EXTINF:{duration:.6f},", f"/hls-seg/{self.id}/seg_{i:06d}.ts{query}"]
        lines.append("#EXT-X-ENDLIST")
        return "\n".join(lines) + "\n"

    def get_segment(self, n: int, viewer: str) -> Optional[Path]:
        """Path of finished segment n, starting or resuming ffmpeg as needed.
        None if it is not ready within HLS_SEGMENT_WAIT_SECONDS."""
        run = None
        with self.lock:
            now = self.last_access = time.time()
            self.viewers[viewer] = (n, now)
            self._harvest()
            if n not in self.done:
                # The viewer's own run first, else one another viewer is already on
                candidates = sorted(self.runs.items(), key=lambda item: item[0] != viewer)
                run = next((r for _, r in candidates if r.running and r.covers(n) and n >= r.position), None)
                if run is None:
                    self._start(viewer, n)
                    run = self.runs[viewer]
                else:
                    if run is not self.runs.get(viewer):
                        self._stop(viewer)  # its own run is somewhere else
                    if run.paused:
                        run.resume()
            for owner, run in self.runs.items():
                if run.covers(n):
                    # The owner may seek back; other viewers only ever need the run further on
                    run.last_request = n if owner == viewer else max(run.last_request, n)

        deadline = time.time() + HLS_SEGMENT_WAIT_SECONDS
        while True:
            with self.lock:
                self._harvest()
                if n in self.done:
                    return self.done[n]
                if run is None or run.position > n or not run.running:
                    # Started at n and went past it or exited by itself: retrying won't help
                    if run and run.start == n and (run.position > n or not run.stopped):
                        raise HlsSegmentUndecodable(n)
                    return None
                if time.time() > deadline:
                    return None
            time.sleep(0.05)

    def maintain(self) -> None:
        """Stop runs of departed viewers and runs that reached finished segments,
        pause/resume runs by their lead, and drop segments far behind every viewer."""
        with self.lock:
            now = time.time()
            for viewer in [v for v, (_, t) in self.viewers.items() if now - t > HLS_VIEWER_IDLE_SECONDS]:
                del self.viewers[viewer]
                self._stop(viewer)
            self._harvest()
            for viewer, run in list(self.runs.items()):
                if not run.running:
                    continue
                if run.position in self.done:  # caught up with another run's segments
                    self._stop(viewer)
                    continue
                lead = run.position - run.last_request
                if not run.paused and lead > HLS_AHEAD_PAUSE_SEGMENTS:
                    run.process.suspend()
                    run.paused = True
                elif run.paused and lead < HLS_AHEAD_PAUSE_SEGMENTS // 2:
                    run.resume()
            if self.viewers:
                floor = min(n for n, _ in self.viewers.values()) - HLS_KEEP_BEHIND_SEGMENTS
                for seg in [s for s in self.done if s < floor]:
                    self.done.pop(seg).unlink(missing_ok=True)

    def leave(self, viewer: str) -> None:
        with self.lock:
            self.viewers.pop(viewer, None)
            self._stop(viewer)

    def close(self) -> None:
        with self.lock:
            for viewer in list(self.runs):
                self._stop(viewer)
            shutil.rmtree(self.out_dir, ignore_errors=True)

    def _harvest(self) -> None:
        """Mark segments ffmpeg has closed; it lists each one in its run.csv when done."""
        for run in self.runs.values():
            try:
                lines = run.list_path.read_text().split("\n")[:-1]  # complete lines only
            except FileNotFoundError:
                continue
            for line in lines[run.harvested:]:
                path = run.dir / line.split(",", 1)[0]
                n = int(path.name[4:-3])
                # Another run was first, or a damaged part (ffmpeg still lists a file)
                if n in self.done or not self._is_complete(path):
                    path.unlink(missing_ok=True)
                else:
                    self.done[n] = path
            run.harvested = len(lines)

    def _is_complete(self, path: Path) -> bool:
        """False if a segment lacks picture or sound: players stall on it.
        Looks for the MPEG-TS packet headers of video, and of audio (AAC/MP3 or AC-3)."""
        data = path.read_bytes()
        return b"\x00\x00\x01\xe0" in data and (
            self.audio_stream is None or b"\x00\x00\x01\xc0" in data or b"\x00\x00\x01\xbd" in data)

    def _stop(self, viewer: str) -> None:
        run = self.runs.get(viewer)
        if run is None:
            return
        if run.running:
            run.stopped = True
            run.process.kill()
            run.process.wait()
        self._harvest()
        del self.runs[viewer]
        # Drop the segment a killed run was still writing
        for seg in run.dir.glob("seg_*.ts"):
            if self.done.get(int(seg.name[4:-3])) != seg:
                seg.unlink(missing_ok=True)
        run.list_path.unlink(missing_ok=True)

    def _start(self, viewer: str, n: int) -> None:
        self._stop(viewer)
        starts = {r.start for r in self.runs.values() if r.running}
        end = n + 1
        while end < min(self.segment_count, self.silent_from) and end not in self.done and end not in starts:
            end += 1
        self.runs[viewer] = HlsRun(self, n, end)

    def _cut(self, n: int) -> float:
        """File time where segment n starts. Copy mode: just before its keyframe's DTS,
        where the segment muxer cuts inside a run, so separate runs join without overlap."""
        if n in (0, self.segment_count) or not self.copy_video:
            return self.bounds[n]
        if n not in self.cuts:
            video_index = get_first_stream(self.probe, "video")["index"]
            self.cuts[n] = keyframe_dts(self.filepath, video_index, self.bounds[n], self.bounds[n - 1]) - 1e-6
        return self.cuts[n]

    def _ffmpeg_cmd(self, n: int, end: int, out_dir: Path) -> list[str]:
        """ffmpeg run producing segments n .. end-1."""
        start = self.bounds[n]
        pre = self._cut(n)
        output_args = []
        if self.copy_video:
            # Output -ss drops every packet before the cut: the leading non-keyframes
            # and the audio the previous segment already holds.
            if pre > 0:
                input_args = ["-ss", f"{pre:.6f}", "-copyts", "-fflags", "+genpts", "-i", str(self.filepath)]
                output_args = ["-ss", f"{pre:.6f}"]
            else:  # from the top a trim would drop the first keyframe (negative DTS)
                input_args = ["-fflags", "+genpts", "-i", str(self.filepath)]
            video_args = ["-c:v", "copy"]
        else:
            input_args = ["-fflags", "+genpts", "-i", str(self.filepath)]
            if pre > 0:  # "-ss 0" can fail on AVI and start decoding on a non-keyframe (grey first frames)
                # Input -ss trims only decoded streams; copied audio would start at the
                # previous index point, seconds early. Output -ss 0 drops those packets.
                input_args = ["-ss", f"{pre:.6f}", *input_args]
                output_args = ["-ss", "0"]
            video_stream = get_first_stream(self.probe, "video")
            video_args = [
                *build_video_encoder_args(
                    self.probe, salvaged_video_stream(video_stream) if self.salvage else video_stream, self.audio_stream, self.quality),
                "-force_key_frames", f"expr:gte(t,n_forced*{HLS_SEGMENT_SECONDS})",
                "-vf", build_video_filter(video_stream, self.salvage),
            ]

        audio_input = 0
        audio_filters = []
        offset = self.audio_offset
        if offset and "-copyts" in input_args:
            # One input, read early enough for sound that plays later. A second input would
            # run far ahead here: with -copyts and output -ss ffmpeg misjudges its position.
            seek = max(0.0, pre - max(offset, 0.0))
            input_args[input_args.index("-ss") + 1] = f"{seek:.6f}"
            # Sound that starts within this run gets silence before it
            audio_filters.append(f"asetpts=PTS+({offset})/TB" if seek else f"adelay={round(offset * 1000)}:all=1")
            output_args += ["-max_interleave_delta", str(2 * MAX_AUDIO_OFFSET_SECONDS * 1_000_000)]
        elif offset:
            # The file a second time, for the sound: read from `offset` earlier
            audio_input = 1
            if pre >= offset:
                input_args += ["-ss", f"{pre - offset:.6f}"]
            else:
                audio_filters.append(f"adelay={round((offset - pre) * 1000)}:all=1")
            input_args += ["-fflags", "+genpts", "-i", str(self.filepath)]
        if self.pad_audio:
            audio_filters.append("apad")  # silence until -t
        if audio_filters:
            output_args += ["-af", ",".join(audio_filters)]
        cmd = [
            FFMPEG_BIN, "-hide_banner", "-loglevel", "warning", *input_args, *output_args,
            "-map", "0:v:0", "-map", f"{audio_input}:a:{self.audio_index}?", "-sn", "-dn",
            *video_args, *self.audio_args,
        ]
        cmd += ["-t", f"{self._cut(end) - pre:.6f}"]
        # Cut times count from the first video frame (= start); the offset puts
        # timestamps back on the file timeline so separate runs line up seamlessly.
        cuts = ",".join(f"{b - start:.6f}" for b in self.bounds[n + 1:end])
        # Every segment gets a fresh TS muxer; flag its first packets as an
        # intentional discontinuity so players accept the restarted counters.
        cmd += [
            "-output_ts_offset", f"{pre:.6f}", "-f", "segment", "-segment_format", "mpegts",
            "-segment_format_options", "mpegts_flags=+initial_discontinuity",
        ]
        cmd += ["-segment_times", cuts, "-segment_time_delta", "0.05"] if cuts else ["-segment_time", "86400"]
        cmd += [
            "-segment_start_number", str(n),
            "-segment_list", str(out_dir / "run.csv"), "-segment_list_type", "csv",
            str(out_dir / "seg_%06d.ts"),
        ]
        return cmd


def get_hls_stream(filepath: Path, audio_index: int, quality: str, salvage: str, audio_offset: float, copy_video_codecs: frozenset, copy_audio_codecs: frozenset) -> HlsStream:
    stream_id = hashlib.md5(f"{filepath}|{audio_index}|{quality}|{salvage}|{audio_offset}|{sorted(copy_video_codecs)}|{sorted(copy_audio_codecs)}".encode()).hexdigest()[:16]
    with _HLS_LOCK:
        stream = _HLS_STREAMS.get(stream_id)
        if stream is None:
            if len(_HLS_STREAMS) >= HLS_MAX_STREAMS:
                oldest = min(_HLS_STREAMS.values(), key=lambda s: s.last_access)
                del _HLS_STREAMS[oldest.id]
                oldest.close()
            stream = HlsStream(stream_id, filepath, run_ffprobe(filepath), audio_index, quality, salvage, audio_offset, copy_video_codecs, copy_audio_codecs)
            _HLS_STREAMS[stream_id] = stream
        stream.last_access = time.time()
        return stream


def leave_hls_streams(viewer: str, keep: Optional[HlsStream] = None) -> None:
    """Stop the viewer's encoder runs, except in the stream `keep`."""
    if not viewer:
        return
    with _HLS_LOCK:
        streams = [s for s in _HLS_STREAMS.values() if s is not keep]
    for stream in streams:
        stream.leave(viewer)


def hls_maintenance_loop() -> None:
    last_still_cleanup = 0.0
    while True:
        time.sleep(2)
        try:
            now = time.time()
            with _HLS_LOCK:
                idle = [s for s in _HLS_STREAMS.values() if now - s.last_access > HLS_IDLE_TTL_SECONDS]
                for stream in idle:
                    del _HLS_STREAMS[stream.id]
                active = list(_HLS_STREAMS.values())
            for stream in idle:
                stream.close()
            for stream in active:
                stream.maintain()
            if now - last_still_cleanup > 60:
                cleanup_stale_stills()
                last_still_cleanup = now
        except Exception as exc:
            print(f"HLS maintenance error: {exc}")


# -----------------------------------------------------------------------------
# Routes
# -----------------------------------------------------------------------------

@app.route("/health", methods=["GET", "OPTIONS"])
def health():
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    response = jsonify({
        "ok": True,
        "sources": [s.id for s in sources.all_sources()],
    })
    return apply_cors_headers(response)


@app.route("/open/<path:relative_path>", methods=["GET", "OPTIONS"])
def open_file(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        if request.args.get("reveal"):
            desktop.reveal([filepath])
            response = jsonify({"status": "revealed"})
        else:
            desktop.open_file(filepath)
            response = jsonify({"status": "opened"})
        return apply_cors_headers(response)
    except Exception as e:
        abort(500, f"Failed to open file: {e}")


@app.route("/reachable/<path:relative_path>", methods=["GET"])
def reachable_endpoint(relative_path: str):
    """{reachable}: false once the file's drive or folder is gone (asked after a playback error)."""
    try:
        filepath = safe_media_path(relative_path)
    except ValueError:  # its source was removed
        return jsonify({"reachable": False})
    return jsonify({"reachable": file_reachable(filepath)})


@app.route("/duration/<path:relative_path>", methods=["GET", "OPTIONS"])
def duration_endpoint(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())
    
    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        # Use ffprobe to get just the duration - much faster than full probe
        cmd = [
            FFPROBE_BIN,
            "-i", str(filepath),
            "-show_entries", "format=duration",
            "-v", "quiet",
            "-of", "csv=p=0"
        ]
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        if result.returncode != 0:
            abort(415, "Failed to get duration")

        duration_str = result.stdout.strip()
        if not duration_str:
            abort(415, "No duration found")

        duration = float(duration_str)
        response = jsonify({
            "duration": duration,
            "formatted": f"{duration:.2f}"
        })
        
        # Apply CORS headers
        for k, v in build_cors_headers().items():
            response.headers[k] = v
            
        return response

    except ValueError:
        abort(415, "Invalid duration format")
    except Exception as e:
        abort(415, f"Duration extraction failed: {e}")


@app.route("/probe/<path:relative_path>", methods=["GET", "OPTIONS"])
def probe_endpoint(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        audio_stream_index = _parse_optional_stream_index(request.args.get("audio")) or 0
        subtitle_stream_index = _parse_optional_stream_index(request.args.get("sub"))
        subtitle_file = safe_subtitle_path(request.args.get("subfile")) if request.args.get("subfile") else None
        salvage = normalize_salvage(request.args.get("salvage"))
        audio_offset = parse_audio_offset(request.args.get("ao"))
        probe = run_ffprobe(filepath)
        mode = get_effective_playback_mode(filepath, probe, audio_stream_index, subtitle_stream_index, subtitle_file, salvage, audio_offset)
        debug = build_delivery_debug(filepath, probe, mode, audio_stream_index, subtitle_stream_index, subtitle_file, *parse_copy_codecs(), salvage, audio_offset)
    except ValueError:
        abort(400, "Invalid stream selection")
    except Exception as e:
        abort(415, f"Media probe failed: {e}")

    response = jsonify({
        "path": str(filepath),
        "mode": mode,
        "supports_subtitle_burn": ffmpeg_supports_subtitles_filter(),
        "selected_audio_stream": audio_stream_index,
        "selected_subtitle_stream": subtitle_stream_index,
        "selected_subtitle_file": str(subtitle_file) if subtitle_file else None,
        "audio_streams": get_audio_streams(probe),
        "subtitle_streams": get_subtitle_streams(probe),
        "debug": debug,
        "probe": probe,
    })
    for k, v in build_cors_headers().items():
        response.headers[k] = v
    return response


@app.route("/still/<path:relative_path>", methods=["GET", "OPTIONS"])
def still_endpoint(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        seek_time = _clamp_non_negative_float(request.args.get("t"), 0.0)
        width = _parse_optional_dimension(request.args.get("w"))
        height = _parse_optional_dimension(request.args.get("h"))
    except ValueError:
        abort(400, "Invalid still parameters")

    still_path = create_still_image(filepath, seek_time, width, height)
    if still_path is None or not still_path.exists():
        abort(415, "Failed to render still image")

    response = send_file(still_path, mimetype="image/jpeg", max_age=3600)
    return apply_cors_headers(response)


@app.route("/save-still/<path:relative_path>", methods=["POST", "OPTIONS"])
def save_still_endpoint(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        seek_time = _clamp_non_negative_float(request.args.get("t"), 0.0)
    except ValueError:
        abort(400, "Invalid still parameters")

    try:
        username = user.sanitize_username(request.args.get("username") or "user")
    except user.UserError as exc:
        _abort_on_user_error(exc)

    still_path = create_still_image(filepath, seek_time, None, None)
    if still_path is None or not still_path.exists():
        abort(415, "Failed to render still image")

    try:
        target_path = user.save_still(still_path, username, filepath, seek_time)
    except user.UserError as exc:
        _abort_on_user_error(exc)
    except OSError:
        abort(500, "Failed to save still image")

    saved_relative = target_path.relative_to(BASE_DIR).as_posix()
    payload = {
        "status": "ok",
        "path": saved_relative,
        "filename": target_path.name,
        "username": username,
        "seek_time": seek_time,
    }
    response = jsonify(payload)
    return apply_cors_headers(response)


@app.route("/delete-still/<path:relative_path>", methods=["DELETE", "OPTIONS"])
def delete_still_endpoint(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    # relative_path is expected to be of the form "user/<username>/stills/<file>"
    # (the same shape that save-still returned in payload["path"]).
    try:
        deleted = user.delete_still(relative_path)
    except user.UserError as exc:
        _abort_on_user_error(exc)
    except OSError:
        abort(500, "Failed to delete still image")

    # Idempotent: already gone is OK.
    return apply_cors_headers(jsonify({"status": "ok", "missing": not deleted}))


def _viewer_id() -> str:
    """The player instance asking (?viewer=); each one gets its own encoder run."""
    viewer = request.args.get("viewer", "")
    return viewer if viewer.isascii() and viewer.isalnum() and len(viewer) <= 16 else ""


@app.route("/hls/<path:relative_path>", methods=["GET", "OPTIONS"])
def hls_playlist(relative_path: str):
    """Full-length VOD playlist; seeking is plain currentTime on the client."""
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        audio_stream_index = _parse_optional_stream_index(request.args.get("audio")) or 0
        audio_offset = parse_audio_offset(request.args.get("ao"))
    except ValueError:
        abort(400, "Invalid stream selection")

    try:
        stream = get_hls_stream(filepath, audio_stream_index, normalize_hls_quality(request.args.get("q")),
                                normalize_salvage(request.args.get("salvage")), audio_offset, *parse_copy_codecs())
    except (RuntimeError, KeyError, ValueError) as exc:  # ffprobe failed or no duration
        abort(415, f"Cannot stream this file: {exc}")

    # Another quality, audio track, salvage level or audio offset: the run of the previous one would only slow this one down
    leave_hls_streams(_viewer_id(), keep=stream)
    resp = _cors_text_response(stream.playlist(_viewer_id()), "application/vnd.apple.mpegurl")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/hls-stop", methods=["POST"])
def hls_stop():
    """A player page was left: stop its encoder runs (sent with navigator.sendBeacon)."""
    leave_hls_streams(_viewer_id())
    return ("", 204)


@app.route("/hls-seg/<stream_id>/<segment_name>", methods=["GET", "OPTIONS"])
def hls_segment(stream_id: str, segment_name: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    stream = _HLS_STREAMS.get(stream_id)
    if stream is None:
        abort(404, "Unknown stream")
    try:
        n = int(segment_name.removeprefix("seg_").removesuffix(".ts"))
    except ValueError:
        abort(404, "Invalid segment")
    if not 0 <= n < stream.segment_count:
        abort(404, "Invalid segment")

    try:
        seg_path = stream.get_segment(n, _viewer_id())
    except HlsSegmentUndecodable:
        # A 4xx, so hls.js gives up instead of retrying
        if not file_reachable(stream.filepath):
            return _cors_text_response("The file is no longer reachable", "text/plain", status=410)
        return _cors_text_response("This part of the file cannot be decoded", "text/plain", status=422)
    except OSError as exc:
        print(f"HLS segment {stream_id}/{n} failed: {exc}")
        seg_path = None
    if seg_path is None:
        return _cors_text_response("Segment not ready", "text/plain", status=503)

    resp = send_file(seg_path, mimetype="video/MP2T", conditional=True)
    resp.headers["Cache-Control"] = "no-store"
    return apply_cors_headers(resp)


@app.route("/subtitles/<path:relative_path>", methods=["GET", "OPTIONS"])
def subtitles_endpoint(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        stream_index = _parse_optional_stream_index(request.args.get("stream")) or 0
    except ValueError:
        abort(400, "Invalid stream index")

    cmd = [
        FFMPEG_BIN,
        "-hide_banner", "-loglevel", "warning",
        "-i", str(filepath),
        "-map", f"0:s:{stream_index}",
        "-f", "webvtt",
        "pipe:1",
    ]

    try:
        process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        abort(503, "Server busy")

    def generate():
        try:
            while True:
                chunk = process.stdout.read(8192)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                process.stdout.close()
            except Exception:
                pass
            try:
                process.kill()
            except Exception:
                pass

    headers = {"Content-Type": "text/vtt; charset=utf-8", **build_cors_headers()}
    return Response(generate(), status=200, headers=headers, direct_passthrough=True)


MAX_SPEECH_RANGE_SECONDS = 60  # per request


@app.route("/speech/<path:relative_path>", methods=["GET"])
def speech_endpoint(relative_path: str):
    """?start=&end= in seconds of the file, stream= audio track: [times where speech starts]"""
    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    start = request.args.get("start", type=float)
    end = request.args.get("end", type=float)
    stream = request.args.get("stream", 0, type=int)
    if start is None or end is None or not 0 <= start < end <= start + MAX_SPEECH_RANGE_SECONDS:
        abort(400, f"Invalid range (at most {MAX_SPEECH_RANGE_SECONDS} s)")

    try:
        if not 0 <= stream < len(get_audio_streams(run_ffprobe(filepath))):
            abort(400, "Invalid stream index")
        return jsonify(speech.starts(filepath, start, end, stream))
    except (speech.DecodeError, subprocess.SubprocessError) as e:
        abort(415, f"Sound not readable: {e}")


@app.route("/<path:relative_path>", methods=["GET", "HEAD", "OPTIONS"])
def movie_stream(relative_path: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    try:
        filepath = safe_media_path(relative_path)
    except ValueError:
        abort(403, "Invalid path")

    if not is_allowed_video_file(filepath):
        abort(404, "Video file not found")

    try:
        audio_stream_index = _parse_optional_stream_index(request.args.get("audio")) or 0
        subtitle_stream_index = _parse_optional_stream_index(request.args.get("sub"))
        subtitle_file = safe_subtitle_path(request.args.get("subfile")) if request.args.get("subfile") else None
    except ValueError:
        abort(400, "Invalid stream selection")

    try:
        probe = run_ffprobe(filepath)
        mode = get_effective_playback_mode(filepath, probe, audio_stream_index, subtitle_stream_index, subtitle_file)
    except Exception as e:
        abort(415, f"Invalid or unsupported media file: {e}")

    if mode != "direct":
        abort(415, "Not directly playable; use /hls")

    if request.method == "HEAD":
        headers = {
            "Content-Type": "video/mp4",
            "Cache-Control": "no-store",
            **build_cors_headers(),
        }
        return ("", 200, headers)

    response = send_file(filepath, mimetype="video/mp4", conditional=True)
    response.headers["Cache-Control"] = "no-store"
    return apply_cors_headers(response)


# -----------------------------------------------------------------------------
# Users and per-user settings (logic lives in scripts/user.py)
# -----------------------------------------------------------------------------

@app.route("/user", methods=["GET"])
def list_users():
    """List all available usernames."""
    return jsonify({"users": user.list_users()})


@app.route("/user", methods=["POST"])
def create_user():
    """Create a new user directory."""
    data = request.get_json(force=True, silent=True) or {}
    try:
        username = user.create_user(data.get("username") or "")
    except user.UserError as exc:
        _abort_on_user_error(exc)
    return jsonify({"ok": True, "username": username}), 201


@app.route("/user/<username>/settings", methods=["GET"])
def get_all_settings(username: str):
    """Get all settings for a user."""
    try:
        return jsonify(user.read_all_settings(username))
    except user.UserError as exc:
        _abort_on_user_error(exc)


@app.route("/user/<username>/settings/<key>", methods=["GET"])
def get_setting(username: str, key: str):
    """Get a single settings key for a user."""
    try:
        return jsonify(user.read_setting(username, key))
    except user.UserError as exc:
        _abort_on_user_error(exc)


@app.route("/user/<username>/settings/<key>", methods=["PUT", "POST", "OPTIONS"])
def put_setting(username: str, key: str):
    """Save a single settings key for a user. Null deletes the key."""
    if request.method == "OPTIONS":
        return ("", 204)
    try:
        user.write_setting(username, key, request.get_json(force=True, silent=True))
    except user.UserError as exc:
        _abort_on_user_error(exc)
    return jsonify({"ok": True})


@app.route("/user/<username>/settings/<key>", methods=["PATCH"])
def patch_setting(username: str, key: str):
    """Save some entries of a settings map ({entry: value}), keeping the others. Null deletes one."""
    entries = request.get_json(force=True)
    if not isinstance(entries, dict):
        abort(400)
    try:
        user.write_setting_entries(username, key, entries)
    except user.UserError as exc:
        _abort_on_user_error(exc)
    return jsonify({"ok": True})


@app.route("/user/<username>/settings/<key>/<path:entry>", methods=["PUT"])
def put_setting_entry(username: str, key: str, entry: str):
    """Save one entry of a settings map (e.g. one title's progress). Null deletes it."""
    try:
        user.write_setting_entries(username, key, {entry: request.get_json(force=True, silent=True)})
    except user.UserError as exc:
        _abort_on_user_error(exc)
    return jsonify({"ok": True})


@app.route("/user/<username>/import", methods=["POST"])
def import_user_data(username: str):
    """Import a full export blob (old format) into a user's settings."""
    payload = request.get_json(force=True, silent=True) or {}
    try:
        imported = user.import_settings(username, payload.get("data") or payload)
    except user.UserError as exc:
        _abort_on_user_error(exc)
    return jsonify({"ok": True, "imported": imported})


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------

if __name__ == "__main__":
    # Streams do not survive a restart: start with an empty segment cache
    shutil.rmtree(HLS_CACHE_DIR, ignore_errors=True)
    HLS_CACHE_DIR.mkdir()

    print("BASE_DIR:", BASE_DIR)
    print("Sources:", ", ".join(f"{s.id}={s.path}" for s in sources.all_sources()))
    threading.Thread(target=hls_maintenance_loop, daemon=True).start()
    if sys.platform == "win32":  # "localhost" is tried over IPv6 first there, and a refusal takes seconds
        threading.Thread(target=app.run, kwargs={"host": "::1", "port": 6375, "threaded": True}, daemon=True).start()
    app.run(host="0.0.0.0", port=6375, threaded=True)
