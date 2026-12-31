from contextlib import contextmanager
from contextvars import ContextVar

import frappe

from asoud_erp.services.login_state import saved_offices
from asoud_erp.services.office_permission_scope import has_action_permission, has_grant
from asoud_erp.services.request_access import company_access
from asoud_erp.services.secretariat_permission_contract import MANAGEMENT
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


def setting_allowed(company, capability="settings.read", user=None):
    """Check only the action here. Native and record checks are required separately."""
    if not company or capability not in MANAGEMENT:
        return False
    user = user or frappe.session.user
    if user == frappe.session.user and getattr(frappe.local, "asoud_personnel_representation", None):
        return False
    if is_system_admin(user):
        return True
    return (has_action_permission(user, company, "secretariat.settings.read")
            and (capability == "settings.read" or
                 has_action_permission(user, company, "secretariat." + capability)))


def navigation(company):
    """Current-office hints for the dashboard. Never use a role name as a navigation grant."""
    from asoud_erp.services.secretariat_letter_access import allowed

    user = frappe.session.user
    if (not company or frappe.defaults.get_user_default("company", user=user) != company
            or not company_access(company, user)
            or not frappe.db.exists("ASOUD Company Setup", {"company": company, "office_saved": 1})):
        return set()
    permissions = set()
    if (setting_allowed(company) and has_grant(user, company, DOCTYPE, "read")
            and frappe.has_permission(DOCTYPE, "read")):
        permissions.update({"secretariat.open", "secretariat.settings.open"})
    if any(allowed(company, action) for action in ('registration.read', 'draft.create', 'draft.update')):
        permissions.add("secretariat.open")
    return permissions


def current_office(company, action="read", *, capability=None):
    if not frappe.has_permission(DOCTYPE, action):
        frappe.throw("اجازه انجام این عملیات در دبیرخانه را ندارید.", frappe.PermissionError)
    company = (company or "").strip()
    if not company:
        frappe.throw("ابتدا دفتر کار را انتخاب کنید.")
    require_office(company)
    user = frappe.session.user
    requested = capability or {"read": "settings.read", "create": "settings.create",
                               "write": "settings.update"}.get(action)
    if (not setting_allowed(company, requested) or not has_grant(user, company, DOCTYPE, "read")
            or not has_grant(user, company, DOCTYPE, action)):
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
        company = frappe.defaults.get_user_default("company", user=user)
        if (company and company_access(company, user) and setting_allowed(company, user=user)
                and has_grant(user, company, DOCTYPE, action)):
            return [company]
        return []
    return sorted({row.company for row in saved_offices() if has_grant(user, row.company, DOCTYPE, action)})


def require_office(company):
    if (not company_access(company) or not setting_allowed(company)
            or not frappe.db.exists("ASOUD Company Setup", {"company": company, "office_saved": 1})):
        frappe.throw("شما به اطلاعات این شرکت دسترسی ندارید.", frappe.PermissionError)


def document_permission(doc, user=None, permission_type=None):
    if (not company_access(doc.company, user) or not setting_allowed(doc.company, user=user) or not frappe.db.exists(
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
