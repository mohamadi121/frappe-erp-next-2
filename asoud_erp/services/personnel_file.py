"""Pure rules of the personnel file (no Frappe imports): validity, tenure, states."""

from datetime import date

from asoud_erp.services.employment_periods import employee_periods, tenure

EXPIRY_WARNING_DAYS = 30

PROMOTION_FIELDS = {"designation": "Designation", "department": "Department", "branch": "Branch",
                    "employment_type": "Employment Type"}

HISTORY_TITLES = {
    "joining": "استخدام",
    "internal": "سابقه سازمانی",
    "promotion": "ارتقا یا تغییر سمت",
    "transfer": "انتقال",
    "contract": "قرارداد",
    "salary": "تعیین حقوق",
    "relieving": "پایان همکاری",
    "planned_exit": "تاریخ ثبت‌شده برای پایان همکاری",
    "unit": "تغییر واحد سازمانی",
    "position": "تغییر جایگاه",
    "manager": "تغییر مدیر مستقیم",
    "employment_type": "تغییر نوع همکاری",
    "status": "تغییر وضعیت همکاری",
    "period": "تغییر دوره همکاری",
    "contract_change": "تغییر قرارداد",
    "core": "تغییر اطلاعات اصلی",
    "bank": "تغییر اطلاعات بانکی",
}
HISTORY_LIMIT = 100

ATTENDANCE_LABELS = {"Present": "حاضر", "Absent": "غایب", "On Leave": "مرخصی", "Half Day": "نیم‌روز",
                     "Work From Home": "دورکاری"}
LOG_TYPE_LABELS = {"IN": "ورود", "OUT": "خروج"}
VALUE_LABELS = {
    "Male": "مرد", "Female": "زن", "Other": "سایر", "Single": "مجرد", "Married": "متأهل",
    "Divorced": "مطلقه", "Widowed": "همسر فوت‌شده",
}
CONTRACT_STATE_LABELS = {"draft": "پیش‌نویس", "cancelled": "باطل‌شده", "unsigned": "امضانشده",
                         "upcoming": "آینده", "active": "جاری", "expired": "پایان‌یافته",
                         "addendum": "الحاقیه"}

# Employee / Party Profile field -> history kind. Bank values are never copied into the history.
HISTORY_FIELDS = {
    "department": "unit", "designation": "position", "job_title": "position", "reports_to": "manager",
    "employment_type": "employment_type", "status": "status", "date_of_joining": "period",
    "relieving_date": "period", "contract_end_date": "contract_change",
    **dict.fromkeys(("bank_name", "bank_ac_no", "iban", "account_holder", "account_number", "card_number"),
                    "bank"),
}
CORE_FIELD_LABELS = {
    "display_name": "نام", "employee_name": "نام", "first_name": "نام", "middle_name": "نام میانی",
    "last_name": "نام خانوادگی", "alias_name": "نام مستعار", "national_id": "کد ملی",
    "father_name": "نام پدر", "birth_certificate_number": "شماره شناسنامه",
    "birth_certificate_issue_place": "محل صدور شناسنامه", "birth_place": "محل تولد",
    "birth_date": "تاریخ تولد", "date_of_birth": "تاریخ تولد", "employee_gender": "جنسیت",
    "gender": "جنسیت", "marital_status": "وضعیت تأهل", "blood_group": "گروه خونی",
    "nationality": "تابعیت", "residence_country": "کشور محل سکونت", "province": "استان", "city": "شهر",
    "region": "منطقه", "neighborhood": "محله", "address_line": "آدرس", "current_address": "آدرس",
    "postal_code": "کد پستی", "plaque": "پلاک", "unit": "واحد پستی", "mobile": "موبایل",
    "cell_number": "موبایل", "phone": "تلفن", "email": "ایمیل", "personal_email": "ایمیل",
    "company_email": "ایمیل سازمانی", "emergency_contact_name": "تماس اضطراری",
    "person_to_be_contacted": "تماس اضطراری", "emergency_phone": "تلفن اضطراری",
    "emergency_phone_number": "تلفن اضطراری", "emergency_relation": "نسبت تماس اضطراری",
    "relation": "نسبت تماس اضطراری",
}
HISTORY_FIELD_LABELS = {
    "department": "واحد سازمانی", "designation": "سمت", "job_title": "سمت", "reports_to": "مدیر مستقیم",
    "employment_type": "نوع همکاری", "status": "وضعیت همکاری", "date_of_joining": "شروع همکاری",
    "relieving_date": "پایان همکاری", "contract_end_date": "پایان قرارداد", "start_date": "تاریخ شروع",
    "end_date": "تاریخ پایان", "is_signed": "امضا",
}

