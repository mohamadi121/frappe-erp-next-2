"""«مدیر کل سیستم»: who the system administrator is, and the last-admin rule.

A named system administrator must be explicitly designated by the trusted site
bootstrap or an existing site administrator. Native roles are synchronized but do not define authority.
Native System Manager alone never promotes a legacy office manager. Administrator
remains the built-in technical recovery identity; no first-login election exists.

The pure rules (``admin_change_violation``) take plain values so they run without a
site; the ``frappe`` imports live inside the adapters.
"""

from collections.abc import Iterable

SYSTEM_ADMIN_ROLE = "System Manager"
#: Built-in accounts that Frappe itself protects; they never count as a "named" admin.
PROTECTED_USERS = frozenset({"Administrator", "Guest"})

LAST_ADMIN_MESSAGE = (
    "آخرین مدیر کل فعال سیستم را نمی‌توان حذف، غیرفعال یا از نقش مدیر کل خارج کرد؛ "
    "ابتدا مدیر کل جایگزین را تعیین کنید."
)


def holds_admin_role(roles: Iterable[str] | None) -> bool:
    return SYSTEM_ADMIN_ROLE in set(roles or ())


def is_active_admin(*, enabled, roles: Iterable[str] | None, user_type: str = "System User") -> bool:
    """Legacy native-role eligibility helper; never a site-authority decision."""
    return bool(enabled) and user_type == "System User" and holds_admin_role(roles)


def admin_change_violation(
    *, target: str, was_admin: bool, will_be_admin: bool, other_active_admins: Iterable[str]
) -> str | None:
    """Persian refusal when a change would leave the site without a named active admin.

    ``other_active_admins`` are active designated internal accounts other than ``target``.
    ``Administrator``/``Guest`` are ignored on both sides: the built-in superuser is
    protected by Frappe and is not a replacement for a named administrator.
    """
    if target in PROTECTED_USERS:
        return None
    if not was_admin or will_be_admin:
        return None
    replacements = {name for name in other_active_admins if name not in PROTECTED_USERS and name != target}
    return None if replacements else LAST_ADMIN_MESSAGE


# --- frappe adapters -------------------------------------------------------------------


def roles_of(user: str) -> list[str]:
    import frappe

    return [role for role in frappe.get_roles(user) if role not in {"All", "Guest"}]


def is_system_admin(user: str | None = None) -> bool:
    """Only a valid designation and active internal account confer site authority."""
    import frappe

    user = user or frappe.session.user
    if user == "Guest":
        return False
    if user == "Administrator":
        return True  # Technical recovery identity, never the named site owner.
    row = frappe.db.get_value("User", user, ["enabled", "user_type"], as_dict=True)
    return bool(row and row.enabled and row.user_type == "System User" and is_designated(user))


def active_named_admins(exclude: str | None = None) -> list[str]:
    import frappe

    if not designation_ready():
        return []
    designated = frappe.get_all('ASOUD Account State', filters={'site_admin_designated': 1}, pluck='user', limit_page_length=0)
    names = [name for name in designated if name not in PROTECTED_USERS and name != exclude]
    return sorted(frappe.get_all('User', filters={'name': ['in', names], 'enabled': 1,
        'user_type': 'System User'}, pluck='name', limit_page_length=0)) if names else []


def _lock_admins() -> set[str]:
    """One stable native role lock serializes designation, ownership and account changes."""
    import frappe

    frappe.db.sql("select name from tabRole where name=%s for update", (SYSTEM_ADMIN_ROLE,))
    rows = frappe.db.sql(
        "select u.name from tabUser u join `tabASOUD Account State` s on s.name=u.name "
        "where s.site_admin_designated=1 and u.enabled=1 and u.user_type='System User' "
        "and u.name not in ('Administrator', 'Guest') order by u.name for update")
    return {name for (name,) in rows}


def _current_admin_actor(active: set[str]) -> bool:
    import frappe

    return (not getattr(frappe.local, 'asoud_personnel_representation', None)
            and (frappe.session.user == 'Administrator' or frappe.session.user in active))


