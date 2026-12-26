#!/usr/bin/env python3
"""
Media Library Main Application — control server (port 5001)

Orchestrates the crawler/generator/watcher components and exposes the
control API (/api/reboot, /api/update, /api/shutdown, /api/roles, /api/similar) plus the
status WebSocket. Caddy (port 8080) reverse-proxies /api/* here.

The media API (probe/still/HLS/stream/users) is a separate process:
`scripts/media_api.py` on port 9090, which the browser calls directly.
"""

import contextlib
import itertools
import os
import re
import json
import logging
import sys
import tempfile
import argparse
import ipaddress
import signal
import socket
import subprocess
import threading
import time
from urllib.parse import urlparse
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote

# Set up logging
# logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Add scripts directory to path
sys.path.append(os.path.join(os.path.dirname(__file__), 'scripts'))

# WebSocket imports
import requests
from flask import Flask, Response, abort, jsonify, request, send_file
from flask_socketio import SocketIO, emit

# Import all components
from scripts.crawler import MediaCrawler
from scripts.metadata import MetadataManager
from scripts.generator import HTMLGenerator
from scripts.subtitles import SubtitleManager, SubtitleError, srt_to_vtt
from scripts.transcoder import TranscodeManager
from scripts.watcher import MediaWatcher, MediaManager
from scripts.takealong import TakeAlong, candidates, destination
from scripts import user
from scripts import sources
from scripts import preflight
from scripts import api_keys
from scripts import updater
from scripts import importer
from scripts.store import CUSTOM_POSTER, get_store

# Page URLs; everything else under /media/ is a file in a media source
PAGE_PATH = re.compile(r'(index|movies|series|settings)\.html|media/(movies|series)/[^/]+/(index\.html|s\d+e\d+\.html|x\d+\.html)?')

