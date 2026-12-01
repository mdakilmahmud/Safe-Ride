import json
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import parseaddr

from flask import current_app

# Messages land here when MAIL_BACKEND=memory (used by the tests).
outbox = []


def mail_configured():
    cfg = current_app.config
    if cfg['MAIL_BACKEND'] == 'memory':
        return True
    return bool(cfg.get('BREVO_API_KEY') or cfg.get('RESEND_API_KEY')
                or (cfg.get('GMAIL_ADDRESS') and cfg.get('GMAIL_APP_PASSWORD')))


def send_email(to, subject, body):
    """Send a plain-text email. Returns True when the provider accepted it."""
    cfg = current_app.config
    if cfg['MAIL_BACKEND'] == 'memory':
        outbox.append({'to': to, 'subject': subject, 'body': body})
        return True
    try:
        if cfg.get('BREVO_API_KEY'):
            return _send_brevo(cfg, to, subject, body)
        if cfg.get('RESEND_API_KEY'):
            return _send_resend(cfg, to, subject, body)
        if cfg.get('GMAIL_ADDRESS') and cfg.get('GMAIL_APP_PASSWORD'):
            return _send_gmail(cfg, to, subject, body)
    except Exception:
        current_app.logger.exception('Sending email failed')
        return False
    current_app.logger.warning('No email provider configured; email not sent.')
    return False


def _post_json(url, payload, headers, provider):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': 'saferide/1.2', **headers},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as err:
        current_app.logger.error('%s rejected the email: %s %s', provider, err.code, err.read()[:300])
        return False


def _send_brevo(cfg, to, subject, body):
    # Brevo delivers from a single verified sender address, so no domain is needed.
    name, address = parseaddr(cfg['MAIL_FROM'])
    return _post_json(
        'https://api.brevo.com/v3/smtp/email',
        {'sender': {'name': name or 'SafeRide', 'email': address}, 'to': [{'email': to}],
         'subject': subject, 'textContent': body},
        {'api-key': cfg['BREVO_API_KEY']}, 'Brevo',
    )


def _send_resend(cfg, to, subject, body):
    return _post_json(
        'https://api.resend.com/emails',
        {'from': cfg['MAIL_FROM'], 'to': [to], 'subject': subject, 'text': body},
        {'Authorization': f"Bearer {cfg['RESEND_API_KEY']}"}, 'Resend',
    )


def _send_gmail(cfg, to, subject, body):
    msg = EmailMessage()
    msg['From'] = f"SafeRide <{cfg['GMAIL_ADDRESS']}>"
    msg['To'] = to
    msg['Subject'] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=10, context=ssl.create_default_context()) as smtp:
        smtp.login(cfg['GMAIL_ADDRESS'], cfg['GMAIL_APP_PASSWORD'])
        smtp.send_message(msg)
    return True
