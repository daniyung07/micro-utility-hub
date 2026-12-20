"""Thread-safe media extraction, streaming, and file management service."""

import base64
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

import requests
import yt_dlp

from app.config import get_invidious_instances
from app.utils import is_path_within, is_safe_http_url, sanitize_filename

ALLOWED_MEDIA_EXTENSIONS = ('.mp4', '.mkv', '.webm', '.mp3', '.m4a')
TEMP_PART_SUFFIXES = ('.part', '.ytdl', '.temp', '.mp4.part', '.m4a.part', '.v.temp', '.a.temp')
VIDEO_ID_PATTERN = re.compile(r'(?:v=|/|embed/|shorts/)([0-9A-Za-z_-]{11})')
HTTP_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
}

_state_lock = threading.Lock()
_download_tasks: dict[str, dict[str, Any]] = {}
_stream_cache: dict[str, dict[str, Any]] = {}
_ffmpeg_dir_cache: str | None = None
_ffmpeg_checked = False


def reset_state() -> None:
    """Clear in-memory task and stream caches (primarily useful for testing)."""
    with _state_lock:
        _download_tasks.clear()
        _stream_cache.clear()


def _prune_expired_entries(ttl_seconds: int) -> None:
    """Drop stale stream cache and finished task records to bound memory usage."""
    cutoff = time.time() - ttl_seconds
    with _state_lock:
        expired_streams = [
            key for key, item in _stream_cache.items()
            if item.get('created_at', 0) < cutoff
        ]
        for key in expired_streams:
            _stream_cache.pop(key, None)

        expired_tasks = [
            key for key, task in _download_tasks.items()
            if task.get('status') in ('complete', 'error', 'cancelled')
            and task.get('updated_at', 0) < cutoff
        ]
        for key in expired_tasks:
            _download_tasks.pop(key, None)


def get_ffmpeg_dir() -> str | None:
    """Locate FFmpeg once, falling back to static-ffmpeg when available."""
    global _ffmpeg_dir_cache, _ffmpeg_checked
    if _ffmpeg_checked:
        return _ffmpeg_dir_cache

    ffmpeg_bin = shutil.which('ffmpeg')
    if not ffmpeg_bin:
        try:
            import static_ffmpeg

            static_ffmpeg.add_paths()
            ffmpeg_bin = shutil.which('ffmpeg')
        except Exception:
            ffmpeg_bin = None

    _ffmpeg_dir_cache = os.path.dirname(ffmpeg_bin) if ffmpeg_bin else None
    _ffmpeg_checked = True
    return _ffmpeg_dir_cache


