from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from asoud_erp.api.v1.responses import success
from asoud_erp.services import business_permissions as business
from asoud_erp.services.hr_contract import normalize_communication_payload, normalize_report_payload
from asoud_erp.services.request_access import company_access, require_company


def _payload(value):
    return json.loads(value) if isinstance(value, str) else dict(value or {})


def _employee_for_user(user: str | None = None):
    from asoud_erp.services.form_execution.exit import live_employee_links

    user = user or frappe.session.user
    company = frappe.defaults.get_defaults_for(user).get('company')
    rows = live_employee_links(user, company if isinstance(company, str) and company else None)
    if len(rows) != 1:
        frappe.throw(_("No active Employee is linked to this user"))
    require_company(rows[0].company)
    employee = frappe.get_doc("Employee", rows[0].name)
    employee.check_permission("read")
    return employee


def _employee_row(doc) -> dict:
    party_profile = frappe.db.get_value(
        "ASOUD Party Profile", {"employee": doc.name}, "name"
    )
    return {
        "id": doc.name, "party_profile": party_profile or "", "name": doc.employee_name, "company": doc.company,
        "department": doc.department or "", "designation": doc.designation or "",
        "reports_to": doc.reports_to or "", "user_id": doc.user_id or "",
        "status": doc.status, "date_of_joining": str(doc.date_of_joining or ""),
        "image": doc.image or "", "cell_number": doc.cell_number or "",
        "personal_email": doc.personal_email or "",
    }


def _unread_dashboard(user, company=None):
    from asoud_erp.services import open_tasks
    from asoud_erp.services.communication_access import office, query
    from asoud_erp.services.directive_access import communication_query
    from asoud_erp.services.request_access import company_access

    selected = office(user, confidential=True)
    correspondence_company = selected or office(user)
    company = company or correspondence_company
    pending = open_tasks.count(user, company=company) if company and company_access(company, user) else 0
    received = 0
    if (company and company == correspondence_company and frappe.db.exists("Company", company)
            and company_access(company, user)):
        # Preserve ordinary correspondence's existing single-office fallback only.
        where = communication_query(user) if selected else query(user)
        received = frappe.db.sql(
            "SELECT COUNT(*) FROM `tabASOUD Internal Communication` WHERE company=%s AND (" + where
            + ") AND EXISTS (SELECT 1 FROM `tabASOUD Communication Recipient` r "
            "WHERE r.parent=`tabASOUD Internal Communication`.name AND r.parenttype='ASOUD Internal Communication' "
            "AND r.parentfield='recipients' AND r.user=%s AND r.read_at IS NULL)", (company, user))[0][0]
    return _notifications(user, count=True, company=company), pending, received


def _dashboard_context(company):
    """Resolve the same office-scoped entry policy for the HR hub and its navigation."""
    from asoud_erp.api.v1.personnel import _manager
    from asoud_erp.services.form_execution.exit import live_employee_links
    from asoud_erp.services.office_permission_scope import hr_subject_access, managed, native_roles

    user = frappe.session.user
    selected_company = company or frappe.defaults.get_user_default('company')
    rows = live_employee_links(user, selected_company)
    if not selected_company and len(rows) == 1:
        selected_company = rows[0].company
    if not selected_company:
        frappe.throw('برای مشاهدهٔ منابع انسانی، دفتر معتبر را انتخاب کنید.')
    require_company(selected_company)
    roles = set(native_roles(user, selected_company) if managed(user) and user != 'Administrator'
                else frappe.get_roles(user))
    can_manage = _manager(selected_company, 'read')
    access = {
        'personnel': can_manage or len(rows) == 1,
        'organization': business.allowed(selected_company, 'organization.read')
            and frappe.has_permission('Company', 'read', doc=selected_company),
        'attendance': can_manage and all(hr_subject_access(selected_company, None, dt)
            and frappe.has_permission(dt, 'read') for dt in ('Employee', 'Attendance', 'Employee Checkin')),
        'references': _manager(selected_company, 'write'),
        'leave_requests': bool(roles.intersection({'System Manager', 'HR Manager', 'HR User'})),
    }
    from asoud_erp.api.v1.salary_change_orders import office_salary_permission_keys
    from asoud_erp.services.system_admin import is_system_admin

    actions = business.navigation(selected_company)
    access['business.scope_checked'] = True
    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        access['site.admin'] = True
    if managed(user):
        access['business.assigned'] = True
    access.update(dict.fromkeys(actions, True))
    access.update(dict.fromkeys(office_salary_permission_keys(selected_company), True))
    from asoud_erp.services.hr_operations import access as operations_access

    access.update(operations_access(selected_company))
    from asoud_erp.services.hr_operations import can as native_can

    represented = bool(getattr(frappe.local, "asoud_personnel_representation", None))
    access["hr.work_calendar"] = not represented and native_can(selected_company, "Holiday List")
    access["hr.management_reports"] = not represented and can_manage and native_can(selected_company, "Employee")
    manager_access = can_manage or access['organization'] or any(
        key.startswith(('hr.', 'salary.', 'correspondence.')) for key in actions) or any(access.get(key) for key in (
        'hr.shifts', 'hr.leave_balances', 'hr.checkin_reviews', 'hr.report_reviews', 'hr.work_calendar'))
    employee = frappe.get_doc('Employee', rows[0].name) if len(rows) == 1 else None
    if employee:
        employee.check_permission('read')
    allowed = employee is not None or manager_access
    return selected_company, rows, roles, access, manager_access, employee, allowed


