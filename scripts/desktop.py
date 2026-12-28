"""The desktop of the computer Nerdflix runs on: opening and showing files, the folder dialog."""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

MAC, WINDOWS = sys.platform == 'darwin', sys.platform == 'win32'
AVAILABLE = MAC or WINDOWS or bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))
FOLDER_DIALOG = MAC or WINDOWS  # elsewhere the settings page has its own folder browser
PROMPT = 'Add a media source to Nerdflix'


def open_file(path: Path):
    """In the program for this kind of file; folders in the Finder, the Explorer or the file manager."""
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(['open' if MAC else 'xdg-open', str(path)])


def reveal(paths: List):
    """In the Finder, the Explorer or the file manager."""
    if MAC:
        subprocess.run(['open', '-R', *map(str, paths)])
    elif WINDOWS:
        for path in paths:
            subprocess.Popen(f'explorer /select,"{path}"')
    else:
        for folder in {str(Path(path).parent) for path in paths}:
            subprocess.Popen(['xdg-open', folder])


def notify(title: str, message: str):
    """Linux: a notification that stays until it is closed"""
    if shutil.which('notify-send'):
        subprocess.run(['notify-send', '--urgency=critical', title, message])


def choose_folder() -> Optional[str]:
    """In front of everything; None when cancelled. RuntimeError if it could not be shown."""
    if MAC:  # by osascript itself, which needs no permission to control another app
        command = ['osascript', '-e', 'activate', '-e', f'POSIX path of (choose folder with prompt "{PROMPT}")']
    else:  # a process of its own: Tk wants the main thread
        command = [sys.executable, '-c', 'import tkinter.filedialog as d; w = d.Tk(); w.withdraw(); w.attributes("-topmost", True); '
                                         f'print(d.askdirectory(parent=w, title="{PROMPT}"))']
    result = subprocess.run(command, capture_output=True, text=True, timeout=600)
    if result.returncode and '(-128)' not in result.stderr:  # -128: cancelled
        raise RuntimeError(result.stderr.strip() or 'folder dialog failed')
    path = result.stdout.strip()
    return str(Path(path)) if path else None
