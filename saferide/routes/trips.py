from datetime import timedelta

import io

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request,
                   send_file, url_for)
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from .. import pdf, safety
from ..extensions import db, limiter
from ..models import (IncidentReport, Rating, RiderProfile, Trip, TripAlert, generate_share_token,
                      generate_trip_code)
from ..utils import parse_coordinate, parse_fare, utcnow

bp = Blueprint('trips', __name__)


def _trip_form_extras():
    return {'durations': Trip.DURATIONS, 'fare_base': current_app.config['FARE_BASE_BDT'],
            'fare_per_km': current_app.config['FARE_PER_KM_BDT']}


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
        try:
            expected_minutes = int(form.get('expected_minutes', 30))
        except ValueError:
            expected_minutes = 0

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
        elif expected_minutes not in Trip.DURATIONS:
            error = 'Please choose how long the trip should take.'
        if error:
            return render_template('trip.html', error=error, form=form, **_trip_form_extras()), 400
        if current_user.prefers_female_rider and rider.user.gender != 'Female' and form.get('accept_rider') != rider.rider_code:
            # SafeRide does not assign riders, so the preference can only warn before the trip is logged.
            return render_template('trip.html', form=form, **_trip_form_extras(), confirm_rider=rider.rider_code)

        dest_lat = parse_coordinate(form.get('dest_lat'), 90)
        dest_lng = parse_coordinate(form.get('dest_lng'), 180)
        if dest_lat is None or dest_lng is None:
            dest_lat = dest_lng = None
        route_km = parse_coordinate(form.get('route_km'), 2000) if dest_lat is not None else None
        if route_km is not None and route_km <= 0:
            route_km = None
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
            dest_lat=dest_lat,
            dest_lng=dest_lng,
            route_km=route_km,
            fare=fare,
            expected_minutes=expected_minutes,
            status='pending',
        )
        db.session.add(trip)
        db.session.commit()
        flash('Trip logged. Ask the rider to confirm it from their dashboard.', 'success')
        return redirect(url_for('trips.detail', trip_code=trip.trip_code))
    return render_template('trip.html', form={'rider_code': request.args.get('rider_code', '')},
                           **_trip_form_extras())


@bp.route('/trips/<trip_code>')
@login_required
def detail(trip_code):
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    share_url = url_for('trips.shared', token=trip.share_token, _external=True) if trip.share_token else None
    ratings = Rating.query.filter_by(trip_id=trip.id).all()
    my_rating = next((r for r in ratings if r.rater_id == current_user.id), None)
    return render_template('trip_detail.html', trip=trip, is_passenger=is_passenger, is_rider=is_rider,
                           share_url=share_url, categories=IncidentReport.CATEGORIES,
                           my_rating=my_rating, ratings=ratings if current_user.is_staff else [])


def _flag_sos(trip, now):
    """Record the SOS before the slow email, and only while the trip is still open."""
    flagged = Trip.query.filter(Trip.id == trip.id, Trip.status.in_(('pending', 'active')), Trip.sos_at.is_(None)) \
        .update({'sos_at': now}, synchronize_session=False)
    db.session.commit()
    db.session.refresh(trip)
    # An SOS this press recorded is always alerted, even if the trip was ended a moment later.
    return bool(flagged) or (trip.sos_at is not None and trip.is_open)