def ownership_ready():
    import frappe

    return designation_ready() and frappe.db.has_column('ASOUD Account State', 'site_admin_primary')


def primary_user(*, lock=False):
    import frappe

    if not ownership_ready():
        return None
    if lock:
        rows = frappe.db.sql("select user from `tabASOUD Account State` where site_admin_primary=1 order by name for update")
        names = [row[0] for row in rows]
    else:
        names = frappe.get_all('ASOUD Account State', filters={'site_admin_primary': 1}, pluck='user', limit_page_length=2)
    if len(names) > 1:
        frappe.throw('تعیین مالک اصلی ناسازگار است؛ بازیابی معتبر سایت لازم است.', frappe.PermissionError)
    return names[0] if names else None


def guard_user_change(doc, method=None) -> None:
    """Protected authority cannot disappear through personnel/profile operations."""
    import frappe
    from asoud_erp.services.site_operational_grants import protect

    if not doc.is_new() and doc.name not in PROTECTED_USERS and designation_ready():
        before = doc.get_doc_before_save()
        if before and (before.enabled != doc.enabled or before.user_type != doc.user_type):
            active = _lock_admins()
            designated = frappe.db.get_value('ASOUD Account State', doc.name, 'site_admin_designated', for_update=True)
            if designated:
                if not _current_admin_actor(active):
                    frappe.throw('تغییر وضعیت مدیر کل نیازمند اختیار مدیر کل سایت است.', frappe.PermissionError)
                valid = bool(doc.enabled and doc.user_type == 'System User')
                if not valid:
                    if primary_user(lock=True) == doc.name:
                        frappe.throw('ابتدا مالکیت مدیر کل اصلی را به مدیر کل فعال دیگری منتقل کنید.', frappe.PermissionError)
                    message = admin_change_violation(target=doc.name, was_admin=doc.name in active,
                        will_be_admin=False, other_active_admins=active)
                    frappe.throw(message or 'ابتدا تعیین مدیر کل را با دلیل از مدیریت مدیران کل لغو کنید.', frappe.PermissionError)
    protect(doc)


def guard_user_trash(doc, method=None) -> None:
    import frappe

    if doc.name in PROTECTED_USERS or not designation_ready():
        return
    active = _lock_admins()
    if doc.name not in active and not frappe.db.get_value('ASOUD Account State', doc.name, 'site_admin_designated', for_update=True):
        return
    if not _current_admin_actor(active):
        frappe.throw('حذف مدیر کل نیازمند اختیار مدیر کل سایت است.', frappe.PermissionError)
    message = admin_change_violation(target=doc.name, was_admin=doc.name in active,
        will_be_admin=False, other_active_admins=active)
    if message:
        frappe.throw(message, frappe.PermissionError)
    if primary_user(lock=True) == doc.name:
        frappe.throw('حذف مالک اصلی پیش از انتقال رسمی مالکیت مجاز نیست.', frappe.PermissionError)
    frappe.throw('ابتدا تعیین مدیر کل را از مسیر رسمی لغو کنید.', frappe.PermissionError)


def designation_ready():
    import frappe

    return frappe.db.has_column('ASOUD Account State', 'site_admin_designated')


def is_designated(user):
    import frappe

    return bool(designation_ready() and frappe.db.get_value('ASOUD Account State', user, 'site_admin_designated'))


def _require_actor():
    import frappe

    if not is_system_admin() or getattr(frappe.local, 'asoud_personnel_representation', None):
        frappe.throw('این اقدام فقط با اختیار مدیر کل سایت مجاز است.', frappe.PermissionError)


def _reason(reason):
    import frappe

    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        frappe.throw('دلیل معتبر بین یک تا ۵۰۰ نویسه لازم است.')
    return reason.strip()


