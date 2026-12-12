import base64
import re
from datetime import date, time
from decimal import Decimal

PERSONAL_FIELDS = {
    "display_name", "first_name", "last_name", "national_id", "birth_date", "employee_gender", "father_name",
    "alias_name", "birth_certificate_number", "birth_certificate_issue_place",
    "nationality", "birth_place", "residence_country",
    "mobile", "phone", "email", "province", "city", "address_line", "postal_code",
    "date_of_joining", "job_title", "department", "employment_type",
    # Stored on Employee (see personnel_employee.EMPLOYEE_FIELDS).
    "marital_status", "blood_group", "emergency_contact_name", "emergency_phone",
    "emergency_relation", "company_email", "branch", "reports_to",
    "final_confirmation_date", "contract_end_date", "notice_number_of_days",
}

# Bank details stay on the ERPNext Employee form; this API neither edits nor returns them.

DOCUMENT_CATEGORIES = {"Identity", "Education", "Employment", "Medical", "Financial", "Other"}
PARTY_PORTRAIT_FIELD = "asoud_personnel_portrait"

FINANCIAL_FIELDS = {
    "base_salary", "housing_allowance", "transport_allowance", "other_allowances",
    "deductions", "net_salary",
}


def validate_record(data):
    if not isinstance(data, dict):
        raise ValueError("Record must be an object")
    if data.get("kind") not in {"attendance", "evaluation", "document", "photo", "history"}:
        raise ValueError("Invalid record kind")
    if not 1 <= len(str(data.get("title", "")).strip()) <= 140:
        raise ValueError("Title is required (maximum 140 characters)")
    date.fromisoformat(data.get("date", ""))
    if len(str(data.get("notes", ""))) > 5000:
        raise ValueError("Notes exceed 5000 characters")
    if data["kind"] == "attendance":
        if time.fromisoformat(data.get("start", "")) >= time.fromisoformat(data.get("end", "")):
            raise ValueError("End time must be later than start time")
    if data["kind"] == "evaluation":
        score = data.get("score")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 100:
            raise ValueError("Score must be between 0 and 100")
    if data["kind"] == "document":
        if data.get("document_category") not in (None, "", *DOCUMENT_CATEGORIES):
            raise ValueError("Invalid document category")
        if len(str(data.get("document_number") or "")) > 140:
            raise ValueError("Document number is too long")
        if data.get("expiry_date"):
            if date.fromisoformat(data["expiry_date"]) < date.fromisoformat(data["date"]):
                raise ValueError("Expiry date must not be before the issue date")
    if data["kind"] in {"photo", "document"}:
        if len(data.get("file", "")) > 7 * 1024 * 1024:
            raise ValueError("File exceeds size limit")
        raw = base64.b64decode(data.get("file", ""), validate=True)
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise ValueError("File must be between 1 byte and 5 MB")
        image = raw.startswith(b"\xff\xd8\xff") or raw.startswith(b"\x89PNG\r\n\x1a\n")
        if not image and not (data["kind"] == "document" and raw.startswith(b"%PDF-")):
            raise ValueError("Only JPEG, PNG and PDF documents are accepted")
    return {key: data[key] for key in
            ("kind", "title", "date", "notes", "start", "end", "score", "file", "filename", "appraisal_cycle",
             "document_category", "document_number", "expiry_date") if key in data}


def validate_financial(data):
    import math

    for key in FINANCIAL_FIELDS.intersection(data):
        value = data[key]
        if value in (None, ""):
            continue
        try:
            if isinstance(value, bool) or not math.isfinite(float(value)) or not 0 <= float(value) <= 10**15:
                raise ValueError("Invalid financial amount")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid financial amount: {key}") from exc


