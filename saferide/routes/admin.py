from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import IncidentReport, RiderProfile, Trip, User
from ..utils import utcnow

bp = Blueprint('admin', __name__, url_prefix='/admin')


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not current_user.is_admin:
            abort(404)
        return view(*args, **kwargs)
    return wrapped


@bp.route('')
@admin_required
def panel():
    return render_template(
        'admin.html',
        riders=RiderProfile.query.join(User).filter(User.account_status != 'deleted')
        .order_by(RiderProfile.status, RiderProfile.id.desc()).all(),
        users=User.query.filter(User.account_status != 'deleted').order_by(User.id.desc()).limit(500).all(),
        incidents=IncidentReport.query.order_by(IncidentReport.status, IncidentReport.created_at.desc()).limit(200).all(),
        sos_trips=Trip.query.filter(Trip.sos_at.isnot(None)).order_by(Trip.sos_at.desc()).limit(50).all(),
    )


RIDER_ACTIONS = {'verify': 'verified', 'reject': 'rejected', 'suspend': 'suspended'}


@bp.route('/riders/<int:rider_id>/<action>', methods=['POST'])
@admin_required
def rider_action(rider_id, action):
    rider = db.session.get(RiderProfile, rider_id)
    if not rider or action not in RIDER_ACTIONS:
        abort(404)
    rider.status = RIDER_ACTIONS[action]
    rider.reviewed_at = utcnow()
    db.session.commit()
    flash(f'Rider {rider.rider_code} is now {rider.status}.', 'success')
    return redirect(url_for('admin.panel'))


@bp.route('/users/<int:user_id>/<action>', methods=['POST'])
@admin_required
def user_action(user_id, action):
    user = db.session.get(User, user_id)
    if not user or action not in ('suspend', 'activate') or user.account_status == 'deleted':
        abort(404)
    if user.id == current_user.id:
        flash('You cannot suspend your own account.', 'error')
    else:
        user.account_status = 'suspended' if action == 'suspend' else 'active'
        db.session.commit()
        flash(f'{user.email} is now {user.account_status}.', 'success')
    return redirect(url_for('admin.panel'))


@bp.route('/incidents/<int:incident_id>/resolve', methods=['POST'])
@admin_required
def resolve_incident(incident_id):
    incident = db.session.get(IncidentReport, incident_id)
    if not incident:
        abort(404)
    incident.status = 'resolved'
    incident.resolved_at = utcnow()
    db.session.commit()
    flash('Incident marked as resolved.', 'success')
    return redirect(url_for('admin.panel'))
