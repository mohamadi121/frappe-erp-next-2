from contextlib import contextmanager
from contextvars import ContextVar

import frappe

from asoud_erp.services.login_state import saved_offices
from asoud_erp.services.office_permission_scope import has_grant
from asoud_erp.services.request_access import company_access
from asoud_erp.services.system_admin import is_system_admin

DOCTYPE = "ASOUD Secretariat"
editing_details = ContextVar("secretariat_editing_details", default=False)
editing_coverage = ContextVar("secretariat_editing_coverage", default=False)


@contextmanager
def secretariat_coverage_edit():
    token = editing_coverage.set(True)
    try:
        yield
    finally:
        editing_coverage.reset(token)


@contextmanager
def secretariat_edit():
    token = editing_details.set(True)
    try:
        yield
    finally:
        editing_details.reset(token)


def current_office(company, action="read"):
    if not frappe.has_permission(DOCTYPE, action):
        frappe.throw("اجازه انجام این عملیات در دبیرخانه را ندارید.", frappe.PermissionError)
    company = (company or "").strip()
    if not company:
        frappe.throw("ابتدا دفتر کار را انتخاب کنید.")
    require_office(company)
    user = frappe.session.user
    if not has_grant(user, company, DOCTYPE, action):
        frappe.throw("اجازه انجام این عملیات در این دفتر را ندارید.", frappe.PermissionError)
    current = frappe.defaults.get_user_default("company", user=user)
    if current != company:
        frappe.throw("دفتر جاری تغییر کرده یا انتخاب نشده است. از «دفترهای من» دوباره دفتر را انتخاب کنید.")
    return current


def branch_has_company():
    field = frappe.get_meta("Branch").get_field("company")
    return bool(field and field.fieldtype == "Link" and field.options == "Company")


def allowed_companies(user=None, action="read"):
    user = user or frappe.session.user
    if not is_system_admin(user):
        return []
    return sorted({row.company for row in saved_offices() if has_grant(user, row.company, DOCTYPE, action)})


def require_office(company):
    if (not is_system_admin() or not company_access(company)
            or not frappe.db.exists("ASOUD Company Setup", {"company": company, "office_saved": 1})):
        frappe.throw("شما به اطلاعات این شرکت دسترسی ندارید.", frappe.PermissionError)


def document_permission(doc, user=None, permission_type=None):
    if (not is_system_admin(user) or not company_access(doc.company, user) or not frappe.db.exists(
        "ASOUD Company Setup", {"company": doc.company, "office_saved": 1}
    )):
        return False
    user = user or frappe.session.user
    if (frappe.defaults.get_user_default("company", user=user) != doc.company
            or not has_grant(user, doc.company, DOCTYPE, "read")):
        return False
    return None  # Native DocType and user permissions still apply.


def permission_query(user=None):
    user = user or frappe.session.user
    company = frappe.defaults.get_user_default("company", user=user)
    if company not in allowed_companies(user):
        return "1=0"
    return f"`tabASOUD Secretariat`.company = {frappe.db.escape(company)}"


def coverage_permission(doc, user=None, permission_type=None):
    if doc.parenttype != DOCTYPE or doc.parentfield != "coverage_items":
        return False
    company = frappe.db.get_value(DOCTYPE, doc.parent, "company")
    user = user or frappe.session.user
    if (company not in allowed_companies(user)
            or frappe.defaults.get_user_default("company", user=user) != company):
        return False
    return None


def coverage_query(user=None):
    table = "`tabASOUD Secretariat Coverage`"
    return (f"{table}.parenttype='ASOUD Secretariat' and {table}.parentfield='coverage_items' "
            f"and {table}.parent in (select name from `tabASOUD Secretariat` where {permission_query(user)})")
