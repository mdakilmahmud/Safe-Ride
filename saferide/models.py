import hashlib
import secrets
from datetime import timedelta

from flask import current_app
from flask_login import UserMixin

from .extensions import bcrypt, db, login_manager
from .utils import random_digits, utcnow


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    first_name = db.Column(db.String(50), nullable=False)
    last_name = db.Column(db.String(50), nullable=False)
    phone = db.Column(db.String(20), unique=True, nullable=False)
    gender = db.Column(db.String(20), nullable=True)
    photo_data = db.Column(db.LargeBinary, nullable=True)
    photo_updated_at = db.Column(db.DateTime, nullable=True)
    role = db.Column(db.String(20), default='none')
    staff_role = db.Column(db.String(20), nullable=True)
    prefers_female_rider = db.Column(db.Boolean, default=False, nullable=False, server_default=db.false())
    account_status = db.Column(db.String(20), default='active', nullable=False)
    is_verified = db.Column(db.Boolean, default=False)
    otp_code = db.Column(db.String(200), nullable=True)
    otp_created_at = db.Column(db.DateTime, nullable=True)
    otp_attempts = db.Column(db.Integer, default=0, nullable=False)
    failed_logins = db.Column(db.Integer, default=0, nullable=False)
    locked_until = db.Column(db.DateTime, nullable=True)
    emergency_name = db.Column(db.String(100), nullable=True)
    emergency_phone = db.Column(db.String(20), nullable=True)
    emergency_email = db.Column(db.String(150), nullable=True)
    # Alerts go out only after the contact opens the emailed link and agrees.
    emergency_token = db.Column(db.String(40), unique=True, nullable=True)
    emergency_confirmed_at = db.Column(db.DateTime, nullable=True)
    registered_at = db.Column(db.DateTime, default=utcnow)

    rider_profile = db.relationship('RiderProfile', backref='user', uselist=False)
    passenger_profile = db.relationship('PassengerProfile', backref='user', uselist=False)

    def check_password(self, password):
        if not password or len(password.encode('utf-8')) > 72:
            return False
        return bcrypt.check_password_hash(self.password, password)

    def get_id(self):
        # Tied to the password hash, so changing or resetting the password signs out every old session.
        return f'{self.id}:{hashlib.sha256(self.password.encode()).hexdigest()[:16]}'

    @property
    def full_name(self):
        return f'{self.first_name} {self.last_name}'

    # Staff roles the admin can grant. The admin is set by ADMIN_EMAILS and is never stored here.
    STAFF_ROLES = {
        'moderator': 'Moderator',
        'support': 'Support',
    }

    @property
    def is_admin(self):
        return self.email in current_app.config['ADMIN_EMAILS']

    @property
    def is_moderator(self):
        """May verify riders and suspend ordinary accounts."""
        return self.is_admin or self.staff_role == 'moderator'

    @property
    def is_staff(self):
        """May open the staff panel, see every trip and resolve incident reports."""
        return self.is_admin or self.staff_role in self.STAFF_ROLES

    @property
    def staff_label(self):
        return 'Admin' if self.is_admin else self.STAFF_ROLES.get(self.staff_role)

    @property
    def has_photo(self):
        return self.photo_updated_at is not None

    @property
    def alert_email(self):
        """Where SOS and overdue alerts go, or None until the contact has agreed."""
        return self.emergency_email if self.emergency_confirmed_at else None

    @property
    def reputation(self):
        return Reputation.of(self.id)


