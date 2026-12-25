"""Manual HR entry on native Employee Checkin with an atomic audit receipt."""

import json
import re
from datetime import date, datetime, time, timedelta
from uuid import UUID

import frappe
from frappe.utils import getdate, now_datetime

from asoud_erp.services import security_audit
from asoud_erp.services.digits import normalize_numeric_text
from asoud_erp.services.office_permission_scope import hr_subject_access
from asoud_erp.services.personnel_native import fingerprint

REASONS = {
    "forgotten": "فراموشی ثبت تردد",
    "device": "خرابی یا در دسترس نبودن دستگاه",
    "administrative": "ثبت طبق مستند اداری",
    "other": "سایر موارد",
}
AUDIT_ACTION = "attendance.manual"
DEVICE = "ASOUD HR manual"


def can_create(employee):
    from asoud_erp.api.v1.personnel import _manager

    return (_manager(employee.company, "write")
            and hr_subject_access(employee.company, employee.name, "Employee Checkin", "create")
            and frappe.has_permission("Employee Checkin", "create"))


def _clock(day, value):
    if not isinstance(value, str):
        raise ValueError
    raw = normalize_numeric_text(value) or ""
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", raw):
        raise ValueError
    return datetime.combine(day, time.fromisoformat(raw))


def create(employee, values, request_id):
    if not can_create(employee):
        frappe.throw("مجوز ثبت دستی تردد ندارید.", frappe.PermissionError)
    if isinstance(values, str):
        values = frappe.parse_json(values)
    allowed = {"date", "direction", "in_time", "out_time", "next_day", "reason", "notes"}
    if not isinstance(values, dict) or set(values) - allowed:
        frappe.throw("اطلاعات تردد دستی معتبر نیست.")
    direction = values.get("direction")
    reason = values.get("reason")
    notes = values.get("notes") or ""
    overnight = values.get("next_day", False)
    if (direction not in ("both", "in", "out") or not isinstance(reason, str) or reason not in REASONS
            or not isinstance(notes, str) or len(notes) > 400
            or not isinstance(overnight, bool) or (overnight and direction != "both")
            or (reason == "other" and not notes.strip())):
        frappe.throw("نوع تردد، دلیل و توضیحات را بررسی کنید.")
    try:
        day = date.fromisoformat(values.get("date") or "")
        request = str(UUID(request_id))
        end = day + timedelta(days=int(overnight))
        events = []
        if direction != "out":
            events.append((_clock(day, values.get("in_time")), "IN"))
        if direction != "in":
            events.append((_clock(end, values.get("out_time")), "OUT"))
    except (TypeError, ValueError, AttributeError, OverflowError):
        frappe.throw("تاریخ، ساعت یا شناسهٔ ثبت معتبر نیست.")
    if (len(events) == 2 and (events[1][0] <= events[0][0]
                             or events[1][0] - events[0][0] > timedelta(days=1))):
        frappe.throw("خروج باید بعد از ورود و در یک بازهٔ حداکثر ۲۴ ساعته باشد.")

    key = fingerprint([AUDIT_ACTION, frappe.session.user, request])
    digest = fingerprint([employee.company, employee.name, [(str(ts), kind) for ts, kind in events],
                          reason, notes.strip()])
    receipt = frappe.db.get_value("ASOUD Personnel Operation", {"request_id": key},
                                   ["employee", "action", "fingerprint"], as_dict=True, for_update=True)
    if receipt:
        if receipt.employee != employee.name or receipt.action != AUDIT_ACTION or receipt.fingerprint != digest:
            frappe.throw("این شناسه برای ثبت دیگری استفاده شده است.")
        return {"saved": True, "replayed": True}

    for timestamp, _kind in events:
        if (timestamp > now_datetime()
                or (employee.date_of_joining and timestamp.date() < getdate(employee.date_of_joining))
                or (employee.relieving_date and timestamp.date() > getdate(employee.relieving_date))):
            frappe.throw("تردد باید در دورهٔ همکاری و تا زمان جاری باشد.")

    existing = frappe.get_all(
        "Employee Checkin",
        filters=[["employee", "=", employee.name], ["time", ">=", day],
                 ["time", "<", end + timedelta(days=1)]],
        fields=["time", "log_type", "attendance"], order_by="time asc", limit_page_length=0,
    )
    existing_times = {row.time for row in existing}
    if any(timestamp in existing_times for timestamp, _kind in events):
        frappe.throw("تردد هم‌زمان در این تاریخ ثبت شده است.")
    if len(events) == 2 and any(events[0][0] < row.time < events[-1][0] for row in existing):
        frappe.throw("بین ورود و خروج پیشنهادی تردد دیگری ثبت شده است. ترددها را جداگانه بررسی کنید.")
    timeline = sorted([*((row.time, row.log_type, False) for row in existing),
                       *((timestamp, kind, True) for timestamp, kind in events)])
    for (before, previous, new_before), (after, following, new_after) in zip(timeline, timeline[1:], strict=False):
        if ((new_before or new_after) and before.date() == after.date()
                and previous == following and previous in ("IN", "OUT")):
            frappe.throw("دو تردد هم‌نوع پشت سر هم ثبت می‌شوند. ترتیب ترددهای روز را بررسی کنید.")

    # Native HRMS resolves the exact shift, including a shift crossing midnight.
    # Validate that shift's attendance date in addition to the selected calendar days.
    attendance_dates = {timestamp.date() for timestamp, _kind in events} | {day}
    docs = []
    for timestamp, kind in events:
        doc = frappe.get_doc({"doctype": "Employee Checkin", "employee": employee.name,
                              "time": timestamp, "log_type": kind, "device_id": DEVICE})
        doc.fetch_shift()
        if doc.get("shift_start"):
            attendance_dates.add(getdate(doc.shift_start))
        docs.append(doc)
    if frappe.db.exists("Attendance", {"employee": employee.name, "company": employee.company, "docstatus": 1,
                                       "attendance_date": ["in", sorted(attendance_dates)]}):
        frappe.throw("حضور این روز پردازش شده است. درخواست اصلاح تردد را از گردش کار ثبت کنید.")
    # A processing worker may have claimed a neighbouring log even though its
    # Attendance uses a different calendar date for the overnight shift.
    if any(row.attendance and row.time.date() in attendance_dates for row in existing):
        frappe.throw("تردد پردازش شده است. درخواست اصلاح تردد را از گردش کار ثبت کنید.")
    if frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking"):
        frappe.throw("این دفتر به مختصات واقعی دستگاه نیاز دارد. برای تردد گذشته درخواست اصلاح ثبت کنید.")

    for doc in docs:
        doc.insert()
        security_audit.record(
            AUDIT_ACTION, target_type="Employee Checkin", target=doc.name, company=employee.company,
            source=DEVICE, details={"reason": reason, "notes": notes.strip()}, strict=True,
        )
    frappe.get_doc({"doctype": "ASOUD Personnel Operation", "request_id": key, "employee": employee.name,
                    "action": AUDIT_ACTION, "fingerprint": digest}).insert(ignore_permissions=True)
    return {"saved": True, "replayed": False}


