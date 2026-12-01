from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db, limiter
from ..mailer import send_email
from ..models import IncidentReport, RiderProfile, Trip, generate_share_token, generate_trip_code
from ..utils import parse_coordinate, parse_fare, utcnow

bp = Blueprint('trips', __name__)


def _trip_for_user(trip_code):
    """Load a trip the current user took part in (admins see all); anything else is a 404."""
    trip = Trip.query.filter_by(trip_code=trip_code).first()
    if not trip:
        abort(404)
    is_passenger = trip.passenger_user_id == current_user.id
    is_rider = trip.rider.user_id == current_user.id
    if not (is_passenger or is_rider or current_user.is_staff):
        abort(404)
    return trip, is_passenger, is_rider


@bp.route('/trip', methods=['GET', 'POST'])
@login_required
@limiter.limit('20 per hour', methods=['POST'])
def log_trip():
    if request.method == 'POST':
        form = request.form
        rider_code = form.get('rider_code', '').strip().upper()
        destination = form.get('destination', '').strip()[:200]
        origin = form.get('origin', '').strip()[:300]
        fare = parse_fare(form.get('fare'))

        error = None
        rider = RiderProfile.query.filter_by(rider_code=rider_code).first() if rider_code else None
        if not rider_code:
            error = 'Please enter a rider code.'
        elif not rider or rider.user.account_status != 'active':
            error = 'Rider code not found. Please check and try again.'
        elif rider.user_id == current_user.id:
            error = 'You cannot log a trip using your own rider code.'
        elif not rider.can_take_trips:
            error = 'This rider is not allowed to take trips on SafeRide. Do not ride with them.'
        elif not destination:
            error = 'Please enter your destination.'
        elif fare is None:
            error = 'Please enter a valid fare amount greater than 0.'
        if error:
            return render_template('trip.html', error=error, form=form), 400

        trip = Trip(
            trip_code=generate_trip_code(),
            share_token=generate_share_token(),
            rider_id=rider.id,
            passenger_user_id=current_user.id,
            passenger_name=current_user.full_name[:100],
            passenger_phone=current_user.phone,
            origin=origin or None,
            origin_lat=parse_coordinate(form.get('origin_lat'), 90),
            origin_lng=parse_coordinate(form.get('origin_lng'), 180),
            destination=destination,
            fare=fare,
            status='pending',
        )
        db.session.add(trip)
        db.session.commit()
        flash('Trip logged. Ask the rider to confirm it from their dashboard.', 'success')
        return redirect(url_for('trips.detail', trip_code=trip.trip_code))
    return render_template('trip.html', form={'rider_code': request.args.get('rider_code', '')})


@bp.route('/trips/<trip_code>')
@login_required
def detail(trip_code):
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    share_url = url_for('trips.shared', token=trip.share_token, _external=True) if trip.share_token else None
    return render_template('trip_detail.html', trip=trip, is_passenger=is_passenger, is_rider=is_rider,
                           share_url=share_url, categories=IncidentReport.CATEGORIES)


@bp.route('/trips/<trip_code>/<action>', methods=['POST'])
@login_required
@limiter.limit('60 per hour')
def act(trip_code, action):
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    now = utcnow()
    done = None

    def move(expected, values):
        # Conditional update, so two people acting at the same moment cannot both win.
        return Trip.query.filter_by(id=trip.id, status=expected).update(values) == 1

    if action == 'confirm' and is_rider:
        if move('pending', {'status': 'active', 'confirmed_at': now}):
            done = 'Trip confirmed. Ride safe.'
    elif action == 'reject' and is_rider:
        if move('pending', {'status': 'rejected', 'ended_at': now}):
            done = 'Trip rejected. It will not count as one of your rides.'
    elif action == 'cancel' and is_passenger:
        if move('pending', {'status': 'cancelled', 'ended_at': now}):
            done = 'Trip cancelled.'
    elif action == 'complete' and (is_passenger or is_rider):
        if move('active', {'status': 'completed', 'ended_at': now}):
            done = 'Trip marked as completed.'
    elif action == 'sos' and (is_passenger or is_rider) and trip.is_open:
        if not trip.sos_at:
            trip.sos_at = now
        # Each press alerts the contact of whoever pressed it, so either person can raise or repeat it.
        if _notify_emergency_contact(trip):
            done = 'SOS recorded and your emergency contact was emailed. Call 999 now if you are in danger.'
        else:
            done = 'SOS recorded, but no emergency contact could be emailed. Call 999 now if you are in danger.'
    if not done:
        flash('That action is not available for this trip.', 'error')
    else:
        db.session.commit()
        flash(done, 'error' if action == 'sos' else 'success')
    return redirect(url_for('trips.detail', trip_code=trip.trip_code))


def _notify_emergency_contact(trip):
    user = current_user
    if not user.emergency_email:
        return False
    rider = trip.rider
    link = url_for('trips.shared', token=trip.share_token, _external=True)
    return send_email(
        user.emergency_email,
        f'SafeRide SOS from {user.full_name}',
        f'{user.full_name} pressed the SOS button during a SafeRide trip and listed you as their '
        f'emergency contact.\n\nRider: {rider.user.full_name} ({rider.rider_code})\n'
        f'Bike: {rider.bike_model}, plate {rider.plate}\nDestination: {trip.destination}\n'
        f'Live trip page: {link}\nTheir phone: {user.phone}\n\n'
        'Try to reach them now. If you cannot, call 999.\n',
    )


@bp.route('/trips/<trip_code>/report', methods=['POST'])
@login_required
@limiter.limit('10 per hour')
def report(trip_code):
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    category = request.form.get('category', '')
    description = request.form.get('description', '').strip()[:2000]
    if not (is_passenger or is_rider):
        abort(404)
    if category not in IncidentReport.CATEGORIES or len(description) < 10:
        flash('Choose a category and describe what happened (at least 10 characters).', 'error')
    else:
        db.session.add(IncidentReport(trip_id=trip.id, reporter_id=current_user.id,
                                      category=category, description=description))
        db.session.commit()
        flash('Report submitted. The SafeRide team will review it.', 'success')
    return redirect(url_for('trips.detail', trip_code=trip.trip_code))


@bp.route('/share/<token>')
@limiter.limit('120 per hour')
def shared(token):
    """Read-only trip page a passenger can send to family; the unguessable token is the access control."""
    trip = Trip.query.filter_by(share_token=token).first()
    if not trip:
        abort(404)
    resp = render_template('trip_share.html', trip=trip)
    return resp, 200, {'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer'}


@bp.route('/history')
@login_required
def history():
    as_passenger = (Trip.query.filter_by(passenger_user_id=current_user.id)
                    .order_by(Trip.timestamp.desc()).limit(200).all())
    as_rider = []
    if current_user.rider_profile:
        as_rider = (Trip.query.filter_by(rider_id=current_user.rider_profile.id)
                    .order_by(Trip.timestamp.desc()).limit(200).all())
    return render_template('history.html', as_passenger=as_passenger, as_rider=as_rider)
