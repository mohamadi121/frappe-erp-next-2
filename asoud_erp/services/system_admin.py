"""«مدیر کل سیستم»: who the system administrator is, and the last-admin rule.

A named system administrator must be explicitly designated by the trusted site
bootstrap or an existing site administrator, and retain native System Manager.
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
    """An admin only counts while the account is enabled and is a real System User."""
    return bool(enabled) and user_type == "System User" and holds_admin_role(roles)


def admin_change_violation(
    *, target: str, was_admin: bool, will_be_admin: bool, other_active_admins: Iterable[str]
) -> str | None:
    """Persian refusal when a change would leave the site without a named active admin.

    ``other_active_admins`` are the enabled System Managers other than ``target``.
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
    """Explicitly designated, enabled native manager, or technical Administrator."""
    import frappe

    user = user or frappe.session.user
    if user == "Guest":
        return False
    if user == "Administrator":
        return True
    row = frappe.db.get_value("User", user, ["enabled", "user_type"], as_dict=True)
    if not row:
        return False
    return is_designated(user) and is_active_admin(enabled=row.enabled, roles=roles_of(user), user_type=row.user_type)


def active_named_admins(exclude: str | None = None) -> list[str]:
    """Explicit active designated managers, excluding technical recovery identities."""
    import frappe

    holders = frappe.get_all("Has Role", filters={"role": SYSTEM_ADMIN_ROLE, "parenttype": "User"},
                             pluck="parent", limit_page_length=0)
    designated = set(frappe.get_all('ASOUD Account State', filters={'site_admin_designated': 1}, pluck='user')) if designation_ready() else set()
    holders = [name for name in set(holders) if name in designated and name not in PROTECTED_USERS and name != exclude]
    if not holders:
        return []
    return sorted(frappe.get_all("User", filters={"name": ["in", holders], "enabled": 1,
                                                   "user_type": "System User"},
                                 pluck="name", limit_page_length=0))


def _lock_admins() -> None:
    import frappe

    # Serialises concurrent demotions: two requests removing the last two admins at once.
    frappe.db.sql("select name from tabRole where name=%s for update", (SYSTEM_ADMIN_ROLE,))


def guard_user_change(doc, method=None) -> None:
    """``User.validate``: refuse to demote/disable the last named administrator."""
    import frappe

    if doc.is_new() or doc.name in PROTECTED_USERS:
        return
    before = doc.get_doc_before_save()
    if not before:
        return
    was_admin = is_designated(doc.name) and is_active_admin(enabled=before.enabled, roles=[r.role for r in before.roles],
                                user_type=before.user_type)
    will_be_admin = is_active_admin(enabled=doc.enabled, roles=[r.role for r in doc.roles],
                                    user_type=doc.user_type)
    if is_designated(doc.name) and was_admin != will_be_admin:
        if not is_system_admin() or getattr(frappe.local, 'asoud_personnel_representation', None):
            frappe.throw('تغییر وضعیت مدیر کل نیازمند اختیار مدیر کل سایت است.', frappe.PermissionError)
    if was_admin and not will_be_admin:
        _lock_admins()
    message = admin_change_violation(target=doc.name, was_admin=was_admin, will_be_admin=will_be_admin,
                                     other_active_admins=active_named_admins(exclude=doc.name))
    if message:
        frappe.throw(message, frappe.PermissionError)


def guard_user_trash(doc, method=None) -> None:
    """``User.on_trash``: the last named administrator cannot be deleted."""
    import frappe

    if doc.name in PROTECTED_USERS:
        return
    # The standard User.on_trash disables the in-memory doc before hooks run: judge by the stored row.
    stored = frappe.db.get_value("User", doc.name, ["enabled", "user_type"], as_dict=True)
    if not stored:
        return
    stored_roles = frappe.get_all("Has Role", filters={"parent": doc.name, "parenttype": "User"},
                                  pluck="role", limit_page_length=0)
    was_admin = is_designated(doc.name) and is_active_admin(enabled=stored.enabled, roles=stored_roles, user_type=stored.user_type)
    if was_admin:
        if not is_system_admin() or getattr(frappe.local, 'asoud_personnel_representation', None):
            frappe.throw('حذف مدیر کل نیازمند اختیار مدیر کل سایت است.', frappe.PermissionError)
        _lock_admins()
    message = admin_change_violation(target=doc.name, was_admin=was_admin, will_be_admin=False,
                                     other_active_admins=active_named_admins(exclude=doc.name))
    if message:
        frappe.throw(message, frappe.PermissionError)