@frappe.whitelist(methods=["GET", "POST"])
def get_navigation_access(company: str):
    if not isinstance(company, str) or not company.strip():
        frappe.throw('برای مشاهدهٔ منابع انسانی، دفتر معتبر را انتخاب کنید.')
    selected_company, *_, allowed = _dashboard_context(company)
    return success({'company': selected_company, 'allowed': allowed})


@frappe.whitelist()
def get_dashboard(company: str | None = None):
    selected_company, rows, roles, access, manager_access, employee, allowed = _dashboard_context(company)
    if not allowed:
        frappe.throw('رابطهٔ استخدامی فعال و یکتایی در این دفتر یافت نشد؛ انتخاب دفتر یا پرونده را بررسی کنید.')
    user = frappe.session.user
    today_report = frappe.db.get_value('ASOUD Work Report', {'company': selected_company, 'employee': employee.name,
        'report_date': nowdate()}, ['name', 'status'], as_dict=True) if employee else None
    unread, pending, received = _unread_dashboard(user, selected_company)
    return success({'employee': _employee_row(employee) if employee else None, 'company': selected_company,
        'manager_access': manager_access, 'access': access, 'office_roles': sorted(roles),
        'employment_state': 'linked' if employee else 'ambiguous' if rows else 'unlinked',
        'today_report': today_report, 'pending_tasks': pending,
        'unread_notifications': unread, 'unread_communications': received})


@frappe.whitelist()
def get_my_profile():
    return success(_employee_row(_employee_for_user()))


@frappe.whitelist()
def list_team(query: str | None = None):
    employee, company = _report_actor()
    roles = set(frappe.get_roles(frappe.session.user))
    filters = {"company": company, "status": "Active"}
    if not roles.intersection({"System Manager", "HR Manager", "HR User"}):
        filters["reports_to"] = employee.name
    if employee and not frappe.has_permission("Employee", ptype="read", doc=employee.name):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    rows = frappe.get_all("Employee", filters=filters, fields=["name"], limit_page_length=100)
    values = [_employee_row(frappe.get_doc("Employee", row.name)) for row in rows]
    if query:
        needle = query.strip().lower()
        values = [row for row in values if needle in row["name"].lower() or needle in row["department"].lower()]
    return success(values)


@frappe.whitelist()
def organization_tree(company: str):
    require_company(company)
    frappe.has_permission("Department", ptype="read", throw=True)
    return success(frappe.get_all("Department", filters={"company": company, "disabled": 0}, fields=["name", "department_name", "parent_department", "is_group"], order_by="lft asc", limit_page_length=500))


def _report_actor(company_hint: str | None = None):
    """(employee or None, company) of the session user.

    A system administrator needs no personnel file to report: the report is then keyed by the
    login account (``reporter``) in an office the administrator can access. Everybody else must
    have an active Employee, exactly as before."""
    from asoud_erp.services.form_execution.exit import live_employee_links
    from asoud_erp.services.system_admin import is_system_admin

    company = company_hint or frappe.defaults.get_user_default("company")
    user = frappe.session.user
    if company_hint:
        require_company(company_hint)
    rows = live_employee_links(user, company)
    if len(rows) > 1:
        frappe.throw("پروندهٔ فعال گزارش کار یکتا نیست؛ دفتر و انتساب پرسنل را بررسی کنید.")
    if rows:
        employee = frappe.get_doc("Employee", rows[0].name)
        return employee, employee.company
    if not is_system_admin():
        frappe.throw(_("No active Employee is linked to this user"))
    if not company:
        company = frappe.db.get_value("ASOUD Company Setup", {"office_saved": 1}, "company",
                                      order_by="creation asc")
    if not company:
        frappe.throw(_("Create the first office before sending work reports"))
    require_company(company)
    return None, company


