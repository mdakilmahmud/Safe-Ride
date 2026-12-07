import io
import re
from datetime import timedelta
import json

from PIL import Image

from saferide import mailer, safety
from saferide.extensions import db
from saferide.models import Appeal, Rating, RiderDocument, RiderProfile, Trip, User
from saferide.utils import utcnow
from tests.conftest import PASSWORD, become_rider, last_code, login, logout, new_client, signup


def make_trip(app, fare='120'):
    """A rider and a passenger with one pending trip. Returns (rider client, passenger client, trip code)."""
    rider, passenger = new_client(app), new_client(app)
    signup(rider, 'rider@example.com', '01711111111', 'Rina')
    assert become_rider(rider).status_code == 302
    signup(passenger, 'pax@example.com', '01811111111', 'Pia')
    with app.app_context():
        code = RiderProfile.query.one().rider_code
    r = passenger.post('/trip', data={'rider_code': code, 'destination': 'Dhanmondi', 'fare': fare})
    assert r.status_code == 302, r.get_data(as_text=True)
    return rider, passenger, r.headers['Location'].rsplit('/', 1)[-1]


# ── Signup and OTP ──

def test_otp_is_emailed_and_never_shown(client):
    signup(client, 'New@Example.com', '01711111111', verify=False)
    assert mailer.outbox[-1]['to'] == 'new@example.com'
    page = client.get('/verify-otp').get_data(as_text=True)
    assert last_code() not in page and 'Demo Mode' not in page


def test_brevo_is_used_when_configured(app, monkeypatch):
    sent = {}

    class Response:
        status = 201
        def __enter__(self): return self
        def __exit__(self, *args): return False

    def fake_urlopen(req, timeout):
        sent.update(url=req.full_url, key=req.get_header('Api-key'), body=json.loads(req.data))
        return Response()

    monkeypatch.setattr(mailer.urllib.request, 'urlopen', fake_urlopen)
    app.config.update(MAIL_BACKEND='auto', BREVO_API_KEY='k', RESEND_API_KEY='unused',
                      MAIL_FROM='SafeRide <owner@example.com>')
    with app.app_context():
        assert mailer.mail_configured() and mailer.send_email('to@example.com', 'Hi', 'Body')
    assert sent['url'] == 'https://api.brevo.com/v3/smtp/email' and sent['key'] == 'k'
    assert sent['body'] == {'sender': {'name': 'SafeRide', 'email': 'owner@example.com'},
                            'to': [{'email': 'to@example.com'}], 'subject': 'Hi', 'textContent': 'Body'}


def test_signup_fails_without_email_delivery(app, client):
    app.config['MAIL_BACKEND'] = 'auto'
    r = client.post('/signup', data={
        'first_name': 'A', 'last_name': 'B', 'email': 'a@example.com', 'phone': '01711111111', 'gender': 'Male',
        'password': PASSWORD, 'confirm_password': PASSWORD,
    }, follow_redirects=True)
    assert 'Demo Mode' not in r.get_data(as_text=True)
    with app.app_context():
        assert not User.query.filter_by(is_verified=True).count()


def test_wrong_otp_is_capped(app, client):
    signup(client, 'a@example.com', '01711111111', verify=False)
    code = last_code()
    wrong = '000000' if code != '000000' else '111111'
    for _ in range(5):
        client.post('/verify-otp', data={'otp': wrong})
    client.post('/verify-otp', data={'otp': code})
    with app.app_context():
        assert not User.query.one().is_verified


def test_signup_validation(client):
    base = {'first_name': 'A', 'last_name': 'B', 'email': 'a@example.com', 'phone': '01711111111',
            'gender': 'Male', 'password': PASSWORD, 'confirm_password': PASSWORD}
    for field, value in (('phone', '12345678901'), ('phone', '01211111111'), ('email', 'nope'),
                         ('password', 'short1'), ('gender', 'x')):
        r = client.post('/signup', data={**base, field: value})
        assert r.status_code == 400, (field, value)
        assert 'value="A"' in r.get_data(as_text=True)  # input is kept


def test_unverified_signup_does_not_squat(app, client):
    signup(client, 'a@example.com', '01711111111', 'Squatter', verify=False)
    other = new_client(app)
    signup(other, 'A@example.com', '01711111111', 'Owner')
    with app.app_context():
        assert User.query.one().first_name == 'Owner'


def test_duplicate_verified_account_rejected(app, client):
    signup(client, 'a@example.com', '01711111111')
    other = new_client(app)
    r = other.post('/signup', data={'first_name': 'A', 'last_name': 'B', 'email': 'A@EXAMPLE.com',
                                    'phone': '01911111111', 'gender': 'Male', 'password': PASSWORD,
                                    'confirm_password': PASSWORD})
    assert r.status_code == 400


# ── Login ──

def test_login_lockout(app, client):
    signup(client, 'a@example.com', '01711111111')
    logout(client)
    for _ in range(5):
        login(client, 'a@example.com', 'wrong-pass-1')
    login(client, 'a@example.com')
    assert client.get('/dashboard').status_code == 302
    with app.app_context():
        assert User.query.one().locked_until is not None


