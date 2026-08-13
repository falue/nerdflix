#!/usr/bin/env python3
import io
import json
import math
import re
import shutil
import subprocess
import os
import errno
import hashlib
import threading
import time
import uuid
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import urlparse

from flask import Flask, Response, abort, request, jsonify, send_file
from werkzeug.exceptions import HTTPException
from user import create_avatar

app = Flask(__name__)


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
MEDIA_ROOT = (BASE_DIR / "media").resolve()
OUTPUT_ROOT = (BASE_DIR / "output").resolve()
USER_ROOT = (BASE_DIR / "user").resolve()
USER_ROOT.mkdir(exist_ok=True)

FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"

DEFAULT_VIDEO_CODEC = "libx264"
DEFAULT_AUDIO_CODEC = "aac"
DEFAULT_PRESET = "ultrafast"
# Default OFF: VideoToolbox H.264 produces visibly worse quality per bit than
# libx264 even at high bitrates. libx264 -preset superfast is fast enough for
# real-time HLS on Apple Silicon (>200 fps @ 1080p) and the encoder choice is
# the dominant quality factor. Re-enable explicitly with NERDFLIX_USE_VIDEOTOOLBOX=1.
USE_VIDEOTOOLBOX = os.environ.get("NERDFLIX_USE_VIDEOTOOLBOX", "0").strip().lower() not in {"0", "false", "no", "off"}
VIDEOTOOLBOX_VIDEO_CODEC = "h264_videotoolbox"

CHUNK_SIZE = 16 * 1024  # Even smaller chunks for instant response
SEEK_CACHE_BUCKET_SECONDS = 30
SEEK_CACHE_SEGMENT_SECONDS = 45

ALLOWED_VIDEO_EXTENSIONS = {
    ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".mp4", ".m4v", ".ts", ".mpeg", ".mpg"
}

ALLOWED_SUBTITLE_EXTENSIONS = {
    ".srt", ".vtt", ".ass", ".ssa", ".sub"
}

BROWSER_FRIENDLY_VIDEO_CODECS = {"h264", "avc1"}
BROWSER_FRIENDLY_AUDIO_CODECS = {"aac", "mp4a", "mp4a.40.2"}
SUPPORTED_BURNABLE_SUBTITLE_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}

# Fragmented MP4 flags for live transcoding (efficient streaming)
MP4_MOVFLAGS = "frag_keyframe+empty_moov+default_base_moof"

# Cache for pre-transcoded segments
SEGMENT_CACHE_DIR = Path("/tmp/transcode_segments")
SEGMENT_CACHE_DIR.mkdir(exist_ok=True)

# HLS cache (on-demand)
HLS_CACHE_DIR = Path("/tmp/transcode_hls")
HLS_CACHE_DIR.mkdir(exist_ok=True)

STILL_CACHE_DIR = Path("/tmp/transcode_stills")
STILL_CACHE_DIR.mkdir(exist_ok=True)

HLS_SEGMENT_TIME_SECONDS = 4
HLS_START_BUCKET_SECONDS = 10
HLS_JOB_TTL_SECONDS = 900
MAX_HLS_JOBS = 8
ACTIVE_JOB_PROTECT_SECONDS = 120
SEGMENT_CACHE_TTL_SECONDS = 3600
STILL_CACHE_TTL_SECONDS = 1800
MAX_DELIVERED_VIDEO_BITRATE = 28000000
MIN_DELIVERED_VIDEO_BITRATE = 3500000

# Quality presets for the live HLS path. `auto` is the current default
# (libx264 CRF 17 superfast, ~1.35x source bitrate ceiling).
HLS_QUALITY_PRESETS = {
    "auto":   {"crf": "17", "preset": "superfast", "bitrate_mult": 1.35, "maxrate_mult": 1.8, "vt_q": "70"},
    "low":    {"crf": "23", "preset": "superfast", "bitrate_mult": 0.7,  "maxrate_mult": 1.2, "vt_q": "55"},
    "high":   {"crf": "14", "preset": "superfast", "bitrate_mult": 2.0,  "maxrate_mult": 2.4, "vt_q": "80"},
    "source": {"crf": "11", "preset": "veryfast",  "bitrate_mult": 3.0,  "maxrate_mult": 3.5, "vt_q": "90"},
}
DEFAULT_HLS_QUALITY = "auto"


def normalize_hls_quality(value: Optional[str]) -> str:
    if not value:
        return DEFAULT_HLS_QUALITY
    v = str(value).strip().lower()
    return v if v in HLS_QUALITY_PRESETS else DEFAULT_HLS_QUALITY

_HLS_JOBS_LOCK = threading.Lock()
_HLS_JOBS: dict[str, "HlsJob"] = {}
_HLS_JOB_PARAMS: dict[str, dict] = {}
_SEGMENT_BUILD_LOCK = threading.Lock()
_SEGMENT_BUILDS_IN_PROGRESS: set[str] = set()
_SUBTITLES_FILTER_SUPPORTED: Optional[bool] = None
_CACHE_CLEANUP_LOCK = threading.Lock()

# -----------------------------------------------------------------------------
# Helpers: general
# -----------------------------------------------------------------------------

def safe_media_path(relative_path: str) -> Path:
    candidate = (MEDIA_ROOT / relative_path).resolve()
    if not str(candidate).startswith(str(MEDIA_ROOT)):
        raise ValueError("Path escapes MEDIA_ROOT")
    return candidate


def safe_subtitle_path(relative_path: str) -> Path:
    normalized_path = (relative_path or "").strip()
    if normalized_path.startswith("http://") or normalized_path.startswith("https://"):
        parsed_url = urlparse(normalized_path)
        normalized_path = parsed_url.path

    normalized_path = normalized_path.lstrip("/")
    # Subtitle files may live in the media tree or the output tree.
    candidate = (BASE_DIR / normalized_path).resolve()
    allowed_roots = (str(MEDIA_ROOT), str(OUTPUT_ROOT))

    if not any(str(candidate).startswith(r) for r in allowed_roots):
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
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS, POST, PUT, DELETE",
    }