def _report_owner_is_me(doc, user: str) -> bool:
    if doc.get("reporter"):
        return doc.reporter == user
    return bool(doc.employee) and frappe.db.get_value("Employee", doc.employee, "user_id") == user


def _report_superior(employee, company):
    if not employee or employee.company != company or employee.status != "Active" or not employee.reports_to:
        return None
    superior = frappe.db.get_value("Employee", {"name": employee.reports_to, "company": company, "status": "Active"},
                                   ["name", "employee_name", "user_id"], as_dict=True)
    if (superior and superior.name != employee.name and superior.user_id and superior.user_id != employee.user_id
            and frappe.db.get_value("User", superior.user_id, "enabled") and company_access(company, superior.user_id)):
        return superior
    return None


def _review_route(employee, company) -> dict:
    superior = _report_superior(employee, company)
    if superior:
        return {"route": "direct_manager", "superior": superior.name, "superior_name": superior.employee_name}
    return {"route": "managers_pool", "superior": None, "superior_name": None,
            "note": "مدیر مستقیم معتبر در این دفتر مشخص نیست؛ گزارش از مسیر مدیر کل سیستم یا مدیر منابع انسانی قابل بررسی است."}


@frappe.whitelist()
def list_reports(status: str | None = None, limit_start: int = 0, limit_page_length: int = 30,
                 company: str | None = None):
    from asoud_erp.services.transaction_lines import paging

    employee, company = _report_actor(company)
    require_company(company)
    start, length = paging(limit_start, limit_page_length, maximum=100)
    # Match _report_owner_is_me: the explicit reporter owns the report;
    # only older rows without a reporter fall back to the Employee link.
    return success(frappe.db.sql("""
        select name, report_date, status, total_minutes, manager_comment, modified
        from `tabASOUD Work Report`
        where company = %(company)s
          and (%(status)s is null or status = %(status)s)
          and (reporter = %(user)s or
               (coalesce(reporter, '') = '' and employee = %(employee)s))
        order by report_date desc, name desc
        limit %(length)s offset %(start)s
        """, {"company": company, "status": status or None, "user": frappe.session.user,
              "employee": employee.name if employee else None,
              "length": length, "start": start}, as_dict=True))


@frappe.whitelist(methods=["POST"])
def save_report(payload):
    data = normalize_report_payload(_payload(payload))
    employee, company = _report_actor(data.get("company"))
    require_company(company)
    name = data.get("name")
    doc = frappe.get_doc("ASOUD Work Report", name) if name else frappe.new_doc("ASOUD Work Report")
    if name and (doc.company != company or not _report_owner_is_me(doc, frappe.session.user)):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    if name:
        doc = frappe.get_doc("ASOUD Work Report", name, for_update=True)
        if doc.company != company or not _report_owner_is_me(doc, frappe.session.user):
            frappe.throw(_("Not permitted"), frappe.PermissionError)
    if name and doc.status in ("Under Review", "Approved", "Archived"):
        frappe.throw(_("A reviewed report cannot be edited"), frappe.PermissionError)
    doc.company, doc.reporter = company, frappe.session.user
    doc.employee = employee.name if employee else None
    doc.report_date = getdate(data.get("report_date") or nowdate())
    doc.status = data.get("status") or "Draft"
    doc.set("activities", [])
    total = 0
    for row in data["activities"]:
        total += row["duration_minutes"]
        doc.append("activities", row)
    doc.total_minutes = total
    doc.save()
    return success({"name": doc.name, "status": doc.status, "report_date": str(doc.report_date),
                    "total_minutes": total, "review": _review_route(employee, company)})


