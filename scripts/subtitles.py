#!/usr/bin/env python3
"""
Subtitle Management System
Handles subtitle detection, processing, and conversion
"""

import os
import re
import subprocess
from pathlib import Path
from typing import List, Dict, Optional, Tuple
import chardet
import yaml
import json
import time
import requests

from scripts import api_keys

class SubtitleError(Exception):
    """An OpenSubtitles search or download failed; the message says why."""


def srt_to_vtt(data: bytes) -> str:
    """An SRT file as WebVTT, the only subtitle format browsers read"""
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        text = data.decode('utf-16', 'replace')
    else:
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode(chardet.detect(data)['encoding'] or 'cp1252', 'replace')
    text = re.sub(r'\{\\[^}]*\}', '', text)  # styling such as {\an8}
    # 0:01:02,5 --> 00:01:02.500, only in the lines with the times
    text = re.sub(r'^.*\d\s*-->.*$', lambda line: re.sub(
        r'(\d+):(\d\d):(\d\d)[,.](\d{1,3})', lambda m: f'{m[1]:0>2}:{m[2]}:{m[3]}.{m[4]:0<3}', line[0]), text, flags=re.MULTILINE)
    return 'WEBVTT\n\n' + text


class SubtitleManager:
    """Manages subtitle files and conversion"""

    # Subtitle codecs convertible to WebVTT (image-based ones like PGS are not)
    TEXT_SUBTITLE_CODECS = {'subrip', 'srt', 'webvtt', 'ass', 'ssa', 'mov_text'}

    LANGUAGE_NAMES = {
        'en': 'English',
        'es': 'Spanish',
        'fr': 'French',
        'de': 'German',
        'it': 'Italian',
        'pt': 'Portuguese',
        'ru': 'Russian',
        'ja': 'Japanese',
        'zh': 'Chinese',
        'ko': 'Korean',
        'ar': 'Arabic',
        'hi': 'Hindi',
        'sv': 'Swedish',
        'no': 'Norwegian',
        'da': 'Danish',
        'fi': 'Finnish',
        'nl': 'Dutch',
        'pl': 'Polish',
        'tr': 'Turkish',
        'th': 'Thai',
        'cs': 'Czech',
        'hu': 'Hungarian',
        'ro': 'Romanian',
        'bg': 'Bulgarian',
        'hr': 'Croatian',
        'sr': 'Serbian',
        'sl': 'Slovenian',
        'et': 'Estonian',
        'lv': 'Latvian',
        'lt': 'Lithuanian',
        'el': 'Greek',
        'he': 'Hebrew',
        'uk': 'Ukrainian'
    }
    # OpenSubtitles knows these languages only by region
    OS_LANGUAGES = {'pt': 'pt-PT,pt-BR', 'zh': 'zh-CN,zh-TW'}
    
    def __init__(self, config_path: str = "config.yaml"):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.subtitle_formats = self.config['subtitle_formats']
        self.site_root = Path(self.config['server'].get('site_root', '.'))

        cfg_os = self.config.get('opensubtitles', {}) if isinstance(self.config, dict) else {}

        self.opensubtitles_user_agent = os.environ.get('OPENSUBTITLES_USER_AGENT') or cfg_os.get('user_agent') or 'nerdflix v1.0'
        self._opensubtitles_token = None
        self._opensubtitles_login = None  # (key, username, password) the token belongs to

        cache_root = Path(self.config['server'].get('cache_root') or './cache')
        self.search_marker_dir = cache_root / 'opensubtitles_searched'
        self.search_retry_after = (self.config.get('metadata') or {}).get('cache_duration', 86400)
    
    def detect_subtitles(self, media_directory: Path) -> List[Dict[str, str]]:
        """Detect subtitle files in a media directory"""
        subtitles = []
        
        if not media_directory.exists():
            return subtitles
        
        for file_path in media_directory.iterdir():
            if not file_path.is_file():
                continue
            
            ext = file_path.suffix.lower().lstrip('.')
            if ext in self.subtitle_formats:
                subtitle_info = self.parse_subtitle_filename(file_path)
                if subtitle_info:
                    subtitles.append(subtitle_info)
        
        return subtitles
    
    def parse_subtitle_filename(self, subtitle_path: Path) -> Optional[Dict[str, str]]:
        """Parse subtitle filename to extract language and other info"""
        filename = subtitle_path.stem
        ext = subtitle_path.suffix.lower()
        
        # Common language patterns in filenames
        language_patterns = [
            r'\.([a-z]{2,3})$',  # .en, .eng, .es, .spa
            r'\.([a-z]{2,3})\.[a-z]{2,3}$',  # .en.srt, .eng.srt
            r'_([a-z]{2,3})$',  # _en, _eng
            r'-([a-z]{2,3})$',  # -en, -eng
            r'\s([a-z]{2,3})$',  # space en
        ]
        
        language = 'en'  # Default to English
        for pattern in language_patterns:
            match = re.search(pattern, filename, re.IGNORECASE)
            if match:
                lang_code = match.group(1).lower()
                language = self.normalize_language_code(lang_code)
                break
        
        # Determine if it's forced or foreign parts only
        forced = any(keyword in filename.lower() for keyword in ['forced', 'foreign'])
        
        return {
            'path': str(subtitle_path),
            'filename': subtitle_path.name,
            'language': language,
            'format': ext.lstrip('.'),
            'forced': forced,
            'label': self.create_subtitle_label(language, forced)
        }
    
    def normalize_language_code(self, code: str) -> str:
        """Normalize language code to standard format"""
        language_map = {
            'en': 'en',
            'eng': 'en',
            'es': 'es',
            'spa': 'es',
            'fr': 'fr',
            'fre': 'fr',
            'de': 'de',
            'ger': 'de',
            'it': 'it',
            'ita': 'it',
            'pt': 'pt',
            'por': 'pt',
            'ru': 'ru',
            'rus': 'ru',
            'ja': 'ja',
            'jpn': 'ja',
            'zh': 'zh',
            'chi': 'zh',
            'ko': 'ko',
            'kor': 'ko',
            'ar': 'ar',
            'ara': 'ar',
            'hi': 'hi',
            'hin': 'hi',
            'sv': 'sv',
            'swe': 'sv',
            'no': 'no',
            'nor': 'no',
            'da': 'da',
            'dan': 'da',
            'fi': 'fi',
            'fin': 'fi',
            'nl': 'nl',
            'dut': 'nl',
            'pl': 'pl',
            'pol': 'pl',
            'tr': 'tr',
            'tur': 'tr',
            'th': 'th',
            'tha': 'th',
            'cs': 'cs',
            'cze': 'cs',
            'hu': 'hu',
            'hun': 'hu',
            'ro': 'ro',
            'ron': 'ro',
            'bg': 'bg',
            'bul': 'bg',
            'hr': 'hr',
            'hrv': 'hr',
            'sr': 'sr',
            'srp': 'sr',
            'sl': 'sl',
            'slv': 'sl',
            'et': 'et',
            'est': 'et',
            'lv': 'lv',
            'lav': 'lv',
            'lt': 'lt',
            'lit': 'lt',
            'el': 'el',
            'gre': 'el',
            'he': 'he',
            'heb': 'he',
            'uk': 'uk',
            'ukr': 'uk'
        }
        
        return language_map.get(code.lower(), code.lower())
    
    def create_subtitle_label(self, language: str, forced: bool) -> str:
        """Create a human-readable subtitle label"""
        name = self.LANGUAGE_NAMES.get(language, 'Unknown')
        if forced:
            name += ' (Forced)'
        
        return name
    
    def detect_encoding(self, file_path: str) -> str:
        """Detect file encoding"""
        try:
            with open(file_path, 'rb') as f:
                raw_data = f.read(10000)  # Read first 10KB
                result = chardet.detect(raw_data)
                return result['encoding'] or 'utf-8'
        except Exception:
            return 'utf-8'
    
    def convert_to_vtt(self, input_path: str, output_path: str) -> bool:
        """Convert subtitle to WebVTT format"""
        try:
            input_ext = Path(input_path).suffix.lower()
            
            if input_ext == '.vtt':
                # Already VTT, just copy
                import shutil
                shutil.copy2(input_path, output_path)
                return True
            
            # Use ffmpeg for conversion
            cmd = [
                'ffmpeg',
                '-i', input_path,
                '-c', 'webvtt',
                '-y',  # Overwrite output file
                output_path
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True)
            return result.returncode == 0
            
        except Exception as e:
            print(f"Error converting subtitle {input_path} to VTT: {e}")
            return False

    # Settings page or config.yaml, read on every use
    @property
    def opensubtitles_api_key(self) -> str:
        return api_keys.get('opensubtitles_api_key')

    @property
    def opensubtitles_username(self) -> str:
        return api_keys.get('opensubtitles_username')

    @property
    def opensubtitles_password(self) -> str:
        return api_keys.get('opensubtitles_password')

    def _os_headers(self, token: Optional[str] = None) -> Dict[str, str]:
        headers = {
            'Accept': 'application/json',
            'Api-Key': self.opensubtitles_api_key or '',
            'User-Agent': self.opensubtitles_user_agent,
        }
        if token:
            headers['Authorization'] = f'Bearer {token}'
        return headers

    def _os_login(self) -> Optional[str]:
        """Login to OpenSubtitles to obtain a bearer token (optional but more reliable for downloads)."""
        if not self.opensubtitles_api_key:
            return None
        login = (self.opensubtitles_api_key, self.opensubtitles_username, self.opensubtitles_password)
        if self._opensubtitles_token and self._opensubtitles_login == login:
            return self._opensubtitles_token
        if not (self.opensubtitles_username and self.opensubtitles_password):
            return None

        try:
            resp = requests.post(
                'https://api.opensubtitles.com/api/v1/login',
                headers={
                    **self._os_headers(),
                    'Content-Type': 'application/json'
                },
                json={
                    'username': self.opensubtitles_username,
                    'password': self.opensubtitles_password
                },
                timeout=30
            )
            if resp.status_code != 200:
                return None
            data = resp.json() if resp.content else {}
            token = data.get('token')
            if token:
                self._opensubtitles_token, self._opensubtitles_login = token, login
            return token
        except Exception:
            return None

    def check_account(self) -> Tuple[bool, str]:
        """(works, message) for the settings page's check button. Only a login checks
        the key and account; a failed one counts against OpenSubtitles' login attempts."""
        if not self.opensubtitles_api_key:
            return False, 'No OpenSubtitles API key set'
        if not (self.opensubtitles_username and self.opensubtitles_password):
            return False, 'OpenSubtitles username and password are needed for the check (and for downloads)'
        login = (self.opensubtitles_api_key, self.opensubtitles_username, self.opensubtitles_password)
        try:
            resp = requests.post('https://api.opensubtitles.com/api/v1/login',
                                 headers={**self._os_headers(), 'Content-Type': 'application/json'},
                                 json={'username': login[1], 'password': login[2]}, timeout=30)
            data = resp.json() if resp.content else {}
        except (requests.RequestException, ValueError) as e:
            return False, f'OpenSubtitles not reachable: {e}'
        if resp.status_code != 200 or not data.get('token'):
            return False, f"OpenSubtitles: {(data.get('message') or f'HTTP {resp.status_code}').strip()}"
        self._opensubtitles_token, self._opensubtitles_login = data['token'], login
        return True, f"OpenSubtitles works: {data.get('user', {}).get('allowed_downloads', '?')} downloads per day"

    def _os_search(self, query: str, year: Optional[int], languages: List[str], tmdb_id: Optional[int] = None) -> List[Dict]:
        """Search subtitles on OpenSubtitles."""
        if not self.opensubtitles_api_key:
            return []

        params: Dict[str, str] = {
            'query': query,
            'languages': ','.join(languages),
            'type': 'movie'
        }
        if year:
            params['year'] = str(year)
        if tmdb_id:
            params['tmdb_id'] = str(tmdb_id)

        try:
            resp = requests.get(
                'https://api.opensubtitles.com/api/v1/subtitles',
                headers=self._os_headers(self._os_login()),
                params=params,
                timeout=30
            )
            if resp.status_code != 200:
                return []
            payload = resp.json() if resp.content else {}
            data = payload.get('data') or []
            return data if isinstance(data, list) else []
        except Exception:
            return []

    @staticmethod
    def _os_score(attrs: Dict) -> int:
        """Rank of an OpenSubtitles result: downloads, HD ones first."""
        return int(attrs.get('download_count') or 0) + (1000 if attrs.get('hd') else 0)

    def _os_pick_best_file_id(self, results: List[Dict], lang: str) -> Optional[int]:
        """Pick the best subtitle file_id for a language from search results."""
        best = None
        best_score = -1

        for item in results:
            attrs = (item or {}).get('attributes') or {}
            if (attrs.get('language') or '').lower() != lang.lower():
                continue
            files = attrs.get('files') or []
            if not files:
                continue
            file_id = files[0].get('file_id')
            if not file_id:
                continue

            score = self._os_score(attrs)
            if score > best_score:
                best_score = score
                best = int(file_id)

        return best

    def _os_download(self, file_id: int, dest_path: Path) -> Optional[int]:
        """Download an OpenSubtitles file to `dest_path`; returns the downloads left today."""
        try:
            resp = requests.post(
                'https://api.opensubtitles.com/api/v1/download',
                headers={**self._os_headers(self._os_login()), 'Content-Type': 'application/json'},
                json={'file_id': int(file_id)},
                timeout=30
            )
            try:
                data = resp.json()
            except ValueError:
                data = {}
            if resp.status_code != 200 or not data.get('link'):
                error = data.get('message') or resp.text[:200] or f'HTTP {resp.status_code}'
                if data.get('reset_time_utc'):
                    error += f" (resets {data['reset_time_utc']})"
                if resp.status_code == 401 and not (self.opensubtitles_username and self.opensubtitles_password):
                    error += ' - downloads need the OpenSubtitles username and password (Settings, API keys)'
                raise SubtitleError(error)
            file_resp = requests.get(data['link'], timeout=60)
        except requests.RequestException as e:
            raise SubtitleError(str(e))
        if file_resp.status_code != 200:
            raise SubtitleError(f'file link HTTP {file_resp.status_code}')
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(file_resp.content)
        return data.get('remaining')

    def search(self, lang: str, ranked: bool = False, **params) -> List[Dict]:
        """OpenSubtitles results in one language for API search params (query, tmdb_id, ...);
        `ranked`: best first, as auto-download picks, else in OpenSubtitles' order."""
        if not self.opensubtitles_api_key:
            raise SubtitleError('No OpenSubtitles API key set (Settings, API keys)')
        try:
            resp = requests.get(
                'https://api.opensubtitles.com/api/v1/subtitles',
                headers=self._os_headers(self._os_login()),
                params={'languages': self.OS_LANGUAGES.get(lang, lang), **params},
                timeout=30
            )
        except requests.RequestException as e:
            raise SubtitleError(str(e))
        if resp.status_code != 200:
            raise SubtitleError(f'search failed: HTTP {resp.status_code}')
        results = []
        data = [item.get('attributes') or {} for item in resp.json().get('data') or []]
        for attrs in sorted(data, key=self._os_score, reverse=True) if ranked else data:
            files = attrs.get('files') or []
            if not files:
                continue
            results.append({
                'file_id': files[0]['file_id'],
                'lang': (attrs.get('language') or lang).split('-')[0].lower(),
                'name': attrs.get('release') or files[0].get('file_name') or '',
                'downloads': attrs.get('download_count') or 0,
                'hearing_impaired': bool(attrs.get('hearing_impaired')),
                'machine_translated': bool(attrs.get('ai_translated') or attrs.get('machine_translated')),
            })
        return results

    def download(self, file_id: int, lang: str, store_directory: Path, video_stem: str) -> Tuple[Path, Optional[int]]:
        """Save an OpenSubtitles file as <video_stem>.os<file_id>.<lang>.vtt in the store.
        Returns the file and the downloads left today."""
        if not self.opensubtitles_api_key:
            raise SubtitleError('No OpenSubtitles API key set (Settings, API keys)')
        vtt = store_directory / f"{video_stem}.os{file_id}.{lang}.vtt"
        tmp = store_directory / f".{vtt.stem}.download.srt"
        try:
            remaining = self._os_download(file_id, tmp)
            if not self.convert_to_vtt(str(tmp), str(vtt)):
                raise SubtitleError('could not convert the subtitle to WebVTT')
        finally:
            tmp.unlink(missing_ok=True)
        return vtt, remaining

    def extract_embedded_subtitles_to_media_dir(self, video_path: str, media_directory: Path, streams: List[Dict]) -> List[Path]:
        """Extract embedded subtitles from video file into media directory as .vtt files.

        `streams` are the file's ffprobe subtitle streams, in file order.
        """
        extracted: List[Path] = []
        try:
            video_name = Path(video_path).stem
            for s_idx, stream in enumerate(streams):
                codec = (stream.get('codec_name') or '').lower()
                if codec and codec not in self.TEXT_SUBTITLE_CODECS:
                    continue

                language = (stream.get('tags', {}) or {}).get('language', 'und')
                language = self.normalize_language_code(language)
                out_name = f"{video_name}.{language}.vtt"
                out_path = media_directory / out_name
                if out_path.exists():
                    continue

                extract_cmd = [
                    'ffmpeg',
                    '-v', 'error',
                    '-i', video_path,
                    '-map', f'0:s:{s_idx}',
                    '-c:s', 'webvtt',
                    '-y',
                    str(out_path)
                ]
                extract_result = subprocess.run(extract_cmd, capture_output=True, text=True)
                if extract_result.returncode == 0 and out_path.exists():
                    extracted.append(out_path)
                elif extract_result.returncode != 0 and extract_result.stderr:
                    print(f"ffmpeg subtitle extract error for {video_path}: {extract_result.stderr.strip()}")
        except FileNotFoundError:
            print("ffmpeg not found. Install ffmpeg to enable embedded subtitle extraction.")
            return extracted
        except Exception:
            return extracted

        return extracted

    def ensure_subtitles_for_movie(self,
                                  media_directory: Path,
                                  store_directory: Path,
                                  video_files: List[str],
                                  title: str,
                                  year: Optional[int],
                                  tmdb_id: Optional[int],
                                  original_language: Optional[str],
                                  preferred_languages: List[str],
                                  embedded_languages: set) -> None:
        """Download missing subtitle languages from OpenSubtitles.

        Saves them into `store_directory` (Nerdflix's store) as WebVTT files
        named <video_basename>.<lang>.vtt; languages already present in the
        media folder, the store or embedded in the video are skipped.
        A search for the same missing languages is repeated at most once per
        `metadata.cache_duration`.
        """
        languages: List[str] = []
        if original_language:
            languages.append(original_language.lower())
        languages.append('en')
        for lang in preferred_languages or []:
            l = (lang or '').lower()
            if l and l not in languages:
                languages.append(l)

        video_base = Path(video_files[0]).stem if video_files else 'movie'

        # Determine which languages already exist
        existing_langs = set()
        for file_path in [*media_directory.iterdir(), *store_directory.iterdir()]:
            if not file_path.is_file():
                continue
            m = re.search(r'\.(?P<lang>[a-zA-Z]{2,3})\.(vtt|srt|ass|ssa|sub)$', file_path.name)
            if m:
                existing_langs.add(m.group('lang').lower())

        missing = [l for l in languages if l and l not in existing_langs | embedded_languages]
        if not missing:
            return

        if not self.opensubtitles_api_key:
            print("OPENSUBTITLES_API_KEY is not set; skipping OpenSubtitles downloads.")
            return

        # Marker file whose mtime records the last search for these languages
        marker = self.search_marker_dir / re.sub(r'[^\w-]', '_', f"{media_directory.name}_{'-'.join(missing)}")
        if marker.exists() and time.time() - marker.stat().st_mtime < self.search_retry_after:
            return
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()

        results = self._os_search(query=title, year=year, languages=missing, tmdb_id=tmdb_id)
        if not results:
            # Fallback: some titles are indexed with "YEAR - Title"
            if year:
                results = self._os_search(query=f"{year} - {title}", year=None, languages=missing, tmdb_id=tmdb_id)
        if not results:
            print(f"OpenSubtitles: no results for {title} ({year}) languages={missing}")
            return

        for lang in missing:
            file_id = self._os_pick_best_file_id(results, lang)
            if not file_id:
                print(f"OpenSubtitles: no file_id for {title} ({year}) lang={lang}")
                continue

            try:
                self.download(file_id, lang, store_directory, video_base)
            except SubtitleError as e:
                print(f"OpenSubtitles: download failed for {title} ({year}) lang={lang}: {e}")
    
    def process_subtitles(self, media_directory: Path, output_directory: Path) -> List[Dict[str, str]]:
        """Process all subtitles for a media item"""
        subtitles = self.detect_subtitles(media_directory)
        processed_subtitles = []
        
        # Create subtitles subdirectory
        subtitles_dir = output_directory / "subtitles"
        subtitles_dir.mkdir(exist_ok=True)
        
        for subtitle in subtitles:
            input_path = subtitle['path']
            subtitle_filename = Path(input_path).stem
            
            # Convert to VTT for web compatibility
            vtt_filename = f"{subtitle_filename}.vtt"
            vtt_path = subtitles_dir / vtt_filename
            
            if self.convert_to_vtt(input_path, str(vtt_path)):
                # Create relative URL path
                rel_path = vtt_path.relative_to(self.site_root)
                url_path = "/" + str(rel_path).replace(os.sep, "/")
                
                processed_subtitles.append({
                    'url': url_path,
                    'language': subtitle['language'],
                    'label': subtitle['label'],
                    'format': 'vtt',
                    'forced': subtitle['forced']
                })
        
        return processed_subtitles
    
    def extract_embedded_subtitles(self, video_path: str, output_directory: Path) -> List[Dict[str, str]]:
        """Extract embedded subtitles from video file"""
        extracted_subtitles = []
        
        try:
            # Use ffmpeg to get subtitle stream info
            cmd = [
                'ffprobe',
                '-v', 'error',
                '-select_streams', 's',
                '-show_entries', 'stream=index,codec_name,codec_long_name:stream_tags=language',
                '-of', 'json',
                video_path
            ]
            
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                return extracted_subtitles
            
            import json
            probe_data = json.loads(result.stdout)
            subtitle_streams = probe_data.get('streams', [])
            
            video_name = Path(video_path).stem
            subtitles_dir = output_directory / "subtitles"
            subtitles_dir.mkdir(exist_ok=True)
            
            for stream in subtitle_streams:
                index = stream['index']
                codec = stream['codec_name']
                language = stream.get('tags', {}).get('language', 'unknown')
                
                # Normalize language code
                language = self.normalize_language_code(language)
                label = self.create_subtitle_label(language, False)
                
                # Extract subtitle
                output_filename = f"{video_name}_stream{index}_{language}.vtt"
                output_path = subtitles_dir / output_filename
                
                extract_cmd = [
                    'ffmpeg',
                    '-i', video_path,
                    '-map', f'0:{index}',
                    '-c', 'webvtt',
                    '-y',
                    str(output_path)
                ]
                
                extract_result = subprocess.run(extract_cmd, capture_output=True, text=True)
                
                if extract_result.returncode == 0:
                    rel_path = output_path.relative_to(self.site_root)
                    url_path = "/" + str(rel_path).replace(os.sep, "/")
                    
                    extracted_subtitles.append({
                        'url': url_path,
                        'language': language,
                        'label': label,
                        'format': 'vtt',
                        'forced': False,
                        'embedded': True
                    })
        
        except Exception as e:
            print(f"Error extracting embedded subtitles from {video_path}: {e}")
        
        return extracted_subtitles
    
    def get_all_subtitles(self, media_directory: Path, video_files: List[str], output_directory: Path) -> List[Dict[str, str]]:
        """Get all subtitles for a media item (external + embedded)"""
        all_subtitles = []
        
        # Get external subtitles
        external_subtitles = self.process_subtitles(media_directory, output_directory)
        all_subtitles.extend(external_subtitles)
        
        # Extract embedded subtitles from video files
        for video_file in video_files:
            embedded_subtitles = self.extract_embedded_subtitles(video_file, output_directory)
            all_subtitles.extend(embedded_subtitles)
        
        # Remove duplicates based on language and label
        seen = set()
        unique_subtitles = []
        for subtitle in all_subtitles:
            key = (subtitle['language'], subtitle['label'])
            if key not in seen:
                seen.add(key)
                unique_subtitles.append(subtitle)
        
        return unique_subtitles
    
    def create_subtitle_manifest(self, subtitles: List[Dict[str, str]], output_path: str):
        """Create a subtitle manifest file"""
        import json
        
        manifest = {
            'subtitles': subtitles,
            'total_count': len(subtitles)
        }
        
        with open(output_path, 'w') as f:
            json.dump(manifest, f, indent=2)

if __name__ == "__main__":
    # Test subtitle detection
    manager = SubtitleManager()
    
    # Create test directory with some subtitle files
    test_dir = Path("test_subtitles")
    test_dir.mkdir(exist_ok=True)
    
    # Test subtitle detection
    subtitles = manager.detect_subtitles(test_dir)
    print(f"Found {len(subtitles)} subtitle files")
    for sub in subtitles:
        print(f"  {sub['filename']} - {sub['label']} ({sub['language']})")
