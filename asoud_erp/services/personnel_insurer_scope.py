"""Eligibility and office policy for the standard Employee Health Insurance master."""

import json

import frappe

from asoud_erp.services.insurance_metadata import (
    COVERAGE_FIELDS,
    PROVIDER_DISABLED,
    PROVIDER_OFFICE,
    PROVIDER_RESTRICTED,
)
from asoud_erp.services.personnel_dossier_metadata import SUPPLEMENTARY_FIELD

PROVIDER = "Employee Health Insurance"
OFFICE_PROVIDER = "ASOUD Office Insurance Provider"
DENIED_PROVIDER = "این بیمه‌گر برای تخصیص در این دفتر فعال و مجاز نیست."
INSURANCE_VERSION_FIELDS = ("health_insurance_provider", "health_insurance_no", SUPPLEMENTARY_FIELD,
                            *COVERAGE_FIELDS.values())


def ready():
    return (frappe.get_meta(PROVIDER).has_field(PROVIDER_OFFICE)
            and frappe.get_meta(PROVIDER).has_field(PROVIDER_DISABLED)
            and frappe.get_meta("Company").has_field(PROVIDER_RESTRICTED)
            and frappe.db.table_exists(OFFICE_PROVIDER))


def initialize_office(doc, method=None):
    if ready():
        frappe.db.set_value("Company", doc.name, PROVIDER_RESTRICTED, 1, update_modified=False)


def protect_office_mode(doc, method=None):
    previous = doc.get_doc_before_save()
    if previous and doc.get(PROVIDER_RESTRICTED) != previous.get(PROVIDER_RESTRICTED):
        frappe.throw("محدودهٔ بیمه‌گران را از تنظیمات پرونده پرسنلی تغییر دهید.")


def _system_master(user):
    from asoud_erp.services.office_permission_scope import managed

    return user == "Administrator" or (
        "System Manager" in frappe.get_roles(user)
        and not managed(user)
        and not frappe.db.exists("User Permission", {"user": user, "allow": "Company"})
        and not frappe.db.exists("ASOUD Office Role Assignment", {"user": user})
        and not frappe.db.exists("Employee", {"user_id": user, "status": "Active"})
    )


def _office_grant(company, user, action):
    from asoud_erp.services.office_permission_scope import has_grant

    return has_grant(user, company, "ASOUD Party Profile", action)


def can_change_provider(owner, user=None):
    user = user or frappe.session.user
    return _office_grant(owner, user, "write") if owner else _system_master(user)


def provider_permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    if user == "Administrator" or not ready():
        return None
    action = ptype or permission_type or "read"
    owner = doc.get(PROVIDER_OFFICE)
    if action in {"read", "select", "report", "export", "print"}:
        if not owner or _office_grant(owner, user, "read"):
            return None
    elif can_change_provider(owner, user):
        return None
    frappe.throw("مجوز دسترسی به این بیمه‌گر وجود ندارد.", frappe.PermissionError)


def provider_query(user=None):
    user = user or frappe.session.user
    if user == "Administrator" or not ready():
        return ""
    companies = [company for company in frappe.get_all("Company", pluck="name")
                 if _office_grant(company, user, "read")]
    field = f"`tab{PROVIDER}`.`{PROVIDER_OFFICE}`"
    clauses = [f"COALESCE({field}, '') = ''"]
    if companies:
        clauses.append(f"{field} in ({', '.join(frappe.db.escape(company) for company in companies)})")
    return "(" + " OR ".join(clauses) + ")"


def validate_provider(doc, method=None):
    if not ready():
        return
    old = doc.get_doc_before_save()
    if old and (doc.get(PROVIDER_OFFICE) or None) != (old.get(PROVIDER_OFFICE) or None):
        frappe.throw("دفتر مالک بیمه‌گر قابل تغییر نیست.")
    provider_permission(doc, permission_type="write")


