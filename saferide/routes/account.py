import io
import secrets

import qrcode
from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy.exc import IntegrityError

from .. import safety
from ..extensions import bcrypt, db, limiter
from ..models import (Appeal, PassengerProfile, Rating, RiderDocument, RiderProfile, Trip, User, generate_passenger_code, generate_rider_code)
from ..utils import (GENDERS, PLATE_AREAS, PLATE_CATEGORIES, PLATE_NUMBER_RE, is_strong_password, is_valid_phone,
                     normalize_email, parse_coordinate, utcnow)

bp = Blueprint('account', __name__)


def _update_role(user):
    has_rider, has_passenger = bool(user.rider_profile), bool(user.passenger_profile)
    user.role = 'both' if has_rider and has_passenger else 'rider' if has_rider else 'passenger' if has_passenger else 'none'


@bp.route('/choose-role')
@login_required
def choose_role():
    return render_template('choose_role.html')


@bp.route('/register-rider', methods=['GET', 'POST'])
@login_required
def register_rider():
    if current_user.rider_profile:
        flash('You already have a rider profile.', 'error')
        return redirect(url_for('account.dashboard'))

    if request.method == 'POST':
        form = request.form
        bike_brand = form.get('bike_brand', '').strip()[:100]
        bike_model = form.get('bike_model', '').strip()[:100]
        plate_area = form.get('plate_area', '').strip()
        plate_category = form.get('plate_category', '').strip()
        plate_number = form.get('plate_number', '').strip()
        license_number = form.get('license_number', '').strip().upper()
        nid_number = form.get('nid_number', '').strip()

        error = None
        if not all([bike_brand, bike_model, plate_area, plate_category, plate_number, license_number, nid_number]):
            error = 'Please fill in all rider registration fields.'
        elif plate_area not in PLATE_AREAS or plate_category not in PLATE_CATEGORIES:
            error = 'Please choose a valid plate area and category.'
        elif not PLATE_NUMBER_RE.match(plate_number):
            error = 'Plate number must look like 12-3456.'
        elif _identity_error(license_number, nid_number):
            error = _identity_error(license_number, nid_number)
        elif RiderProfile.query.filter_by(plate_area=plate_area, plate_category=plate_category,
                                          plate_number=plate_number).first():
            error = 'This plate is already registered to another rider.'

        if not error:
            db.session.add(RiderProfile(
                user_id=current_user.id, bike_brand=bike_brand, bike_model=bike_model,
                plate_area=plate_area, plate_category=plate_category, plate_number=plate_number,
                license_number=license_number, nid_number=nid_number,
                status='pending', rider_code=generate_rider_code(),
            ))
            try:
                db.session.flush()
                db.session.refresh(current_user)
                _update_role(current_user)
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                error = 'This plate is already registered to another rider.'

        if error:
            flash(error, 'error')
            return render_template('register_rider.html', form=form), 400
        flash('Rider profile created. It stays marked "Not yet verified" until an admin checks your details.', 'success')
        return redirect(url_for('account.dashboard'))
    return render_template('register_rider.html', form={})


def _identity_error(license_number, nid_number):
    if not (8 <= len(license_number) <= 20 and license_number.isalnum()):
        return 'Please enter a valid driving licence number (8-20 letters and digits).'
    if not (nid_number.isdigit() and len(nid_number) in (10, 13, 17)):
        return 'NID number must be 10, 13 or 17 digits.'
    return None


@bp.route('/rider-details', methods=['POST'])
@login_required
@limiter.limit('10 per hour')
def rider_details():
    """Riders who registered before licence and NID were collected add them here."""
    rider = current_user.rider_profile
    if not rider or rider.has_documents or rider.status not in ('pending', 'rejected'):
        abort(404)
    license_number = request.form.get('license_number', '').strip().upper()
    nid_number = request.form.get('nid_number', '').strip()
    error = _identity_error(license_number, nid_number)
    if error:
        flash(error, 'error')
    else:
        rider.license_number, rider.nid_number = license_number, nid_number
        db.session.commit()
        flash('Details saved. A moderator will review them.', 'success')
    return redirect(url_for('account.dashboard'))


