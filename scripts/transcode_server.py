#!/usr/bin/env python3
import io
import json
import subprocess
import os
import hashlib
import threading
import time
import uuid
from pathlib import Path
from typing import Iterator, Optional

from flask import Flask, Response, abort, request, jsonify, send_file

app = Flask(__name__)

# -----------------------------------------------------------------------------
# Config
# -----------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent
MEDIA_ROOT = (BASE_DIR / "media").resolve()

FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"

DEFAULT_VIDEO_CODEC = "libx264"
DEFAULT_AUDIO_CODEC = "aac"
DEFAULT_PRESET = "ultrafast"
USE_VIDEOTOOLBOX = os.environ.get("NERDFLIX_USE_VIDEOTOOLBOX", "1").strip().lower() not in {"0", "false", "no", "off"}
VIDEOTOOLBOX_VIDEO_CODEC = "h264_videotoolbox"

CHUNK_SIZE = 16 * 1024  # Even smaller chunks for instant response
SEEK_CACHE_BUCKET_SECONDS = 30
SEEK_CACHE_SEGMENT_SECONDS = 45

ALLOWED_VIDEO_EXTENSIONS = {
    ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".mp4", ".m4v", ".ts", ".mpeg", ".mpg"
}

BROWSER_FRIENDLY_VIDEO_CODECS = {"h264", "avc1"}
BROWSER_FRIENDLY_AUDIO_CODECS = {"aac", "mp4a", "mp4a.40.2"}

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
HLS_START_BUCKET_SECONDS = 30

_HLS_JOBS_LOCK = threading.Lock()
_HLS_JOBS: dict[str, "HlsJob"] = {}
_SEGMENT_BUILD_LOCK = threading.Lock()
_SEGMENT_BUILDS_IN_PROGRESS: set[str] = set()

# -----------------------------------------------------------------------------
# Helpers: general
# -----------------------------------------------------------------------------

def safe_media_path(relative_path: str) -> Path:
    candidate = (MEDIA_ROOT / relative_path).resolve()
    if not str(candidate).startswith(str(MEDIA_ROOT)):
        raise ValueError("Path escapes MEDIA_ROOT")
    return candidate


def is_allowed_video_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in ALLOWED_VIDEO_EXTENSIONS


def build_cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Headers": "Range, Content-Type",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
    }


def apply_cors_headers(response):
    for k, v in build_cors_headers().items():
        response.headers[k] = v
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


# -----------------------------------------------------------------------------
# Helpers: ffmpeg command builders
# -----------------------------------------------------------------------------

def ffmpeg_base_input_args(filepath: Path, seek_time: Optional[float] = None) -> list[str]:
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "warning",
    ]

    if seek_time is not None:
        cmd.extend(["-ss", str(seek_time)])

    cmd.extend([
        "-fflags", "+genpts",
        "-i", str(filepath),
        "-map", "0:v:0?",
        "-map", "0:a:0?",
        "-sn",
        "-dn",
    ])

    return cmd


def ffmpeg_output_mp4_pipe_args() -> list[str]:
    return [
        "-f", "mp4",
        "-movflags", MP4_MOVFLAGS,
        "pipe:1",
    ]


def get_active_video_codec(for_seek_cache: bool = False) -> str:
    if USE_VIDEOTOOLBOX and not for_seek_cache:
        return VIDEOTOOLBOX_VIDEO_CODEC
    return DEFAULT_VIDEO_CODEC


def get_active_video_encoder_args(for_seek_cache: bool = False) -> list[str]:
    codec = get_active_video_codec(for_seek_cache=for_seek_cache)

    if codec == VIDEOTOOLBOX_VIDEO_CODEC:
        args = [
            "-c:v", codec,
            "-realtime", "true",
            "-pix_fmt", "yuv420p",
            "-b:v", "2200k" if not for_seek_cache else "1600k",
            "-maxrate", "2600k" if not for_seek_cache else "1900k",
            "-bufsize", "3200k" if not for_seek_cache else "2200k",
            "-g", "48",
            "-keyint_min", "48",
        ]
        if for_seek_cache:
            args.extend(["-allow_sw", "1"])
        return args

    return [
        "-c:v", DEFAULT_VIDEO_CODEC,
        "-preset", DEFAULT_PRESET,
        "-tune", "fastdecode",
        "-pix_fmt", "yuv420p",
        "-g", "48",
        "-keyint_min", "48",
        "-sc_threshold", "0",
        "-b:v", "1800k" if not for_seek_cache else "1500k",
        "-maxrate", "2200k" if not for_seek_cache else "1800k",
        "-bufsize", "3000k" if not for_seek_cache else "2200k",
    ]