def _describe_cookie_content(content: str) -> tuple[bool, int]:
    """Return (looks_like_netscape, cookie_line_count) without exposing secret values."""
    lines = [line for line in content.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    netscape_rows = [line for line in lines if line.count('\t') >= 6]
    return bool(netscape_rows), len(netscape_rows)


def get_cookie_file(app) -> str | None:
    """Resolve cookies from env vars or local files and return a writable copy for yt-dlp."""
    cookie_content = os.environ.get('YOUTUBE_COOKIES', '').strip()
    b64_content = os.environ.get('YOUTUBE_COOKIES_BASE64', '').strip()
    source = 'YOUTUBE_COOKIES'

    if b64_content and not cookie_content:
        source = 'YOUTUBE_COOKIES_BASE64'
        try:
            cookie_content = base64.b64decode(b64_content).decode('utf-8', errors='ignore').strip()
        except Exception as exc:
            app.logger.warning('Failed to decode YOUTUBE_COOKIES_BASE64: %s', type(exc).__name__)
            cookie_content = ''

    if cookie_content:
        valid, row_count = _describe_cookie_content(cookie_content)
        if not valid:
            app.logger.warning(
                'Cookie source %s is set (%d bytes) but does not look like valid Netscape format.',
                source,
                len(cookie_content),
            )
            return None
        cookie_path = os.path.join(tempfile.gettempdir(), 'micro_hub_yt_cookies.txt')
        with open(cookie_path, 'w', encoding='utf-8') as handle:
            if not cookie_content.lstrip().startswith('# Netscape HTTP Cookie File'):
                handle.write('# Netscape HTTP Cookie File\n')
            handle.write(cookie_content + '\n')
        try:
            os.chmod(cookie_path, 0o600)
        except OSError:
            pass
        app.logger.info('Using YouTube cookies from %s (%d entries).', source, row_count)
        return cookie_path

    candidate_paths = (
        os.path.join(app.instance_path, 'cookies.txt'),
        os.path.join(app.root_path, 'cookies.txt'),
        os.path.join(app.root_path, '..', 'cookies.txt'),
    )
    for path in candidate_paths:
        if os.path.isfile(path) and os.path.getsize(path) > 20:
            return os.path.abspath(path)
    return None


def is_youtube_url(url: str) -> bool:
    """Return True when the URL points to YouTube."""
    lower = url.lower()
    return 'youtube.com' in lower or 'youtu.be' in lower


def format_duration(seconds: int | float | None) -> str:
    """Format a duration in seconds as MM:SS or HH:MM:SS."""
    if not seconds or seconds <= 0:
        return ''
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f'{hours}:{minutes:02d}:{secs:02d}'
    return f'{minutes}:{secs:02d}'


def format_eta(seconds: float | None) -> str:
    """Format remaining seconds into a concise ETA string."""
    if seconds is None or seconds < 0:
        return ''
    total = int(seconds)
    minutes, secs = divmod(total, 60)
    return f'{minutes}m {secs:02d}s' if minutes else f'{secs}s'


def format_friendly_error(raw_error: str, *, is_youtube: bool = False, has_cookies: bool = False) -> str:
    """Convert raw yt-dlp/network errors into clear, actionable user messages."""
    lower = raw_error.lower()
    if 'confirm your age' in lower or ('age' in lower and 'restrict' in lower):
        return 'This video is age-restricted. Provide authenticated cookies via YOUTUBE_COOKIES_BASE64 to access it.'
    if 'not a bot' in lower or "sign in to confirm you're not" in lower or 'sign in to confirm you’re not' in lower:
        if has_cookies:
            return (
                'YouTube anti-bot restriction: YouTube still blocked this cloud server IP even though '
                'cookies are configured (your YOUTUBE_COOKIES_BASE64 may be expired or invalidated from '
                'another IP). Refresh YOUTUBE_COOKIES_BASE64 or add a residential PROXY_URL. '
                'TikTok, Facebook, and SoundCloud work without a proxy.'
            )
        return (
            'YouTube anti-bot restriction: YouTube blocks many cloud datacenter IPs. '
            'Configure PROXY_URL (or YOUTUBE_COOKIES_BASE64) in your environment variables '
            'to enable cloud YouTube downloads. Other platforms like TikTok, Facebook, and '
            'SoundCloud usually work without restrictions.'
        )
    if is_youtube and ('403' in lower or 'forbidden' in lower or 'downloaded file is empty' in lower):
        return (
            'YouTube blocked the media stream (HTTP 403 / empty stream) from this server IP. '
            'This typically happens on cloud datacenters requiring a residential PROXY_URL or '
            'YOUTUBE_COOKIES_BASE64. Running locally on a home connection or adding PROXY_URL resolves it.'
        )
    if 'private video' in lower:
        return 'This video is private and cannot be downloaded.'
    if 'video unavailable' in lower or 'removed' in lower:
        return 'This video is unavailable or has been removed.'
    if 'logged-in' in lower or 'empty media response' in lower or 'login required' in lower or 'cookies-from-browser' in lower:
        return (
            'This platform requires authentication or cookies to access this link. '
            'Verify the post is public, or configure account cookies on the server.'
        )
    if 'timed out' in lower:
        return 'Network stream timed out. Please retry or choose a lower resolution.'
    cleaned = raw_error.split(';')[0].replace('ERROR:', '').strip()
    return cleaned or 'Could not process this media URL.'


def get_base_ydl_opts(app) -> dict[str, Any]:
    """Build baseline yt-dlp options respecting proxy, cookies, JS runtime, and FFmpeg config."""
    opts: dict[str, Any] = {
        'quiet': True,
        'no_warnings': True,
        'noplaylist': True,
        'geo_bypass': True,
        'source_address': '0.0.0.0',
        'force_ipv4': True,
        'socket_timeout': 35,
        'retries': 10,
        'fragment_retries': 10,
        'file_access_retries': 5,
        'extractor_retries': 5,
        'continuedl': True,
        'http_chunk_size': 10 * 1024 * 1024,
    }

    if shutil.which('node'):
        opts['js_runtimes'] = {'node': {}}

    if app.config.get('YTDLP_NO_CHECK_CERTIFICATES'):
        opts['no_check_certificates'] = True

    proxy_url = app.config.get('PROXY_URL')
    if proxy_url:
        opts['proxy'] = proxy_url

    cookie_file = get_cookie_file(app)
    if cookie_file:
        opts['cookiefile'] = cookie_file

    ffmpeg_dir = get_ffmpeg_dir()
    if ffmpeg_dir:
        opts['ffmpeg_location'] = ffmpeg_dir

    return opts


def _build_proxies(app) -> dict[str, str] | None:
    proxy_url = app.config.get('PROXY_URL')
    if not proxy_url:
        return None
    return {'http': proxy_url, 'https': proxy_url}


def extract_youtube_fallback(url: str, app) -> dict[str, Any] | None:
    """Fallback metadata extractor via Invidious API mirrors when yt-dlp is blocked."""
    match = VIDEO_ID_PATTERN.search(url)
    if not match:
        return None
    video_id = match.group(1)
    proxies = _build_proxies(app)

    for instance in get_invidious_instances():
        try:
            resp = requests.get(
                f'{instance}/api/v1/videos/{video_id}',
                headers=HTTP_HEADERS,
                proxies=proxies,
                timeout=3,
            )
            if resp.status_code != 200 or 'json' not in resp.headers.get('content-type', '').lower():
                continue

            payload = resp.json()
            title = payload.get('title') or f'YouTube_{video_id}'
            adaptive = payload.get('adaptiveFormats') or []
            progressive = payload.get('formatStreams') or []

            best_audio_url = None
            for stream in adaptive:
                stream_type = stream.get('type', '')
                stream_url = stream.get('url')
                if 'audio' in stream_type and 'mp4' in stream_type and is_safe_http_url(stream_url, allow_private_hosts=False):
                    best_audio_url = stream_url
                    break
            if not best_audio_url:
                for stream in adaptive:
                    stream_url = stream.get('url')
                    if 'audio' in stream.get('type', '') and is_safe_http_url(stream_url, allow_private_hosts=False):
                        best_audio_url = stream_url
                        break

            formats = []
            for stream in progressive:
                stream_url = stream.get('url')
                if not is_safe_http_url(stream_url, allow_private_hosts=False):
                    continue
                res = stream.get('resolution', '360p')
                digits = re.sub(r'\D', '', res)
                formats.append({
                    'format_id': f'inv_prog_{res}',
                    'resolution': f'{res} (Progressive MP4)',
                    'height': int(digits) if digits else 360,
                    'ext': stream.get('container', 'mp4'),
                    'url': stream_url,
                    'audio_url': None,
                    'filesize': 0,
                    'has_audio': True,
                })

            for stream in adaptive:
                stream_type = stream.get('type', '')
                stream_url = stream.get('url')
                if 'video' not in stream_type or 'mp4' not in stream_type:
                    continue
                if not is_safe_http_url(stream_url, allow_private_hosts=False):
                    continue
                quality_label = stream.get('qualityLabel', '')
                digits = re.sub(r'\D', '', quality_label)
                clen = stream.get('clen')
                formats.append({
                    'format_id': f'inv_adapt_{quality_label}',
                    'resolution': f'{quality_label} (HD MP4)',
                    'height': int(digits) if digits else 720,
                    'ext': stream.get('container', 'mp4'),
                    'url': stream_url,
                    'audio_url': best_audio_url,
                    'filesize': int(clen) if str(clen or '').isdigit() else 0,
                    'has_audio': bool(best_audio_url),
                })

            if formats:
                thumbs = payload.get('videoThumbnails') or []
                thumb_url = thumbs[0].get('url') if thumbs else None
                return {
                    'id': video_id,
                    'title': title,
                    'uploader': payload.get('author') or '',
                    'duration': payload.get('lengthSeconds'),
                    'thumbnail': thumb_url if is_safe_http_url(thumb_url, allow_private_hosts=False) else None,
                    'formats': formats,
                    'from_fallback': True,
                }
        except Exception:
            continue
    return None


def _extract_with_yt_dlp(url: str, app) -> dict[str, Any]:
    """Extract media metadata using yt-dlp with multi-tier YouTube client fallbacks."""
    base_opts = get_base_ydl_opts(app)
    base_opts['skip_download'] = True

    if not is_youtube_url(url):
        with yt_dlp.YoutubeDL(base_opts) as ydl:
            data = ydl.extract_info(url, download=False)
        if not data:
            raise ValueError('Could not retrieve video information.')
        return data

    has_cookies = bool(base_opts.get('cookiefile'))
    if has_cookies:
        client_tiers: list[tuple[dict[str, Any] | None, bool]] = [
            (None, True),
            ({'player_client': ['web_embedded', 'mweb', 'web']}, True),
            ({'player_client': ['tv_embedded', 'web']}, True),
            ({'player_client': ['android_vr', 'android']}, False),
            ({'player_client': ['android_sdkless', 'android_vr']}, False),
        ]
    else:
        client_tiers = [
            (None, False),
            ({'player_client': ['android_vr', 'android']}, False),
            ({'player_client': ['android_sdkless', 'android_vr', 'android'], 'player_skip': ['webpage', 'web']}, False),
            ({'player_client': ['android'], 'player_skip': ['webpage', 'web']}, False),
        ]

    last_error: Exception | None = None
    for tier, use_cookies in client_tiers:
        opts = dict(base_opts)
        if not use_cookies:
            opts.pop('cookiefile', None)
        if tier is not None:
            opts['extractor_args'] = {'youtube': tier}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                data = ydl.extract_info(url, download=False)
            if data and (data.get('formats') or data.get('url')):
                return data
        except Exception as exc:
            last_error = exc
            app.logger.warning(
                'YouTube extraction tier %s (cookies=%s) failed: %s',
                tier or 'default',
                use_cookies,
                exc,
            )

    fallback = extract_youtube_fallback(url, app)
    if fallback:
        return fallback

    if last_error:
        raise last_error
    raise ValueError('Could not retrieve video information.')


def _register_stream_option(
    *,
    user_id: int,
    source_url: str,
    title: str,
    format_id: str,
    ext: str,
    label: str,
    size_mb: float = 0,
    video_url: str | None = None,
    audio_url: str | None = None,
    is_audio: bool = False,
    from_fallback: bool = False,
    has_audio: bool = True,
) -> dict[str, Any]:
    """Store vetted download metadata server-side and return UI option payload."""
    task_key = f'dl_{secrets.token_urlsafe(12)}'
    entry = {
        'user_id': user_id,
        'source_url': source_url,
        'title': title,
        'format_id': format_id,
        'ext': ext,
        'video_url': video_url if is_safe_http_url(video_url, allow_private_hosts=False) else None,
        'audio_url': audio_url if is_safe_http_url(audio_url, allow_private_hosts=False) else None,
        'is_audio': is_audio,
        'from_fallback': from_fallback,
        'has_audio': has_audio,
        'created_at': time.time(),
    }
    with _state_lock:
        _stream_cache[task_key] = entry

    return {
        'task_key': task_key,
        'resolution': label,
        'ext': ext,
        'size_mb': size_mb,
        'is_audio': is_audio,
    }


def fetch_media_options(url: str, user_id: int, app) -> dict[str, Any]:
    """Fetch metadata and register downloadable video/audio options for a user."""
    _prune_expired_entries(app.config.get('DOWNLOAD_TASK_TTL_SECONDS', 3600))

    if not is_safe_http_url(url, allow_private_hosts=False):
        raise ValueError('Please enter a valid public http:// or https:// media URL.')

    data = _extract_with_yt_dlp(url, app)
    title = data.get('title') or 'Downloaded Video'
    from_fallback = bool(data.get('from_fallback'))
    formats = data.get('formats') or ([data] if data.get('url') else [])

    candidates = [
        stream for stream in formats
        if stream.get('ext') != 'mhtml'
        and (
            stream.get('vcodec') not in (None, 'none')
            or stream.get('height')
            or stream.get('ext') in ('mp4', 'webm', 'mkv')
        )
    ]
    candidates.sort(
        key=lambda item: (item.get('height') or 0, item.get('tbr') or 0, item.get('filesize') or 0),
        reverse=True,
    )

    options: list[dict[str, Any]] = []
    if candidates:
        top = candidates[0]
        top_url = top.get('url') if (from_fallback or top.get('acodec') not in (None, 'none')) else None
        options.append(
            _register_stream_option(
                user_id=user_id,
                source_url=url,
                title=title,
                format_id='best',
                ext='mp4',
                label='Best Available Quality (MP4)',
                video_url=top_url,
                audio_url=top.get('audio_url') if from_fallback else None,
                from_fallback=from_fallback,
            )
        )

    audio_ext = 'mp3' if get_ffmpeg_dir() else 'm4a'
    options.append(
        _register_stream_option(
            user_id=user_id,
            source_url=url,
            title=title,
            format_id='audio',
            ext=audio_ext,
            label=f'Audio Only ({audio_ext.upper()})',
            is_audio=True,
        )
    )

    seen_labels: set[str] = set()
    for stream in candidates:
        format_id = str(stream.get('format_id', 'best'))
        height = stream.get('height')
        resolution = (
            stream.get('resolution')
            or stream.get('format_note')
            or (f'{height}p' if height else 'Standard Quality')
        )
        ext = stream.get('ext') or 'mp4'
        has_audio = bool(stream.get('has_audio')) or stream.get('acodec') not in (None, 'none')
        label_suffix = '' if has_audio else ' - Video+Auto Audio'
        label = f'{resolution} ({ext.upper()}){label_suffix}'

        if label in seen_labels:
            continue
        seen_labels.add(label)

        raw_size = stream.get('filesize') or stream.get('filesize_approx') or 0
        size_mb = round(raw_size / (1024 * 1024), 2) if raw_size else 0

        # Only cache direct URL when it is a self-contained progressive stream or Invidious pair.
        direct_video_url = stream.get('url') if (from_fallback or has_audio) else None
        direct_audio_url = stream.get('audio_url') if from_fallback else None

        options.append(
            _register_stream_option(
                user_id=user_id,
                source_url=url,
                title=title,
                format_id=format_id,
                ext='mp4' if (not has_audio and get_ffmpeg_dir()) else ext,
                label=label,
                size_mb=size_mb,
                video_url=direct_video_url,
                audio_url=direct_audio_url,
                from_fallback=from_fallback,
                has_audio=has_audio,
            )
        )

    thumbnail = data.get('thumbnail')
    return {
        'title': title,
        'uploader': data.get('uploader') or data.get('channel') or '',
        'duration_str': format_duration(data.get('duration')),
        'thumbnail': thumbnail if is_safe_http_url(thumbnail, allow_private_hosts=False) else None,
        'options': options,
    }


def user_download_dir(app, user_id: int) -> str:
    """Return the per-user download storage directory."""
    return os.path.join(app.instance_path, 'downloads', str(int(user_id)))


def safe_user_file_path(app, user_id: int, filename: str) -> str | None:
    """Resolve filename strictly inside the user's download directory or return None."""
    if not filename or '/' in filename or '\\' in filename or '\x00' in filename or filename in ('.', '..'):
        return None
    base_dir = user_download_dir(app, user_id)
    target = os.path.join(base_dir, filename)
    if not is_path_within(base_dir, target):
        return None
    return target


def list_user_files(app, user_id: int) -> list[dict[str, Any]]:
    """Return metadata for media files saved by a user, sorted newest first."""
    directory = user_download_dir(app, user_id)
    if not os.path.isdir(directory):
        return []

    files: list[dict[str, Any]] = []
    for name in os.listdir(directory):
        if not name.lower().endswith(ALLOWED_MEDIA_EXTENSIONS):
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        try:
            stat = os.stat(path)
            files.append({
                'name': name,
                'size_mb': round(stat.st_size / (1024 * 1024), 2),
                'mtime': stat.st_mtime,
                'is_audio': name.lower().endswith(('.mp3', '.m4a')),
            })
        except OSError:
            continue

    files.sort(key=lambda item: item['mtime'], reverse=True)
    return files


def cleanup_partial_files(filepath: str | None) -> None:
    """Delete partial and temporary artifacts left by aborted downloads."""
    if not filepath:
        return
    base_no_ext, _ = os.path.splitext(filepath)
    parent_dir = os.path.dirname(filepath)
    if os.path.isdir(parent_dir):
        for fname in os.listdir(parent_dir):
            fpath = os.path.join(parent_dir, fname)
            if fpath.startswith(base_no_ext) and fname.endswith(TEMP_PART_SUFFIXES):
                try:
                    os.remove(fpath)
                except OSError:
                    pass
    if os.path.exists(filepath):
        try:
            os.remove(filepath)
        except OSError:
            pass


def _update_task(task_key: str, **fields: Any) -> dict[str, Any] | None:
    with _state_lock:
        task = _download_tasks.get(task_key)
        if not task:
            return None
        task.update(fields)
        task['updated_at'] = time.time()
        return dict(task)


def _is_cancelled(task_key: str) -> bool:
    with _state_lock:
        task = _download_tasks.get(task_key)
        return bool(task and task.get('cancel_requested'))


def _stream_to_file(
    stream_url: str,
    dest_path: str,
    task_key: str,
    proxies: dict[str, str] | None,
    pct_start: int,
    pct_end: int,
    label: str = '',
) -> None:
    """Stream an HTTP media URL to disk while reporting live progress."""
    if not is_safe_http_url(stream_url, allow_private_hosts=False):
        raise ValueError('Refused unsafe media stream URL.')

    t0 = time.time()
    with requests.get(
        stream_url,
        headers=HTTP_HEADERS,
        proxies=proxies,
        stream=True,
        timeout=35,
    ) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get('content-length') or 0)
        downloaded = 0
        span = max(pct_end - pct_start, 1)

        with open(dest_path, 'wb') as handle:
            for chunk in resp.iter_content(chunk_size=256 * 1024):
                if _is_cancelled(task_key):
                    raise InterruptedError('Download cancelled by user.')
                if not chunk:
                    continue
                handle.write(chunk)
                downloaded += len(chunk)
                elapsed = max(time.time() - t0, 0.1)
                rate_bytes = downloaded / elapsed
                speed_str = f'{rate_bytes / (1024 * 1024):.1f} MB/s{label}'

                progress = pct_start
                eta_str = ''
                if total > 0:
                    ratio = min(downloaded / total, 1.0)
                    progress = min(max(pct_start + int(ratio * span), pct_start), pct_end)
                    remaining = max(total - downloaded, 0) / max(rate_bytes, 1.0)
                    eta_str = format_eta(remaining)

                _update_task(
                    task_key,
                    status='downloading',
                    progress=progress,
                    speed_str=speed_str,
                    eta_str=eta_str,
                )