@bp.route('/trips/<trip_code>/record.pdf')
@login_required
@limiter.limit('30 per hour')
def record_pdf(trip_code):
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    # A participant's record carries only the reports they filed themselves; staff see them all.
    reports = IncidentReport.query.filter_by(trip_id=trip.id)
    if not current_user.is_staff:
        reports = reports.filter_by(reporter_id=current_user.id)
    data = pdf.trip_record(trip, utcnow(),
                           reports=reports.order_by(IncidentReport.created_at).all())
    resp = send_file(io.BytesIO(data), mimetype='application/pdf', as_attachment=True,
                     download_name=f'saferide-{trip.trip_code}.pdf')
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp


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

    # The contact gets a location only when a live SOS exists; otherwise it is wiped with the trip.
    # Decided inside the UPDATE itself, so an SOS raised at the same moment keeps its location.
    def unless_sos(column):
        return db.case((Trip.sos_at.is_(None), None), else_=column)
    ended = {'ended_at': now, 'live_lat': unless_sos(Trip.live_lat), 'live_lng': unless_sos(Trip.live_lng),
             'live_at': unless_sos(Trip.live_at)}

    if action == 'confirm' and is_rider:
        due = now + timedelta(minutes=(trip.expected_minutes or 0) + Trip.CHECK_IN_GRACE_MINUTES)
        if move('pending', {'status': 'active', 'confirmed_at': now,
                            'check_in_due_at': due if trip.expected_minutes else None}):
            done = 'Trip confirmed. Ride safe.'
    elif action == 'reject' and is_rider:
        if move('pending', {'status': 'rejected', **ended}):
            done = 'Trip rejected. It will not count as one of your rides.'
    elif action == 'cancel' and is_passenger:
        if move('pending', {'status': 'cancelled', **ended}):
            done = 'Trip cancelled.'
    elif action == 'complete' and (is_passenger or is_rider):
        if move('active', {'status': 'completed', **ended}):
            done = 'Trip marked as completed.'
    elif action == 'extend' and is_passenger and trip.check_in_due_at and not trip.overdue_alert_at:
        # Only the passenger can push the check-in back; it protects them, not the rider.
        later = max(trip.check_in_due_at, now) + timedelta(minutes=Trip.CHECK_IN_GRACE_MINUTES)
        if Trip.query.filter_by(id=trip.id, status='active', overdue_alert_at=None) \
                .update({'check_in_due_at': later}) == 1:
            done = f'Check-in moved back by {Trip.CHECK_IN_GRACE_MINUTES} minutes.'
    elif action == 'sos' and (is_passenger or is_rider) and trip.is_open and _flag_sos(trip, now):
        # Each press alerts the contact of whoever pressed it, up to a few emails per person per trip.
        sent = TripAlert.query.filter_by(trip_id=trip.id, user_id=current_user.id).count()
        if not current_user.alert_email:
            done = 'SOS recorded, but you have no confirmed emergency contact to email.'
        elif sent >= safety.SOS_EMAILS_PER_TRIP:
            done = 'SOS recorded. Your emergency contact has already been emailed about this trip.'
        elif safety.send_sos(trip, current_user):
            db.session.add(TripAlert(trip_id=trip.id, user_id=current_user.id))
            done = 'SOS recorded and your emergency contact was emailed.'
        else:
            done = 'SOS recorded, but the email to your emergency contact could not be sent.'
        done += ' Call 999 now if you are in danger.'
    if not done:
        flash('That action is not available for this trip.', 'error')
    else:
        db.session.commit()
        flash(done, 'error' if action == 'sos' else 'success')
    return redirect(url_for('trips.detail', trip_code=trip.trip_code))


@bp.route('/trips/<trip_code>/location', methods=['POST'])
@login_required
@limiter.limit('720 per hour')
def location(trip_code):
    """A participant's phone posts its position here while they choose to share it."""
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    data = request.get_json(silent=True) or request.form
    if not (is_passenger or is_rider):
        abort(404)
    if data.get('stop'):
        values = {'live_lat': None, 'live_lng': None, 'live_at': None}
    else:
        lat, lng = parse_coordinate(data.get('lat'), 90), parse_coordinate(data.get('lng'), 180)
        if lat is None or lng is None:
            abort(400)
        values = {'live_lat': lat, 'live_lng': lng, 'live_at': utcnow()}
    saved = Trip.query.filter(Trip.id == trip.id, Trip.status.in_(('pending', 'active'))).update(values)
    db.session.commit()
    # 409 tells the page the trip is over, so it stops sending.
    return ('', 204) if saved else ('', 409)


@bp.route('/trips/<trip_code>/rate', methods=['POST'])
@login_required
@limiter.limit('30 per hour')
def rate(trip_code):
    trip, is_passenger, is_rider = _trip_for_user(trip_code)
    ratee_id = trip.rider.user_id if is_passenger else trip.passenger_user_id if is_rider else None
    try:
        stars = int(request.form.get('stars', ''))
    except ValueError:
        stars = 0
    if trip.status != 'completed' or not ratee_id:
        flash('You can rate a trip once it is completed.', 'error')
    elif not 1 <= stars <= 5:
        flash('Choose between 1 and 5 stars.', 'error')
    else:
        db.session.add(Rating(trip_id=trip.id, rater_id=current_user.id, ratee_id=ratee_id, stars=stars,
                              comment=request.form.get('comment', '').strip()[:300] or None))
        try:
            db.session.commit()
            flash('Thanks, your rating was saved.', 'success')
        except IntegrityError:
            db.session.rollback()
            flash('You have already rated this trip.', 'error')
    return redirect(url_for('trips.detail', trip_code=trip.trip_code))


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


@bp.route('/share/<token>/live')
@limiter.limit('400 per hour')
def shared_live(token):
    """What the shared page polls: status and, while shared, the last position."""
    trip = Trip.query.filter_by(share_token=token).first()
    if not trip:
        abort(404)
    data = {'status': trip.status, 'sos': bool(trip.sos_at), 'overdue': trip.is_overdue, 'location': None}
    if trip.has_live_location:
        data['location'] = {'lat': trip.live_lat, 'lng': trip.live_lng,
                            'age': int((utcnow() - trip.live_at).total_seconds())}
    resp = jsonify(data)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return resp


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
