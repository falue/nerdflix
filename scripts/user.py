#!/usr/bin/env python3
"""
User management
Single home for everything that touches the `user/` directory: username
validation, per-user directories, avatars, per-user settings files, saved
stills, and the global role settings.

This module is deliberately Flask-free — it raises plain exceptions and the
API layer (`scripts/media_api.py`) translates them into HTTP responses.
"""

import fcntl
import hashlib
import json
import re
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

# Repo root is the parent of scripts/, so relative roots from config.yaml
# resolve the same way no matter which cwd a process was started from.
REPO_ROOT = Path(__file__).resolve().parent.parent


def _resolve_user_root() -> Path:
    configured = './user'
    try:
        with open(REPO_ROOT / 'config.yaml', 'r', encoding='utf-8') as f:
            config = yaml.safe_load(f) or {}
        configured = (config.get('server') or {}).get('user_root') or configured
    except Exception:
        pass
    root = Path(configured)
    if not root.is_absolute():
        root = REPO_ROOT / root
    return root.resolve()


USER_ROOT = _resolve_user_root()
USER_ROOT.mkdir(parents=True, exist_ok=True)

# Union of the two regexes that used to live in the transcode server: the
# user CRUD routes allowed spaces but not dots, while the stills routes
# allowed dots but not spaces — so a user named "John Doe" could not save a
# still. Dots are additionally guarded against traversal below.
USERNAME_RE = re.compile(r"^[\w .-]{1,64}$")  # \w: letters of any language

VALID_SETTINGS_KEYS = {
    "media_progress",
    "media_watchlist",
    "general_settings",
    "keymap",
    "capturedStills",
    "aspect_ratio",
    "audio_track",
    "audio_offset",
    "picture_salvage",
    "audio_language",
    "nerdflix:hls-quality",
}


class UserError(Exception):
    """Base class for user-management failures."""


class InvalidUsername(UserError):
    pass


class UserExists(UserError):
    pass


class UserNotFound(UserError):
    pass


class InvalidSettingsKey(UserError):
    pass


class InvalidStillPath(UserError):
    pass


# -----------------------------------------------------------------------------
# Avatars
# -----------------------------------------------------------------------------

