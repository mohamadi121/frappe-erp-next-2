"""Office-scoped view of the existing personal work records."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import frappe

from asoud_erp.services.request_access import require_company


def _optional(subject, load, errors, denied=None):
    try:
        return load()
    except Exception as error:
        if denied is not None and isinstance(error, (frappe.PermissionError, frappe.AuthenticationError)):
            denied.append(subject)
        errors.append(subject)
        frappe.logger("asoud.daily_work").warning("Could not read daily work section: %s", subject)
        return None


def _employee(company, user):
    from asoud_erp.services.form_execution.exit import live_employee_links

    rows = live_employee_links(user, company)
    return (rows[0], "linked") if len(rows) == 1 else (None, "ambiguous" if rows else "unlinked")


def _pending_requests(company, user, employee=None):
    from pypika.functions import Count

    from asoud_erp.services.request_status import group_keys

    request = frappe.qb.DocType("ASOUD Workflow Request")
    criterion = (request.company == company) & (request.owner == user) & request.status_key.isin(group_keys("pending"))
    if employee:
        criterion &= request.requester_employee == employee
    return (frappe.qb.from_(request).select(Count(request.name))
            .where(criterion).run()[0][0])


def _workspace_requests(company):
    from asoud_erp.api.v1.workflow_request import list_my_requests

    return list_my_requests(company=company, workspace=1, status_group="processing",
                            limit_page_length=1)["meta"]["total"]


def _daily_links(company, employee, admin, user):
    from asoud_erp.api.v1 import personnel
    from asoud_erp.api.v1.hr_self_service import _attendance_reader
    from asoud_erp.api.v1.personnel_file import _my_file_identity
    from asoud_erp.services.correspondence import office
    from asoud_erp.services.hr_operations import can
    from asoud_erp.services.system_admin import is_system_admin

    def permitted(check):
        messages = list(frappe.local.message_log or [])
        try:
            check()
            return True
        except frappe.PermissionError:
            return False
        finally:
            frappe.local.message_log = messages

    selected = frappe.defaults.get_user_default("company", user=user) == company
    return {
        "profile": bool(selected and (employee or admin) and permitted(lambda: personnel._person(_my_file_identity()[0]))),
        "attendance": bool(selected and employee and permitted(lambda: _attendance_reader("Employee Checkin"))),
        "attendance_create": bool(selected and employee and can(company, "Employee Checkin", "create")),
        "report": bool(selected and (employee or is_system_admin(user))
                       and can(company, "ASOUD Work Report")),
        "report_create": bool(selected and (employee or is_system_admin(user))
                              and can(company, "ASOUD Work Report", "create")),
        "report_write": bool(selected and (employee or is_system_admin(user))
                             and can(company, "ASOUD Work Report", "write")),
        "requests": True,  # Personal workspace enforces office and each source's ACL.
        "communications": permitted(lambda: office(company)),
    }


def _attendance_reviews(company, employee, now, site_zone):
    from asoud_erp.api.v1.hr_self_service import _attendance_reader
    from asoud_erp.services.attendance_capture import list_reviews

    if not employee:
        return []
    _attendance_reader("Employee Checkin")
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = list_reviews({"company": company, "employee": employee.name,
                         "occurred_at": ["between", [start.astimezone(timezone.utc).isoformat(timespec="microseconds"),
                            (start + timedelta(days=1, microseconds=-1)).astimezone(timezone.utc).isoformat(timespec="microseconds")]],
                         "status": ["in", ["pending_review", "approved", "rejected"]]}, 0, 50)
    return [row for row in rows if row["time"] and
            datetime.fromisoformat(row["time"]).replace(tzinfo=site_zone).astimezone(now.tzinfo).date() == now.date()]


def _photo(employee, profile):
    from asoud_erp.api.v1.personnel import native_photo, photo_record
    from asoud_erp.services.personnel_directory import employee_profile

    if employee:
        native = native_photo(employee.name)
        if native:
            return native
        profile, _ = employee_profile(frappe.get_doc("Employee", employee.name))
    return photo_record(profile, employee.name if employee else None) if profile else None


def _report(company, user, employee, today):
    from pypika import Order

    from asoud_erp.services.system_admin import is_system_admin

    if not employee and not is_system_admin(user):
        return "unavailable"
    from asoud_erp.services.hr_operations import require

    require(company, "ASOUD Work Report")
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
    from frappe.utils import get_datetime

    from asoud_erp.api.v1.forms import employee_schedule

    if not employee:
        return {"status": "unavailable"}
    from asoud_erp.api.v1.hr_self_service import _attendance_reader

    _attendance_reader("Employee Checkin")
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


def workflow_notification_instance(row, user, company=None):
    """Apply the same current office and document checks for reads and replay."""
    from asoud_erp.services.open_tasks import instance_office_clause
    from asoud_erp.services.request_access import workflow_read_allowed

    if row.for_user != user or row.document_type != "ASOUD Workflow Instance" or not row.document_name:
        return None
    params = {"instance": row.document_name}
    scope = instance_office_clause(user, params, company)
    if not frappe.db.sql_list(
        "SELECT name FROM `tabASOUD Workflow Instance` WHERE name=%(instance)s AND " + scope, params
    ):
        return None
    instance = frappe.get_doc("ASOUD Workflow Instance", row.document_name)
    decision = workflow_read_allowed(instance, user, "read")
    if decision is False or (decision is None and not frappe.has_permission(
            instance.doctype, "read", instance, user=user)):
        return None
    return instance


def _notification_instance_level(instance, user):
    from asoud_erp.services import request_access
    from asoud_erp.services.directive_access import can_read, directive_for
    from asoud_erp.services.request_access_policy import FULL, NONE

    directive = directive_for(instance)
    if directive:
        return FULL if can_read(directive, user) else NONE

    if instance.reference_doctype == "ASOUD Form Entry":
        from asoud_erp.services.workflow_submission_source import submission_level

        return submission_level(instance, user)
    if instance.reference_doctype == "ASOUD Workflow Request":
        return request_access.request_level(frappe.get_doc(instance.reference_doctype, instance.reference_name), user)
    if request_access.unlinked(instance):
        return request_access.instance_level(instance, user)
    return None


def notification_target(row, user, company=None):
    """Resolve an existing native log through the source document's current ACL."""
    from asoud_erp.services.communication_access import office, participant
    from asoud_erp.services.request_access import company_access, request_level
    from asoud_erp.services.request_access_policy import FULL, NONE

    if (row.for_user != user or user == "Guest" or not row.document_type or not row.document_name
            or not frappe.db.get_value("User", user, "enabled")):
        return None
    selected = office(user)
    company = company or selected
    if company and company != selected:
        return None
    if row.document_type == "Note":
        from asoud_erp.services.announcement_access import visible

        if not frappe.db.exists("Note", row.document_name):
            return None
        note = frappe.get_doc("Note", row.document_name)
        if not visible(note, user, company):
            return None
        return {"doctype": "Note", "name": note.name, "company": company or "", "full": True}
    if not company or not company_access(company, user):
        return None
    if row.document_type == "ASOUD Workflow Instance":
        instance = workflow_notification_instance(row, user, company)
        if not instance:
            return None
        return {"doctype": row.document_type, "name": instance.name, "company": company,
                "full": _notification_instance_level(instance, user) == FULL}
    try:
        target = frappe.get_doc(row.document_type, row.document_name)
    except frappe.DoesNotExistError:
        return None
    if target.doctype == "ASOUD Internal Communication":
        if target.company != company:
            return None
        if target.communication_type != "Directive":
            if not participant(target, user):
                return None
            return {"doctype": target.doctype, "name": target.name, "company": company, "full": False}
    elif target.doctype == "Event":
        if target.status == "Cancelled" or not frappe.db.exists("ASOUD Calendar Scope", {
                "event": target.name, "user": user, "company": company, "active": 1}):
            return None
    elif target.doctype == "ASOUD Workflow Task":
        proxy = frappe._dict(for_user=user, document_type="ASOUD Workflow Instance",
                             document_name=target.workflow_instance)
        instance = workflow_notification_instance(proxy, user, company)
        if not instance:
            return None
        from asoud_erp.services.request_access import workflow_read_allowed

        if workflow_read_allowed(target, user, "read") is not True:
            return None
        return {"doctype": target.doctype, "name": target.name, "company": company,
                "full": _notification_instance_level(instance, user) == FULL}
    elif target.get("company") != company:
        # Unscoped records need an explicit source adapter, not a guessed office.
        return None
    if target.doctype == "ASOUD Form Entry":
        instance_name = frappe.db.get_value("ASOUD Workflow Instance", {
            "reference_doctype": target.doctype, "reference_name": target.name}, "name", order_by="creation desc")
        if instance_name:
            proxy = frappe._dict(for_user=user, document_type="ASOUD Workflow Instance", document_name=instance_name)
            instance = workflow_notification_instance(proxy, user, company)
            if not instance:
                return None
            return {"doctype": target.doctype, "name": target.name, "company": company,
                    "full": _notification_instance_level(instance, user) == FULL,
                    "route_type": "ASOUD Workflow Instance", "route_name": instance.name}
    if target.doctype == "ASOUD Workflow Request":
        level = request_level(target, user)
        if level == NONE:
            return None
        return {"doctype": target.doctype, "name": target.name, "company": company, "full": level == FULL}
    if not frappe.has_permission(target.doctype, "read", target, user=user):
        return None
    resolved = {"doctype": target.doctype, "name": target.name, "company": company, "full": True}
    if target.doctype == "ASOUD Internal Communication":
        resolved["kind"] = target.communication_type
    elif target.doctype == "Event":
        resolved["calendar_id"] = frappe.db.get_value("ASOUD Calendar Scope", {
            "event": target.name, "user": user, "company": company, "active": 1}, "client_id")
        resolved["date"] = str(target.starts_on)
    return resolved