def test_login_by_phone_and_safe_redirect(client):
    signup(client, 'a@example.com', '01711111111')
    logout(client)
    r = client.post('/login?next=https://evil.example/', data={'identifier': '01711111111', 'password': PASSWORD})
    assert r.status_code == 302 and 'evil' not in r.headers['Location']
    assert client.get('/dashboard').status_code == 200


def test_logout_requires_post(client):
    signup(client, 'a@example.com', '01711111111')
    assert client.get('/logout').status_code == 405


def test_password_reset(app, client):
    signup(client, 'a@example.com', '01711111111')
    logout(client)
    other = new_client(app)
    login(other, 'a@example.com')
    client.post('/forgot-password', data={'email': 'a@example.com'})
    link = [w for w in mailer.outbox[-1]['body'].split() if '/reset-password/' in w][0]
    path = '/' + link.split('/', 3)[3]
    assert client.post(path, data={'password': 'new-pass-456', 'confirm_password': 'new-pass-456'}).status_code == 302
    assert client.get(path).status_code == 302  # single use
    assert other.get('/dashboard').status_code == 302  # sessions from before the reset are signed out
    login(client, 'a@example.com', 'new-pass-456')
    assert client.get('/dashboard').status_code == 200


def test_forgot_password_does_not_reveal_accounts(client):
    before = len(mailer.outbox)
    r = client.post('/forgot-password', data={'email': 'nobody@example.com'}, follow_redirects=True)
    assert r.status_code == 200 and len(mailer.outbox) == before


# ── Riders ──

def test_rider_registration_validates_and_plates_are_unique(app, client):
    signup(client, 'a@example.com', '01711111111')
    assert become_rider(client, plate='abc').status_code == 400
    assert become_rider(client).status_code == 302
    other = new_client(app)
    signup(other, 'b@example.com', '01811111111')
    assert become_rider(other).status_code == 400
    with app.app_context():
        rider = RiderProfile.query.one()
        assert rider.status == 'pending' and rider.rider_code.startswith('SR-')


def test_dashboard_shows_bike_and_plate(client):
    signup(client, 'a@example.com', '01711111111')
    become_rider(client)
    page = client.get('/dashboard').get_data(as_text=True)
    assert 'Honda CB Hornet' in page and '12-3456' in page and 'Not yet verified' in page
    assert client.get('/qr/me.png').mimetype == 'image/png'


def test_legacy_rider_can_add_licence_and_nid(app, client):
    signup(client, 'a@example.com', '01711111111')
    become_rider(client)
    with app.app_context():
        RiderProfile.query.one().license_number = None
        db.session.commit()
    assert 'action="/rider-details"' in client.get('/dashboard').get_data(as_text=True)
    client.post('/rider-details', data={'license_number': 'dk1234567l00001', 'nid_number': '1234567890'})
    with app.app_context():
        assert RiderProfile.query.one().license_number == 'DK1234567L00001'
    assert client.post('/rider-details', data={'license_number': 'X' * 10, 'nid_number': '1' * 10}).status_code == 404


def test_sos_can_be_raised_by_both_people(app):
    rider, passenger, code = make_trip(app)
    rider.post('/profile', data={'first_name': 'Rina', 'last_name': 'User', 'gender': 'Female',
                                 'emergency_name': 'Dad', 'emergency_email': 'dad@example.com'})
    before = len(mailer.outbox)
    passenger.post(f'/trips/{code}/sos')  # no contact set
    assert len(mailer.outbox) == before
    rider.post(f'/trips/{code}/sos')
    assert mailer.outbox[-1]['to'] == 'dad@example.com'


def test_suspended_unverified_account_cannot_be_replaced(app, client):
    signup(client, 'a@example.com', '01711111111', verify=False)
    with app.app_context():
        User.query.one().account_status = 'suspended'
        db.session.commit()
    r = new_client(app).post('/signup', data={'first_name': 'A', 'last_name': 'B', 'email': 'a@example.com',
                                              'phone': '01911111111', 'gender': 'Male', 'password': PASSWORD,
                                              'confirm_password': PASSWORD})
    assert r.status_code == 400


# ── Trips ──

def test_trip_needs_rider_confirmation(app):
    rider, passenger, code = make_trip(app)
    with app.app_context():
        trip = Trip.query.one()
        assert trip.status == 'pending' and trip.passenger_name == 'Pia User' and str(trip.fare) == '120.00'
    passenger.post(f'/trips/{code}/confirm')  # only the rider can confirm
    with app.app_context():
        assert Trip.query.one().status == 'pending'
    assert rider.post(f'/trips/{code}/confirm').status_code == 302
    assert passenger.post(f'/trips/{code}/complete').status_code == 302
    with app.app_context():
        trip = Trip.query.one()
        assert trip.status == 'completed' and trip.ended_at


def test_passenger_identity_cannot_be_forged(app):
    rider, passenger, _ = make_trip(app)
    with app.app_context():
        code = RiderProfile.query.one().rider_code
    passenger.post('/trip', data={'rider_code': code, 'destination': 'X', 'fare': '50',
                                  'passenger_name': 'Someone Else', 'passenger_phone': '01999999999'})
    with app.app_context():
        assert {t.passenger_name for t in Trip.query.all()} == {'Pia User'}