def _download_direct_stream(
    video_url: str,
    audio_url: str | None,
    filepath: str,
    task_key: str,
    app,
) -> str:
    """Download a direct progressive or adaptive stream pair and mux via FFmpeg."""
    proxies = _build_proxies(app)
    _update_task(task_key, status='downloading', speed_str='Connecting...', progress=1, eta_str='')

    if not audio_url:
        _stream_to_file(video_url, filepath, task_key, proxies, 1, 99)
        return filepath

    temp_v = f'{filepath}.v.temp'
    temp_a = f'{filepath}.a.temp'
    try:
        _stream_to_file(video_url, temp_v, task_key, proxies, 1, 70, label=' (Video)')
        _stream_to_file(audio_url, temp_a, task_key, proxies, 70, 95, label=' (Audio)')

        _update_task(
            task_key,
            status='merging',
            speed_str='Merging video and audio...',
            eta_str='Almost done',
            progress=98,
        )
        ffmpeg_dir = get_ffmpeg_dir()
        ffmpeg_cmd = os.path.join(ffmpeg_dir, 'ffmpeg') if ffmpeg_dir else (shutil.which('ffmpeg') or 'ffmpeg')
        result = subprocess.run(
            [ffmpeg_cmd, '-y', '-i', temp_v, '-i', temp_a, '-c:v', 'copy', '-c:a', 'aac', filepath],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=180,
            check=False,
        )
        if result.returncode != 0:
            shutil.copyfile(temp_v, filepath)
        return filepath
    finally:
        for temp_path in (temp_v, temp_a):
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass


