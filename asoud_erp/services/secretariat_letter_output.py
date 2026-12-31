"""Pure, inert letter rendering. Callers authorize the current document first."""

import csv
import html
from io import StringIO

STATES = {'Draft': 'پیش‌نویس', 'Review': 'در گردش تأیید', 'Approved': 'تأییدشده؛ بدون شماره رسمی',
          'Registered': 'ثبت قطعی', 'Voided': 'باطل‌شده', 'Archived': 'بایگانی‌شده', 'Discarded': 'پیش‌نویس کنارگذاشته‌شده'}


def print_html(letter):
    def safe(value):
        return html.escape(str(value or '—'), quote=True)

    title = 'نامه وارده' if letter['letter_direction'] == 'Incoming' else 'نامه صادره'
    marking = STATES.get(letter['letter_state'], 'وضعیت نامشخص')
    if letter.get('letter_state') == 'Archived' and letter.get('voided'):
        marking += ' — باطل‌شده'
    fields = [('شماره رسمی', letter.get('official_number')), ('شماره مرجع', letter.get('reference_number')),
              ('طرف مکاتبه', letter.get('party_title')), ('فرستنده', letter.get('sender')),
              ('دبیرخانه', letter.get('secretariat_title')), ('دفتر ثبت', letter.get('letter_register_title'))]
    rows = ''.join(f'<p><b>{label}:</b> {safe(value)}</p>' for label, value in fields)
    return ('<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">'
        '<style>body{font-family:sans-serif;line-height:1.9;margin:32px}pre{white-space:pre-wrap;'
        'overflow-wrap:anywhere;font-family:inherit}.mark{font-weight:bold;border:1px solid;padding:8px}</style>'
        f'<title>{title}</title><body><h1>{title}</h1><p class="mark">{marking}'
        + (' — محرمانه' if letter.get('confidential') else '') + '</p>' + rows
        + f'<h2>{safe(letter["subject"])}</h2><pre>{safe(letter.get("content_text"))}</pre>'
        + (f'<p>دلیل ابطال: {safe(letter["void_reason"])}</p>' if letter.get('void_reason') else '')
        + '</body></html>')


def export_csv(rows):
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['شماره رسمی', 'موضوع', 'نوع', 'وضعیت', 'فرستنده', 'دبیرخانه', 'دفتر ثبت'])
    for row in rows:
        values = [row.get('official_number'), row.get('subject'),
                  'وارده' if row.get('direction') == 'Incoming' else 'صادره',
                  (STATES.get(row.get('state'), 'نامشخص') + (' — باطل‌شده' if row.get('state') == 'Archived' and row.get('voided') else '')), row.get('sender'),
                  row.get('secretariat_title'), row.get('register_title')]
        cells = []
        for value in values:
            text = str(value or '')
            cells.append("'" + text if text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n')) else text)
        writer.writerow(cells)
    return '\ufeff' + output.getvalue()
