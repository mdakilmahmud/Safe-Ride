from functools import wraps

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..extensions import db
from ..models import Appeal, IncidentReport, RiderDocument, RiderProfile, Trip, User
from ..utils import utcnow

bp = Blueprint('admin', __name__, url_prefix='/admin')


def _requires(attribute):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not getattr(current_user, attribute):
                abort(404)
            return view(*args, **kwargs)
        return wrapped
    return decorator


staff_required = _requires('is_staff')
moderator_required = _requires('is_moderator')
admin_required = _requires('is_admin')


@bp.route('')
@staff_required
def panel():
    users = User.query.filter(User.account_status != 'deleted')
    q = request.args.get('q', '').strip()[:100]
    listed = users
    if q:
        like = f'%{q.lower()}%'
        listed = users.filter(or_(
            User.email.ilike(like), User.phone.ilike(like),
            (User.first_name + ' ' + User.last_name).ilike(like),
        ))
    return render_template(
        'admin.html',
        riders=RiderProfile.query.join(User).filter(User.account_status != 'deleted')
        .order_by(RiderProfile.status, RiderProfile.id.desc()).all(),
        users=listed.order_by(User.id.desc()).limit(200).all(),
        q=q,
        document_kinds=RiderDocument.KINDS,
        appeals=Appeal.query.filter_by(status='open').order_by(Appeal.created_at).limit(100).all(),
        incidents=IncidentReport.query.order_by(IncidentReport.status, IncidentReport.created_at.desc()).limit(200).all(),
        sos_trips=Trip.query.filter(Trip.sos_at.isnot(None)).order_by(Trip.sos_at.desc()).limit(50).all(),
        counts={
            'users': users.count(),
            'pending_riders': RiderProfile.query.filter_by(status='pending').count(),
            'open_appeals': Appeal.query.filter_by(status='open').count(),
            'open_incidents': IncidentReport.query.filter_by(status='open').count(),
            'trips': Trip.query.count(),
        },
    )


RIDER_ACTIONS = {'verify': 'verified', 'reject': 'rejected', 'suspend': 'suspended'}


@bp.route('/riders/<int:rider_id>/<action>', methods=['POST'])
@moderator_required
def rider_action(rider_id, action):
    rider = db.session.get(RiderProfile, rider_id)
    if not rider or action not in RIDER_ACTIONS:
        abort(404)
    if action == 'verify' and not rider.has_documents:
        flash('This rider has not submitted a licence and NID yet, so they cannot be verified.', 'error')
        return redirect(url_for('admin.panel'))
    rider.status = RIDER_ACTIONS[action]
    rider.reviewed_at = utcnow()
    # A fresh decision answers any appeal still waiting, so it cannot be accepted later and undo this.
    Appeal.query.filter_by(rider_id=rider.id, status='open').update({
        'status': 'accepted' if action == 'verify' else 'declined',
        'decided_at': utcnow(), 'decided_by_id': current_user.id,
    })
    db.session.commit()
    flash(f'Rider {rider.rider_code} is now {rider.status}.', 'success')
    return redirect(url_for('admin.panel'))


@bp.route('/appeals/<int:appeal_id>/<decision>', methods=['POST'])
@moderator_required
def decide_appeal(appeal_id, decision):
    appeal = db.session.get(Appeal, appeal_id)
    if not appeal or decision not in ('accept', 'decline'):
        abort(404)
    if decision == 'accept' and appeal.rider.status not in ('rejected', 'suspended'):
        flash('This rider is no longer rejected or suspended, so there is nothing to accept.', 'error')
        return redirect(url_for('admin.panel') + '#appeals')
    status = 'accepted' if decision == 'accept' else 'declined'
    # Conditional, so two moderators answering at once cannot both decide it.
    decided = Appeal.query.filter_by(id=appeal.id, status='open').update({
        'status': status, 'decided_at': utcnow(), 'decided_by_id': current_user.id,
        'reply': request.form.get('reply', '').strip()[:500] or None,
    })
    if not decided:
        flash('That appeal has already been decided.', 'error')
    else:
        if decision == 'accept':
            # Back to review, not straight to verified: the documents still need checking.
            appeal.rider.status = 'pending'
            appeal.rider.reviewed_at = utcnow()
        db.session.commit()
        flash(f'Appeal {status}.' + (' The rider is back in review.' if decision == 'accept' else ''), 'success')
    return redirect(url_for('admin.panel') + '#appeals')


@bp.route('/users/<int:user_id>/<action>', methods=['POST'])
@moderator_required
def user_action(user_id, action):
    user = db.session.get(User, user_id)
    if not user or action not in ('suspend', 'activate') or user.account_status == 'deleted':
        abort(404)
    if user.id == current_user.id:
        flash('You cannot suspend your own account.', 'error')
    elif user.is_staff and not current_user.is_admin:
        flash('Only the admin can suspend or activate staff accounts.', 'error')
    else:
        user.account_status = 'suspended' if action == 'suspend' else 'active'
        db.session.commit()
        flash(f'{user.email} is now {user.account_status}.', 'success')
    return redirect(url_for('admin.panel'))


@bp.route('/users/<int:user_id>/staff-role', methods=['POST'])
@admin_required
def set_staff_role(user_id):
    user = db.session.get(User, user_id)
    role = request.form.get('staff_role', '')
    if not user or user.account_status == 'deleted' or (role and role not in User.STAFF_ROLES):
        abort(404)
    if user.is_admin:
        flash('The admin account already has full access.', 'error')
    elif not user.is_verified:
        flash('This account has not verified its email yet.', 'error')
    else:
        user.staff_role = role or None
        db.session.commit()
        flash(f'{user.email} is now {User.STAFF_ROLES[role].lower()}.' if role
              else f'{user.email} no longer has a staff role.', 'success')
    return redirect(url_for('admin.panel'))


@bp.route('/incidents/<int:incident_id>/resolve', methods=['POST'])
@staff_required
def resolve_incident(incident_id):
    incident = db.session.get(IncidentReport, incident_id)
    if not incident:
        abort(404)
    incident.status = 'resolved'
    incident.resolved_at = utcnow()
    db.session.commit()
    flash('Incident marked as resolved.', 'success')
    return redirect(url_for('admin.panel'))
