"""Read-only action descriptors. Neither a grant store nor an authorization check."""

_GROUPS = (
    ('management', 'مدیریت دبیرخانه', 'existing', (
        ('مشاهده تنظیمات', ('secretariat.settings.read',)),
        ('ایجاد و ویرایش دبیرخانه', ('secretariat.settings.create', 'secretariat.settings.update')),
        ('مدیریت اعضا', ('secretariat.members.manage',)),
        ('مدیریت حوزه فعالیت', ('secretariat.coverage.manage',)),
        ('مدیریت دفاتر ثبت', ('secretariat.registers.manage',)),
        ('تنظیم شماره‌گذاری', ('secretariat.numbering.configure',)),
        ('تنظیم گردش کار', ('secretariat.workflow.configure',)),
    )),
    ('access', 'دسترسی به مکاتبات', None, (
        ('مشاهده اطلاعات ثبتی', ('secretariat.registration.read',), 'inactive'),
        ('مشاهده محتوای مکاتبات', ('secretariat.correspondence.read',), 'record_acl'),
        ('مشاهده و دانلود پیوست‌ها', ('secretariat.attachments.read',), 'record_acl'),
        ('مشاهده مکاتبات محرمانه', ('secretariat.correspondence.confidential.read',), 'record_acl'),
    )),
    ('operations', 'عملیات دبیرخانه', 'inactive', (
        ('ثبت رسمی نامه وارده', ('secretariat.registration.incoming',)),
        ('ثبت رسمی نامه صادره', ('secretariat.registration.outgoing',)),
        ('ثبت دریافت و ارسال', ('secretariat.delivery.receive', 'secretariat.delivery.send')),
        ('ارجاع مکاتبات', ('secretariat.correspondence.route',)),
    )),
    ('oversight', 'کنترل و نظارت', 'inactive', (
        ('تعیین تکلیف وظایف بلاتکلیف', ('secretariat.task.reassign',)),
        ('ابطال ثبت رسمی', ('secretariat.registration.void',)),
        ('مشاهده سوابق تغییرات', ('secretariat.correspondence.history.read',)),
        ('بایگانی مکاتبات', ('secretariat.correspondence.archive',)),
        ('گزارش مکاتبات', ('secretariat.correspondence.report',)),
    )),
)

_STATUS = {
    'existing': 'تابع کنترل مدیریتی فعلی؛ از این پروفایل واگذار نمی‌شود.',
    'record_acl': 'تابع مجوز همان رکورد؛ از این پروفایل واگذار نمی‌شود.',
    'inactive': 'این اقدام تخصصی هنوز فعال و قابل واگذاری نیست.',
}

# These business actions can be allocated independently while their execution
# remains guarded. All other identifiers describe existing ACLs or future work.
GRANTABLE_ACTIONS = frozenset(f'secretariat.{key}' for key in (
    'registration.incoming', 'registration.outgoing', 'registration.void',
    'task.reassign', 'correspondence.route', 'delivery.receive', 'delivery.send',
    'registration.read', 'correspondence.read', 'attachments.read',
    'correspondence.confidential.read', 'correspondence.history.read',
    'correspondence.archive', 'correspondence.report',
))


def profile_groups(can_edit=False, runtime=False):
    groups = []
    for key, title, default_state, entries in _GROUPS:
        permissions = []
        for label, actions, *override in entries:
            state = override[0] if override else default_state
            if runtime and all(action in GRANTABLE_ACTIONS and action != 'secretariat.task.reassign' for action in actions):
                state = 'operational'
            grantable = state == 'operational' and all(action in GRANTABLE_ACTIONS for action in actions)
            permissions.append(dict(title=label, action_keys=list(actions),
                revocable=can_edit,
                grantable=grantable, editable=grantable and can_edit, operational=grantable,
                state=state, status=('تابع محدوده دفتر، عضویت و مجوز رکورد است.'
                    if grantable else _STATUS[state])))
        groups.append(dict(key=key, title=title, status='فقط قابلیت عملیاتی قابل واگذاری است.',
            items=[entry['title'] for entry in permissions], permissions=permissions))
    return groups
