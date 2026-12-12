"""Append missing punches; leave changes to existing punches for HR review."""

import re
from datetime import date, datetime, time, timedelta

KIND = "attendance_correction"
LABEL = "اصلاح تردد"
PARAMETERS = {
    "date": {"label": "تاریخ تردد", "types": ["Date"], "required": True},
    "kind": {"label": "نوع اصلاح", "types": ["Select"], "required": True},
    "in_time": {"label": "ساعت ورود پیشنهادی", "types": ["Time"], "required": False},
    "out_time": {"label": "ساعت خروج پیشنهادی", "types": ["Time"], "required": False},
    "reason": {"label": "دلیل اصلاح تردد", "types": ["LongText"], "required": False},
}
REVIEW_REASONS = {
    "correct_recorded_time": "نیاز به اقدام HR؛ اصلاح ساعت ثبت‌شده باید با بررسی رکورد اصلی انجام شود.",
    "other": "نیاز به اقدام HR؛ نوع عملیات برای سایر موارد مشخص نشده است.",
}
PUNCHES = {"missing_entry": ("in_time", "IN"), "missing_exit": ("out_time", "OUT")}


def _at(day, value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, timedelta):
        return datetime.combine(day, time.min) + value
    return datetime.combine(day, value if isinstance(value, time) else time.fromisoformat(str(value)))


def form_context(company, employee, raw_date):
    """Only the current employee's attendance facts, in the effective shift window."""
    import frappe

    from asoud_erp.api.v1.forms import employee_schedule

    if not employee:
        raise ValueError("پروندهٔ پرسنلی فعال متقاضی در این دفتر ثبت نشده است.")
    try:
        day = date.fromisoformat(raw_date)
    except (TypeError, ValueError):
        raise ValueError("تاریخ تردد معتبر نیست.") from None
    schedule = employee_schedule(company, raw_date, raw_date)["data"][0]
    attendance = frappe.db.get_value("Attendance",
        {"company": company, "employee": employee, "attendance_date": day, "docstatus": 1},
        ["in_time", "out_time", "shift"], as_dict=True) or {}
    shift = attendance.get("shift") or schedule.get("shift_type")
    shift_fields = ("start_time", "end_time", "begin_check_in_before_shift_start_time",
                    "allow_check_out_after_shift_end_time")
    native = frappe.db.get_value("Shift Type", shift, list(shift_fields), as_dict=True) if shift else None
    low, high = datetime.combine(day, time.min), datetime.combine(day, time.max)
    window = None
    if native and native.start_time is not None and native.end_time is not None:
        start = _at(day, native.start_time)
        end = _at(day, native.end_time)
        if end < start:
            end += timedelta(days=1)
        low = start - timedelta(minutes=native.begin_check_in_before_shift_start_time or 0)
        high = end + timedelta(minutes=native.allow_check_out_after_shift_end_time or 0)
        window = (low, high)
    punches = frappe.get_all("Employee Checkin",
        filters={"employee": employee, "time": ["between", [low, high]]},
        fields=["time", "log_type"], order_by="time asc", limit_page_length=0)
    events = {}
    for kind, field in (("IN", "in_time"), ("OUT", "out_time")):
        matching = [p.time for p in punches if p.log_type == kind]
        native_time = attendance.get(field)
        if native_time:
            events[kind] = _at(day, native_time)
        elif matching:
            events[kind] = _at(day, matching[0] if kind == "IN" else matching[-1])
    return day, shift, window, events


def _form_event(values):
    kind = values.get("correction_type")
    return {"missing_check_in": "IN", "missing_check_out": "OUT",
            "correct_recorded_time": {"check_in": "IN", "check_out": "OUT"}.get(values.get("recorded_event")),
            "other": "other"}.get(kind)


def validate_form(company, employee, form_name, values, *, look_for_open=True):
    """Validate the published attendance form; never replace the native punch automatically."""
    import json

    import frappe

    event = _form_event(values)
    kind = values.get("correction_type")
    fields = {
        "missing_check_in": "proposed_check_in_time",
        "missing_check_out": "proposed_check_out_time",
        "correct_recorded_time": "proposed_correct_in_time" if event == "IN" else "proposed_correct_out_time",
    }
    key = fields.get(kind)
    extra_day = bool(values.get(f"{key}__next_day")) if key else False
    day, _, window, events = form_context(company, employee, values.get("attendance_date"))
    if kind in {"missing_check_in", "missing_check_out"} and event in events:
        label = "ورود" if event == "IN" else "خروج"
        raise ValueError(f"ساعت {label} قبلاً ثبت شده است. برای تغییر آن، «اصلاح ساعت ثبت‌شده» را انتخاب کنید.")
    if kind == "correct_recorded_time" and event not in events:
        raise ValueError("برای ساعت انتخاب‌شده رکورد واقعی تردد وجود ندارد.")
    if key:
        try:
            clock = time.fromisoformat(values[key])
            if clock.tzinfo is not None:
                raise ValueError
            proposed = datetime.combine(day + timedelta(days=int(extra_day)), clock)
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("ساعت پیشنهادی معتبر نیست.") from None
        if window and not (window[0] <= proposed <= window[1]):
            raise ValueError("ساعت پیشنهادی یا گزینهٔ روز بعد با بازهٔ مجاز شیفت سازگار نیست.")
        if kind in {"missing_check_in", "missing_check_out"} and frappe.db.exists(
                "Employee Checkin", {"employee": employee, "time": proposed, "log_type": event}):
            raise ValueError("این تردد در ساعت پیشنهادی قبلاً ثبت شده است.")
        opposite = events.get("OUT" if event == "IN" else "IN")
        if opposite and ((event == "IN" and proposed >= opposite) or (event == "OUT" and proposed <= opposite)):
            raise ValueError("ساعت خروج باید پس از ساعت ورود باشد؛ تاریخ و گزینهٔ روز بعد را بررسی کنید.")
    if look_for_open:
        open_entries = frappe.db.sql("""
            select distinct e.name, e.values_json from `tabASOUD Form Entry` e
            left join `tabASOUD Workflow Instance` i on i.reference_doctype='ASOUD Form Entry'
                and i.reference_name=e.name and i.status='Running'
            left join `tabASOUD Workflow Request` r on e.reference_doctype='ASOUD Workflow Request'
                and r.name=e.reference_name and r.company=e.company and r.owner=e.owner
                and r.status_key in ('submitted', 'in_review', 'returned')
            where e.company=%s and e.owner=%s and e.form=%s
                and json_value(e.values_json, '$.attendance_date')=%s
                and (i.name is not null or r.name is not null)
        """, (company, frappe.session.user, form_name, day.isoformat()), as_dict=True)
        if any(_form_event(json.loads(entry.values_json)) == event for entry in open_entries):
            raise ValueError("برای همین تاریخ و تردد، یک درخواست باز وجود دارد.")