def designation_ready():
    import frappe

    return frappe.db.has_column('ASOUD Account State', 'site_admin_designated')


def is_designated(user):
    import frappe

    return bool(designation_ready() and frappe.db.get_value(
        'ASOUD Account State', user, 'site_admin_designated'))


def set_designation(user, enabled, reason):
    """Explicit site authority; never called by login or automatic legacy migration."""
    import frappe

    from asoud_erp.services import account_state, security_audit
    from asoud_erp.services.action_permissions import atomic

    if not is_system_admin() or getattr(frappe.local, 'asoud_personnel_representation', None):
        frappe.throw('تعیین مدیر کل فقط با اختیار مدیر کل سایت مجاز است.', frappe.PermissionError)
    if not designation_ready():
        frappe.throw('ابتدا مهاجرت ساختار سامانه را اجرا کنید.')
    if (user in PROTECTED_USERS or not isinstance(user, str) or enabled not in (0, 1, False, True)
            or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500):
        frappe.throw('حساب، وضعیت و دلیل تعیین مدیر کل را به‌درستی مشخص کنید.')
    with atomic('asoud_site_admin_designation'):
        _lock_admins()
        if not is_system_admin():
            frappe.throw('اختیار مدیر کل تغییر کرده است؛ دوباره وارد شوید.', frappe.PermissionError)
        target = frappe.get_doc('User', user, for_update=True)
        state = account_state.ensure(user, lock=True)
        before = bool(state.get('site_admin_designated'))
        if enabled and not is_active_admin(enabled=target.enabled, roles=[r.role for r in target.roles], user_type=target.user_type):
            frappe.throw('حساب منتخب باید فعال، داخلی و دارای نقش بومی مدیر سیستم باشد.')
        violation = admin_change_violation(target=user, was_admin=before, will_be_admin=bool(enabled),
            other_active_admins=active_named_admins(exclude=user))
        if violation:
            frappe.throw(violation, frappe.PermissionError)
        previous = frappe.flags.get('asoud_site_admin_designation')
        frappe.flags.asoud_site_admin_designation = user
        try:
            state.site_admin_designated = int(enabled)
            state.save(ignore_permissions=True)
        finally:
            frappe.flags.asoud_site_admin_designation = previous
        security_audit.record('system_admin.designation', target_type='User', target=user, strict=True,
            details={'before': before, 'after': bool(enabled), 'reason': reason.strip(), 'scope': 'site'})
        frappe.clear_cache(user=user)
        return {'user': user, 'designated': bool(enabled)}


def bootstrap(user, reason):
    """Trusted bench bootstrap as Administrator; does not guess or create an identity."""
    import frappe

    if frappe.session.user != 'Administrator':
        frappe.throw('راه‌اندازی مدیر کل فقط از نشست فنی معتبر سایت مجاز است.', frappe.PermissionError)
    return set_designation(user, True, reason)


def guard_designation_state(doc, method=None):
    import frappe

    before = doc.get_doc_before_save()
    old = bool(doc.get('site_admin_designated')) if method == 'on_trash' else bool(before and before.get('site_admin_designated'))
    if bool(doc.get('site_admin_designated')) != old:
        if frappe.flags.get('asoud_site_admin_designation') != doc.user:
            frappe.throw('تغییر مستقیم نشان مدیر کل مجاز نیست.', frappe.PermissionError)
    if method == 'on_trash' and old:
        frappe.throw('ابتدا نشان مدیر کل را از مسیر تعیین مدیر کل لغو کنید.', frappe.PermissionError)
