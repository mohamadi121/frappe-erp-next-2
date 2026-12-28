from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from asoud_erp.api.v1.responses import success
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
    from asoud_erp.services.communication_access import office, query
    from asoud_erp.services.directive_access import communication_query
    from asoud_erp.services.request_access import company_access
    from asoud_erp.services.workflow_secretariat_members import guarded_instance_clause

    pending = frappe.db.sql(
        "SELECT COUNT(*) FROM `tabASOUD Workflow Task` WHERE assigned_to=%s AND status='Open' "
        "AND (workflow_instance IS NULL OR workflow_instance NOT IN "
        "(SELECT name FROM `tabASOUD Workflow Instance` WHERE NOT ("
        + guarded_instance_clause() + "))) "
        "AND (%s IS NULL OR workflow_instance IN (SELECT i.name FROM `tabASOUD Workflow Instance` i "
        "JOIN `tabASOUD Workflow Definition` d ON d.name=i.workflow_definition WHERE d.company=%s))",
        (user, company, company))[0][0]
    selected = office(user, confidential=True)
    correspondence_company = selected or office(user)
    company = company or correspondence_company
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
    return _notifications(user, count=True), pending, received


@frappe.whitelist()
def get_dashboard(company: str | None = None):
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
        'organization': bool(roles.intersection({'System Manager', 'HR Manager', 'HR User'}))
            and frappe.has_permission('Company', 'read', doc=selected_company),
        'attendance': can_manage and all(hr_subject_access(selected_company, None, dt)
            and frappe.has_permission(dt, 'read') for dt in ('Employee', 'Attendance', 'Employee Checkin')),
        'references': _manager(selected_company, 'write'),
        'leave_requests': bool(roles.intersection({'System Manager', 'HR Manager', 'HR User'})),
    }
    from asoud_erp.api.v1.salary_change_orders import office_salary_permission_keys

    access.update(dict.fromkeys(office_salary_permission_keys(selected_company), True))
    manager_access = can_manage or access['organization']
    if len(rows) != 1 and not manager_access:
        frappe.throw('رابطهٔ استخدامی فعال و یکتایی در این دفتر یافت نشد؛ انتخاب دفتر یا پرونده را بررسی کنید.')
    employee = frappe.get_doc('Employee', rows[0].name) if len(rows) == 1 else None
    if employee:
        employee.check_permission('read')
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
def list_reports(status: str | None = None, limit_start: int = 0, limit_page_length: int = 30):
    employee, company = _report_actor()
    require_company(company)
    filters = {"company": company}
    if status:
        filters["status"] = status
    or_filters = {"reporter": frappe.session.user}
    if employee:
        or_filters["employee"] = employee.name
    return success(frappe.get_all("ASOUD Work Report", filters=filters, or_filters=or_filters, fields=["name", "report_date", "status", "total_minutes", "manager_comment", "modified"], order_by="report_date desc", limit_start=int(limit_start), limit_page_length=min(int(limit_page_length), 100)))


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
def review_report(report: str, action: str, comment: str | None = None):
    doc = frappe.get_doc("ASOUD Work Report", report)
    if _report_owner_is_me(doc, frappe.session.user):
        frappe.throw(_("You cannot review your own report"), frappe.PermissionError)
    owner = frappe.get_doc("Employee", doc.employee) if doc.employee else None
    roles = set(frappe.get_roles(frappe.session.user))
    require_company(doc.company)
    superior = _report_superior(owner, doc.company)
    direct = bool(superior and superior.user_id == frappe.session.user)
    if not direct and not roles.intersection({"System Manager", "HR Manager"}):
        frappe.throw(_("Not permitted"), frappe.PermissionError)
    states = {"approve": "Approved", "return": "Returned", "review": "Under Review"}
    if action not in states:
        frappe.throw(_("Review action is invalid"))
    scoped_company = doc.company
    if direct and owner:
        # Organization changes lock the Employee before changing reports_to.
        owner = frappe.get_doc("Employee", owner.name, for_update=True)
        superior = _report_superior(owner, scoped_company)
        if not (superior and superior.user_id == frappe.session.user) and not roles.intersection({"System Manager", "HR Manager"}):
            frappe.throw(_("Not permitted"), frappe.PermissionError)
    doc = frappe.get_doc("ASOUD Work Report", report, for_update=True)
    if doc.company != scoped_company:
        frappe.throw(_("Not permitted"), frappe.PermissionError)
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
def list_notifications(limit_start: int = 0, limit_page_length: int = 30):
    return success(_notifications(frappe.session.user, offset=limit_start, size=limit_page_length))


def _notifications(user, *, count=False, offset=0, size=30):
    from asoud_erp.services.communication_access import query

    where = (" FROM `tabNotification Log` n LEFT JOIN `tabASOUD Internal Communication` c "
             "ON n.document_type='ASOUD Internal Communication' AND c.name=n.document_name WHERE n.for_user=%(user)s AND "
             "(COALESCE(n.document_type,'')!='ASOUD Internal Communication' OR c.communication_type='Directive' OR "
             + query(user).replace("`tabASOUD Internal Communication`.", "c.") + ")")
    if count:
        return frappe.db.sql("SELECT COUNT(*)" + where + " AND n.`read`=0", {'user': user})[0][0]
    safe = "c.name IS NOT NULL AND c.communication_type!='Directive'"
    fields = (f"SELECT n.name,n.`read`,n.creation,IF({safe},%(notice)s,n.subject) subject,"
              f"IF({safe},NULL,n.email_content) email_content,IF({safe},NULL,n.document_type) document_type,"
              f"IF({safe},NULL,n.document_name) document_name")
    return frappe.db.sql(fields + where + " ORDER BY n.creation DESC,n.name DESC LIMIT %(offset)s,%(size)s",
        {'user': user, 'notice': 'یک مکاتبه برای شما در دسترس است.',
         'offset': max(0, int(offset)), 'size': max(1, min(100, int(size)))}, as_dict=True)