def office_link_permission(doc, user=None, ptype=None, permission_type=None, **kwargs):
    user = user or frappe.session.user
    if user == "Administrator":
        return None
    action = ptype or permission_type or "read"
    if not _office_grant(doc.company, user, "read" if action in {"read", "select"} else "write"):
        frappe.throw("مجوز مدیریت بیمه‌گران این دفتر وجود ندارد.", frappe.PermissionError)
    return None


def validate_office_link(doc, method=None):
    old = doc.get_doc_before_save()
    if old and (old.company, old.provider) != (doc.company, doc.provider):
        frappe.throw("دفتر و بیمه‌گر یک پیوند قابل تغییر نیستند.")
    owner = frappe.db.get_value(PROVIDER, doc.provider, PROVIDER_OFFICE)
    if owner and owner != doc.company:
        frappe.throw(DENIED_PROVIDER, frappe.PermissionError)


def policy_enabled(company, *, lock=False):
    return ready() and bool(frappe.db.get_value("Company", company, PROVIDER_RESTRICTED, for_update=lock))


def provider_rows(company, search="", start=0, limit=50, *, manage=False):
    filters = {"health_insurance_name": ["like", f"%{search}%"]} if search else {}
    fields = ["name as id", "health_insurance_name as label"]
    scoped = ready()
    owners = []
    if scoped:
        fields.extend([f"{PROVIDER_OFFICE} as office", f"{PROVIDER_DISABLED} as disabled"])
        owners = [[PROVIDER_OFFICE, "=", ""], [PROVIDER_OFFICE, "=", company]]
        if not manage:
            filters[PROVIDER_DISABLED] = 0
            if policy_enabled(company):
                allowed = frappe.get_all(OFFICE_PROVIDER, filters={"company": company, "allowed": 1}, pluck="provider")
                if not allowed:
                    return []
                filters["name"] = ["in", allowed]
    rows = frappe.get_list(PROVIDER, filters=filters, or_filters=owners, fields=fields,
                           order_by="health_insurance_name asc, name asc", start=start, limit_page_length=limit)
    if scoped:
        allowed = set(frappe.get_all(OFFICE_PROVIDER,
            filters={"company": company, "allowed": 1, "provider": ["in", [row.id for row in rows]]},
            pluck="provider")) if rows and manage else set()
        for row in rows:
            row["active"] = not row.pop("disabled")
            owner = row.pop("office")
            if manage:
                row["allowed"] = row.id in allowed
                row["can_edit"] = can_change_provider(owner) and frappe.has_permission(PROVIDER, "write")
    return rows


def provider_state(company, provider, *, lock=False):
    # Lock Company before the provider, matching writes to the office allowlist.
    restricted = policy_enabled(company, lock=lock)
    scoped = ready()
    fields = ["health_insurance_name", PROVIDER_OFFICE, PROVIDER_DISABLED] if scoped else ["health_insurance_name"]
    visible = frappe.db.get_value(PROVIDER, provider, fields, as_dict=True, for_update=lock)
    if not visible or visible.get(PROVIDER_OFFICE) not in (None, "", company):
        return None, False, False
    active = not visible.get(PROVIDER_DISABLED)
    allowed = not restricted or bool(frappe.db.get_value(OFFICE_PROVIDER,
        {"company": company, "provider": provider}, "allowed", for_update=lock))
    return visible.health_insurance_name or provider, active, active and allowed


def historical_providers(company, names):
    if not names:
        return {}
    fields = ["name", "health_insurance_name"]
    if ready():
        fields.extend([PROVIDER_OFFICE, PROVIDER_DISABLED])
    return {row.name: (row.health_insurance_name, not row.get(PROVIDER_DISABLED))
            for row in frappe.get_all(PROVIDER, filters={"name": ["in", list(names)]}, fields=fields)
            if row.get(PROVIDER_OFFICE) in (None, "", company)}