def test_cannot_log_trip_with_self_or_bad_input(app):
    rider, passenger, _ = make_trip(app)
    with app.app_context():
        code = RiderProfile.query.one().rider_code
    assert rider.post('/trip', data={'rider_code': code, 'destination': 'X', 'fare': '50'}).status_code == 400
    for fare in ('-5', '0', 'abc', '9999999', 'nan'):
        assert passenger.post('/trip', data={'rider_code': code, 'destination': 'X', 'fare': fare}).status_code == 400
    r = passenger.post('/trip', data={'rider_code': 'SR-00000000', 'destination': 'Keep me', 'fare': '50'})
    assert r.status_code == 400 and 'Keep me' in r.get_data(as_text=True)


def test_history_and_trip_pages_are_private(app):
    rider, passenger, code = make_trip(app)
    stranger = new_client(app)
    signup(stranger, 'x@example.com', '01911111111', 'Stranger')
    assert 'Dhanmondi' not in stranger.get('/history').get_data(as_text=True)
    assert stranger.get(f'/trips/{code}').status_code == 404
    assert stranger.post(f'/trips/{code}/sos').status_code == 404
    assert 'Dhanmondi' in passenger.get('/history').get_data(as_text=True)
    assert 'Dhanmondi' in rider.get('/history').get_data(as_text=True)
    assert new_client(app).get('/history').status_code == 302


def test_share_link_is_read_only_and_hides_phone(app):
    rider, passenger, code = make_trip(app)
    with app.app_context():
        token = Trip.query.one().share_token
    anon = new_client(app)
    page = anon.get(f'/share/{token}').get_data(as_text=True)
    assert 'Rina User' in page and '12-3456' in page
    assert '01811111111' not in page and '01711111111' not in page
    assert anon.get('/share/wrong-token').status_code == 404


def add_contact(app, client, agree=True):
    """Give the passenger an emergency contact, who agrees through the emailed link unless told not to."""
    client.post('/profile', data={'first_name': 'Pia', 'last_name': 'User', 'gender': 'Female',
                                  'emergency_name': 'Mum', 'emergency_email': 'mum@example.com'})
    link = re.search(r'/emergency/[\w-]+', mailer.outbox[-1]['body']).group(0)
    if agree:
        assert 'Thank you' in new_client(app).post(link, data={'answer': 'accept'}).get_data(as_text=True)
    return link


def test_sos_emails_confirmed_contact_at_most_three_times(app):
    rider, passenger, code = make_trip(app)
    add_contact(app, passenger)
    rider.post(f'/trips/{code}/confirm')
    passenger.post(f'/trips/{code}/location', json={'lat': 23.78, 'lng': 90.4})
    mailer.outbox.clear()
    for _ in range(5):
        assert passenger.post(f'/trips/{code}/sos').status_code == 302
    assert len(mailer.outbox) == 3
    mail = mailer.outbox[-1]
    assert mail['to'] == 'mum@example.com' and '12-3456' in mail['body'] and '/share/' in mail['body']
    assert 'mlat=23.78000' in mail['body']
    with app.app_context():
        assert Trip.query.one().sos_at


def test_contact_gets_no_alerts_until_they_agree_and_can_decline(app):
    rider, passenger, code = make_trip(app)
    link = add_contact(app, passenger, agree=False)
    assert mailer.outbox[-1]['to'] == 'mum@example.com'
    anon = new_client(app)
    assert 'Pia User' in anon.get(link).get_data(as_text=True)  # opening the link alone agrees to nothing
    rider.post(f'/trips/{code}/confirm')
    mailer.outbox.clear()
    passenger.post(f'/trips/{code}/sos')
    assert mailer.outbox == []
    anon.post(link, data={'answer': 'decline'})
    with app.app_context():
        user = User.query.filter_by(email='pax@example.com').one()
        assert user.emergency_email is None and user.emergency_token is None
    assert anon.get(link).status_code == 404


def test_changing_the_contact_email_needs_a_new_agreement(app):
    rider, passenger, code = make_trip(app)
    add_contact(app, passenger)
    passenger.post('/profile', data={'first_name': 'Pia', 'last_name': 'User', 'gender': 'Female',
                                     'emergency_name': 'Dad', 'emergency_email': 'dad@example.com'})
    assert mailer.outbox[-1]['to'] == 'dad@example.com'
    with app.app_context():
        assert User.query.filter_by(email='pax@example.com').one().alert_email is None


def test_overdue_trip_alerts_passenger_and_contact_once(app):
    rider, passenger, code = make_trip(app)
    add_contact(app, passenger)
    rider.post(f'/trips/{code}/confirm')
    with app.app_context():
        trip = Trip.query.one()
        assert trip.expected_minutes == 30
        assert trip.check_in_due_at - trip.confirmed_at == timedelta(minutes=45)
    mailer.outbox.clear()
    app.config['OVERDUE_CHECK_SECONDS'] = 0
    passenger.get('/')
    assert mailer.outbox == []  # not overdue yet
    with app.app_context():
        due = Trip.query.one().check_in_due_at
    assert passenger.post(f'/trips/{code}/extend').status_code == 302
    with app.app_context():
        assert Trip.query.one().check_in_due_at == due + timedelta(minutes=15)  # added to the deadline
        Trip.query.update({'check_in_due_at': utcnow() - timedelta(minutes=1)})
        db.session.commit()
    passenger.get('/')
    passenger.get('/')
    assert sorted(m['to'] for m in mailer.outbox) == ['mum@example.com', 'pax@example.com']
    assert 'longer than planned' in passenger.get(f'/trips/{code}').get_data(as_text=True)
    token_page = new_client(app).get('/share/' + share_token(app) + '/live').get_json()
    assert token_page['overdue'] is True