def notification_role_users(roles, company):
    from asoud_erp.services.request_access import company_access

    if not company or not roles:
        return []
    result, start = set(), 0
    while True:
        holders = frappe.get_all("Has Role", filters={"role": ["in", roles], "parenttype": "User"},
                                 pluck="parent", order_by="parent asc,name asc", limit_start=start, limit_page_length=200)
        if not holders:
            break
        enabled = frappe.get_all("User", filters={"name": ["in", list(set(holders))], "enabled": 1},
                                 pluck="name", limit_page_length=200)
        result.update(user for user in enabled if user != "Guest" and user not in result and company_access(company, user))
        if len(holders) < 200:
            break
        start += 200
    return sorted(result)


def insert_notification(values, *, explicit_channels=False):
    """Use native storage and commit hooks after checking the actual recipient."""
    doc = frappe.get_doc(values)
    message_count = len(frappe.local.message_log)
    try:
        from asoud_erp.services.directive_access import notification_creation_target

        target = notification_creation_target(doc, doc.for_user) or notification_target(doc, doc.for_user)
    except (frappe.DoesNotExistError, frappe.PermissionError):
        del frappe.local.message_log[message_count:]
        return None
    if not target:
        return None
    if not target["full"]:
        doc.subject = doc.title = "رویداد جدید"
        doc.email_content = doc.description = None
    doc._asoud_explicit_channels = explicit_channels
    return doc.insert(ignore_permissions=True)