def guard_insurer_version(version, user):
    doctype = version.ref_doctype
    employee_insurance = doctype == "Employee" and any(
        f'"{field}"' in (version.data or "") for field in INSURANCE_VERSION_FIELDS)
    if user == "Administrator" or (doctype not in {PROVIDER, OFFICE_PROVIDER} and not employee_insurance) or not ready():
        return
    if doctype == PROVIDER:
        owner = frappe.db.get_value(PROVIDER, version.docname, [PROVIDER_OFFICE], as_dict=True)
        if owner and (not owner.get(PROVIDER_OFFICE) or _office_grant(owner[PROVIDER_OFFICE], user, "read")):
            return
    else:
        company = frappe.db.get_value(doctype, version.docname, "company")
        if company and _office_grant(company, user, "read"):
            return
    frappe.throw("مجوز مشاهدهٔ تاریخچهٔ بیمهٔ این دفتر وجود ندارد.", frappe.PermissionError)


def insurer_version_denials(user):
    if not ready():
        return []
    companies = [company for company in frappe.get_all("Company", pluck="name")
                 if _office_grant(company, user, "read")]
    offices = ", ".join(frappe.db.escape(company) for company in companies) or "NULL"
    parent = "`tabVersion`.docname"

    def denied(doctype, sql):
        return f"(`tabVersion`.ref_doctype = {frappe.db.escape(doctype)} AND {sql})"

    fields = " OR ".join(
        f"LOCATE({frappe.db.escape(json.dumps(field))}, `tabVersion`.data) > 0"
        for field in INSURANCE_VERSION_FIELDS
    )
    return [
        denied(PROVIDER, f"{parent} NOT IN (SELECT name FROM `tab{PROVIDER}` "
               f"WHERE COALESCE(`{PROVIDER_OFFICE}`, '') = '' OR `{PROVIDER_OFFICE}` IN ({offices}))"),
        denied(OFFICE_PROVIDER, f"{parent} NOT IN (SELECT name FROM `tab{OFFICE_PROVIDER}` "
               f"WHERE company IN ({offices}))"),
        denied("Employee", f"({fields}) AND {parent} NOT IN "
               f"(SELECT name FROM `tabEmployee` WHERE company IN ({offices}))"),
    ]


def require_assignable(company, provider):
    if not frappe.has_permission(PROVIDER, "read") or not provider_state(company, provider, lock=True)[2]:
        frappe.throw(DENIED_PROVIDER, frappe.PermissionError)


def validate_employee_insurers(doc, method=None):
    before = doc.get_doc_before_save()
    old_providers = {row.name: row.get("provider_id") for row in (before.get(SUPPLEMENTARY_FIELD) or [])} if before else {}
    current = doc.get("health_insurance_provider")
    if current and (not before or current != before.get("health_insurance_provider") or doc.company != before.company):
        require_assignable(doc.company, current)
    for row in doc.get(SUPPLEMENTARY_FIELD) or []:
        provider = row.get("provider_id")
        if provider and (provider != old_providers.get(row.name) or (before and doc.company != before.company)):
            require_assignable(doc.company, provider)


def set_office_scope(company, name, restricted, allowed):
    if not ready():
        frappe.throw("تنظیمات محدودهٔ بیمه‌گران هنوز نصب نشده است.")
    frappe.get_doc("Company", company, for_update=True)
    if name:
        if not isinstance(name, str) or not name.strip() or len(name) > 140 or allowed is None:
            frappe.throw("بیمه‌گر و وضعیت مجاز آن را مشخص کنید.")
        if provider_state(company, name, lock=True)[0] is None:
            frappe.throw(DENIED_PROVIDER, frappe.PermissionError)
        link = frappe.db.get_value(OFFICE_PROVIDER, {"company": company, "provider": name}, "name")
        if link:
            doc = frappe.get_doc(OFFICE_PROVIDER, link)
            doc.allowed = allowed
            doc.save(ignore_version=False)
        elif allowed:
            frappe.get_doc({"doctype": OFFICE_PROVIDER, "company": company, "provider": name, "allowed": 1}).insert()
    if restricted:
        frappe.db.set_value("Company", company, PROVIDER_RESTRICTED, 1, update_modified=False)
    return {"scope_restricted": policy_enabled(company)}