def bake(seed, size=200):
    digest = hashlib.sha256(seed.encode("utf-8")).digest()

    # Color derived from seed
    r = 80 + digest[0] % 176
    g = 80 + digest[1] % 176
    b = 80 + digest[2] % 176
    color = f"rgb({r},{g},{b})"

    cells = []

    # 5x5 mirrored grid:
    # generate only left 3 columns, mirror the first 2
    bit = 0

    for y in range(5):
        row = []

        for x in range(3):
            byte = digest[3 + bit // 8]
            enabled = (byte >> (bit % 8)) & 1
            row.append(enabled)
            bit += 1

        row = row + row[-2::-1]

        for x, enabled in enumerate(row):
            if enabled:
                cells.append(
                    f'<rect x="{x * 20}" y="{y * 20}" '
                    f'width="20" height="20" fill="{color}"/>'
                )

    return f"""<svg xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 100 100"
        width="{size}" height="{size}">
        {''.join(cells)}
    </svg>"""


def create_avatar(target, name):
    svg = bake(name)
    with open(target, "w", encoding="utf-8") as f:
        f.write(svg)


# -----------------------------------------------------------------------------
# Usernames and directories
# -----------------------------------------------------------------------------

def sanitize_username(raw: Optional[str]) -> str:
    """Validate a username and return it, or raise InvalidUsername.

    Dots are allowed (some existing usernames use them) but "." and ".."
    style names are rejected outright so they can never walk out of
    USER_ROOT.
    """
    candidate = (raw or "").strip()
    if not candidate or not USERNAME_RE.match(candidate):
        raise InvalidUsername(
            "Invalid username (letters, numbers, spaces, dots, hyphens, underscores; max 64 chars)"
        )
    if ".." in candidate or candidate.strip(".") == "":
        raise InvalidUsername("Invalid username")
    return candidate


def user_dir(username: str) -> Path:
    """Resolve a user's directory, guaranteeing it stays inside USER_ROOT."""
    path = (USER_ROOT / sanitize_username(username)).resolve()
    if path.parent != USER_ROOT:
        raise InvalidUsername("Invalid username")
    return path


def list_users() -> List[str]:
    users = []
    if USER_ROOT.is_dir():
        for entry in sorted(USER_ROOT.iterdir()):
            if not entry.is_dir():
                continue
            try:
                sanitize_username(entry.name)
            except InvalidUsername:
                continue
            users.append(entry.name)
    return users


def first_user() -> Optional[str]:
    """The user created first (their avatar is written once, then)."""
    def created(name):
        avatar = user_dir(name) / "avatar.svg"
        return avatar.stat().st_mtime if avatar.exists() else 0
    return min(list_users(), key=created, default=None)


def create_user(username: str) -> str:
    """Create a user directory and its git adddddd. Returns the clean username."""
    clean = sanitize_username(username)
    directory = user_dir(clean)
    if directory.is_dir():
        raise UserExists("User already exists")
    directory.mkdir(parents=True, exist_ok=True)
    create_avatar(str(directory / "avatar.svg"), clean)
    return clean


# -----------------------------------------------------------------------------
# Per-user settings
# -----------------------------------------------------------------------------

def _settings_filename(key: str) -> str:
    if key not in VALID_SETTINGS_KEYS:
        raise InvalidSettingsKey(f"Invalid settings key: {key}")
    return key.replace(":", "_") + ".json"


def settings_file(username: str, key: str) -> Path:
    return user_dir(username) / _settings_filename(key)


def read_all_settings(username: str) -> Dict[str, Any]:
    directory = user_dir(username)
    if not directory.is_dir():
        raise UserNotFound("User not found")
    result = {}
    for key in VALID_SETTINGS_KEYS:
        path = directory / _settings_filename(key)
        if path.is_file():
            try:
                result[key] = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass
    return result


def read_setting(username: str, key: str) -> Any:
    path = settings_file(username, key)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


@contextmanager
def _settings_lock():
    """One writer at a time, also across processes (media API and main.py)."""
    with open(USER_ROOT / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def write_setting(username: str, key: str, data: Any) -> None:
    """Persist a settings key. `None` deletes it."""
    path = settings_file(username, key)
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Replace in one step, so a concurrent read never sees a half-written file
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def write_setting_entries(username: str, key: str, entries: Dict[str, Any]) -> None:
    """Set `entries` of a dict settings key, keeping the others. `None` deletes one."""
    with _settings_lock():
        data = read_setting(username, key)
        if not isinstance(data, dict):
            data = {}
        data.update(entries)
        write_setting(username, key, {entry: value for entry, value in data.items() if value is not None})


def import_settings(username: str, data: Dict[str, Any]) -> int:
    """Import a full export blob (old format). Returns the number of keys written."""
    directory = user_dir(username)
    directory.mkdir(parents=True, exist_ok=True)
    imported = 0
    for key in VALID_SETTINGS_KEYS:
        if key in data:
            (directory / _settings_filename(key)).write_text(
                json.dumps(data[key], ensure_ascii=False, indent=1), encoding="utf-8"
            )
            imported += 1
    return imported


# -----------------------------------------------------------------------------
# Saved stills
# -----------------------------------------------------------------------------

def stills_dir(username: str) -> Path:
    return user_dir(username) / "stills"


def still_filename(video_path: Path, seek_time: float) -> str:
    total_ms = int(round(max(0.0, seek_time) * 1000))
    total_seconds, ms = divmod(total_ms, 1000)
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    timecode = f"{hours:02d}h{minutes:02d}m{seconds:02d}s{ms:03d}"
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(video_path).stem).strip("_") or "still"
    return f"{stem}__{timecode}.jpg"


def save_still(source: Path, username: str, video_path: Path, seek_time: float) -> Path:
    """Copy a rendered still into the user's stills directory."""
    directory = stills_dir(username)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / still_filename(video_path, seek_time)
    shutil.copyfile(source, target)
    return target


def delete_still(relative_path: str) -> bool:
    """Delete a saved still given a repo-relative "user/<name>/stills/<file>"
    path. Returns False when the file was already gone (idempotent)."""
    candidate = (REPO_ROOT / relative_path).resolve()
    try:
        parts = candidate.relative_to(USER_ROOT).parts
    except ValueError:
        raise InvalidStillPath("Invalid still path")
    if len(parts) < 3 or parts[1] != "stills":
        raise InvalidStillPath("Invalid still path")
    sanitize_username(parts[0])
    if not candidate.is_file():
        return False
    candidate.unlink()
    return True


# -----------------------------------------------------------------------------
# Role settings (global — shared by all users)
# -----------------------------------------------------------------------------

def role_settings_path() -> Path:
    return USER_ROOT / "role_settings.json"


def read_role_settings() -> Dict[str, Any]:
    path = role_settings_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def write_role_settings(settings: Dict[str, Any]) -> None:
    path = role_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
