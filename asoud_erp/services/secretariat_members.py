"""Administrative membership only; never grants access or creates tasks."""
import json
from contextlib import contextmanager
from contextvars import ContextVar

import frappe

from asoud_erp.services.office_permission_scope import managed
from asoud_erp.services.request_access import company_access
from asoud_erp.services.secretariat_create import searchable_people, valid_contact
from asoud_erp.services.secretariat_scope import current_office
from asoud_erp.services.secretariat_search import normalise, sql_normalise
from asoud_erp.services.secretariats import _edit_doc

MEMBER = "ASOUD Secretariat Member"
_writing = ContextVar("secretariat_member_write", default=False)
PAGE = 30


def is_service_write():
    return _writing.get()


@contextmanager
def _mutation():
    frappe.db.savepoint("asoud_secretariat_members")
    token = _writing.set(True)
    try:
        yield
    except Exception:
        frappe.db.rollback(save_point="asoud_secretariat_members")
        raise
    finally:
        _writing.reset(token)


def _visible_employees(doc, names):
    # Native employee user permissions still bound the membership projection and writes.
    if not names:
        return []
    return frappe.get_list("Employee", filters={"company": doc.company, "name": ["in", names]},
                           pluck="name", limit_page_length=0)


def _member(doc, member_id, lock=False):
    name = frappe.db.get_value(MEMBER, {"secretariat": doc.name, "name": member_id}, "name")
    if not name:
        frappe.throw("عضویت در این دبیرخانه یافت نشد.")
    row = frappe.get_doc(MEMBER, name, for_update=lock)
    if managed(frappe.session.user) and not _visible_employees(doc, [row.employee]):
        frappe.throw("اجازه دسترسی به این عضویت را ندارید.", frappe.PermissionError)
    return row


def _header(doc):
    contact = frappe.db.get_value("Employee", {"name": doc.primary_contact, "company": doc.company},
                                  "employee_name") if doc.primary_contact else None
    return dict(id=doc.name, company=doc.company, title=doc.title, code=doc.code, active=bool(doc.active),
                company_name=frappe.db.get_value("Company", doc.company, "company_name") or doc.company,
                primary_contact=(contact or "نام در دسترس نیست") if doc.primary_contact else None,
                primary_active=bool(doc.primary_contact and frappe.db.exists(
                    MEMBER, {"secretariat": doc.name, "employee": doc.primary_contact, "status": "Active"})),
                can_manage=True)


def _people_rows(doc, conditions, values):
    rows = frappe.db.sql(f"""select m.name as id, m.status, m.modified, e.employee_name as title,
        coalesce(nullif(e.employee_number,''),e.name) as code, e.designation, d.department_name as unit,
        e.status as employee_status, u.name as account_id, u.enabled
        from `tabASOUD Secretariat Member` m
        left join `tabEmployee` e on e.name=m.employee and e.company=%(company)s
        left join `tabDepartment` d on d.name=e.department and d.company=e.company
        left join `tabUser` u on u.name=e.user_id
        where {conditions} order by e.employee_name, m.name limit %(limit)s offset %(start)s""", values, as_dict=True)
    result = []
    allowed = {}
    for r in rows:
        account = "none" if not r.account_id else "active" if r.enabled else "disabled"
        reasons = []
        if r.status == "Ended":
            reasons.append("ended")
        if not doc.active:
            reasons.append("closed")
        if r.employee_status != "Active":
            reasons.append("person")
        if r.employee_status is not None and account != "active":
            reasons.append(account)
        if account == "active":
            if r.account_id not in allowed:
                allowed[r.account_id] = company_access(doc.company, r.account_id)
            if not allowed[r.account_id]:
                reasons.append("office")
        result.append(dict(id=r.id, status=r.status, modified=str(r.modified),
                           title=r.title or "پرسنل خارج از دفتر یا در دسترس نیست",
                           code=r.code, unit=r.unit, designation=r.designation,
                           account=account if r.employee_status is not None else "unknown", reasons=reasons))
    return result


def listing(company, secretariat_id, status, search, start):
    doc = _edit_doc(company, secretariat_id, capability="members.manage")
    if status not in ("all", "Active", "Ended") or len(search) > 120 or not 0 <= start <= 1_000_000:
        frappe.throw("فیلتر عضویت معتبر نیست.")
    values = dict(company=doc.company, secretariat=doc.name, start=start, limit=PAGE, needle=normalise(search))
    where = "m.secretariat=%(secretariat)s"
    if managed(frappe.session.user):
        ids = frappe.get_all(MEMBER, filters={"secretariat": doc.name}, pluck="employee", limit_page_length=0)
        values["employees"] = tuple(_visible_employees(doc, ids) or [""])
        where += " and m.employee in %(employees)s"
    counts = frappe.db.sql(f"""select count(*) as total, coalesce(sum(status='Active'),0) active,
        coalesce(sum(status='Ended'),0) ended from `tabASOUD Secretariat Member` m where {where}""",
        values, as_dict=True)[0]
    if status != "all":
        values["status"] = status
        where += " and m.status=%(status)s"
    if values["needle"]:
        fields = ("e.employee_name", "e.employee_number", "e.name", "e.designation", "d.department_name")
        expressions = [sql_normalise(f"coalesce({field},'')") for field in fields]
        where += " and (" + " or ".join(f"locate(%(needle)s, {expr})>0" for expr in expressions) + ")"
    total = frappe.db.sql(f"""select count(*) from `tabASOUD Secretariat Member` m
        left join `tabEmployee` e on e.name=m.employee and e.company=%(company)s
        left join `tabDepartment` d on d.name=e.department and d.company=e.company where {where}""", values)[0][0]
    return dict(secretariat=_header(doc), counts={k: int(counts[k]) for k in ("total", "active", "ended")},
                total=total, next_start=start + PAGE if start + PAGE < total else None,
                items=_people_rows(doc, where, values))


