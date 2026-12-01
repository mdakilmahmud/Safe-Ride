import re
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from email_validator import EmailNotValidError, validate_email

BD_OFFSET = timedelta(hours=6)
PHONE_RE = re.compile(r'^01[3-9]\d{8}$')
PLATE_NUMBER_RE = re.compile(r'^\d{2}-\d{4}$')
PLATE_AREAS = (
    'ঢাকা মেট্রো', 'চট্ট মেট্রো', 'খুলনা মেট্রো', 'রাজশাহী মেট্রো',
    'সিলেট মেট্রো', 'বরিশাল মেট্রো', 'রংপুর মেট্রো', 'গাজীপুর মেট্রো',
)
PLATE_CATEGORIES = ('হ', 'ল')
GENDERS = ('Male', 'Female', 'Prefer not to say')
MAX_FARE = Decimal('100000')


def utcnow():
    """Naive UTC timestamp, the form every DateTime column stores."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def bd_time(value, fmt='%d %b %Y, %I:%M %p'):
    if not value:
        return '—'
    return (value + BD_OFFSET).strftime(fmt)


def money(value):
    if value is None:
        return '—'
    value = Decimal(str(value)).quantize(Decimal('0.01'))
    if value == value.to_integral():
        return f'{int(value):,}'
    return f'{value:,.2f}'


def normalize_email(email):
    """Return the canonical lower-case address, or None when it is not valid."""
    try:
        email = validate_email((email or '').strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        return None
    return email if len(email) <= 150 else None  # the database columns hold 150 characters


def is_valid_phone(phone):
    return bool(PHONE_RE.match(phone or ''))


def is_strong_password(password):
    # bcrypt only reads the first 72 bytes, so longer passwords are refused.
    if len(password) < 8 or len(password.encode('utf-8')) > 72:
        return False
    return any(c.isalpha() for c in password) and any(c.isdigit() for c in password)


def parse_coordinate(value, limit):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or abs(number) > limit:
        return None
    return number


def parse_fare(value):
    try:
        fare = Decimal((value or '').strip()).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        return None
    if not fare.is_finite() or fare <= 0 or fare > MAX_FARE:
        return None
    return fare


def random_digits(n):
    return ''.join(secrets.choice('0123456789') for _ in range(n))


def is_safe_next(target):
    if not target:
        return False
    parts = urlsplit(target)
    return not parts.scheme and not parts.netloc and target.startswith('/') and not target.startswith('//')
