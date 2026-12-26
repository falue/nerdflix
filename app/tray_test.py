"""Tries the tray icon that runs on this Windows and the functions behind its menu (test.sh)."""

import subprocess
import sys
import time
from pathlib import Path

import psutil

FOLDER = Path(sys.argv[1])
sys.path.insert(0, str(FOLDER / 'scripts'))
import service  # noqa: E402
import tray  # noqa: E402

PYTHONW = str(FOLDER / 'python' / 'pythonw.exe')


def trays():
    return [p for p in service._processes(tray=True) if any('tray.py' in arg for arg in p.cmdline())]


assert len(trays()) == 1, trays()
subprocess.run([PYTHONW, 'scripts/tray.py'], cwd=FOLDER, timeout=60)  # a second one only opens the browser
assert len(trays()) == 1, trays()
service.stop(tray=True)
assert not trays() and not service.answers(6373)

mine = tray.Tray(at_login=True)
mine.alert = lambda title, text: sys.exit(f'{title}: {text}')
for expected in (True, False):
    mine.toggle_login()
    assert mine.starts_at_login() == expected
mine.start()
for _ in range(60):
    mine.poll()
    if mine.state == tray.ON:
        break
    time.sleep(1)
assert mine.state == tray.ON, mine.state
mine.update_library()
mine.stop()
assert mine.state == tray.OFF and not service.answers(6373)

# The real one again, from start to Quit
process = psutil.Popen([PYTHONW, 'scripts/tray.py', '--login'], cwd=FOLDER)
for _ in range(60):
    if service.answers(6374):
        break
    time.sleep(1)
assert service.answers(6374)
service.stop(tray=True)
print('✅ tray icon')
