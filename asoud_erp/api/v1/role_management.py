"""Native Role Profile administration with ASOUD presentation metadata.

No API here assigns roles to users or changes a standard Role/DocPerm.
All definitions are site-wide, like Frappe Role Profiles, not company grants.
"""

import frappe
from frappe.utils import cint

from asoud_erp.api.v1.responses import success
from asoud_erp.services.erp_documents import require_roles
from asoud_erp.services.role_completion import completion, summary
from asoud_erp.services.role_templates import BASE_ROLES, CATEGORIES, TEMPLATES


def _read_access():
    require_roles(("System Manager", "HR Manager"))


def _access():
    require_roles("System Manager")




def _base_roles(values, allow_empty=False):
    if allow_empty and values == []:
        return []
    if not isinstance(values, list) or not values or len(values) > len(BASE_ROLES):
        frappe.throw("حداقل یک نقش پایه معتبر انتخاب کنید.")
    if any(not isinstance(role, str) or role not in BASE_ROLES for role in values):
        frappe.throw("نقش پایه خارج از فهرست مجاز است.")
    roles = sorted(set(values))
    for role in roles:
        if not frappe.db.exists("Role", {"name": role, "disabled": 0}):
            frappe.throw(f"نقش پایه فعال در سرور یافت نشد: {role}")
    return roles


def _row(doc):
    from asoud_erp.services.role_assignment import _native

    profile = frappe.get_doc("Role Profile", doc.role_profile)
    assigned = set(frappe.get_all("User", filters={"role_profile_name": profile.name}, pluck="name"))
    if frappe.db.exists("DocType", "ASOUD Access Assignment"):
        assigned.update(frappe.get_all("ASOUD Access Assignment", filters={"managed_role": doc.name}, pluck="user"))
    base_roles = sorted(row.role for row in profile.roles)
    system = bool(doc.is_system)
    # Role-wide grant: Custom DocPerm rows on the shared native role, not per-user assignments.
    role_grant_count = frappe.db.count("Custom DocPerm", {"role": _native(doc.name), "permlevel": 0, "read": 1})
    return {
        "code": doc.role_code, "title": doc.title, "category": doc.category,
        "parent": doc.parent_role or "", "description": doc.description or "",
        "enabled": bool(doc.enabled), "profile": profile.name,
        "base_roles": base_roles,
        "modified": str(doc.modified), "profile_modified": str(profile.modified),
        "assigned_users": len(assigned), "scope": doc.scope or "global", "system": system,
        "completion": completion(base_roles, system, role_grant_count),
    }


@frappe.whitelist()
def catalog():
    _read_access()
    installed = set(frappe.get_all("Role", filters={"disabled": 0}, pluck="name"))
    roles = [_row(frappe.get_doc("ASOUD Role Definition", name))
             for name in frappe.get_all("ASOUD Role Definition", filters={'template_key': ['is', 'not set']},
                                        pluck="name", order_by="title asc")]
    categories = [{"code": row.name, "title": row.title, "style": row.style}
                  for row in frappe.get_all("ASOUD Role Category",
                      fields=["name", "title", "style"], order_by="creation asc")]
    return success({
        "system_roles": [system_admin_row()],
        "categories": categories,
        "summary": summary(roles, categories),
        "roles": roles,
        "base_roles": [{"name": name, "title": label, "description": description,
                        "available": name in installed}
                       for name, (label, description) in BASE_ROLES.items()],
        "templates": [{"code": code, "title": title, "category": category,
                       "base_roles": base, "available": all(role in installed for role in base),
                       "exists": any(role["code"] == code for role in roles)}
                      for code, title, category, base in TEMPLATES],
        "template_categories": CATEGORIES,
    })


def system_admin_row():
    from asoud_erp.services.system_admin import SYSTEM_ADMIN_ROLE, active_named_admins

    return {"code": "SYSTEM_ADMIN", "native_role": SYSTEM_ADMIN_ROLE, "title": "مدیر کل سیستم",
            "scope": "global", "scope_title": "سراسری", "system": True, "editable": False,
            "description": "نقش سیستمی با دسترسی کامل در همین استقرار؛ فهرست مجوزها از "
                           "system_admin_permissions خوانده می‌شود.",
            "holders": active_named_admins()}


@frappe.whitelist()
def system_admin_permissions():
    """«مدیر کل سیستم» with scope «سراسری» and its full permission list, derived from the real
    permissions: every DocType right of ``System Manager`` (so a module added tomorrow appears
    automatically) plus the ASOUD capabilities, each with the server gate that enforces it."""
    from asoud_erp.services.permission_catalog import capabilities_for

    _read_access()
    rights = ("read", "write", "create", "delete", "submit", "cancel", "amend",
              "report", "export", "import", "print", "email", "share")
    by_doctype: dict[str, set[str]] = {}
    for table in ("DocPerm", "Custom DocPerm"):
        for perm in frappe.get_all(table, filters={"role": "System Manager", "permlevel": 0},
                                   fields=["parent", *rights], limit_page_length=0):
            by_doctype.setdefault(perm.parent, set()).update(r for r in rights if perm.get(r))
    documents = [{"doctype": dt, "actions": sorted(actions)} for dt, actions in sorted(by_doctype.items())
                 if actions]
    return success({**system_admin_row(), "capabilities": capabilities_for([], True),
                    "document_permissions": documents, "document_permission_count": len(documents)})


@frappe.whitelist(methods=["POST"])
def create_category(payload):
    _access()
    frappe.throw('این مسیر مدیریتی بازنشسته شده است؛ از کارتابل دسترسی و مدیریت کاربران همین دفتر استفاده کنید.', frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def save_role(payload):
    _access()
    frappe.throw('این مسیر مدیریتی بازنشسته شده است؛ از کارتابل دسترسی و مدیریت کاربران همین دفتر استفاده کنید.', frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def apply_templates(codes):
    _access()
    frappe.throw('این مسیر مدیریتی بازنشسته شده است؛ از کارتابل دسترسی و مدیریت کاربران همین دفتر استفاده کنید.', frappe.PermissionError)


@frappe.whitelist()
def permission_preview(roles):
    _read_access()
    roles = _base_roles(frappe.parse_json(roles) if isinstance(roles, str) else roles)
    parents = set()
    for table in ("DocPerm", "Custom DocPerm"):
        parents.update(frappe.get_all(table, filters={"role": ["in", roles]}, pluck="parent"))
    rights = ("read", "write", "create", "delete", "submit", "cancel", "amend",
              "report", "export", "import", "print", "email", "share", "select")
    rows = []
    for doctype in sorted(parents):
        # get_meta applies Custom DocPerm overrides; do not union stale defaults.
        for perm in frappe.get_meta(doctype).permissions:
            if perm.role in roles:
                rows.append({"doctype": doctype, "role": perm.role,
                             "level": cint(perm.permlevel), "owner_only": bool(perm.if_owner),
                             "actions": [right for right in rights if perm.get(right)]})
    return success(rows)