def test_overdue_alert_is_retried_when_no_email_goes_out_and_links_use_trusted_host(app, monkeypatch):
    rider, passenger, code = make_trip(app)
    add_contact(app, passenger)
    rider.post(f'/trips/{code}/confirm')
    with app.app_context():
        Trip.query.update({'check_in_due_at': utcnow() - timedelta(minutes=1)})
        db.session.commit()
    app.config['TRUSTED_HOSTS'] = ['saferide.example']
    runner = app.test_cli_runner()
    monkeypatch.setattr(safety, 'send_email', lambda *a: False)
    assert '0 overdue' in runner.invoke(args=['check-overdue']).output
    monkeypatch.undo()
    mailer.outbox.clear()
    assert '1 overdue' in runner.invoke(args=['check-overdue']).output  # no request, so no Host to trust
    assert len(mailer.outbox) == 2
    assert all('https://saferide.example/' in m['body'] for m in mailer.outbox)
    assert '0 overdue' in runner.invoke(args=['check-overdue']).output


def test_sos_location_survives_the_trip_ending(app):
    rider, passenger, code = make_trip(app)
    rider.post(f'/trips/{code}/confirm')
    passenger.post(f'/trips/{code}/location', json={'lat': 23.78, 'lng': 90.4})
    passenger.post(f'/trips/{code}/sos')
    rider.post(f'/trips/{code}/complete')
    with app.app_context():
        trip = Trip.query.one()
        assert trip.status == 'completed' and trip.live_lat == 23.78
    assert passenger.post(f'/trips/{code}/sos').status_code == 302  # closed trip: nothing new is flagged


def test_contact_answer_is_refused_once_the_owner_switched_contact(app):
    rider, passenger, code = make_trip(app)
    link = add_contact(app, passenger, agree=False)
    passenger.post('/profile', data={'first_name': 'Pia', 'last_name': 'User', 'gender': 'Female',
                                     'emergency_name': 'Dad', 'emergency_email': 'dad@example.com'})
    assert new_client(app).post(link, data={'answer': 'accept'}).status_code == 404
    with app.app_context():
        assert User.query.filter_by(email='pax@example.com').one().alert_email is None


def share_token(app):
    with app.app_context():
        return Trip.query.one().share_token


def test_live_location_shows_on_share_link_and_is_wiped_when_trip_ends(app):
    rider, passenger, code = make_trip(app)
    rider.post(f'/trips/{code}/confirm')
    live = '/share/' + share_token(app) + '/live'
    anon = new_client(app)
    assert anon.get(live).get_json()['location'] is None
    outsider = new_client(app)
    signup(outsider, 'other@example.com', '01911111111')
    assert outsider.post(f'/trips/{code}/location', json={'lat': 1, 'lng': 1}).status_code == 404
    assert passenger.post(f'/trips/{code}/location', json={'lat': 'x', 'lng': 90}).status_code == 400
    assert passenger.post(f'/trips/{code}/location', json={'lat': 23.78, 'lng': 90.4}).status_code == 204
    data = anon.get(live).get_json()
    assert data['status'] == 'active' and data['location']['lat'] == 23.78
    assert passenger.post(f'/trips/{code}/location', json={'stop': 1}).status_code == 204
    assert anon.get(live).get_json()['location'] is None
    passenger.post(f'/trips/{code}/location', json={'lat': 23.78, 'lng': 90.4})
    passenger.post(f'/trips/{code}/complete')
    assert anon.get(live).get_json()['location'] is None
    assert passenger.post(f'/trips/{code}/location', json={'lat': 23.78, 'lng': 90.4}).status_code == 409
    with app.app_context():
        assert Trip.query.one().live_lat is None


def test_ratings_only_after_completion_once_each_and_feed_the_trust_score(app):
    rider, passenger, code = make_trip(app)
    rider.post(f'/trips/{code}/confirm')
    passenger.post(f'/trips/{code}/rate', data={'stars': '5'})
    with app.app_context():
        assert Rating.query.count() == 0
    passenger.post(f'/trips/{code}/complete')
    passenger.post(f'/trips/{code}/rate', data={'stars': '9'})
    passenger.post(f'/trips/{code}/rate', data={'stars': '4', 'comment': 'Careful rider'})
    passenger.post(f'/trips/{code}/rate', data={'stars': '1'})
    rider.post(f'/trips/{code}/rate', data={'stars': '5'})
    with app.app_context():
        rider_user = User.query.filter_by(email='rider@example.com').one()
        rep = rider_user.reputation
        assert (rep.count, rep.average, rep.score) == (1, 4.0, None)
        assert User.query.filter_by(email='pax@example.com').one().reputation.average == 5.0
        trip = Trip.query.one()
        db.session.add_all([Rating(trip_id=trip.id, rater_id=1000 + i, ratee_id=rider_user.id, stars=5)
                            for i in range(2)])
        db.session.commit()
        assert rider_user.reputation.score == 79
    page = passenger.get(f'/trips/{code}').get_data(as_text=True)
    assert 'You gave 4 out of 5' in page and 'trust score 79/100' in page
    assert 'Careful rider' not in page