def _notification_batch(rows, user, company):
    """Batch the existing SQL audience rules; workflow adapters retain their central policy."""
    from asoud_erp.services import announcement_access, communication_access

    result, groups = {}, {}
    for row in rows:
        if row.document_type in {"Note", "Event", "ASOUD Internal Communication"}:
            groups.setdefault(row.document_type, set()).add(row.document_name)
    if not groups:
        return result
    selected = communication_access.office(user)
    if not communication_access.active_user(user) or (company and selected != company):
        return {(row.document_type, row.document_name): None for row in rows}
    company = company or selected
    names = tuple(groups.get("Note", ()))
    if names:
        result.update({("Note", name): None for name in names})
        allowed = frappe.db.sql("SELECT name FROM `tabNote` WHERE name IN %s AND "
            + announcement_access.query(user, company), (names,), pluck=True)
        result.update({("Note", name): {"doctype": "Note", "name": name, "company": company or "", "full": True}
                       for name in allowed})
    names = tuple(groups.get("ASOUD Internal Communication", ()))
    if names:
        # Only ordinary correspondence uses this rule. Directives keep their own adapter.
        ordinary = frappe.db.sql("SELECT name FROM `tabASOUD Internal Communication` WHERE name IN %s "
            "AND COALESCE(communication_type,'')!='Directive'", (names,), pluck=True)
        result.update({("ASOUD Internal Communication", name): None for name in ordinary})
        if ordinary:
            allowed = frappe.db.sql("SELECT name FROM `tabASOUD Internal Communication` WHERE name IN %s AND "
                + communication_access.query(user), (tuple(ordinary),), pluck=True)
            result.update({("ASOUD Internal Communication", name): {
                "doctype": "ASOUD Internal Communication", "name": name, "company": company, "full": False}
                for name in allowed})
    names = tuple(groups.get("Event", ()))
    if names:
        result.update({("Event", name): None for name in names})
        if company:
            from asoud_erp.services.request_access import company_access

            if company_access(company, user):
                scopes = frappe.db.sql("SELECT event,MIN(client_id) AS client_id FROM `tabASOUD Calendar Scope` "
                    "WHERE event IN %s AND user=%s AND company=%s AND active=1 GROUP BY event LIMIT 200",
                    (names, user, company), as_dict=True)
                clients = {scope.event: scope.client_id for scope in scopes}
                if clients:
                    try:
                        events = frappe.get_list("Event", filters={"name": ["in", list(clients)], "status": ["!=", "Cancelled"]},
                            fields=["name", "starts_on"], user=user, limit_page_length=200)
                    except frappe.PermissionError:
                        events = []
                    result.update({("Event", event.name): {"doctype": "Event", "name": event.name,
                        "company": company, "full": True, "calendar_id": clients[event.name], "date": str(event.starts_on)}
                        for event in events})
    return result


