"""Database models for Micro-Utility Hub."""

import datetime

from flask import current_app
from flask_login import UserMixin
from itsdangerous import URLSafeTimedSerializer as Serializer
from werkzeug.security import check_password_hash, generate_password_hash

from app import db


def utc_now() -> datetime.datetime:
    """Return current UTC time as a naive datetime compatible with existing columns."""
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


class User(db.Model, UserMixin):
    __tablename__ = 'user'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(20), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(150), nullable=False)
    image_file = db.Column(db.String(30), nullable=False, default='default.jpg')
    country = db.Column(db.String(50), nullable=True)
    state = db.Column(db.String(50), nullable=True)

    posts = db.relationship('Post', backref='post_author', lazy=True, cascade='all, delete-orphan')
    tasks = db.relationship('Task', backref='task_owner', lazy=True, cascade='all, delete-orphan')
    short_links = db.relationship('ShortLink', backref='link_creator', lazy=True, cascade='all, delete-orphan')

    def set_password(self, password: str) -> None:
        """Hash and store the user's password using pbkdf2:sha256 (fits String(150))."""
        self.password_hash = generate_password_hash(password, method='pbkdf2:sha256')

    def check_password(self, password: str) -> bool:
        """Verify a plaintext password against the stored hash."""
        return check_password_hash(self.password_hash, password)

    def get_reset_token(self) -> str:
        """Generate a signed password reset token."""
        serializer = Serializer(current_app.config['SECRET_KEY'])
        return serializer.dumps({'user_id': self.id})

    @staticmethod
    def verify_reset_token(token: str, expires_sec: int = 1800):
        """Verify a reset token and return the corresponding User, or None."""
        serializer = Serializer(current_app.config['SECRET_KEY'])
        try:
            user_id = serializer.loads(token, max_age=expires_sec)['user_id']
        except Exception:
            return None
        return db.session.get(User, user_id)

    def __repr__(self) -> str:
        return f"<User {self.username}>"


class Post(db.Model):
    __tablename__ = 'post'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    content = db.Column(db.Text, nullable=False)
    date_posted = db.Column(db.DateTime, nullable=False, default=utc_now, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    def __repr__(self) -> str:
        return f"<Post {self.title}>"


class Task(db.Model):
    __tablename__ = 'task'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    content = db.Column(db.Text, nullable=False)
    date_posted = db.Column(db.DateTime, nullable=False, default=utc_now, index=True)
    completed = db.Column(db.Boolean, nullable=False, default=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    def __repr__(self) -> str:
        return f"<Task {self.title} (User: {self.user_id})>"


class ShortLink(db.Model):
    __tablename__ = 'short_link'

    id = db.Column(db.Integer, primary_key=True)
    url = db.Column(db.String(2048), nullable=False)
    short_url = db.Column(db.String(10), nullable=False, unique=True, index=True)
    clicks = db.Column(db.Integer, nullable=False, default=0)
    date_created = db.Column(db.DateTime, nullable=True, default=utc_now, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

    def __repr__(self) -> str:
        return f"<ShortLink {self.short_url} -> {self.url[:30]}>"