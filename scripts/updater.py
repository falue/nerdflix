"""
App version and the update to the latest release on GitHub (settings page, menu bar app, tray icon).

The version is the commit count of the checkout ("v340") and its date; releases are
tagged with it. The update fetches the release over HTTPS (no account needed),
fast-forwards to it, keeps local edits (config.yaml) and installs the Python
requirements when they changed. A copy without git (downloaded ZIP) becomes a checkout
of the main branch: its version is unknown, and a release could be older.

The downloaded Nerdflix has no git: its version is in version.json, and the update
replaces the files that differ between the two versions. The menu bar app itself, Python, FFmpeg
and Caddy only change with a newer download.
"""

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

import requests

NAME = 'falue/nerdflix'
REPO = f'https://github.com/{NAME}.git'
BRANCH = 'main'
ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / 'version.json'  # only in the downloaded app (app/build.sh)

newer = None  # number of the latest release if it is newer than this version, as of the last check()
_updating = threading.Lock()


def _git(*args) -> str:
    """Output of a git command in the app folder; raises RuntimeError with git's message."""
    result = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def version():
    """{'number': 340, 'date': '2026-12-05', 'commit': 'bbbd6e8'}; None without a checkout."""
    if VERSION_FILE.exists():
        return json.loads(VERSION_FILE.read_text())
    if not (ROOT / '.git').exists():
        return None
    commit, date = _git('log', '-1', '--format=%h %cs').split()
    return {'number': int(_git('rev-list', '--count', 'HEAD')), 'date': date, 'commit': commit}


def _get(url, **options):
    try:
        response = requests.get(url, timeout=30, **options)
    except requests.RequestException as e:
        raise RuntimeError('the computer Nerdflix runs on cannot reach github.com. Is it online?') from e
    if response.status_code == 429:
        raise RuntimeError('github.com refuses for now (error 429), it got too many requests from your internet connection')
    if not response.ok:
        raise RuntimeError(f'github.com answers with error {response.status_code} ({response.reason}) for {url}')
    return response


def check():
    """Asks GitHub for the latest release and sets `newer`. RuntimeError when offline."""
    global newer
    # Redirects to .../releases/tag/v553. The API would allow only 60 requests an hour
    latest = _get(f'https://github.com/{NAME}/releases/latest', allow_redirects=False).headers['Location']
    number = int(latest.rpartition('/v')[2])
    installed = version()
    newer = number if not installed or number > installed['number'] else None
    return newer


def watch(interval=3600):
    """Keeps `newer` up to date, for the menu bar app and the tray icon."""
    while True:
        try:
            check()
        except (RuntimeError, ValueError):
            pass  # offline: next time
        time.sleep(interval)


def update() -> bool:
    """Brings the app to the latest release; False when there is no newer one. Raises
    RuntimeError when it cannot (offline, local commits, conflicting edits)."""
    with _updating:
        number = check()
        if not number:
            return False
        if VERSION_FILE.exists():
            _update_app(number)
        else:
            _update_checkout(f'refs/tags/v{number}')
        return True


def _update_checkout(release):
    checkout = (ROOT / '.git').exists()
    if not checkout:
        _git('init', '-q', '-b', BRANCH)
    try:
        _git('fetch', '-q', REPO, release if checkout else BRANCH)
    except RuntimeError as e:
        raise RuntimeError(f'GitHub not reachable: {e}') from e
    if not checkout:
        # Take GitHub's files, but keep config.yaml as it is
        requirements, app = True, True
        _git('reset', '-q', 'FETCH_HEAD')
        _git('checkout', '--', '.', ':!config.yaml')
    else:
        requirements = _git('diff', '--name-only', 'HEAD', 'FETCH_HEAD', '--', 'requirements.txt')
        app = _git('diff', '--name-only', 'HEAD', 'FETCH_HEAD', '--', 'app')
        _git('merge', '-q', '--ff-only', '--autostash', 'FETCH_HEAD')
    if requirements:
        pip = [sys.executable, '-m', 'pip', 'install', '-q', '-r', 'requirements.txt']
        if subprocess.run([*pip, '--break-system-packages'], cwd=ROOT).returncode:
            subprocess.run(pip, cwd=ROOT, check=True)
    if app:
        subprocess.run(['app/install.sh'], cwd=ROOT)  # the menu bar app; a running one goes on until it is quit


def _archive(ref):
    """A version as GitHub packs it: ({path: content}, {'commit', 'date'})"""
    packed = io.BytesIO(_get(f'https://github.com/{NAME}/archive/{ref}.tar.gz').content)
    with tarfile.open(fileobj=packed) as tar:
        members = tar.getmembers()  # all in one folder, the first
        files = {m.name.partition('/')[2]: tar.extractfile(m).read() for m in members if m.isfile()}
        date = time.strftime('%Y-%m-%d', time.gmtime(members[0].mtime))
        return files, {'commit': tar.pax_headers['comment'], 'date': date}


def _update_app(number, not_in_app=('app/', 'homepage/', '.github/')):
    """Without git: both versions are downloaded before the first file is replaced."""
    old, _ = _archive(version()['commit'])
    new, about = _archive(f'refs/tags/v{number}')
    changed = {name: content for name, content in new.items()
               if old.get(name) != content and not name.startswith(not_in_app)}
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        if 'requirements.txt' in changed:  # service.py puts this folder before the app's own packages
            requirements = Path(tmp, 'requirements.txt')
            requirements.write_bytes(changed['requirements.txt'])
            pip = subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '--upgrade', '--target', 'packages',
                                  '-r', requirements], cwd=ROOT)
            if pip.returncode:  # Windows: also when a package of an earlier update is in use
                raise RuntimeError('new Python packages could not be installed, download the new Nerdflix')
        for name, content in changed.items():
            path, target = Path(tmp, 'file'), ROOT / name
            path.write_bytes(content)
            target.parent.mkdir(parents=True, exist_ok=True)
            path.chmod(target.stat().st_mode if target.exists() else 0o755 if name.endswith(('.command', '.sh')) else 0o644)
            os.replace(path, target)
    for name in old.keys() - new.keys():
        if not name.startswith(not_in_app):
            (ROOT / name).unlink(missing_ok=True)
    VERSION_FILE.write_text(json.dumps({'number': number, **about}))
