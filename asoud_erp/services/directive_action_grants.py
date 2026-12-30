"""Optional granular directive mutations in the existing office action store.

No legacy user is implicitly migrated. The explicit control flag permits
revoking every action without silently reverting to native-only access.
"""

CONTROL = 'directives.restrict'
OPERATIONS = {
    'save_draft': ('draft', 'ایجاد و ویرایش پیش‌نویس'),
    'issue': ('issue', 'ابلاغ دستور'),
    'start': ('start', 'شروع اجرا'),
    'report': ('report', 'ارسال گزارش نهایی یا پیشرفت'),
    'review': ('review', 'بررسی گزارش'),
    'transfer': ('refer', 'انتقال مسئولیت'),
    'close': ('close', 'اختتام'),
    'mark_read': ('read_receipt', 'ثبت مشاهده'),
    'archive': ('archive', 'بایگانی'),
    'discard_draft': ('discard_draft', 'کنارگذاری پیش‌نویس'),
    'upload': ('attachment_upload', 'بارگذاری پیوست'),
    'discard_attachment': ('attachment_discard', 'کنارگذاری پیوست موقت'),
    'cancel': ('cancel', 'لغو دستور'),
    'extend': ('extend', 'تمدید مهلت'),
}
GRANTABLE = frozenset({CONTROL, *(f'directives.{key}' for key, _ in OPERATIONS.values())})
TASK_ACTION = {'Report': 'report', 'Review': 'review', 'Close': 'close'}


def allowed(user, company):
    """Return None for legacy/native-only mode; an explicit set otherwise."""
    import frappe

    from asoud_erp.services import action_permissions
    from asoud_erp.services.office_permission_scope import action_assignment
    from asoud_erp.services.system_admin import is_system_admin

    if is_system_admin(user) and not getattr(frappe.local, 'asoud_personnel_representation', None):
        return None
    if not action_permissions.field_ready():
        return None
    row = action_assignment(user, company)
    if row:
        try:
            keys = set(action_permissions.assigned(row.action_permissions_json))
        except (TypeError, ValueError):
            return set()
        return keys & GRANTABLE if CONTROL in keys else None
    # Invalid/stale assignments must not restore native-only access after an
    # administrator enabled explicit directive control.
    for raw in frappe.get_all(action_permissions.ASSIGNMENT, filters={'user': user, 'company': company},
                              pluck=action_permissions.FIELD):
        try:
            if CONTROL in action_permissions.assigned(raw):
                return set()
        except (TypeError, ValueError):
            return set()
    return None


def permits(user, company, action, *, grants=None, resolved=False):
    if action == 'progress':
        action = 'report'
    if action not in OPERATIONS:
        return True  # Non-grantable admin recovery has its own strict gate.
    if not resolved:
        grants = allowed(user, company)
    return grants is None or 'directives.' + OPERATIONS[action][0] in grants


def task_kinds(user, company):
    grants = allowed(user, company)
    return {kind for kind, action in TASK_ACTION.items()
            if permits(user, company, action, grants=grants, resolved=True)}


def groups(company, can_edit=False):
    from asoud_erp.services.action_permissions import operational

    live = operational(company, CONTROL)
    items = [('کنترل اختصاصی اقدامات دستورات (بدون انتخاب، مجوزهای قبلی برقرار است)', CONTROL)]
    items += [(label, 'directives.' + key) for key, label in OPERATIONS.values()]
    status = 'در حالت اختصاصی، فقط اقدامات انتخاب‌شده و مجاز در همان رکورد فعال‌اند.'
    return [dict(key='directive_actions', title='اقدامات دستورات مدیران', scope='company',
        status=status, items=[label for label, _ in items],
        permissions=[dict(title=label, action_keys=[key], grantable=live, revocable=can_edit,
            editable=live and can_edit, operational=live, state='operational' if live else 'inactive',
            status=status) for label, key in items])]
