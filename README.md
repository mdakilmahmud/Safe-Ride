# SafeRide 🏍️

> A full-stack safety verification platform for informal motorcycle rides in Bangladesh.

![Python](https://img.shields.io/badge/Python-3.13-blue?style=flat-square&logo=python)
![Flask](https://img.shields.io/badge/Flask-3.1-black?style=flat-square&logo=flask)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Database-blue?style=flat-square&logo=postgresql)
![Tailwind CSS](https://img.shields.io/badge/Tailwind-CSS-38bdf8?style=flat-square&logo=tailwindcss)
![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)

---

## 🧠 The Problem

In Bangladesh, roadside motorcycle rides are one of the fastest and most affordable ways to travel. But this informal transport system has a serious safety gap:

- Passengers don't know the rider's verified identity
- Riders have no protection against false accusations
- There is no official record of the trip, fare, or destination
- If an incident occurs, police have no way to trace either party

## 💡 The Solution

SafeRide adds a **digital safety layer** to the existing informal system — without replacing it.

Riders register once with their bike details and receive a **unique Rider Code and QR code**. Before every ride, the passenger scans or enters the code and logs the trip with destination and fare; the rider confirms it, and a timestamped record tied to both accounts is created. Every ride becomes traceable and accountable.

---

## ✨ Features

| Feature | Description |
|---|---|
| 🔐 Auth System | Signup with a 6-digit code sent by email, login with email or phone, password reset |
| 🏍️ Rider Registration | Bike, BRTA-format plate (unique), licence and NID, Rider Code + QR code |
| ✅ Rider Verification | Admins review each rider; passengers see "Verified" or "Not yet verified" |
| 🧍 Passenger Registration | Interactive map-based address picker (Leaflet + OpenStreetMap) |
| 📋 Trip Logging | Trip is tied to the passenger's account and must be confirmed by the rider |
| 🔗 Trip Sharing | Read-only link for family, with rider, bike, plate and live status |
| 🚨 SOS | Flags the trip for admins and emails the emergency contact of whoever pressed it (at most 3 emails per person per trip) |
| ✅ Emergency contact consent | The contact gets one email with a link and receives alerts only after agreeing; they can stop them at any time |
| 📍 Live location | A participant can share their position on the trip's share link until the trip ends |
| ⏱️ Check-in | The passenger picks an expected duration; 15 minutes past it the passenger and their contact are emailed |
| ⭐ Ratings | Rider and passenger rate each other after a completed trip; a trust score appears after 3 ratings |
| 🪪 Document photos | Riders can add photos of their licence, NID and bike. Optional for now. Licence and NID photos are seen only by the rider and moderators; the bike photo is also shown to that rider's passengers |
| 📝 Appeals | A rejected or suspended rider can ask a moderator to look again; accepting puts them back in review |
| 🚺 Rider preference | A passenger can ask to be warned before logging a trip with a rider who is not registered as female |
| 📲 Installable app | The site can be added to a phone's home screen (PWA). Offline it shows a page with the 999 number; private pages are never cached |
| 🗺️ Route and fare guide | When logging a trip the passenger can show the road route to the destination and a rough fare range (`FARE_BASE_BDT` + `FARE_PER_KM_BDT` × km) |
| 📄 PDF trip record | Rider and passenger can download a trip as a PDF for police or insurance, with Bangla text supported |
| 📝 Incident Reports | Either party can report a trip; admins review and resolve |
| 📷 QR Scanner | Live camera-based QR scan to auto-fill rider code before a trip |
| 👤 Dashboard & Profile | Edit profile, emergency contact, password, photo; delete account |
| 📊 Trip History | Only the trips you took part in, as passenger or rider |
| 🛠️ Admin Panel | Verify/suspend riders, suspend users, review SOS alerts and reports |
| 👥 Staff Roles | The admin can make any verified user a moderator or support agent, and remove the role again |
| 🌙 Dark / Light Mode | Theme toggle with localStorage persistence |

---

## 🛡️ Security

- Passwords hashed with **Flask-Bcrypt**; accounts lock for 15 minutes after 5 failed logins
- OTP codes are emailed, hashed before storage, expire after **10 minutes**, and allow 5 attempts
- Trip pages, history and photos are visible only to the people on the trip (and admins)
- **CSRF protection** on all forms; logout and other state changes are POST-only
- **Rate limiting** per user / per client IP (proxy-aware)
- Security headers: CSP, HSTS, `X-Frame-Options`, `nosniff`; secure, HTTP-only cookies
- Uploaded photos are decoded and re-encoded as JPEG, and stored in the database
- No third-party scripts: Tailwind, Leaflet and jsQR are served from `static/`
- Secrets come from environment variables only; there is no default `SECRET_KEY`

**Who can do what**

| | Admin | Moderator | Support |
|---|---|---|---|
| Open the staff panel, see every trip, SOS alert and report | Yes | Yes | Yes |
| Resolve incident reports | Yes | Yes | Yes |
| Verify, reject and suspend riders; suspend ordinary accounts | Yes | Yes | No |
| Suspend staff accounts | Yes | No | No |
| Grant and remove staff roles | Yes | No | No |

The admin is whoever owns an address in `ADMIN_EMAILS`; it is not stored in the database and cannot be granted from the site. Everyone else chooses rider or passenger after signing up.

**What "Verified rider" means:** a SafeRide admin has looked at the licence and NID numbers the rider entered. It is a manual check, not an automated BRTA or NID database lookup.

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.13, Flask |
| Database | PostgreSQL in production (SQLite locally), Flask-SQLAlchemy, Flask-Migrate |
| Auth | Flask-Login, Flask-Bcrypt |
| Security | Flask-WTF (CSRF), Flask-Limiter |
| Frontend | Jinja2, Tailwind CSS (prebuilt, self-hosted) |
| Maps | Leaflet.js + OpenStreetMap + Nominatim |
| QR Code | Python qrcode library, jsQR (live camera scan) |
| Email | Resend API or Gmail SMTP |
| Environment | python-dotenv |
| Deployment | Gunicorn (production-ready) |

---

## 🚀 Setup Instructions

### 1. Clone the repository
```bash
git clone https://github.com/mdakilmahmud/Safe-Ride.git
cd Safe-Ride
```

### 2. Create and activate virtual environment
```bash
python -m venv venv
venv\Scripts\activate        # Windows
source venv/bin/activate     # Mac/Linux
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

### 4. Create your `.env` file
```bash
cp .env.example .env
```
For a local demo without an email provider, set `FLASK_DEBUG=1` and `ALLOW_DEMO_OTP=1`; the code is then shown on the verify page. Never set `ALLOW_DEMO_OTP` in production.

### 5. Run the app
```bash
python app.py
```
The database schema is created and migrated automatically on start. Open http://127.0.0.1:5000

### 6. Run the tests
```bash
pip install -r requirements-dev.txt
python -m pytest
```

### Rebuilding the CSS
Only needed after adding new Tailwind classes to a template. Download the [standalone Tailwind CLI](https://github.com/tailwindlabs/tailwindcss/releases/tag/v3.4.17) and run:
```bash
tailwindcss -c tailwind.config.js -i static/css/tailwind.src.css -o static/css/tailwind.css --minify
```

---

## ☁️ Deploying on Render

`render.yaml` describes the web service and a PostgreSQL database. Set these environment variables:

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Long random string. Required, or sessions reset on every restart |
| `DATABASE_URL` | PostgreSQL connection string. Without it data is lost on every redeploy |
| `FARE_BASE_BDT`, `FARE_PER_KM_BDT` | Optional. Numbers behind the rough fare guide on the trip form. Defaults are 30 and 15 and are placeholders, not an official tariff |
| `BREVO_API_KEY` + `MAIL_FROM`, or `RESEND_API_KEY` + `MAIL_FROM`, or `GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD` | Email delivery for OTP, password reset and SOS. Brevo works with a single verified sender address; Resend needs a verified domain to reach anyone but the account owner; Gmail SMTP is blocked on Render's free plan |
| `ADMIN_EMAILS` | The admin's email (comma-separated if more than one). Only these accounts have full access and can grant staff roles |
| `TRUSTED_HOSTS` | Your domain(s), comma-separated. Requests for any other host are refused, so emailed links cannot point elsewhere. Required for overdue-trip alerts, whose links use the first host listed |
| `PROXY_COUNT` | Reverse proxies in front of the app (1 on Render) |
| `RATELIMIT_STORAGE_URI` | Optional Redis URL; needed if you run more than one worker |

Resend's test sender (`onboarding@resend.dev`) only delivers to your own address; verify a domain in Resend to email other people.

---

## 📁 Project Structure
```
Safe-Ride/
├── app.py                  # Entry point (gunicorn app:app)
├── saferide/
│   ├── __init__.py         # App factory, config, security headers, error pages
│   ├── models.py           # User, RiderProfile, PassengerProfile, Trip, IncidentReport
│   ├── mailer.py           # Resend / Gmail email delivery
│   ├── utils.py            # Validation and formatting helpers
│   └── routes/             # main, auth, account, trips, admin blueprints
├── migrations/             # Alembic migrations (applied automatically on start)
├── templates/
├── static/                 # Prebuilt Tailwind CSS, Leaflet, jsQR
├── tests/
└── render.yaml
```

---

## 📌 Important Notes

- This is a **portfolio project** — not a live national service
- The QR camera scanner requires **HTTPS or localhost** (browser security restriction)
- SOS alerts are sent by email only; SafeRide does not contact the police. In an emergency call **999**

---

## 👤 Author

**MD. Akil Mahmud**
A developer from Bangladesh building technology for real local problems.
This project was built from scratch with no prior HTML or CSS experience.

- GitHub: [@mdakilmahmud](https://github.com/mdakilmahmud)

---

> *SafeRide is a personal portfolio project demonstrating full-stack web development with Python, Flask, PostgreSQL, and modern frontend design.*