def set_designation(user, enabled, reason):
    """Explicit, audited authority; no first-login election or Employee prerequisite."""
    import frappe
    from asoud_erp.services import account_state, security_audit
    from asoud_erp.services.action_permissions import atomic

    _require_actor()
    reason = _reason(reason)
    if not ownership_ready():
        frappe.throw('ابتدا مهاجرت ساختار مدیر کل سامانه را اجرا کنید.')
    if not isinstance(user, str) or user in PROTECTED_USERS or type(enabled) not in (int, bool) or enabled not in (0, 1):
        frappe.throw('حساب و وضعیت تعیین مدیر کل معتبر نیست.')
    with atomic('asoud_site_admin_designation'):
        active = _lock_admins()
        if not _current_admin_actor(active):
            frappe.throw('اختیار مدیر کل تغییر کرده است؛ دوباره وارد شوید.', frappe.PermissionError)
        if not frappe.db.exists('User', user):
            frappe.throw('حساب موردنظر یافت نشد.')
        target = frappe.get_doc('User', user, for_update=True)
        state = account_state.ensure(user, lock=True)
        before = bool(state.get('site_admin_designated'))
        if enabled and (not target.enabled or target.user_type != 'System User'):
            frappe.throw('حساب منتخب باید فعال و داخلی باشد.')
        if not enabled and primary_user(lock=True) == user:
            frappe.throw('پیش از لغو مدیر اصلی باید مالکیت را رسماً منتقل کنید.', frappe.PermissionError)
        violation = admin_change_violation(target=user, was_admin=user in active, will_be_admin=bool(enabled), other_active_admins=active)
        if violation:
            frappe.throw(violation, frappe.PermissionError)
        previous = frappe.flags.get('asoud_site_admin_designation')
        frappe.flags.asoud_site_admin_designation = user
        try:
            state.site_admin_designated = int(enabled)
            state.save(ignore_permissions=True)  # Narrow protected technical state write after authority/lock.
        finally:
            frappe.flags.asoud_site_admin_designation = previous
        from asoud_erp.services.site_operational_grants import sync_user
        sync_user(target, provision=bool(enabled))
        security_audit.record('system_admin.designation', target_type='User', target=user, strict=True,
            details={'before': before, 'after': bool(enabled), 'reason': reason, 'scope': 'site'})
        frappe.clear_cache(user=user)
        return {'user': user, 'designated': bool(enabled)}


def transfer_ownership(user, reason, expected_owner=None):
    """Explicit first-owner adoption or compare-and-transfer; never guess an owner."""
    import frappe
    from asoud_erp.services import account_state, security_audit
    from asoud_erp.services.action_permissions import atomic

    _require_actor()
    reason = _reason(reason)
    if not ownership_ready():
        frappe.throw('ابتدا مهاجرت ساختار مدیر کل سامانه را اجرا کنید.')
    with atomic('asoud_site_owner_transfer'):
        active = _lock_admins()
        if not _current_admin_actor(active):
            frappe.throw('اختیار مدیر کل تغییر کرده است.', frappe.PermissionError)
        previous_owner = primary_user(lock=True)
        if previous_owner != (expected_owner or None):
            frappe.throw('مالکیت تغییر کرده است؛ اطلاعات جاری را دوباره دریافت کنید.', frappe.TimestampMismatchError)
        if previous_owner and frappe.session.user not in ('Administrator', previous_owner):
            frappe.throw('انتقال مالکیت فقط توسط مالک اصلی یا مرجع فنی بازیابی مجاز است.', frappe.PermissionError)
        if not isinstance(user, str) or user not in active:
            frappe.throw('مالک جدید باید مدیر کل رسمی، فعال و داخلی باشد.')
        if user == previous_owner:
            return {'primary_user': user, 'previous_owner': previous_owner}
        prior = frappe.flags.get('asoud_site_owner_transfer')
        frappe.flags.asoud_site_owner_transfer = (previous_owner, user)
        try:
            if previous_owner:
                old = account_state.ensure(previous_owner, lock=True)
                old.site_admin_primary = 0
                old.save(ignore_permissions=True)
            state = account_state.ensure(user, lock=True)
            state.site_admin_primary = 1
            state.save(ignore_permissions=True)
        finally:
            frappe.flags.asoud_site_owner_transfer = prior
        security_audit.record('system_admin.ownership_transfer', target_type='User', target=user, strict=True,
            details={'before': previous_owner, 'after': user, 'reason': reason, 'scope': 'site'})
        for name in {previous_owner, user} - {None}:
            frappe.clear_cache(user=name)
        return {'primary_user': user, 'previous_owner': previous_owner}


