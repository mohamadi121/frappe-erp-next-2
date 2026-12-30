"""Native HR operations. All access is scoped to an explicit office and native grants."""
import json
from datetime import date, time

import frappe
from frappe.utils import getdate, nowdate

from asoud_erp.services.office_permission_scope import has_grant, managed, native_roles
from asoud_erp.services.request_access import require_company
from asoud_erp.services.system_admin import is_system_admin
from asoud_erp.services.transaction_lines import paging


def can(company, doctype, action="read"):
    user = frappe.session.user
    return bool(frappe.db.exists("DocType", doctype)
                and has_grant(user, company, doctype, action)
                and frappe.has_permission(doctype, action))


def require(company, doctype, action="read"):
    require_company(company)
    if not can(company, doctype, action):
        frappe.throw("مجوز این عملیات منابع انسانی در دفتر انتخاب‌شده وجود ندارد.", frappe.PermissionError)


def access(company):
    require_company(company)
    employee = can(company, "Employee")
    shift = employee and can(company, "Shift Type") and can(company, "Shift Assignment")
    leave = employee and all(can(company, dt) for dt in ("Leave Type", "Leave Allocation", "Leave Application"))
    from asoud_erp.services.erp_documents import has_roles
    checkin = (employee and can(company, "Employee Checkin") and can(company, "Employee Checkin", "write")
               and has_roles(("System Manager", "HR Manager"), company=company))
    report = (can(company, "ASOUD Work Report") and can(company, "ASOUD Work Report", "write")
              and (reviewer_pool(company) or bool(direct_reports(company))))
    return {"hr.shifts": shift, "hr.leave_balances": leave, "hr.checkin_reviews": checkin,
            "hr.checkin_approve": checkin and can(company, "Employee Checkin", "create"),
            "hr.report_reviews": report,
            "hr.shift_type_create": shift and is_system_admin() and can(company, "Shift Type", "create"),
            "hr.shift_type_write": shift and is_system_admin() and can(company, "Shift Type", "write"),
            "hr.shift_assign": shift and can(company, "Shift Assignment", "create")
            and can(company, "Shift Assignment", "submit"),
            "hr.shift_default": shift and can(company, "Employee", "write"),
            "hr.shift_edit": shift and can(company, "Shift Assignment", "write")}