@bp.route('/register-passenger', methods=['GET', 'POST'])
@login_required
def register_passenger():
    if current_user.passenger_profile:
        flash('You already have a passenger profile.', 'error')
        return redirect(url_for('account.dashboard'))

    if request.method == 'POST':
        address = request.form.get('address', '').strip()[:500]
        latitude = parse_coordinate(request.form.get('latitude'), 90)
        longitude = parse_coordinate(request.form.get('longitude'), 180)
        if not address or latitude is None or longitude is None:
            flash('Please select a valid location on the map.', 'error')
            return render_template('register_passenger.html'), 400

        db.session.add(PassengerProfile(
            user_id=current_user.id, address=address, latitude=latitude, longitude=longitude,
            passenger_code=generate_passenger_code(),
        ))
        db.session.flush()
        db.session.refresh(current_user)
        _update_role(current_user)
        db.session.commit()
        return redirect(url_for('account.dashboard'))
    return render_template('register_passenger.html')


@bp.route('/dashboard')
@login_required
def dashboard():
    rider = current_user.rider_profile
    awaiting = []
    if rider:
        awaiting = Trip.query.filter_by(rider_id=rider.id, status='pending').order_by(Trip.timestamp.desc()).all()
    open_trips = (Trip.query.filter(Trip.passenger_user_id == current_user.id, Trip.status.in_(('pending', 'active')))
                  .order_by(Trip.timestamp.desc()).all())
    return render_template('dashboard.html', user=current_user, awaiting=awaiting, open_trips=open_trips,
                           document_kinds=RiderDocument.KINDS, now=utcnow())


# ── Photos, stored in the database so they survive redeploys ──

def _as_jpeg(file, max_side):
    """Re-encode an upload as a JPEG no larger than max_side, or None if it is not an image.
    Decoding and re-encoding proves the upload is a real image and strips metadata."""
    try:
        image = Image.open(file.stream)
        image = ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((max_side, max_side))
        out = io.BytesIO()
        image.save(out, format='JPEG', quality=85)
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    return out.getvalue()


@bp.route('/upload-photo', methods=['POST'])
@login_required
@limiter.limit('20 per hour')
def upload_photo():
    file = request.files.get('photo')
    if not file or not file.filename:
        return redirect(url_for('account.dashboard'))
    data = _as_jpeg(file, 400)
    if data is None:
        flash('That file is not a valid image. Please upload a PNG, JPG, GIF, or WEBP image.', 'error')
        return redirect(url_for('account.dashboard'))
    current_user.photo_data = data
    current_user.photo_updated_at = utcnow()
    db.session.commit()
    return redirect(url_for('account.dashboard'))


def _may_see_photo(owner):
    """Photos are visible to their owner, admins, and people who shared a trip with the owner."""
    if owner.id == current_user.id or current_user.is_staff:
        return True
    mine, theirs = current_user.rider_profile, owner.rider_profile
    shared = None
    if theirs:
        shared = Trip.query.filter_by(rider_id=theirs.id, passenger_user_id=current_user.id).first()
    if not shared and mine:
        shared = Trip.query.filter_by(rider_id=mine.id, passenger_user_id=owner.id).first()
    return shared is not None


@bp.route('/photo/<int:user_id>')
@login_required
@limiter.exempt
def photo(user_id):
    user = db.session.get(User, user_id)
    if not user or not user.photo_data or not _may_see_photo(user):
        abort(404)
    return send_file(io.BytesIO(user.photo_data), mimetype='image/jpeg', max_age=300)


@bp.route('/rider-documents', methods=['POST'])
@login_required
@limiter.limit('20 per hour')
def upload_rider_document():
    """Optional photos of the licence, NID and bike. Uploading a kind again replaces it."""
    rider = current_user.rider_profile
    kind = request.form.get('kind', '')
    file = request.files.get('photo')
    if not rider or kind not in RiderDocument.KINDS:
        abort(404)
    label = RiderDocument.KINDS[kind]
    if request.form.get('remove'):
        RiderDocument.query.filter_by(rider_id=rider.id, kind=kind).delete()
        db.session.commit()
        flash(f'{label} photo removed.', 'success')
    elif file and file.filename:
        data = _as_jpeg(file, 1600)
        if data is None:
            flash(f'{label} photo not saved: that file is not a valid image. Please upload a PNG, JPG or WEBP image.', 'error')
            # No #documents anchor, so the error at the top of the page is in view.
            return redirect(url_for('account.dashboard'))
        else:
            RiderDocument.query.filter_by(rider_id=rider.id, kind=kind).delete()
            db.session.add(RiderDocument(rider_id=rider.id, kind=kind, data=data))
            db.session.commit()
            flash(f'{label} photo saved.', 'success')
    return redirect(url_for('account.dashboard') + '#documents')


