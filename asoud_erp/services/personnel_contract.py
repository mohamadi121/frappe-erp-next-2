import base64
import json
import re
from datetime import date, time
from decimal import Decimal

PERSONAL_FIELDS = {
    "display_name", "first_name", "middle_name", "last_name", "national_id", "birth_date", "employee_gender", "father_name",
    "alias_name", "birth_certificate_number", "birth_certificate_issue_place",
    "nationality", "birth_place", "residence_country",
    "mobile", "phone", "secondary_phone", "email", "website", "permanent_address",
    "province", "city", "address_line", "postal_code",
    "region", "neighborhood", "plaque", "unit", "latitude", "longitude",
    "date_of_joining", "job_title", "department", "employment_type",
    # Stored on Employee (see personnel_employee.EMPLOYEE_FIELDS).
    "marital_status", "blood_group", "emergency_contact_name", "emergency_phone",
    "emergency_relation", "company_email", "branch", "reports_to",
    "final_confirmation_date", "contract_end_date", "notice_number_of_days",
    "scheduled_confirmation_date", "relieving_date", "planned_end_date", "family_background",
}

#: Personal details kept on the profile until the Employee exists.
PRE_EMPLOYMENT_PERSONAL = {
    "marital_status", "blood_group", "emergency_contact_name", "emergency_phone", "emergency_relation",
}


def dossier_date_range(from_date, to_date):
    import frappe

    try:
        start, end = [date.fromisoformat(value).isoformat() if value else None for value in (from_date, to_date)]
    except (TypeError, ValueError):
        frappe.throw("بازهٔ تاریخ معتبر نیست.")
    if start and end and start > end:
        frappe.throw("پایان بازه نمی‌تواند پیش از آغاز آن باشد.")
    return start, end

# Bank details stay on the ERPNext Employee form; this API neither edits nor returns them.

DOCUMENT_CATEGORIES = {"Identity", "Education", "Employment", "Medical", "Financial", "Other"}
PARTY_PORTRAIT_FIELD = "asoud_personnel_portrait"

FINANCIAL_FIELDS = {
    "base_salary", "housing_allowance", "transport_allowance", "other_allowances",
    "deductions", "net_salary",
}


COORDINATE_LIMITS = {"latitude": 90, "longitude": 180}

#: Stored values of the cash/sales duties of a person. They are not access roles.
OPERATIONAL_ROLES = ("صندوق", "فروشنده", "تنخواه‌گردان", "بازاریاب")

#: Display titles of Employment Type ids; the stored ids never change.
EMPLOYMENT_TYPE_LABELS = {
    "Apprentice": "کارآموز حرفه‌ای",
    "Commission": "پورسانتی",
    "Contract": "قراردادی",
    "Full-time": "تمام‌وقت",
    "Intern": "کارورز",
    "Part-time": "پاره‌وقت",
    "Piecework": "کارمزدی",
    "Probation": "دوره آزمایشی",
    "Internship": "کارآموزی",
    "Temporary": "موقت",
    "Permanent": "دائم",
}

#: An ERPNext Employee cannot exist without these.
REQUIRED_EMPLOYEE_VALUES = (
    ("employee_gender", "جنسیت برای پرسنل الزامی است و نمی‌توان آن را خالی کرد."),
    ("birth_date", "تاریخ تولد برای پرسنل الزامی است و نمی‌توان آن را خالی کرد."),
    ("date_of_joining", "تاریخ شروع همکاری برای پرسنل الزامی است و نمی‌توان آن را خالی کرد."),
)


def employment_type_label(value) -> str:
    return EMPLOYMENT_TYPE_LABELS.get(value, value or "")


def require_employee_values(data):
    for key, message in REQUIRED_EMPLOYEE_VALUES:
        if key in data and not str(data[key] or "").strip():
            raise ValueError(message)


def canonical_mobile(value):
    """Iranian mobile spellings (+98, 0098, without the zero) become 09xxxxxxxxx."""
    match = re.fullmatch(r"(?:\+98|0098|98|0)?(9[0-9]{9})", re.sub(r"[\s-]", "", str(value or "")))
    return "0" + match[1] if match else value


def coordinates(latitude, longitude):
    """(0, 0) is how the Float columns hold «not recorded»."""
    pair = (float(latitude or 0), float(longitude or 0))
    return (None, None) if pair == (0, 0) else pair


