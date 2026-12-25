"""Pure checks for bank numbers. Values are strings so leading zeros survive.

Structure (IBAN MOD-97, card Luhn, lengths) is an error. A bank code or card
prefix that does not belong to the selected bank is only a warning, because the
reference codes are not officially confirmed. None of this proves ownership.
"""

import re

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.party_validation import valid_card, valid_iban

MAX_ACCOUNT = 34
# Spaces, dashes, zero-width and direction marks that paste along with a number.
_SPACING = re.compile(r"[\s\u200b-\u200f\u202a-\u202e\u2066-\u2069]")

IBAN_ERROR = "شماره شبا معتبر نیست؛ پس از IR باید ۲۴ رقم با رقم کنترل صحیح وارد شود."
CARD_ERROR = "شماره کارت باید ۱۶ رقم و دارای رقم کنترل صحیح باشد."
ACCOUNT_ERROR = "شماره حساب فقط می‌تواند رقم و جداکننده‌های - . / داشته باشد (حداکثر ۳۴ نویسه)."
ACCOUNT_LENGTH_ERROR = "تعداد رقم‌های شماره حساب با قاعدهٔ ثبت‌شدهٔ بانک انتخابی سازگار نیست."
TYPE_ERROR = "شماره‌های بانکی باید به‌صورت متن ارسال شوند."


def _text(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(TYPE_ERROR)
    return _SPACING.sub("", to_ascii_digits(value))


def normalize_iban(value) -> str:
    text = _text(value).upper().replace("-", "")
    return "IR" + text if re.fullmatch(r"[0-9]{24}", text) else text


def normalize_card(value) -> str:
    return _text(value).replace("-", "")


def normalize_account(value) -> str:
    return _text(value)


NORMALIZERS = {"iban": normalize_iban, "card_number": normalize_card, "account_number": normalize_account}


def error_for(field: str, value: str, bank: dict | None = None) -> str | None:
    """The blocking error of one normalised, non-empty value."""
    if field == "iban":
        return None if valid_iban(value) else IBAN_ERROR
    if field == "card_number":
        return None if valid_card(value) else CARD_ERROR
    if len(value) > MAX_ACCOUNT or not re.fullmatch(r"[0-9]+(?:[-./][0-9]+)*", value):
        return ACCOUNT_ERROR
    lengths = (bank or {}).get("account_lengths")
    if lengths and len(re.sub(r"[^0-9]", "", value)) not in lengths:
        return ACCOUNT_LENGTH_ERROR
    return None


def _root(banks: dict, name: str) -> str:
    seen = set()
    while name in banks and banks[name].get("merged_into") and name not in seen:
        seen.add(name)
        name = banks[name]["merged_into"]
    return name


def warnings_for(values: dict, bank_name: str, banks: dict) -> list[dict]:
    """``banks``: name -> {iban_code, card_bins, merged_into, active}."""
    bank = banks.get(bank_name)
    if not bank:
        return []
    found = []

    def warn(field, code, message):
        found.append({"field": field, "code": code, "message": message})

    if not bank.get("active", True):
        warn("bank_name", "bank_inactive", "بانک انتخاب‌شده ادغام شده یا فعال نیست.")
    root = _root(banks, bank_name)
    family = {name for name in banks if _root(banks, name) == root}
    iban = values.get("iban") or ""
    codes = {banks[name].get("iban_code") for name in family} - {None, ""}
    if valid_iban(iban) and codes and iban[4:7] not in codes:
        warn("iban", "iban_bank_mismatch", "کد بانک داخل شماره شبا با بانک انتخاب‌شده یکسان نیست.")
    card = values.get("card_number") or ""
    # Longest prefix wins (8-digit issuers inside a 6-digit range); an unknown prefix says nothing.
    matches = [(len(prefix), name) for name, row in banks.items()
               for prefix in row.get("card_bins") or () if card.startswith(prefix)]
    if matches:
        longest = max(length for length, _ in matches)
        if not family.intersection(name for length, name in matches if length == longest):
            warn("card_number", "card_bank_mismatch", "پیش‌شمارهٔ کارت متعلق به بانک دیگری است.")
    return found


def verification(values: dict, bank_name: str, banks: dict) -> tuple[str, list[dict]]:
    """Evaluate the stored information without turning format into ownership."""
    known = banks.get(bank_name)
    if not any(values.values()):
        return "not_recorded", []
    issues = [
        {"field": field, "code": "invalid_format", "message": message}
        for field in NORMALIZERS
        if values.get(field) and (message := error_for(field, values[field], known))
    ]
    if bank_name and not known:
        issues.append({"field": "bank_name", "code": "bank_unknown",
                       "message": "بانک ثبت‌شده در فهرست مرجع یافت نشد."})
    issues.extend(warnings_for(values, bank_name, banks))
    if issues:
        return "needs_review", issues
    if not (bank_name and values.get("account_holder") and (values.get("iban") or values.get("account_number"))):
        return "incomplete", []
    return "valid_format", []


def mask(field: str, value: str | None) -> str:
    value = str(value or "")
    if not value:
        return ""
    shown = value[-4:] if len(value) > 4 else ""
    prefix = "IR" if field == "iban" and value.upper().startswith("IR") else ""
    return prefix + "*" * (len(value) - len(prefix) - len(shown)) + shown