def _select_format_string(source_url: str, format_id: str, is_audio: bool, has_ffmpeg: bool) -> str:
    """Choose the safest yt-dlp format selector for the target platform and mode."""
    if is_audio:
        return 'bestaudio[ext=m4a]/bestaudio/best'

    if is_youtube_url(source_url):
        if format_id == 'best':
            if has_ffmpeg:
                return 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/18/best'
            return 'best[ext=mp4]/18/best'
        if has_ffmpeg:
            return f'{format_id}+bestaudio[ext=m4a]/{format_id}+bestaudio/{format_id}/best[ext=mp4]/best'
        return f'{format_id}/best[ext=mp4]/best'

    if has_ffmpeg:
        if format_id == 'best':
            return 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best'
        return f'{format_id}+bestaudio/best[ext=mp4]/{format_id}/best'

    if format_id == 'best':
        return 'best[ext=mp4]/best'
    return f'{format_id}/best[ext=mp4]/best'


def _resolve_output_filepath(expected_path: str) -> str:
    """Locate the actual output file when yt-dlp adjusts its extension after merging."""
    if os.path.exists(expected_path):
        return expected_path

    base_no_ext, _ = os.path.splitext(expected_path)
    parent_dir = os.path.dirname(expected_path)
    if os.path.isdir(parent_dir):
        candidates = [
            os.path.join(parent_dir, fname)
            for fname in os.listdir(parent_dir)
            if os.path.join(parent_dir, fname).startswith(base_no_ext)
            and fname.lower().endswith(ALLOWED_MEDIA_EXTENSIONS)
        ]
        if candidates:
            candidates.sort(key=os.path.getmtime, reverse=True)
            return candidates[0]
    return expected_path


