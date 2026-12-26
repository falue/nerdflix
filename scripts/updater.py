"""
App version and the update from GitHub (settings page, "Update").

The version is the commit count of the checkout ("v340") and its date. The update
fetches the public repository over HTTPS (no account needed), fast-forwards to it,
keeps local edits (config.yaml), installs the Python requirements when they changed
and restarts all services. A copy without git (downloaded ZIP) becomes a checkout.
"""

import subprocess
import sys
from pathlib import Path

REPO = 'https://github.com/falue/nerdflix.git'
BRANCH = 'main'
ROOT = Path(__file__).resolve().parent.parent


def _git(*args) -> str:
    """Output of a git command in the app folder; raises RuntimeError with git's message."""
    result = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result.stdout.strip()


def version():
    """{'number': 340, 'date': '2026-12-05', 'commit': 'bbbd6e8'}; None without a checkout."""
    if not (ROOT / '.git').exists():
        return None
    commit, date = _git('log', '-1', '--format=%h %cs').split()
    return {'number': int(_git('rev-list', '--count', 'HEAD')), 'date': date, 'commit': commit}


def update():
    """Brings the app to GitHub's latest version. Returns (updated, new commit subjects);
    raises RuntimeError when it cannot (offline, local commits, conflicting edits)."""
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


def restart():
    """Stops and starts all services, detached so it outlives this process."""
    subprocess.Popen(['/bin/bash', '-c', 'sleep 1; ./stop.command; ./start.command --no-browser'], cwd=ROOT,
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
