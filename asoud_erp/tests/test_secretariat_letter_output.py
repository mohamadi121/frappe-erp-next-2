import csv
from io import StringIO

from asoud_erp.api.v1 import registry
from asoud_erp.services.secretariat_letter_output import export_csv, print_html


def test_print_is_inert_and_marks_unissued_and_void_letters():
    letter = dict(letter_direction='Outgoing', letter_state='Draft', subject='<script>bad()</script>',
                  content_text='<img src="https://invalid.example/tracker">', confidential=True)
    output = print_html(letter)
    assert '<script>' not in output
    assert '<img ' not in output
    assert '&lt;script&gt;' in output
    assert 'پیش‌نویس' in output and 'محرمانه' in output
    output = print_html(dict(letter, letter_state='Voided', official_number='1405/001', void_reason='اشتباه'))
    assert 'باطل‌شده' in output and '1405/001' in output and 'اشتباه' in output


def test_csv_neutralizes_formulas_and_quotes_multiline_text():
    text = export_csv([dict(subject=' =HYPERLINK("bad")', official_number='001',
        direction='Incoming', state='Registered', sender='نام\nدوم')])
    rows = list(csv.reader(StringIO(text.lstrip('\ufeff'))))
    assert len(rows) == 2
    assert rows[1][1].startswith("'")
    assert rows[1][4] == 'نام\nدوم'


def test_formal_mutations_and_replies_never_enter_offline_queue():
    for action in ('save_letter', 'submit_letter', 'register_letter', 'record_delivery',
                   'void_letter', 'archive_letter', 'upload_attachment'):
        method = 'asoud_erp.api.v1.secretariat_correspondence.' + action
        assert registry.classify(method) == 'write'
        assert not registry.is_queued_mutation(method)
    assert not registry.is_queued_mutation('asoud_erp.api.v1.correspondence.reply_correspondence')
