import re

import pytest

from saferide import create_app, mailer
from saferide.extensions import db
from saferide.utils import PLATE_AREAS, PLATE_CATEGORIES

PASSWORD = 'safe-pass-123'


@pytest.fixture
def app(tmp_path):
    app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': f'sqlite:///{tmp_path}/test.db',
        'SECRET_KEY': 'test-secret',
        'WTF_CSRF_ENABLED': False,
        'RATELIMIT_ENABLED': False,
        'MAIL_BACKEND': 'memory',
        'SESSION_COOKIE_SECURE': False,
        'ADMIN_EMAILS': {'admin@example.com'},
    })
    mailer.outbox.clear()
    yield app
    with app.app_context():
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()


def last_code():
    return re.search(r'\b(\d{6})\b', mailer.outbox[-1]['body']).group(1)


def signup(client, email, phone, first='Test', verify=True):
    r = client.post('/signup', data={
        'first_name': first, 'last_name': 'User', 'email': email, 'phone': phone, 'gender': 'Male',
        'password': PASSWORD, 'confirm_password': PASSWORD,
    })
    assert r.status_code == 302, r.get_data(as_text=True)
    if verify:
        assert client.post('/verify-otp', data={'otp': last_code()}).status_code == 302
    return r


def login(client, identifier, password=PASSWORD):
    return client.post('/login', data={'identifier': identifier, 'password': password})


def logout(client):
    client.post('/logout')


def become_rider(client, plate='12-3456', nid='1234567890'):
    r = client.post('/register-rider', data={
        'bike_brand': 'Honda', 'bike_model': 'Honda CB Hornet', 'plate_area': PLATE_AREAS[0],
        'plate_category': PLATE_CATEGORIES[0], 'plate_number': plate,
        'license_number': 'DK1234567L00001', 'nid_number': nid,
    })
    return r


def new_client(app):
    return app.test_client()
