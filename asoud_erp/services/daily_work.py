"""Office-scoped view of the existing personal work records."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe
from frappe.utils import get_datetime, get_system_timezone, strip_html
from pypika import Order
from pypika.functions import Count

from asoud_erp.services.request_access import require_company
from asoud_erp.services.request_status import group_keys


def _optional(subject, load, errors):
    try:
        return load()
    except Exception:
        errors.append(subject)
        frappe.logger("asoud.daily_work").warning("Could not read daily work section: %s", subject)
        return None


def _employee(company, user):
    rows = frappe.get_all("Employee", filters={"company": company, "user_id": user, "status": "Active"},
                          fields=["name", "employee_name", "designation", "department"], limit_page_length=2)
    return (rows[0], "linked") if len(rows) == 1 else (None, "ambiguous" if rows else "unlinked")


def _pending_requests(company, user, employee=None):
    request = frappe.qb.DocType("ASOUD Workflow Request")
    criterion = (request.company == company) & (request.owner == user) & request.status_key.isin(group_keys("pending"))
    if employee:
        criterion &= request.requester_employee == employee
    return (frappe.qb.from_(request).select(Count(request.name))
            .where(criterion).run()[0][0])


def _report(company, user, employee, today):
    from asoud_erp.services.system_admin import is_system_admin

    if not employee and not is_system_admin(user):
        return "unavailable"
    report = frappe.qb.DocType("ASOUD Work Report")
    owner = report.reporter == user
    if employee:
        owner |= (report.reporter.isnull() | (report.reporter == "")) & (report.employee == employee.name)
    rows = (frappe.qb.from_(report).select(report.status)
            .where((report.company == company) & (report.report_date == today) & owner)
            .orderby(report.modified, report.name, order=Order.desc).limit(1).run())
    return rows[0][0] if rows else "none"


def _window(day, schedule):
    if not schedule.get("start_time") or not schedule.get("end_time"):
        return None
    start = datetime.combine(day, time.fromisoformat(schedule["start_time"]))
    end = datetime.combine(day, time.fromisoformat(schedule["end_time"]))
    return start, end + timedelta(days=1) if end < start else end


def _attendance(company, employee, current_time, site_zone):
    from asoud_erp.api.v1.forms import employee_schedule

    if not employee:
        return {"status": "unavailable"}
    now = current_time.replace(tzinfo=None)
    today = now.date()
    yesterday = today - timedelta(days=1)
    previous, current = employee_schedule(company, yesterday.isoformat(), today.isoformat())["data"]
    previous_window = _window(yesterday, previous)
    if previous_window and previous_window[0] <= now <= previous_window[1]:
        day, schedule, window = yesterday, previous, previous_window
    else:
        day, schedule, window = today, current, _window(today, current)
    if frappe.db.exists("DocType", "Leave Application") and frappe.db.exists("Leave Application", {
        "employee": employee.name, "company": company, "docstatus": 1, "status": "Approved",
        "from_date": ["<=", day], "to_date": [">=", day], "half_day": 0,
    }):
        return {"status": "leave"}
    if _approved_travel(company, employee.name, day):
        return {"status": "mission"}
    if schedule["source"] == "holiday":
        return {"status": "holiday"}
    if not window:
        return {"status": "unknown"}
    # Prefer native shift attribution (including grace periods and night shifts).
    def as_site(value):
        return value.replace(tzinfo=current_time.tzinfo).astimezone(site_zone).replace(tzinfo=None)

    def as_office(value):
        return get_datetime(value).replace(tzinfo=site_zone).astimezone(current_time.tzinfo).isoformat()

    checkin_filters = {"employee": employee.name, "time": ["<=", as_site(now)]}
    filters = frappe.get_all("Employee Checkin",
        filters={**checkin_filters, "shift_start": as_site(window[0])},
        fields=["time", "log_type"], order_by="time desc, name desc", limit_page_length=100)
    if not filters and window[0] <= now:
        filters = frappe.get_all("Employee Checkin", filters={
            "employee": employee.name, "time": ["between", [as_site(window[0]), as_site(min(now, window[1]))]],
        }, fields=["time", "log_type"], order_by="time desc, name desc", limit_page_length=100)
    entry = next((row.time for row in filters if row.log_type == "IN"), None)
    exit_time = next((row.time for row in filters if row.log_type == "OUT"), None)
    if filters and filters[0].log_type in {"OUT", "IN"}:
        return {"status": "checked_out" if filters[0].log_type == "OUT" else "checked_in",
                "in": as_office(entry) if entry else None, "out": as_office(exit_time) if exit_time else None}
    if frappe.db.exists("Attendance", {"employee": employee.name, "company": company,
                                       "docstatus": 1, "attendance_date": day, "status": "Absent"}):
        return {"status": "absent"}
    return {"status": "no_checkin"}


def _approved_travel(company, employee, day):
    if not frappe.db.exists("DocType", "Travel Request"):
        return False
    field = frappe.get_meta("Travel Request").get_field("itinerary")
    if not field or not field.options:
        return False
    trip = frappe.qb.DocType("Travel Request")
    leg = frappe.qb.DocType(field.options)
    return bool(frappe.qb.from_(trip).join(leg).on(
        (leg.parent == trip.name) & (leg.parenttype == "Travel Request") & (leg.parentfield == "itinerary")
    ).select(trip.name).where(
        (trip.company == company) & (trip.employee == employee) & (trip.docstatus == 1)
        & (leg.departure_date <= day)
        & ((leg.arrival_date >= day) | (leg.arrival_date.isnull() & (leg.departure_date == day)))
    ).limit(1).run())


def notifications(company, user, *, limit=3, unread_only=False):
    from asoud_erp.api.v1.workflow_runtime import _assert_instance_access
    from asoud_erp.services.request_access import request_level
    from asoud_erp.services.request_access_policy import FULL

    logs = frappe.qb.DocType("Notification Log")
    req = frappe.qb.DocType("ASOUD Workflow Request")
    instance_table = frappe.qb.DocType("ASOUD Workflow Instance")
    entry = frappe.qb.DocType("ASOUD Form Entry")
    rows = (frappe.qb.from_(logs).join(instance_table).on(logs.document_name == instance_table.name)
            .left_join(req).on(logs.document_name == req.workflow_instance)
            .left_join(entry).on((instance_table.reference_doctype == "ASOUD Form Entry")
                                 & (instance_table.reference_name == entry.name))
            .select(logs.name, logs.subject, logs.email_content, logs.document_name,
                    logs.read, logs.creation, req.name.as_("request_name"), entry.owner.as_("entry_owner"))
            .where((logs.for_user == user) & (logs.document_type == "ASOUD Workflow Instance")
                   & ((req.company == company) | (req.name.isnull() & (entry.company == company))))
            .orderby(logs.creation, logs.name, order=Order.desc).limit(401).run(as_dict=True))
    items, unread, seen, accessible, full_access = [], 0, set(), {}, {}
    for row in rows[:400]:
        if row.name in seen:
            continue
        seen.add(row.name)
        if row.document_name not in accessible:
            instance = frappe.get_doc("ASOUD Workflow Instance", row.document_name)
            try:
                _assert_instance_access(instance)
            except frappe.PermissionError:
                accessible[row.document_name] = False
            else:
                accessible[row.document_name] = True
        if not accessible[row.document_name]:
            continue
        unread += not row.read
        if len(items) < limit and (not unread_only or not row.read):
            if row.request_name and row.request_name not in full_access:
                full_access[row.request_name] = (
                    request_level(frappe.get_doc("ASOUD Workflow Request", row.request_name), user) == FULL)
            full = full_access[row.request_name] if row.request_name else row.entry_owner == user
            items.append({"id": row.name, "instance": row.document_name, "read": bool(row.read),
                          "creation": str(row.creation), "title": row.subject if full else "رویداد گردش‌کار",
                          "message": strip_html(row.email_content or "")[:240] if full else ""})
    return {"items": items, "unread": unread if len(rows) <= 400 else None}


def overview(company):
    from asoud_erp.api.v1.personnel import native_photo, photo_record
    from asoud_erp.services.onboarding import own_admin_person
    from asoud_erp.services.system_admin import is_system_admin

    require_company(company)
    if not frappe.db.exists("Company", company):
        frappe.throw("دفتر کاری معتبر نیست.", frappe.PermissionError)
    user = frappe.session.user
    site_zone = ZoneInfo(get_system_timezone())
    company_zone = (frappe.db.get_value("Company", company, "time_zone")
                    if frappe.get_meta("Company").has_field("time_zone") else None)
    errors = []
    try:
        office_zone = ZoneInfo(company_zone) if company_zone else site_zone
    except ZoneInfoNotFoundError:
        office_zone = site_zone
        errors.append("timezone")
    now = datetime.now(office_zone)
    employee, link = _employee(company, user)
    admin = own_admin_person(user)
    legacy_route_safe = bool(employee and frappe.db.count(
        "Employee", {"user_id": user, "status": "Active"}
    ) == 1)
    admin_route_safe = bool(admin and not frappe.db.exists(
        "Employee", {"user_id": user, "status": "Active"}
    ))
    profile = (frappe.db.get_value("ASOUD Party Profile", {"employee": employee.name, "company": company}, "name")
               if employee else admin.name if admin else None)
    alerts = _optional("notifications", lambda: notifications(company, user), errors)
    count = _optional("requests", lambda: _pending_requests(company, user), errors)
    photo = _optional("photo", lambda: (
        photo_record(profile, employee.name if employee else None) if profile else native_photo(employee.name)
    ), errors) if profile or employee else None
    return {
        "company": company, "name": employee.employee_name if employee else admin.display_name if admin else
        frappe.db.get_value("User", user, "full_name") or "",
        "employee": employee.name if employee else "", "employment_link": link,
        "daily_links": {"profile": (bool(profile) and legacy_route_safe) or admin_route_safe,
                        "attendance": legacy_route_safe,
                        "report": legacy_route_safe or (admin_route_safe and is_system_admin(user)
                            and frappe.defaults.get_user_default("company", user=user) == company)},
        "profile_id": profile, "photo_record": photo, "admin_identity": bool(admin),
        "designation": employee.designation if employee else "مدیر کل سیستم" if admin else "",
        "date": now.date().isoformat(), "timezone": office_zone.key, "updated_at": now.isoformat(),
        "attendance_today": _optional("attendance", lambda: _attendance(company, employee, now, site_zone), errors),
        "work_report_today": _optional("report", lambda: _report(company, user, employee, now.date()), errors),
        "pending_requests": count, "notifications": alerts, "section_errors": errors,
    }
