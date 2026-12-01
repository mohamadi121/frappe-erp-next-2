"""Pure rules of the HR review follow-up task (B-05)."""

import json

import pytest

from asoud_erp.services import hr_review_task as review


def test_hr_review_of_reads_only_the_hr_review_marker():
    draft = json.dumps({"followup": {"kind": "hr_review", "request": "REQ-1", "subject": "اضافه‌کار"}})
    assert review.hr_review_of(draft)["request"] == "REQ-1"
    # A receipt marker or an ordinary task is not an HR review task.
    assert review.hr_review_of(json.dumps({"followup": {"kind": "confirm_receipt", "name": "M-1"}})) is None
    assert review.hr_review_of(None) is None
    assert review.hr_review_of("") is None
    assert review.hr_review_of("not json") is None
    assert review.hr_review_of(json.dumps({"followup": "x"})) is None
    assert review.hr_review_of(json.dumps({"a": 1})) is None


def test_marker_keeps_request_and_bounded_subject():
    marker = review.marker("REQ-1", "  اضافه‌کار  ")
    assert marker == {"kind": "hr_review", "request": "REQ-1", "subject": "اضافه‌کار"}
    assert review.marker("REQ-1", "ب" * 300)["subject"] == "ب" * 140
    assert review.marker("REQ-1")["subject"] == ""


def test_task_title_uses_subject_with_fallback():
    assert review.task_title("REQ-1", "اضافه‌کار") == "بررسی منابع انسانی: اضافه‌کار"
    assert review.task_title("REQ-1", "  ") == "بررسی منابع انسانی"
    long_title = review.task_title("REQ-1", "ب" * 300)
    assert len(long_title) == 140
    assert long_title.startswith("بررسی منابع انسانی: ")


def test_clean_review_reason_is_trimmed_required_and_bounded():
    assert review.clean_review_reason("  ثبت شد ") == "ثبت شد"
    for bad in (None, "", "   ", 5):
        with pytest.raises(ValueError, match="نتیجهٔ بررسی را بنویسید."):
            review.clean_review_reason(bad)
    with pytest.raises(ValueError, match="۵۰۰ نویسه"):
        review.clean_review_reason("ب" * 501)
    assert review.clean_review_reason("ب" * 500) == "ب" * 500


def test_closed_task_messages_are_persian_and_distinct():
    assert "قبلاً ثبت شده" in review.closed_message("Completed")
    assert "قبلاً ثبت شده" in review.closed_message("Rejected")
    assert "لغو شده" in review.closed_message("Cancelled")
    assert review.closed_message("Open") is None


def test_resolve_officer_skips_requester_guest_administrator_and_empty():
    assert review.resolve_officer(["hr@example.com", "req@example.com"], "req@example.com") == "hr@example.com"
    # The requester is the only match: no self-assignment.
    assert review.resolve_officer(["req@example.com"], "req@example.com") is None
    # Guest and Administrator are never assigned.
    assert review.resolve_officer(["Guest", "Administrator"], "req@example.com") is None
    # Empty entries are skipped; the first valid non-requester wins.
    assert review.resolve_officer(["", None, "hr@example.com"], "req@example.com") == "hr@example.com"
    assert review.resolve_officer([], "req@example.com") is None
    assert review.resolve_officer(None, "req@example.com") is None


def test_wants_hr_review_only_for_the_two_kinds():
    assert review.wants_hr_review({"kind": "overtime"}) is True
    assert review.wants_hr_review({"kind": "attendance_correction"}) is True
    assert review.wants_hr_review({"kind": "mission"}) is False
    assert review.wants_hr_review({"kind": "leave_application"}) is False
    assert review.wants_hr_review(None) is False
    assert review.wants_hr_review("overtime") is False
    assert review.wants_hr_review({}) is False


def test_no_officer_message_is_persian():
    assert "منابع انسانی" in review.NO_OFFICER
    assert "تعیین نشده" in review.NO_OFFICER
