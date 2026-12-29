from datetime import date

import pytest

from asoud_erp.services.calendar_payload import day, payload, title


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
