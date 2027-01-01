"""
Nerdflix in the notification area of Windows: starts and stops the server and shows its state,
as the menu bar app on the Mac (app/main.m). Started from the Start menu, or at login with --login.
"""

import ctypes
import subprocess
import sys
import threading
import time
import webbrowser
import winreg

import pystray
import requests
from PIL import Image

import service

OFF, STARTING, READING, ON, STOPPING, UPDATING = 'Nerdflix is off', 'Starting…', 'Reading the library…', 'Nerdflix is running', 'Stopping…', 'Updating…'


class Tray:
    POLL_SECONDS = 3
    LOGIN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
    LOGIN_COMMAND = f'"{sys.executable}" "{service.ROOT / "scripts" / "tray.py"}" --login'

    def __init__(self, at_login: bool):
        self.state = OFF
        self.newer = None  # number of a newer release
        self.open_when_ready = not at_login
        self.busy = threading.Lock()  # while service.py runs or an update is made
        item, line = pystray.MenuItem, pystray.Menu.SEPARATOR
        self.icon = pystray.Icon('Nerdflix', Image.open(service.ROOT / 'icon.ico'), 'Nerdflix', pystray.Menu(
            item(lambda _: self.state, None, enabled=False),
            line,
            item('Open Nerdflix', self.open, default=True),
            item('Update Library', self.update_library, enabled=lambda _: self.state == ON),
            item(lambda _: f'Update to v{self.newer}', self.update_nerdflix, visible=lambda _: bool(self.newer),
                 enabled=lambda _: self.state == ON),
            line,
            item(lambda _: 'Start' if self.state in (OFF, STARTING) else 'Stop', self.start_or_stop,
                 enabled=lambda _: self.state not in (STARTING, STOPPING, UPDATING)),
            item('Start at Login', self.toggle_login, checked=lambda _: self.starts_at_login()),
            line,
            item('Quit', self.quit)))

    def run(self):
        def setup(icon):
            icon.visible = True
            threading.Thread(target=self.watch, daemon=True).start()
        self.icon.run(setup)

    def set_state(self, state: str, newer=None):
        if (state, newer) != (self.state, self.newer):
            self.state, self.newer = state, newer
            self.icon.title = state
            self.icon.update_menu()

    # ----- Server ----------------------------------------------------------
    def watch(self):
        """Also notices when Nerdflix was started or stopped elsewhere."""
        self.poll()
        if self.state == OFF:
            self.start()
        while True:
            time.sleep(self.POLL_SECONDS)
            self.poll()

    def poll(self):
        if not self.busy.acquire(blocking=False):
            return
        try:
            answer = requests.get(f'{service.ADDRESS}/api/build-status', timeout=5).json()
            self.set_state(ON if answer['ready'] else READING, answer['newer'])
        except (requests.RequestException, ValueError, KeyError):
            self.set_state(OFF)
        finally:
            self.busy.release()
        if self.state != OFF and self.open_when_ready:
            self.open()

    def run_service(self, state: str, *command):
        with self.busy:
            self.set_state(state)
            result = subprocess.run([service.PYTHON, 'scripts/service.py', *command], cwd=service.ROOT, env=service.environment(),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding='utf-8',
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.set_state(READING if state == STARTING and not result.returncode else OFF)
        if result.returncode:
            self.open_when_ready = False
            self.alert('Nerdflix did not start' if state == STARTING else 'Nerdflix did not stop', result.stderr.strip())

    def start(self):
        self.run_service(STARTING, 'start', '--no-browser')

    def stop(self):
        self.open_when_ready = False
        self.run_service(STOPPING, 'stop')

    # ----- Menu: what takes long runs in a thread --------------------------
    def open(self):
        """In every state: the page itself shows when the library is still being read."""
        self.open_when_ready = self.state in (OFF, STARTING, STOPPING)
        if not self.open_when_ready:
            webbrowser.open(service.ADDRESS)
        elif self.state != STARTING:  # while stopping: waits for self.busy
            threading.Thread(target=self.start, daemon=True).start()

    def update_library(self):
        try:
            requests.post(f'{service.ADDRESS}/api/library/update', timeout=5).raise_for_status()
        except requests.RequestException:
            self.alert('The library could not be updated', 'Nerdflix does not answer. Stop and start it once.')

    def update_nerdflix(self):
        def update():
            with self.busy:
                self.set_state(UPDATING)
                try:
                    error = requests.post(f'{service.ADDRESS}/api/update', timeout=600).json().get('error')  # then it restarts
                except requests.RequestException as e:
                    error = str(e)
            self.poll()
            if error:
                self.alert('Nerdflix could not be updated', error)
        threading.Thread(target=update, daemon=True).start()

    def start_or_stop(self):
        threading.Thread(target=self.start if self.state == OFF else self.stop, daemon=True).start()

    def starts_at_login(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.LOGIN_KEY) as key:
                return winreg.QueryValueEx(key, 'Nerdflix')[0] == self.LOGIN_COMMAND
        except FileNotFoundError:
            return False

    def toggle_login(self):
        on = self.starts_at_login()
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.LOGIN_KEY) as key:
            if on:
                winreg.DeleteValue(key, 'Nerdflix')
            else:
                winreg.SetValueEx(key, 'Nerdflix', 0, winreg.REG_SZ, self.LOGIN_COMMAND)

    def quit(self):
        def stop():
            self.stop()
            self.icon.stop()
        threading.Thread(target=stop).start()

    @staticmethod
    def alert(title: str, text: str):
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x10000)  # error sign, in front


if __name__ == '__main__':
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    mutex = kernel.CreateMutexW(None, False, 'Nerdflix tray')
    if ctypes.get_last_error() == 183:  # it runs already: opened a second time
        subprocess.run([service.PYTHON, 'scripts/service.py', 'open'], cwd=service.ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        Tray('--login' in sys.argv).run()
