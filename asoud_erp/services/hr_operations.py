"""Native HR operations. All access is scoped to an explicit office and native grants."""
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


def assign_shift(company, employee, shift_type, start_date, end_date=None):
    person = employee_record(company, employee)
    require(company, "Shift Assignment", "create")
    require(company, "Shift Assignment", "submit")
    selected_shift(company, shift_type)
    first, last = iso_day(start_date), iso_day(end_date) if end_date else None
    if last and last < first:
        frappe.throw("تاریخ پایان نمی‌تواند پیش از شروع باشد.")
    person = frappe.get_doc("Employee", person.name, for_update=True)
    if person.company != company or person.status != "Active":
        frappe.throw("تخصیص شیفت فقط برای پرسنل فعال این دفتر مجاز است.")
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
    if person.company != company or person.status != "Active":
        frappe.throw("پرسنل فعال این دفتر را انتخاب کنید.")
    person.default_shift = shift_type
    person.save()
    return {"default_shift": person.default_shift}


def leave_details(company, employee, as_of=None, status=None, start=0, length=20):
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
    return {"balances": leave_type_rows(employee, iso_day(as_of) if as_of else getdate(nowdate()), only_allocated=True),
            "applications": frappe.get_list("Leave Application", filters=filters,
                fields=["name", "leave_type", "from_date", "to_date", "total_leave_days", "status"],
                order_by="from_date desc, name desc", limit_start=start, limit_page_length=length)}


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
        {"company": company, "states": (status,) if status else ("Submitted", "Under Review"),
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
            "activities": [{key: row.get(key) for key in ("title", "description", "duration_minutes",
                           "progress", "output", "blocker")} for row in doc.activities]}


def exit_access(company, employee):
    return bool(employee and can(company, "Employee", "write") and can(company, "Exit Interview")
                and can(company, "Exit Interview", "create")
                and frappe.has_permission("Employee", "write", doc=employee))


def exit_state(company, employee):
    person = employee_record(company, employee)
    require(company, "Exit Interview")
    rows = frappe.get_list("Exit Interview", filters={"company": company, "employee": employee,
                                                      "docstatus": ["<", 2]}, fields=["name", "status"],
                           order_by="creation desc", limit_page_length=10)
    return {"employee_name": person.employee_name, "status": person.status,
            "relieving_date": person.relieving_date, "interviews": rows,
            "can_write": exit_access(company, employee) and person.user_id != frappe.session.user}


def save_exit(company, employee, last_day, reason, finish=False):
    from html import escape

    from frappe.utils import cint

    person = employee_record(company, employee, "write")
    require(company, "Exit Interview", "create")
    require(company, "Exit Interview")
    day = iso_day(last_day)
    reason = str(reason or "").strip()
    if not reason or len(reason) > 500:
        frappe.throw("دلیل خاتمه همکاری (حداکثر ۵۰۰ نویسه) الزامی است.")
    person = frappe.get_doc("Employee", person.name, for_update=True)
    if person.company != company or person.user_id == frappe.session.user or person.status != "Active":
        frappe.throw("خاتمه همکاری برای این پرونده مجاز نیست.", frappe.PermissionError)
    if person.date_of_joining and day < getdate(person.date_of_joining):
        frappe.throw("آخرین روز همکاری نمی‌تواند پیش از تاریخ استخدام باشد.")
    from asoud_erp.services.form_execution.exit import assert_no_open_settlement

    try:
        assert_no_open_settlement(employee)
    except ValueError as error:
        frappe.throw(str(error))
    if cint(finish) and day >= getdate(nowdate()):
        frappe.throw("خاتمه قطعی پس از آخرین روز همکاری مجاز است.")
    rows = frappe.get_all("Exit Interview", filters={"company": company, "employee": employee,
                                                    "docstatus": ["<", 2]}, pluck="name", limit_page_length=2)
    if len(rows) > 1:
        frappe.throw("چند پرونده خروج موجود است؛ ابتدا آن‌ها را بررسی کنید.")
    if rows:
        interview = frappe.get_doc("Exit Interview", rows[0])
        interview.check_permission("read")
        if not cint(finish) or not person.relieving_date or getdate(person.relieving_date) != day:
            frappe.throw("پرونده خروج موجود را بررسی کنید؛ پیش‌نویس تکراری مجاز نیست.")
    else:
        if cint(finish):
            frappe.throw("ابتدا پیش‌نویس خروج را ثبت کنید.")
        interview = frappe.get_doc({"doctype": "Exit Interview", "company": company,
                                    "employee": employee, "status": "Pending"})
    person.relieving_date = day
    if cint(finish):
        person.status = "Left"
    person.save()
    if interview.is_new():
        interview.insert()
    interview.add_comment("Comment", escape(reason))
    return {"name": interview.name, "status": person.status, "relieving_date": str(person.relieving_date)}
