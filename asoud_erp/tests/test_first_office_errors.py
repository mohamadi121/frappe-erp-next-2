"""Pure tests for the first-office error translation (no site needed).

`frappe` is not importable in this environment, so the tests install a minimal stub module before
importing the service: `user_message` imports frappe lazily, which is exactly what makes that
possible.
"""

import sys
import types

import pytest

from asoud_erp.services.first_office_errors import SENTENCE, has_persian, user_message


class PermissionError_(Exception):
    http_status_code = 403


class LinkValidationError(Exception):
    pass


@pytest.fixture
def frappe_stub(monkeypatch):
    frappe = types.ModuleType("frappe")
    frappe.PermissionError = PermissionError_
    monkeypatch.setitem(sys.modules, "frappe", frappe)
    return frappe


def test_has_persian_reads_the_persian_range():
    assert has_persian("دفتر") is True
    assert has_persian("Could not find دفتر") is True
    assert has_persian("Could not find Warehouse Type: Transit") is False
    assert has_persian("") is False
    assert has_persian(None) is False
    # U+06CC (Farsi yeh) is inside the range; U+066C (Arabic comma) is not a letter but is in it.
    assert has_persian("ی") is True
    assert has_persian("،") is True


def test_persian_error_passes_through_unchanged(frappe_stub):
    assert user_message(LinkValidationError("نوع دفتر «شخصی» معتبر نیست."), "LOG-1") is None


def test_permission_error_passes_through_unchanged(frappe_stub):
    assert user_message(PermissionError_("نقش شما اجازهٔ انجام این عملیات را ندارد."), "LOG-1") is None
    # even an English permission message stays a permission error, never a server error
    assert user_message(PermissionError_("Not permitted"), "LOG-1") is None


def test_english_error_gets_the_persian_sentence_with_the_log_name(frappe_stub):
    message = user_message(LinkValidationError("Could not find Warehouse Type: Transit"), "ERR-00042")
    assert message == "ساخت دفتر انجام نشد. خطای سرور ثبت شد؛ کد پیگیری: ERR-00042"


def test_error_without_a_message_still_gets_the_sentence(frappe_stub):
    assert user_message(LinkValidationError(""), "ERR-7") == (
        "ساخت دفتر انجام نشد. خطای سرور ثبت شد؛ کد پیگیری: ERR-7")
    assert user_message(ValueError(), "ERR-8") == (
        "ساخت دفتر انجام نشد. خطای سرور ثبت شد؛ کد پیگیری: ERR-8")


def test_sentence_carries_the_log_reference_and_no_internal_detail(frappe_stub):
    message = user_message(LinkValidationError("Could not find Warehouse Type: Transit"), "ERR-9")
    assert "ERR-9" in message
    assert "Warehouse" not in message
    assert has_persian(message) is True


def test_a_missing_log_name_falls_back_to_a_dash(frappe_stub):
    # The endpoint passes "-" when the Error Log row has no name to show.
    message = user_message(LinkValidationError("Could not find Warehouse Type: Transit"), "-")
    assert message == SENTENCE + "-"
    assert message.endswith("کد پیگیری: -")
