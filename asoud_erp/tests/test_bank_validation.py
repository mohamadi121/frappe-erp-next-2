"""Synthetic numbers only: built from check-digit rules, not real accounts."""

import json
from pathlib import Path

import pytest

from asoud_erp.services import bank_validation as rules

BANKS = {
    "ملی": {"iban_code": "017", "card_bins": ["603799"], "merged_into": None, "active": True},
    "آینده": {"iban_code": "062", "card_bins": ["636214"], "merged_into": "ملی", "active": False},
    "سامان": {"iban_code": "056", "card_bins": ["621986", "62198618"], "merged_into": None, "active": True},
    "ملت": {"iban_code": "012", "card_bins": ["610433"], "merged_into": None, "active": True},
}


def iban(code: str, tail: str = "0000000000000000123") -> str:
    bban = code + tail
    return f"IR{98 - int(bban + '182700') % 97:02d}{bban}"


def card(prefix: str) -> str:
    body = prefix + "0" * (15 - len(prefix))
    total = sum(sum(divmod(int(c) * (2 if i % 2 == 0 else 1), 10)) for i, c in enumerate(body))
    return body + str(-total % 10)


def persian(text: str) -> str:
    return text.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def test_persian_arabic_digits_spaces_and_missing_ir_are_normalised():
    value = iban("017")
    spaced = persian(" ".join([value[2:6], value[6:]]))
    assert rules.normalize_iban(spaced) == value
    assert rules.normalize_iban(value.lower()) == value
    assert rules.normalize_card("٦٠٣٧-٩٩٠٠ ٠٠٠٠‌0006") == "6037990000000006"
    assert rules.normalize_account(" ۰۰۱۲۳ ") == "00123"


@pytest.mark.parametrize("value", [123, 12.0, ["1"]])
def test_numbers_must_arrive_as_text(value):
    with pytest.raises(ValueError):
        rules.normalize_account(value)


def test_structure_errors_block():
    good = iban("017")
    bad = good[:-1] + str((int(good[-1]) + 1) % 10)
    assert rules.error_for("iban", good) is None
    assert rules.error_for("iban", bad) == rules.IBAN_ERROR
    assert rules.error_for("iban", good[:-1]) == rules.IBAN_ERROR
    valid = card("603799")
    assert rules.error_for("card_number", valid) is None
    assert rules.error_for("card_number", valid[:-1] + str((int(valid[-1]) + 1) % 10)) == rules.CARD_ERROR
    assert rules.error_for("card_number", valid[:-1]) == rules.CARD_ERROR


def test_account_number_uses_only_a_documented_rule():
    assert rules.error_for("account_number", "0012-34.567/8") is None
    assert rules.error_for("account_number", "12a4") == rules.ACCOUNT_ERROR
    assert rules.error_for("account_number", "1" * 35) == rules.ACCOUNT_ERROR
    assert rules.error_for("account_number", "12345", {"account_lengths": []}) is None
    assert rules.error_for("account_number", "12345", {"account_lengths": [13]}) == rules.ACCOUNT_LENGTH_ERROR


def codes(values, bank="ملی"):
    return [row["code"] for row in rules.warnings_for(values, bank, BANKS)]


def test_bank_mismatch_is_a_warning_and_merged_banks_count_as_one_family():
    assert codes({"iban": iban("017"), "card_number": card("603799")}) == []
    assert codes({"iban": iban("062"), "card_number": card("636214")}) == []
    assert codes({"iban": iban("012")}) == ["iban_bank_mismatch"]
    assert codes({"card_number": card("610433")}) == ["card_bank_mismatch"]
    assert codes({}, "آینده") == ["bank_inactive"]


def test_unknown_prefix_is_accepted_and_the_longest_prefix_wins():
    assert codes({"card_number": card("999999")}) == []
    assert codes({"card_number": card("62198618")}, "سامان") == []
    assert codes({"card_number": card("62198618")}) == ["card_bank_mismatch"]
    assert codes({"iban": iban("012")}, "بانک ثبت‌نشده") == []


def test_mask_keeps_only_the_last_four_characters():
    value = iban("017")
    assert rules.mask("iban", value) == "IR" + "*" * 20 + value[-4:]
    assert rules.mask("account_number", "0012") == "****"
    assert rules.mask("card_number", "") == ""


def test_seed_data_has_unique_keys_sources_and_resolvable_mergers():
    data = json.loads((Path(rules.__file__).with_name("iran_banks.json")).read_text(encoding="utf-8"))
    keys = [bank["key"] for bank in data["banks"]]
    assert len(keys) == len(set(keys))
    assert data["official_source"]["status"] == "not_obtained"
    assert all(bank["source_url"] for bank in data["banks"])
    assert all(bank["merged_into"] in keys for bank in data["banks"] if bank["merged_into"])
def test_bank_verification_separates_missing_and_invalid_payment_information():
    from asoud_erp.services.bank_validation import verification

    reference = {"Bank": {"active": True, "iban_code": "017", "card_bins": []}}
    assert verification({}, "", reference) == ("not_recorded", [])
    details = {"bank_name": "Bank", "account_holder": "صاحب حساب", "account_number": "00007"}
    assert verification(details, "Bank", reference) == ("valid_format", [])
    assert verification({**details, "account_holder": ""}, "Bank", reference) == ("incomplete", [])
    state, issues = verification({**details, "iban": "IR123"}, "Bank", reference)
    assert state == "needs_review"
    assert [issue["field"] for issue in issues] == ["iban"]
    assert "IR123" not in repr(issues)