def validate_profile_update(data, previous):
    """Validate changed inputs; do not invalidate historic records on unrelated edits."""
    from asoud_erp.services.party_validation import is_valid_iranian_national_code

    country = str(data.get("residence_country", previous.get("residence_country")) or "").strip()
    iranian_address = country in ("", "Iran")
    for key, pattern, message in (
        ("mobile", r"09[0-9]{9}", "موبایل باید ۱۱ رقم و با ۰۹ شروع شود."),
        ("phone", r"0[1-8][0-9]{9}", "تلفن ثابت باید ۱۱ رقم و با پیش‌شمارهٔ ۰ وارد شود."),
        ("emergency_phone", r"0[1-9][0-9]{9}", "شمارهٔ تماس اضطراری باید ۱۱ رقم و با ۰ شروع شود."),
        ("notice_number_of_days", r"[0-9]{1,5}", "مهلت اعلام باید تعداد روز معتبر و غیرمنفی باشد."),
        ("national_id", r"[0-9]{10}", "کد ملی معتبر نیست."),
        ("birth_certificate_number", r"[0-9]{1,20}", "شماره شناسنامه باید عددی و حداکثر ۲۰ رقم باشد."),
    ):
        value = str(data.get(key) if data.get(key) is not None else "").strip()
        if not iranian_address and key in {"mobile", "phone", "emergency_phone"}:
            if re.fullmatch(r"\+[1-9][0-9]{6,14}", value):
                continue
            message = "شماره معتبر محلی یا بین‌المللی با پیش‌شمارهٔ + وارد کنید."
        if value and value != str(previous.get(key) or "") and (
            not re.fullmatch(pattern, value) or key == "national_id" and not is_valid_iranian_national_code(value)
        ):
            raise ValueError(message)
    for key in ("first_name", "last_name", "emergency_contact_name", "emergency_relation"):
        if key not in data or data[key] == previous.get(key):
            continue
        value = str(data[key] or "").strip()
        if (not value and key in {"first_name", "last_name"}) or len(value) > 140 or re.search(r"\d", value):
            raise ValueError("نام، نام خانوادگی و مشخصات تماس اضطراری را به‌صورت متن معتبر وارد کنید.")
    emergency_fields = ("emergency_contact_name", "emergency_phone", "emergency_relation")
    if any(key in data and str(data[key] or "") != str(previous.get(key) or "")
           for key in emergency_fields):
        name, phone, relation = (str(data.get(key, previous.get(key)) or "").strip() for key in emergency_fields)
        if (name or phone or relation) and not (name and phone):
            raise ValueError("برای تماس اضطراری، نام شخص و شماره تماس را با هم وارد کنید.")
    if "birth_date" in data and data["birth_date"] and data["birth_date"] != previous.get("birth_date"):
        try:
            birth = date.fromisoformat(data["birth_date"])
        except (TypeError, ValueError) as exc:
            raise ValueError("تاریخ تولد معتبر را از تقویم انتخاب کنید.") from exc
        if birth > date.today():
            raise ValueError("تاریخ تولد نمی‌تواند در آینده باشد.")
    for key in ("email", "company_email"):
        value = str(data.get(key) or "").strip()
        if value and value != str(previous.get(key) or "") and (
            len(value) > 140 or not re.fullmatch(r"[^@\s,;]+@[^@\s,;.]+(?:\.[^@\s,;.]+)+", value)
        ):
            raise ValueError("نشانی ایمیل شخصی یا سازمانی معتبر نیست.")
    postal = str(data.get("postal_code", previous.get("postal_code")) or "").strip()
    if postal and any(key in data and str(data[key] or "") != str(previous.get(key) or "")
                      for key in ("residence_country", "postal_code")):
        if iranian_address and not re.fullmatch(r"[0-9]{10}", postal):
            raise ValueError("کد پستی ایران باید ۱۰ رقم باشد.")
        if not iranian_address and len(postal) > 140:
            raise ValueError("کد پستی بیش از حد طولانی است.")
    for field in ("date_of_joining", "final_confirmation_date", "contract_end_date"):
        if data.get(field):
            try:
                date.fromisoformat(data[field])
            except (TypeError, ValueError) as exc:
                raise ValueError("تاریخ معتبر را از تقویم انتخاب کنید.") from exc


def derived_net_salary(data):
    components = ("base_salary", "housing_allowance", "transport_allowance", "other_allowances", "deductions")
    if not all(key in data for key in components):
        return
    amounts = [Decimal(str(data[key] or 0)) for key in components]
    if all(data[key] in (None, "") for key in components):
        data["net_salary"] = ""
        return
    net = sum(amounts[:-1]) - amounts[-1]
    if net < 0 or net > 10**15:
        raise ValueError("حقوق خالص معتبر نیست؛ مجموع حقوق، مزایا و کسورات را بررسی کنید.")
    data["net_salary"] = format(net, "f")