def _download_worker(app, task_key: str, stream_entry: dict[str, Any], filepath: str) -> None:
    """Background worker that executes direct stream or yt-dlp downloads."""
    with app.app_context():
        source_url = stream_entry['source_url']
        format_id = stream_entry['format_id']
        is_audio = bool(stream_entry.get('is_audio'))
        video_url = stream_entry.get('video_url')
        audio_url = stream_entry.get('audio_url')
        has_ffmpeg = bool(get_ffmpeg_dir())

        # Attempt cached direct stream first for speed & Invidious compatibility.
        # Skip TikTok direct URLs because TikTok CDN rejects bare HTTP clients with 403.
        if video_url and not is_audio and 'tiktok.com' not in source_url.lower():
            try:
                app.logger.info('Starting direct stream download for %s', task_key)
                actual_path = _download_direct_stream(video_url, audio_url, filepath, task_key, app)
                _update_task(
                    task_key,
                    filepath=actual_path,
                    download_name=os.path.basename(actual_path),
                    status='complete',
                    progress=100,
                    speed_str='Complete',
                    eta_str='Done',
                )
                return
            except InterruptedError:
                cleanup_partial_files(filepath)
                _update_task(task_key, status='cancelled', speed_str='Cancelled', eta_str='')
                return
            except Exception as direct_err:
                app.logger.warning('Direct stream failed for %s (%s); falling back to yt-dlp', task_key, direct_err)
                cleanup_partial_files(filepath)

        def progress_hook(data: dict[str, Any]) -> None:
            if _is_cancelled(task_key):
                raise InterruptedError('Download cancelled by user.')
            status = data.get('status')
            if status == 'downloading':
                downloaded = data.get('downloaded_bytes') or 0
                total = data.get('total_bytes') or data.get('total_bytes_estimate') or 0
                if total > 0:
                    percent = int((downloaded / total) * 100)
                else:
                    match = re.search(r'([\d.]+)', data.get('_percent_str', '0%'))
                    percent = int(float(match.group(1))) if match else 0
                _update_task(
                    task_key,
                    status='downloading',
                    progress=min(max(percent, 0), 98),
                    speed_str=(data.get('_speed_str') or '').strip() or 'Downloading...',
                    eta_str=(data.get('_eta_str') or '').strip(),
                )
            elif status == 'finished':
                _update_task(
                    task_key,
                    status='merging',
                    progress=99,
                    speed_str='Finalizing and merging...',
                    eta_str='Almost done',
                )

        ydl_opts = get_base_ydl_opts(app)
        ydl_opts.update({
            'format': _select_format_string(source_url, format_id, is_audio, has_ffmpeg),
            'outtmpl': filepath if is_audio and not has_ffmpeg else f'{os.path.splitext(filepath)[0]}.%(ext)s',
            'progress_hooks': [progress_hook],
            'buffersize': 1024 * 1024,
        })
        if is_audio and has_ffmpeg:
            ydl_opts['postprocessors'] = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '192',
            }]
        elif not is_audio and has_ffmpeg:
            ydl_opts['merge_output_format'] = 'mp4'

        try:
            app.logger.info('Starting yt-dlp download for %s (%s)', task_key, ydl_opts['format'])
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([source_url])

            if _is_cancelled(task_key):
                raise InterruptedError('Download cancelled by user.')

            actual_path = _resolve_output_filepath(filepath)
            if not os.path.exists(actual_path):
                raise FileNotFoundError('Download finished, but output file could not be located on the server.')

            _update_task(
                task_key,
                filepath=actual_path,
                download_name=os.path.basename(actual_path),
                status='complete',
                progress=100,
                speed_str='Complete',
                eta_str='Done',
            )
        except InterruptedError:
            cleanup_partial_files(filepath)
            _update_task(task_key, status='cancelled', speed_str='Cancelled', eta_str='')
        except Exception as exc:
            app.logger.error('Download failed for %s: %s', task_key, exc)
            cleanup_partial_files(filepath)
            _update_task(
                task_key,
                status='error',
                error_message=format_friendly_error(str(exc), is_youtube=is_youtube_url(source_url)),
                speed_str='Error',
                eta_str='',
            )