@bp.route('/rider-documents/<int:rider_id>/<kind>')
@login_required
@limiter.exempt
def rider_document(rider_id, kind):
    rider = db.session.get(RiderProfile, rider_id)
    if not rider or kind not in RiderDocument.KINDS:
        abort(404)
    # Identity documents: the rider and moderators only. The bike photo is also for their passengers.
    allowed = rider.user_id == current_user.id or current_user.is_moderator or (
        kind == 'bike' and (current_user.is_staff or Trip.query.filter_by(
            rider_id=rider.id, passenger_user_id=current_user.id).first() is not None))
    doc = RiderDocument.query.filter_by(rider_id=rider.id, kind=kind).first() if allowed else None
    if not doc:
        abort(404)
    resp = send_file(io.BytesIO(doc.data), mimetype='image/jpeg')
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp


@bp.route('/rider-appeal', methods=['POST'])
@login_required
@limiter.limit('5 per day')
def rider_appeal():
    rider = current_user.rider_profile
    if not rider or rider.status not in ('rejected', 'suspended'):
        abort(404)
    message = request.form.get('message', '').strip()[:1000]
    latest = rider.latest_appeal
    if latest and latest.status == 'open':
        flash('Your appeal is already waiting for a moderator.', 'error')
    elif latest and latest.status == 'declined' and utcnow() - latest.decided_at < Appeal.WAIT_AFTER_DECLINE:
        flash(f'Your last appeal was declined. You can appeal again {Appeal.WAIT_AFTER_DECLINE.days} days after that decision.', 'error')
    elif len(message) < 20:
        flash('Please explain in a sentence or two why the decision should be looked at again.', 'error')
    else:
        db.session.add(Appeal(rider_id=rider.id, message=message))
        db.session.commit()
        flash('Appeal sent. A moderator will look at it.', 'success')
    return redirect(url_for('account.dashboard'))


@bp.route('/qr/me.png')
@login_required
@limiter.exempt
def my_qr():
    if not current_user.rider_profile:
        abort(404)
    out = io.BytesIO()
    qrcode.make(current_user.rider_profile.rider_code).save(out, format='PNG')
    out.seek(0)
    return send_file(out, mimetype='image/png', max_age=3600)


# ── Profile settings ──

@bp.route('/profile', methods=['GET', 'POST'])
@login_required
@limiter.limit('10 per hour', methods=['POST'])
def profile():
    if request.method == 'POST':
        form = request.form
        first_name = form.get('first_name', '').strip()[:50]
        last_name = form.get('last_name', '').strip()[:50]
        gender = form.get('gender', '').strip()
        emergency_name = form.get('emergency_name', '').strip()[:100]
        emergency_phone = form.get('emergency_phone', '').strip()
        emergency_email_raw = form.get('emergency_email', '').strip()
        emergency_email = normalize_email(emergency_email_raw) if emergency_email_raw else None

        error = None
        if not first_name or not last_name:
            error = 'First and last name are required.'
        elif gender not in GENDERS:
            error = 'Please select a gender.'
        elif emergency_phone and not is_valid_phone(emergency_phone):
            error = 'Emergency contact phone must be a valid Bangladeshi mobile number.'
        elif emergency_email_raw and not emergency_email:
            error = 'Emergency contact email is not valid.'
        elif (emergency_phone or emergency_email) and not emergency_name:
            error = 'Please add a name for your emergency contact.'
        if error:
            flash(error, 'error')
            return render_template('profile.html', form=form), 400

        current_user.first_name = first_name
        current_user.last_name = last_name
        current_user.gender = gender
        current_user.prefers_female_rider = bool(form.get('prefers_female_rider'))
        current_user.emergency_name = emergency_name or None
        current_user.emergency_phone = emergency_phone or None
        contact_changed = emergency_email != current_user.emergency_email
        current_user.emergency_email = emergency_email
        message = 'Profile updated.'
        if contact_changed:
            current_user.emergency_token = current_user.emergency_confirmed_at = None
            if emergency_email:
                sent = safety.request_contact_confirmation(current_user)
                message += (f' We emailed {emergency_email} a link; alerts start once they agree.' if sent else
                            ' We could not email your emergency contact. Try "Send the link again" later.')
        db.session.commit()
        flash(message, 'success')
        return redirect(url_for('account.profile'))

    u = current_user
    return render_template('profile.html', form={
        'first_name': u.first_name, 'last_name': u.last_name, 'gender': u.gender or '',
        'prefers_female_rider': '1' if u.prefers_female_rider else '',
        'emergency_name': u.emergency_name or '', 'emergency_phone': u.emergency_phone or '',
        'emergency_email': u.emergency_email or '',
    })