def shift_assignments(employee, first, last):
    if not frappe.db.exists("DocType", "Shift Assignment"):
        return []
    shift_meta = frappe.get_meta("Shift Assignment")
    fields = ["shift_type", "start_date", "end_date"]
    if shift_meta.has_field("shift_location"):
        fields.append("shift_location")
    rows = frappe.get_all("Shift Assignment", filters={
        "employee": employee.name, "company": employee.company, "docstatus": 1,
        "status": "Active", "start_date": ["<=", last],
    }, or_filters=[["end_date", ">=", first], ["end_date", "is", "not set"]],
        fields=fields, order_by="start_date desc", limit_page_length=0)
    return [{
        "shift": row.shift_type, "location": row.get("shift_location"),
        "from_date": str(row.start_date), "to_date": str(row.end_date) if row.end_date else None,
    } for row in rows]


def audit_for(employee, checkins):
    names = [row.name for row in checkins if row.device_id == DEVICE]
    if not names:
        return {}
    rows = frappe.get_all("ASOUD Security Audit", filters={
        "action": AUDIT_ACTION, "company": employee.company, "result": "success",
        "target_type": "Employee Checkin", "target": ["in", names],
    }, fields=["target", "actor", "details"], limit_page_length=0)
    if not can_create(employee):
        return {row.target: {} for row in rows}
    result = {}
    for row in rows:
        details = json.loads(row.details or "{}")
        result[row.target] = {
            "actor": row.actor, "reason": REASONS.get(details.get("reason")),
            "notes": details.get("notes"),
        }
    return result
