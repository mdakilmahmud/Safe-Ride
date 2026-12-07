"""The PDF trip record a participant can download, for police or insurance."""
import os

from fpdf import FPDF

from .utils import bd_time, money

FONT = os.path.join(os.path.dirname(__file__), '..', 'static', 'fonts', 'NotoSansBengali.ttf')
STATUS = {'pending': 'Waiting for the rider to confirm', 'active': 'In progress', 'completed': 'Completed',
          'cancelled': 'Cancelled', 'declined': 'Declined by the rider'}
GREEN, INK, MUTED, RULE = (12, 90, 68), (26, 26, 26), (110, 110, 110), (215, 215, 215)


def trip_record(trip, generated_at, reports=()):
    """Render one trip as PDF bytes. The font covers Latin and Bangla, shaped so Bangla joins correctly."""
    rider = trip.rider
    pdf = FPDF(format='A4')
    pdf.set_margins(18, 18, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.add_font('body', fname=FONT)
    pdf.set_text_shaping(True)
    pdf.set_title(f'SafeRide trip record {trip.trip_code}')
    pdf.set_creator('SafeRide')
    pdf.add_page()

    pdf.set_font('body', size=20)
    pdf.set_text_color(*GREEN)
    pdf.cell(0, 10, 'SafeRide trip record', new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('body', size=10)
    pdf.set_text_color(*MUTED)
    pdf.cell(0, 6, f'Trip {trip.trip_code}  ·  generated {bd_time(generated_at)} (Bangladesh time)',
             new_x='LMARGIN', new_y='NEXT')
    pdf.ln(2)

    if trip.sos_at:
        pdf.set_fill_color(253, 232, 232)
        pdf.set_text_color(153, 27, 27)
        pdf.set_font('body', size=11)
        pdf.multi_cell(0, 8, f'SOS was raised on this trip at {bd_time(trip.sos_at)}.', fill=True,
                       new_x='LMARGIN', new_y='NEXT')
        pdf.ln(2)

    def section(title, rows):
        pdf.ln(3)
        pdf.set_font('body', size=12)
        pdf.set_text_color(*GREEN)
        pdf.cell(0, 8, title, new_x='LMARGIN', new_y='NEXT')
        pdf.set_draw_color(*RULE)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(1.5)
        pdf.set_font('body', size=10.5)
        for label, value in rows:
            top = pdf.get_y()
            pdf.set_text_color(*MUTED)
            pdf.cell(48, 7, label)
            pdf.set_text_color(*INK)
            pdf.set_xy(pdf.l_margin + 48, top)
            pdf.multi_cell(0, 7, str(value) if value not in (None, '') else '—', new_x='LMARGIN', new_y='NEXT')

    trip_rows = [
        ('Status', STATUS.get(trip.status, trip.status)),
        ('From', trip.origin),
        ('Destination', trip.destination),
        ('Agreed fare', f'BDT {money(trip.fare)}'),
        ('Logged', bd_time(trip.timestamp)),
        ('Rider confirmed', bd_time(trip.confirmed_at)),
        ('Ended', bd_time(trip.ended_at)),
    ]
    if trip.route_km:
        trip_rows.insert(3, ('Route distance', f'About {trip.route_km:.1f} km (estimated when the trip was logged)'))
    if trip.origin_lat is not None and trip.origin_lng is not None:
        trip_rows.insert(2, ('Pickup coordinates', f'{trip.origin_lat:.5f}, {trip.origin_lng:.5f}'))
    section('Trip', trip_rows)

    section('Rider', [
        ('Name', rider.user.full_name),
        ('Rider code', rider.rider_code),
        ('Bike', rider.bike_model),
        ('Plate', rider.plate),
        ('SafeRide check', 'Licence and NID checked by a moderator' if rider.status == 'verified'
         else 'Not verified by SafeRide'),
    ])

    section('Passenger', [('Name', trip.passenger_name), ('Phone', trip.passenger_phone)])

    if reports:
        section('Incident reports', [
            (bd_time(r.created_at, '%d %b %Y'), f'{r.category}: {r.description}') for r in reports
        ])

    pdf.ln(6)
    pdf.set_font('body', size=9)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(0, 5, (
        'This record is generated from what the passenger entered on SafeRide'
        + (' and the rider confirmed. ' if trip.confirmed_at else '. The rider has not confirmed this trip. ') +
        'Times are Bangladesh time. SafeRide does not verify the route, the fare paid or what happened '
        'during the trip. In an emergency call 999.'
    ), align='L', new_x='LMARGIN', new_y='NEXT')
    return bytes(pdf.output())
