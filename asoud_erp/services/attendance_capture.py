"""Device evidence and review for native Employee Checkin."""

import json
import re
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from asoud_erp.services.person_identity import fingerprint
from asoud_erp.services.self_service import LOG_TYPES, active_employee, coordinates

RECEIPT = "ASOUD Checkin Review"
_review_write = ContextVar("asoud_private_checkin_receipt", default=None)
CLOCK_TOLERANCE = timedelta(minutes=5)
FIELDS = ["name", "request_id", "employee", "company", "log_type", "occurred_at", "received_at",
          "status", "review_flags", "checkin", "review_reason"]
DEVICE_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})")


def parse_device_time(value):
    if not isinstance(value, str) or not DEVICE_TIME.fullmatch(value):
        raise ValueError("زمان رخداد باید شامل منطقهٔ زمانی یا اختلاف آن با UTC باشد.")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("زمان رخداد دستگاه معتبر نیست.") from None


def utc_text(value):
    return value.isoformat(timespec="microseconds")


def review_flags(occurrence, receipt, site_day, joining, relieving):
    flags = []
    if occurrence > receipt + CLOCK_TOLERANCE:
        flags.append("future_device_time")
    if (joining and site_day < joining) or (relieving and site_day > relieving):
        flags.append("outside_employment")
    return flags


def _site_time(value):
    from frappe.utils import get_system_timezone

    return value.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _result(receipt, doc=None):
    import frappe

    if receipt.checkin and doc is None:
        doc = frappe.db.get_value("Employee Checkin", receipt.checkin, ["time", "shift", "attendance"], as_dict=True)
    return {"name": receipt.checkin, "review_id": receipt.name, "request_id": receipt.request_id,
            "employee": receipt.employee,
            "log_type": receipt.log_type, "status": receipt.status, "occurred_at": receipt.occurred_at,
            "received_at": receipt.received_at, "review_reason": receipt.review_reason,
            "review_flags": json.loads(receipt.review_flags or "[]"),
            "time": str(doc.time) if doc else None, "shift": (doc.shift or "") if doc else "",
            "attendance": (doc.attendance or "") if doc else ""}


def _insert_checkin(employee, log_type, timestamp, device_id, location=None):
    import frappe

    doc = frappe.new_doc("Employee Checkin")
    doc.update({"employee": employee, "log_type": log_type,
                "time": _site_time(timestamp), "device_id": device_id})
    if location:
        doc.latitude, doc.longitude = location
    doc.insert()
    return doc


def capture(log_type, latitude, longitude, device_id, request_id, occurred_at, offline_replay, company, employee_id):
    import frappe

    me = active_employee()
    if (company and company != me.company) or (employee_id and employee_id != me.name):
        frappe.throw("درخواست حضور متعلق به رابطهٔ استخدامی یا دفتر جاری نیست.", frappe.PermissionError)
    if log_type not in LOG_TYPES:
        frappe.throw("نوع ثبت حضور یا خروج معتبر نیست.")
    if offline_replay and not all((request_id, occurred_at, company, employee_id)):
        frappe.throw("زمان رخداد، دفتر و رابطهٔ استخدامی ثبت آفلاین مشخص نیست. ثبت نیازمند بررسی دستی است.")
    try:
        location = coordinates(latitude, longitude)
        observed = parse_device_time(occurred_at) if occurred_at is not None else None
    except (TypeError, ValueError) as error:
        frappe.throw(str(error), frappe.ValidationError)
    if request_id:
        try:
            request_id = str(UUID(request_id))
        except (TypeError, ValueError, AttributeError):
            frappe.throw("شناسهٔ یکتای ثبت حضور معتبر نیست.")
    device_id = (device_id or "mobile")[:140]
    received = datetime.now(timezone.utc)
    if not request_id:
        doc = _insert_checkin(me.name, log_type, received, device_id, location)
        return {"name": doc.name, "employee": doc.employee, "log_type": doc.log_type,
                "time": str(doc.time), "shift": doc.shift or "", "attendance": doc.attendance or "",
                "status": "accepted", "received_at": utc_text(received)}
    native = frappe.db.get_value("Employee", me.name,
                                 ["company", "status", "user_id", "date_of_joining", "relieving_date"],
                                 as_dict=True, for_update=True)
    if (not native or native.company != me.company or native.status != "Active"
            or native.user_id != frappe.session.user):
        frappe.throw("رابطهٔ استخدامی فعال برای این درخواست تغییر کرده است.", frappe.PermissionError)
    key = fingerprint([frappe.session.user, request_id])
    digest = fingerprint([me.company, me.name, log_type, observed and utc_text(observed), device_id, location])
    if frappe.db.get_value(RECEIPT, key, "name", for_update=True):
        original = frappe.get_doc(RECEIPT, key, for_update=True)
        if original.fingerprint != digest:
            frappe.throw("این شناسهٔ ثبت حضور قبلاً با اطلاعات دیگری استفاده شده است.")
        return _result(original)

    frappe.db.savepoint("asoud_capture_checkin")
    try:
        flags = review_flags(observed, received, _site_time(observed).date(),
                             native.date_of_joining, native.relieving_date) if offline_replay else []
        doc = None if offline_replay else _insert_checkin(me.name, log_type, received, device_id, location)
        receipt = frappe.get_doc({
            "doctype": RECEIPT, "request_key": key, "request_id": request_id,
            "fingerprint": digest, "employee": me.name,
            "company": me.company, "log_type": log_type, "occurred_at": observed and utc_text(observed),
            "received_at": utc_text(received), "device_id": device_id,
            "status": "pending_review" if offline_replay else "accepted",
            "review_flags": json.dumps(flags), "checkin": doc.name if doc else None,
            **({"has_location": 1, "latitude": location[0], "longitude": location[1]} if location else {}),
        })
        _write_receipt(receipt, create=True)
        return _result(receipt, doc)
    except Exception:
        frappe.db.rollback(save_point="asoud_capture_checkin")
        raise


