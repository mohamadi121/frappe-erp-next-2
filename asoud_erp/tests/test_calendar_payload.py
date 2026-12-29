from datetime import date

import pytest

from asoud_erp.services.calendar_payload import day, payload, reminder_minutes, shift_bounds, title


@pytest.mark.parametrize('value', ['{', '[]', 'null', 1, None, {'done': 'false'}, {'deleted': 1}])
def test_invalid_payloads_have_a_persian_validation_error(value):
    with pytest.raises(ValueError, match='داده|گزینه'):
        payload(value)


def test_json_booleans_remain_typed():
    assert payload('{"done":false,"reviewed":true}') == {'done': False, 'reviewed': True}


@pytest.mark.parametrize('value', [None, [], {}, 123, '', 'x' * 141])
def test_titles_are_strings_with_a_bounded_length(value):
    with pytest.raises(ValueError, match='عنوان'):
        title(value)


def test_leap_day_and_supported_year_boundaries():
    assert day('2028-02-29') == date(2028, 2, 29)
    for value in ('2027-02-29', '1899-12-31', '2101-01-01', None):
        with pytest.raises(ValueError, match='تاریخ'):
            day(value)


@pytest.mark.parametrize('value', [True, False, None, '15', -1, 10, 1441, 15.0])
def test_server_reminder_rejects_untyped_or_unsupported_offsets(value):
    with pytest.raises(ValueError):
        reminder_minutes(value)


@pytest.mark.parametrize('value', [0, 5, 15, 30, 60, 1440])
def test_server_reminder_accepts_documented_offsets(value):
    assert reminder_minutes(value) == value


def test_overlap_confirmation_is_a_boolean():
    with pytest.raises(ValueError):
        payload({'confirm_overlap': 'true'})


def test_overnight_shift_preserves_start_date_and_crosses_the_year():
    began, ended = shift_bounds('2026-12-31', '22:00:00', '06:00:00')
    assert str(began) == '2026-12-31 22:00:00'
    assert str(ended) == '2027-01-01 06:00:00'
    assert (ended - began).total_seconds() == 8 * 3600


@pytest.mark.parametrize('start,end', [(None, '08:00'), ('25:00', '08:00'), ('08:00', '08:00')])
def test_invalid_shift_times_never_become_fabricated_instants(start, end):
    assert shift_bounds('2026-12-31', start, end) == (None, None)


@pytest.mark.parametrize('key', ['coverage_confirmed', 'create', 'all_day'])
def test_calendar_completion_flags_require_json_booleans(key):
    with pytest.raises(ValueError):
        payload({key: 'true'})
    assert payload({key: True}) == {key: True}
