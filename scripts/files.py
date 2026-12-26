"""Files that several threads and processes read and write at the same time."""

import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

if sys.platform == 'win32':
    import msvcrt
else:
    import fcntl


def _patiently(action, seconds=2.0):
    """Windows refuses a file while another thread reads or replaces it: tries again."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if sys.platform != 'win32' or time.monotonic() > deadline:
                raise
            time.sleep(0.005)


def read_text(path: Path) -> str:
    return _patiently(lambda: path.read_text(encoding='utf-8'))


def write_text(path: Path, text: str):
    """In one step, so a concurrent read never sees a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{os.getpid()}-{threading.get_ident()}.tmp')
    tmp.write_text(text, encoding='utf-8')
    _patiently(lambda: tmp.replace(path))


@contextmanager
def lock(path: Path):
    """One at a time, also across processes."""
    with open(path, 'w') as f:
        if sys.platform == 'win32':
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.02)
        else:
            fcntl.flock(f, fcntl.LOCK_EX)
        yield
