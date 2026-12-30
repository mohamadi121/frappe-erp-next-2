"""Real reserved native grants for officially designated site administrators.

Native DocPerm, User Permission controllers and document lifecycle remain authoritative.
Conflicting personal restrictions are reversibly suspended, never globally bypassed.
"""

ROLE = 'ASOUD-SITE-OPERATIONS'


def _active(doc):
    from asoud_erp.services.system_admin import is_designated

    return bool(doc.name not in {'Administrator', 'Guest'} and not doc.is_new() and is_designated(doc.name)
                and doc.enabled and doc.user_type == 'System User')


def protect(doc):
    """Ordinary role profiles cannot replace a designated account's reserved grants."""
    import frappe

    rows = [r for r in doc.get('roles') or [] if r.role == ROLE]
    if _active(doc):
        if frappe.db.exists('Role', ROLE):
            for role in (ROLE, 'System Manager'):
                if not any(row.role == role for row in doc.roles):
                    doc.append('roles', {'role': role})
        return
    if rows:
        before = doc.get_doc_before_save()
        if not before or not any(r.role == ROLE for r in before.roles):
            frappe.throw('نقش عملیاتی مدیر کل فقط با تعیین معتبر مدیر سایت فعال می‌شود.', frappe.PermissionError)
        for row in rows:
            doc.remove(row)


def _provision():
    """Use actual operational catalog rights, including advanced and field levels."""
    import frappe
    from frappe.permissions import add_permission, update_permission_property
    from asoud_erp.services.office_permission_profiles import site_catalog
    from asoud_erp.services.permission_catalog import PROTECTED_HR_DOCTYPES

    previous = frappe.flags.get('asoud_site_role_provision')
    frappe.flags.asoud_site_role_provision = True
    try:
        if not frappe.db.exists('Role', ROLE):
            frappe.get_doc({'doctype': 'Role', 'role_name': ROLE, 'desk_access': 0}).insert(ignore_permissions=True)
        elif frappe.db.get_value('Role', ROLE, 'disabled'):
            role = frappe.get_doc('Role', ROLE)
            role.disabled = 0
            role.save(ignore_permissions=True)
        desired = {}
        for row in site_catalog():
            if row.get('inactive'):
                continue
            dt = row['doctype']
            rights = set(row.get('actions', ())) | set(row.get('advanced_actions', ()))
            if dt in PROTECTED_HR_DOCTYPES:
                rights.discard('delete')
            desired[(dt, 0)] = rights
            for detail in row.get('details', ()):
                desired[(dt, int(detail['level']))] = set(detail.get('actions', ())) & {'read', 'write'}
        # This reserved role is an exact native projection, never an accumulation
        # of permissions removed from later catalog versions.
        for existing in frappe.get_all('Custom DocPerm', filters={'role': ROLE}, fields=['name', 'parent', 'permlevel', 'if_owner'], limit_page_length=0):
            if existing.if_owner or not desired.get((existing.parent, int(existing.permlevel))):
                frappe.delete_doc('Custom DocPerm', existing.name, ignore_permissions=True)
                frappe.clear_cache(doctype=existing.parent)
        properties = ('read', 'write', 'create', 'delete', 'submit', 'cancel', 'amend',
                      'report', 'export', 'import', 'share', 'print', 'email', 'select')
        properties = tuple(prop for prop in properties if frappe.get_meta('DocPerm').has_field(prop))
        for (dt, level), actions in desired.items():
            if not actions:
                continue
            current = frappe.db.get_value('Custom DocPerm', {'parent': dt, 'role': ROLE, 'permlevel': level, 'if_owner': 0},
                ['name', *properties], as_dict=True)
            if not current:
                add_permission(dt, ROLE, permlevel=level)
            for action in properties:
                allowed = int(action in actions)
                if not current or int(current.get(action) or 0) != allowed:
                    update_permission_property(dt, ROLE, level, action, allowed, validate=False)
            frappe.clear_cache(doctype=dt)
    finally:
        frappe.flags.asoud_site_role_provision = previous


def _snapshot(doc):
    import frappe
    from asoud_erp.services import account_state

    state = account_state.ensure(doc.name, lock=True)
    value = frappe.parse_json(state.get('site_admin_native_snapshot') or '{}')
    if not isinstance(value, dict):
        frappe.throw('سابقه مجوز بومی مدیر کل معتبر نیست؛ بازیابی معتبر لازم است.')
    return state, value