@frappe.whitelist(methods=["POST"])
def review_report(report: str, action: str, comment: str | None = None, company: str | None = None):
    from asoud_erp.services.hr_operations import can_review_report

    if not frappe.db.exists("ASOUD Work Report", report):
        frappe.throw("گزارش قابل دسترسی نیست.", frappe.PermissionError)
    doc = frappe.get_doc("ASOUD Work Report", report)
    require_company(doc.company)
    if (company and company != doc.company) or not can_review_report(doc):
        frappe.throw("مجوز رسیدگی به این گزارش وجود ندارد.", frappe.PermissionError)
    states = {"approve": "Approved", "return": "Returned", "review": "Under Review"}
    if action not in states:
        frappe.throw("تصمیم معتبر نیست.")
    if action == "return" and not str(comment or "").strip():
        frappe.throw("دلیل بازگشت گزارش الزامی است.")
    scoped_company = doc.company
    if doc.employee:
        frappe.get_doc("Employee", doc.employee, for_update=True)
    doc = frappe.get_doc("ASOUD Work Report", report, for_update=True)
    if doc.company != scoped_company or not can_review_report(doc):
        frappe.throw("مجوز رسیدگی به این گزارش وجود ندارد.", frappe.PermissionError)
    if doc.status not in ("Submitted", "Under Review"):
        frappe.throw(_("فقط گزارش ارسال‌شده یا در حال بررسی قابل رسیدگی است."))
    doc.status = states[action]
    doc.manager_comment = str(comment or "").strip()
    previous = getattr(frappe.flags, "asoud_review_work_report", None)
    try:
        frappe.flags.asoud_review_work_report = doc.name
        doc.save()
    finally:
        frappe.flags.asoud_review_work_report = previous
    return success({"name": doc.name, "status": doc.status, "manager_comment": doc.manager_comment})


@frappe.whitelist()
def list_communications(box: str = "inbox", limit_start: int = 0, limit_page_length: int = 30):
    from asoud_erp.services.directive_access import communication_query

    user = frappe.session.user
    if box == "sent":
        mailbox = "m.sender=%(actor)s"
    else:
        mailbox = ("EXISTS (SELECT 1 FROM `tabASOUD Communication Recipient` r WHERE r.parent=m.name "
                   "AND r.parenttype='ASOUD Internal Communication' AND r.parentfield='recipients' AND r.user=%(actor)s)")
    where = communication_query(user).replace("`tabASOUD Internal Communication`.", "m.")
    if frappe.db.has_column('ASOUD Internal Communication', 'letter_direction'):
        where = f"({where}) AND COALESCE(m.letter_direction,'')=''"
    return success(frappe.db.sql(
        "SELECT m.name,m.subject,m.sender,m.communication_type,m.priority,m.confidential,m.due_date,m.status,m.modified "
        "FROM `tabASOUD Internal Communication` m WHERE " + mailbox + " AND " + where
        + " ORDER BY m.modified DESC,m.name DESC LIMIT %(offset)s,%(size)s",
        {'actor': user, 'offset': max(0, int(limit_start)), 'size': max(1, min(int(limit_page_length), 100))},
        as_dict=True))


@frappe.whitelist(methods=["POST"])
def create_communication(payload):
    data = normalize_communication_payload(_payload(payload))
    _employee, company = _report_actor(_payload(payload).get("company"))
    doc = frappe.new_doc("ASOUD Internal Communication")
    doc.company, doc.sender = company, frappe.session.user
    for field in ("communication_type", "subject", "content", "priority", "confidential", "due_date"):
        if field in data:
            setattr(doc, field, data[field])
    doc.status = "Sent"
    for user in data["recipients"]:
        doc.append(
            "recipients",
            {"user": user, "recipient_type": "To"}
        )
    doc.insert()
    return success({"name": doc.name, "status": doc.status})


@frappe.whitelist()
def list_notifications(limit_start: int = 0, limit_page_length: int = 30, company: str | None = None):
    if frappe.session.user == "Guest":
        frappe.throw("برای مشاهده اعلان‌ها وارد حساب شوید.", frappe.PermissionError)
    return success(_notifications(frappe.session.user, offset=limit_start, size=limit_page_length, company=company))


def _notifications(user, *, count=False, offset=0, size=30, company=None):
    from asoud_erp.services.daily_work import notifications

    result = notifications(company, user, limit=0 if count else min(100, max(1, int(size))), offset=offset)
    if count:
        return result["unread"]
    rows = []
    for row in result["items"]:
        ordinary = row["document_type"] == "ASOUD Internal Communication" and not row["target"]["full"]
        rows.append(frappe._dict(
            name=row["id"], read=int(row["read"]), creation=row["creation"],
            subject="یک مکاتبه برای شما در دسترس است." if ordinary else row["title"],
            email_content=None if ordinary else row["message"],
            document_type=None if ordinary else row["document_type"],
            document_name=None if ordinary else row["instance"],
            target=row["target"],
        ))
    return rows
