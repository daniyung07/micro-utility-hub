"""Application factory and extension initialization."""

import datetime

from flask import Flask, render_template
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

from .config import Config, resolve_database_uri

db = SQLAlchemy()
login_manager = LoginManager()
migrate = Migrate()
csrf = CSRFProtect()


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the Flask application instance."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config is not None:
        app.config.update(test_config)

    if 'SQLALCHEMY_DATABASE_URI' not in app.config:
        app.config['SQLALCHEMY_DATABASE_URI'] = resolve_database_uri(logger=app.logger)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message_category = 'info'
    migrate.init_app(app, db)
    csrf.init_app(app)

    from . import models  # noqa: F401 - ensure models are registered before create_all

    with app.app_context():
        db.create_all()

    @app.context_processor
    def inject_globals():
        return {'current_year': datetime.datetime.now(datetime.timezone.utc).year}

    register_blueprints(app)
    register_error_handlers(app)

    return app


def register_blueprints(app: Flask) -> None:
    """Register all feature blueprints with centralized URL prefixes."""
    from .blueprints.main.routes import main as main_bp
    from .blueprints.auth.routes import auth as auth_bp
    from .blueprints.blog.routes import blog as blog_bp
    from .blueprints.tasks.routes import tasks as tasks_bp
    from .blueprints.shortener.routes import short as shortener_bp
    from .blueprints.downloader.routes import downloader as downloader_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(blog_bp, url_prefix='/blog')
    app.register_blueprint(tasks_bp, url_prefix='/tasks')
    app.register_blueprint(shortener_bp, url_prefix='/links')
    app.register_blueprint(downloader_bp, url_prefix='/downloader')


def register_error_handlers(app: Flask) -> None:
    """Register clean HTML error pages for common HTTP error codes."""

    @app.errorhandler(404)
    def not_found_error(_error):
        return render_template(
            'error.html',
            title='Page Not Found',
            status_code=404,
            heading='Page Not Found',
            message="The page or resource you're looking for doesn't exist or was moved.",
        ), 404

    @app.errorhandler(500)
    def internal_error(_error):
        db.session.rollback()
        return render_template(
            'error.html',
            title='Server Error',
            status_code=500,
            heading='Something Went Wrong',
            message='An unexpected error occurred on the server. Please try again shortly.',
        ), 500


from .models import User  # noqa: E402


@login_manager.user_loader
def load_user(user_id):
    try:
        parsed_id = int(user_id)
    except (TypeError, ValueError):
        return None
    return db.session.get(User, parsed_id)