class RiderProfile(db.Model):
    __table_args__ = (
        db.UniqueConstraint('plate_area', 'plate_category', 'plate_number', name='uq_rider_plate'),
    )
    STATUSES = ('pending', 'verified', 'rejected', 'suspended')

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    bike_brand = db.Column(db.String(100), nullable=False)
    bike_model = db.Column(db.String(100), nullable=False)
    plate_area = db.Column(db.String(50), nullable=True)
    plate_category = db.Column(db.String(10), nullable=True)
    plate_number = db.Column(db.String(20), nullable=True)
    license_number = db.Column(db.String(30), nullable=True)
    nid_number = db.Column(db.String(20), nullable=True)
    status = db.Column(db.String(20), default='pending', nullable=False)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    rider_code = db.Column(db.String(10), unique=True, nullable=False)
    trips = db.relationship('Trip', backref='rider', lazy=True, order_by='Trip.timestamp.desc()')
    documents = db.relationship('RiderDocument', backref='rider', lazy=True, cascade='all, delete-orphan')
    appeals = db.relationship('Appeal', backref='rider', lazy=True, order_by='Appeal.created_at.desc()')

    @property
    def document_kinds(self):
        """Kinds of photo this rider has uploaded, without loading the images themselves."""
        rows = db.session.query(RiderDocument.kind).filter_by(rider_id=self.id).all()
        return {kind for (kind,) in rows}

    @property
    def latest_appeal(self):
        return self.appeals[0] if self.appeals else None

    @property
    def has_documents(self):
        return bool(self.license_number and self.nid_number)

    @property
    def plate(self):
        if not self.plate_number:
            return '—'
        return f'{self.plate_area} {self.plate_category} {self.plate_number}'

    @property
    def can_take_trips(self):
        return self.status in ('pending', 'verified')


class RiderDocument(db.Model):
    """An optional photo a rider gives to back up their profile. Licence and NID photos are for
    moderators only; the bike photo is also shown to passengers on that rider's trips."""
    __table_args__ = (db.UniqueConstraint('rider_id', 'kind', name='uq_rider_document_kind'),)
    KINDS = {'licence': 'Driving licence', 'nid': 'National ID', 'bike': 'Bike'}

    id = db.Column(db.Integer, primary_key=True)
    rider_id = db.Column(db.Integer, db.ForeignKey('rider_profile.id'), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)
    data = db.deferred(db.Column(db.LargeBinary, nullable=False))
    uploaded_at = db.Column(db.DateTime, default=utcnow, nullable=False)


class Appeal(db.Model):
    """A rejected or suspended rider asking a moderator to look again."""
    STATUSES = ('open', 'accepted', 'declined')
    WAIT_AFTER_DECLINE = timedelta(days=7)

    id = db.Column(db.Integer, primary_key=True)
    rider_id = db.Column(db.Integer, db.ForeignKey('rider_profile.id'), nullable=False, index=True)
    message = db.Column(db.String(1000), nullable=False)
    status = db.Column(db.String(20), default='open', nullable=False)
    reply = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    decided_at = db.Column(db.DateTime, nullable=True)
    decided_by_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class PassengerProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, unique=True)
    address = db.Column(db.String(500), nullable=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)
    passenger_code = db.Column(db.String(10), unique=True, nullable=False)


class Trip(db.Model):
    # pending: waiting for the rider. active: rider confirmed. legacy: logged before confirmation existed.
    STATUSES = ('pending', 'active', 'completed', 'rejected', 'cancelled', 'legacy')

    id = db.Column(db.Integer, primary_key=True)
    trip_code = db.Column(db.String(15), unique=True, nullable=False)
    share_token = db.Column(db.String(40), unique=True, nullable=True)
    rider_id = db.Column(db.Integer, db.ForeignKey('rider_profile.id'), nullable=False)
    passenger_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    passenger_name = db.Column(db.String(100), nullable=False)
    passenger_phone = db.Column(db.String(20), nullable=False)
    origin = db.Column(db.String(300), nullable=True)
    origin_lat = db.Column(db.Float, nullable=True)
    origin_lng = db.Column(db.Float, nullable=True)
    destination = db.Column(db.String(200), nullable=False)
    dest_lat = db.Column(db.Float, nullable=True)
    dest_lng = db.Column(db.Float, nullable=True)
    # Road distance the passenger's browser worked out when logging; an estimate, never verified.
    route_km = db.Column(db.Float, nullable=True)
    fare = db.Column(db.Numeric(10, 2), nullable=False)
    status = db.Column(db.String(20), default='pending', nullable=False)
    timestamp = db.Column(db.DateTime, default=utcnow)
    confirmed_at = db.Column(db.DateTime, nullable=True)
    ended_at = db.Column(db.DateTime, nullable=True)
    sos_at = db.Column(db.DateTime, nullable=True)
    # Check-in: if the trip is still active at check_in_due_at, the passenger's contact is alerted once.
    expected_minutes = db.Column(db.Integer, nullable=True)
    check_in_due_at = db.Column(db.DateTime, nullable=True)
    overdue_alert_at = db.Column(db.DateTime, nullable=True)
    # Last position a participant chose to share; wiped when the trip ends without an SOS.
    live_lat = db.Column(db.Float, nullable=True)
    live_lng = db.Column(db.Float, nullable=True)
    live_at = db.Column(db.DateTime, nullable=True)

    passenger = db.relationship('User', foreign_keys=[passenger_user_id])
    incidents = db.relationship('IncidentReport', backref='trip', lazy=True)

    DURATIONS = (10, 20, 30, 45, 60, 90, 120)
    CHECK_IN_GRACE_MINUTES = 15

    @property
    def is_open(self):
        return self.status in ('pending', 'active')

    @property
    def is_overdue(self):
        return self.status == 'active' and self.check_in_due_at is not None and utcnow() > self.check_in_due_at

    @property
    def has_live_location(self):
        return self.live_at is not None and (self.is_open or self.sos_at is not None)


