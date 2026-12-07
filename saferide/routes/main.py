from flask import (Blueprint, Response, current_app, jsonify, render_template, request, send_from_directory, session,
                   url_for)

from ..extensions import db, limiter
from ..models import SiteStats

bp = Blueprint('main', __name__)

BOT_MARKERS = ('bot', 'crawl', 'spider', 'slurp', 'monitor', 'curl', 'python-requests')


def _hit_count():
    stats = SiteStats.query.first()
    if not stats:
        stats = SiteStats(hit_count=0)
        db.session.add(stats)
        db.session.commit()
    agent = (request.user_agent.string or '').lower()
    is_bot = not agent or any(marker in agent for marker in BOT_MARKERS)
    if not is_bot and not session.get('counted'):
        # One atomic UPDATE per visitor session, not one write per page view.
        SiteStats.query.filter_by(id=stats.id).update({SiteStats.hit_count: SiteStats.hit_count + 1})
        db.session.commit()
        session['counted'] = True
        db.session.refresh(stats)
    return stats.hit_count or 0


@bp.route('/')
def home():
    try:
        hits = _hit_count()
    except Exception:
        db.session.rollback()
        hits = 0
    return render_template('home.html', hits=hits)


@bp.route('/about')
def about():
    return render_template('about.html')


@bp.route('/changelog')
def changelog():
    return render_template('changelog.html')


@bp.route('/manifest.webmanifest')
@limiter.exempt
def manifest():
    icons = [
        {'src': url_for('static', filename='icons/icon-192.png'), 'sizes': '192x192', 'type': 'image/png'},
        {'src': url_for('static', filename='icons/icon-512.png'), 'sizes': '512x512', 'type': 'image/png'},
        {'src': url_for('static', filename='icons/icon-maskable-512.png'), 'sizes': '512x512', 'type': 'image/png',
         'purpose': 'maskable'},
    ]
    resp = jsonify({
        'name': 'SafeRide', 'short_name': 'SafeRide', 'id': '/', 'start_url': '/dashboard', 'scope': '/',
        'description': 'A safety layer for motorcycle rides in Bangladesh.',
        'display': 'standalone', 'background_color': '#f4f2ea', 'theme_color': '#0c5a44', 'lang': 'en',
        'icons': icons,
        'shortcuts': [{'name': 'Log a trip', 'url': '/trip', 'icons': icons[:1]}],
    })
    resp.mimetype = 'application/manifest+json'
    return resp


@bp.route('/sw.js')
@limiter.exempt
def service_worker():
    # Served from the root so its scope covers the whole site.
    resp = send_from_directory(current_app.static_folder, 'sw.js', mimetype='text/javascript')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/offline')
@limiter.exempt
def offline():
    return render_template('offline.html')


@bp.route('/robots.txt')
@limiter.exempt
def robots():
    body = 'User-agent: *\nDisallow: /share/\nDisallow: /admin\nDisallow: /dashboard\n'
    return Response(body, mimetype='text/plain')