def review_access(company):
    from asoud_erp.services import business_permissions
    from asoud_erp.services.request_access import require_company

    business_permissions.require(company, 'hr.checkin.review')
    require_company(company)
    from asoud_erp.services.hr_operations import require

    require(company, 'Employee Checkin', 'write')


def list_reviews(filters, start, length):
    import frappe

    rows = frappe.get_all(RECEIPT, filters=filters, fields=FIELDS,
                          order_by="creation desc, name desc", limit_start=start, limit_page_length=length)
    return [{**row, "review_id": row.name, "review_flags": json.loads(row.review_flags or "[]"),
             "time": str(_site_time(parse_device_time(row.occurred_at))) if row.occurred_at else None}
            for row in rows]


def annotate_checkins(employee, rows):
    import frappe

    if not rows or not frappe.db.table_exists(RECEIPT):
        return rows
    receipts = frappe.get_all(RECEIPT,
        filters={"employee": employee, "checkin": ["in", [row.name for row in rows]]},
        fields=["checkin", "request_id", "received_at", "status"], limit_page_length=0)
    by_name = {row.checkin: row for row in receipts}
    for row in rows:
        if receipt := by_name.get(row.name):
            row.update(request_id=receipt.request_id, received_at=receipt.received_at, status=receipt.status)
    return rows


def decide(company, review_id, decision, reason):
    import frappe

    review_access(company)
    if decision not in ("approve", "reject") or not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        frappe.throw("تصمیم معتبر و دلیل بازبینی (حداکثر ۵۰۰ نویسه) الزامی است.")
    if decision == "approve":
        from asoud_erp.services.hr_operations import require

        require(company, "Employee Checkin", "create")
    existing = frappe.db.get_value(RECEIPT, {"name": review_id, "company": company}, "employee")
    if not existing:
        frappe.throw("ثبت حضور در دفتر انتخاب‌شده قابل دسترسی نیست.", frappe.PermissionError)
    employee = frappe.get_doc("Employee", existing, for_update=True)
    employee.check_permission("read")
    receipt = frappe.get_doc(RECEIPT, review_id, for_update=True)
    if receipt.company != company or employee.company != company or receipt.employee != employee.name:
        frappe.throw("ثبت حضور به دفتر انتخاب‌شده تعلق ندارد.", frappe.PermissionError)
    if receipt.owner == frappe.session.user or employee.user_id == frappe.session.user:
        frappe.throw("بازبینی ثبت حضور خودتان مجاز نیست.", frappe.PermissionError)
    if receipt.status != "pending_review":
        frappe.throw("این ثبت قبلاً تعیین تکلیف شده است.")
    frappe.db.savepoint("asoud_review_checkin")
    try:
        doc = None
        if decision == "approve":
            observed = parse_device_time(receipt.occurred_at)
            received = parse_device_time(receipt.received_at)
            if review_flags(observed, received, _site_time(observed).date(),
                            employee.date_of_joining, employee.relieving_date) or observed > datetime.now(timezone.utc):
                frappe.throw("زمان ثبت برای تأیید معتبر نیست؛ ثبت را رد کنید تا بررسی و اصلاح شود.")
            location = None
            if receipt.has_location:
                location = (receipt.latitude, receipt.longitude)
            doc = _insert_checkin(employee.name, receipt.log_type, observed, receipt.device_id, location)
            receipt.checkin = doc.name
        receipt.update({"status": "approved" if doc else "rejected", "review_reason": reason.strip(),
                        "reviewed_by": frappe.session.user, "reviewed_at": utc_text(datetime.now(timezone.utc))})
        _write_receipt(receipt, create=False)
        return _result(receipt, doc)
    except Exception:
        frappe.db.rollback(save_point="asoud_review_checkin")
        raise


def receipt_write(doc):
    return _review_write.get() is doc


def _write_receipt(doc, *, create):
    # This record is internal evidence, not a document grant to the employee.
    token = _review_write.set(doc)
    try:
        if create:
            doc.insert(ignore_permissions=True)
        else:
            doc.save(ignore_permissions=True)
    finally:
        _review_write.reset(token)
