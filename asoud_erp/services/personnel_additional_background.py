"""Validation of dossier data absent from the native Employee child tables."""

import json
from datetime import date
from decimal import Decimal, InvalidOperation

from asoud_erp.services.digits import to_ascii_digits
from asoud_erp.services.personnel_dossier_metadata import FAMILY_FIELD, MARRIAGE_FIELD, SUPPLEMENTARY_FIELD

SECTIONS = {
    "family": (FAMILY_FIELD, "ASOUD Personnel Family Member", {
        key: key for key in ("first_name", "last_name", "relationship", "national_id", "birth_date", "gender",
                             "dependent", "supplementary_status", "notes")
    }),
    "supplementary_insurance": (SUPPLEMENTARY_FIELD, "ASOUD Supplementary Insurance", {
        key: key for key in ("provider_id", "policy_number", "plan", "status", "start_date", "end_date",
                             "status_reason", "family_ids")
    }),
}
STATUSES = {
    "relationship": {"Spouse", "Child", "Parent", "Other"},
    "supplementary_status": {"Covered", "Not Covered", "Pending"},
    "status": {"Active", "Suspended", "Ended"},
    "study_status": {"In Progress", "Completed", "Discontinued"},
    "passing_year_basis": {"Solar Hijri"},
}
GRADE_SCALES = {"20": Decimal(20), "100": Decimal(100), "4": Decimal(4)}
QUALIFICATIONS = (
    ("بدون تحصیلات رسمی", "Under Graduate"), ("ابتدایی", "Under Graduate"),
    ("متوسطهٔ اول", "Under Graduate"), ("متوسطهٔ دوم", "Under Graduate"),
    ("دیپلم", "Under Graduate"), ("کاردانی", "Under Graduate"),
    ("کارشناسی", "Graduate"), ("کارشناسی ارشد", "Post Graduate"),
    ("دکتری حرفه‌ای", "Post Graduate"), ("دکتری تخصصی", "Post Graduate"),
    ("سایر", "Under Graduate"),
)
QUALIFICATION_LEVELS = dict(QUALIFICATIONS)
QUALIFICATION_RANKS = {label: rank for rank, (label, _) in enumerate(QUALIFICATIONS)}
QUALIFICATION_RANKS["سایر"] = -1


def highest_education(rows, catalog_ranks):
    ranks = {**catalog_ranks, **QUALIFICATION_RANKS}
    native_ranks = {"Under Graduate": 0, "Graduate": 6, "Post Graduate": 7}
    completed = (row for row in rows if row.get("qualification") and row.get("study_status") == "Completed")
    return max(completed, key=lambda row: (
        ranks.get(row["qualification"], native_ranks.get(row.get("level"), -1)),
        (row.get("year_of_passing") or 0) if row.get("passing_year_basis") == "Solar Hijri" else 0,
    ), default=None)


def identifiers(value):
    try:
        values = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return []
    return values if isinstance(values, list) and all(isinstance(item, str) for item in values) else []


def clean_value(key, value):
    if key == "dependent":
        if type(value) not in (int, bool) or value not in (0, 1):
            raise ValueError("وضعیت تحت تکفل معتبر نیست.")
        return int(value)
    if key == "family_ids":
        if not isinstance(value, list) or len(value) > 100 or any(
                not isinstance(item, str) or not 1 <= len(item) <= 140 for item in value):
            raise ValueError("افراد تحت پوشش را از فهرست خانواده انتخاب کنید.")
        return json.dumps(list(dict.fromkeys(value)))
    if value in (None, ""):
        return None
    if key == "start_year":
        year = to_ascii_digits(str(value))
        if len(year) != 4 or not year.isascii() or not year.isdigit() or not 1200 <= int(year) <= 1600:
            raise ValueError("سال شمسی شروع تحصیل معتبر نیست.")
        return int(year)
    if not isinstance(value, str) or "\0" in value or len(value) > (1000 if key in {"notes", "status_reason"} else 140):
        raise ValueError("مقدار این سابقه معتبر نیست.")
    value = value.strip()
    if key in STATUSES and value not in STATUSES[key]:
        raise ValueError("گزینهٔ انتخاب‌شدهٔ سابقه معتبر نیست.")
    if key in {"birth_date", "start_date", "end_date", "marriage_date"}:
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value or key in {"birth_date", "marriage_date"} and parsed > date.today():
                raise ValueError
        except ValueError as exc:
            raise ValueError("تاریخ معتبر را از تقویم انتخاب کنید.") from exc
    if key == "national_id":
        from asoud_erp.services.party_validation import is_valid_iranian_national_code

        value = to_ascii_digits(value)
        if not is_valid_iranian_national_code(value):
            raise ValueError("کد ملی عضو خانواده معتبر نیست.")
    if key in {"first_name", "last_name"} and any(char.isdigit() for char in value):
        raise ValueError("نام و نام خانوادگی عضو خانواده باید متنی باشند.")
    if key == "grade_scale" and value not in GRADE_SCALES:
        raise ValueError("مقیاس نمره معتبر نیست.")
    return (to_ascii_digits(value) if key == "policy_number" else value) or None