# field, label, the file section that edits it, whether a contract cannot be recorded without it
EMPLOYMENT_FIELDS = (
    ("office", "دفتر کار", "organization", True),
    ("employee_gender", "جنسیت", "personal", True),
    ("birth_date", "تاریخ تولد", "personal", True),
    ("date_of_joining", "تاریخ شروع همکاری", "employment", True),
    ("employee_link", "اتصال پرونده به اطلاعات استخدامی", "employment", True),
    ("national_id", "کد ملی", "personal", False),
    ("department", "واحد سازمانی", "organization", False),
    ("job_title", "سمت", "organization", False),
    ("employment_type", "نوع همکاری", "employment", False),
)


def missing_employment_fields(values: dict) -> list[dict]:
    """``values`` is keyed by the field names of ``EMPLOYMENT_FIELDS``; an absent key is not judged."""
    return [{"field": field, "label": label, "section": section, "blocking": blocking}
            for field, label, section, blocking in EMPLOYMENT_FIELDS
            if field in values and not values[field]]


def pair_contradicts(jobs: list[dict], designation, department) -> bool:
    """True when the chart defines this job title only in other units."""
    units = {row.get("department") for row in jobs if row.get("designation") == designation} - {None, ""}
    return bool(designation and department and units and department not in units)


def overlapping_contracts(rows: list[dict]) -> dict[str, list[str]]:
    """Names of the other base contracts sharing at least one day with each contract."""
    base = [row for row in rows if row.get("docstatus") != 2 and not row.get("amendment")
            and row.get("start_date")]
    result: dict[str, list[str]] = {}
    for row in base:
        start, end = as_date(row["start_date"]), as_date(row.get("end_date")) or date.max
        for other in base:
            if other["name"] != row["name"] and as_date(other["start_date"]) <= end \
                    and (as_date(other.get("end_date")) or date.max) >= start:
                result.setdefault(row["name"], []).append(other["name"])
    return result


def current_salary(rows: list[dict], today: date) -> tuple[dict | None, list[dict]]:
    """``(current, conflicting)``: several assignments on the effective date leave the amount unknown."""
    due = [row for row in rows if as_date(row["from_date"]) <= today]
    if not due:
        return None, []
    latest = max(as_date(row["from_date"]) for row in due)
    same = [row for row in due if as_date(row["from_date"]) == latest]
    return (None, same) if len(same) > 1 else (same[0], [])


def manager_assignment(history: list[dict], manager: str | None) -> str | None:
    """Date of the recorded change that put the current manager in place, else ``None``."""
    if not manager or not history:
        return None
    latest = max(history, key=lambda row: row.get("date") or "")
    return latest.get("date") or None if latest.get("manager") == manager else None


def _state(state: str, reason: str | None = None, **values) -> dict:
    return {"state": state, "reason": reason, **values}


def tenure_card(length: dict | None, reason: str | None) -> dict:
    if reason:
        state = "unavailable" if reason in {"not_linked", "error"} else "not_recorded"
        return _state(state, reason, value=None)
    return _state("ok" if length["days"] else "zero", value=length)


