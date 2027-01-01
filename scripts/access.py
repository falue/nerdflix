"""Who may use Nerdflix over the network: its own pages, and some things only on the computer it runs on.
The functions take the WSGI environ of a request."""

import ipaddress
import socket
from urllib.parse import urlsplit

import psutil

from scripts import desktop

LOCAL_DOMAINS = ('.local', '.lan', '.internal', '.home.arpa')  # no website can have a name in these
WRONG_HOST = "Open Nerdflix with the computer's IP address or its name ending in .local"
ONLY_HERE = 'Only on the computer Nerdflix runs on'


def _host(address: str) -> str:
    """Of "name:port" or an Origin; '' without one."""
    try:
        return urlsplit(address if '://' in address else f'//{address}').hostname or ''
    except ValueError:
        return ''


def _is_ip(host: str) -> bool:
    try:
        return bool(ipaddress.ip_address(host))
    except ValueError:
        return False


def own_host(environ) -> bool:
    """False for a website whose name points to this computer (DNS rebinding)."""
    host = _host(environ.get('HTTP_HOST', ''))
    return bool(host) and ('.' not in host or _is_ip(host) or host.endswith(LOCAL_DOMAINS) or host == socket.gethostname().lower())


def own_page(environ) -> bool:
    """False for a request another website makes in the browser. Sec-Fetch-Site is only
    sent to localhost/https; Origin also over LAN http."""
    origin = environ.get('HTTP_ORIGIN')
    return (own_host(environ) and environ.get('HTTP_SEC_FETCH_SITE') != 'cross-site'
            and (not origin or _host(origin) == _host(environ['HTTP_HOST'])))


def browser_here(environ) -> bool:
    """The browser is on the computer running Nerdflix (Caddy forwards its address in X-Forwarded-For)."""
    client = environ['REMOTE_ADDR']
    if client in ('127.0.0.1', '::1'):
        client = environ.get('HTTP_X_FORWARDED_FOR', client).split(',')[0].strip()
    return any(client.split('%')[0] == a.address.split('%')[0]
               for addresses in psutil.net_if_addrs().values() for a in addresses)


def may_manage(environ) -> bool:
    """Choose folders and change what is in them: on a server without a screen from every device."""
    return not desktop.AVAILABLE or browser_here(environ)