def ffmpeg_cmd_audio_only(filepath: Path, seek_time: Optional[float] = None) -> list[str]:
    cmd = ffmpeg_base_input_args(filepath, seek_time)

    cmd.extend([
        *get_active_video_encoder_args(),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "128k",
        *ffmpeg_output_mp4_pipe_args(),
    ])
    return cmd


def get_segment_cache_key(filepath: Path, seek_time: float) -> str:
    file_hash = hashlib.md5(str(filepath).encode()).hexdigest()[:8]
    segment_bucket = int(max(0, seek_time) // SEEK_CACHE_BUCKET_SECONDS)
    return f"{file_hash}_{segment_bucket}.mp4"


def get_segment_bucket_start(seek_time: float) -> float:
    return float(int(max(0, seek_time) // SEEK_CACHE_BUCKET_SECONDS) * SEEK_CACHE_BUCKET_SECONDS)


def _build_seek_segment(filepath: Path, segment_path: Path, segment_start_time: float) -> Optional[Path]:
    temp_segment_path = segment_path.with_suffix(segment_path.suffix + f".{uuid.uuid4().hex}.tmp")
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "warning",
        "-ss", str(segment_start_time),
        "-i", str(filepath),
        "-t", str(SEEK_CACHE_SEGMENT_SECONDS),
        *get_active_video_encoder_args(for_seek_cache=True),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "96k",
        "-movflags", "+faststart",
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


def ffmpeg_cmd_full_transcode(filepath: Path, seek_time: Optional[float] = None) -> list[str]:
    cmd = ffmpeg_base_input_args(filepath, seek_time)

    cmd.extend([
        *get_active_video_encoder_args(),
        "-c:a", DEFAULT_AUDIO_CODEC,
        "-ac", "2",
        "-b:a", "128k",
        *ffmpeg_output_mp4_pipe_args(),
    ])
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


def build_still_filter(width: Optional[int], height: Optional[int]) -> Optional[str]:
    if width is None and height is None:
        return None
    return f"scale={width or -1}:{height or -1}:force_original_aspect_ratio=decrease"


def create_still_image(filepath: Path, seek_time: float, width: Optional[int], height: Optional[int]) -> Optional[Path]:
    cache_key = get_still_cache_key(filepath, seek_time, width, height)
    still_path = STILL_CACHE_DIR / cache_key
    if still_path.exists() and still_path.stat().st_size > 0:
        return still_path

    temp_still_path = still_path.with_suffix(still_path.suffix + f".{uuid.uuid4().hex}.tmp")
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel", "warning",
        "-ss", str(max(0.0, seek_time)),
        "-i", str(filepath),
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
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )


class HlsJob:
    def __init__(self, job_id: str, out_dir: Path, process: subprocess.Popen):
        self.job_id = job_id
        self.out_dir = out_dir
        self.process = process
        self.started_at = time.time()


def _hls_bucket_start(t: float) -> int:
    if t < 0:
        return 0
    return int(t // HLS_START_BUCKET_SECONDS) * HLS_START_BUCKET_SECONDS


def _hls_job_id(filepath: Path, start_time: int) -> str:
    file_hash = hashlib.md5(str(filepath).encode()).hexdigest()[:12]
    return f"{file_hash}_{start_time}"


def _hls_out_dir(job_id: str) -> Path:
    return (HLS_CACHE_DIR / job_id).resolve()


def _start_hls_job_if_needed(filepath: Path, start_time: int) -> HlsJob:
    job_id = _hls_job_id(filepath, start_time)
    out_dir = _hls_out_dir(job_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    with _HLS_JOBS_LOCK:
        existing = _HLS_JOBS.get(job_id)
        if existing is not None and existing.process.poll() is None:
            return existing

        # Clean up any dead job record
        if existing is not None and existing.process.poll() is not None:
            _HLS_JOBS.pop(job_id, None)

        playlist_path = out_dir / "index.m3u8"
        segment_pattern = str(out_dir / "seg_%06d.ts")

        cmd = [
            FFMPEG_BIN,
            "-hide_banner",
            "-loglevel", "warning",
            "-ss", str(start_time),
            "-i", str(filepath),
            "-map", "0:v:0?",
            "-map", "0:a:0?",
            "-sn",
            "-dn",
            "-c:v", DEFAULT_VIDEO_CODEC,
            "-preset", "ultrafast",
            "-tune", "fastdecode",
            "-pix_fmt", "yuv420p",
            "-c:a", DEFAULT_AUDIO_CODEC,
            "-ac", "2",
            "-f", "hls",
            "-hls_time", str(HLS_SEGMENT_TIME_SECONDS),
            "-hls_list_size", "0",
            "-hls_allow_cache", "1",
            "-hls_flags", "independent_segments+append_list+program_date_time",
            "-hls_segment_filename", segment_pattern,
            str(playlist_path),
        ]

        # Unique stderr file to help debugging without spamming stdout.
        stderr_path = out_dir / f"ffmpeg_{uuid.uuid4().hex}.stderr.log"
        stderr_f = open(stderr_path, "wb")
        process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=stderr_f)
        stderr_f.close()

        job = HlsJob(job_id=job_id, out_dir=out_dir, process=process)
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


def stream_process_stdout(process: subprocess.Popen) -> Iterator[bytes]:
    try:
        assert process.stdout is not None
        while True:
            chunk = process.stdout.read(CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
    finally:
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
        probe = run_ffprobe(filepath)
        mode = decide_playback_mode(filepath, probe)
    except Exception as e:
        abort(415, f"Media probe failed: {e}")

    response = jsonify({
        "path": str(filepath),
        "mode": mode,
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

    t = request.args.get("t")
    start_time = 0
    if t is not None:
        try:
            start_time = _hls_bucket_start(float(t))
        except ValueError:
            start_time = 0

    job = _start_hls_job_if_needed(filepath, start_time)
    playlist_path = _wait_for_playlist(job.out_dir)

    if not playlist_path.exists() or playlist_path.stat().st_size == 0:
        return _cors_text_response("#EXTM3U\n#EXT-X-VERSION:3\n", "application/vnd.apple.mpegurl", status=503)

    # Rewrite segment URIs to go through our server route.
    job_id = job.job_id
    lines: list[str] = []
    with open(playlist_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("#") or not line:
                lines.append(line)
            else:
                # segment file name
                seg = line
                lines.append(f"/hls-seg/{job_id}/{seg}")

    body = "\n".join(lines) + "\n"
    return _cors_text_response(body, "application/vnd.apple.mpegurl")


@app.route("/hls-seg/<job_id>/<path:segment_name>", methods=["GET", "OPTIONS"])
def hls_segment(job_id: str, segment_name: str):
    if request.method == "OPTIONS":
        return ("", 204, build_cors_headers())

    seg_path = (_hls_out_dir(job_id) / segment_name).resolve()
    out_dir = _hls_out_dir(job_id)
    if not str(seg_path).startswith(str(out_dir)):
        abort(403, "Invalid segment path")

    if not seg_path.exists():
        abort(404, "Segment not found")

    resp = send_file(seg_path, mimetype="video/MP2T", conditional=True)
    resp.headers["Cache-Control"] = "no-store"
    return apply_cors_headers(resp)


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
        probe = run_ffprobe(filepath)
        mode = decide_playback_mode(filepath, probe)
    except Exception as e:
        abort(415, f"Invalid or unsupported media file: {e}")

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
        cmd = ffmpeg_cmd_audio_only(filepath, seek_time)
    else:
        cmd = ffmpeg_cmd_full_transcode(filepath, seek_time)

    process = start_ffmpeg_process(cmd)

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
# Main
# -----------------------------------------------------------------------------

if __name__ == "__main__":
    # Stop any existing running server on port 9090
    os.system("lsof -ti:9090 | xargs kill -9 || true")

    print("BASE_DIR:", BASE_DIR)
    print("MEDIA_ROOT:", MEDIA_ROOT)
    app.run(host="0.0.0.0", port=9090, threaded=True)