def _save_snapshot(state, value):
    import json
    import frappe

    encoded = json.dumps(value, ensure_ascii=False, default=str)
    if state.get('site_admin_native_snapshot') == encoded:
        return
    prior = frappe.flags.get('asoud_site_admin_grants')
    frappe.flags.asoud_site_admin_grants = state.user
    try:
        state.site_admin_native_snapshot = encoded
        state.save(ignore_permissions=True)
    finally:
        frappe.flags.asoud_site_admin_grants = prior


def _suspend_restrictions(doc):
    import frappe
    from asoud_erp.services import security_audit

    state, snapshot = _snapshot(doc)
    if not snapshot.get('active'):
        snapshot = {'active': True, 'native_system_manager_added': not any(row.role == 'System Manager' for row in doc.roles),
                    'user_permissions': [], 'version': 1}
    restrictions = frappe.get_all('User Permission', filters={'user': doc.name}, fields=['*'], order_by='name', limit_page_length=0)
    saved = {row['name']: row for row in snapshot['user_permissions']}
    for row in restrictions:
        saved.setdefault(row.name, dict(row))
    snapshot['user_permissions'] = list(saved.values())
    _save_snapshot(state, snapshot)
    prior = frappe.flags.get('asoud_site_admin_grants')
    frappe.flags.asoud_site_admin_grants = doc.name
    try:
        for row in restrictions:
            frappe.delete_doc('User Permission', row.name, ignore_permissions=True)
    finally:
        frappe.flags.asoud_site_admin_grants = prior
    if restrictions:
        security_audit.record('system_admin.native_scope_suspend', target_type='User', target=doc.name,
            details={'records': [row.name for row in restrictions], 'count': len(restrictions)}, strict=True)
    frappe.cache.hdel('user_permissions', doc.name)


def _restore_restrictions(doc):
    import frappe
    from asoud_erp.services import security_audit

    state, snapshot = _snapshot(doc)
    if not snapshot.get('active'):
        return False
    for row in snapshot.get('user_permissions', []):
        if row.get('user') != doc.name or not frappe.db.exists('DocType', row.get('allow')) or not frappe.db.exists(row['allow'], row.get('for_value')):
            frappe.throw('یکی از محدودیت‌های پیشین حساب دیگر قابل بازیابی نیست؛ پیش از لغو مدیر کل، سابقه دسترسی را تعیین تکلیف کنید.')
    prior = frappe.flags.get('asoud_site_admin_grants')
    frappe.flags.asoud_site_admin_grants = doc.name
    try:
        for row in snapshot.get('user_permissions', []):
            name = row.get('name')
            scope_fields = ('user', 'allow', 'for_value', 'applicable_for', 'apply_to_all_doctypes', 'hide_descendants', 'is_default')
            existing = frappe.db.get_value('User Permission', name, list(scope_fields), as_dict=True) if name else None
            if existing:
                if any((existing.get(field) or '') != (row.get(field) or '') for field in scope_fields):
                    frappe.throw('شناسه سابقه دسترسی دوباره استفاده شده است؛ بازیابی نیازمند بررسی است.')
                continue
            restored = frappe.get_doc({**row, 'doctype': 'User Permission'})
            restored.insert(ignore_permissions=True)
    finally:
        frappe.flags.asoud_site_admin_grants = prior
    if snapshot.get('native_system_manager_added'):
        for row in list(doc.roles):
            if row.role == 'System Manager':
                doc.remove(row)
    for employee in snapshot.get('employee_auto_permissions', []):
        if frappe.db.exists('Employee', {'name': employee['name'], 'user_id': doc.name}):
            record = frappe.get_doc('Employee', employee['name'])
            record.create_user_permission = employee['create_user_permission']
            record.save(ignore_permissions=True)
    snapshot['active'] = False
    _save_snapshot(state, snapshot)
    security_audit.record('system_admin.native_scope_restore', target_type='User', target=doc.name,
        details={'count': len(snapshot.get('user_permissions', []))}, strict=True)
    frappe.cache.hdel('user_permissions', doc.name)
    return True


def sync_user(doc, *, provision=False):
    import frappe

    active = _active(doc)
    if active and provision:
        _provision()
        _suspend_restrictions(doc)
    roles_before = [row.role for row in doc.roles]
    restored = False
    if active:
        protect(doc)
    else:
        for row in list(doc.roles):
            if row.role == ROLE:
                doc.remove(row)
        from asoud_erp.services.system_admin import ownership_ready
        if ownership_ready():
            restored = _restore_restrictions(doc)
    if roles_before != [row.role for row in doc.roles] or restored:
        doc.save(ignore_permissions=True)
        frappe.clear_cache(user=doc.name)


