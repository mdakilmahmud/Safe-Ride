from flask import Blueprint, Response, render_template, request, session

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


@bp.route('/robots.txt')
@limiter.exempt
def robots():
    body = 'User-agent: *\nDisallow: /share/\nDisallow: /admin\nDisallow: /dashboard\n'
    return Response(body, mimetype='text/plain')