def notifications(company, user, *, limit=3, unread_only=False, before=None, offset=0, until=None):
    from frappe.utils import get_datetime, strip_html

    params = {"user": user, "batch": 200}
    items, unread, skipped = [], 0, 0
    cursor = ""
    limit = max(0, min(200, int(limit)))
    offset = max(0, int(offset))
    while True:
        rows = frappe.db.sql(
            """SELECT n.name, n.subject, n.email_content, n.document_type, n.document_name,
                      n.for_user, n.`read`, n.creation
               FROM `tabNotification Log` n WHERE n.for_user=%(user)s """ + cursor
            + " ORDER BY n.creation DESC, n.name DESC LIMIT %(batch)s",
            params, as_dict=True,
        )
        access = _notification_batch(rows, user, company)
        for row in rows:
            key = (row.document_type, row.document_name)
            if key not in access:
                message_count = len(frappe.local.message_log)
                try:
                    access[key] = notification_target(row, user, company)
                except (frappe.DoesNotExistError, frappe.PermissionError):
                    del frappe.local.message_log[message_count:]
                    access[key] = None
            target = access[key]
            if not target:
                continue
            unread += not row.read
            after_cursor = before is None or (str(row.creation), row.name) < before
            if after_cursor and (until is None or get_datetime(row.creation) <= until) and (not unread_only or not row.read):
                if skipped < offset:
                    skipped += 1
                    continue
                if len(items) < limit:
                    full = target["full"]
                    items.append({
                        "id": row.name, "instance": row.document_name, "read": bool(row.read),
                        "creation": str(row.creation), "title": row.subject if full else "رویداد جدید",
                        "message": strip_html(row.email_content or "")[:240] if full else "",
                        "document_type": target["doctype"], "target": target,
                    })
        if len(rows) < params["batch"]:
            break
        params.update(creation=rows[-1].creation, name=rows[-1].name)
        cursor = " AND (n.creation < %(creation)s OR (n.creation = %(creation)s AND n.name < %(name)s))"
        if len(items) >= limit:
            cursor += " AND n.`read`=0"
    return {"items": items, "unread": unread}