def test_incident_report_reaches_admin(app):
    rider, passenger, code = make_trip(app)
    r = passenger.post(f'/trips/{code}/report', data={'category': 'Unsafe riding',
                                                      'description': 'Rider ran two red lights.'})
    assert r.status_code == 302
    admin = new_client(app)
    signup(admin, 'admin@example.com', '01611111111', 'Admin')
    assert 'Rider ran two red lights.' in admin.get('/admin').get_data(as_text=True)


# ── Admin ──

def test_admin_panel_is_restricted_and_can_verify_and_suspend(app):
    rider, passenger, code = make_trip(app)
    assert passenger.get('/admin').status_code in (403, 404)
    admin = new_client(app)
    signup(admin, 'admin@example.com', '01611111111', 'Admin')
    with app.app_context():
        rider_id, rider_code, rider_user = RiderProfile.query.one().id, RiderProfile.query.one().rider_code, \
            RiderProfile.query.one().user_id
    assert admin.post(f'/admin/riders/{rider_id}/verify').status_code == 302
    assert 'Verified rider' in passenger.get(f'/trips/{code}').get_data(as_text=True)

    admin.post(f'/admin/riders/{rider_id}/suspend')
    r = passenger.post('/trip', data={'rider_code': rider_code, 'destination': 'X', 'fare': '50'})
    assert r.status_code == 400

    admin.post(f'/admin/users/{rider_user}/suspend')
    assert rider.get('/dashboard').status_code == 302  # suspended accounts are signed out


def _staff_setup(app):
    """A trip, the admin, and one extra user who is promoted in each test."""
    rider, passenger, code = make_trip(app)
    admin = new_client(app)
    r = admin.post('/signup', data={'first_name': 'Admin', 'last_name': 'User', 'email': 'admin@example.com',
                                    'phone': '01611111111', 'gender': 'Male', 'password': PASSWORD,
                                    'confirm_password': PASSWORD})
    assert r.status_code == 302
    # The admin lands on the panel and is never sent to choose rider or passenger.
    assert admin.post('/verify-otp', data={'otp': last_code()}).headers['Location'].endswith('/admin')
    helper = new_client(app)
    signup(helper, 'helper@example.com', '01622222222', 'Helper')
    with app.app_context():
        ids = {
            'helper': User.query.filter_by(email='helper@example.com').one().id,
            'rider': RiderProfile.query.one().id,
            'rider_user': RiderProfile.query.one().user_id,
        }
    return admin, helper, passenger, code, ids


def test_new_users_are_sent_to_choose_a_role(app, client):
    signup(client, 'new@example.com', '01712345678', verify=False)
    assert client.post('/verify-otp', data={'otp': last_code()}).headers['Location'].endswith('/choose-role')
    logout(client)
    assert login(client, 'new@example.com').headers['Location'].endswith('/choose-role')


def test_only_the_admin_can_grant_staff_roles(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    assert helper.get('/admin').status_code == 404
    assert helper.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'moderator'}).status_code == 404
    assert admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'owner'}).status_code == 404

    assert admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'moderator'}).status_code == 302
    assert helper.get('/admin').status_code == 200
    # A moderator cannot promote anyone, including themselves.
    assert helper.post(f"/admin/users/{ids['rider_user']}/staff-role", data={'staff_role': 'moderator'}).status_code == 404

    admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': ''})
    assert helper.get('/admin').status_code == 404


def test_moderator_can_verify_and_suspend_but_not_touch_staff(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'moderator'})
    assert helper.post(f"/admin/riders/{ids['rider']}/verify").status_code == 302
    assert 'Verified rider' in passenger.get(f'/trips/{code}').get_data(as_text=True)
    assert helper.get(f'/trips/{code}').status_code == 200  # staff can open any trip

    with app.app_context():
        admin_id = User.query.filter_by(email='admin@example.com').one().id
    helper.post(f'/admin/users/{admin_id}/suspend')
    assert admin.get('/admin').status_code == 200
    helper.post(f"/admin/users/{ids['rider_user']}/suspend")
    with app.app_context():
        assert db.session.get(User, ids['rider_user']).account_status == 'suspended'


def test_support_can_review_but_not_moderate(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'support'})
    page = helper.get('/admin')
    assert page.status_code == 200 and '/suspend' not in page.get_data(as_text=True)
    assert helper.get(f'/trips/{code}').status_code == 200
    assert helper.post(f"/admin/riders/{ids['rider']}/verify").status_code == 404
    assert helper.post(f"/admin/users/{ids['rider_user']}/suspend").status_code == 404

    assert 'DK1234567L00001' not in page.get_data(as_text=True)  # licence and NID are for verifiers only
    assert 'DK1234567L00001' in admin.get('/admin').get_data(as_text=True)

    passenger.post(f'/trips/{code}/report', data={'category': 'Fare dispute', 'description': 'Asked for double the fare.'})
    with app.app_context():
        from saferide.models import IncidentReport
        incident_id = IncidentReport.query.one().id
    assert helper.post(f'/admin/incidents/{incident_id}/resolve').status_code == 302


