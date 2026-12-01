from datetime import timedelta

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from itsdangerous import BadSignature, URLSafeTimedSerializer

from ..extensions import bcrypt, db, limiter
from ..mailer import mail_configured, send_email
from ..models import User
from ..utils import (GENDERS, is_safe_next, is_strong_password, is_valid_phone, normalize_email, random_digits,
                     utcnow)

bp = Blueprint('auth', __name__)

OTP_TTL_SECONDS = 600
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_SECONDS = 60
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
RESET_TTL_SECONDS = 1800


def issue_otp(user):
    """Create a new code for the user and deliver it. Returns False when it could not be delivered."""
    code = random_digits(6)
    user.otp_code = bcrypt.generate_password_hash(code).decode('utf-8')
    user.otp_created_at = utcnow()
    user.otp_attempts = 0
    db.session.commit()

    session.pop('demo_otp', None)
    sent = send_email(
        user.email,
        'Your SafeRide verification code',
        f'Hi {user.first_name},\n\nYour SafeRide verification code is {code}.\n'
        'It expires in 10 minutes. If you did not sign up, ignore this email.\n',
    )
    if not sent and current_app.config['ALLOW_DEMO_OTP']:
        session['demo_otp'] = code
        return True
    return sent


def _reset_serializer():
    return URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt='password-reset')


def _reset_token(user):
    # Tying the token to the current hash makes it single-use: it dies when the password changes.
    return _reset_serializer().dumps({'uid': user.id, 'sig': user.password[-12:]})


def _user_from_reset_token(token):
    try:
        data = _reset_serializer().loads(token, max_age=RESET_TTL_SECONDS)
    except BadSignature:
        return None
    user = db.session.get(User, data.get('uid'))
    if not user or user.password[-12:] != data.get('sig') or user.account_status != 'active':
        return None
    return user


@bp.route('/signup', methods=['GET', 'POST'])
@limiter.limit('10 per hour', methods=['POST'])
def signup():
    if current_user.is_authenticated:
        return redirect(url_for('account.dashboard'))
    if request.method == 'POST':
        form = request.form
        email = normalize_email(form.get('email'))
        phone = form.get('phone', '').strip()
        password = form.get('password', '')
        first_name = form.get('first_name', '').strip()[:50]
        last_name = form.get('last_name', '').strip()[:50]
        gender = form.get('gender', '').strip()

        error = None
        if not all([first_name, last_name, form.get('email', '').strip(), phone, gender, password]):
            error = 'Please fill in all required fields.'
        elif not email:
            error = 'Please enter a valid email address.'
        elif not is_valid_phone(phone):
            error = 'Please enter a valid Bangladeshi mobile number (01XXXXXXXXX).'
        elif gender not in GENDERS:
            error = 'Please select a gender.'
        elif not is_strong_password(password):
            error = 'Password must be at least 8 characters and include both letters and numbers.'
        elif password != form.get('confirm_password', ''):
            error = 'Passwords do not match.'
        elif not mail_configured() and not current_app.config['ALLOW_DEMO_OTP']:
            error = 'Sign up is unavailable right now because email delivery is not configured.'
        else:
            # An account that never finished verification must not reserve an email or phone forever.
            taken = User.query.filter((User.email == email) | (User.phone == phone)).all()
            if any(u.is_verified or u.account_status != 'active' for u in taken):
                error = 'This email or phone number is already registered.'
            else:
                for stale in taken:
                    db.session.delete(stale)
                db.session.flush()

        if error:
            flash(error, 'error')
            return render_template('signup.html', form=form), 400

        user = User(
            email=email,
            password=bcrypt.generate_password_hash(password).decode('utf-8'),
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            gender=gender,
            role='none',
            is_verified=False,
        )
        db.session.add(user)
        db.session.commit()

        session['pending_user_id'] = user.id
        if not issue_otp(user):
            flash('We could not send the verification email. Check the address or try again shortly.', 'error')
        return redirect(url_for('auth.verify_otp'))

    return render_template('signup.html', form={})


def _pending_user():
    user_id = session.get('pending_user_id')
    user = db.session.get(User, user_id) if user_id else None
    if user and user.is_verified:
        return None
    return user


@bp.route('/verify-otp', methods=['GET', 'POST'])
@limiter.limit('30 per hour', methods=['POST'])
def verify_otp():
    user = _pending_user()
    if not user:
        return redirect(url_for('auth.signup'))

    if request.method == 'POST':
        entered = request.form.get('otp', '').strip()
        expired = user.otp_created_at is None or (utcnow() - user.otp_created_at).total_seconds() > OTP_TTL_SECONDS
        if not entered:
            flash('Please enter your code.', 'error')
        elif expired or not user.otp_code:
            flash('Your code has expired. Please request a new one.', 'error')
        elif user.otp_attempts >= OTP_MAX_ATTEMPTS:
            flash('Too many wrong attempts. Please request a new code.', 'error')
        elif bcrypt.check_password_hash(user.otp_code, entered):
            user.is_verified = True
            user.otp_code = None
            user.otp_created_at = None
            user.otp_attempts = 0
            db.session.commit()
            session.clear()
            login_user(user)
            return redirect(home_url(user))
        else:
            user.otp_attempts += 1
            db.session.commit()
            flash('Invalid code. Please try again.', 'error')

    return render_template('verify_otp.html', user=user, demo_otp=session.get('demo_otp'))


