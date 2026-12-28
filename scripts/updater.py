"""
App version and the update to the latest release on GitHub (settings page, menu bar app, tray icon).

The version is the commit count of the checkout ("v340") and its date; releases are
tagged with it. The update fetches the release over HTTPS (no account needed),
fast-forwards to it, keeps local edits (config.yaml) and installs the Python
requirements when they changed. A copy without git (downloaded ZIP) becomes a checkout
of the main branch: its version is unknown, and a release could be older.

The downloaded Nerdflix has no git: its version is in version.json, and the update
gets the files changed since then one by one. The menu bar app itself, Python, FFmpeg
and Caddy only change with a newer download.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import quote

import requests

NAME = 'falue/nerdflix'
REPO = f'https://github.com/{NAME}.git'
API = f'https://api.github.com/repos/{NAME}'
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
        raise RuntimeError('GitHub is not reachable') from e
    if response.status_code in (403, 429):  # the API: 60 requests an hour for one internet connection
        raise RuntimeError('GitHub is busy, try again in an hour')
    if not response.ok:
        raise RuntimeError(f'GitHub answers with error {response.status_code}')
    return response


def check():
    """Asks GitHub for the latest release and sets `newer`. RuntimeError when offline."""
    global newer
    # Redirects to .../releases/tag/v553; unlike the API without a limit of requests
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
            _update_app(f'v{number}')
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


def _update_app(release, not_in_app=('app/', 'homepage/', '.github/')):
    """Without git: downloads the changed files, all of them before the first is replaced."""
    installed = version()
    diff = _get(f"{API}/compare/{installed['commit']}...{release}").json()
    commits, files = diff['commits'], diff['files']
    if len(commits) < diff['total_commits'] or len(files) >= 300:  # GitHub lists no more
        raise RuntimeError('this version is too old, download the new Nerdflix')
    newest = commits[-1]
    files = [f for f in files if not f['filename'].startswith(not_in_app)]
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        new = {}
        for i, file in enumerate(f for f in files if f['status'] != 'removed'):
            new[file['filename']] = Path(tmp, str(i))
            new[file['filename']].write_bytes(
                _get(f"https://raw.githubusercontent.com/{NAME}/{newest['sha']}/{quote(file['filename'])}").content)
        if 'requirements.txt' in new:  # service.py puts this folder before the app's own packages
            pip = subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '--upgrade', '--target', 'packages',
                                  '-r', new['requirements.txt']], cwd=ROOT)
            if pip.returncode:  # Windows: also when a package of an earlier update is in use
                raise RuntimeError('new Python packages could not be installed, download the new Nerdflix')
        for name, path in new.items():
            target = ROOT / name
            target.parent.mkdir(parents=True, exist_ok=True)
            path.chmod(target.stat().st_mode if target.exists() else 0o755 if name.endswith(('.command', '.sh')) else 0o644)
            os.replace(path, target)
    for file in files:
        gone = file['filename'] if file['status'] == 'removed' else file.get('previous_filename')
        if gone and gone not in new:
            (ROOT / gone).unlink(missing_ok=True)
    VERSION_FILE.write_text(json.dumps({'number': installed['number'] + len(commits), 'commit': newest['sha'],
                                        'date': newest['commit']['committer']['date'][:10]}))
