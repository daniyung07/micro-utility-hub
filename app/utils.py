"""Shared utility helpers for security, codes, filenames, and image handling."""

import base64
import io
import ipaddress
import os
import re
import secrets
import string
from urllib.parse import urljoin, urlparse

from flask import current_app, request
from PIL import Image

CHARACTERS = string.ascii_letters + string.digits
SHORT_CODE_LENGTH = 6
ALLOWED_IMAGE_EXTENSIONS = {
    'jpeg': '.jpg',
    'jpg': '.jpg',
    'webp': '.webp',
    'png': '.png',
}


def generate_short_code(length: int = SHORT_CODE_LENGTH) -> str:
    """Generate a cryptographically random alphanumeric short code."""
    return ''.join(secrets.choice(CHARACTERS) for _ in range(length))


def is_safe_url(target: str | None) -> bool:
    """Check that a redirect target stays on the same host with http/https."""
    if not target:
        return False
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc


def is_safe_http_url(url: str | None, *, allow_private_hosts: bool = True) -> bool:
    """Validate that a URL is well-formed http/https and optionally reject private/local hosts."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False

    if parsed.scheme not in ('http', 'https') or not parsed.netloc or not parsed.hostname:
        return False

    if not allow_private_hosts:
        hostname = parsed.hostname.lower()
        if hostname in ('localhost', '127.0.0.1', '::1', '0.0.0.0') or hostname.endswith('.local'):
            return False
        try:
            ip = ipaddress.ip_address(hostname)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        except ValueError:
            pass

    return True


def is_path_within(base_dir: str, target_path: str) -> bool:
    """Return True if target_path resolves strictly inside base_dir."""
    real_base = os.path.realpath(base_dir)
    real_target = os.path.realpath(target_path)
    try:
        return os.path.commonpath([real_base, real_target]) == real_base
    except ValueError:
        return False


def sanitize_filename(name: str | None, fallback: str = 'video', max_length: int = 60) -> str:
    """Convert arbitrary text into a safe, cross-platform filename stem."""
    if not name:
        return fallback
    cleaned = ''.join(c for c in name if c.isalnum() or c in (' ', '.', '_', '-'))
    cleaned = re.sub(r'\s+', ' ', cleaned).strip(' ._')
    cleaned = cleaned[:max_length].strip(' ._')
    return cleaned or fallback


def save_base64_picture(base64_data: str | None) -> str | None:
    """Decode a Base64 data URI image, resize it, and save it inside static/profile_pics."""
    if not base64_data:
        return None

    try:
        header, encoded = base64_data.split(',', 1)
        data = base64.b64decode(encoded, validate=True)

        header_lower = header.lower()
        file_ext = '.png'
        for token, ext in ALLOWED_IMAGE_EXTENSIONS.items():
            if token in header_lower:
                file_ext = ext
                break

        picture_fn = f"{secrets.token_hex(8)}{file_ext}"
        profile_dir = os.path.join(current_app.root_path, 'static', 'profile_pics')
        os.makedirs(profile_dir, exist_ok=True)
        picture_path = os.path.join(profile_dir, picture_fn)

        with Image.open(io.BytesIO(data)) as img:
            img.thumbnail((300, 300))
            if file_ext == '.jpg' and img.mode in ('RGBA', 'P', 'LA'):
                img = img.convert('RGB')
            img.save(picture_path)

        return picture_fn
    except Exception as exc:
        raise ValueError('Image processing failed. Ensure the file is a valid image format.') from exc


def delete_picture(old_picture_fn: str | None) -> None:
    """Safely delete a user profile picture inside static/profile_pics."""
    if not old_picture_fn or old_picture_fn == 'default.jpg':
        return

    safe_dir = os.path.join(current_app.root_path, 'static', 'profile_pics')
    old_picture_path = os.path.join(safe_dir, os.path.basename(old_picture_fn))

    if is_path_within(safe_dir, old_picture_path) and os.path.exists(old_picture_path):
        try:
            os.remove(old_picture_path)
        except OSError as exc:
            current_app.logger.warning(f"Could not delete old profile image {old_picture_fn}: {exc}")
