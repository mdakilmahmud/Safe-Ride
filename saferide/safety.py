"""Emails to emergency contacts: the confirmation request, SOS and overdue-trip alerts."""
import time

from flask import current_app, request, url_for

from .extensions import db
from .mailer import send_email
from .models import Trip, generate_share_token
from .utils import utcnow

SOS_EMAILS_PER_TRIP = 3


def site_origin():
    """The site's own address from configuration, or None when it is only known from the request."""
    hosts = [h for h in current_app.config['TRUSTED_HOSTS'] or [] if not h.startswith('.')]
    return f'https://{hosts[0]}' if hosts else None


def _link(endpoint, **values):
    """Absolute URL for an email. Prefers the configured host, so it works outside a request
    and cannot be steered by the Host header of whichever request triggered the email."""
    origin = site_origin()
    if not origin:
        return url_for(endpoint, _external=True, **values)
    return origin + current_app.url_map.bind('').build(endpoint, values)


def request_contact_confirmation(user):
    """Give the user's emergency contact a fresh link to agree with, and email it."""
    user.emergency_confirmed_at = None
    user.emergency_token = generate_share_token()
    link = _link('account.emergency_confirm', token=user.emergency_token)
    return send_email(
        user.emergency_email,
        f'{user.full_name} added you as their SafeRide emergency contact',
        f'{user.full_name} uses SafeRide to record motorcycle trips in Bangladesh and asked for you to be '
        'emailed if they press SOS or a trip runs much longer than planned.\n\n'
        f'To agree, open this link:\n{link}\n\n'
        'If you do not know this person, ignore this email or open the link and decline. '
        'You will not be emailed again unless you agree.\n',
    )


def _trip_summary(trip):
    rider = trip.rider
    lines = [
        f'Rider: {rider.user.full_name} ({rider.rider_code})',
        f'Bike: {rider.bike_model}, plate {rider.plate}',
        f'Destination: {trip.destination}',
        f"Live trip page: {_link('trips.shared', token=trip.share_token)}",
    ]
    if trip.live_at:
        lines.append('Last shared location: https://www.openstreetmap.org/?mlat=%.5f&mlon=%.5f#map=17/%.5f/%.5f'
                     % (trip.live_lat, trip.live_lng, trip.live_lat, trip.live_lng))
    return '\n'.join(lines)


def send_sos(trip, user):
    return send_email(
        user.alert_email,
        f'SafeRide SOS from {user.full_name}',
        f'{user.full_name} pressed the SOS button during a SafeRide trip and listed you as their '
        f'emergency contact.\n\n{_trip_summary(trip)}\nTheir phone: {user.phone}\n\n'
        'Try to reach them now. If you cannot, call 999.\n',
    )


def send_overdue_alerts():
    """Alert once for every active trip that has run past its check-in time. Returns how many were handled."""
    now = utcnow()
    # Random order, so trips whose emails keep failing cannot hold every batch and starve the rest.
    due = Trip.query.filter(Trip.status == 'active', Trip.check_in_due_at < now,
                            Trip.overdue_alert_at.is_(None)).order_by(db.func.random()).limit(20).all()
    handled = 0
    for trip in due:
        # Claim the trip first, so two workers checking at the same moment send one alert, not two.
        claimed = Trip.query.filter_by(id=trip.id, status='active', overdue_alert_at=None) \
            .update({'overdue_alert_at': now})
        db.session.commit()
        passenger = trip.passenger
        if not claimed or not passenger:
            continue
        delivered = send_email(
            passenger.email,
            'Is your SafeRide trip finished?',
            f'Your trip to {trip.destination} has run longer than the {trip.expected_minutes} minutes you expected.\n\n'
            f"If you have arrived, end the trip here:\n{_link('trips.detail', trip_code=trip.trip_code)}\n\n"
            'If you are in danger, call 999.\n',
        )
        if passenger.alert_email:
            delivered = send_email(
                passenger.alert_email,
                f"{passenger.full_name}'s SafeRide trip is overdue",
                f'{passenger.full_name} expected this trip to take about {trip.expected_minutes} minutes. '
                'It has not been marked as finished, and they listed you as their emergency contact.\n\n'
                f'{_trip_summary(trip)}\nTheir phone: {passenger.phone}\n\n'
                'They may simply have forgotten to end the trip. Try to reach them; if you cannot, call 999.\n',
            ) or delivered
        if delivered:
            handled += 1
        else:
            # Nobody was reached (mail provider down): release the claim so the next check tries again.
            Trip.query.filter_by(id=trip.id, overdue_alert_at=now).update({'overdue_alert_at': None})
            db.session.commit()
    return handled


def register(app):
    """Check for overdue trips while serving requests; there is no background worker."""
    state = {'last': None}

    @app.before_request
    def check_overdue_trips():
        # Any visitor's request can trigger these emails, so outside development the links must come
        # from TRUSTED_HOSTS, never from that visitor's Host header.
        if not (site_origin() or app.debug or app.testing):
            if state['last'] is None:
                app.logger.error('TRUSTED_HOSTS is not set, so overdue-trip alerts are disabled.')
                state['last'] = 0
            return
        now, last = time.monotonic(), state['last']
        if request.endpoint == 'static' or (
                last is not None and now - last < current_app.config['OVERDUE_CHECK_SECONDS']):
            return
        state['last'] = now
        try:
            send_overdue_alerts()
        except Exception:
            db.session.rollback()
            current_app.logger.exception('Overdue trip check failed')

    @app.cli.command('check-overdue')
    def check_overdue():
        """Send alerts for trips past their check-in time."""
        if not site_origin():
            raise SystemExit('Set TRUSTED_HOSTS first; the alert emails need the site address for their links.')
        print(f'{send_overdue_alerts()} overdue trip(s) handled')
