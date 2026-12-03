from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from asoud_erp.services.jalali import jalali_to_gregorian
from asoud_erp.services.secretariat_numbering_rules import (
    MAX_START,
    abbreviation,
    jalali_year,
    samples,
    whole_number,
)


@pytest.mark.parametrize("separator", ["/", "-", "."])
@pytest.mark.parametrize("width", [3, 4, 5, 6])
def test_preview_start_and_width(separator, width):
    assert samples(1405, "م", "و1", separator, width, 580) == [
        separator.join(("1405", "م", "و1", str(n).zfill(width))) for n in (580, 581, 582)
    ]


def test_minimum_width_never_wraps_and_preview_never_exceeds_range():
    assert samples(1405, "M", "OUT", "/", 4, 9999) == [
        "1405/M/OUT/9999", "1405/M/OUT/10000", "1405/M/OUT/10001",
    ]
    assert samples(1405, "M", "OUT", "/", 6, MAX_START) == ["1405/M/OUT/999999999"]


@pytest.mark.parametrize("value", ["", "AB CD", "/", "م.و", "م-و", "AB/02", "A\u200c", "A\t", "a" * 11])
def test_reject_invalid_mark(value):
    with pytest.raises(ValueError):
        abbreviation(value)


@pytest.mark.parametrize("value", [0, -1, "12.2", "۱.۰", "1000000000", True, "1 2", ""])
def test_reject_invalid_start(value):
    with pytest.raises(ValueError):
        whole_number(value, 1, MAX_START)


def test_canonical_marks_and_start_agree_with_register_normalization():
    assert abbreviation(" ki۰١ ") == "KI01"
    assert abbreviation("كي٠۱") == "کی01"
    assert whole_number("۵٨۰", 1, MAX_START) == 580


@pytest.mark.parametrize("year", [1404, 1405, 1406])
def test_first_farvardin_at_local_midnight_and_one_second_before(year):
    day = jalali_to_gregorian(year, 1, 1)
    boundary = datetime(day.year, day.month, day.day, tzinfo=ZoneInfo("Asia/Tehran")).astimezone(timezone.utc)
    assert jalali_year(boundary - timedelta(seconds=1), "Asia/Tehran") == year - 1
    assert jalali_year(boundary, "Asia/Tehran") == year


def test_independent_jalali_leap_boundary():
    assert jalali_year(datetime(2025, 3, 20, 19, 0, tzinfo=timezone.utc), "Asia/Tehran") == 1403
    assert jalali_year(datetime(2025, 3, 20, 21, 0, tzinfo=timezone.utc), "Asia/Tehran") == 1404