@bp.route('/profile/emergency/resend', methods=['POST'])
@login_required
@limiter.limit('3 per hour')
def emergency_resend():
    if not current_user.emergency_email or current_user.emergency_confirmed_at:
        flash('There is no emergency contact waiting to confirm.', 'error')
    else:
        sent = safety.request_contact_confirmation(current_user)
        db.session.commit()
        flash('Link sent again.' if sent else 'The email could not be sent. Try again later.',
              'success' if sent else 'error')
    return redirect(url_for('account.profile'))


@bp.route('/emergency/<token>', methods=['GET', 'POST'])
@limiter.limit('60 per hour')
def emergency_confirm(token):
    """Page the emergency contact opens from their email to agree or decline; no account needed."""
    user = User.query.filter_by(emergency_token=token).first()
    if not user or not user.emergency_email:
        abort(404)
    answer = None
    if request.method == 'POST':
        answer = 'accept' if request.form.get('answer') == 'accept' else 'decline'
        values = {'emergency_confirmed_at': utcnow()} if answer == 'accept' else \
            {'emergency_email': None, 'emergency_token': None, 'emergency_confirmed_at': None}
        # Matched on the token, so an answer cannot land on a contact the owner switched to meanwhile.
        answered = User.query.filter_by(id=user.id, emergency_token=token).update(values)
        db.session.commit()
        if not answered:
            abort(404)
    resp = render_template('emergency_confirm.html', person=user, answer=answer,
                           confirmed=bool(user.emergency_confirmed_at))
    return resp, 200, {'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer'}


@bp.route('/profile/password', methods=['POST'])
@login_required
@limiter.limit('10 per hour')
def change_password():
    new = request.form.get('new_password', '')
    if not current_user.check_password(request.form.get('current_password', '')):
        flash('Your current password is not correct.', 'error')
    elif not is_strong_password(new):
        flash('Password must be at least 8 characters and include both letters and numbers.', 'error')
    elif new != request.form.get('confirm_password', ''):
        flash('Passwords do not match.', 'error')
    else:
        current_user.password = bcrypt.generate_password_hash(new).decode('utf-8')
        db.session.commit()
        login_user(current_user._get_current_object())  # keep this session; all others are signed out
        flash('Password changed.', 'success')
    return redirect(url_for('account.profile'))


@bp.route('/profile/delete', methods=['POST'])
@login_required
@limiter.limit('10 per hour')
def delete_account():
    user = current_user._get_current_object()
    if not user.check_password(request.form.get('password', '')):
        flash('Password is not correct. Your account was not deleted.', 'error')
        return redirect(url_for('account.profile'))

    rider = user.rider_profile
    open_filter = Trip.status.in_(('pending', 'active'))
    has_open = Trip.query.filter(Trip.passenger_user_id == user.id, open_filter).first() or (
        rider and Trip.query.filter(Trip.rider_id == rider.id, open_filter).first())
    if has_open:
        flash('Finish or cancel your open trips before deleting your account.', 'error')
        return redirect(url_for('account.profile'))

    # Trip records are safety evidence for the other party, so they are kept but stripped of this
    # person's details.
    Trip.query.filter_by(passenger_user_id=user.id).update(
        {'passenger_name': 'Deleted user', 'passenger_phone': '', 'passenger_user_id': None})
    if user.passenger_profile:
        db.session.delete(user.passenger_profile)
    if rider:
        rider.status = 'suspended'
        rider.plate_area = rider.plate_category = rider.plate_number = None
        rider.license_number = rider.nid_number = None
        RiderDocument.query.filter_by(rider_id=rider.id).delete()
        Appeal.query.filter_by(rider_id=rider.id).update({'message': '', 'reply': None})
    user.email = f'deleted-{user.id}@deleted.invalid'
    user.phone = f'deleted-{user.id}'
    user.first_name, user.last_name = 'Deleted', 'user'
    user.gender = None
    user.password = bcrypt.generate_password_hash(secrets.token_hex(16)).decode('utf-8')
    user.photo_data = user.photo_updated_at = None
    user.emergency_name = user.emergency_phone = user.emergency_email = None
    user.emergency_token = user.emergency_confirmed_at = None
    Rating.query.filter_by(rater_id=user.id).update({'comment': None})
    user.account_status = 'deleted'
    db.session.commit()

    logout_user()
    session.clear()
    flash('Your account has been deleted.', 'success')
    return redirect(url_for('main.home'))