def start_download_task(app, task_key: str, user_id: int) -> tuple[dict[str, Any], int]:
    """Validate ownership of a cached stream option and start its download thread."""
    with _state_lock:
        existing = _download_tasks.get(task_key)
        if existing:
            if existing['user_id'] != user_id:
                return {'status': 'error', 'message': 'Unauthorized task access.'}, 403
            if existing['status'] in ('starting', 'downloading', 'merging'):
                return {'status': 'already_running', 'progress': existing['progress']}, 200

        stream_entry = _stream_cache.get(task_key)
        if not stream_entry:
            return {'status': 'error', 'message': 'Download link expired. Please fetch the video again.'}, 404
        if stream_entry['user_id'] != user_id:
            return {'status': 'error', 'message': 'Unauthorized stream access.'}, 403

        safe_title = sanitize_filename(stream_entry['title'], fallback='media')
        ext = stream_entry.get('ext') or ('mp3' if stream_entry.get('is_audio') else 'mp4')
        fmt_tag = '' if stream_entry['format_id'] in ('best', 'audio') else f"_{sanitize_filename(stream_entry['format_id'], 'fmt', 16)}"
        filename = f'{safe_title}{fmt_tag}.{ext}'

        download_dir = user_download_dir(app, user_id)
        os.makedirs(download_dir, exist_ok=True)
        filepath = os.path.join(download_dir, filename)

        now = time.time()
        _download_tasks[task_key] = {
            'user_id': user_id,
            'progress': 0,
            'status': 'starting',
            'cancel_requested': False,
            'error_message': None,
            'speed_str': 'Starting...',
            'eta_str': '',
            'filepath': None,
            'download_name': filename,
            'updated_at': now,
        }

    real_app = app._get_current_object() if hasattr(app, '_get_current_object') else app
    thread = threading.Thread(
        target=_download_worker,
        args=(real_app, task_key, dict(stream_entry), filepath),
        daemon=True,
    )
    thread.start()
    return {'status': 'started', 'task_key': task_key}, 200


def get_task_for_user(task_key: str, user_id: int) -> dict[str, Any] | None:
    """Return a copy of the download task if owned by user_id, else None."""
    with _state_lock:
        task = _download_tasks.get(task_key)
        if not task or task['user_id'] != user_id:
            return None
        return dict(task)


def request_task_cancel(task_key: str, user_id: int) -> tuple[dict[str, Any], int]:
    """Signal cancellation for an active task owned by user_id."""
    with _state_lock:
        task = _download_tasks.get(task_key)
        if not task or task['user_id'] != user_id:
            return {'status': 'not_found'}, 404
        if task.get('status') in ('starting', 'downloading', 'merging'):
            task['cancel_requested'] = True
            task['updated_at'] = time.time()
            return {'status': 'cancel_requested'}, 200
        return {'status': task.get('status', 'unknown')}, 200