def employee_record(company, employee, action="read"):
    require(company, "Employee", action)
    if not frappe.db.exists("Employee", {"name": employee, "company": company}):
        frappe.throw("پرسنل در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    doc = frappe.get_doc("Employee", employee)
    doc.check_permission(action)
    return doc


def iso_day(value):
    try:
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        frappe.throw("تاریخ معتبر را انتخاب کنید.")


def clock(value):
    try:
        if not isinstance(value, str) or len(value) != 5:
            raise ValueError
        return time.fromisoformat(value)
    except (TypeError, ValueError):
        frappe.throw("ساعت معتبر را انتخاب کنید.")


def people(company, section, query=None, start=0, length=20):
    options = access(company)
    permission = {"shift": "hr.shifts", "leave": "hr.leave_balances"}.get(section)
    if not permission or not options[permission]:
        frappe.throw("مجوز مشاهده پرسنل این بخش وجود ندارد.", frappe.PermissionError)
    start, length = paging(start, length, maximum=100)
    filters = {"company": company}
    if section == "shift":
        filters["status"] = "Active"
        ended = workflow_ended(company)
        if ended:
            filters["name"] = ["not in", sorted(ended)]
    if query:
        filters["employee_name"] = ["like", "%" + str(query)[:100] + "%"]
    rows = frappe.get_list("Employee", filters=filters, fields=["name", "employee_name", "default_shift"],
                           order_by="employee_name asc, name asc", limit_start=start, limit_page_length=length)
    return rows


def shift_types(company, start=0, length=20, query=None):
    require(company, "Shift Type")
    start, length = paging(start, length, maximum=100)
    rows = frappe.get_list("Shift Type", filters={"name": ["like", "%" + str(query)[:100] + "%"]} if query else {},
                           fields=["name", "start_time", "end_time"], order_by="name asc",
                           limit_start=start, limit_page_length=length)
    return rows


def save_shift_type(company, name, start_time, end_time, edit=False):
    from frappe.utils import cint

    require(company, "Shift Type", "write" if cint(edit) else "create")
    if not is_system_admin():
        frappe.throw("تعریف شیفت مشترک فقط برای مدیر کل تعیین‌شده مجاز است.", frappe.PermissionError)
    name = str(name or "").strip()
    if not name or len(name) > 140 or clock(start_time) == clock(end_time):
        frappe.throw("نام شیفت و دو ساعت متفاوت الزامی است.")
    if cint(edit):
        if not frappe.db.exists("Shift Type", name):
            frappe.throw("شیفت یافت نشد.")
        doc = frappe.get_doc("Shift Type", name)
        doc.check_permission("write")
    else:
        if frappe.db.exists("Shift Type", name):
            frappe.throw("شیفت با این نام وجود دارد.")
        doc = frappe.new_doc("Shift Type")
        doc.name = name
    doc.start_time, doc.end_time = start_time, end_time
    doc.save()
    return {"name": doc.name}


def shift_assignments(company, employee, start=0, length=20):
    employee_record(company, employee)
    require(company, "Shift Assignment")
    start, length = paging(start, length, maximum=100)
    return frappe.get_list("Shift Assignment", filters={"company": company, "employee": employee, "docstatus": 1,
                                                        "status": "Active"},
                           fields=["name", "shift_type", "start_date", "end_date"],
                           order_by="start_date desc, name desc", limit_start=start, limit_page_length=length)


def selected_shift(company, shift_type):
    require(company, "Shift Type")
    if not frappe.db.exists("Shift Type", shift_type):
        frappe.throw("شیفت معتبر را انتخاب کنید.")
    frappe.get_doc("Shift Type", shift_type).check_permission("read")


def workflow_ended(company):
    """Existing completed workflow exits can leave native Employee.status Active."""
    from asoud_erp.services.form_execution.exit import ended_employees

    candidates = frappe.get_all("ASOUD Workflow Request", filters={
        "company": company, "native_doctype": "Exit Interview", "native_status": "Created",
    }, pluck="requester_employee", limit_page_length=0)
    return ended_employees(company, candidates)


def require_active_shift_employee(person, company):
    from asoud_erp.services.form_execution.exit import ended_employees

    if (person.company != company or person.status != "Active"
            or person.name in ended_employees(company, [person.name])):
        frappe.throw("تخصیص شیفت فقط برای پرسنل دارای همکاری فعال در این دفتر مجاز است.")


def assign_shift(company, employee, shift_type, start_date, end_date=None):
    person = employee_record(company, employee)
    require(company, "Shift Assignment", "create")
    require(company, "Shift Assignment", "submit")
    selected_shift(company, shift_type)
    first, last = iso_day(start_date), iso_day(end_date) if end_date else None
    if last and last < first:
        frappe.throw("تاریخ پایان نمی‌تواند پیش از شروع باشد.")
    person = frappe.get_doc("Employee", person.name, for_update=True)
    require_active_shift_employee(person, company)
    filters = {"employee": employee, "company": company, "docstatus": 1, "status": "Active"}
    if last:
        filters["start_date"] = ["<=", last]
    if frappe.get_all("Shift Assignment", filters=filters,
                      or_filters=[["end_date", ">=", first], ["end_date", "is", "not set"]],
                      pluck="name", limit_page_length=1):
        frappe.throw("برنامه شیفت با تخصیص فعال دیگری هم‌پوشانی دارد.")
    doc = frappe.get_doc({"doctype": "Shift Assignment", "company": company, "employee": employee,
                          "shift_type": shift_type, "start_date": first, "end_date": last, "status": "Active"})
    doc.insert()
    doc.submit()
    return {"name": doc.name}


def update_shift_end(company, employee, assignment, end_date):
    person = employee_record(company, employee)
    require(company, "Shift Assignment", "write")
    if not frappe.db.exists("Shift Assignment", {"name": assignment, "employee": employee, "company": company}):
        frappe.throw("تخصیص شیفت در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    doc = frappe.get_doc("Shift Assignment", assignment)
    doc.check_permission("write")
    first = getdate(doc.start_date)
    last = iso_day(end_date)
    if last < first:
        frappe.throw("تاریخ پایان نمی‌تواند پیش از شروع باشد.")
    person = frappe.get_doc("Employee", person.name, for_update=True)
    doc = frappe.get_doc("Shift Assignment", assignment, for_update=True)
    if (person.company != company or doc.company != company or doc.employee != employee
            or doc.docstatus != 1 or doc.status != "Active" or getdate(doc.start_date) != first):
        frappe.throw("تخصیص فعال تغییر کرده است؛ فهرست را دوباره دریافت کنید.")
    if frappe.get_all("Shift Assignment", filters={"employee": employee, "company": company,
                      "name": ["!=", assignment], "docstatus": 1, "status": "Active",
                      "start_date": ["<=", last]},
                      or_filters=[["end_date", ">=", first], ["end_date", "is", "not set"]],
                      pluck="name", limit_page_length=1):
        frappe.throw("برنامه شیفت با تخصیص فعال دیگری هم‌پوشانی دارد.")
    doc.end_date = last
    doc.save()
    return {"name": doc.name, "end_date": str(doc.end_date)}


def default_shift(company, employee, shift_type):
    person = employee_record(company, employee, "write")
    selected_shift(company, shift_type)
    person = frappe.get_doc("Employee", person.name, for_update=True)
    require_active_shift_employee(person, company)
    person.default_shift = shift_type
    person.save()
    return {"default_shift": person.default_shift}


# A management leave grant already authorizes the employee's native leave facts.
# Select only dates/type/duration/status from Hourly requests; never return form
# payload, medical reason, attachment, or workflow-assignee information.
def hourly_leave_history(company, employee, status, start, length):
    state = """case
        when native_status = 'Voided' or status_key = 'cancelled' then 'Cancelled'
        when status_key = 'approved' then 'Approved'
        when status_key = 'rejected' then 'Rejected'
        else 'Open' end"""
    kind = """case when json_valid(values_json)
        then json_unquote(json_extract(values_json, '$.request_kind')) else null end"""
    # Keep filtering and paging on the server; Daily requests already create native
    # Leave Applications and must not be shown again in this list.
    rows = frappe.db.sql(f"""
        select name, required_by as from_date,
            json_unquote(json_extract(values_json, '$.leave_type')) as leave_type,
            json_unquote(json_extract(values_json, '$.start_time')) as start_time,
            json_unquote(json_extract(values_json, '$.end_time')) as end_time,
            json_unquote(json_extract(values_json, '$.duration.hours')) as hours,
            status_key, native_status, {state} as status
        from `tabASOUD Workflow Request`
        where company=%(company)s and requester_employee=%(employee)s
            and template_key='leave' and ({kind})='Hourly'
            and (%(status)s is null or ({state})=%(status)s)
        order by required_by desc, name desc
        limit %(length)s offset %(start)s
        """, {"company": company, "employee": employee, "status": status,
                "length": length, "start": start}, as_dict=True)
    return [{**row, "request_kind": "Hourly", "to_date": row.from_date,
             "hours": None if row.hours in (None, "null") else row.hours} for row in rows]


def leave_details(company, employee, as_of=None, status=None, start=0, length=20, history_kind="daily"):
    employee_record(company, employee)
    for dt in ("Leave Type", "Leave Allocation", "Leave Application"):
        require(company, dt)
    from asoud_erp.services.leave_balance import leave_type_rows

    start, length = paging(start, length, maximum=100)
    filters = {"employee": employee, "company": company}
    if status:
        if status not in {"Open", "Approved", "Rejected", "Cancelled"}:
            frappe.throw("وضعیت مرخصی معتبر نیست.")
        filters["status"] = status
    if history_kind not in {"daily", "hourly"}:
        frappe.throw("نوع سابقه مرخصی معتبر نیست.")
    # HRMS's get_leave_details checks the designated leave approver, not the
    # already-authorized ASOUD management grant. Reuse the same scoped service
    # context as native leave execution, after the Employee and grants above.
    from asoud_erp.services.session_scope import as_administrator

    with as_administrator():
        balances = leave_type_rows(employee, iso_day(as_of) if as_of else getdate(nowdate()), only_allocated=True)
    applications = frappe.get_list("Leave Application", filters=filters,
        fields=["name", "leave_type", "from_date", "to_date", "total_leave_days", "status"],
        order_by="from_date desc, name desc", limit_start=start, limit_page_length=length
    ) if history_kind == "daily" else []
    hourly = hourly_leave_history(company, employee, status, start, length) if history_kind == "hourly" else []
    return {"balances": balances, "applications": applications, "hourly_requests": hourly}


def reviewer_pool(company):
    user = frappe.session.user
    roles = set(native_roles(user, company) if managed(user) else frappe.get_roles(user))
    return is_system_admin(user) or "HR Manager" in roles


def direct_reports(company):
    from asoud_erp.services.form_execution.exit import live_employee_links

    user = frappe.session.user
    managers = [row.name for row in live_employee_links(user, company)]
    if not managers:
        return []
    # Technical membership query; the actual report access is checked separately.
    eligible = frappe.get_all("Employee", filters={"company": company, "status": "Active",
        "reports_to": ["in", managers]}, fields=["name", "user_id"], limit_page_length=0)
    return [row.name for row in eligible if row.user_id != user and row.name not in managers]


def can_review_report(doc):
    from asoud_erp.api.v1.hr import _report_owner_is_me, _report_superior

    user = frappe.session.user
    if not can(doc.company, "ASOUD Work Report") or not can(doc.company, "ASOUD Work Report", "write"):
        return False
    if _report_owner_is_me(doc, user) or (doc.employee and frappe.db.get_value(
            'Employee', doc.employee, 'user_id') == user):
        return False
    if reviewer_pool(doc.company):
        return True
    owner = frappe.get_doc("Employee", doc.employee) if doc.employee else None
    superior = _report_superior(owner, doc.company)
    if not superior or superior.user_id != user:
        return False
    from asoud_erp.services.form_execution.exit import live_employee_links

    return superior.name in {row.name for row in live_employee_links(user, doc.company)}


def report_reviews(company, status=None, start=0, length=20):
    require(company, "ASOUD Work Report", "read")
    require(company, "ASOUD Work Report", "write")
    start, length = paging(start, length, maximum=100)
    if status and status not in {"Submitted", "Under Review", "Approved", "Returned"}:
        frappe.throw("وضعیت گزارش معتبر نیست.")
    # Scope is in the query before paging; the direct-manager route is identical to hr._report_superior.
    user = frappe.session.user
    pool = reviewer_pool(company)
    names = [] if pool else direct_reports(company)
    if not pool and not names:
        return []
    # Exclude own reports in SQL, including legacy rows without reporter.
    rows = frappe.db.sql(
        """select r.name, r.report_date, r.status, r.total_minutes, r.manager_comment,
                  coalesce(e.employee_name, u.full_name, '') as employee_name
           from `tabASOUD Work Report` r
           left join `tabEmployee` e on e.name=r.employee and e.company=r.company
           left join `tabUser` u on u.name=r.reporter
           where r.company=%(company)s and r.status in %(states)s
             and coalesce(r.reporter, '') != %(user)s and coalesce(e.user_id, '') != %(user)s
             and (%(pool)s=1 or r.employee in %(employees)s)
           order by r.report_date desc, r.name desc limit %(length)s offset %(start)s""",
        {"company": company, "states": (status,) if status else ("Submitted", "Under Review", "Approved", "Returned"),
         "user": user, "pool": int(pool), "employees": tuple(names) or ("",),
         "length": length, "start": start}, as_dict=True)
    return rows


def report_detail(company, report):
    from asoud_erp.api.v1.hr import _report_owner_is_me

    require_company(company)
    if not frappe.db.exists("ASOUD Work Report", {"name": report, "company": company}):
        frappe.throw("گزارش در این دفتر قابل دسترسی نیست.", frappe.PermissionError)
    doc = frappe.get_doc("ASOUD Work Report", report)
    own = _report_owner_is_me(doc, frappe.session.user)
    review = can_review_report(doc)
    if not own and not (review and doc.status in {"Submitted", "Under Review", "Approved", "Returned"}):
        frappe.throw("مجوز مشاهده گزارش وجود ندارد.", frappe.PermissionError)
    return {"name": doc.name, "report_date": str(doc.report_date), "status": doc.status,
            "total_minutes": doc.total_minutes, "manager_comment": doc.manager_comment,
            "can_review": review and doc.status in {"Submitted", "Under Review"}, "own": own,
            "can_write": own and can(company, "ASOUD Work Report", "write") and doc.has_permission("write"),
            "activities": [{key: row.get(key) for key in ("title", "description", "duration_minutes",
                           "progress", "output", "blocker")} for row in doc.activities]}


EXIT_DRAFT_ACTIONS = ("hr.exit.draft", "hr.exit.edit", "hr.exit.cancel", "hr.exit.finish")


def exit_access(company, employee):
    return bool(employee and can(company, "Employee", "write") and can(company, "Exit Interview")
                and (can(company, "Exit Interview", "create") or can(company, "Exit Interview", "write"))
                and frappe.has_permission("Employee", "write", doc=employee))


def exit_rows(company, employee, *, visible=False):
    method = frappe.get_list if visible else frappe.get_all
    return method("Exit Interview", filters={"company": company, "employee": employee,
                    "docstatus": ["<", 2]}, fields=["name", "status", "docstatus"],
                  order_by="creation desc, name desc", limit_page_length=0)


def exit_audits(company, rows):
    """Technical provenance only; the native Employee/Exit Interview own the records."""
    names = [row.name for row in rows]
    if not names:
        return {}
    logs = frappe.get_all("ASOUD Security Audit", filters={
        "company": company, "target_type": "Exit Interview", "target": ["in", names],
        "action": ["in", list(EXIT_DRAFT_ACTIONS)], "result": "success",
    }, fields=["target", "action", "details"], order_by="creation desc, name desc", limit_page_length=0)
    latest = {}
    for row in logs:
        if row.target in latest:
            continue
        try:
            details = json.loads(row.details or "{}")
        except (ValueError, TypeError):
            details = {}
        latest[row.target] = {"action": row.action, **(details if isinstance(details, dict) else {})}
    return latest


def active_exit_rows(rows, audits):
    return [row for row in rows if row.status != "Cancelled"
            and audits.get(row.name, {}).get("action") != "hr.exit.cancel"]


def workflow_exit(company, interview):
    return bool(frappe.db.exists("ASOUD Workflow Request", {
        "company": company, "native_doctype": "Exit Interview", "native_name": interview,
    }))


def exit_state(company, employee):
    person = employee_record(company, employee)
    require(company, "Exit Interview")
    from asoud_erp.services.form_execution.exit import ended_employees

    visible = exit_rows(company, employee, visible=True)
    visible_names = {row.name for row in visible}
    # Eligibility must match the mutation's complete office-local set, but the
    # response must still expose only rows the caller is allowed to read.
    rows = exit_rows(company, employee)
    audits = exit_audits(company, rows)
    active = active_exit_rows(rows, audits)
    allowed = (exit_access(company, employee) and person.user_id != frappe.session.user
               and person.status == "Active" and employee not in ended_employees(company, [employee]))
    draft = active[0] if len(active) == 1 and active[0].docstatus == 0 and active[0].status == "Pending" else None
    if draft and (draft.name not in visible_names or workflow_exit(company, draft.name)):
        draft = None
    write = bool(allowed and draft and can(company, "Exit Interview", "write")
                 and frappe.has_permission("Exit Interview", "write", doc=draft.name))
    tracked = audits.get(draft.name, {}) if draft else {}
    current = str(person.relieving_date or "")
    compatible = not tracked.get("last_day") or tracked["last_day"] == current
    write = write and compatible
    reusable = next((row for row in rows if row.docstatus == 0
                     and audits.get(row.name, {}).get("action") == "hr.exit.cancel"
                     and not workflow_exit(company, row.name)), None)
    can_reuse = reusable is None or (
        reusable.name in visible_names and can(company, "Exit Interview", "write")
        and frappe.has_permission("Exit Interview", "write", doc=reusable.name))
    return {"employee_name": person.employee_name, "status": person.status,
            "relieving_date": person.relieving_date,
            "interviews": [{"name": row.name,
                "status": {"hr.exit.cancel": "Cancelled", "hr.exit.finish": "Completed"}.get(
                    audits.get(row.name, {}).get("action"), row.status)}
                for row in visible],
            "can_write": allowed,  # legacy key
            "can_create": bool(allowed and not active and can(company, "Exit Interview", "create") and can_reuse),
            "active_draft": draft.name if draft else None,
            "can_edit": write, "can_cancel": write,
            "can_finish": bool(write and current and getdate(current) < getdate(nowdate())),
            "restore_known": bool(tracked.get("restore_known")),
            "previous_relieving_date": tracked.get("previous_relieving_date") if tracked.get("restore_known") else None}


def exit_reason(reason):
    if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > 500:
        frappe.throw("دلیل عملیات خروج (حداکثر ۵۰۰ نویسه) الزامی است.")
    return reason.strip()


def lock_exit_employee(company, employee):
    from asoud_erp.services.form_execution.exit import assert_no_open_settlement, ended_employees

    person = employee_record(company, employee, "write")
    require(company, "Exit Interview")
    person = frappe.get_doc("Employee", person.name, for_update=True)
    person.check_permission("write")
    if (person.company != company or person.user_id == frappe.session.user or person.status != "Active"
            or person.name in ended_employees(company, [person.name])):
        frappe.throw("خاتمه همکاری برای این پرونده مجاز نیست.", frappe.PermissionError)
    try:
        assert_no_open_settlement(employee)
    except ValueError as error:
        frappe.throw(str(error))
    return person


def validate_exit_day(person, value):
    day = iso_day(value)
    if person.date_of_joining and day < getdate(person.date_of_joining):
        frappe.throw("آخرین روز همکاری نمی‌تواند پیش از تاریخ استخدام باشد.")
    return day


def locked_exit_draft(company, person, rows, audits, interview=None, expected_day=None):
    require(company, "Exit Interview", "write")
    if len(rows) != 1 or (interview and rows[0].name != interview):
        frappe.throw("پیش‌نویس خروج تغییر کرده است؛ پرونده را دوباره دریافت کنید.")
    doc = frappe.get_doc("Exit Interview", rows[0].name)
    doc.check_permission("read")
    doc.check_permission("write")
    doc = frappe.get_doc("Exit Interview", doc.name, for_update=True)
    doc.check_permission("write")
    if (doc.company != company or doc.employee != person.name or doc.docstatus != 0
            or doc.status != "Pending" or workflow_exit(company, doc.name)):
        frappe.throw("فقط پیش‌نویس مستقل و ثبت‌نشده خروج قابل تغییر است.", frappe.PermissionError)
    tracked = audits.get(doc.name, {})
    if tracked and tracked.get("employee") != person.name:
        frappe.throw("سابقه پیش‌نویس خروج معتبر نیست؛ با مدیر سیستم بررسی کنید.")
    current = str(person.relieving_date or "")
    if expected_day is not None and current != expected_day:
        frappe.throw("تاریخ خروج تغییر کرده است؛ پرونده را دوباره دریافت کنید.")
    if tracked.get("last_day") and tracked["last_day"] != current:
        frappe.throw("تاریخ خروج خارج از این عملیات تغییر کرده است؛ ابتدا پرونده را بررسی کنید.")
    return doc, tracked


def record_exit(action, person, interview, baseline, last_day, reason):
    from html import escape

    from asoud_erp.services import security_audit

    interview.add_comment("Comment", escape(reason))
    security_audit.record(action, company=person.company, target_type="Exit Interview", target=interview.name,
        details={"employee": person.name, "restore_known": bool(baseline.get("restore_known")),
                 "previous_relieving_date": baseline.get("previous_relieving_date"),
                 "last_day": str(last_day or "")}, strict=True)


def exit_result(person, interview):
    return {"name": interview.name, "status": person.status, "relieving_date": str(person.relieving_date or "")}


def save_exit(company, employee, last_day, reason, finish=False):
    from frappe.utils import cint

    reason = exit_reason(reason)
    person = lock_exit_employee(company, employee)
    day = validate_exit_day(person, last_day)
    rows = exit_rows(company, employee)
    audits = exit_audits(company, rows)
    active = active_exit_rows(rows, audits)
    if cint(finish):
        if day >= getdate(nowdate()):
            frappe.throw("خاتمه قطعی پس از آخرین روز همکاری مجاز است.")
        doc, baseline = locked_exit_draft(company, person, active, audits, expected_day=str(day))
        person.status = "Left"
        person.save()
        record_exit("hr.exit.finish", person, doc, baseline, day, reason)
        return exit_result(person, doc)
    require(company, "Exit Interview", "create")
    if active:
        frappe.throw("پرونده خروج موجود را بررسی کنید؛ پیش‌نویس تکراری مجاز نیست.")
    # Reuse a cancelled independent draft if HRMS keeps it. Never delete or
    # recreate official records merely to bypass a native uniqueness rule.
    reusable = next((row for row in rows if row.docstatus == 0
                     and audits.get(row.name, {}).get("action") == "hr.exit.cancel"
                     and not workflow_exit(company, row.name)), None)
    if reusable:
        require(company, "Exit Interview", "write")
        doc = frappe.get_doc("Exit Interview", reusable.name, for_update=True)
        doc.check_permission("read")
        doc.check_permission("write")
        if doc.company != company or doc.employee != employee or doc.docstatus != 0:
            frappe.throw("پیش‌نویس خروج تغییر کرده است؛ دوباره دریافت کنید.")
        doc.status = "Pending"
    else:
        doc = frappe.get_doc({"doctype": "Exit Interview", "company": company,
                              "employee": employee, "status": "Pending"})
    baseline = {"restore_known": True, "previous_relieving_date": str(person.relieving_date or "")}
    person.relieving_date = day
    person.save()
    if frappe.get_meta("Exit Interview").has_field("relieving_date"):
        doc.relieving_date = day
    if doc.is_new():
        doc.insert()
    else:
        doc.save()
    record_exit("hr.exit.draft", person, doc, baseline, day, reason)
    return exit_result(person, doc)


def update_exit_draft(company, employee, interview, expected_day, last_day, reason):
    if not interview:
        frappe.throw("پیش‌نویس خروج را مشخص کنید.")
    reason = exit_reason(reason)
    person = lock_exit_employee(company, employee)
    day = validate_exit_day(person, last_day)
    rows = exit_rows(company, employee)
    audits = exit_audits(company, rows)
    doc, baseline = locked_exit_draft(company, person, active_exit_rows(rows, audits), audits,
                                    interview, str(expected_day or ""))
    person.relieving_date = day
    person.save()
    if frappe.get_meta("Exit Interview").has_field("relieving_date"):
        doc.relieving_date = day
        doc.save()
    record_exit("hr.exit.edit", person, doc, baseline, day, reason)
    return exit_result(person, doc)


def cancel_exit_draft(company, employee, interview, expected_day, reason, restore_day=None, clear_date=0):
    from frappe.utils import cint

    if not interview:
        frappe.throw("پیش‌نویس خروج را مشخص کنید.")
    reason = exit_reason(reason)
    person = lock_exit_employee(company, employee)
    rows = exit_rows(company, employee)
    audits = exit_audits(company, rows)
    doc, baseline = locked_exit_draft(company, person, active_exit_rows(rows, audits), audits,
                                    interview, str(expected_day or ""))
    if baseline.get("restore_known"):
        restore = baseline.get("previous_relieving_date") or None
    else:
        # Legacy drafts predate the audit record. Never guess or silently clear
        # an unknown pre-existing last day; the manager makes an explicit choice.
        if bool(restore_day) == bool(cint(clear_date)):
            frappe.throw("تاریخ قبلی مشخص نیست؛ بازگردانی تاریخ یا پاک کردن آن را صریحاً انتخاب کنید.")
        restore = str(validate_exit_day(person, restore_day)) if restore_day else None
    person.relieving_date = restore
    person.save()
    # Not every installed HRMS edition offers Cancelled on draft interviews.
    # Preserve the native draft and add a cancellation audit if not supported.
    field = frappe.get_meta("Exit Interview").get_field("status")
    if field and "Cancelled" in (field.options or "").splitlines():
        doc.status = "Cancelled"
        doc.save()
    record_exit("hr.exit.cancel", person, doc, baseline, expected_day, "لغو پیش‌نویس خروج: " + reason)
    return exit_result(person, doc)
