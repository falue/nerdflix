#!/usr/bin/env python3
"""
Media Library Main Application
Orchestrates all components and provides main interface
"""

import os
import json
import logging
import sys
import argparse
import signal
import threading
import time
from pathlib import Path
from typing import Optional
from urllib.parse import unquote

# Set up logging
# logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Add scripts directory to path
sys.path.append(os.path.join(os.path.dirname(__file__), 'scripts'))

# WebSocket imports
from flask import Flask, render_template, send_from_directory, jsonify
from flask_socketio import SocketIO, emit

# Import all components
from scripts.crawler import MediaCrawler
from scripts.metadata import MetadataManager
from scripts.generator import HTMLGenerator
from scripts.subtitles import SubtitleManager
from scripts.transcoder import TranscodeManager
from scripts.watcher import MediaWatcher, MediaManager
from scripts.thumbnails import ThumbnailGenerator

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
        # NOTE: positional args are (config_path, output_root). Passing "." as
        # the first arg left self.config empty and self.config_path pointing at
        # a directory, which broke anything that reads from the YAML (e.g. the
        # `roles` section used by the details/cards role buckets).
        self.generator = HTMLGenerator(config_path, ".")
        self.generator.set_status_callback(self.emit_status)  # Set status callback
        self.subtitle_manager = SubtitleManager(config_path)
        self.transcoder = TranscodeManager(config_path)
        self.thumbnail_generator = ThumbnailGenerator(config_path)
        
        # Initialize watcher and media manager
        self.media_manager = MediaManager(self.crawler, self.generator, self.transcoder)
        self.media_manager.set_status_callback(self.emit_status)  # Set status callback
        self.watcher = MediaWatcher(config_path)
        self.watcher.set_media_manager(self.media_manager)
        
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
            """Reboot the system by stopping and starting services"""
            try:
                import subprocess
                import threading
                
                def reboot_in_background():
                    import os
                    import subprocess
                    
                    # Create a detached script that will run after this process dies
                    reboot_script = '''
import time
import subprocess
import sys

print("🔄 Starting reboot process...")

# Stop services
result = subprocess.run(['./stop.command'], cwd='.', capture_output=True, text=True)
print(f"🛑 Stop script output: {result.stdout}")
if result.stderr:
    print(f"🛑 Stop script errors: {result.stderr}")

time.sleep(3)

# Start services
print("🚀 Starting services...")
result = subprocess.run(['./start.command'], cwd='.', capture_output=True, text=True)
print(f"🚀 Start script output: {result.stdout}")
if result.stderr:
    print(f"🚀 Start script errors: {result.stderr}")

print("✅ Reboot process completed")
'''
                    
                    # Write the reboot script to a temporary file
                    with open('/tmp/reboot_helper.py', 'w') as f:
                        f.write(reboot_script)
                    
                    # Make it executable
                    os.chmod('/tmp/reboot_helper.py', 0o755)
                    
                    # Start the detached reboot process
                    subprocess.Popen([sys.executable, '/tmp/reboot_helper.py'], 
                                 cwd='.', 
                                 start_new_session=True,
                                 stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE)
                    
                    print("🔄 Reboot process started in detached mode")
                
                # Run in background thread
                threading.Thread(target=reboot_in_background, daemon=True).start()
                
                return jsonify({
                    'status': 'success',
                    'message': 'System reboot initiated'
                })
            except Exception as e:
                return jsonify({
                    'status': 'error',
                    'message': f'Reboot failed: {str(e)}'
                }), 500
        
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

        @self.app.route('/health')
        def health():
            return jsonify({
                'status': 'success',
                'message': 'System is healthy'
            })

        @self.app.route('/api/network-info')
        def network_info():
            """Return the LAN IP that start.command resolved at launch time.

            start.command detects the canonical IP once (via `ipconfig getifaddr en0`
            on macOS, `hostname -I` on Linux) and passes it through the
            NERDFLIX_NETWORK_IP env var, so the frontend shows the exact same
            URL that start.command printed — no re-detection needed.
            """
            ip = os.environ.get('NERDFLIX_NETWORK_IP', '').strip()
            port = os.environ.get('NERDFLIX_NETWORK_PORT', '8080').strip() or '8080'
            return jsonify({
                'status': 'success',
                'ip': ip or None,
                'port': int(port) if port.isdigit() else 8080,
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

                user_root = (self.config.get('server') or {}).get('user_root') or './user'
                settings_path = Path(user_root) / 'user' / 'role_settings.json'
                user_settings = {}
                if settings_path.exists():
                    try:
                        user_settings = json.loads(settings_path.read_text(encoding='utf-8')) or {}
                    except Exception:
                        user_settings = {}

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
            if command == 'rescan':
                self.emit_status('idling (rescan)')
                threading.Thread(target=self.force_scan, daemon=True).start()
            elif command == 'regenerate':
                self.emit_status('generating')
                threading.Thread(target=self.regenerate_all, daemon=True).start()
            elif command == 'generate_media':
                media_path = data.get('media_path')
                print(f'📤 Generate media command for: {media_path}')
                threading.Thread(target=self.generate_media_only, args=(media_path,), daemon=True).start()
            elif command == 'set_tmdb_id':
                media_path = data.get('media_path')
                tmdb_id = data.get('tmdb_id')
                print(f'📤 Set TMDB ID command for: {media_path} -> {tmdb_id}')
                threading.Thread(target=self.set_tmdb_id, args=(media_path, tmdb_id), daemon=True).start()
            elif command == 'update_role_settings':
                # Persist user role selections so the next regenerate uses them.
                self.update_role_settings(data.get('settings') or {})
            else:
                print(f'❌ Unknown command: {command}')
                emit('error', {'message': f'Unknown command: {command}'})
    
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
    
    def force_scan(self):
        """Force a full scan and emit status updates"""
        try:
            self.emit_status('scanning', {'message': 'Starting media scan...'})
            media_items = self.crawler.get_media_library()
            
            for i, item in enumerate(media_items, 1):
                item_type = "Series" if item.is_series else "Movie"
                self.emit_status('scanning', {
                    'message': f'Scanning {i}/{len(media_items)}: {item.title} ({item.year})'
                })
                time.sleep(0.1)  # Small delay to show progress
            
            self.emit_status('scanning', {'message': f'Scan complete: {len(media_items)} items found.', 'showNotification': True})
        except Exception as e:
            self.emit_status('error', {'message': f'Scan failed: {str(e)}', 'showNotification': True})
    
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

            user_root = (self.config.get('server') or {}).get('user_root') or './user'
            settings_dir = Path(user_root) / 'user'
            settings_dir.mkdir(parents=True, exist_ok=True)
            settings_path = settings_dir / 'role_settings.json'
            with open(settings_path, 'w', encoding='utf-8') as f:
                json.dump(cleaned, f, indent=2)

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
        """Regenerate all HTML pages"""
        try:
            self.emit_status('generating', {'message': 'Regenerating HTML pages...'})
            self.generator.generate_all()
            self.emit_status('generating', {'message': 'HTML generation complete - refresh to see updates', 'showNotification': True})
        except Exception as e:
            self.emit_status('error', {'message': f'Generation failed: {str(e)}', 'showNotification': True})
    
    def generate_media_only(self, media_path):
        """Generate HTML for specific media only and update index"""
        try:
            # Decode URL-encoded path and extract folder name
            decoded_path = unquote(media_path)
            
            # Remove /index.html suffix if present
            if decoded_path.endswith('/index.html'):
                decoded_path = decoded_path[:-len('/index.html')]
            
            folder_name = decoded_path.split('/')[-1] if decoded_path else ''
            
            logger.info(f"generate_media_only called with media_path: {media_path}")
            logger.info(f"decoded_path: {decoded_path}")
            logger.info(f"folder_name: {folder_name}")
            
            self.emit_status('generating', {'message': f'Generating {folder_name}...'})
            
            # Load media data and generate only this specific media
            logger.info(f"About to call load_media_data with specific_folder: {folder_name}")
            media_data = self.generator.load_media_data(specific_folder=folder_name)
            
            # Generate only this specific media page
            logger.info(f"About to call generate_media_pages with specific_folder: {folder_name}")
            self.generator.generate_media_pages(media_data, specific_folder=folder_name)
            
            # Update index pages only
            self.generator.update_index_only()
            
            self.emit_status('generating', {'message': f'{folder_name} page generated successfully! Reload to see changes.', 'showNotification': True})

        except Exception as e:
            self.emit_status('error', {'message': f'Generation failed: {str(e)}', 'showNotification': True})
    
    def set_tmdb_id(self, media_path, tmdb_id):
        """Set TMDB ID for media and regenerate"""
        try:
            # Decode URL-encoded path and extract folder name
            from urllib.parse import unquote
            decoded_path = unquote(media_path)
            
            # Extract folder name from path and construct relative media path
            if decoded_path.startswith('/media/'):
                # Remove '/media/' prefix to get relative path
                relative_path = decoded_path[7:]  # Remove '/media/'
                
                # Remove /index.html suffix if present
                if relative_path.endswith('/index.html'):
                    relative_path = relative_path[:-len('/index.html')]
            else:
                # Fallback: extract folder name
                folder_name = decoded_path.split('/')[-1] if decoded_path else ''
                # Remove /index.html suffix if present
                if folder_name.endswith('/index.html'):
                    folder_name = folder_name[:-len('/index.html')]
                relative_path = f"movies/{folder_name}" if 'movies' in decoded_path else f"series/{folder_name}"
            
            # Construct full path to media directory
            media_dir = Path(self.config['server']['media_root']) / relative_path
            tmdb_file = media_dir / '.tmdbId'
            
            self.emit_status('generating', {'message': f'Setting TMDB ID for {media_dir.name}...'})
            
            # Create directory if it doesn't exist
            media_dir.mkdir(parents=True, exist_ok=True)
            
            # Store TMDB ID as plain number (simple approach)
            with open(tmdb_file, 'w') as f:
                f.write(str(tmdb_id))
            
            self.emit_status('generating', {'message': f'TMDB ID {tmdb_id} set for {media_dir.name}'})
            
            # Load metadata and download images
            print(f"DEBUG: Loading metadata for {media_dir}...")
            metadata = self.metadata_manager.load_metadata(str(media_dir))
            if metadata:
                self.emit_status('generating', {'message': f'Downloading images for {media_dir.name}...'})
                success = self.metadata_manager.save_metadata(metadata, str(media_dir))
                if success:
                    self.emit_status('generating', {'message': f'Images downloaded for {media_dir.name}'})
                else:
                    self.emit_status('generating', {'message': f'Failed to download images for {media_dir.name}'})
            
            # Regenerate only this specific media and update index
            print(f"DEBUG: Regenerating {media_dir.name}...")
            self.emit_status('generating', {'message': f'Regenerating {media_dir.name}...'})
            
            # Load media data and generate only this media
            print(f"DEBUG: Loading media data for specific folder: {media_dir.name}")
            media_data = self.generator.load_media_data(specific_folder=media_dir.name)
            
            # Generate only this specific media page
            print(f"DEBUG: Generating media pages for {media_dir.name}")
            self.generator.generate_media_pages(media_data, specific_folder=media_dir.name)
            
            # Update index pages only
            print(f"DEBUG: Updating index pages only")
            self.generator.update_index_only()
            
            self.emit_status('generating', {'message': f'{media_dir.name} page regenerated successfully!', 'showNotification': True})
            
        except Exception as e:
            print(f"DEBUG: Exception in set_tmdb_id: {type(e).__name__}: {e}")
            import traceback
            print(f"DEBUG: Traceback: {traceback.format_exc()}")
            
            # Specific handling for File exists error
            if "File exists" in str(e) and "index.html" in str(e):
                print("DEBUG: File exists error detected - this is expected and will be ignored")
                # Don't emit error for this specific case, just continue
                return
            
            self.emit_status('error', {'message': f'Setting TMDB ID failed: {str(e)}'})
    
    def signal_handler(self, signum, frame):
        """Handle shutdown signals"""
        print(f"\nReceived signal {signum}, shutting down...")
        self.stop()
        sys.exit(0)
    
    def initial_scan(self):
        """Perform initial scan and return media items"""
        print("Performing initial media scan...")
        
        # Scan media
        media_items = self.crawler.get_media_library()
        print(f"Found {len(media_items)} media items")
        
        if not media_items:
            print("No media items found. Make sure your media directory contains video files.")
            return []
        
        # Generate thumbnails (disabled for performance)
        # print("Generating thumbnails...")
        # self.thumbnail_generator.batch_generate_thumbnails(media_items)
        # print("Thumbnail generation completed")
        
        print("Initial scan completed!")
        return media_items
    
    def start_server_mode(self):
        """Start in server mode with watching"""
        print("Starting server mode...")
        
        # Start media processing in background thread
        print("Starting media processing in background...")
        import threading
        
        def media_processing():
            # Do initial scan for change detection priming in server mode
            print("Performing initial scan for change detection...")
            self.crawler.get_media_library()
            
            # Initial scan and generation
            media_items = self.initial_scan()
            
            if media_items:
                # Start transcoding if needed
                if self.transcoder.enabled:
                    print("Starting transcoding manager...")
                    self.transcoder.start()
                    self.transcoder.process_media_library(media_items)
                
                print("Generating HTML pages...")
                self.generator.generate_all()
            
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
        return media_items
    
    def start_server_mode(self):
        """Start in server mode with watching"""
        print("Starting server mode...")
        
        # Start media processing in background thread
        print("Starting media processing in background...")
        import threading
        
        def media_processing():
            # Do initial scan for change detection priming in server mode
            print("Performing initial scan for change detection...")
            self.crawler.get_media_library()
            
            # Initial scan and generation
            media_items = self.initial_scan()
            
            if media_items:
                # Start transcoding if needed
                if self.transcoder.enabled:
                    print("Starting transcoding manager...")
                    self.transcoder.start()
                    self.transcoder.process_media_library(media_items)
                
                print("Generating HTML pages...")
                self.generator.generate_all()
            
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
    
    def generate_once(self, specific_folder: Optional[str] = None, index_only: bool = False):
        """Generate HTML pages once and exit"""
        print("Generating HTML pages...")
        media_items = self.initial_scan()
        
        if not media_items:
            print("No media items found. Exiting.")
            return
        
        # Start transcoding if needed
        if self.transcoder.enabled:
            print("Starting transcoding manager...")
            self.transcoder.start()
            self.transcoder.process_media_library(media_items)
        
        if index_only:
            print("Generating index pages only...")
            self.generator.update_index_only()
        else:
            print("Generating HTML...")
            self.generator.generate_all(specific_folder)
        
        print("Generation completed!")
    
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
        print("  generate - Generate HTML pages")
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
                    self.generate_once()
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
    generate_parser = subparsers.add_parser("generate", help="Generate HTML pages once")
    generate_parser.add_argument("-f", "--folder", help="Generate only specific folder (e.g., 'movies/Eyes Wide Shut (1999)')")
    generate_parser.add_argument("--index-only", action="store_true", help="Generate only main index pages (movies, series, api), not individual media pages")
    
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
        app.generate_once(
            args.folder if hasattr(args, 'folder') else None,
            args.index_only if hasattr(args, 'index_only') else False
        )
        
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
