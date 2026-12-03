"""Online-only creation using the existing DocType, Company lock and Frappe series."""
import hashlib
import json
import re
from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.model.naming import getseries

from asoud_erp.services.organization_labels import organization_label
from asoud_erp.services.secretariat_scope import DOCTYPE, current_office
from asoud_erp.services.secretariat_search import normalise, sql_normalise

_insertion = ContextVar("secretariat_create_insert", default=False)
PAGE_SIZE = 30


@contextmanager
def secretariat_insert():
    token = _insertion.set(True)
    try:
        yield
    finally:
        _insertion.reset(token)


def require_service_insert():
    if not _insertion.get():
        frappe.throw("برای ایجاد دبیرخانه از فرم ایجاد دبیرخانه در آسود استفاده کنید.", frappe.PermissionError)


def create_options(company):
    company = current_office(company, "create")
    return {"company": company, "units": coverage_options(company)}


def coverage_options(company):
    from asoud_erp.api.v1.organization import list_units

    units = list_units(company)["data"]["units"]
    return [{"id": unit["name"], "title": unit["display_name"]} for unit in units if not unit["disabled"]]


def validate_departments(company, coverage, departments):
    if (not isinstance(departments, list) or coverage not in {"Company", "Selected"}
            or (coverage == "Selected") != bool(departments)
            or any(not isinstance(d, str) or not d.strip() for d in departments)
            or len(departments) != len(set(departments))):
        frappe.throw("نوع پوشش و واحدهای سازمانی انتخاب‌شده را بررسی کنید.")
    if departments and set(frappe.get_list("Department", filters={"company": company, "disabled": 0,
                                                                 "name": ["in", departments]}, pluck="name",
                                          limit_page_length=0)) != set(departments):
        frappe.throw("واحدهای انتخاب‌شده باید فعال و متعلق به همین دفتر باشند.")


def list_people(company, search, start):
    company = current_office(company, "create")
    return searchable_people(company, search, start)


def searchable_people(company, search, start, *, exclude_secretariat=None, require_account=False):
    if len(search) > 120 or not 0 <= start <= 1_000_000:
        frappe.throw("عبارت جست‌وجوی پرسنل معتبر نیست.")
    values = dict(company=company, needle=normalise(search), start=start, page=PAGE_SIZE + 1)
    fields = ["e.employee_name", "e.name", "coalesce(e.employee_number,'')", "coalesce(d.department_name,'')"]
    extra = ""
    with_account = bool(exclude_secretariat or require_account)
    if with_account:
        fields.append("coalesce(e.designation,'')")
    if exclude_secretariat:
        values["secretariat"] = exclude_secretariat
        extra = """and not exists (select 1 from `tabASOUD Secretariat Member` m
            where m.secretariat=%(secretariat)s and m.employee=e.name)"""
    if require_account:
        extra += " and u.enabled=1 and u.user_type='System User' and u.name not in ('Administrator','Guest')"
    filters = " or ".join(f"locate(%(needle)s, {sql_normalise(field)}) > 0" for field in fields)
    if not frappe.has_permission("Employee", "read"):
        frappe.throw("اجازه مشاهده پرسنل این دفتر را ندارید.", frappe.PermissionError)
    rows = frappe.db.sql(f"""select e.name as id, e.employee_name as title,
        coalesce(nullif(e.employee_number,''),e.name) as code, d.department_name as unit
        {", e.designation, case when u.name is null then 'none' when u.enabled then 'active' else 'disabled' end as account"
         if with_account else ""}
        from `tabEmployee` e left join `tabDepartment` d on d.name=e.department and d.company=e.company
        {"left join `tabUser` u on u.name=e.user_id" if with_account else ""}
        where e.company=%(company)s and e.status='Active' and (%(needle)s='' or {filters}) {extra}
        order by e.employee_name, e.name limit %(page)s offset %(start)s""", values, as_dict=True)
    candidates = rows[:PAGE_SIZE]
    visible = set(frappe.get_list("Employee", filters={"name": ["in", [row.id for row in candidates]],
                                                      "company": company}, pluck="name",
                                  limit_page_length=0)) if candidates else set()
    candidates = [row for row in candidates if row.id in visible]
    for row in candidates:
        row.unit = organization_label(row.unit) if row.unit else None
    return {"company": company, "items": candidates,
            "next_start": start + PAGE_SIZE if len(rows) > PAGE_SIZE else None}


def valid_contact(company, contact):
    return bool(contact and frappe.has_permission("Employee", "read") and frappe.get_list("Employee", filters={
        "company": company, "status": "Active", "name": contact,
    }, pluck="name"))


def clean_title(title):
    title = title.strip()
    if not title or len(title) > 140:
        frappe.throw("نام دبیرخانه را وارد کنید؛ حداکثر ۱۴۰ نویسه مجاز است.")
    return title


def create(company, title, coverage, departments, primary_contact, active, request_key):
    company = current_office(company, "create")
    title = clean_title(title)
    if not re.fullmatch(r"[0-9A-Za-z_-]{16,100}", request_key):
        frappe.throw("شناسه درخواست ذخیره معتبر نیست.")
    validate_departments(company, coverage, departments)
    if primary_contact and not valid_contact(company, primary_contact):
        frappe.throw("مسئول اصلی باید از پرسنل فعال همین دفتر باشد.")
    name = "SC-" + hashlib.sha256(json.dumps([company, frappe.session.user, request_key]).encode()).hexdigest()
    frappe.db.savepoint("asoud_create_secretariat")
    try:
        frappe.db.get_value("Company", company, "name", for_update=True)
        current_office(company, "create")
        existing = frappe.db.get_value(DOCTYPE, name, "name", for_update=True)
        if existing:
            doc = frappe.get_doc(DOCTYPE, name, for_update=True)
            if (doc.company, doc.title, doc.coverage, set(row.department for row in doc.coverage_items),
                    doc.primary_contact or "", bool(doc.active)) != (
                        company, title, coverage, set(departments), primary_contact or "", active):
                frappe.throw("این شناسه ذخیره قبلاً با اطلاعات دیگری ثبت شده است؛ فهرست را بررسی کنید.")
            return {"id": doc.name, "code": doc.code, "company": company}
        series = "ASOUD-SEC-" + hashlib.sha256(company.encode()).hexdigest()[:30]
        while True:
            code = "SEC-" + getseries(series, 3)
            if not frappe.db.get_value(DOCTYPE, {"company": company, "code": code}, "name", for_update=True):
                break
        doc = frappe.get_doc(dict(doctype=DOCTYPE, title=title, code=code, company=company, coverage=coverage,
                                   primary_contact=primary_contact or None, active=int(active),
                                   coverage_items=[{"department": unit} for unit in departments]))
        with secretariat_insert():
            doc.insert(set_name=name)
    except Exception:
        frappe.db.rollback(save_point="asoud_create_secretariat")
        raise
    return {"id": doc.name, "code": doc.code, "company": company}
