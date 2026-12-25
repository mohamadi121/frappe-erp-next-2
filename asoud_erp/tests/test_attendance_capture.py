from datetime import date, datetime, timezone

import pytest

from asoud_erp.services.attendance_capture import parse_device_time, review_flags, utc_text


@pytest.mark.parametrize("value", [None, "", "2025-01-02T09:00:00", "2025-01-02", "x", "2025-01-02T25:00:00Z"])
def test_device_time_without_an_explicit_valid_offset_is_rejected(value):
    with pytest.raises(ValueError):
        parse_device_time(value)


def test_explicit_offset_is_normalized_and_evidence_keeps_original_instant():
    assert utc_text(parse_device_time("2025-01-02T09:00:00+03:30")) == "2025-01-02T05:30:00.000000+00:00"


def test_future_or_out_of_employment_evidence_is_flagged_even_with_an_offset():
    received = datetime(2025, 1, 2, 5, 20, tzinfo=timezone.utc)
    observed = parse_device_time("2025-01-02T09:00:00+03:30")
    assert review_flags(observed, received, date(2025, 1, 2), date(2025, 1, 3), None) == [
        "future_device_time", "outside_employment",
    ]