def build(params: dict, ctx: dict) -> dict:
    """Build a native payload without importing Frappe or changing the supplied values."""
    if not isinstance(params, dict) or not isinstance(ctx, dict):
        raise ValueError("اطلاعات اصلاح تردد معتبر نیست.")
    if not isinstance(ctx.get("company"), str) or not ctx["company"].strip():
        raise ValueError("شرکت درخواست مشخص نشده است.")
    if not isinstance(ctx.get("employee"), str) or not ctx["employee"].strip():
        raise ValueError("پرونده پرسنلی درخواست‌دهنده ثبت نشده است.")
    day = params.get("date")
    try:
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
            raise ValueError
        day = date.fromisoformat(day)
    except (TypeError, ValueError):
        raise ValueError("تاریخ تردد معتبر نیست.") from None
    kind = params.get("kind")
    if not isinstance(kind, str) or kind not in (*PUNCHES, *REVIEW_REASONS):
        raise ValueError("نوع اصلاح تردد معتبر نیست.")
    if params.get("reason") is not None and not isinstance(params["reason"], str):
        raise ValueError("دلیل اصلاح تردد باید متن باشد.")
    if kind in REVIEW_REASONS:
        return {"needs_review": REVIEW_REASONS[kind]}
    key, log_type = PUNCHES[kind]
    clock = params.get(key)
    message = f"{PARAMETERS[key]['label']} معتبر نیست."
    try:
        if not isinstance(clock, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}(:[0-9]{2})?", clock):
            raise ValueError
        if int(clock[:2]) >= 24:
            raise ValueError
        clock = time.fromisoformat(clock)
    except (TypeError, ValueError):
        raise ValueError(message) from None
    next_day = params.get(f"{key}__next_day")
    if next_day is not None and next_day != "" and not isinstance(next_day, bool):
        raise ValueError("گزینه روز بعد معتبر نیست.")
    try:
        timestamp = datetime.combine(day + timedelta(days=1 if next_day else 0), clock)
    except OverflowError:
        raise ValueError("تاریخ تردد معتبر نیست.") from None
    return {
        "doctype": "Employee Checkin", "employee": ctx["employee"], "log_type": log_type,
        "time": timestamp.isoformat(sep=" "), "docstatus": 0,
    }


def apply(request, params: dict):
    """Insert through HRMS; transaction savepoint and result persistence belong to dispatch."""
    import frappe

    from asoud_erp.services.request_templates.base import NativeResult
    from asoud_erp.services.session_scope import as_administrator

    if not request.get("company"):
        frappe.throw("شرکت درخواست مشخص نشده است.")
    if not request.get("owner"):
        frappe.throw("پرونده پرسنلی درخواست‌دهنده ثبت نشده است.")
    employee_filters = {"user_id": request.owner, "company": request.company}
    if request.get("requester_employee"):
        employee_filters["name"] = request.requester_employee
    # Serialize punches for this employee, including competing approved requests.
    employee = frappe.db.get_value(
        "Employee", {**employee_filters, "status": "Active"},
        ["name"], as_dict=True, for_update=True,
    )
    if not employee:
        if frappe.db.exists("Employee", {**employee_filters, "status": ["!=", "Active"]}):
            frappe.throw("پرونده پرسنلی درخواست‌دهنده فعال نیست.")
        frappe.throw("پرونده پرسنلی درخواست‌دهنده ثبت نشده است.")
    ctx = {"company": request.company, "employee": employee.name, "user": request.owner,
           "request_name": request.name, "today": frappe.utils.nowdate()}
    payload = build(params, ctx)
    if "needs_review" in payload:
        return NativeResult(status="needs_review", reason=payload["needs_review"])
    duplicate = frappe.db.exists("Employee Checkin", {
        "employee": employee.name, "time": payload["time"], "log_type": payload["log_type"],
    })
    if duplicate:
        frappe.throw("برای این کارمند تردد با همین زمان و نوع قبلاً ثبت شده است.")
    if frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking"):
        frappe.throw("ثبت تردد به موقعیت مکانی نیاز دارد؛ درخواست باید توسط منابع انسانی بررسی شود.")
    with as_administrator():
        try:
            doc = frappe.get_doc(payload).insert(ignore_permissions=True)
        except frappe.ValidationError:
            frappe.throw("ثبت تردد انجام نشد؛ تنظیمات شیفت و الزامات تردد را بررسی کنید.")
    return NativeResult(status="Created", doctype=doc.doctype, name=doc.name)