def validate_row(person, employee, section, row, values, fields):
    import frappe

    merged = {key: values.get(field, row.get(field) if row else None) for key, field in fields.items()}
    if section == "family":
        if any(not merged[key] for key in ("first_name", "last_name", "relationship")):
            raise ValueError("نام، نام خانوادگی و نسبت عضو خانواده را وارد کنید.")
        if values.get(fields["national_id"]) and any(
                item.name != (row.name if row else None) and not item.archived and item.national_id == merged["national_id"]
                for item in employee.get(FAMILY_FIELD) or []):
            raise ValueError("عضو دیگری با همین کد ملی ثبت شده است.")
        if values.get(fields["gender"]) and not frappe.db.exists("Gender", merged["gender"]):
            raise ValueError("جنسیت را از فهرست معتبر انتخاب کنید.")
    elif section == "supplementary_insurance":
        if not merged["provider_id"] or not merged["policy_number"]:
            raise ValueError("بیمه‌گر و شماره بیمه‌نامه را وارد کنید.")
        if merged["start_date"] and merged["end_date"] and str(merged["end_date"]) < str(merged["start_date"]):
            raise ValueError("تاریخ پایان پوشش نمی‌تواند قبل از شروع باشد.")
        if fields["family_ids"] in values:
            members = {item.name for item in employee.get(FAMILY_FIELD) or [] if not item.archived}
            if set(identifiers(merged["family_ids"])) - members:
                raise ValueError("افراد تحت پوشش باید عضو فعال همین پرونده باشند.")
    elif section == "education":
        changed_dates = {fields[key] for key in ("start_year", "year_of_passing", "passing_year_basis", "study_status")}
        if changed_dates.intersection(values):
            from asoud_erp.services.jalali import current_jalali_year

            passing = merged["year_of_passing"]
            if merged["study_status"] == "Completed" and not passing:
                raise ValueError("برای سابقهٔ تکمیل‌شده سال فراغت را مشخص کنید.")
            if passing and merged["passing_year_basis"] == "Solar Hijri":
                if merged["start_year"] and passing < merged["start_year"]:
                    raise ValueError("سال فراغت نمی‌تواند قبل از شروع تحصیل باشد.")
                if merged["study_status"] == "Completed" and passing > current_jalali_year():
                    raise ValueError("سال فراغت سابقهٔ تکمیل‌شده نمی‌تواند در آینده باشد.")
        if merged["grade"] is not None and merged["grade_scale"] and set(values).intersection(
                {fields["grade"], fields["grade_scale"]}):
            try:
                grade = Decimal(to_ascii_digits(str(merged["grade"])))
                if not grade.is_finite() or not 0 <= grade <= GRADE_SCALES[merged["grade_scale"]]:
                    raise ValueError
            except (InvalidOperation, ValueError, KeyError) as exc:
                raise ValueError("نمره را مطابق مقیاس انتخاب‌شده وارد کنید.") from exc
        if values.get(fields["document_id"]):
            from asoud_erp.services.personnel_documents import list_documents

            if merged["document_id"] not in {doc["id"] for doc in list_documents(person, employee, date.today())}:
                raise ValueError("مدرک تحصیلی باید از مدارک مجاز همین پرونده انتخاب شود.")


def settings(employee):
    members = employee.get(FAMILY_FIELD) or []
    active = [item for item in members if not item.archived]
    return {"marriage_date": employee.get(MARRIAGE_FIELD), "marital_status": employee.marital_status,
            "family_background": employee.family_background,
            "children_count": sum(item.relationship == "Child" for item in active) if members else None,
            "dependents_count": sum(bool(item.dependent) for item in active) if members else None}
