#!/usr/bin/env python3
"""
Downloads switched off for the calling thread (the library build's quick local
pass): every request through `requests` (also tmdbv3api's) fails as if offline,
so the build uses what is cached. Other threads are not affected.
"""

import threading
from contextlib import contextmanager

import requests

_local = threading.local()
_send = requests.Session.send


def _send_unless_offline(session, request, **kwargs):
    if getattr(_local, 'offline', False):
        raise requests.ConnectionError('no downloads in the local library build')
    return _send(session, request, **kwargs)


requests.Session.send = _send_unless_offline


def active() -> bool:
    return getattr(_local, 'offline', False)


@contextmanager
def no_downloads():
    _local.offline = True
    try:
        yield
    finally:
        _local.offline = False