def apply_cors_headers(response):
    for k, v in build_cors_headers().items():
        response.headers[k] = v
    return response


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
    cmd = [
        FFPROBE_BIN,
        "-v", "error",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(filepath),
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
    (num, den) when the SAR is defined and non-trivial, otherwise None."""
    if not sar or not isinstance(sar, str) or ":" not in sar:
        return None
    try:
        num_s, den_s = sar.split(":", 1)
        num, den = int(num_s), int(den_s)
    except (ValueError, TypeError):
        return None
    if num <= 0 or den <= 0 or num == den:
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


def estimate_target_video_bitrate(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict], for_seek_cache: bool = False, force_software: bool = False, quality: str = DEFAULT_HLS_QUALITY) -> int:
    source_video_bitrate = estimate_source_video_bitrate(probe, video_stream, audio_stream)
    width, height = get_video_dimensions(video_stream)
    quality_floor = estimate_quality_floor(width, height)
    preset = HLS_QUALITY_PRESETS.get(normalize_hls_quality(quality), HLS_QUALITY_PRESETS[DEFAULT_HLS_QUALITY])
    live_mult = float(preset["bitrate_mult"])
    if source_video_bitrate is not None:
        target = int(min(MAX_DELIVERED_VIDEO_BITRATE, max(quality_floor, source_video_bitrate * (live_mult if not for_seek_cache else 0.55))))
    else:
        codec = get_active_video_codec(for_seek_cache=for_seek_cache, force_software=force_software)
        if codec == VIDEOTOOLBOX_VIDEO_CODEC:
            target = 5200000 if not for_seek_cache else 2600000
        else:
            target = 4500000 if not for_seek_cache else 2400000
        target = max(target, quality_floor if not for_seek_cache else min(quality_floor, 2800000))
    return int(max(MIN_DELIVERED_VIDEO_BITRATE if not for_seek_cache else 1400000, min(MAX_DELIVERED_VIDEO_BITRATE, target)))


def get_target_video_bitrate(for_seek_cache: bool = False, force_software: bool = False) -> Optional[int]:
    return None


def get_target_video_maxrate(for_seek_cache: bool = False, force_software: bool = False) -> Optional[int]:
    bitrate = get_target_video_bitrate(for_seek_cache=for_seek_cache, force_software=force_software)
    if bitrate is None:
        return None
    return int(bitrate * (1.18 if not for_seek_cache else 1.12))


def resolve_delivery_bitrates(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict], for_seek_cache: bool = False, force_software: bool = False, quality: str = DEFAULT_HLS_QUALITY) -> tuple[int, int, int]:
    bitrate = estimate_target_video_bitrate(probe, video_stream, audio_stream, for_seek_cache=for_seek_cache, force_software=force_software, quality=quality)
    maxrate = int(bitrate * (1.18 if not for_seek_cache else 1.12))
    bufsize = int(maxrate * (1.6 if not for_seek_cache else 1.35))
    return bitrate, maxrate, bufsize


def build_delivery_debug(filepath: Path, probe: dict, mode: str, audio_stream_index: int, subtitle_stream_index: Optional[int], subtitle_file: Optional[Path]) -> dict:
    video_stream = get_first_stream(probe, "video")
    audio_streams = get_audio_streams(probe)
    selected_audio_stream = audio_streams[audio_stream_index] if 0 <= audio_stream_index < len(audio_streams) else get_first_stream(probe, "audio")
    subtitle_filter_active = subtitle_stream_index is not None or subtitle_file is not None
    force_software = subtitle_filter_active
    source_video_bitrate = estimate_source_video_bitrate(probe, video_stream, selected_audio_stream)
    delivered_video_bitrate = None if mode == "direct" else estimate_target_video_bitrate(probe, video_stream, selected_audio_stream, force_software=force_software)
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
    elif mode == "transcode_audio":
        delivery_label = "Video direct-compatible, live audio transcode"
        delivery_reason = "The video stream is browser-friendly, but the selected audio path requires live transcoding."
    else:
        if subtitle_filter_active:
            delivery_label = "Full live transcode with subtitle burn-in"
            delivery_reason = "Selected subtitles require video re-encoding so the subtitles can be burned into the stream."
        elif ext not in {".mp4", ".m4v"} or not is_mp4_container(probe):
            delivery_label = "Full live transcode for container compatibility"
            delivery_reason = "The original container is not directly browser-friendly, so Nerdflix transcodes it to MP4/H.264/AAC."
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
            "output_container": source_container if mode == "direct" else "mp4",
            "video_codec": normalize_codec_name((video_stream or {}).get("codec_name")) if mode == "direct" else get_active_video_codec(force_software=force_software),
            "audio_codec": normalize_codec_name((selected_audio_stream or {}).get("codec_name")) if mode == "direct" else DEFAULT_AUDIO_CODEC,
            "video_encoder": None if mode == "direct" else get_active_video_codec(force_software=force_software),
            "video_bitrate": delivered_video_bitrate,
            "video_maxrate": None if mode == "direct" else int(delivered_video_bitrate * 1.18),
            "audio_bitrate": parse_optional_float((selected_audio_stream or {}).get("bit_rate")) if mode == "direct" else 128000,
            "pixel_format": (video_stream or {}).get("pix_fmt") if mode == "direct" else "yuv420p",
            "subtitle_burned": subtitle_filter_active,
            "subtitle_source": "embedded" if subtitle_stream_index is not None else ("external" if subtitle_file is not None else None),
            "selected_audio_stream": audio_stream_index,
            "selected_subtitle_stream": subtitle_stream_index,
            "selected_subtitle_file": str(subtitle_file) if subtitle_file else None,
            "force_software_encode": force_software,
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


def get_effective_playback_mode(filepath: Path, probe: dict, audio_stream_index: int = 0, subtitle_stream_index: Optional[int] = None, subtitle_file: Optional[Path] = None) -> str:
    mode = decide_playback_mode(filepath, probe)
    if subtitle_stream_index is not None or subtitle_file is not None:
        return "transcode_full"
    if audio_stream_index > 0 and mode == "direct":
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


def ffmpeg_escape_filter_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def build_subtitle_filter(filepath: Path, subtitle_stream_index: Optional[int]) -> Optional[str]:
    if subtitle_stream_index is None:
        return None
    escaped_path = ffmpeg_escape_filter_value(str(filepath))
    return f"subtitles=filename='{escaped_path}':si={subtitle_stream_index}"


def build_video_vf_chain(subtitle_filter: Optional[str]) -> str:
    """Return the full -vf chain for a transcode.

    Always prepends a SAR-normalizing scale so anamorphic sources (e.g.
    DVD rips with SAR 64:45) are rendered at their true display aspect
    instead of being letter-boxed/squished by downstream encoders or
    players. `setsar=1` ensures the output SPS reports square pixels."""
    desar = "scale=trunc(iw*sar/2)*2:ih,setsar=1"
    if subtitle_filter:
        return f"{desar},{subtitle_filter}"
    return desar


def build_external_subtitle_filter(subtitle_file: Optional[Path]) -> Optional[str]:
    if subtitle_file is None:
        return None
    escaped_path = ffmpeg_escape_filter_value(str(subtitle_file))
    return f"subtitles=filename='{escaped_path}'"


def ffmpeg_base_input_args(filepath: Path, seek_time: Optional[float] = None, audio_stream_index: int = 0, accurate_seek: bool = False) -> list[str]:
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "warning",
    ]

    if seek_time is not None and not accurate_seek:
        cmd.extend(["-ss", str(seek_time)])

    cmd.extend([
        "-fflags", "+genpts",
        "-i", str(filepath),
        "-map", "0:v:0?",
        "-map", f"0:a:{audio_stream_index}?",
        "-sn",
        "-dn",
    ])

    if seek_time is not None and accurate_seek:
        cmd.extend(["-ss", str(seek_time)])

    return cmd


def ffmpeg_output_mp4_pipe_args() -> list[str]:
    return [
        "-f", "mp4",
        "-movflags", MP4_MOVFLAGS,
        "pipe:1",
    ]


def get_active_video_codec(for_seek_cache: bool = False, force_software: bool = False) -> str:
    if force_software:
        return DEFAULT_VIDEO_CODEC
    if USE_VIDEOTOOLBOX and not for_seek_cache:
        return VIDEOTOOLBOX_VIDEO_CODEC
    return DEFAULT_VIDEO_CODEC


def get_active_video_encoder_args(for_seek_cache: bool = False, force_software: bool = False) -> list[str]:
    raise RuntimeError("Dynamic encoder args require probe context")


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


def build_video_encoder_args(probe: dict, video_stream: Optional[dict], audio_stream: Optional[dict], for_seek_cache: bool = False, force_software: bool = False, quality: str = DEFAULT_HLS_QUALITY) -> list[str]:
    codec = get_active_video_codec(for_seek_cache=for_seek_cache, force_software=force_software)
    bitrate, maxrate, bufsize = resolve_delivery_bitrates(probe, video_stream, audio_stream, for_seek_cache=for_seek_cache, force_software=force_software, quality=quality)
    level = _h264_level_for_stream(video_stream)
    preset_profile = HLS_QUALITY_PRESETS.get(normalize_hls_quality(quality), HLS_QUALITY_PRESETS[DEFAULT_HLS_QUALITY])

    if codec == VIDEOTOOLBOX_VIDEO_CODEC:
        # Constant-quality (CQ) mode on VideoToolbox: allocates bits per scene
        # complexity instead of flatlining at -b:v. -maxrate/-bufsize kept as a
        # safety ceiling so pathological scenes can't blow network budgets.
        args = [
            "-c:v", codec,
            "-allow_sw", "1",
            "-pix_fmt", "yuv420p",
            "-q:v", "55" if for_seek_cache else preset_profile["vt_q"],
            "-maxrate", str(maxrate),
            "-bufsize", str(bufsize),
            "-g", "48",
            "-keyint_min", "48",
            "-profile:v", "high",
            "-level:v", level,
        ]
        return args

    # libx264 path: pure CRF rate control on the live HLS path (no -b:v, no
    # -tune fastdecode) so quality is not starved on complex scenes. The seek
    # cache keeps a tighter ABR-style cap so its file size stays bounded.
    if for_seek_cache:
        return [
            "-c:v", DEFAULT_VIDEO_CODEC,
            "-preset", DEFAULT_PRESET,
            "-tune", "fastdecode",
            "-pix_fmt", "yuv420p",
            "-profile:v", "high",
            "-crf", "21",
            "-g", "48",
            "-keyint_min", "48",
            "-sc_threshold", "0",
            "-b:v", str(bitrate),
            "-maxrate", str(maxrate),
            "-bufsize", str(bufsize),
        ]
    return [
        "-c:v", DEFAULT_VIDEO_CODEC,
        "-preset", preset_profile["preset"],
        "-pix_fmt", "yuv420p",
        "-profile:v", "high",
        "-level:v", level,
        "-crf", preset_profile["crf"],
        "-g", "48",
        "-keyint_min", "48",
        "-sc_threshold", "0",
        "-maxrate", str(int(maxrate * float(preset_profile["maxrate_mult"]))),
        "-bufsize", str(int(bufsize * float(preset_profile["maxrate_mult"]))),
    ]


def ffmpeg_cmd_audio_only(filepath: Path, probe: dict, seek_time: Optional[float] = None, audio_stream_index: int = 0, subtitle_stream_index: Optional[int] = None, subtitle_file: Optional[Path] = None) -> list[str]:
    subtitle_filter = build_external_subtitle_filter(subtitle_file) or build_subtitle_filter(filepath, subtitle_stream_index)
    force_software = subtitle_filter is not None
    cmd = ffmpeg_base_input_args(filepath, seek_time, audio_stream_index, accurate_seek=subtitle_filter is not None)
    video_stream = get_first_stream(probe, "video")
    audio_streams = get_audio_streams(probe)
    selected_audio_stream = audio_streams[audio_stream_index] if 0 <= audio_stream_index < len(audio_streams) else get_first_stream(probe, "audio")

    cmd.extend([
        *build_video_encoder_args(probe, video_stream, selected_audio_stream, force_software=force_software),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "128k",
    ])

    cmd.extend(["-vf", build_video_vf_chain(subtitle_filter)])

    cmd.extend(ffmpeg_output_mp4_pipe_args())
    return cmd


def ffmpeg_cmd_hls_transcode(filepath: Path, probe: dict, out_dir: Path, start_time: int, audio_stream_index: int = 0, subtitle_stream_index: Optional[int] = None, subtitle_file: Optional[Path] = None, quality: str = DEFAULT_HLS_QUALITY) -> list[str]:
    subtitle_filter = build_external_subtitle_filter(subtitle_file) or build_subtitle_filter(filepath, subtitle_stream_index)
    force_software = subtitle_filter is not None
    video_stream = get_first_stream(probe, "video")
    audio_streams = get_audio_streams(probe)
    selected_audio_stream = audio_streams[audio_stream_index] if 0 <= audio_stream_index < len(audio_streams) else get_first_stream(probe, "audio")
    bitrate, maxrate, bufsize = resolve_delivery_bitrates(probe, video_stream, selected_audio_stream, for_seek_cache=False, force_software=force_software, quality=quality)
    playlist_path = out_dir / "index.m3u8"
    segment_pattern = str(out_dir / "seg_%06d.ts")

    cmd = ffmpeg_base_input_args(filepath, float(start_time), audio_stream_index, accurate_seek=subtitle_filter is not None)
    cmd.extend([
        *build_video_encoder_args(probe, video_stream, selected_audio_stream, for_seek_cache=False, force_software=force_software, quality=quality),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "192k",
        "-f", "hls",
        "-hls_time", str(HLS_SEGMENT_TIME_SECONDS),
        "-hls_list_size", "0",
        "-hls_allow_cache", "1",
        "-hls_playlist_type", "event",
        "-hls_flags", "independent_segments",
        "-hls_segment_filename", segment_pattern,
    ])

    cmd.extend(["-vf", build_video_vf_chain(subtitle_filter)])

    cmd.append(str(playlist_path))
    return cmd


def get_segment_cache_key(filepath: Path, seek_time: float) -> str:
    file_hash = hashlib.md5(str(filepath).encode()).hexdigest()[:8]
    segment_bucket = int(max(0, seek_time) // SEEK_CACHE_BUCKET_SECONDS)
    return f"{file_hash}_{segment_bucket}.mp4"


def get_segment_bucket_start(seek_time: float) -> float:
    return float(int(max(0, seek_time) // SEEK_CACHE_BUCKET_SECONDS) * SEEK_CACHE_BUCKET_SECONDS)


def _build_seek_segment(filepath: Path, segment_path: Path, segment_start_time: float) -> Optional[Path]:
    probe = run_ffprobe(filepath)
    video_stream = get_first_stream(probe, "video")
    audio_stream = get_first_stream(probe, "audio")
    temp_segment_path = segment_path.with_suffix(segment_path.suffix + f".{uuid.uuid4().hex}.tmp")
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "warning",
        "-ss", str(segment_start_time),
        "-i", str(filepath),
        "-t", str(SEEK_CACHE_SEGMENT_SECONDS),
        *build_video_encoder_args(probe, video_stream, audio_stream, for_seek_cache=True),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "96k",
        "-movflags", "+faststart",
        "-vf", build_video_vf_chain(None),
        "-f", "mp4",
        str(temp_segment_path),
    ]

    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        temp_segment_path.replace(segment_path)
    except subprocess.CalledProcessError:
        try:
            if temp_segment_path.exists():
                temp_segment_path.unlink()
        except Exception:
            pass
        return None
    except Exception:
        try:
            if temp_segment_path.exists():
                temp_segment_path.unlink()
        except Exception:
            pass
        return None

    return segment_path


def create_instant_seek_segment(filepath: Path, seek_time: float) -> Optional[Path]:
    cache_key = get_segment_cache_key(filepath, seek_time)
    segment_path = SEGMENT_CACHE_DIR / cache_key
    segment_start_time = get_segment_bucket_start(seek_time)

    if segment_path.exists():
        return segment_path

    with _SEGMENT_BUILD_LOCK:
        if cache_key in _SEGMENT_BUILDS_IN_PROGRESS:
            deadline = time.time() + 10.0
            while time.time() < deadline:
                if segment_path.exists():
                    return segment_path
                time.sleep(0.05)
            return segment_path if segment_path.exists() else None

        _SEGMENT_BUILDS_IN_PROGRESS.add(cache_key)

    try:
        return _build_seek_segment(filepath, segment_path, segment_start_time)
    finally:
        with _SEGMENT_BUILD_LOCK:
            _SEGMENT_BUILDS_IN_PROGRESS.discard(cache_key)


def prewarm_seek_segments(filepath: Path, seek_time: float) -> None:
    current_bucket = int(max(0, seek_time) // SEEK_CACHE_BUCKET_SECONDS)

    def worker() -> None:
        for bucket in (current_bucket + 1, current_bucket - 1):
            if bucket < 0:
                continue

            bucket_seek_time = float(bucket * SEEK_CACHE_BUCKET_SECONDS)
            cache_key = get_segment_cache_key(filepath, bucket_seek_time)
            segment_path = SEGMENT_CACHE_DIR / cache_key
            if segment_path.exists():
                continue

            with _SEGMENT_BUILD_LOCK:
                if cache_key in _SEGMENT_BUILDS_IN_PROGRESS:
                    continue
                _SEGMENT_BUILDS_IN_PROGRESS.add(cache_key)

            try:
                _build_seek_segment(filepath, segment_path, bucket_seek_time)
            finally:
                with _SEGMENT_BUILD_LOCK:
                    _SEGMENT_BUILDS_IN_PROGRESS.discard(cache_key)

    threading.Thread(target=worker, daemon=True).start()


def ffmpeg_cmd_full_transcode(filepath: Path, probe: dict, seek_time: Optional[float] = None, audio_stream_index: int = 0, subtitle_stream_index: Optional[int] = None, subtitle_file: Optional[Path] = None) -> list[str]:
    subtitle_filter = build_external_subtitle_filter(subtitle_file) or build_subtitle_filter(filepath, subtitle_stream_index)
    force_software = subtitle_filter is not None
    cmd = ffmpeg_base_input_args(filepath, seek_time, audio_stream_index, accurate_seek=subtitle_filter is not None)
    video_stream = get_first_stream(probe, "video")
    audio_streams = get_audio_streams(probe)
    selected_audio_stream = audio_streams[audio_stream_index] if 0 <= audio_stream_index < len(audio_streams) else get_first_stream(probe, "audio")

    cmd.extend([
        *build_video_encoder_args(probe, video_stream, selected_audio_stream, force_software=force_software),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "128k",
    ])

    cmd.extend(["-vf", build_video_vf_chain(subtitle_filter)])

    cmd.extend(ffmpeg_output_mp4_pipe_args())
    return cmd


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
    desar = "scale=trunc(iw*sar/2)*2:ih,setsar=1"
    if width is None and height is None:
        return desar
    return f"{desar},scale={width or -1}:{height or -1}:force_original_aspect_ratio=decrease"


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
 # Helpers: process streaming
 # -----------------------------------------------------------------------------


def start_ffmpeg_process(cmd: list[str]) -> subprocess.Popen:
    print("FFMPEG CMD:")
    print(" ".join(cmd))
    try:
        return subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
    except OSError as e:
        if e.errno == errno.EMFILE:
            raise RuntimeError("Transcode server is temporarily out of file descriptors") from e
        raise


class HlsJob:
    def __init__(self, job_id: str, out_dir: Path, process: subprocess.Popen, probe: dict, file_start_time: int):
        self.job_id = job_id
        self.out_dir = out_dir
        self.process = process
        self.probe = probe
        self.file_start_time = file_start_time
        self.started_at = time.time()
        self.last_accessed_at = self.started_at


def cleanup_path_tree(path: Path) -> None:
    if not path.exists():
        return
    for child in sorted(path.glob("**/*"), reverse=True):
        try:
            if child.is_file() or child.is_symlink():
                child.unlink()
            elif child.is_dir():
                child.rmdir()
        except Exception:
            pass
    try:
        path.rmdir()
    except Exception:
        pass


def cleanup_stale_caches() -> None:
    now = time.time()
    with _CACHE_CLEANUP_LOCK:
        for cache_dir, ttl in ((SEGMENT_CACHE_DIR, SEGMENT_CACHE_TTL_SECONDS), (STILL_CACHE_DIR, STILL_CACHE_TTL_SECONDS)):
            for item in cache_dir.glob("*"):
                try:
                    if not item.exists() or now - item.stat().st_mtime <= ttl:
                        continue
                    if item.is_file() or item.is_symlink():
                        item.unlink()
                    elif item.is_dir():
                        cleanup_path_tree(item)
                except Exception:
                    pass


def cleanup_hls_jobs(force: bool = False) -> None:
    now = time.time()
    stale_jobs: list[HlsJob] = []
    with _HLS_JOBS_LOCK:
        for job_id, job in list(_HLS_JOBS.items()):
            process_done = job.process.poll() is not None
            expired = (now - job.last_accessed_at) > HLS_JOB_TTL_SECONDS
            if force or process_done or expired:
                _HLS_JOBS.pop(job_id, None)
                stale_jobs.append(job)
    for job in stale_jobs:
        try:
            if job.process.poll() is None:
                job.process.kill()
        except Exception:
            pass
        cleanup_path_tree(job.out_dir)


def maintenance_tick() -> None:
    cleanup_hls_jobs()
    cleanup_stale_caches()


def _hls_bucket_start(t: float) -> int:
    if t < 0:
        return 0
    return int(t // HLS_START_BUCKET_SECONDS) * HLS_START_BUCKET_SECONDS


def _hls_job_id(filepath: Path, start_time: int) -> str:
    file_hash = hashlib.md5(str(filepath).encode()).hexdigest()[:12]
    return f"{file_hash}_{start_time}"


def _hls_out_dir(job_id: str) -> Path:
    return (HLS_CACHE_DIR / job_id).resolve()


def _start_hls_job_if_needed(filepath: Path, start_time: int, audio_stream_index: int = 0, subtitle_stream_index: Optional[int] = None, subtitle_file: Optional[Path] = None, quality: str = DEFAULT_HLS_QUALITY) -> HlsJob:
    maintenance_tick()
    quality = normalize_hls_quality(quality)
    subtitle_key = str(subtitle_file) if subtitle_file is not None else f"stream:{subtitle_stream_index}" if subtitle_stream_index is not None else "none"
    job_hash = hashlib.md5(f"{filepath}|{start_time}|{audio_stream_index}|{subtitle_key}|{quality}".encode()).hexdigest()[:12]
    job_id = f"{job_hash}_{start_time}"
    out_dir = _hls_out_dir(job_id)

    # Always persist params so the segment endpoint can auto-restart evicted jobs.
    _HLS_JOB_PARAMS[job_id] = {
        "filepath": filepath,
        "start_time": start_time,
        "audio_stream_index": audio_stream_index,
        "subtitle_stream_index": subtitle_stream_index,
        "subtitle_file": subtitle_file,
        "quality": quality,
    }

    with _HLS_JOBS_LOCK:
        existing = _HLS_JOBS.get(job_id)
        if existing is not None and existing.process.poll() is None:
            existing.last_accessed_at = time.time()
            return existing

        # Clean up any dead job record
        if existing is not None and existing.process.poll() is not None:
            _HLS_JOBS.pop(job_id, None)

        if out_dir.exists():
            cleanup_path_tree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        # Evict oldest job when at capacity, but protect recently-active jobs.
        if len(_HLS_JOBS) >= MAX_HLS_JOBS:
            try:
                now_t = time.time()
                inactive = [j for j in _HLS_JOBS.values() if now_t - j.last_accessed_at > ACTIVE_JOB_PROTECT_SECONDS]
                candidates = inactive if inactive else list(_HLS_JOBS.values())
                oldest = min(candidates, key=lambda j: j.last_accessed_at)
                if oldest.job_id != job_id:
                    _HLS_JOBS.pop(oldest.job_id, None)
                    try:
                        if oldest.process.poll() is None:
                            oldest.process.kill()
                    except Exception:
                        pass
                    cleanup_path_tree(oldest.out_dir)
            except Exception:
                pass

        probe = run_ffprobe(filepath)
        cmd = ffmpeg_cmd_hls_transcode(filepath, probe, out_dir, start_time, audio_stream_index, subtitle_stream_index, subtitle_file, quality=quality)

        try:
            process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            cleanup_path_tree(out_dir)
            if exc.errno == errno.EMFILE:
                raise RuntimeError("Transcoder temporarily busy (too many open files). Please try again shortly.") from exc
            raise

        job = HlsJob(job_id=job_id, out_dir=out_dir, process=process, probe=probe, file_start_time=start_time)
        _HLS_JOBS[job_id] = job
        return job


def _wait_for_playlist(out_dir: Path, timeout_seconds: float = 15.0) -> Path:
    playlist_path = out_dir / "index.m3u8"
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if playlist_path.exists() and playlist_path.stat().st_size > 0:
            return playlist_path
        time.sleep(0.05)
    return playlist_path


def _segment_is_complete(seg_path: Path) -> bool:
    """A segment is complete once ffmpeg has written the next segment or
    updated the playlist to include this segment's filename."""
    if not seg_path.exists() or seg_path.stat().st_size == 0:
        return False
    # Check via ffmpeg's own playlist: segment listed there means fully written.
    playlist_path = seg_path.parent / "index.m3u8"
    if playlist_path.exists():
        try:
            with open(playlist_path, "r", encoding="utf-8", errors="replace") as f:
                if seg_path.name in f.read():
                    return True
        except Exception:
            pass
    # Fallback: next segment has real data → this one is complete.
    # ffmpeg creates/opens the next file before finishing the current one,
    # so existence alone is not enough — require at least one TS packet (188 B).
    name = seg_path.name  # seg_000007.ts
    try:
        num = int(name.replace("seg_", "").replace(".ts", ""))
        next_path = seg_path.parent / f"seg_{num + 1:06d}.ts"
        if next_path.exists() and next_path.stat().st_size >= 188:
            return True
    except (ValueError, OSError):
        pass
    return False


def _wait_for_segment(seg_path: Path, timeout_seconds: float = 8.0) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if _segment_is_complete(seg_path):
            return True
        time.sleep(0.1)
    return _segment_is_complete(seg_path)


def stream_process_stdout(process: subprocess.Popen) -> Iterator[bytes]:
    stderr_chunks: list[bytes] = []
    try:
        assert process.stdout is not None
        while True:
            chunk = process.stdout.read(CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
    finally:
        return_code = process.poll()
        if process.stderr:
            try:
                stderr_chunks.append(process.stderr.read() or b"")
            except Exception:
                pass

        if return_code not in (None, 0):
            stderr_output = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            if stderr_output:
                print("FFMPEG STDERR:")
                print(stderr_output)

        try:
            if process.stdout:
                process.stdout.close()
        except Exception:
            pass

        try:
            if process.stderr:
                process.stderr.close()
        except Exception:
            pass

        try:
            if process.poll() is None:
                process.kill()
        except Exception:
            pass


# -----------------------------------------------------------------------------
# Routes
# -----------------------------------------------------------------------------

@app.route("/health", methods=["GET", "OPTIONS"])
def health():
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    response = jsonify({
        "ok": True,
        "media_root": str(MEDIA_ROOT),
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
            subprocess.run(["open", "-R", str(filepath)], check=False)
            response = jsonify({"status": "revealed"})
        else:
            subprocess.run(["open", str(filepath)], check=False)
            response = jsonify({"status": "opened"})
        return apply_cors_headers(response)
    except Exception as e:
        abort(500, f"Failed to open file: {e}")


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
        probe = run_ffprobe(filepath)
        mode = get_effective_playback_mode(filepath, probe, audio_stream_index, subtitle_stream_index, subtitle_file)
        debug = build_delivery_debug(filepath, probe, mode, audio_stream_index, subtitle_stream_index, subtitle_file)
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


_SAFE_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def _sanitize_username(raw: Optional[str]) -> str:
    candidate = (raw or "user").strip()
    if not _SAFE_USERNAME_RE.match(candidate):
        raise ValueError("Invalid username")
    return candidate


def _format_still_filename(filepath: Path, seek_time: float) -> str:
    total_ms = int(round(max(0.0, seek_time) * 1000))
    total_seconds, ms = divmod(total_ms, 1000)
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    timecode = f"{hours:02d}h{minutes:02d}m{seconds:02d}s{ms:03d}"
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", filepath.stem).strip("_") or "still"
    return f"{stem}__{timecode}.jpg"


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
        username = _sanitize_username(request.args.get("username"))
    except ValueError:
        abort(400, "Invalid username")

    still_path = create_still_image(filepath, seek_time, None, None)
    if still_path is None or not still_path.exists():
        abort(415, "Failed to render still image")

    user_stills_dir = (USER_ROOT / username / "stills").resolve()
    if not str(user_stills_dir).startswith(str(USER_ROOT)):
        abort(403, "Invalid user path")
    user_stills_dir.mkdir(parents=True, exist_ok=True)

    target_path = user_stills_dir / _format_still_filename(filepath, seek_time)
    try:
        shutil.copyfile(still_path, target_path)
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
    # (the same shape that save-still returned in payload["path"]). We resolve
    # under BASE_DIR and verify the resulting path is inside a user's stills
    # directory before deleting.
    candidate = (BASE_DIR / relative_path).resolve()
    try:
        candidate.relative_to(USER_ROOT)
    except ValueError:
        abort(403, "Invalid still path")

    # Must live inside .../<username>/stills/
    parts = candidate.relative_to(USER_ROOT).parts
    if len(parts) < 3 or parts[1] != "stills":
        abort(403, "Invalid still path")

    try:
        _sanitize_username(parts[0])
    except ValueError:
        abort(403, "Invalid username")

    if not candidate.is_file():
        # Idempotent: already gone is OK.
        return apply_cors_headers(jsonify({"status": "ok", "missing": True}))

    try:
        candidate.unlink()
    except OSError:
        abort(500, "Failed to delete still image")

    return apply_cors_headers(jsonify({"status": "ok"}))


@app.route("/hls/<path:relative_path>", methods=["GET", "OPTIONS"])
def hls_playlist(relative_path: str):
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

    t = request.args.get("t")
    start_time = 0
    if t is not None:
        try:
            start_time = _hls_bucket_start(float(t))
        except ValueError:
            start_time = 0

    quality = normalize_hls_quality(request.args.get("q"))

    try:
        job = _start_hls_job_if_needed(filepath, start_time, audio_stream_index, subtitle_stream_index, subtitle_file, quality=quality)
    except RuntimeError as exc:
        return _cors_text_response(str(exc), "text/plain", status=503)
    job.last_accessed_at = time.time()

    body = _build_vod_playlist(job)
    resp = _cors_text_response(body, "application/vnd.apple.mpegurl")
    resp.headers["Cache-Control"] = "no-store, no-cache"
    resp.headers["Pragma"] = "no-cache"
    return resp


def _build_vod_playlist(job: "HlsJob") -> str:
    """Build a complete VOD playlist with #EXT-X-ENDLIST so HLS.js treats it
    as on-demand (not live), guaranteeing playback starts from position 0.
    Segments that ffmpeg hasn't produced yet return 503 and HLS.js retries.
    """
    seg_duration = HLS_SEGMENT_TIME_SECONDS
    job_id = job.job_id
    file_start_time = job.file_start_time

    total_duration: Optional[float] = None
    try:
        raw = (job.probe.get("format", {}) or {}).get("duration")
        if raw is not None:
            total_duration = float(raw)
    except (TypeError, ValueError):
        pass

    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:6",
        f"#EXT-X-TARGETDURATION:{seg_duration}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-INDEPENDENT-SEGMENTS",
    ]

    if total_duration is not None and total_duration > file_start_time:
        content_duration = total_duration - file_start_time
        total_segs = math.ceil(content_duration / seg_duration)
        for i in range(total_segs):
            if i < total_segs - 1:
                seg_dur = float(seg_duration)
            else:
                seg_dur = max(0.001, content_duration - i * seg_duration)
            lines.append(f"#EXTINF:{seg_dur:.6f},")
            lines.append(f"/hls-seg/{job_id}/seg_{i:06d}.ts")
        lines.append("#EXT-X-ENDLIST")
    else:
        # Duration unknown: fall back to EVENT stream (ffmpeg-generated playlist).
        lines.insert(4, "#EXT-X-PLAYLIST-TYPE:EVENT")
        playlist_path = job.out_dir / "index.m3u8"
        if playlist_path.exists():
            with open(playlist_path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if line.startswith("#") or not line:
                        continue
                    lines.append(f"#EXTINF:{float(seg_duration):.6f},")
                    lines.append(f"/hls-seg/{job_id}/{line}")

    return "\n".join(lines) + "\n"


@app.route("/hls-seg/<job_id>/<path:segment_name>", methods=["GET", "OPTIONS"])
def hls_segment(job_id: str, segment_name: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    seg_path = (_hls_out_dir(job_id) / segment_name).resolve()
    out_dir = _hls_out_dir(job_id)
    if not str(seg_path).startswith(str(out_dir)):
        abort(403, "Invalid segment path")

    with _HLS_JOBS_LOCK:
        job = _HLS_JOBS.get(job_id)
        if job is not None:
            job.last_accessed_at = time.time()

    if not _segment_is_complete(seg_path):
        if job is not None and job.process.poll() is None:
            # Job is running — wait for ffmpeg to finish this segment.
            if _wait_for_segment(seg_path):
                pass
            else:
                return _cors_text_response("Segment still encoding", "text/plain", status=503)
        else:
            # Job is gone or dead — try to restart it from stored params.
            params = _HLS_JOB_PARAMS.get(job_id)
            if params:
                try:
                    _start_hls_job_if_needed(**params)
                except Exception:
                    pass
            return _cors_text_response("Job restarted, retry shortly", "text/plain", status=503)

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
    except OSError as exc:
        if exc.errno == errno.EMFILE:
            abort(503, "Server busy")
        raise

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

    # Parse seek time from URL parameter
    seek_time = None
    if 't' in request.args:
        try:
            seek_time = float(request.args['t'])
            print("SEEK TIME:", seek_time)
        except ValueError:
            pass  # Invalid seek time, ignore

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

    maintenance_tick()

    print("PLAYBACK MODE:", mode)
    print("FILE:", filepath)

    # -------------------------------------------------------------------------
    # Direct play - use range requests for instant seeking
    # -------------------------------------------------------------------------
    if mode == "direct":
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

    # -------------------------------------------------------------------------
    # Transcoded modes
    # -------------------------------------------------------------------------
    if request.method == "HEAD":
        headers = {
            "Content-Type": "video/mp4",
            "Cache-Control": "no-store",
            **build_cors_headers(),
        }
        return ("", 200, headers)

    if mode == "transcode_audio":
        cmd = ffmpeg_cmd_audio_only(filepath, probe, seek_time, audio_stream_index, subtitle_stream_index, subtitle_file)
    else:
        cmd = ffmpeg_cmd_full_transcode(filepath, probe, seek_time, audio_stream_index, subtitle_stream_index, subtitle_file)

    try:
        process = start_ffmpeg_process(cmd)
    except RuntimeError as e:
        abort(503, str(e))

    headers = {
        "Content-Type": "video/mp4",
        "Cache-Control": "no-store",
        **build_cors_headers(),
    }

    return Response(
        stream_process_stdout(process),
        status=200,
        headers=headers,
        direct_passthrough=True,
    )


# -----------------------------------------------------------------------------
# User Settings
# -----------------------------------------------------------------------------

VALID_SETTINGS_KEYS = {
    "media_progress",
    "media_watchlist",
    "general_settings",
    "keymap",
    "capturedStills",
    "aspect_ratio",
    "nerdflix:hls-quality",
}

_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_\- ]{1,64}$")


def _user_dir(username: str) -> Path:
    if not _USERNAME_RE.match(username):
        abort(400, "Invalid username")
    p = (USER_ROOT / username).resolve()
    if not str(p).startswith(str(USER_ROOT)):
        abort(400, "Invalid username")
    return p


def _settings_file(username: str, key: str) -> Path:
    if key not in VALID_SETTINGS_KEYS:
        abort(400, f"Invalid settings key: {key}")
    safe_filename = key.replace(":", "_") + ".json"
    return _user_dir(username) / safe_filename


@app.route("/user", methods=["GET"])
def list_users():
    """List all available usernames."""
    users = []
    if USER_ROOT.is_dir():
        for entry in sorted(USER_ROOT.iterdir()):
            if entry.is_dir() and _USERNAME_RE.match(entry.name):
                users.append(entry.name)
    return jsonify({"users": users})


@app.route("/user", methods=["POST"])
def create_user():
    """Create a new user directory."""
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    if not username or not _USERNAME_RE.match(username):
        abort(400, "Invalid username (letters, numbers, spaces, hyphens, underscores; max 64 chars)")
    user_dir = _user_dir(username)
    if user_dir.is_dir():
        abort(409, "User already exists")
    user_dir.mkdir(parents=True, exist_ok=True)
    create_avatar(f"{user_dir}/avatar.svg", username)
    return jsonify({"ok": True, "username": username}), 201


@app.route("/user/<username>/settings", methods=["GET"])
def get_all_settings(username: str):
    """Get all settings for a user."""
    user_dir = _user_dir(username)
    if not user_dir.is_dir():
        abort(404, "User not found")
    result = {}
    for key in VALID_SETTINGS_KEYS:
        safe_filename = key.replace(":", "_") + ".json"
        fpath = user_dir / safe_filename
        if fpath.is_file():
            try:
                result[key] = json.loads(fpath.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
    return jsonify(result)


@app.route("/user/<username>/settings/<key>", methods=["GET"])
def get_setting(username: str, key: str):
    """Get a single settings key for a user."""
    fpath = _settings_file(username, key)
    if not fpath.is_file():
        return jsonify(None)
    try:
        data = json.loads(fpath.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        data = None
    return jsonify(data)


@app.route("/user/<username>/settings/<key>", methods=["PUT", "POST", "OPTIONS"])
def put_setting(username: str, key: str):
    """Save a single settings key for a user. Null deletes the key."""
    if request.method == "OPTIONS":
        return ("", 204)
    fpath = _settings_file(username, key)
    data = request.get_json(force=True, silent=True)
    if data is None:
        if fpath.is_file():
            fpath.unlink()
    else:
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return jsonify({"ok": True})


@app.route("/user/<username>/import", methods=["POST"])
def import_user_data(username: str):
    """Import a full export blob (old format) into a user's settings."""
    user_dir = _user_dir(username)
    user_dir.mkdir(parents=True, exist_ok=True)
    payload = request.get_json(force=True, silent=True) or {}
    data = payload.get("data") or payload
    imported = 0
    for key in VALID_SETTINGS_KEYS:
        if key in data:
            safe_filename = key.replace(":", "_") + ".json"
            fpath = user_dir / safe_filename
            fpath.write_text(json.dumps(data[key], ensure_ascii=False, indent=1), encoding="utf-8")
            imported += 1
    return jsonify({"ok": True, "imported": imported})


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------

if __name__ == "__main__":
    # Stop any existing running server on port 9090
    os.system("lsof -ti:9090 | xargs kill -9 || true")

    print("BASE_DIR:", BASE_DIR)
    print("MEDIA_ROOT:", MEDIA_ROOT)
    maintenance_tick()
    app.run(host="0.0.0.0", port=9090, threaded=True)
