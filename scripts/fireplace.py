"""
The fireplace of the screensaver: half an hour in four parts. Nerdflix comes with half of the
first part only, which burns until the whole ones are here: they are fetched in the background
when the fireplace is used.
"""

import os
import threading
from pathlib import Path

import requests

FOLDER = Path(__file__).resolve().parent.parent / 'static' / 'video'
START = 'fireplace-start.webm'
SOURCE = 'https://fluescher.ch/nerdflix/fireplace/'
PARTS = {'fireplace-1.webm': 37020962, 'fireplace-2.webm': 50694023,  # bytes
         'fireplace-3.webm': 50782736, 'fireplace-4.webm': 55675638}
_downloading = threading.Lock()


def videos() -> list:
    """What to play now, in a ring"""
    missing = [name for name in PARTS if not (FOLDER / name).exists()]
    if not missing:
        return list(PARTS)
    threading.Thread(target=_download, args=(missing,), daemon=True).start()
    return [START]


def _download(names: list):
    if not _downloading.acquire(blocking=False):
        return
    try:
        for name in names:
            unfinished = FOLDER / f'{name}.part'
            with requests.get(SOURCE + name, stream=True, timeout=30) as response, open(unfinished, 'wb') as file:
                response.raise_for_status()
                for chunk in response.iter_content(1 << 20):
                    file.write(chunk)
            if unfinished.stat().st_size != PARTS[name]:
                raise OSError(f'{name} is not complete')
            os.replace(unfinished, FOLDER / name)
    except (requests.RequestException, OSError) as e:  # offline: tried again when it burns the next time
        print(f'Fireplace not downloaded: {e}', flush=True)
    finally:
        _downloading.release()