class MediaLibraryApp:
    """Main application class"""
    
    def __init__(self, config_path: str = "config.yaml"):
        self.config_path = config_path
        self.running = False
        
        # Load configuration
        import yaml
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        # Initialize Flask and SocketIO
        self.app = Flask(__name__)
        self.app.config['SECRET_KEY'] = 'media-library-secret-key'
        self.socketio = SocketIO(self.app, cors_allowed_origins="*")
        
        # Initialize components
        print("Initializing media library components...")
        
        self.crawler = MediaCrawler(config_path)
        self.crawler.set_status_callback(self.emit_status)  # Set status callback
        
        self.metadata_manager = MetadataManager(config_path)
        # NOTE: positional args are (config_path, site_root). Passing "." as
        # the first arg left self.config empty and self.config_path pointing at
        # a directory, which broke anything that reads from the YAML (e.g. the
        # `roles` section used by the details/cards role buckets).
        # site_root must match Caddy's document root so generated URLs resolve.
        site_root = (self.config.get('server') or {}).get('site_root') or '.'
        self.generator = HTMLGenerator(config_path, site_root)
        self.generator.status_callback = self.emit_status
        self.subtitle_manager = SubtitleManager(config_path)
        self.transcoder = TranscodeManager(config_path)
        
        # Initialize watcher and media manager
        self.media_manager = MediaManager(self.crawler, self.generator, self.transcoder)
        self.media_manager.set_status_callback(self.emit_status)  # Set status callback
        self.watcher = MediaWatcher(config_path)
        self.watcher.set_media_manager(self.media_manager)
        # Without the watcher (disabled in config.yaml) the library is updated here
        self.take_along = TakeAlong(lambda: (self.generator.library or {'items': {}})['items'], self.emit_status,
                                    lambda folder: self.watcher.running or self.media_manager.update_folders([folder]),
                                    self.config['video_formats'], self.generator.store.settings)
        
        # Setup signal handlers
        signal.signal(signal.SIGINT, self.signal_handler)
        signal.signal(signal.SIGTERM, self.signal_handler)
        
        # Setup routes and WebSocket (only once)
        self.setup_routes()
        self.setup_websocket_routes()
        
        print("Components initialized successfully!")
    
    def setup_routes(self):
        """Setup Flask routes"""
        
        @self.app.route('/api/reboot', methods=['POST'])
        def reboot_system():
            updater.restart()
            return jsonify({'status': 'success', 'message': 'System reboot initiated'})

        @self.app.route('/api/update', methods=['POST'])
        def update_app():
            """Updates from GitHub and restarts when there was something new."""
            try:
                updated, subjects = updater.update()
            except Exception as e:
                return jsonify({'error': str(e)}), 500
            if updated:
                updater.restart()
            return jsonify({'updated': updated, 'changes': subjects})

        @self.app.route('/api/shutdown', methods=['POST'])
        def shutdown_system():
            """Shutdown the system by stopping services"""
            try:
                import subprocess
                import threading
                import time
                import sys
                import os
                
                def shutdown_in_background():
                    try:
                        # Give time for the HTTP response to be sent
                        time.sleep(1)
                        print("🛑 Shutdown thread started, running stop.command --skip-flask...", file=sys.stderr)
                        
                        # Run stop.command with --skip-flask to avoid killing the calling process
                        # Don't capture output so it goes directly to stderr (which is logged)
                        result = subprocess.run(['./stop.command', '--skip-flask'], cwd='.')
                        print(f"🛑 stop.command completed. Return code: {result.returncode}", file=sys.stderr)
                        
                        # Kill this Flask process last
                        print("🛑 Exiting Flask process...", file=sys.stderr)
                        os._exit(0)
                        
                    except Exception as e:
                        print(f"❌ Shutdown thread error: {e}", file=sys.stderr)
                
                # Run in background thread (non-daemon to ensure it completes)
                thread = threading.Thread(target=shutdown_in_background, daemon=False)
                thread.start()
                print("🛑 Shutdown thread started", file=sys.stderr)
                
                return jsonify({
                    'status': 'success',
                    'message': 'System shutdown initiated'
                })
            except Exception as e:
                print(f"❌ Shutdown endpoint error: {e}", file=sys.stderr)
                return jsonify({
                    'status': 'error',
                    'message': f'Shutdown failed: {str(e)}'
                }), 500

        # Pages are rendered on request from the in-memory library; Caddy
        # forwards page URLs here and serves everything else as files.
        @self.app.route('/api/build-status')
        def build_status():
            """For the startup page: {ready: the library can be shown, message: what the build does}"""
            return jsonify({'ready': self.generator.library is not None, 'message': self.generator.build_message})

        @self.app.route('/api/library/update', methods=['POST'])
        def update_library():
            """"Update Library" of the menu bar app (app/main.m)"""
            threading.Thread(target=self.regenerate_all, daemon=True).start()
            return jsonify({'ok': True})

        @self.app.route('/search-index.json')
        def search_index():
            library = self.generator.library
            if library is None:
                abort(503)
            return Response(library['search_index'], mimetype='application/json')

        @self.app.route('/api/search-names')
        def search_names():
            """Cast and crew names for the on-screen keyboard, most prominent first"""
            library = self.generator.library
            if library is None:
                abort(503)
            return Response(library['search_names'], mimetype='application/json')

        # Files pages may load from a source: videos, subtitles, images (nothing else on that disk)
        media_suffixes = {*self.config['video_formats'], *self.config['subtitle_formats'], 'jpg', 'jpeg', 'png', 'webp'}

        @self.app.before_request
        def reject_cross_site():
            # Requests another website makes in the browser may not use the API.
            # Sec-Fetch-Site is only sent to localhost/https; Origin also over LAN http.
            origin = request.headers.get('Origin')
            if request.path.startswith('/api/') and (
                    request.headers.get('Sec-Fetch-Site') == 'cross-site'
                    or origin and urlparse(origin).hostname != urlparse('//' + request.host).hostname):
                abort(403)

        @self.app.route('/')
        @self.app.route('/<path:page>')
        def page(page='index.html'):
            if PAGE_PATH.fullmatch(page):
                html = self.generator.render_page('/' + page)
                if html is None:
                    abort(404)
                return Response(html, mimetype='text/html')
            # Any other /media/<source id>/... path is a media file in that source
            if page.startswith('media/'):
                try:
                    path = sources.resolve(page[len('media/'):])
                except ValueError:
                    abort(404)
                if path.suffix.lower().lstrip('.') in media_suffixes and path.is_file():
                    if path.suffix.lower() == '.srt':
                        return Response(srt_to_vtt(path.read_bytes()), mimetype='text/vtt')
                    return send_file(path, conditional=True)
            abort(404)

        @self.app.route('/api/sources', methods=['GET'])
        def get_sources():
            """The internal folders only once they exist."""
            return jsonify([
                {'id': src.id, 'name': src.name, 'path': str(src.path), 'kind': src.kind,
                 'available': sources.is_available(src), 'internal': sources.is_internal(src.id)}
                for src in sources.all_sources() if not sources.is_internal(src.id) or os.path.lexists(src.path)
            ])

        @self.app.route('/api/sources/internal', methods=['POST'])
        def create_internal_sources():
            sources.create_internal()
            self.watcher.refresh_sources()
            return get_sources()

        @self.app.route('/api/library-settings', methods=['GET'])
        def get_library_settings():
            return jsonify(self.generator.store.settings)

        @self.app.route('/api/library-settings', methods=['PUT'])
        def put_library_settings():
            """Change {kodi_compatible?, original_titles?, show_translations?, take_along_movies?,
            take_along_series?}. A library update follows, except when Kodi files are switched off."""
            changes = request.get_json(force=True)
            store = self.generator.store  # the builds' instance; get_store() reads the file
            store.save_settings(**changes)
            if changes.get('kodi_compatible') or changes.keys() - {'kodi_compatible'}:
                threading.Thread(target=self.regenerate_all, daemon=True).start()
            return get_library_settings()

        @self.app.route('/api/keys', methods=['GET'])
        def get_api_keys():
            """Current credentials for the settings page; the password only as set or not."""
            keys = {name: api_keys.get(name) for name in api_keys.FIELDS}
            keys['opensubtitles_password'] = bool(keys['opensubtitles_password'])
            return jsonify(keys)

        @self.app.route('/api/keys', methods=['PUT'])
        def put_api_keys():
            checks = {'tmdb_api_key': self.metadata_manager.check_key, 'mdblist_api_key': self.metadata_manager.check_mdblist_key}
            before = {name: api_keys.get(name) for name in checks}
            api_keys.save(request.get_json(force=True))
            changed = [check for name, check in checks.items() if api_keys.get(name) != before[name]]

            def update_library():
                if any(check()[0] for check in changed):
                    self.regenerate_all()
            if changed:
                threading.Thread(target=update_library, daemon=True).start()
            return get_api_keys()

        @self.app.route('/api/keys/check/<service>', methods=['POST'])
        def check_api_key(service):
            """Tries the service with the current credentials: {ok, message}."""
            checks = {'tmdb': self.metadata_manager.check_key, 'mdblist': self.metadata_manager.check_mdblist_key,
                       'opensubtitles': self.subtitle_manager.check_account}
            if service not in checks:
                abort(404)
            ok, message = checks[service]()
            return jsonify({'ok': ok, 'message': message})

        @self.app.route('/api/folders')
        def list_folders():
            """Folders for the settings' folder browser; without a path the starting
            points. `native_picker`: the macOS folder dialog can be used instead."""
            path = request.args.get('path', '')
            if not path:
                roots = [p for p in (Path('/Volumes'), Path('/media'), Path('/mnt'), Path.home()) if p.is_dir()]
                folders, parent = [{'name': str(p), 'path': str(p)} for p in roots], None
            else:
                folder = Path(path)
                try:
                    entries = sorted(p for p in folder.iterdir() if p.is_dir() and not p.name.startswith('.'))
                except OSError as e:
                    return jsonify({'error': str(e)}), 400
                folders = [{'name': p.name, 'path': str(p)} for p in entries]
                parent = str(folder.parent) if folder.parent != folder else ''  # '' = starting points
            return jsonify({'path': path, 'parent': parent, 'folders': folders,
                            'native_picker': self._browser_on_this_mac()})

        @self.app.route('/api/import')
        def import_sources():
            """What there is to import from on this computer: {kodi: found, jellyfin: address or null}"""
            return jsonify({'kodi': importer.kodi_database() is not None, 'jellyfin': importer.jellyfin_here()})

        @self.app.route('/api/import/<source>', methods=['POST'])
        def import_from(source):
            """One-time import for the user {username} from Kodi (its database as form field `file`, else the
            one on this computer) or Jellyfin ({address, name, password}); returns importer.take()'s numbers."""
            data = request.form
            if data.get('username') not in user.list_users():
                return jsonify({'error': 'No such user'}), 400
            try:
                if source == 'jellyfin':
                    records = importer.read_jellyfin(data.get('address', ''), data.get('name', ''), data.get('password', ''))
                elif 'file' in request.files:
                    with tempfile.TemporaryDirectory() as folder:
                        database = Path(folder) / 'kodi.db'
                        request.files['file'].save(database)
                        records = importer.read_kodi(database)
                elif database := importer.kodi_database():
                    records = importer.read_kodi(database)
                else:
                    return jsonify({'error': 'No Kodi found on this computer'}), 400
                return jsonify(importer.take(records, self.generator, data['username'], self.emit_status))
            except importer.ImportFailed as e:
                return jsonify({'error': str(e)}), 400

        @self.app.route('/api/preflight')
        def preflight_folder():
            """What the library scan will make of a folder (scripts/preflight.py), as JSON lines:
            {checked, total} per video, then the report. Optional: entry=<subfolder> (repeated)
            to check only those, health=1 for the health check."""
            kind = request.args.get('kind')
            if kind not in sources.KINDS:
                abort(400)
            events = preflight.check(request.args['path'], kind, self.crawler,
                                     entries=set(request.args.getlist('entry')) or None,
                                     health=request.args.get('health') == '1')
            can_reveal = self._browser_on_this_mac()  # its items can open in Finder
            try:
                first = next(events)  # the folder scan; errors still get a plain response
            except OSError as e:
                return jsonify({'error': str(e)}), 400

            def lines():
                with contextlib.closing(events):  # a cancelled request stops the check
                    for event in itertools.chain([first], events):
                        if 'groups' in event:
                            event['can_reveal'] = can_reveal
                        yield json.dumps(event) + '\n'
            return Response(lines(), mimetype='application/x-ndjson')

        @self.app.route('/api/split-folder')
        def split_folder_preview():
            """What splitting a folder (?path=) makes: {folders: [name], leftovers: [relative path],
            copies: {folder: [{file, quality, size}], best first}} (copies: films there more than once)."""
            try:
                moves, leftovers, copies = self.crawler.split_preview(Path(request.args['path']))
            except (KeyError, ValueError, OSError) as e:
                return jsonify({'error': str(e)}), 400
            return jsonify({
                'folders': list(dict.fromkeys(d.parent.name for _, d in moves)),
                'leftovers': [str(p) for p in leftovers],
                'copies': {name: [{'file': str(rel), 'quality': f'{lines}p' if lines else '', 'size': f'{size / 1e9:.1f} GB'}
                                  for rel, lines, size in videos] for name, videos in copies.items()},
            })

        @self.app.route('/api/split-folder', methods=['POST'])
        def split_folder():
            """Several films in one folder ({path, leftovers: {relative path: 'trash' | folder name},
            trash_copies: [relative path]}) into a folder each (MediaCrawler.split_folder), then the
            library is updated if it is in a source: {folders: [name]}."""
            try:
                data = request.get_json(force=True)
                folders = self.crawler.split_folder(Path(data['path']), data.get('leftovers'), data.get('trash_copies', []))
            except (KeyError, ValueError, OSError) as e:
                return jsonify({'error': str(e)}), 400
            if sources.kind_of(folders[0]):
                self.regenerate_all()  # the quick local part; returns before the online part
            return jsonify({'folders': [f.name for f in folders]})

        @self.app.route('/api/reveal', methods=['POST'])
        def reveal_in_finder():
            """Show folders or files ({paths}) in the Finder of this Mac."""
            if not self._browser_on_this_mac():
                abort(403)
            paths = [p for p in (request.get_json(force=True) or {}).get('paths', []) if os.path.exists(p)]
            if not paths:
                abort(404)
            subprocess.run(['open', '-R', *paths], check=False)
            return jsonify({'ok': True})

        @self.app.route('/api/choose-folder', methods=['POST'])
        def choose_folder():
            """macOS folder dialog, shown on this Mac in front of everything: {path} (None when
            cancelled). Shown by osascript itself, which needs no permission to control another app."""
            if not self._browser_on_this_mac():
                abort(403)
            result = subprocess.run(['osascript', '-e', 'activate', '-e',
                                     'POSIX path of (choose folder with prompt "Add a media source to Nerdflix")'],
                                    capture_output=True, text=True, timeout=600)
            if result.returncode != 0 and '(-128)' not in result.stderr:  # -128: cancelled
                return jsonify({'error': result.stderr.strip() or 'folder dialog failed'}), 500
            return jsonify({'path': result.stdout.strip().rstrip('/') or None})

        @self.app.route('/api/sources', methods=['PUT'])
        def put_sources():
            """Replace the source list ([{id?, name, path, kind}]) and rebuild."""
            try:
                sources.save(request.get_json(force=True))
            except (ValueError, TypeError, KeyError, AttributeError) as e:
                return jsonify({'error': str(e)}), 400
            self.watcher.refresh_sources()
            threading.Thread(target=self.regenerate_all, daemon=True).start()
            return get_sources()

        @self.app.route('/health')
        def health():
            return jsonify({
                'status': 'success',
                'message': 'System is healthy'
            })

        @self.app.route('/api/network-info')
        def network_info():
            """This machine's current LAN addresses, its Bonjour name and the port the pages are served on."""
            return jsonify({
                'status': 'success',
                'addresses': self._lan_addresses(),
                'hostname': self._local_hostname(),
                'port': self.config['server'].get('port', 8080),
            })

        @self.app.route('/api/roles')
        def get_roles():
            """Return the configured role catalogue and the current selections.

            `available` is the master list of role ids+labels (from config.yaml),
            `defaults` is the per-place default selection, and `current` is what
            is presently in effect (user override merged on top of defaults).
            """
            try:
                # Hot-read roles from config.yaml so newly added entries
                # show up in the settings UI without a server restart.
                roles_cfg = (self.config.get('roles') or {})
                try:
                    import yaml as _yaml
                    with open('config.yaml', 'r', encoding='utf-8') as _cf:
                        _disk = _yaml.safe_load(_cf) or {}
                    if isinstance(_disk.get('roles'), dict):
                        roles_cfg = _disk['roles']
                        self.config['roles'] = roles_cfg
                except Exception as _e:
                    print(f'Warning: could not re-read roles from config.yaml: {_e}')

                available = roles_cfg.get('available') or []
                defaults = roles_cfg.get('defaults') or {}
                avail_simple = [
                    {'id': r.get('id'), 'label': r.get('label'), 'jobs': r.get('jobs') or []}
                    for r in available if isinstance(r, dict) and r.get('id')
                ]
                valid_ids = {r['id'] for r in avail_simple}

                user_settings = user.read_role_settings()

                def merged(place):
                    ids = user_settings.get(place)
                    if not isinstance(ids, list):
                        ids = defaults.get(place, []) or []
                    return [rid for rid in ids if rid in valid_ids]

                return jsonify({
                    'status': 'success',
                    'available': avail_simple,
                    'defaults': {
                        'cards':   list(defaults.get('cards', []) or []),
                        'details': list(defaults.get('details', []) or []),
                        'similar': list(defaults.get('similar', []) or []),
                    },
                    'current': {
                        'cards':   merged('cards'),
                        'details': merged('details'),
                        'similar': merged('similar'),
                    }
                })
            except Exception as e:
                return jsonify({'status': 'error', 'message': str(e)}), 500

        @self.app.route('/api/similar/<media_type>/<int:tmdb_id>')
        def similar_media(media_type, tmdb_id):
            """Get similar movies or series"""
            try:
                if media_type == 'movie':
                    similar_items = self.metadata_manager.get_similar_movies(tmdb_id)
                elif media_type == 'series':
                    similar_items = self.metadata_manager.get_similar_series(tmdb_id)
                else:
                    return jsonify({
                        'status': 'error',
                        'message': 'Invalid media type. Must be "movie" or "series"'
                    }), 400
                
                return jsonify({
                    'status': 'success',
                    'data': similar_items
                })
            except Exception as e:
                return jsonify({
                    'status': 'error',
                    'message': f'Failed to fetch similar media: {str(e)}'
                }), 500

        @self.app.route('/api/cache/clear', methods=['POST'])
        def clear_cache():
            """Delete the whole cache and build the library again (in the background)."""
            def clear_and_rebuild():
                self.generator.clear_cache()
                self.regenerate_all()
            threading.Thread(target=clear_and_rebuild, daemon=True).start()
            return jsonify({'status': 'success'})

        @self.app.route('/api/copy', methods=['POST'])
        def choose_copy():
            """Show the copy {copy} (key from the title page) of {type, id} from now on; returns its page {url}."""
            data = request.get_json(force=True)
            item = self._library_item(data)
            if data.get('copy') not in {copy['copy'] for copy in item['copies']}:
                abort(400)
            card = self.generator.choose_copy(item, data['copy'])
            return jsonify({'url': f"/media/{'series' if card['type'] == 'series' else 'movies'}/{quote(card['id'])}/index.html"})

        def take_along_folders(found):
            return [{'id': s.id, 'name': f'{s.name} — {sources.place(s.path)}'} for s in found]

        @self.app.route('/api/take-along', methods=['GET'])
        def take_along_choices():
            """For the settings: per kind {chosen: source id or '', auto: the candidates, folders: all}."""
            existing = [s for s in sources.all_sources() if not sources.is_internal(s.id) or os.path.lexists(s.path)]
            return jsonify({kind: {'chosen': self.generator.store.settings[f'take_along_{kind}'],
                                   'auto': take_along_folders(candidates(kind)),
                                   'folders': take_along_folders(s for s in existing if s.kind == kind)}
                            for kind in sources.KINDS})

        @self.app.route('/api/take-along', methods=['POST'])
        def take_along():
            """Copy titles onto Nerdflix's own drive, queued (scripts/takealong.py):
            {items: [{type, id, episodes?: ["S01E02"]}]}. 409 {kind, folders} when several folders
            are possible: the page asks and stores the answer as setting take_along_<kind>."""
            items = request.get_json(force=True).get('items') or []
            for entry in items:
                card = self._library_item(entry)
                kind = 'series' if card['type'] == 'series' else 'movies'
                away = card['away_episodes'] if kind == 'series' else not card['taken_along']
                if away and destination(kind, self.generator.store.settings) is None:
                    return jsonify({'kind': kind, 'folders': take_along_folders(candidates(kind))}), 409
            self.take_along.add(items)
            return jsonify({'queued': len(items)})

        @self.app.route('/api/take-along/remove', methods=['POST'])
        def remove_taken_along():
            """The copy of {type, id} made by Take along to the Bin, if another copy stays."""
            item = self._library_item(request.get_json(force=True))
            if not item['removable']:
                abort(409)
            self.take_along.remove(item)
            return jsonify({'ok': True})

        @self.app.route('/api/art')
        def art():
            """Artwork of every title that has some, for the screensaver."""
            return jsonify(self.generator.art())

        @self.app.route('/api/poster')
        def poster_choices():
            """TMDB posters of ?type=&id= (title folder) for the poster picker:
            {choices: [file path], custom: a chosen poster is in use}"""
            item = self._library_item(request.args)
            custom = (get_store().dir(item['dir']) / CUSTOM_POSTER).exists()
            if not item.get('tmdb_id') or not self.metadata_manager.tmdb:
                return jsonify({'choices': [], 'custom': custom})
            try:
                choices = self.metadata_manager.poster_choices(item['tmdb_kind'], item['tmdb_id'])
            except requests.RequestException as e:
                return jsonify({'error': f'TMDB not reachable: {e}', 'custom': custom}), 502
            return jsonify({'choices': choices, 'custom': custom})

        @self.app.route('/api/tmdb-match')
        def tmdb_match_choices():
            """TMDB titles to match ?type=&id= (title folder) to, for ?q= (free text, "Title (Year)",
            a TMDB id or link): {results: [{..., current}]} (MetadataManager.match_choices)"""
            item = self._library_item(request.args)
            if not self.metadata_manager.tmdb:
                return jsonify({'error': 'No TMDB API key (settings)'}), 400
            try:
                results = self.metadata_manager.match_choices(item['type'], request.args.get('q', ''))
            except requests.RequestException as e:
                return jsonify({'error': f'TMDB not reachable: {e}'}), 502
            current = (item['tmdb_kind'], item.get('tmdb_id'))
            return jsonify({'results': [{**r, 'current': (r['kind'], r['id']) == current} for r in results]})

        @self.app.route('/api/tmdb-match', methods=['POST'])
        def set_tmdb_match():
            """Match a title ({type, id}) to {tmdb_id, tmdb_kind}; returns once the library is updated."""
            data = request.get_json(force=True)
            if data['tmdb_kind'] not in ('movie', 'series'):
                abort(400)
            self.set_tmdb_id(self._library_item(data), int(data['tmdb_id']), data['tmdb_kind'])
            return jsonify({'ok': True})

        @self.app.route('/api/poster', methods=['POST'])
        def set_poster():
            """Poster of {type, id}: an uploaded image (form field `file`), a TMDB poster
            ({path} from GET) or the automatic one again ({reset: true}). Returns {poster_url}."""
            if 'file' in request.files:
                item, image = self._library_item(request.form), request.files['file'].read()
            else:
                data = request.get_json(force=True)
                item, image = self._library_item(data), None
                if not data.get('reset'):
                    if not re.fullmatch(r'/\w+\.(jpg|png)', str(data.get('path'))):
                        abort(400)
                    try:
                        image = self.metadata_manager.download_poster(data['path'])
                    except requests.RequestException as e:
                        return jsonify({'error': f'TMDB not reachable: {e}'}), 502
            return jsonify({'poster_url': self.generator.set_poster(item, image)})

        @self.app.route('/api/subtitles/search')
        def search_subtitles():
            """OpenSubtitles results for ?video=&q=&lang=: the title's own (by TMDB id, best first),
            then the text search; `installed`: already downloaded for this title."""
            item, vf = self._library_video(request.args.get('video', ''))
            lang = request.args.get('lang', 'en')
            if not item.get('tmdb_id') or item['tmdb_kind'] != item['type']:
                ids = None
            elif item['type'] == 'movie':
                ids = {'tmdb_id': item['tmdb_id']}
            else:
                ids = {'parent_tmdb_id': item['tmdb_id'], 'season_number': vf['season'], 'episode_number': vf['episode']}
            try:
                results = self.subtitle_manager.search(lang, ranked=True, **ids) if ids else []
                listed = {r['file_id'] for r in results}
                results += [r for r in self.subtitle_manager.search(lang, query=request.args.get('q', ''))
                            if r['file_id'] not in listed]
            except SubtitleError as e:
                return jsonify({'error': str(e)}), 502
            installed = {m.group(1) for url in item['subtitle_files'] if (m := re.search(r'\.os(\d+)\.\w+\.vtt$', url))}
            for result in results:
                result['installed'] = str(result['file_id']) in installed
            return jsonify(results)

        @self.app.route('/api/subtitles/download', methods=['POST'])
        def download_subtitle():
            """Download {file_id, lang} for {video}; returns its player track and the downloads left today."""
            data = request.get_json(force=True)
            item, vf = self._library_video(data.get('video', ''))
            lang = str(data.get('lang', ''))
            if not re.fullmatch(r'[a-z]{2,3}', lang):
                abort(400)
            try:
                vtt, remaining = self.subtitle_manager.download(
                    int(data['file_id']), lang, get_store().dir(vf['title_dir']), Path(vf['file_path']).stem)
            except SubtitleError as e:
                return jsonify({'error': str(e)}), 502
            get_store().publish(vf['title_dir'], vtt.name)
            self.generator.refresh_subtitles(item)
            track = next(t for t in vf['subtitle_tracks'] if unquote(t['path']).endswith('/' + vtt.name))
            return jsonify({'track': track, 'remaining': remaining})

        @self.app.route('/api/subtitles/delete', methods=['POST'])
        def delete_subtitle():
            """Delete downloaded subtitle {file_id} of {video}'s title; returns the URLs it had."""
            data = request.get_json(force=True)
            item, _ = self._library_video(data.get('video', ''))
            return jsonify({'removed': self.generator.delete_subtitle(item, int(data['file_id']))})

    def _library_item(self, params):
        """Library item of {type: movie|series, id: title folder}; 404 if unknown."""
        item = (self.generator.library or {'items': {}})['items'].get((params.get('type'), params.get('id')))
        if item is None:
            abort(404)
        return item

    def _library_video(self, video: str):
        """(library item, video file entry) for a media API video path; 404 if unknown."""
        try:
            path = sources.resolve(unquote(video))
        except ValueError:
            abort(404)
        item, vf = self.generator.item_for_video(path)
        if item is None:
            abort(404)
        return item, vf

    def setup_websocket_routes(self):
        """Setup WebSocket event handlers"""
        
        @self.socketio.on('connect')
        def handle_connect():
            print('Client connected to WebSocket')
            # Send initial idling status
            emit('status', {'type': 'connection', 'message': 'Connected'})
            emit('status', {'status': 'idling', 'message': 'System ready'})
        
        @self.socketio.on('disconnect')
        def handle_disconnect():
            print('Client disconnected from WebSocket')
        
        @self.socketio.on('command')
        def handle_command(data):
            command = data.get('command')
            print(f'📤 Received WebSocket command: {command}')
            if command == 'regenerate':
                self.emit_status('generating')
                threading.Thread(target=self.regenerate_all, daemon=True).start()
            elif command == 'update_role_settings':
                # Persist user role selections so the next regenerate uses them.
                self.update_role_settings(data.get('settings') or {})
            else:
                print(f'❌ Unknown command: {command}')
                emit('error', {'message': f'Unknown command: {command}'})
    
    @staticmethod
    def _lan_ip() -> Optional[str]:
        """Current LAN address (of the interface that routes outward); None offline.
        A UDP connect only picks the route, it sends nothing."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(('10.255.255.255', 1))
                return s.getsockname()[0]
        except OSError:
            return None

    def _lan_addresses(self) -> list:
        """This machine's addresses in its local network as [{ip, name}], the default
        route's first. On macOS every interface in that network (cable and Wi-Fi at
        once), named as in System Settings."""
        primary = self._lan_ip()
        if not primary or sys.platform != 'darwin':
            return [{'ip': primary, 'name': ''}] if primary else []
        names = {dev: port for port, dev in re.findall(
            r'Hardware Port: ([^,]+), Device: (\w+)',
            subprocess.run(['networksetup', '-listnetworkserviceorder'], capture_output=True, text=True).stdout)}
        found = {}  # ip -> (interface, prefix length)
        iface = None
        for line in subprocess.run(['ifconfig'], capture_output=True, text=True).stdout.splitlines():
            if line and not line[0].isspace():
                iface = line.split(':')[0]
            elif m := re.match(r'\s+inet (\S+) netmask 0x([0-9a-f]+)', line):
                found[m[1]] = (iface, bin(int(m[2], 16)).count('1'))
        network = ipaddress.ip_network(f'{primary}/{found[primary][1]}', strict=False)
        return sorted(({'ip': ip, 'name': names.get(dev, dev)} for ip, (dev, _) in found.items()
                       if ipaddress.ip_address(ip) in network), key=lambda a: a['ip'] != primary)

    def _local_hostname(self) -> str:
        """Bonjour name that reaches this Mac over any connection ("Name.local"); '' elsewhere."""
        if sys.platform != 'darwin':
            return ''
        name = subprocess.run(['scutil', '--get', 'LocalHostName'], capture_output=True, text=True).stdout.strip()
        return f'{name}.local' if name else ''

    def _browser_on_this_mac(self) -> bool:
        """The request comes from a browser on the Mac running Nerdflix (Caddy
        forwards the browser's address in X-Forwarded-For)."""
        if sys.platform != 'darwin':
            return False
        client = request.remote_addr
        if client in ('127.0.0.1', '::1'):
            client = (request.headers.get('X-Forwarded-For') or client).split(',')[0].strip()
        return client in ('127.0.0.1', '::1') or any(a['ip'] == client for a in self._lan_addresses())

    def emit_status(self, status, details=None):
        """Emit status update to all connected clients"""
        # Handle different calling patterns:
        # Pattern 1: emit_status(complete_message_dict) - from generator/crawler
        # Pattern 2: emit_status(status_string, details_dict) - from watcher/mediaManager
        
        if details is None:
            # Pattern 1: Single argument that's already a complete message
            if isinstance(status, dict) and 'status' in status and 'message' in status:
                message = status
            else:
                # Single argument but not a complete message, treat as status string
                message = {'status': str(status), 'message': str(status)}
        else:
            # Pattern 2: Two arguments (status, details)
            message = {'status': status}

            if details:
                if isinstance(details, dict):
                    message['message'] = details.get('message', status)
                    # Add other keys from details except 'message' and 'status'
                    for k, v in details.items():
                        if k not in ['message', 'status']:
                            message[k] = v
                else:
                    # If details is a string, use it as message
                    message['message'] = details
            else:
                # No details provided, use status as message
                message['message'] = status
            
        print(f'📡 Emitting WebSocket status: {message}')
        # Ensure message is JSON serializable
        try:
            self.socketio.emit('status', message)
        except Exception as e:
            print(f'🚨 WebSocket emit error: {e}')
    
    def update_role_settings(self, settings: dict):
        """Persist user role selections to user/role_settings.json.

        Validates submitted role ids against the configured `roles.available`
        list and ignores anything unknown. The generator picks this file up on
        the next regenerate (`HTMLGenerator._get_role_settings`).
        """
        try:
            # Re-read roles from config.yaml so validation matches whatever is
            # currently on disk, even if the server hasn't been restarted
            # since the section was added/edited.
            roles_cfg = (self.config.get('roles') or {})
            try:
                import yaml as _yaml
                with open('config.yaml', 'r', encoding='utf-8') as _cf:
                    _disk = _yaml.safe_load(_cf) or {}
                if isinstance(_disk.get('roles'), dict):
                    roles_cfg = _disk['roles']
                    self.config['roles'] = roles_cfg
            except Exception as _e:
                print(f'Warning: could not re-read roles from config.yaml: {_e}')

            valid_ids = {
                r.get('id') for r in (roles_cfg.get('available') or [])
                if isinstance(r, dict) and r.get('id')
            }
            cleaned = {}
            for place in ('cards', 'details', 'similar'):
                ids = settings.get(place)
                if not isinstance(ids, list):
                    continue
                cleaned[place] = [rid for rid in ids if rid in valid_ids]

            user.write_role_settings(cleaned)

            # Invalidate the generator's cached role settings so the next
            # regenerate picks them up without restarting the server.
            try:
                self.generator._role_settings_cache = None
            except Exception:
                pass

            print(f'💾 Role settings saved: {cleaned}')
            self.emit_status('idling', {'message': 'Role settings saved. Regenerate to apply.'})
        except Exception as e:
            print(f'❌ update_role_settings failed: {e}')
            self.emit_status('error', {'message': f'Role settings save failed: {e}'})

    def regenerate_all(self):
        """Rescan the library; pages render from the new data right away"""
        try:
            self.emit_status('generating', {'message': 'Updating library...'})
            self.generator.build_library()
            self.emit_status('generating', {'message': 'Library updated - refresh to see changes', 'showNotification': True, 'libraryUpdated': True})
        except Exception as e:
            self.emit_status('error', {'message': f'Generation failed: {str(e)}', 'showNotification': True})
    
    def set_tmdb_id(self, item, tmdb_id: int, tmdb_kind: str):
        """Use a user-chosen TMDB movie or series (tmdb_kind) for a title (library item), refresh its images and rebuild"""
        media_dir = Path(item['dir'])
        get_store().update_state(media_dir, tmdb_id=tmdb_id, tmdb_kind=tmdb_kind, fallback=None, new_episode_nfos=True,
                                 nfo_tmdb_id=self.metadata_manager.nfo_tmdb_id(media_dir) or 0)
        metadata = self.metadata_manager.load_metadata(str(media_dir))
        if metadata:
            self.metadata_manager.save_metadata(metadata, str(media_dir), rematched=True, chosen=True)
        self.regenerate_all()
    
    def signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        print(f"\nReceived signal {signum}, shutting down...")
        self.stop()
        sys.exit(0)
    
    def start_server_mode(self):
        """Start in server mode with watching"""
        print("Starting server mode...")
        
        # Start media processing in background thread
        print("Starting media processing in background...")
        import threading
        
        def media_processing():
            self.build_once()
            # Start watcher
            print("Starting filesystem watcher...")
            self.watcher.start()
        
        media_thread = threading.Thread(target=media_processing, daemon=True)
        media_thread.start()
        
        # Give media processing time to start
        import time
        time.sleep(1)
        
        self.running = True
        print("Media library is now running!")
        print("Access your library at: http://localhost:8080")
        print("WebSocket status updates available on port 5001")
        print("Press Ctrl+C to stop")
        
        try:
            # Start Flask server as main process
            self.socketio.run(self.app, host='0.0.0.0', port=5001, debug=False, allow_unsafe_werkzeug=True)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
    
    def start_caddy_server(self):
        """Start Caddy web server"""
        print("Starting Caddy web server...")
        
        caddy_cmd = ["caddy", "run", "--config", "Caddyfile"]
        
        try:
            import subprocess
            process = subprocess.Popen(caddy_cmd)
            return process
        except FileNotFoundError:
            print("Error: Caddy not found. Please install Caddy:")
            print("  macOS: brew install caddy")
            print("  Ubuntu: sudo apt install caddy")
            print("  Or download from: https://caddyserver.com/download")
            return None
    
    def build_once(self):
        """Build the library (scan, fetch metadata and images); start transcoding if enabled"""
        print("Building library...")
        media_data = self.generator.build_library()
        # Ends the progress shown in open pages (status pill, settings)
        self.emit_status('idling', {'message': 'Library ready', 'libraryUpdated': True})
        if self.transcoder.enabled and media_data['media_items']:
            print("Starting transcoding manager...")
            self.transcoder.start()
            self.transcoder.process_media_library(self.crawler.get_media_library())
    
    def scan_only(self):
        """Scan media library without generating HTML"""
        print("Scanning media library...")
        media_items = self.crawler.get_media_library()
        
        print(f"Found {len(media_items)} media items:")
        for item in media_items:
            item_type = "Series" if item.is_series else "Movie"
            print(f"  {item_type}: {item.title} ({item.year}) - {len(item.video_files)} videos")
        
        return media_items
    
    def transcode_media(self, media_path: Optional[str] = None):
        """Transcode media files"""
        print("Starting transcoding...")
        
        if not self.transcoder.enabled:
            print("Transcoding is disabled in configuration")
            return
        
        self.transcoder.start()
        
        if media_path:
            # Transcode specific file
            job_id = self.transcoder.add_transcode_job(media_path, priority=10)
            print(f"Added transcoding job: {job_id}")
        else:
            # Transcode all incompatible media
            media_items = self.crawler.get_media_library()
            self.transcoder.process_media_library(media_items)
        
        # Wait for transcoding to complete
        try:
            while self.transcoder.running:
                status = self.transcoder.get_queue_status()
                print(f"Queue status: {status['pending_jobs']} pending, "
                      f"{status['running_jobs']} running, {status['completed_jobs']} completed")
                time.sleep(10)
        except KeyboardInterrupt:
            pass
        
        self.transcoder.stop()
    
    def show_status(self):
        """Show system status"""
        print("Media Library Status:")
        print("=" * 50)
        
        # Media scan status
        media_items = self.crawler.get_media_library()
        movies = [item for item in media_items if not item.is_series]
        series = [item for item in media_items if item.is_series]
        
        print(f"Total media items: {len(media_items)}")
        print(f"  Movies: {len(movies)}")
        print(f"  Series: {len(series)}")
        
        # User statistics from localStorage would be handled by frontend
        print("\nUser Statistics:")
        print("  User progress is tracked in localStorage (frontend)")
        
        # Transcoding status
        if self.transcoder.enabled:
            transcode_status = self.transcoder.get_queue_status()
            print(f"\nTranscoding Status:")
            print(f"  Enabled: Yes")
            print(f"  Active jobs: {transcode_status['running_jobs']}")
            print(f"  Pending jobs: {transcode_status['pending_jobs']}")
            print(f"  Completed jobs: {transcode_status['completed_jobs']}")
        else:
            print(f"\nTranscoding Status: Disabled")
        
        # Watcher status
        watcher_status = self.watcher.get_status()
        print(f"\nFile Watcher Status:")
        print(f"  Enabled: {watcher_status['enabled']}")
        print(f"  Running: {watcher_status['running']}")
        print(f"  Last scan: {watcher_status['last_scan_time']}")
    
    def stop(self):
        """Stop all components"""
        if not self.running:
            return
        
        print("Stopping media library...")
        self.running = False
        
        # Stop watcher
        if self.watcher:
            self.watcher.stop()
        
        # Stop transcoder
        if self.transcoder:
            self.transcoder.stop()
        
        print("Media library stopped!")
    
    def interactive_mode(self):
        """Run in interactive mode"""
        print("Media Library Interactive Mode")
        print("=" * 40)
        print("Available commands:")
        print("  scan     - Scan media library")
        print("  generate - Build the library")
        print("  status   - Show system status")
        print("  transcode- Start transcoding")
        print("  quit     - Exit")
        print()
        
        while True:
            try:
                command = input("media> ").strip().lower()
                
                if command == "quit" or command == "exit":
                    break
                elif command == "scan":
                    self.scan_only()
                elif command == "generate":
                    self.build_once()
                elif command == "status":
                    self.show_status()
                elif command == "transcode":
                    self.transcode_media()
                elif command == "help":
                    print("Available commands: scan, generate, status, transcode, quit")
                elif command == "":
                    continue
                else:
                    print(f"Unknown command: {command}")
                    print("Type 'help' for available commands")
                
            except KeyboardInterrupt:
                break
            except EOFError:
                break
        
        print("Goodbye!")

def main():
    parser = argparse.ArgumentParser(description="Media Library Server")
    parser.add_argument("--config", default="config.yaml", help="Configuration file path")
    
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    # Server mode
    server_parser = subparsers.add_parser("server", help="Start server mode")
    server_parser.add_argument("--no-caddy", action="store_true", help="Don't start Caddy server")
    
    # Generate mode
    subparsers.add_parser("generate", help="Build the library once (fetch metadata and images)")
    
    # Scan mode
    subparsers.add_parser("scan", help="Scan media library")
    
    # Transcode mode
    transcode_parser = subparsers.add_parser("transcode", help="Transcode media files")
    transcode_parser.add_argument("file", nargs="?", help="Specific file to transcode")
    
    # Status mode
    subparsers.add_parser("status", help="Show system status")
    
    # Interactive mode
    subparsers.add_parser("interactive", help="Run in interactive mode")
    
    args = parser.parse_args()
    
    # Create app
    app = MediaLibraryApp(args.config)
    
    # Run command
    if args.command == "server":
        if not args.no_caddy:
            # Start Caddy in background
            caddy_process = app.start_caddy_server()
            if not caddy_process:
                print("Failed to start Caddy server")
                return 1
        
        app.start_server_mode()
        
    elif args.command == "generate":
        app.build_once()
        
    elif args.command == "scan":
        app.scan_only()
        
    elif args.command == "transcode":
        app.transcode_media(args.file)
        
    elif args.command == "status":
        app.show_status()
        
    elif args.command == "interactive":
        app.interactive_mode()
        
    else:
        parser.print_help()
        return 1
    
    return 0

if __name__ == "__main__":
    sys.exit(main())