def overview(company):
    from frappe.utils import get_system_timezone

    from asoud_erp.services.onboarding import own_admin_person
    from asoud_erp.services.organization_labels import organization_label

    require_company(company)
    if not frappe.db.exists("Company", company):
        frappe.throw("دفتر کاری معتبر نیست.", frappe.PermissionError)
    user = frappe.session.user
    from asoud_erp.services.communication_access import office

    if office(user) != company:
        frappe.throw("دفتر انتخاب‌شده تغییر کرده است؛ صفحه را دوباره بارگذاری کنید.", frappe.PermissionError)
    site_zone = ZoneInfo(get_system_timezone())
    company_zone = (frappe.db.get_value("Company", company, "time_zone")
                    if frappe.get_meta("Company").has_field("time_zone") else None)
    errors, denied = [], []

    def read(subject, load):
        return _optional(subject, load, errors, denied)

    try:
        office_zone = ZoneInfo(company_zone) if company_zone else site_zone
    except ZoneInfoNotFoundError:
        office_zone = site_zone
        errors.append("timezone")
    now = datetime.now(office_zone)
    employee, link = _employee(company, user)
    admin = own_admin_person(user)
    profile = employee.name if employee else admin.name if admin else None
    links = read("permissions", lambda: _daily_links(company, employee, admin, user)) or {}
    alerts = read("notifications", lambda: notifications(company, user))
    count = read("requests", lambda: _workspace_requests(company))
    photo = read("photo", lambda: _photo(employee, profile)) if profile or employee else None
    return {
        "company": company, "name": employee.employee_name if employee else admin.display_name if admin else
        frappe.db.get_value("User", user, "full_name") or "",
        "employee": employee.name if employee else "", "employment_link": link,
        "daily_links": links,
        "profile_id": profile, "photo_record": photo, "admin_identity": bool(admin),
        "designation": organization_label(employee.designation) if employee else "مدیر کل سیستم" if admin else "",
        "date": now.date().isoformat(), "timezone": office_zone.key, "updated_at": now.isoformat(),
        "attendance_today": read("attendance", lambda: _attendance(company, employee, now, site_zone)),
        "attendance_reviews": read("attendance_reviews",
            lambda: _attendance_reviews(company, employee, now, site_zone)),
        "work_report_today": read("report", lambda: _report(company, user, employee, now.date())),
        "pending_requests": count, "notifications": alerts, "section_errors": errors,
        "section_denied": denied,
        "day_start": now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat(),
        "day_end": (now.replace(hour=0, minute=0, second=0, microsecond=0)
                    + timedelta(days=1)).astimezone(timezone.utc).isoformat(),
    }


def mark_notifications_read(company, cutoff=None, cursor=None):
    from frappe.utils import get_datetime, now_datetime

    from asoud_erp.services.communication_access import office

    user = frappe.session.user
    company = company or office(user)
    require_company(company)
    now = now_datetime()
    try:
        boundary = get_datetime(cutoff) if cutoff else now
        if boundary > now:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        frappe.throw("زمان مرجع اعلان معتبر نیست.")
    frappe.db.sql("SELECT name FROM `tabUser` WHERE name=%s FOR UPDATE", user)
    before = None
    if cursor:
        if not isinstance(cursor, str) or not frappe.db.exists("Notification Log", cursor):
            frappe.throw("نشانگر اعلان معتبر نیست.", frappe.PermissionError)
        anchor = frappe.get_doc("Notification Log", cursor)
        if not notification_target(anchor, user, company):
            frappe.throw("اعلان در دسترس نیست.", frappe.PermissionError)
        before = (str(anchor.creation), anchor.name)
    rows = notifications(company, user, limit=200, unread_only=True, before=before, until=boundary)["items"]
    names = [row["id"] for row in rows]
    if names:
        frappe.db.sql("UPDATE `tabNotification Log` SET `read`=1 WHERE for_user=%s AND name IN %s",
                      (user, tuple(names)))
    return {"marked": len(names), "cutoff": str(boundary),
            "next_cursor": names[-1] if len(names) == 200 else None}