class TripAlert(db.Model):
    """One SOS email sent for a trip, kept so each person's alerts per trip can be capped."""
    id = db.Column(db.Integer, primary_key=True)
    trip_id = db.Column(db.Integer, db.ForeignKey('trip.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)


class Rating(db.Model):
    __table_args__ = (db.UniqueConstraint('trip_id', 'rater_id', name='uq_rating_trip_rater'),)

    id = db.Column(db.Integer, primary_key=True)
    trip_id = db.Column(db.Integer, db.ForeignKey('trip.id'), nullable=False)
    rater_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    ratee_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    stars = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)

    rater = db.relationship('User', foreign_keys=[rater_id])


class Reputation:
    """Ratings a person has received, summed up for display."""
    MIN_RATINGS = 3
    # A score starts from a neutral 3.5 stars worth five ratings, so one early rating cannot swing it.
    PRIOR_STARS, PRIOR_WEIGHT = 3.5, 5

    def __init__(self, count, total):
        self.count = count
        self.average = round(total / count, 1) if count else None
        self.score = None
        if count >= self.MIN_RATINGS:
            blended = (total + self.PRIOR_STARS * self.PRIOR_WEIGHT) / (count + self.PRIOR_WEIGHT)
            self.score = round(blended * 20)

    @classmethod
    def of(cls, user_id):
        count, total = db.session.query(db.func.count(Rating.id), db.func.sum(Rating.stars)) \
            .filter(Rating.ratee_id == user_id).one()
        return cls(count, total or 0)


class IncidentReport(db.Model):
    CATEGORIES = ('Unsafe riding', 'Harassment', 'Fare dispute', 'Wrong rider or bike', 'Accident', 'Other')

    id = db.Column(db.Integer, primary_key=True)
    trip_id = db.Column(db.Integer, db.ForeignKey('trip.id'), nullable=False)
    reporter_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    category = db.Column(db.String(40), nullable=False)
    description = db.Column(db.String(2000), nullable=False)
    status = db.Column(db.String(20), default='open', nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    resolved_at = db.Column(db.DateTime, nullable=True)

    reporter = db.relationship('User')


class SiteStats(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    hit_count = db.Column(db.Integer, default=0)


@login_manager.user_loader
def load_user(user_id):
    try:
        user = db.session.get(User, int(str(user_id).split(':')[0]))
    except (TypeError, ValueError):
        return None
    if user and secrets.compare_digest(user.get_id(), str(user_id)):
        return user
    return None


def _unique_code(model, column, prefix, digits):
    while True:
        code = prefix + random_digits(digits)
        if not model.query.filter(column == code).first():
            return code


def generate_rider_code():
    return _unique_code(RiderProfile, RiderProfile.rider_code, 'SR-', 6)


def generate_passenger_code():
    return _unique_code(PassengerProfile, PassengerProfile.passenger_code, 'PS-', 6)


def generate_trip_code():
    return _unique_code(Trip, Trip.trip_code, 'TR-', 8)


def generate_share_token():
    return secrets.token_urlsafe(18)
