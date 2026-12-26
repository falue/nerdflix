#!/usr/bin/env python3
"""
Starts and stops Nerdflix on macOS, Windows and Linux: Caddy (port 6373), main.py (6374)
and media_api.py (6375), in the background, each with its log in logs/.

    python scripts/service.py start [--no-browser]
    python scripts/service.py stop [--tray]     (--tray: also the tray icon of Windows, scripts/tray.py)
    python scripts/service.py restart
    python scripts/service.py open              (the browser, after starting if needed)
"""

import os
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import psutil
import requests

import desktop

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / 'logs'
ADDRESS = 'http://localhost:6373'
WINDOWS = sys.platform == 'win32'
PYTHON = str(Path(sys.executable).with_name('python.exe')) if WINDOWS else sys.executable  # not the tray's pythonw.exe
# Outlives the terminal or program that started it. Windows: a console without a window, which
# FFmpeg inherits (else each of its runs would open one)
DETACHED = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {'start_new_session': True}


def environment() -> dict:
    """For everything started here: the downloaded Nerdflix has its own programs in bin/ and
    Python packages of an update in packages/."""
    path = os.pathsep.join([str(ROOT / 'bin'), os.environ.get('PATH', ''), '/opt/homebrew/bin'])
    return {**os.environ, 'PATH': path, 'PYTHONPATH': str(ROOT / 'packages'), 'PYTHONUTF8': '1'}  # UTF-8 files on Windows


def _run_detached(command: list, log=subprocess.DEVNULL) -> subprocess.Popen:
    return subprocess.Popen(command, cwd=ROOT, env=environment(), stdin=subprocess.DEVNULL,
                            stdout=log, stderr=subprocess.STDOUT, **DETACHED)


def _processes(tray=False) -> list:
    """The running processes of this folder's Nerdflix, also a start that is not done yet;
    other copies are left alone."""
    services = {ROOT / 'main.py', ROOT / 'scripts/media_api.py', ROOT / 'Caddyfile', *([ROOT / 'scripts/tray.py'] if tray else [])}
    launcher = ROOT / 'scripts/service.py'
    names = {file.name for file in services | {launcher}}
    found = []
    for process in psutil.process_iter():
        try:
            if process.pid == os.getpid() or not process.name().lower().startswith(('python', 'caddy', 'ffmpeg')):
                continue
            if not os.path.samefile(process.cwd(), ROOT):
                continue
            arguments = process.cmdline()
            # The exact files: a main.py of another project may run from this folder too
            files = {(ROOT / arg).resolve() for arg in arguments if Path(arg).name in names}
            if (files & services or any('transcode_hls' in arg for arg in arguments)
                    or launcher in files and process.pid != os.getppid()):  # python.exe of a venv is our own parent
                found.append(process)
        except (psutil.Error, OSError):  # just ended, or another user's
            pass
    return found


def stop(keep: int = 0, tray=False):
    """keep: a process id to spare (main.py stopping the others)"""
    for end in (psutil.Process.terminate, psutil.Process.kill):  # kill: a paused FFmpeg, or started meanwhile
        processes = [p for p in _processes(tray) if p.pid != keep]
        for process in processes:
            try:
                end(process)
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(processes, timeout=2)


def answers(port: int) -> bool:
    try:
        socket.create_connection(('127.0.0.1', port), timeout=1).close()
        return True
    except OSError:
        return False


def is_nerdflix() -> bool:
    """Whether it is Nerdflix that answers at ADDRESS, not another program"""
    try:
        return 'ready' in requests.get(f'{ADDRESS}/api/build-status', timeout=5).json()
    except (requests.RequestException, ValueError, TypeError):
        return False


def fail(message: str):
    if sys.platform == 'linux' and not sys.stderr.isatty():  # from the menu or at login: nobody sees stderr
        desktop.notify('Nerdflix did not start', message)
    sys.exit(message)


def start(max_cache_gb=3, max_wait=60):
    """Restarts what runs already. Exits with a message ("❌ ...") when it cannot."""
    path = environment()['PATH']
    if missing := [program for program in ('caddy', 'ffmpeg', 'ffprobe') if not shutil.which(program, path=path)]:
        fail(f'❌ Not installed: {", ".join(missing)}. See INSTALL.md.')
    stop()
    # Guard against a runaway TMDB cache (kept across restarts for offline use)
    size = sum(os.path.getsize(os.path.join(folder, name)) for folder, _, names in os.walk(ROOT / 'cache') for name in names)
    if size > max_cache_gb << 30:
        fail(f'❌ The folder "cache" is larger than {max_cache_gb} GB. Look into it, or delete cache/tmdb.')
    services = {6373: ('caddy', [shutil.which('caddy', path=path), 'run', '--config', 'Caddyfile']),
                6374: ('server', [PYTHON, 'main.py', 'server', '--no-caddy']),
                6375: ('media_api', [PYTHON, 'scripts/media_api.py'])}
    if taken := [str(port) for port in services if answers(port)]:
        fail(f'❌ Another program uses port {", ".join(taken)}.')
    LOGS.mkdir(exist_ok=True)
    started = {}
    for port, (name, command) in services.items():
        with open(LOGS / f'{name}.out', 'wb') as log:
            started[port] = _run_detached(command, log)
    deadline = time.monotonic() + max_wait
    while waiting := [port for port in services if not answers(port)]:
        ended = next((port for port in waiting if started[port].poll() is not None), None)
        if ended or time.monotonic() > deadline:
            name = services[ended or waiting[0]][0]
            log = (LOGS / f'{name}.out').read_text(encoding='utf-8', errors='replace')
            stop()
            fail(f'❌ {name} did not start:\n{log[-1500:]}')
        time.sleep(0.2)
    print(f'Nerdflix is running: {ADDRESS}')


def show():
    if desktop.AVAILABLE:  # not on a server without a screen
        webbrowser.open(ADDRESS)


def restart():
    """From a page: detached, so that it outlives main.py."""
    _run_detached([PYTHON, __file__, 'restart'])


if __name__ == '__main__':
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    if sys.stdout:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    if command == 'start':
        start()
        if '--no-browser' not in sys.argv:
            show()
    elif command == 'open':
        if not is_nerdflix():
            start()
        show()
    elif command == 'restart':
        time.sleep(1)  # the page gets its answer first
        start()
    elif command == 'stop':
        stop(tray='--tray' in sys.argv)
        print('Nerdflix is stopped')
    else:
        sys.exit(__doc__)