def candidates(company, secretariat_id, search, start):
    doc = _edit_doc(company, secretariat_id, capability="members.manage")
    data = searchable_people(doc.company, search, start, exclude_secretariat=doc.name)
    for item in data["items"]:
        item.is_primary = item.id == doc.primary_contact
    return data


def _require_person(company, employee):
    row = frappe.db.get_value("Employee", employee, ["company", "status"], for_update=True)
    if row != (company, "Active") or not valid_contact(company, employee):
        frappe.throw("یکی از افراد انتخاب‌شده پروندهٔ فعال و قابل انتخاب در همین دفتر ندارد.")


def add(company, secretariat_id, employees):
    _edit_doc(company, secretariat_id, capability="members.manage")
    if (not isinstance(employees, list) or not 1 <= len(employees) <= PAGE
            or any(not isinstance(e, str) or not e.strip() or len(e) > 140 for e in employees)
            or len(employees) != len(set(employees))):
        frappe.throw("فهرست پرسنل انتخاب‌شده معتبر نیست؛ حداکثر ۳۰ نفر بدون تکرار انتخاب کنید.")
    with _mutation():
        parent = _edit_doc(company, secretariat_id, capability="members.manage", lock=True)
        current_office(company, "write", capability="members.manage")
        for employee in sorted(employees):
            _require_person(company, employee)
        existing = frappe.db.sql("""select name from `tabASOUD Secretariat Member`
            where secretariat=%s and employee in %s for update""", (parent.name, tuple(employees)))
        if existing:
            frappe.throw("حداقل یک نفر قبلاً ثبت شده است. اگر پاسخ ذخیره قطع شده، فهرست اعضا را بررسی کنید؛ هیچ عضو تازه‌ای در این درخواست ثبت نشد.",
                         title="SECRETARIAT_MEMBER_EXISTS")
        for employee in employees:
            frappe.get_doc(dict(doctype=MEMBER, secretariat=parent.name, employee=employee,
                                status="Active")).insert(ignore_permissions=True)
    return dict(company=company, added=len(employees), secretariat_id=parent.name)


def change(company, secretariat_id, member_id, modified, status):
    parent = _edit_doc(company, secretariat_id, capability="members.manage")
    with _mutation():
        row = _member(parent, member_id, lock=True)
        current_office(company, "write", capability="members.manage")
        if row.status == status:
            frappe.throw("وضعیت عضویت قبلاً تغییر کرده است؛ فهرست را تازه کنید.", title="SECRETARIAT_MEMBER_CONFLICT")
        if str(row.modified) != modified:
            frappe.throw("عضویت در نشست دیگری تغییر کرده است؛ فهرست را تازه کنید.", title="SECRETARIAT_MEMBER_CONFLICT")
        if status == "Active":
            _require_person(company, row.employee)
        row.status = status
        row.save(ignore_permissions=True, ignore_version=False)
    return dict(company=company, id=row.name, status=row.status)


def details(company, secretariat_id, member_id):
    parent = _edit_doc(company, secretariat_id, capability="members.manage")
    row = _member(parent, member_id)
    return dict(secretariat=_header(parent), member=_people_rows(parent, "m.name=%(member)s",
                dict(company=company, member=row.name, limit=1, start=0))[0])


def history(company, secretariat_id, member_id, start):
    parent = _edit_doc(company, secretariat_id, capability="members.manage")
    row = _member(parent, member_id)
    if not 0 <= start <= 1_000_000:
        frappe.throw("صفحهٔ تاریخچه معتبر نیست.")
    labels = {"Active": "reactivated", "Ended": "ended"}
    versions = frappe.get_all("Version", filters={"ref_doctype": MEMBER, "docname": row.name},
        fields=["data", "creation", "owner"], order_by="creation desc, name desc",
        limit_start=start, limit_page_length=PAGE + 1)
    events = []
    for v in versions[:PAGE]:
        for field, old, new in json.loads(v.data).get("changed", ()):
            if field == "status" and old in labels and new in labels:
                events.append(dict(event=labels[new], at=str(v.creation), actor=v.owner, before=old, after=new))
    next_start = start + PAGE if len(versions) > PAGE else None
    if next_start is None:
        events.append(dict(event="created", at=str(row.creation), actor=row.owner, before=None, after="Active"))
    names = {event["actor"] for event in events}
    users = {r.name: r.full_name for r in frappe.get_all("User", filters={"name": ["in", sorted(names)]},
             fields=["name", "full_name"], limit_page_length=0)} if names else {}
    for event in events:
        event["actor"] = users.get(event["actor"]) or "نام کاربر در دسترس نیست"
    return dict(company=company, id=row.name, events=events, next_start=next_start)