def bootstrap(user, reason):
    """Trusted technical designation; initial ownership is a separate explicit choice."""
    import frappe

    if frappe.session.user != 'Administrator':
        frappe.throw('راه‌اندازی مدیر کل فقط از نشست فنی معتبر سایت مجاز است.', frappe.PermissionError)
    return set_designation(user, True, reason)


def administration(start=0, query=''):
    import frappe

    _require_actor()
    try:
        offset = int(start)
        if offset < 0 or not isinstance(query, str) or len(query) > 140:
            raise ValueError
    except (TypeError, ValueError):
        frappe.throw('بازه یا جست‌وجوی حساب معتبر نیست.')
    owner = primary_user()
    names = frappe.get_all('ASOUD Account State', filters={'site_admin_designated': 1}, pluck='user', limit_page_length=0) if designation_ready() else []
    names = [name for name in names if name not in PROTECTED_USERS]
    users = frappe.get_all('User', filters={'name': ['in', names]}, fields=['name', 'full_name', 'enabled', 'user_type'],
        order_by='full_name,name', limit_page_length=0) if names else []
    filters = {'enabled': 1, 'user_type': 'System User', 'name': ['not in', sorted(PROTECTED_USERS)]}
    candidates = frappe.get_all('User', filters=filters,
        or_filters=[['name', 'like', '%' + query.strip() + '%'], ['full_name', 'like', '%' + query.strip() + '%']],
        fields=['name', 'full_name'], order_by='full_name,name', limit_start=offset, limit_page_length=50)
    return {'owner_configured': bool(owner), 'primary_user': owner,
        'primary_name': frappe.db.get_value('User', owner, 'full_name') if owner else None,
        'can_manage': True, 'can_transfer': not owner or frappe.session.user in ('Administrator', owner),
        'can_bootstrap': not owner, 'admins': [{'user': row.name, 'full_name': row.full_name, 'primary': row.name == owner, 'active': bool(row.enabled and row.user_type == 'System User')} for row in users],
        'candidates': [{'user': row.name, 'full_name': row.full_name} for row in candidates],
        'next_cursor': str(offset + 50) if len(candidates) == 50 else None}


def guard_designation_state(doc, method=None):
    import frappe

    before = doc.get_doc_before_save()
    old = bool(doc.get('site_admin_designated')) if method == 'on_trash' else bool(before and before.get('site_admin_designated'))
    if bool(doc.get('site_admin_designated')) != old and frappe.flags.get('asoud_site_admin_designation') != doc.user:
        frappe.throw('تغییر مستقیم نشان مدیر کل مجاز نیست.', frappe.PermissionError)
    previous_owner = bool(before and before.get('site_admin_primary'))
    if bool(doc.get('site_admin_primary')) != previous_owner:
        if doc.user not in (frappe.flags.get('asoud_site_owner_transfer') or ()):
            frappe.throw('تغییر مالک اصلی فقط از انتقال رسمی مالکیت مجاز است.', frappe.PermissionError)
    old_snapshot = before.get('site_admin_native_snapshot') if before else None
    if doc.get('site_admin_native_snapshot') != old_snapshot and frappe.flags.get('asoud_site_admin_grants') != doc.user:
        frappe.throw('تغییر مستقیم سابقه مجوز بومی مدیر کل مجاز نیست.', frappe.PermissionError)
    if method == 'on_trash' and (old or doc.get('site_admin_primary') or doc.get('site_admin_native_snapshot')):
        frappe.throw('سوابق تعیین مدیر کل از مسیر حذف حساب پاک نمی‌شوند.', frappe.PermissionError)