def ensure_user_grants(user):
    """Explicit administration repair, not an ordinary login side effect."""
    import frappe
    from asoud_erp.services.system_admin import is_system_admin, _lock_admins, _current_admin_actor
    from asoud_erp.services.action_permissions import atomic
    from asoud_erp.services.security_audit import record

    if not is_system_admin() or not is_system_admin(user) or getattr(frappe.local, 'asoud_personnel_representation', None):
        frappe.throw('همگام‌سازی اختیار مدیر کل فقط از مدیریت معتبر سایت مجاز است.', frappe.PermissionError)
    if user == 'Administrator':
        return {'user': user, 'synchronized': True}
    with atomic('asoud_site_grants_repair'):
        active = _lock_admins()
        if not _current_admin_actor(active) or user not in active:
            frappe.throw('اختیار مدیر کل تغییر کرده است؛ دوباره دریافت کنید.', frappe.PermissionError)
        sync_user(frappe.get_doc('User', user, for_update=True), provision=True)
        record('system_admin.native_grants_sync', target_type='User', target=user, strict=True)
    if getattr(getattr(frappe.local, 'request', None), 'method', None) == 'GET':
        frappe.local.flags.commit = True
    return {'user': user, 'synchronized': True}


def reconcile():
    """Migration only; sync only already designated accounts, never elect an owner."""
    import frappe
    from asoud_erp.services.system_admin import active_named_admins, ownership_ready

    if not ownership_ready():
        return
    admins = set(active_named_admins())
    existing = set(frappe.get_all('Has Role', filters={'role': ROLE, 'parenttype': 'User'}, pluck='parent'))
    if admins:
        _provision()
    for user in sorted(admins | existing):
        sync_user(frappe.get_doc('User', user), provision=user in admins)


def guard_user_permission(doc, method=None):
    import frappe
    from asoud_erp.services.system_admin import is_designated

    previous = doc.get_doc_before_save()
    for target in {doc.user, previous.user if previous else None} - {None}:
        if is_designated(target) and frappe.flags.get('asoud_site_admin_grants') != target:
            frappe.throw('محدودکردن مجوز بومی مدیر کل رسمی از این مسیر مجاز نیست.', frappe.PermissionError)


def prevent_auto_user_restriction(doc, method=None):
    from asoud_erp.services.system_admin import is_designated

    if doc.get('user_id') and is_designated(doc.user_id) and doc.get('create_user_permission'):
        import frappe
        user = frappe.get_doc('User', doc.user_id)
        state, snapshot = _snapshot(user)
        if not snapshot.get('active'):
            frappe.throw('ابتدا مجوزهای بومی مدیر کل را از مدیریت دسترسی همگام کنید.')
        records = {row['name']: row for row in snapshot.get('employee_auto_permissions', [])}
        records.setdefault(doc.name, {'name': doc.name, 'create_user_permission': int(doc.create_user_permission)})
        snapshot['employee_auto_permissions'] = list(records.values())
        _save_snapshot(state, snapshot)
        doc.create_user_permission = 0


def guard_native_role(doc, method=None, *args, **kwargs):
    import frappe

    protected = doc.name == ROLE if doc.doctype == 'Role' else doc.get('role') == ROLE
    previous = doc.get_doc_before_save()
    protected = protected or bool(previous and previous.get('role') == ROLE)
    if protected and not frappe.flags.get('asoud_site_role_provision'):
        frappe.throw('نقش و مجوز بومی محافظت‌شده مدیر کل فقط از همگام‌سازی رسمی قابل تغییر است.', frappe.PermissionError)


# Native permission-manager methods use raw database writes and therefore do not
# run DocEvents. These narrow RPC overrides retain native authorization and
# validation for every unprotected target.
def _guard_permission_manager(role=None, doctype=None):
    import frappe

    if role == ROLE or (role is None and doctype and frappe.db.exists('Custom DocPerm', {'parent': doctype, 'role': ROLE})):
        frappe.throw('مجوز بومی محافظت‌شده مدیر کل فقط از همگام‌سازی رسمی قابل تغییر است.', frappe.PermissionError)


def _guard_permission_user(user):
    import frappe
    from asoud_erp.services.system_admin import is_designated

    if user and is_designated(user):
        frappe.throw('تغییر محدودیت بومی مدیر کل رسمی از این مسیر مجاز نیست.', frappe.PermissionError)
