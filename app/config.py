"""Centralized application configuration."""

import os
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
load_dotenv(os.path.join(BASE_DIR, '.env'))

DEFAULT_SQLITE_URI = 'sqlite:///data.db'

DEFAULT_INVIDIOUS_INSTANCES = (
    'https://invidious.f5.si',
    'https://inv.vern.cc',
    'https://invidious.protokolla.fi',
    'https://yewtu.be',
    'https://invidious.privacydev.net',
)


def normalize_database_url(raw_url: str | None) -> str:
    """Normalize Heroku/Render postgres:// URLs for SQLAlchemy 2.0 compatibility."""
    db_url = (raw_url or DEFAULT_SQLITE_URI).strip()
    if db_url.startswith('postgres://'):
        db_url = db_url.replace('postgres://', 'postgresql://', 1)
    return db_url


def resolve_database_uri(logger=None) -> str:
    """Return a reachable SQLAlchemy URI, falling back to local SQLite if remote DB fails."""
    db_url = normalize_database_url(os.environ.get('DATABASE_URL'))
    if db_url.startswith('sqlite:'):
        return db_url

    try:
        from sqlalchemy import create_engine

        connect_args = {'connect_timeout': 5} if db_url.startswith('postgresql') else {}
        test_engine = create_engine(db_url, connect_args=connect_args, pool_pre_ping=True)
        with test_engine.connect():
            pass
        test_engine.dispose()
        return db_url
    except Exception as exc:
        if logger:
            logger.warning(f"DATABASE_URL is unreachable ({exc}). Falling back to local SQLite.")
        return DEFAULT_SQLITE_URI


def get_invidious_instances() -> list[str]:
    """Load Invidious mirror list from env var or defaults."""
    configured = os.environ.get('INVIDIOUS_INSTANCES', '').strip()
    if not configured:
        return list(DEFAULT_INVIDIOUS_INSTANCES)
    return [item.strip().rstrip('/') for item in configured.split(',') if item.strip()]


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'default-dev-key')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    MAX_CONTENT_LENGTH = int(os.environ.get('MAX_CONTENT_LENGTH_BYTES', 16 * 1024 * 1024))
    PROXY_URL = os.environ.get('PROXY_URL', '').strip() or None
    YTDLP_NO_CHECK_CERTIFICATES = os.environ.get('YTDLP_NO_CHECK_CERTIFICATES', 'false').lower() in (
        '1', 'true', 'yes'
    )
    DOWNLOAD_TASK_TTL_SECONDS = int(os.environ.get('DOWNLOAD_TASK_TTL_SECONDS', 3600))