def test_rider_without_documents_cannot_be_verified_and_users_are_searchable(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    with app.app_context():
        rider = db.session.get(RiderProfile, ids['rider'])
        rider.license_number = rider.nid_number = None
        db.session.commit()
    admin.post(f"/admin/riders/{ids['rider']}/verify")
    with app.app_context():
        assert db.session.get(RiderProfile, ids['rider']).status == 'pending'

    found = admin.get('/admin?q=helper@').get_data(as_text=True)
    assert 'helper@example.com' in found and f"/admin/users/{ids['rider_user']}/staff-role" not in found

def test_rejected_rider_can_add_documents_but_stays_rejected(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    with app.app_context():
        rider = db.session.get(RiderProfile, ids['rider'])
        rider.license_number = rider.nid_number = None
        rider.status = 'rejected'
        rider_email = rider.user.email
        db.session.commit()
    rider_client = new_client(app)
    login(rider_client, rider_email)
    r = rider_client.post('/rider-details', data={'license_number': 'DK1234567L00001', 'nid_number': '1234567890'})
    assert r.status_code == 302
    with app.app_context():
        rider = db.session.get(RiderProfile, ids['rider'])
        assert rider.has_documents and rider.status == 'rejected'  # only a moderator can reinstate
    assert admin.post(f"/admin/riders/{ids['rider']}/verify").status_code == 302
    with app.app_context():
        assert db.session.get(RiderProfile, ids['rider']).status == 'verified'

# ── Photos and account ──

def _png():
    buf = io.BytesIO()
    Image.new('RGB', (40, 40), 'red').save(buf, 'PNG')
    buf.seek(0)
    return buf


def test_photo_upload_checks_content_and_access(app):
    rider, passenger, code = make_trip(app)
    bad = rider.post('/upload-photo', data={'photo': (io.BytesIO(b'<script>alert(1)</script>'), 'x.png')},
                     content_type='multipart/form-data', follow_redirects=True)
    assert 'has_photo' not in bad.get_data(as_text=True)
    with app.app_context():
        assert not User.query.filter_by(email='rider@example.com').one().photo_data
    rider.post('/upload-photo', data={'photo': (_png(), 'me.png')}, content_type='multipart/form-data')
    with app.app_context():
        uid = User.query.filter_by(email='rider@example.com').one().id
    assert rider.get(f'/photo/{uid}').mimetype == 'image/jpeg'
    assert passenger.get(f'/photo/{uid}').status_code == 200  # shares a trip
    stranger = new_client(app)
    signup(stranger, 'x@example.com', '01911111111')
    assert stranger.get(f'/photo/{uid}').status_code == 404


def test_delete_account_anonymises_trips(app):
    rider, passenger, code = make_trip(app)
    passenger.post('/profile/delete', data={'password': PASSWORD})  # blocked while a trip is open
    passenger.post(f'/trips/{code}/cancel')
    passenger.post('/profile/delete', data={'password': 'wrong'})
    with app.app_context():
        assert User.query.filter_by(email='pax@example.com').count() == 1
    assert passenger.post('/profile/delete', data={'password': PASSWORD}).status_code == 302
    with app.app_context():
        trip = Trip.query.one()
        assert 'Pia' not in trip.passenger_name and '01811111111' not in (trip.passenger_phone or '')
        assert not User.query.filter_by(email='pax@example.com').count()
    assert login(passenger, 'pax@example.com').status_code != 302
    again = new_client(app)
    signup(again, 'pax@example.com', '01811111111')  # email and phone are free again


# ── Hardening ──

def test_security_headers_and_cookies(app, client):
    r = client.get('/')
    for header in ('Content-Security-Policy', 'X-Frame-Options', 'X-Content-Type-Options', 'Referrer-Policy'):
        assert header in r.headers
    assert 'cdn.tailwindcss.com' not in r.get_data(as_text=True)
    assert app.config['SESSION_COOKIE_HTTPONLY'] and app.config['SESSION_COOKIE_SAMESITE'] == 'Lax'
    assert client.get('/nope').status_code == 404


def test_csrf_is_enforced(app):
    app.config['WTF_CSRF_ENABLED'] = True
    assert app.test_client().post('/login', data={'identifier': 'a', 'password': 'b'}).status_code == 400


def test_public_pages_render(client):
    for path in ('/', '/about', '/changelog', '/login', '/signup', '/forgot-password', '/robots.txt'):
        assert client.get(path).status_code == 200, path


def test_logged_in_pages_render(app):
    rider, passenger, code = make_trip(app)
    for c in (rider, passenger):
        for path in ('/dashboard', '/profile', '/history', '/trip', f'/trips/{code}', '/choose-role'):
            assert c.get(path).status_code == 200, path
    assert passenger.get('/register-rider').status_code == 200
    assert rider.get('/register-passenger').status_code == 200


# ── Rider trust: optional document photos, appeals, rider preference ──

def _upload_doc(client, kind, payload=None):
    return client.post('/rider-documents', data={'kind': kind, 'photo': (payload or _png(), 'doc.png')},
                       content_type='multipart/form-data', follow_redirects=True)


def test_document_photos_are_optional_and_private(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    rider = new_client(app)
    login(rider, 'rider@example.com')
    rid = ids['rider']
    # A rider with no photos at all can still be verified.
    assert admin.post(f'/admin/riders/{rid}/verify').status_code == 302
    with app.app_context():
        assert db.session.get(RiderProfile, rid).status == 'verified'

    assert 'not a valid image' in _upload_doc(rider, 'nid', io.BytesIO(b'<script>')).get_data(as_text=True)
    assert rider.post('/rider-documents', data={'kind': 'passport', 'photo': (_png(), 'a.png')},
                      content_type='multipart/form-data').status_code == 404
    for kind in ('licence', 'nid', 'bike'):
        assert 'photo saved' in _upload_doc(rider, kind).get_data(as_text=True)
    _upload_doc(rider, 'nid')  # uploading again replaces, never duplicates
    with app.app_context():
        assert RiderDocument.query.count() == 3

    assert rider.get(f'/rider-documents/{rid}/nid').mimetype == 'image/jpeg'
    assert admin.get(f'/rider-documents/{rid}/nid').status_code == 200
    # The passenger on this rider's trip sees the bike, never the identity documents.
    assert passenger.get(f'/rider-documents/{rid}/bike').status_code == 200
    assert passenger.get(f'/rider-documents/{rid}/nid').status_code == 404
    assert passenger.get(f'/rider-documents/{rid}/licence').status_code == 404
    # Someone who only drove this person as a passenger has no reason to see their bike.
    assert become_rider(passenger, plate='65-4321', nid='9876543210').status_code == 302
    _upload_doc(passenger, 'bike')
    with app.app_context():
        other_id = RiderProfile.query.filter(RiderProfile.id != rid).one().id
    assert rider.get(f'/rider-documents/{other_id}/bike').status_code == 404
    # Support staff review trips, so they see the bike like a passenger does, but not identity documents.
    assert helper.get(f'/rider-documents/{rid}/bike').status_code == 404
    admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'support'})
    assert helper.get(f'/rider-documents/{rid}/bike').status_code == 200
    for kind in ('licence', 'nid'):
        assert helper.get(f'/rider-documents/{rid}/{kind}').status_code == 404
    assert new_client(app).get(f'/rider-documents/{rid}/bike').status_code == 302

    rider.post('/rider-documents', data={'kind': 'nid', 'remove': '1'})
    assert rider.get(f'/rider-documents/{rid}/nid').status_code == 404


def test_deleting_an_account_removes_document_photos(app):
    rider, passenger, code = make_trip(app)
    _upload_doc(rider, 'licence')
    passenger.post(f'/trips/{code}/cancel')
    assert rider.post('/profile/delete', data={'password': PASSWORD}).status_code == 302
    with app.app_context():
        assert RiderDocument.query.count() == 0


def test_rider_appeal_flow(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    rider = new_client(app)
    login(rider, 'rider@example.com')
    rid = ids['rider']
    reason = 'My licence was renewed last week, please check again.'
    # Only rejected or suspended riders can appeal.
    assert rider.post('/rider-appeal', data={'message': reason}).status_code == 404
    admin.post(f'/admin/riders/{rid}/reject')
    assert 'explain' in rider.post('/rider-appeal', data={'message': 'pls'}, follow_redirects=True).get_data(as_text=True)
    rider.post('/rider-appeal', data={'message': reason})
    rider.post('/rider-appeal', data={'message': reason + ' Again.'})  # one open appeal at a time
    with app.app_context():
        appeal = Appeal.query.one()
    assert reason in admin.get('/admin').get_data(as_text=True)

    # Support staff can read appeals but not decide them.
    admin.post(f"/admin/users/{ids['helper']}/staff-role", data={'staff_role': 'support'})
    assert helper.post(f'/admin/appeals/{appeal.id}/accept').status_code == 404

    admin.post(f'/admin/appeals/{appeal.id}/decline', data={'reply': 'Number does not match.'})
    page = rider.get('/dashboard').get_data(as_text=True)
    assert 'Number does not match.' in page and 'name="message"' not in page
    with app.app_context():
        assert db.session.get(RiderProfile, rid).status == 'rejected'
    # No new appeal during the wait after a decline.
    rider.post('/rider-appeal', data={'message': reason})
    with app.app_context():
        assert Appeal.query.count() == 1
        Appeal.query.one().decided_at = utcnow() - Appeal.WAIT_AFTER_DECLINE
        db.session.commit()
    rider.post('/rider-appeal', data={'message': reason})
    with app.app_context():
        second = Appeal.query.filter_by(status='open').one().id
    admin.post(f'/admin/appeals/{second}/accept', data={'reply': 'Thanks, checking the new licence.'})
    assert 'Thanks, checking the new licence.' in rider.get('/dashboard').get_data(as_text=True)
    # Accepting puts the rider back in review; it does not verify them.
    with app.app_context():
        assert db.session.get(RiderProfile, rid).status == 'pending'
    assert admin.post(f'/admin/appeals/{second}/decline', follow_redirects=True).status_code == 200
    with app.app_context():
        assert db.session.get(Appeal, second).status == 'accepted'


def test_moderator_decision_closes_an_open_appeal(app):
    admin, helper, passenger, code, ids = _staff_setup(app)
    rider = new_client(app)
    login(rider, 'rider@example.com')
    admin.post(f"/admin/riders/{ids['rider']}/reject")
    rider.post('/rider-appeal', data={'message': 'My licence was renewed last week, please check again.'})
    admin.post(f"/admin/riders/{ids['rider']}/verify")
    with app.app_context():
        appeal = Appeal.query.one()
        assert appeal.status == 'accepted'
    admin.post(f'/admin/appeals/{appeal.id}/accept')
    with app.app_context():
        assert db.session.get(RiderProfile, ids['rider']).status == 'verified'


def test_prefer_female_rider_warns_before_logging(app):
    rider, passenger, code = make_trip(app)
    passenger.post(f'/trips/{code}/cancel')
    passenger.post('/profile', data={'first_name': 'Pia', 'last_name': 'User', 'gender': 'Female',
                                     'prefers_female_rider': '1'})
    with app.app_context():
        assert User.query.filter_by(email='pax@example.com').one().prefers_female_rider
        rider_code = RiderProfile.query.one().rider_code
    data = {'rider_code': rider_code, 'destination': 'Banani', 'fare': '90'}
    warned = passenger.post('/trip', data=data)
    assert warned.status_code == 200 and 'not registered as female' in warned.get_data(as_text=True)
    with app.app_context():
        assert Trip.query.count() == 1
    # Agreeing to one rider does not carry over to a different rider code.
    assert passenger.post('/trip', data={**data, 'accept_rider': 'SR-000000'}).status_code == 200
    assert passenger.post('/trip', data={**data, 'accept_rider': rider_code}).status_code == 302
    # No warning when the rider is registered as female.
    with app.app_context():
        trip = Trip.query.order_by(Trip.id.desc()).first()
        trip.status = 'cancelled'
        User.query.filter_by(email='rider@example.com').one().gender = 'Female'
        db.session.commit()
    assert passenger.post('/trip', data=data).status_code == 302


# ── Reach: installable app, route and fare guide, PDF record ──

def test_app_is_installable(client):
    manifest = client.get('/manifest.webmanifest')
    assert manifest.mimetype == 'application/manifest+json'
    data = manifest.get_json()
    assert data['display'] == 'standalone' and data['start_url'] == '/dashboard'
    for icon in data['icons']:
        assert client.get(icon['src']).mimetype == 'image/png'
    worker = client.get('/sw.js')
    assert worker.status_code == 200 and 'javascript' in worker.mimetype
    assert "'/offline'" in worker.get_data(as_text=True)
    offline = client.get('/offline').get_data(as_text=True)
    assert 'You are offline' in offline and 'csrf_token' not in offline
    assert 'rel="manifest"' in client.get('/').get_data(as_text=True)


def test_trip_keeps_destination_point_and_route_distance(app):
    rider, passenger, code = make_trip(app)
    passenger.post(f'/trips/{code}/cancel')
    with app.app_context():
        rider_code = RiderProfile.query.one().rider_code
    data = {'rider_code': rider_code, 'destination': 'Dhanmondi', 'fare': '150',
            'dest_lat': '23.7461', 'dest_lng': '90.3742', 'route_km': '11.76'}
    second = passenger.post('/trip', data=data).headers['Location'].rsplit('/', 1)[-1]
    with app.app_context():
        trip = Trip.query.filter_by(trip_code=second).one()
        assert (trip.dest_lat, trip.dest_lng, trip.route_km) == (23.7461, 90.3742, 11.76)
    assert 'About 11.8 km' in passenger.get(f'/trips/{second}').get_data(as_text=True)
    # A form sent back with an error keeps the route, so resubmitting does not lose it.
    retry = passenger.post('/trip', data={**data, 'fare': ''}).get_data(as_text=True)
    assert 'id="route_km" value="11.76"' in retry and 'id="dest_lat" value="23.7461"' in retry
    # Nonsense from the browser is dropped rather than stored.
    passenger.post(f'/trips/{second}/cancel')
    third = passenger.post('/trip', data={**data, 'dest_lat': '999', 'route_km': '-4'}).headers['Location'].rsplit('/', 1)[-1]
    with app.app_context():
        trip = Trip.query.filter_by(trip_code=third).one()
        assert trip.dest_lat is None and trip.dest_lng is None and trip.route_km is None


def test_pdf_record_is_for_participants_only(app):
    rider, passenger, code = make_trip(app)
    with app.app_context():
        Trip.query.one().destination = 'ধানমন্ডি ২৭'
        db.session.commit()
    passenger.post(f'/trips/{code}/report', data={'category': 'Fare dispute', 'description': 'Asked for double the fare.'})
    for client in (rider, passenger):
        record = client.get(f'/trips/{code}/record.pdf')
        assert record.mimetype == 'application/pdf' and record.data.startswith(b'%PDF')
        assert f'saferide-{code}.pdf' in record.headers['Content-Disposition']
    stranger = new_client(app)
    signup(stranger, 'x@example.com', '01911111111')
    assert stranger.get(f'/trips/{code}/record.pdf').status_code == 404
    assert new_client(app).get(f'/trips/{code}/record.pdf').status_code == 302
