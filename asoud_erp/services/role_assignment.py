"""Guard availability of ASOUD-managed profiles at the native User boundary."""
import hashlib
import json

import frappe


def validate_role_profile_assignment(doc, method=None):
    profile = doc.get("role_profile_name")
    if not profile or not frappe.db.exists("DocType", "ASOUD Role Definition"):
        return
    if not profile.startswith("ASOUD:"):
        return
    # The same lock as role management prevents disable/assign races.
    frappe.db.sql("select name from tabRole where name=%s for update", ("System Manager",))
    definition = frappe.db.get_value("ASOUD Role Definition", {"role_profile": profile},
                                     ["title", "enabled", "template_key"], as_dict=True)
    if definition and definition.template_key:
        frappe.throw('پروفایل دفتر را از تب دسترسی‌های حساب اعمال کنید؛ اتصال اشتراکی مجاز نیست.')
    if definition and not definition.enabled:
        frappe.throw("این نقش غیرفعال است و نمی‌توان آن را به کاربر تخصیص داد.")


def _lock_definitions():
    # Serialize parent graph edits and template creation without changing native data.
    frappe.db.sql("select name from tabRole where name=%s for update", ("System Manager",))


def _native(code, user=""):
    digest = hashlib.sha256(json.dumps([code, user]).encode()).hexdigest()[:32]
    return f"ASOUD-ACCESS-{'USER' if user else 'ROLE'}-{digest}"


def attach_roles(doc, method=None):
    """Run after native User.validate repopulates its Role Profile roles."""
    if not frappe.db.exists("DocType", "ASOUD Access Assignment"):
        return
    doc.set("roles", [r for r in doc.roles if not r.role.startswith(("ASOUD-ACCESS-", "ASOUD-OFFICE-"))])
    codes = set(frappe.get_all("ASOUD Role Definition", filters={"role_profile": doc.role_profile_name}, pluck="name")) if doc.role_profile_name else set()
    assignments = frappe.get_all("ASOUD Access Assignment", filters={"user": doc.name}, fields=["managed_role", "native_role", "company"])
    scoped = [row for row in assignments if row.company]
    assignments = [row for row in assignments if not row.company]
    for row in scoped:
        doc.append_roles(row.native_role)
    codes.update(row.managed_role for row in assignments)
    for code in codes:
        definition = frappe.get_doc("ASOUD Role Definition", code)
        if not definition.enabled:
            continue
        profile = frappe.get_doc("Role Profile", definition.role_profile)
        doc.append_roles(*[r.role for r in profile.roles
                           if frappe.db.exists("Role", {"name": r.role, "disabled": 0})])
        for native in [_native(code), *[r.native_role for r in assignments if r.managed_role == code]]:
            if frappe.db.exists("Role", {"name": native, "disabled": 0}):
                doc.append_roles(native)