@bp.route('/resend-otp', methods=['POST'])
@limiter.limit('6 per hour')
def resend_otp():
    user = _pending_user()
    if not user:
        return redirect(url_for('auth.signup'))
    if user.otp_created_at and (utcnow() - user.otp_created_at).total_seconds() < OTP_RESEND_SECONDS:
        flash('Please wait a minute before requesting another code.', 'error')
    elif issue_otp(user):
        flash('A new code has been sent.', 'success')
    else:
        flash('We could not send the verification email. Please try again shortly.', 'error')
    return redirect(url_for('auth.verify_otp'))


def home_url(user):
    """Where a signed-in user lands: the admin on the staff panel, new users on the role choice."""
    if user.is_admin:
        return url_for('admin.panel')
    if user.role == 'none':
        return url_for('account.choose_role')
    return url_for('account.dashboard')


@bp.route('/login', methods=['GET', 'POST'])
@limiter.limit('30 per hour', methods=['POST'])
def login():
    if current_user.is_authenticated:
        return redirect(home_url(current_user))
    if request.method == 'POST':
        identifier = request.form.get('identifier', '').strip()
        password = request.form.get('password', '')

        user = None
        if is_valid_phone(identifier):
            user = User.query.filter_by(phone=identifier).first()
        else:
            email = normalize_email(identifier)
            if email:
                user = User.query.filter_by(email=email).first()

        now = utcnow()
        if user and user.locked_until and user.locked_until > now:
            flash('Too many failed attempts. This account is locked for a few minutes.', 'error')
        elif user and user.check_password(password):
            user.failed_logins = 0
            user.locked_until = None
            db.session.commit()
            if user.account_status != 'active':
                flash('This account is not active. Contact support if you think this is a mistake.', 'error')
            elif not user.is_verified:
                session['pending_user_id'] = user.id
                if issue_otp(user):
                    flash('Please verify your account first. We sent you a new code.', 'error')
                else:
                    flash('Please verify your account first. We could not send a code; try resending.', 'error')
                return redirect(url_for('auth.verify_otp'))
            else:
                next_url = request.args.get('next')
                session.clear()
                login_user(user)
                return redirect(next_url if is_safe_next(next_url) else home_url(user))
        else:
            if user:
                user.failed_logins = (user.failed_logins or 0) + 1
                if user.failed_logins >= MAX_FAILED_LOGINS:
                    user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                    user.failed_logins = 0
                db.session.commit()
            flash('Invalid credentials. Please try again.', 'error')
        return render_template('login.html', identifier=identifier), 401

    return render_template('login.html', identifier='')


@bp.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for('main.home'))


@bp.route('/forgot-password', methods=['GET', 'POST'])
@limiter.limit('5 per hour', methods=['POST'])
def forgot_password():
    if request.method == 'POST':
        email = normalize_email(request.form.get('email'))
        user = User.query.filter_by(email=email).first() if email else None
        if user and user.is_verified and user.account_status == 'active':
            link = url_for('auth.reset_password', token=_reset_token(user), _external=True)
            send_email(
                user.email,
                'Reset your SafeRide password',
                f'Hi {user.first_name},\n\nUse this link to choose a new password. It works for 30 minutes:\n'
                f'{link}\n\nIf you did not ask for this, ignore this email.\n',
            )
        # Same answer either way, so the form cannot be used to find registered emails.
        flash('If that email is registered, a reset link is on its way.', 'success')
        return redirect(url_for('auth.login'))
    return render_template('forgot_password.html')


@bp.route('/reset-password/<token>', methods=['GET', 'POST'])
@limiter.limit('10 per hour', methods=['POST'])
def reset_password(token):
    user = _user_from_reset_token(token)
    if not user:
        flash('This reset link is invalid or has expired. Please request a new one.', 'error')
        return redirect(url_for('auth.forgot_password'))
    if request.method == 'POST':
        password = request.form.get('password', '')
        if not is_strong_password(password):
            flash('Password must be at least 8 characters and include both letters and numbers.', 'error')
        elif password != request.form.get('confirm_password', ''):
            flash('Passwords do not match.', 'error')
        else:
            user.password = bcrypt.generate_password_hash(password).decode('utf-8')
            user.failed_logins = 0
            user.locked_until = None
            db.session.commit()
            flash('Your password has been changed. Please log in.', 'success')
            return redirect(url_for('auth.login'))
    return render_template('reset_password.html', token=token)
