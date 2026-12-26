"""
App version and the update from GitHub (settings page, "Update").

The version is the commit count of the checkout ("v340") and its date. The update
fetches the public repository over HTTPS (no account needed), fast-forwards to it,
keeps local edits (config.yaml), installs the Python requirements when they changed
and restarts all services. A copy without git (downloaded ZIP) becomes a checkout.

The downloaded Nerdflix.app has no git: its version is in version.json, and the update
gets the files changed since then one by one. The menu bar app itself, Python, FFmpeg
and Caddy only change with a newer Nerdflix.dmg.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

import requests

REPO = 'https://github.com/falue/nerdflix.git'
BRANCH = 'main'
ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / 'version.json'  # only in the downloaded app (app/dmg.sh)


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


def update():
    """Brings the app to GitHub's latest version. Returns (updated, new commit subjects);
    raises RuntimeError when it cannot (offline, local commits, conflicting edits)."""
    if VERSION_FILE.exists():
        return _update_app()
    checkout = (ROOT / '.git').exists()
    if not checkout:
        _git('init', '-q', '-b', BRANCH)
    try:
        _git('fetch', '-q', REPO, BRANCH)
    except RuntimeError as e:
        raise RuntimeError(f'GitHub not reachable: {e}') from e
    if not checkout:
        # Take GitHub's files, but keep config.yaml as it is
        subjects, requirements, app = [], True, True
        _git('reset', '-q', 'FETCH_HEAD')
        _git('checkout', '--', '.', ':!config.yaml')
    elif not _git('rev-list', 'HEAD..FETCH_HEAD'):
        return False, []  # nothing on GitHub that is not here
    else:
        subjects = _git('log', '--format=%s', 'HEAD..FETCH_HEAD').splitlines()
        requirements = _git('diff', '--name-only', 'HEAD', 'FETCH_HEAD', '--', 'requirements.txt')
        app = _git('diff', '--name-only', 'HEAD', 'FETCH_HEAD', '--', 'app')
        _git('merge', '-q', '--ff-only', '--autostash', 'FETCH_HEAD')
    if requirements:
        pip = [sys.executable, '-m', 'pip', 'install', '-q', '-r', 'requirements.txt']
        if subprocess.run([*pip, '--break-system-packages'], cwd=ROOT).returncode:
            subprocess.run(pip, cwd=ROOT, check=True)
    if app:
        subprocess.run(['app/install.sh'], cwd=ROOT)  # the menu bar app; a running one goes on until it is quit
    return True, subjects


def _update_app(not_in_app=('app/', 'homepage/')):
    """update() without git: downloads the changed files, all of them before the first is replaced."""
    def get(url):
        try:
            response = requests.get(url, timeout=30)
            response.raise_for_status()
        except requests.RequestException as e:
            raise RuntimeError(f'GitHub not reachable: {e}') from e
        return response

    installed = version()
    repo = REPO.removeprefix('https://github.com/').removesuffix('.git')
    diff = get(f"https://api.github.com/repos/{repo}/compare/{installed['commit']}...{BRANCH}").json()
    commits, files = diff['commits'], diff['files']
    if not commits:
        return False, []
    if len(commits) < diff['total_commits'] or len(files) >= 300:  # GitHub lists no more
        raise RuntimeError('this version is too old, download the new Nerdflix.dmg')
    newest = commits[-1]
    files = [f for f in files if not f['filename'].startswith(not_in_app)]
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        new = {}
        for i, file in enumerate(f for f in files if f['status'] != 'removed'):
            new[file['filename']] = Path(tmp, str(i))
            new[file['filename']].write_bytes(
                get(f"https://raw.githubusercontent.com/{repo}/{newest['sha']}/{quote(file['filename'])}").content)
        if 'requirements.txt' in new:  # nerdflix.sh puts this folder before the app's own packages
            subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '--upgrade', '--target', 'packages',
                            '-r', new['requirements.txt']], cwd=ROOT, check=True)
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
    return True, [c['commit']['message'].splitlines()[0] for c in reversed(commits)]


def restart():
    """Stops and starts all services, detached so it outlives this process."""
    subprocess.Popen(['/bin/bash', '-c', 'sleep 1; ./stop.command; ./start.command --no-browser'], cwd=ROOT,
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