def contract_card(contracts: list[dict], recorded_end: str | None, today: date) -> dict:
    """The end of the contract in force; else the next one, else the last one."""
    final = [row for row in contracts if row.get("state") in {"active", "upcoming", "expired"}]
    for wanted in ("active", "upcoming", "expired"):
        rows = [row for row in final if row["state"] == wanted]
        if rows:
            row = max(rows, key=lambda item: item.get("end_date") or "9999")
            return _state("ok", None if row.get("end_date") else "open_ended", end_date=row.get("end_date") or None,
                          days_remaining=row.get("days_remaining"), contract=row["name"],
                          contract_state=wanted, source="contract")
    if recorded_end:
        return _state("ok", end_date=recorded_end, days_remaining=days_remaining(recorded_end, today),
                      contract=None, contract_state=None, source="employee")
    reason = "no_final_contract" if any(row.get("state") in {"draft", "unsigned"} for row in contracts) else None
    return _state("not_recorded", reason, end_date=None, days_remaining=None, contract=None,
                  contract_state=None, source=None)


def attendance_card(attendance: dict) -> dict:
    values = {key: attendance.get(source) for key, source in (
        ("from_date", "from_date"), ("to_date", "to_date"), ("absent", "absent"),
        ("late_entries", "late_entries"), ("early_exits", "early_exits"))}
    if not sum((attendance.get("by_status") or {}).values()):
        reason = "unprocessed_checkins" if attendance.get("checkins") else None
        return _state("not_recorded", reason, **{**values, "absent": None, "late_entries": None,
                                                  "early_exits": None})
    found = values["absent"] or values["late_entries"] or values["early_exits"]
    return _state("ok" if found else "zero", **values)


def leave_card(rows: list[dict]) -> dict:
    if not rows:
        return _state("not_recorded", "no_allocation", remaining=None)
    remaining = sum(float(row.get("remaining_leaves") or 0) for row in rows)
    return _state("ok" if remaining else "zero", remaining=remaining)


def count_card(count: int, total: int | None = None) -> dict:
    """``total`` 0 means there is nothing that could have been counted."""
    if total == 0:
        return _state("not_recorded", count=None)
    return _state("ok" if count else "zero", count=count)


def failed_card(state: str, reason: str | None = None) -> dict:
    return _state(state, reason)


def as_date(value) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def document_status(expiry, today: date) -> str:
    """``no_expiry``, ``expired``, ``expiring`` (within 30 days) or ``valid``."""
    end = as_date(expiry)
    if end is None:
        return "no_expiry"
    if end < today:
        return "expired"
    if (end - today).days <= EXPIRY_WARNING_DAYS:
        return "expiring"
    return "valid"


def service_length(joining, today: date, until=None, *, status=None, exit_ended=False) -> dict | None:
    """Whole years and months of service up to ``until`` (relieving) or today."""
    periods, reason = employee_periods(joining, until, status, today, exit_ended=exit_ended)
    return None if reason else tenure(periods, today)


def contract_state(start, end, docstatus: int, is_signed: bool, today: date) -> str:
    """``draft``, ``cancelled``, ``unsigned``, ``upcoming``, ``active`` or ``expired``."""
    if docstatus == 2:
        return "cancelled"
    if docstatus == 0:
        return "draft"
    if not is_signed:
        return "unsigned"
    begin, finish = as_date(start), as_date(end)
    if begin and begin > today:
        return "upcoming"
    if finish and finish < today:
        return "expired"
    return "active"


def days_remaining(end, today: date) -> int | None:
    finish = as_date(end)
    return None if finish is None else (finish - today).days


def sort_history(events: list[dict]) -> list[dict]:
    """Newest first; undated events last."""
    return sorted(events, key=lambda row: (row.get("date") or "", row.get("order", 0)), reverse=True)


def promotion_rows(employee_values: dict, changes: dict) -> list[dict]:
    """Employee Property History rows for the fields that actually change."""
    unknown = set(changes) - set(PROMOTION_FIELDS)
    if unknown:
        raise ValueError("این فیلد در سند تغییر سازمانی یا نوع همکاری قابل تغییر نیست.")
    rows = []
    for field, label in PROMOTION_FIELDS.items():
        new = str(changes.get(field) or "").strip()
        current = str(employee_values.get(field) or "")
        if new and new != current:
            rows.append({"property": label, "fieldname": field, "current": current, "new": new})
    if not rows:
        raise ValueError("The promotion does not change anything")
    return rows
