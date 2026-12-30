"""Synchronise a reserved native DocPerm role for designated site managers.

This is not a profile and never participates in account/profile copying.  Keep
Frappe's User Permissions, field levels and record controllers in the decision.
"""

ROLE = 'ASOUD-SITE-OPERATIONS'


def _active(doc):
    from asoud_erp.services.system_admin import is_active_admin, is_designated

    return (doc.name not in {'Administrator', 'Guest'} and not doc.is_new() and is_designated(doc.name)
            and is_active_admin(enabled=doc.enabled, user_type=doc.user_type, roles=[r.role for r in doc.roles]))


def protect(doc):
    """Run on User after Frappe and the legacy role profile have populated roles."""
    import frappe

    rows = [r for r in doc.get('roles') or [] if r.role == ROLE]
    if not rows:
        if not doc.is_new() and _active(doc) and frappe.db.exists('Role', ROLE):
            doc.append('roles', {'role': ROLE})
        return
    if not _active(doc):
        before = doc.get_doc_before_save()
        if not before or not any(r.role == ROLE for r in before.roles):
            frappe.throw('نقش عملیاتی مدیر کل فقط با تعیین معتبر مدیر سایت فعال می‌شود.', frappe.PermissionError)
        for row in rows:
            doc.remove(row)


def _provision():
    """Only native, operational, level-zero rights supported by the installation."""
    import frappe
    from frappe.permissions import add_permission, update_permission_property

    from asoud_erp.services.office_permission_profiles import catalog
    from asoud_erp.services.permission_catalog import PROTECTED_HR_DOCTYPES

    if not frappe.db.exists('Role', ROLE):
        frappe.get_doc({'doctype': 'Role', 'role_name': ROLE, 'desk_access': 0}).insert(ignore_permissions=True)
    for row in catalog():
        dt = row['doctype']
        if row.get('inactive'):
            continue
        rights = set(row['actions'])
        if dt in PROTECTED_HR_DOCTYPES:
            rights.discard('delete')
        if not rights:
            continue
        current = frappe.db.get_value('Custom DocPerm', {'parent': dt, 'role': ROLE, 'permlevel': 0, 'if_owner': 0},
                                      ['name', *sorted(rights)], as_dict=True)
        if not current:
            add_permission(dt, ROLE, permlevel=0)
        for action in sorted(rights):
            if not current or not current.get(action):
                update_permission_property(dt, ROLE, 0, action, 1, validate=False)
        frappe.clear_cache(doctype=dt)


def sync_user(doc, *, provision=False):
    import frappe

    active = _active(doc)
    if active and provision:
        _provision()
    rows = [row for row in doc.roles if row.role == ROLE]
    if bool(rows) == active:
        return
    if active:
        protect(doc)
    else:
        # A freshly read User has no pre-save snapshot. Remove the obsolete
        # membership here, keeping protect() strict for client-submitted roles.
        for row in rows:
            doc.remove(row)
    doc.save(ignore_permissions=True)
    frappe.clear_cache(user=doc.name)


def reconcile():
    """Migration only. No account is ever chosen from native role membership."""
    import frappe

    from asoud_erp.services.system_admin import active_named_admins, designation_ready

    if not designation_ready():
        return
    admins = set(active_named_admins())
    existing = set(frappe.get_all('Has Role', filters={'role': ROLE, 'parenttype': 'User'}, pluck='parent'))
    if admins:
        _provision()
    for user in sorted(admins | existing):
        sync_user(frappe.get_doc('User', user))
