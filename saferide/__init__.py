import logging
import os
import secrets

from dotenv import load_dotenv
from flask import Flask, render_template, request
from flask_wtf.csrf import CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix

from .extensions import bcrypt, csrf, db, limiter, login_manager, migrate
from .utils import bd_time, money

load_dotenv()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


def _database_uri():
    uri = os.environ.get('DATABASE_URL') or 'sqlite:///saferide.db'
    # Render and Heroku hand out postgres:// URLs, which SQLAlchemy 2 rejects.
    # Name the driver: SQLAlchemy 2.1 otherwise looks for psycopg 3, which is not installed.
    for prefix in ('postgres://', 'postgresql://'):
        if uri.startswith(prefix):
            uri = 'postgresql+psycopg2://' + uri[len(prefix):]
    return uri


def create_app(config=None):
    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, 'templates'),
        static_folder=os.path.join(BASE_DIR, 'static'),
        instance_path=os.path.join(BASE_DIR, 'instance'),
    )
    debug = _env_bool('FLASK_DEBUG')
    app.config.update(
        DEBUG=debug,
        SQLALCHEMY_DATABASE_URI=_database_uri(),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={'pool_pre_ping': True},
        SECRET_KEY=os.environ.get('SECRET_KEY') or None,
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=not debug,
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SAMESITE='Lax',
        REMEMBER_COOKIE_SECURE=not debug,
        RATELIMIT_STORAGE_URI=os.environ.get('RATELIMIT_STORAGE_URI') or 'memory://',
        RATELIMIT_HEADERS_ENABLED=True,
        PROXY_COUNT=int(os.environ.get('PROXY_COUNT') or '1'),
        ADMIN_EMAILS={e.strip().lower() for e in os.environ.get('ADMIN_EMAILS', '').split(',') if e.strip()},
        ALLOW_DEMO_OTP=_env_bool('ALLOW_DEMO_OTP'),
        BREVO_API_KEY=os.environ.get('BREVO_API_KEY'),
        RESEND_API_KEY=os.environ.get('RESEND_API_KEY'),
        MAIL_FROM=os.environ.get('MAIL_FROM') or 'SafeRide <onboarding@resend.dev>',
        GMAIL_ADDRESS=os.environ.get('GMAIL_ADDRESS'),
        GMAIL_APP_PASSWORD=os.environ.get('GMAIL_APP_PASSWORD'),
        MAIL_BACKEND=os.environ.get('MAIL_BACKEND', 'auto'),
        # Rough fare guide shown when logging a trip: base + per km. Not a tariff; set to local rates.
        FARE_BASE_BDT=float(os.environ.get('FARE_BASE_BDT') or 30),
        FARE_PER_KM_BDT=float(os.environ.get('FARE_PER_KM_BDT') or 15),
        AUTO_MIGRATE=True,
        OVERDUE_CHECK_SECONDS=60,
        # Hosts the app answers for; links in emails are built from the request host.
        TRUSTED_HOSTS=[h.strip() for h in os.environ.get('TRUSTED_HOSTS', '').split(',') if h.strip()] or None,
    )
    if config:
        app.config.update(config)

    if not app.config['SECRET_KEY']:
        # Never fall back to a guessable key: sessions signed with it could be forged.
        app.config['SECRET_KEY'] = secrets.token_hex(32)
        app.logger.warning('SECRET_KEY is not set; using a random key, so sessions reset on every restart.')

    if app.config['PROXY_COUNT'] > 0:
        n = app.config['PROXY_COUNT']
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=n, x_proto=n, x_host=n)

    db.init_app(app)
    bcrypt.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(BASE_DIR, 'migrations'), render_as_batch=True)

    from . import models  # noqa: F401
    from .routes import register_blueprints
    register_blueprints(app)

    app.jinja_env.filters['bdtime'] = bd_time
    app.jinja_env.filters['money'] = money

    _register_security(app)
    _register_errors(app)
    from . import safety
    safety.register(app)

    if app.config['AUTO_MIGRATE']:
        with app.app_context():
            _upgrade_database(app)
    return app


def _upgrade_database(app):
    """Bring the schema up to date on start, so a deploy needs no manual step."""
    from flask_migrate import stamp, upgrade
    from sqlalchemy import inspect, text

    engine = db.engine
    lock = engine.dialect.name == 'postgresql'
    with engine.connect() as conn:
        if lock:
            conn.execute(text('SELECT pg_advisory_lock(727433)'))
        try:
            tables = set(inspect(engine).get_table_names())
            if 'user' in tables and 'alembic_version' not in tables:
                # Database created by the old db.create_all(): mark it as the legacy schema.
                stamp(revision='0001')
            upgrade()
        finally:
            if lock:
                conn.execute(text('SELECT pg_advisory_unlock(727433)'))
    logging.getLogger('alembic').setLevel(logging.WARNING)


CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https://*.tile.openstreetmap.org; "
    "connect-src 'self' https://nominatim.openstreetmap.org https://router.project-osrm.org; "
    "manifest-src 'self'; worker-src 'self'; "
    "media-src 'self' blob:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)


def _register_security(app):
    from flask import redirect, url_for, flash
    from flask_login import current_user, logout_user

    @app.before_request
    def block_inactive_accounts():
        if current_user.is_authenticated and current_user.account_status != 'active':
            logout_user()
            flash('This account is not active. Contact support if you think this is a mistake.', 'error')
            return redirect(url_for('auth.login'))

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault('X-Frame-Options', 'DENY')
        resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
        resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        resp.headers.setdefault('Permissions-Policy', 'camera=(self), geolocation=(self), microphone=()')
        resp.headers.setdefault('Content-Security-Policy', CSP)
        if request.is_secure:
            resp.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        return resp


def _register_errors(app):
    def page(code, title, message):
        return render_template('error.html', code=code, title=title, message=message), code

    @app.errorhandler(404)
    def not_found(e):
        return page(404, 'Page not found', 'The page you are looking for does not exist or you do not have access to it.')

    @app.errorhandler(403)
    def forbidden(e):
        return page(403, 'Not allowed', 'You do not have permission to view this page.')

    @app.errorhandler(413)
    def too_large(e):
        return page(413, 'File too large', 'Uploads are limited to 5 MB.')

    @app.errorhandler(429)
    def rate_limited(e):
        return page(429, 'Too many requests', 'You are trying too many times. Please wait a few minutes and try again.')

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return page(400, 'Session expired', 'Your form session expired. Go back, refresh the page and try again.')

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        return page(500, 'Something went wrong', 'An unexpected error occurred. Please try again in a moment.')