def operational_roles(stored, employee_roles):
    """The saved list; before the first save, the labels already kept with the access roles."""
    def parse(raw):
        try:
            values = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return []
        return values if isinstance(values, list) else []

    values = parse(employee_roles if stored in (None, "") else stored)
    return [value for value in values if value in OPERATIONAL_ROLES]


def clean_operational_roles(value):
    try:
        values = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        values = None
    if not isinstance(values, list) or any(item not in OPERATIONAL_ROLES for item in values):
        raise ValueError("نقش عملیاتی را از فهرست صندوق، فروشنده، تنخواه‌گردان و بازاریاب انتخاب کنید.")
    return list(dict.fromkeys(values))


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
        if not isinstance(data.get("file"), str) or len(data["file"]) > 4 * ((5 * 1024 * 1024 + 2) // 3):
            raise ValueError("File exceeds size limit")
        raw = base64.b64decode(data.get("file", ""), validate=True)
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise ValueError("File must be between 1 byte and 5 MB")
        image = raw.startswith(b"\xff\xd8\xff") or raw.startswith(b"\x89PNG\r\n\x1a\n")
        if not image and not (data["kind"] == "document" and raw.startswith(b"%PDF-")):
            raise ValueError("Only JPEG, PNG and PDF documents are accepted")
        from asoud_erp.services.workflow_attachment_content import content_matches_extension, safe_filename

        filename = safe_filename(data.get('filename') or ('portrait.jpg' if raw.startswith(b'\xff\xd8\xff') else
                                 'portrait.png' if image else 'document.pdf'))
        if not content_matches_extension(raw, '.' + filename.rsplit('.', 1)[-1].lower()):
            raise ValueError("محتوای فایل خراب است یا با پسوند آن مطابقت ندارد.")
        data = {**data, 'filename': filename}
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
    value = str(data.get("secondary_phone") or "").strip()
    if value and value != str(previous.get("secondary_phone") or "") and not re.fullmatch(
            r"\+?[0-9][0-9 -]{2,19}", value):
        raise ValueError("تلفن دوم معتبر نیست.")
    _validate_location(data, previous)
    for key in ("first_name", "middle_name", "last_name", "emergency_contact_name", "emergency_relation"):
        if key not in data or data[key] == previous.get(key):
            continue
        value = str(data[key] or "").strip()
        if (not value and key == "first_name") or len(value) > 140 or re.search(r"\d", value):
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
    background = data.get("family_background")
    if background is not None and (not isinstance(background, str) or len(background) > 1000 or "\0" in background):
        raise ValueError("توضیحات خانوادگی باید متن معتبر و حداکثر ۱۰۰۰ نویسه باشد.")
    fields = ("date_of_joining", "scheduled_confirmation_date", "final_confirmation_date",
              "contract_end_date", "planned_end_date", "relieving_date")
    changed = {key for key in fields if key in data and str(data[key] or "") != str(previous.get(key) or "")}
    if changed:
        try:
            dates = {key: date.fromisoformat(str(value)) if value else None
                     for key in fields if (value := data.get(key, previous.get(key))) or key in changed}
        except (TypeError, ValueError) as exc:
            raise ValueError("تاریخ معتبر را از تقویم انتخاب کنید.") from exc
        joining = dates.get("date_of_joining")
        for key in fields[1:]:
            value = dates.get(key)
            if value and joining and (key in changed or "date_of_joining" in changed) and value < joining:
                raise ValueError("تاریخ استخدامی نمی‌تواند پیش از شروع همکاری باشد.")
        for key in ("final_confirmation_date", "relieving_date"):
            if key in changed and dates.get(key) and dates[key] > date.today():
                raise ValueError("تاریخ واقعی نمی‌تواند در آینده باشد.")


def _validate_location(data, previous):
    try:
        new = {key: float(data.get(key, previous.get(key)) or 0) for key in COORDINATE_LIMITS}
        old = {key: float(previous.get(key) or 0) for key in COORDINATE_LIMITS}
    except (TypeError, ValueError) as exc:
        raise ValueError("مختصات موقعیت باید عدد باشد.") from exc
    if new == old:
        return
    if any(not abs(new[key]) <= limit for key, limit in COORDINATE_LIMITS.items()):
        raise ValueError("مختصات موقعیت خارج از محدودهٔ معتبر است.")
    if bool(new["latitude"]) != bool(new["longitude"]):
        raise ValueError("برای مختصات موقعیت، طول و عرض جغرافیایی را با هم وارد کنید.")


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
